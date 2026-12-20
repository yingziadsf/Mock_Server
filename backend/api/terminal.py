"""Web 终端 API（仿 Xshell）：会话管理 REST + SSH WebSocket 通道。

REST（全部要求 terminal:use 权限——含超管 admin 也须显式授权）：
  GET    /terminal/sessions        列出「我的 + 分享给我的」会话（不含凭据明文）
  POST   /terminal/sessions        新建会话（凭据 AES-GCM 加密入库，owner=自己）
  PUT    /terminal/sessions/{id}   编辑会话（仅 owner；secret/passphrase 留空=保持原值）
  DELETE /terminal/sessions/{id}   删除会话（仅 owner；同时断开其活跃连接、清理分享）
  GET    /terminal/share-candidates 可分享的用户列表（terminal:use 门槛，非用户管理权限）
  PUT    /terminal/sessions/{id}/shares 设置分享对象（仅 owner；整体替换）

会话分享：owner 可把会话分享给其他用户；被分享者可见、可连接（WS 按
owner ∪ 被分享者放行），但不能编辑/删除/再分享。凭据始终不出接口——
被分享者无需知道密码即可连接，服务端解密后代为认证。

WebSocket（/terminal/ws）：
  两个 HTTP 中间件（TransportCrypto / AuthMiddleware）都只处理 http scope，
  WS 握手穿透中间件，鉴权在本端点内完成：首帧 auth 携带 token（不进 URL，
  避免落访问日志）+ Origin 同源校验，见文件尾部 terminal_ws。

凭据安全：secret_encrypted / passphrase_encrypted 永不出接口；
列表只回 has_secret / has_passphrase 布尔标记。
"""
import asyncio
import json
import re
from typing import Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import (
    decode_token, get_granted_permissions, get_user_permissions, is_superadmin,
    require_permission,
)
from core.database import SessionLocal, get_db
from core.secret_box import decrypt_secret, encrypt_secret
from models import (
    TerminalPreference, TerminalSession, User, terminal_session_shares,
)
from services.audit import audit
from services.settings_store import load_settings
from services.terminal_service import (
    TerminalError, normalize_encoding, terminal_service,
)

router = APIRouter()

AUTH_TYPES = ("password", "key")
# 主机名 / IP 粗校验：禁空白与 URL scheme（防把 http://… 当主机填进来）
_HOST_RE = re.compile(r"^[A-Za-z0-9._\-\[\]:]+$")


def _validate_host(host: str) -> str:
    host = (host or "").strip()
    if not host or not _HOST_RE.match(host):
        raise HTTPException(
            status_code=422,
            detail="主机地址无效：请填写主机名或 IP（不含协议前缀与空格）")
    return host


def _validate_auth(auth_type: str, secret: Optional[str], creating: bool) -> None:
    if auth_type not in AUTH_TYPES:
        raise HTTPException(status_code=422, detail="认证方式仅支持 password / key")
    if creating and not secret:
        raise HTTPException(status_code=422, detail="请填写密码或私钥")
    if secret and auth_type == "key" and "PRIVATE KEY" not in secret:
        raise HTTPException(
            status_code=422,
            detail="私钥格式无效：请粘贴 PEM 格式私钥全文（-----BEGIN … PRIVATE KEY-----）")


def _serialize(s: TerminalSession, me_id: int,
               owner_names: Optional[dict] = None,
               share_map: Optional[dict] = None) -> dict:
    """会话序列化。owner_names: {user_id: 展示名}；share_map: {session_id: [用户dict]}。
    is_owner 决定前端可执行的操作；shared_with 仅 owner 可见（用于分享管理）。"""
    is_owner = s.user_id == me_id
    owner_names = owner_names or {}
    share_map = share_map or {}
    return {
        "id": s.id,
        "name": s.name,
        "group_name": s.group_name or "",
        "host": s.host,
        "port": s.port,
        "username": s.username,
        "auth_type": s.auth_type,
        "has_secret": bool(s.secret_encrypted),
        "has_passphrase": bool(s.passphrase_encrypted),
        "note": s.note or "",
        "owner_id": s.user_id,
        "owner_name": owner_names.get(s.user_id, ""),
        "is_owner": is_owner,
        "shared_with": share_map.get(s.id, []) if is_owner else [],
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
    }


async def _get_owned_session(db: AsyncSession, user: User, session_id: int) -> TerminalSession:
    """仅 owner 可取（编辑/删除/分享管理用）；被分享者取不到 → 404。"""
    s = (await db.execute(
        select(TerminalSession).where(
            TerminalSession.id == session_id,
            TerminalSession.user_id == user.id,
        )
    )).scalar_one_or_none()
    if s is None:
        # 不区分「不存在」与「别人的」：统一 404，避免会话 id 遍历探测
        raise HTTPException(status_code=404, detail="会话不存在或已被删除")
    return s


async def _accessible_session_filter(user_id: int):
    """WS 连接放行条件：owner 本人 OR 被分享。返回 SQLAlchemy 条件表达式。"""
    shared_ids = select(terminal_session_shares.c.session_id).where(
        terminal_session_shares.c.user_id == user_id)
    return or_(TerminalSession.user_id == user_id,
               TerminalSession.id.in_(shared_ids))


# ── 终端个人偏好（按账号持久化，换浏览器/清缓存不丢）──────────────
# 前端 TERMINAL_FONTS 与 TERMINAL_DEFAULT_SETTINGS 的镜像：后端做第二道
# 白名单与钳制，脏数据/旧版本前端不会把非法值写进库。
TERMINAL_FONT_FAMILIES = ("cascadia", "consolas", "jetbrains", "courier")
_CURSOR_STYLES = ("block", "bar", "underline")


def _clamp_int(value, min_v: int, max_v: int, fallback: int) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback
    return max(min_v, min(max_v, n))


def _load_json(raw: Optional[str]) -> dict:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _sanitize_settings(raw: dict) -> dict:
    src = raw if isinstance(raw, dict) else {}
    mode = src.get("copyPasteMode")
    style = src.get("cursorStyle")
    font = src.get("fontFamily")
    return {
        "copyPasteMode": "keyboard" if mode == "keyboard" else "mouse",
        "keepAlive": bool(src.get("keepAlive")),
        "keepAliveInterval": _clamp_int(src.get("keepAliveInterval"), 5, 300, 60),
        "scrollback": _clamp_int(src.get("scrollback"), 0, 100000, 5000),
        "cursorStyle": style if style in _CURSOR_STYLES else "bar",
        "cursorBlink": bool(src.get("cursorBlink", True)),
        "fontFamily": font if font in TERMINAL_FONT_FAMILIES else "cascadia",
    }


def _sanitize_ui(raw: dict) -> dict:
    src = raw if isinstance(raw, dict) else {}
    return {
        "panelCollapsed": bool(src.get("panelCollapsed")),
        "fontSize": _clamp_int(src.get("fontSize"), 10, 24, 14),
    }


def _sanitize_encodings(raw: dict) -> dict:
    """{session_id: encoding}：键必须是正整数，值归一化为受支持编码；
    上限 500 条防脏数据膨胀（会话数远小于此）。"""
    src = raw if isinstance(raw, dict) else {}
    out = {}
    for key, val in list(src.items())[:500]:
        try:
            sid = int(key)
        except (TypeError, ValueError):
            continue
        if sid <= 0:
            continue
        out[str(sid)] = normalize_encoding(val)
    return out


def _prefs_payload(row: Optional[TerminalPreference]) -> dict:
    """库中记录 → 接口结构。空行/坏 JSON 一律给默认值，前端无需处理空态。"""
    settings = _load_json(row.settings) if row is not None else {}
    ui = _load_json(row.ui) if row is not None else {}
    encodings = _load_json(row.encodings) if row is not None else {}
    return {
        "settings": _sanitize_settings(settings) if settings else None,
        "ui": _sanitize_ui(ui) if ui else None,
        "encodings": _sanitize_encodings(encodings),
        "updated_at": (row.updated_at.isoformat()
                       if row is not None and row.updated_at else None),
    }


class SessionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    group_name: str = Field("", max_length=100)
    host: str = Field(..., min_length=1, max_length=255)
    port: int = Field(22, ge=1, le=65535)
    username: str = Field(..., min_length=1, max_length=100)
    auth_type: str = Field("password")
    # 密码明文或 PEM 私钥全文——仅入站，加密后存储，永不回传
    secret: str = Field(..., min_length=1)
    passphrase: Optional[str] = ""
    note: str = Field("", max_length=500)


class SessionUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    group_name: Optional[str] = Field(None, max_length=100)
    host: Optional[str] = Field(None, min_length=1, max_length=255)
    port: Optional[int] = Field(None, ge=1, le=65535)
    username: Optional[str] = Field(None, min_length=1, max_length=100)
    auth_type: Optional[str] = None
    # None / 空串 = 保持原凭据（前端编辑态不回传明文）
    secret: Optional[str] = None
    passphrase: Optional[str] = None
    note: Optional[str] = Field(None, max_length=500)


async def _share_map_for(db: AsyncSession, session_ids: list) -> dict:
    """批量取各会话的分享对象（含展示名），避免 N+1。返回 {sid: [用户dict]}。"""
    if not session_ids:
        return {}
    rows = (await db.execute(
        select(terminal_session_shares.c.session_id, User.id, User.username, User.display_name)
        .join(User, User.id == terminal_session_shares.c.user_id)
        .where(terminal_session_shares.c.session_id.in_(session_ids))
        .order_by(User.id)
    )).all()
    out: dict = {}
    for sid, uid, username, display_name in rows:
        out.setdefault(sid, []).append(
            {"id": uid, "username": username, "display_name": display_name or username})
    return out


async def _owner_names_for(db: AsyncSession, user_ids: list) -> dict:
    if not user_ids:
        return {}
    rows = (await db.execute(
        select(User.id, User.username, User.display_name).where(User.id.in_(user_ids))
    )).all()
    return {uid: (display_name or username) for uid, username, display_name in rows}


@router.get("/preferences")
async def get_preferences(user: User = Depends(require_permission("terminal:use")),
                          db: AsyncSession = Depends(get_db)):
    """当前账号的终端偏好（设置面板 / 界面偏好 / 每会话字符集）。

    前端 localStorage 只作首屏即时缓存，这里才是权威：换浏览器、清缓存
    后仍按账号恢复。
    """
    row = await db.get(TerminalPreference, user.id)
    return _prefs_payload(row)


class PreferenceUpdate(BaseModel):
    """偏好增量更新：只提交要改的分组，未提交的分组保持原值。"""
    settings: Optional[dict] = None
    ui: Optional[dict] = None
    encodings: Optional[dict] = None


@router.put("/preferences")
async def save_preferences(req: PreferenceUpdate,
                           user: User = Depends(require_permission("terminal:use")),
                           db: AsyncSession = Depends(get_db)):
    row = await db.get(TerminalPreference, user.id)
    if row is None:
        row = TerminalPreference(user_id=user.id, settings="{}", ui="{}", encodings="{}")
        db.add(row)
    if req.settings is not None:
        row.settings = json.dumps(_sanitize_settings(req.settings), ensure_ascii=False)
    if req.ui is not None:
        row.ui = json.dumps(_sanitize_ui(req.ui), ensure_ascii=False)
    if req.encodings is not None:
        row.encodings = json.dumps(_sanitize_encodings(req.encodings), ensure_ascii=False)
    await db.commit()
    await db.refresh(row)
    return _prefs_payload(row)


@router.get("/sessions")
async def list_sessions(user: User = Depends(require_permission("terminal:use")),
                        db: AsyncSession = Depends(get_db)):
    # 我的会话 + 分享给我的会话（被分享者只读可见，凭据仍不出接口）
    cond = await _accessible_session_filter(user.id)
    rows = (await db.execute(
        select(TerminalSession).where(cond)
        .order_by(TerminalSession.group_name, TerminalSession.name)
    )).scalars().all()
    rows = list(rows)
    owner_names = await _owner_names_for(db, list({s.user_id for s in rows}))
    share_map = await _share_map_for(db, [s.id for s in rows if s.user_id == user.id])
    return [_serialize(s, user.id, owner_names, share_map) for s in rows]


@router.get("/share-candidates")
async def share_candidates(user: User = Depends(require_permission("terminal:use")),
                           db: AsyncSession = Depends(get_db)):
    """可分享的用户列表（除自己外全部用户）。仅需 terminal:use——分享者
    未必有用户管理权限。has_terminal 标记对方当前是否已被授予终端权限，
    供前端提示「分享后对方需有终端权限才能连接」。"""
    rows = (await db.execute(
        select(User).where(User.id != user.id).order_by(User.id)
    )).scalars().all()
    items = []
    for u in rows:
        granted = await get_granted_permissions(db, u)
        items.append({
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name or u.username,
            "is_superadmin": is_superadmin(u),
            "has_terminal": "terminal:use" in granted,
        })
    return items


@router.post("/sessions")
async def create_session(req: SessionCreate,
                         user: User = Depends(require_permission("terminal:use")),
                         db: AsyncSession = Depends(get_db)):
    host = _validate_host(req.host)
    auth_type = (req.auth_type or "password").strip()
    _validate_auth(auth_type, req.secret, creating=True)
    s = TerminalSession(
        user_id=user.id,
        name=req.name.strip(),
        group_name=(req.group_name or "").strip(),
        host=host,
        port=req.port,
        username=req.username.strip(),
        auth_type=auth_type,
        secret_encrypted=encrypt_secret(req.secret),
        passphrase_encrypted=(encrypt_secret(req.passphrase)
                              if req.passphrase else None),
        note=(req.note or "").strip(),
    )
    db.add(s)
    await audit(db, user.username, "terminal.session.create", "terminal_session",
                None, {"name": s.name, "host": "%s:%s" % (s.host, s.port)})
    await db.commit()
    await db.refresh(s)
    return _serialize(s, user.id, {user.id: user.display_name or user.username}, {})


@router.put("/sessions/{session_id}")
async def update_session(session_id: int, req: SessionUpdate,
                         user: User = Depends(require_permission("terminal:use")),
                         db: AsyncSession = Depends(get_db)):
    s = await _get_owned_session(db, user, session_id)
    data = req.model_dump() if hasattr(req, "model_dump") else req.dict()
    data = {k: v for k, v in data.items() if v is not None}
    if "host" in data:
        data["host"] = _validate_host(data["host"])
    next_auth = data.get("auth_type", s.auth_type)
    # 切换认证方式必须同时给出新凭据（旧密码不能当私钥用）
    if "auth_type" in data and next_auth != s.auth_type and not data.get("secret"):
        raise HTTPException(status_code=422, detail="切换认证方式时必须填写新的密码或私钥")
    _validate_auth(next_auth, data.get("secret"), creating=False)
    for key in ("name", "group_name", "host", "port", "username", "auth_type", "note"):
        if key in data:
            value = data[key]
            setattr(s, key, value.strip() if isinstance(value, str) else value)
    if data.get("secret"):
        s.secret_encrypted = encrypt_secret(data["secret"])
    if "passphrase" in data:
        s.passphrase_encrypted = (encrypt_secret(data["passphrase"])
                                  if data["passphrase"] else None)
    await audit(db, user.username, "terminal.session.update", "terminal_session",
                s.id, {"keys": sorted(data.keys())})
    await db.commit()
    await db.refresh(s)
    share_map = await _share_map_for(db, [s.id])
    return _serialize(s, user.id, {user.id: user.display_name or user.username}, share_map)


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: int,
                         user: User = Depends(require_permission("terminal:use")),
                         db: AsyncSession = Depends(get_db)):
    s = await _get_owned_session(db, user, session_id)
    # 先断开该会话的活跃终端连接（避免「会话已删但 shell 还活着」）
    await terminal_service.close_by_session(session_id, reason="会话已删除")
    await audit(db, user.username, "terminal.session.delete", "terminal_session",
                s.id, {"name": s.name, "host": "%s:%s" % (s.host, s.port)})
    # 清理分享关系（SQLite 外键级联默认关闭，显式删除）
    await db.execute(delete(terminal_session_shares).where(
        terminal_session_shares.c.session_id == session_id))
    await db.delete(s)
    await db.commit()
    return {"ok": True}


class SharesPayload(BaseModel):
    """分享对象用户 id 列表（整体替换）；空列表 = 取消全部分享。"""
    user_ids: list = Field(default_factory=list)


@router.put("/sessions/{session_id}/shares")
async def update_shares(session_id: int, req: SharesPayload,
                        user: User = Depends(require_permission("terminal:use")),
                        db: AsyncSession = Depends(get_db)):
    """设置会话分享对象（仅 owner）。被分享者可见可连，不可改删/再分享。
    不能分享给自己；目标用户须存在。凭据不随分享外泄（始终不出接口）。"""
    s = await _get_owned_session(db, user, session_id)
    # 去重 + 剔除自己 + 转 int
    try:
        ids = sorted({int(x) for x in req.user_ids})
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="分享对象参数无效")
    ids = [i for i in ids if i != user.id]
    if ids:
        found = set((await db.execute(
            select(User.id).where(User.id.in_(ids))
        )).scalars())
        missing = sorted(set(ids) - found)
        if missing:
            raise HTTPException(status_code=422,
                                detail="用户不存在：%s" % ", ".join(map(str, missing)))
    await db.execute(delete(terminal_session_shares).where(
        terminal_session_shares.c.session_id == session_id))
    if ids:
        await db.execute(terminal_session_shares.insert(),
                         [{"session_id": session_id, "user_id": i} for i in ids])
    await audit(db, user.username, "terminal.session.share", "terminal_session",
                s.id, {"name": s.name, "shared_with": ids})
    await db.commit()
    share_map = await _share_map_for(db, [s.id])
    return _serialize(s, user.id, {user.id: user.display_name or user.username}, share_map)


# ══════════════════════════════════════════════════════════════════
# SSH WebSocket 通道
#
# 协议约定（与前端 utils/terminal-connection.js 严格对齐）：
#   文本帧 = JSON 控制消息；二进制帧 = 终端 I/O（浏览器侧恒 UTF-8；
#   远端非 UTF-8 字符集由服务端按会话 encoding 增量转码）。
#   客户端 → 服务端：
#     {type:"auth", token, session_id, cols, rows, encoding?, keepalive?}  首帧鉴权
#     {type:"hostkey_confirm", trust:bool}           首连指纹确认
#     {type:"resize", cols, rows}                    窗口尺寸同步远端 PTY
#     {type:"encoding", encoding}                    会话中途切换字符集
#     {type:"keepalive", interval}                   会话中途调整 SSH 心跳（秒，0=关）
#     {type:"auth_refresh", token}                   活动心跳续期后同步新 token
#     {type:"ping", t}                               延迟探测
#     二进制帧                                        键盘输入（UTF-8）
#   服务端 → 客户端：
#     {type:"hostkey", fingerprint, ...} / {type:"ready", ..., encoding}
#     {type:"encoding", encoding}                    字符集切换确认
#     {type:"keepalive", interval}                   SSH 心跳间隔确认（钳制后生效值）
#     {type:"pong", t} / {type:"exit", code, detail} / {type:"error", code, detail}
#     二进制帧                                        终端输出（UTF-8）
#
# 鉴权说明：TransportCrypto / AuthMiddleware 均为 http-only，WS 穿透；
# 本端点自行完成 Origin 同源校验 + decode_token + terminal:use 权限复检。
# ══════════════════════════════════════════════════════════════════

AUTH_FRAME_TIMEOUT = 10  # 首帧鉴权等待（秒）


def _unwrap_ws_token(msg: dict) -> str:
    """auth / auth_refresh 帧取 token：带 enc_key 走信封解密（与 HTTP
    X-Enc-Token 同款线格式），无信封则按明文兼容（测试 / 运维脚本口径，
    与 TransportCryptoMiddleware「无 X-Enc-Key 原样放行」一致）。"""
    token = msg.get("token") or ""
    if msg.get("enc_key"):
        from core.transport_crypto import AAD_TOKEN, open_sealed, unwrap_aes_key
        aes_key = unwrap_aes_key(msg["enc_key"])
        token = open_sealed(
            aes_key, msg.get("token_iv") or "", token, AAD_TOKEN
        ).decode("utf-8")
    return token


async def _ws_error(ws: WebSocket, code: str, detail: str, close_code: int = 4400):
    """尽力发送 error 帧后关闭（WS 可能已断，全部兜异常）。"""
    try:
        await ws.send_json({"type": "error", "code": code, "detail": detail})
    except Exception:
        pass
    try:
        await ws.close(code=close_code)
    except Exception:
        pass


def _clamp_pty(cols, rows):
    try:
        cols = max(2, min(500, int(cols)))
    except (TypeError, ValueError):
        cols = 80
    try:
        rows = max(2, min(200, int(rows)))
    except (TypeError, ValueError):
        rows = 24
    return cols, rows


@router.websocket("/ws")
async def terminal_ws(websocket: WebSocket):
    # Origin 同源校验：浏览器必带 Origin；非浏览器客户端可缺省。
    # 跨站页面发起的 WS 劫持（CSWSH）在此拦截。
    origin = websocket.headers.get("origin")
    host_header = websocket.headers.get("host", "")
    if origin and urlparse(origin).netloc != host_header:
        await websocket.close(code=4403)
        return
    await websocket.accept()

    conn = None
    close_reason = "连接已关闭"
    try:
        # ── 首帧鉴权 ────────────────────────────────────────────────
        try:
            raw = await asyncio.wait_for(
                websocket.receive_text(), timeout=AUTH_FRAME_TIMEOUT)
            msg = json.loads(raw)
        except asyncio.TimeoutError:
            await _ws_error(websocket, "auth_timeout", "鉴权超时，请重新连接", 4401)
            return
        except Exception:
            await _ws_error(websocket, "auth_invalid", "鉴权消息格式无效", 4401)
            return
        if not isinstance(msg, dict) or msg.get("type") != "auth":
            await _ws_error(websocket, "auth_invalid", "首帧必须为 auth 鉴权消息", 4401)
            return
        try:
            token = _unwrap_ws_token(msg)
        except Exception:
            await _ws_error(websocket, "auth_invalid", "鉴权令牌解密失败", 4401)
            return
        try:
            payload = decode_token(token)
        except Exception:
            await _ws_error(websocket, "auth_expired", "登录已过期或认证无效，请重新登录", 4401)
            return
        username = payload.get("sub")
        if not username:
            await _ws_error(websocket, "auth_invalid", "无效的认证信息", 4401)
            return

        # ── 用户 / 权限 / 会话归属复检 ──────────────────────────────
        async with SessionLocal() as db:
            user = (await db.execute(
                select(User).where(User.username == username)
            )).scalar_one_or_none()
            if user is None:
                await _ws_error(websocket, "auth_invalid", "用户不存在或已被删除", 4401)
                return
            perms = await get_user_permissions(db, user)
            # terminal:use 不走超管旁路：admin 也须显式授权（get_user_permissions
            # 对超管返回「全集 - NO_AUTO_GRANT + 实际授予的高危码」）
            if "terminal:use" not in perms:
                await _ws_error(websocket, "forbidden",
                                "没有权限：需要「使用 Web 终端」权限", 4403)
                return
            try:
                session_id = int(msg.get("session_id"))
            except (TypeError, ValueError):
                await _ws_error(websocket, "bad_session", "会话参数无效", 4400)
                return
            # owner 本人或被分享者均可连接（凭据由服务端解密代用，不出接口）
            access_cond = await _accessible_session_filter(user.id)
            session_row = (await db.execute(
                select(TerminalSession).where(
                    TerminalSession.id == session_id, access_cond,
                )
            )).scalar_one_or_none()
            if session_row is None:
                await _ws_error(websocket, "bad_session", "会话不存在或已被删除", 4404)
                return
            # ORM 对象带出会话上下文后脱离 session 使用：只读标量列，安全
            db.expunge(session_row)

        if not load_settings().get("terminal_enabled", True):
            await _ws_error(websocket, "disabled", "Web 终端已被管理员停用", 4403)
            return

        cols, rows = _clamp_pty(msg.get("cols"), msg.get("rows"))
        encoding = normalize_encoding(msg.get("encoding"))
        client_ip = websocket.client.host if websocket.client else None

        # ── SSH 建立（含主机密钥 TOFU 交互）────────────────────────
        try:
            conn = await terminal_service.open_connection(
                websocket, user, session_row, token, cols, rows, client_ip,
                encoding=encoding, keepalive=msg.get("keepalive", 0))
        except TerminalError as e:
            await _ws_error(websocket, e.code, e.detail, 4400)
            return
        except Exception as e:
            await _ws_error(websocket, "connect", "SSH 连接失败：%s" % e, 4400)
            return

        # ── 主循环：二进制=输入，文本=控制 ─────────────────────────
        while True:
            message = await websocket.receive()
            mtype = message.get("type")
            if mtype == "websocket.disconnect":
                close_reason = "浏览器已断开"
                break
            data = message.get("bytes")
            if data:
                await conn.send_input(data)
                continue
            text = message.get("text")
            if not text:
                continue
            try:
                ctrl = json.loads(text)
            except Exception:
                continue  # 非 JSON 文本帧忽略（输入一律走二进制）
            if not isinstance(ctrl, dict):
                continue
            ctype = ctrl.get("type")
            if ctype == "resize":
                c, r = _clamp_pty(ctrl.get("cols"), ctrl.get("rows"))
                conn.resize(c, r)
            elif ctype == "encoding":
                # 字符集切换：回 ack 帧确认生效值（非法值回退 UTF-8）
                enc = conn.set_encoding(ctrl.get("encoding"))
                try:
                    await websocket.send_json({"type": "encoding", "encoding": enc})
                except Exception:
                    break
            elif ctype == "keepalive":
                # SSH 心跳调整：回 ack 帧确认钳制后的生效间隔（0=关）
                interval = conn.set_keepalive(ctrl.get("interval"))
                try:
                    await websocket.send_json({"type": "keepalive", "interval": interval})
                except Exception:
                    break
            elif ctype == "ping":
                conn.touch()
                try:
                    await websocket.send_json({"type": "pong", "t": ctrl.get("t")})
                except Exception:
                    break
            elif ctype == "auth_refresh":
                try:
                    new_token = _unwrap_ws_token(ctrl)
                    refresh_payload = decode_token(new_token)
                    if refresh_payload.get("sub") == username:
                        conn.update_token(new_token)
                except Exception:
                    pass  # 无效续期帧忽略：watchdog 仍按旧 token 到期收尾
    except WebSocketDisconnect:
        close_reason = "浏览器已断开"
    except Exception as e:
        close_reason = "连接异常：%s" % e
    finally:
        if conn is not None:
            await conn.close(close_reason)
        else:
            try:
                await websocket.close()
            except Exception:
                pass