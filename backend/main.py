"""FastAPI 应用入口：统一 5000 端口，/mock 根路径"""
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import jwt
from fastapi import FastAPI, Request
from fastapi.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from starlette.exceptions import HTTPException as StarletteHTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import config
from core import port_mux
from core.auth import decode_token, expiry_error
from core.database import SessionLocal, engine
from core.transport_crypto import TransportCryptoMiddleware
from core.permissions import PERMISSIONS
from core.security import hash_password
from models import Base, User
from models.user import Role, role_permissions, user_roles
from services.log_collector import log_collector
from services.mock_engine import mock_engine
from services.script_sandbox import PACKAGE_DIR
from services import time_client

from api import ai as ai_api
from api import auth as auth_api
from api import logs as logs_api
from api import roles as roles_api
from api import rules as rules_api
from api import scripts as scripts_api
from api import settings as settings_api
from api import terminal as terminal_api
from api import terminal_files as terminal_files_api
from api import users as users_api

ADMIN_PREFIX = "/mock/mock_server/api"
LOGIN_PATH = "/mock/mock_server/api/auth/login"
# 传输加密公钥自举接口（免认证——公钥即公开信息）
CRYPTO_KEY_PATH = "/mock/mock_server/api/auth/crypto-key"
PUBLIC_PATHS = (LOGIN_PATH, CRYPTO_KEY_PATH)


class AuthMiddleware(BaseHTTPMiddleware):
    """拦截 /mock/mock_server/api/* （登录/公钥自举接口除外），校验 Bearer Token"""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith(ADMIN_PREFIX) and path not in PUBLIC_PATHS:
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return JSONResponse({"detail": "未提供有效的认证信息"}, status_code=401)
            try:
                decode_token(auth_header[7:])
            except jwt.ExpiredSignatureError:
                # 与 get_token_payload 同一套文案/分类头：前端靠 X-Auth-Error
                # 区分「超过空闲时长被踢」与「到达会话绝对上限」
                detail, code = expiry_error(auth_header[7:])
                return JSONResponse(
                    {"detail": detail}, status_code=401, headers={"X-Auth-Error": code}
                )
            except Exception:
                return JSONResponse({"detail": "登录已过期或认证无效，请重新登录"}, status_code=401)
        return await call_next(request)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # create_all 不会给已存在的表追加新列，SQLite 手动补列（第十五批：
        # users 表新增 display_name / avatar 两列，见设计文档第 13 章）
        result = await conn.execute(text("PRAGMA table_info(users)"))
        existing_cols = {row[1] for row in result}
        if "display_name" not in existing_cols:
            await conn.execute(text("ALTER TABLE users ADD COLUMN display_name VARCHAR(50)"))
        if "avatar" not in existing_cols:
            await conn.execute(text("ALTER TABLE users ADD COLUMN avatar VARCHAR(255)"))
        # mock_rules 表响应格式（v2.5：支持 xml/html/text/javascript/csv 等非 JSON 响应）
        result2 = await conn.execute(text("PRAGMA table_info(mock_rules)"))
        rule_cols = {row[1] for row in result2}
        if "response_format" not in rule_cols:
            await conn.execute(text("ALTER TABLE mock_rules ADD COLUMN response_format VARCHAR(32)"))
        # mock_rules 表接口详情（第五十五批：接口说明/请求参数/响应参数/响应示例，JSON 文档元数据）
        if "api_detail" not in rule_cols:
            await conn.execute(text("ALTER TABLE mock_rules ADD COLUMN api_detail TEXT"))
        # request_logs 表脚本 print 输出（v2.6：脚本 print 捕获入日志）
        result3 = await conn.execute(text("PRAGMA table_info(request_logs)"))
        log_cols = {row[1] for row in result3}
        if "script_print_output" not in log_cols:
            await conn.execute(text("ALTER TABLE request_logs ADD COLUMN script_print_output TEXT"))
        # 客户端 IP + 命中规则名称（v2.8：监控页展示请求来源与匹配规则）
        if "client_ip" not in log_cols:
            await conn.execute(text("ALTER TABLE request_logs ADD COLUMN client_ip VARCHAR(45)"))
        if "rule_name" not in log_cols:
            await conn.execute(text("ALTER TABLE request_logs ADD COLUMN rule_name VARCHAR(200)"))
        # 强制改密标记（S9）：默认口令播种的账号登录后必须改密
        if "must_change_password" not in existing_cols:
            await conn.execute(text(
                "ALTER TABLE users ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0"))
            # 安全升级引导：列首次出现时，存量 admin 仍可能用默认口令，
            # 置 True 逼一次改密（已改过密的用户改一次即可，代价可接受）
            await conn.execute(text(
                "UPDATE users SET must_change_password = 1 WHERE username = :u"),
                {"u": config.DEFAULT_ADMIN_USERNAME})
        # S13: 启用中规则匹配路径唯一（部分唯一索引，SQLite 3.8+）
        # 前置：存量重复则拒绝启动（不能静默建索引失败）
        dup = await conn.execute(text(
            "SELECT path, COUNT(*) AS n FROM mock_rules WHERE is_active = 1 "
            "GROUP BY path HAVING n > 1"))
        dup_rows = dup.fetchall()
        if dup_rows:
            details = "; ".join("路径 %s 出现 %d 次" % (r[0], r[1]) for r in dup_rows)
            raise RuntimeError(
                "启动中止：mock_rules 表存在重复的启用中匹配路径，"
                "无法创建唯一索引。请先手动清理重复规则后重启。详情: " + details)
        await conn.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_mock_rules_path_active "
            "ON mock_rules(path) WHERE is_active = 1"))
        # request_logs 统计/筛选索引（与 models/log.py 的 index=True 同名；
        # create_all 不给已存在的表补索引，存量库在此幂等创建）
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_request_logs_timestamp "
            "ON request_logs(timestamp)"))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_request_logs_response_status "
            "ON request_logs(response_status)"))
        await conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_request_logs_duration_ms "
            "ON request_logs(duration_ms)"))
    async with SessionLocal() as session:
        # 播种默认管理员账号
        admin_user = (await session.execute(
            select(User).where(User.username == config.DEFAULT_ADMIN_USERNAME)
        )).scalar_one_or_none()
        if admin_user is None:
            admin_user = User(
                username=config.DEFAULT_ADMIN_USERNAME,
                hashed_password=hash_password(config.DEFAULT_ADMIN_PASSWORD),
                must_change_password=True,  # 默认口令必须改（S9）
            )
            session.add(admin_user)
        # 播种内置「管理员」角色并绑定默认 admin。
        # admin 账号本身是超级管理员（core.auth.is_superadmin），拥有全部权限，
        # 防止权限系统把自己锁死；但 terminal:use 是高危 SSH 能力，不自动播种
        # （NO_AUTO_GRANT）——admin 也须在「用户管理」显式给自己添加后才能用终端。
        from core.auth import NO_AUTO_GRANT
        admin_role = (await session.execute(
            select(Role).where(Role.name == "管理员")
        )).scalar_one_or_none()
        if admin_role is None:
            admin_role = Role(name="管理员", description="系统内置角色，拥有全部权限（终端须单独授权）")
            session.add(admin_role)
            await session.flush()
            await session.execute(
                role_permissions.insert(),
                [{"role_id": admin_role.id, "permission": code}
                 for code in PERMISSIONS if code not in NO_AUTO_GRANT],
            )
        else:
            # 幂等补种：PERMISSIONS 新增编码（如 system:manage）时，
            # 存量部署的内置「管理员」角色也要补上，否则角色成员拿不到新码；
            # NO_AUTO_GRANT 中的高危码（terminal:use）不补种。
            existing = set((await session.execute(
                select(role_permissions.c.permission).where(
                    role_permissions.c.role_id == admin_role.id)
            )).scalars())
            missing = [code for code in PERMISSIONS
                       if code not in existing and code not in NO_AUTO_GRANT]
            if missing:
                await session.execute(
                    role_permissions.insert(),
                    [{"role_id": admin_role.id, "permission": code} for code in missing],
                )
            # 安全迁移：存量部署的内置管理员角色可能曾持有 terminal:use，
            # 统一收回——终端改为显式授权（admin 给自己加直接权限即可恢复）。
            if "terminal:use" in existing:
                await session.execute(
                    role_permissions.delete().where(
                        role_permissions.c.role_id == admin_role.id,
                        role_permissions.c.permission == "terminal:use",
                    )
                )
        bound = (await session.execute(
            select(user_roles.c.role_id).where(
                user_roles.c.user_id == admin_user.id,
                user_roles.c.role_id == admin_role.id,
            )
        )).scalar_one_or_none()
        if bound is None:
            await session.execute(
                user_roles.insert().values(user_id=admin_user.id, role_id=admin_role.id)
            )
        await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await time_client.start()  # 启动时间同步（未配置则保持本地时间）
    await init_db()
    # 第三方包仓库：常驻 sys.path（物理可导入），导入权限由沙箱
    # guard 按各规则的 custom_packages 白名单控制（见 script_sandbox.py）
    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    if str(PACKAGE_DIR) not in sys.path:
        sys.path.append(str(PACKAGE_DIR))
    await mock_engine.reload()
    await log_collector.start()
    # 同端口 TCP 代理分流（方案 B）：公网端口由 port_mux 嗅探分流
    # （HTTP CONNECT / SOCKS5 / Web），uvicorn 绑 127.0.0.1 内部端口。
    # 仅 python main.py 启动时 __main__ 预绑定内部端口并写入 MUX_BACKEND_ADDR；
    # 直跑 uvicorn 时代理不启用（只记日志），Web 服务不受影响。
    mux_backend = getattr(config, "MUX_BACKEND_ADDR", None)
    mux_server = None
    if mux_backend:
        mux_server = await port_mux.start_mux(config.HOST, config.PORT, mux_backend)
    else:
        # WARNING 级：直跑 uvicorn 时无 basicConfig，INFO 会被静默丢弃，
        # 而「代理未启用」必须让用户在日志里看到
        port_mux.logger.warning(
            "[port_mux] 同端口 TCP 代理未启用（请用 python main.py / start.sh 启动）；"
            "Web 服务不受影响")
    yield
    await port_mux.stop_mux(mux_server)
    # 终端 SSH 桥接全部收尾（审计断开记录 + 线程/协程回收）
    from services.terminal_service import terminal_service
    await terminal_service.close_all("服务停止")
    await log_collector.stop()
    await time_client.stop()


app = FastAPI(title="Web 测试桩管理系统", version="2.4", lifespan=lifespan,
              # 顺序：ClientIpScope 最外（mux 双跳后还原真实 client_ip）→
              # TransportCrypto（解密信封/回填 token）→ AuthMiddleware 鉴权
              middleware=[Middleware(port_mux.ClientIpScopeMiddleware),
                          Middleware(TransportCryptoMiddleware),
                          Middleware(AuthMiddleware)],
              docs_url=None, redoc_url=None,
              openapi_url=None)

# 管理 API 路由组
app.include_router(auth_api.router, prefix="/mock/mock_server/api/auth", tags=["认证"])
app.include_router(rules_api.router, prefix="/mock/mock_server/api/rules", tags=["Mock规则管理"])
app.include_router(logs_api.router, prefix="/mock/mock_server/api/logs", tags=["监控日志"])
app.include_router(scripts_api.router, prefix="/mock/mock_server/api/scripts", tags=["脚本测试"])
app.include_router(users_api.router, prefix="/mock/mock_server/api/users", tags=["用户管理"])
app.include_router(roles_api.router, prefix="/mock/mock_server/api/roles", tags=["角色管理"])
app.include_router(settings_api.router, prefix="/mock/mock_server/api/settings", tags=["系统设置"])
app.include_router(ai_api.router, prefix="/mock/mock_server/api/ai", tags=["AI脚本生成"])
# Web 终端（仿 Xshell）：会话 CRUD + SSH WebSocket 通道。
# WS 握手穿透两个 HTTP 中间件，鉴权在端点内完成（见 api/terminal.py）。
app.include_router(terminal_api.router, prefix="/mock/mock_server/api/terminal", tags=["Web终端"])
# 终端远程文件（SFTP）：查看/编辑/下载/大文件行区间，与 WS 通道共用连接归属校验
app.include_router(terminal_files_api.router, prefix="/mock/mock_server/api/terminal", tags=["Web终端文件"])

# 前端静态资源
DIST = config.FRONTEND_DIST
if (DIST / "assets").is_dir():
    app.mount("/mock/mock_server/assets", StaticFiles(directory=str(DIST / "assets")), name="assets")

# 用户头像静态目录：/mock/mock_server/avatars/*（免认证——头像本身即公开展示内容；
# 文件名含用户 id + 毫秒时间戳，不构成遍历面）。注意必须在 SPA 回退路由
# 之前 mount，否则 GET 会被 serve_spa 吞掉返回 index.html。
AVATAR_DIR = config.DATA_DIR / "avatars"
AVATAR_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/mock/mock_server/avatars", StaticFiles(directory=str(AVATAR_DIR)), name="avatars")


# Mock API 通配路由（外部系统调用，无需认证）——放在 SPA 回退之前
@app.api_route("/mock/mock_api/{path:path}",
               methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
               tags=["Mock测试桩"])
async def mock_entry(request: Request, path: str):
    return await mock_engine.handle_mock_request(request, path)


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/mock/mock_server/")


# 浏览器标签页图标等 dist 根目录静态文件：必须在 SPA 回退之前显式路由，
# 否则 GET /mock/mock_server/favicon.svg 会被 serve_spa 吞掉返回 index.html，
# 浏览器拿 HTML 当图标，标签页不显示。非图标文件名仍走 SPA 回退。
FRONTEND_ROOT_ICONS = ("favicon.svg", "favicon.ico", "favicon-16.png",
                       "favicon-32.png", "apple-touch-icon.png")


@app.get("/mock/mock_server/{name}", include_in_schema=False)
async def serve_frontend_root_icon(name: str):
    if name in FRONTEND_ROOT_ICONS:
        icon_path = DIST / name
        if icon_path.exists():
            return FileResponse(icon_path, headers={"Cache-Control": "public, max-age=86400"})
        return JSONResponse({"error": "icon not found"}, status_code=404)
    return await serve_spa(name)


# SPA 回退：所有 /mock/mock_server/* 的 GET 请求返回 index.html
@app.get("/mock/mock_server/{full_path:path}", include_in_schema=False)
async def serve_spa(full_path: str):
    index_path = DIST / "index.html"
    if index_path.exists():
        # index.html 必须每次回源校验：Starlette 的 FileResponse 默认不发 Cache-Control，
        # 浏览器会按启发式规则把它当作可缓存响应，于是重新构建后用户仍加载旧 HTML，
        # 表现为「代码改了但页面没变」。
        # no-cache 不等于不缓存——ETag / Last-Modified 协商仍然生效，未变更时照样返回 304。
        # 带内容哈希文件名的 /mock/mock_server/assets/* 不需要此处理：文件名变了就是新 URL。
        return FileResponse(index_path, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"error": "Frontend not built. 请先执行 npm run build"}, status_code=503)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    # headers 必须透传：401 会带 X-Auth-Error 让前端区分
    # 「超过空闲时长被踢」与「到达会话绝对上限」，丢了就只剩通用文案
    return JSONResponse(
        {"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None)
    )


if __name__ == "__main__":
    import logging
    import os
    import socket
    import uvicorn

    # port_mux / proxy_service 等业务 logger 走根 logger，未配置时 INFO 级
    # 消息被 lastResort 静默丢弃（/tmp/mock_server.log 看不到「同端口分流已启动」）。
    # basicConfig 后 INFO+ 输出到 stderr，由 nohup 重定向落盘；uvicorn 自带
    # handler 且 propagate=False，不会重复打印。
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    # 同端口代理分流（方案 B）：公网端口（MOCK_PORT，缺省 5000）由 port_mux
    # 监听并嗅探分流；uvicorn 只绑 127.0.0.1 内部端口（MOCK_INTERNAL_PORT，
    # 缺省 0 = 随机空闲端口）。已验证 uvicorn 0.22 的 uvicorn.run() 无 sockets
    # 参数，须走 Server.run(sockets=[...])。
    internal_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    internal_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    internal_sock.bind(("127.0.0.1", int(os.getenv("MOCK_INTERNAL_PORT", "0"))))
    internal_sock.listen(128)
    config.MUX_BACKEND_ADDR = internal_sock.getsockname()
    uvicorn.Server(uvicorn.Config(app, log_level="info")).run(
        sockets=[internal_sock])
