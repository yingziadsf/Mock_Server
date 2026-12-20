from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import (
    session_started_at_from,
    create_access_token,
    get_current_user,
    get_token_payload,
    get_user_permissions,
    get_user_role_names,
    idle_timeout_seconds,
    is_superadmin,
)
from core import transport_crypto
from core.database import get_db
from core.rate_limit import SlidingWindowLimiter
from core.security import hash_password, verify_password
from models.user import User

router = APIRouter()

# ── 登录失败限流（S20）────────────────────────────────────────────────
# 内存滑动窗口（core/rate_limit，与 TCP 代理认证共用）：5 分钟内失败 ≥5 次 →
# 锁 10 分钟（429）；登录成功清零。key = username.lower()|client_ip。
# 假设 uvicorn 单进程部署（现网即单进程），多进程部署需换共享存储（Redis 等）
# ——届时只是换 core/rate_limit 的实现，调用方语义不变。
_LOGIN_FAIL_WINDOW = 300          # 统计窗口（秒）
_LOGIN_FAIL_THRESHOLD = 5         # 窗口内失败次数阈值
_LOGIN_LOCK_SECONDS = 600         # 锁定时长（秒）
_login_limiter = SlidingWindowLimiter(
    _LOGIN_FAIL_WINDOW, _LOGIN_FAIL_THRESHOLD, _LOGIN_LOCK_SECONDS)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else ""


def _login_rate_key(username: str, ip: str) -> str:
    return "%s|%s" % ((username or "").lower(), ip)


def _login_rate_check(username: str, ip: str) -> None:
    if not _login_limiter.check(_login_rate_key(username, ip)):
        raise HTTPException(
            status_code=429,
            detail="登录失败次数过多，请稍后再试")


def _login_rate_fail(username: str, ip: str) -> None:
    _login_limiter.record_failure(_login_rate_key(username, ip))


def _login_rate_ok(username: str, ip: str) -> None:
    _login_limiter.record_success(_login_rate_key(username, ip))


@router.get("/crypto-key")
async def crypto_key():
    """传输加密公钥自举（免认证——公钥本身就是公开信息）。

    前端用它做 RSA-OAEP 包裹每请求的 AES 密钥，见 core/transport_crypto.py。
    """
    return {"public_key_pem": transport_crypto.public_key_pem()}


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
async def login(req: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    ip = _client_ip(request)
    _login_rate_check(req.username, ip)  # 超阈值直接 429
    user = (await db.execute(
        select(User).where(User.username == req.username)
    )).scalar_one_or_none()
    if user is None or not verify_password(req.password, user.hashed_password):
        _login_rate_fail(req.username, ip)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    _login_rate_ok(req.username, ip)
    token, expires_in, idle_timeout = create_access_token(user.username)
    return {
        "access_token": token,
        "token_type": "bearer",
        # 本次 token 剩余有效秒数：临近会话绝对上限时会小于空闲超时
        "expires_in": expires_in,
        # 空闲超时（秒）：前端空闲计时器的唯一依据
        "idle_timeout": idle_timeout,
        # 强制改密标记（S9）：默认口令账号登录后必须先改密
        "must_change_password": bool(user.must_change_password),
    }


@router.post("/refresh")
async def refresh(
    user: User = Depends(get_current_user),
    payload: dict = Depends(get_token_payload),
):
    """活动心跳续期：仅在用户真实操作时由前端调用。

    用原 token 的 sat（会话起始时刻）重签，exp 顺延为新的「空闲截止」，
    但不会突破会话绝对上限。普通业务请求不续期——否则监控页 3s 轮询
    会把已离开的用户永远续命，空闲超时形同虚设。

    返回体与 /login 同构，前端用同一套逻辑覆盖本地 token。
    """
    token, expires_in, idle_timeout = create_access_token(
        user.username, session_started_at=session_started_at_from(payload)
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "idle_timeout": idle_timeout,
    }


@router.get("/me")
async def me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """当前用户信息：驱动右上角用户信息区（头像/名称/角色）与前端权限判断。"""
    perms = await get_user_permissions(db, user)
    role_names = await get_user_role_names(db, user)
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "avatar": user.avatar,
        "roles": role_names,
        "permissions": sorted(perms),
        "is_superadmin": is_superadmin(user),
        "must_change_password": bool(user.must_change_password),
        "created_at": user.created_at.isoformat(sep="T", timespec="seconds"),
    }


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


@router.post("/change-password")
async def change_password(req: ChangePasswordRequest,
                          user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    """自助改密（仅需登录，不要求 user:update）。

    校验当前密码后改密并清除强制改密标记。与 PUT /users/{id} 的区别：
    本接口供用户改自己的密码（含强制改密流程），无需 user:update 权限。
    """
    if not verify_password(req.current_password, user.hashed_password):
        raise HTTPException(status_code=403, detail="当前密码校验失败")
    if len(req.new_password) < 6:
        raise HTTPException(status_code=422, detail="新密码至少 6 位")
    if req.new_password == req.current_password:
        raise HTTPException(status_code=422, detail="新密码不能与当前密码相同")
    user.hashed_password = hash_password(req.new_password)
    user.must_change_password = False
    await db.commit()
    return {"message": "密码修改成功"}
