"""JWT 认证 + RBAC 权限解析

权限模型：
  用户最终权限 = 角色权限 ∪ 用户直接权限；
  超级管理员（默认 admin 账号，见 config.DEFAULT_ADMIN_USERNAME）
  拥有全部权限，防止权限配置把系统锁死；但高危码 terminal:use 例外——
  超管也须被显式授予才能使用 Web 终端（见 NO_AUTO_GRANT / get_user_permissions）。
  权限授予（直接授权 / 角色分配）仅限超管操作，可给自己和他人添加。

会话模型（滑动窗口 + 空闲超时）：
  Token payload：{sub, iat, sat, exp}
    sub  用户名
    iat  本次 token 签发时刻
    sat  会话起始时刻（登录时刻；续期时原值透传，不重置）
    exp  min(iat + 空闲超时, sat + 绝对上限)
  只有前端「活动心跳」（POST /auth/refresh）会重新签发 token 推进 exp；
  普通业务请求只做校验、不续期——否则监控页 3s 轮询会把离开的用户永远续命。
  因此 exp 恒等于「最后一次用户操作 + 空闲超时」，服务端无需任何会话状态。
"""
from calendar import timegm
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import (
    DEFAULT_ADMIN_USERNAME,
    JWT_ALGORITHM,
    JWT_EXPIRE_HOURS,
    JWT_IDLE_MINUTES,
    JWT_SECRET,
)
from .database import get_db
from .permissions import PERMISSIONS
from models.user import Role, User, role_permissions, user_permissions, user_roles
from services import time_client


def idle_timeout_seconds() -> int:
    """空闲超时（秒）：前端空闲计时器的唯一依据，随登录/续期响应下发。"""
    return JWT_IDLE_MINUTES * 60


def _build_payload(username: str, session_started_at: datetime) -> dict:
    now = time_client.get_utc_now()
    idle_deadline = now + timedelta(minutes=JWT_IDLE_MINUTES)
    absolute_deadline = session_started_at + timedelta(hours=JWT_EXPIRE_HOURS)
    return {
        "sub": username,
        "iat": now,
        # 注意：一律用 timegm(utctimetuple()) 换算成 epoch，不能用 .timestamp()——
        # 后者把 naive datetime 当本地时间，在 UTC+8 下会偏 -8 小时，
        # 与 PyJWT 内部（同样按 UTC 解释 naive datetime）不同源，
        # 会让绝对上限从 24h 缩水成 16h。
        "sat": timegm(session_started_at.utctimetuple()),
        "exp": min(idle_deadline, absolute_deadline),
    }


def create_access_token(username: str, session_started_at: Optional[datetime] = None) -> Tuple[str, int, int]:
    """签发 token。session_started_at 传 None 表示新会话（登录），传原 sat 表示续期。

    返回 (token, expires_in, idle_timeout)：
      expires_in   token 剩余有效秒数（临近绝对上限时会小于空闲超时）
      idle_timeout 空闲超时秒数，前端空闲计时器的唯一依据
    """
    if session_started_at is None:
        session_started_at = time_client.get_utc_now()
    payload = _build_payload(username, session_started_at)
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
    # 用 payload 内的 iat/exp 相减而不是再取一次 utcnow()，
    # 否则会被微秒级延迟截断成 299（非确定性，测试断言无法稳定）
    expires_in = max(1, int((payload["exp"] - payload["iat"]).total_seconds()))
    return token, expires_in, idle_timeout_seconds()


def decode_token(token: str) -> dict:
    """校验签名 + 时间有效性。

    必须禁用 PyJWT 自带的时间校验（verify_exp/verify_iat/verify_nbf），
    因为它内部永远用 datetime.utcnow() 与我们的 time_client 修正时钟不是同一个源；
    一旦时间服务与本机时钟有偏差，PyJWT 就会抛 ImmatureSignatureError/ExpiredSignatureError。
    改为签完名后**手动用 time_client 时钟比对 exp**，保证签发/校验都用同一套权威时间。
    """
    # verify_exp=False / verify_iat=False / verify_nbf=False：只校验签名与 iss/aud 等
    try:
        payload = jwt.decode(
            token, JWT_SECRET, algorithms=[JWT_ALGORITHM],
            options={"verify_exp": False, "verify_iat": False, "verify_nbf": False},
        )
    except jwt.InvalidTokenError:
        # 签名错误 / 结构错误等 —— 这些在禁用时间校验后仍会抛
        raise

    # 手动校验 exp：用 time_client 的权威时间（不是 datetime.utcnow()）
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)):
        # 老 token 或 token 结构异常 —— 视为无效
        raise jwt.ExpiredSignatureError("token 缺失有效 exp")
    # time_client 修正时钟 → epoch（与 exp 的 timegm 换算同源）
    now_epoch = timegm(time_client.get_utc_now().utctimetuple())
    if exp < now_epoch:
        raise jwt.ExpiredSignatureError(
            "token 已过期 exp={} now={} (offset={:+.2f}s)".format(
                exp, now_epoch, _offset_debug()
            )
        )
    return payload


def _offset_debug() -> float:
    """当前 time_client 时钟偏移（调试用）；无法获取返回 0。"""
    try:
        import services.time_client as _tc  # 运行时读最新值
        return _tc._offset_seconds
    except Exception:
        return 0.0


def session_started_at_from(payload: dict) -> datetime:
    """取会话起始时刻；老 token（改版前签发，无 sat/iat）回退为当前时刻。"""
    sat = payload.get("sat")
    if isinstance(sat, (int, float)):
        return datetime.utcfromtimestamp(sat)
    iat = payload.get("iat")
    if isinstance(iat, (int, float)):
        return datetime.utcfromtimestamp(iat)
    return time_client.get_utc_now()


def classify_expiry(token: str) -> str:
    """区分过期原因：受空闲超时约束 → idle，受绝对上限约束 → absolute。"""
    try:
        payload = jwt.decode(
            token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False}
        )
    except jwt.InvalidTokenError:
        return "invalid"
    exp = payload.get("exp")
    sat = payload.get("sat")
    if not isinstance(exp, (int, float)) or not isinstance(sat, (int, float)):
        return "idle"
    return "absolute" if exp >= sat + JWT_EXPIRE_HOURS * 3600 else "idle"


def expiry_error(token: str) -> Tuple[str, str]:
    """已过期 token 的 (提示文案, X-Auth-Error 取值)。

    AuthMiddleware 与 get_token_payload 共用，保证两层 401 的文案与
    分类头完全一致——前端靠 X-Auth-Error 区分「空闲踢出」与「到达绝对上限」。
    """
    if classify_expiry(token) == "absolute":
        return (
            f"登录已超过最长有效期（{JWT_EXPIRE_HOURS} 小时），请重新登录",
            "absolute_timeout",
        )
    return (
        f"超过 {JWT_IDLE_MINUTES} 分钟未操作，登录已失效，请重新登录",
        "idle_timeout",
    )


async def get_token_payload(request: Request) -> dict:
    """解析并校验 Authorization 头，返回已验签（含 exp 校验）的 payload。"""
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="未提供有效的认证信息")
    token = auth_header[7:]
    try:
        return decode_token(token)
    except jwt.ExpiredSignatureError:
        detail, code = expiry_error(token)
        raise HTTPException(status_code=401, detail=detail, headers={"X-Auth-Error": code})
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="无效的认证信息")


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """从 Authorization: Bearer <token> 解析当前用户（返回 ORM 对象），失败抛 401"""
    payload = await get_token_payload(request)
    username = payload.get("sub")
    if not username:
        raise HTTPException(status_code=401, detail="无效的认证信息")
    user = (await db.execute(
        select(User).where(User.username == username)
    )).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=401, detail="用户不存在或已被删除")
    return user


def is_superadmin(user: User) -> bool:
    """超级管理员：默认 admin 账号，天然拥有全部权限且不可被删除。"""
    return user.username == DEFAULT_ADMIN_USERNAME


async def get_granted_permissions(db: AsyncSession, user: User) -> Set[str]:
    """用户「实际被授予」的权限 = 角色权限 ∪ 直接权限，不含任何超管旁路。

    终端等高危能力按本口径校验：超级管理员（admin）也必须被显式授予
    terminal:use 才能使用，防止默认账号天然持有真实 SSH shell 通道。
    """
    role_ids = select(user_roles.c.role_id).where(user_roles.c.user_id == user.id)
    perms: Set[str] = set(
        (await db.execute(
            select(role_permissions.c.permission).where(role_permissions.c.role_id.in_(role_ids))
        )).scalars()
    )
    perms.update((await db.execute(
        select(user_permissions.c.permission).where(user_permissions.c.user_id == user.id)
    )).scalars())
    return perms


# 超管也不自动持有的权限码：高危能力须显式授权（含 admin 本人）。
# terminal:use 是真实 SSH shell 通道，不经脚本沙箱，默认不下放给任何账号，
# 由 admin 在「用户管理」里给自己/他人显式添加后方可使用。
NO_AUTO_GRANT = {"terminal:use"}


async def get_user_permissions(db: AsyncSession, user: User) -> Set[str]:
    """用户有效权限：普通用户 = 角色 ∪ 直接权限；超管 = 全集，但
    NO_AUTO_GRANT 中的高危码（terminal:use）仍须实际授予才计入。

    这样 /auth/me、require_permission、前端菜单三处口径一致：
    admin 未被授予 terminal:use 时，菜单不显示终端、接口与 WS 一律 403。
    """
    granted = await get_granted_permissions(db, user)
    if is_superadmin(user):
        return (set(PERMISSIONS) - NO_AUTO_GRANT) | (granted & NO_AUTO_GRANT)
    return granted


async def get_user_role_names(db: AsyncSession, user: User) -> List[str]:
    rows = (await db.execute(
        select(Role.name)
        .join(user_roles, user_roles.c.role_id == Role.id)
        .where(user_roles.c.user_id == user.id)
        .order_by(Role.id)
    )).scalars()
    return list(rows)


async def ensure_grantable_permissions(db: AsyncSession, current: User, codes) -> None:
    """权限授予仅限超级管理员（admin）：可给自己和他人添加任意权限。

    非超管即使持有 user:update 也不能授予任何权限（防提权 / 防把高危的
    terminal:use 自行下放）。空集合 = 不授予，放行（如新建无权限用户）。
    """
    if is_superadmin(current):
        return
    if codes:
        raise HTTPException(
            status_code=403,
            detail="仅超级管理员（admin）可授予权限，不能给自己或他人添加权限")


async def ensure_grantable_roles(db: AsyncSession, current: User, role_ids) -> None:
    """角色分配仅限超级管理员（admin）：角色是权限集合，分配角色等同授予权限。"""
    if is_superadmin(current) or not role_ids:
        return
    raise HTTPException(
        status_code=403,
        detail="仅超级管理员（admin）可分配角色")


def require_permission(codes):
    """API 权限依赖工厂：codes 传单个编码或编码列表（列表=任一满足即可）。

    用法：
        user = Depends(require_permission("rule:delete"))
        user = Depends(require_permission(["user:create", "user:update"]))
    """
    if isinstance(codes, str):
        codes = [codes]

    async def checker(user: User = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> User:
        perms = await get_user_permissions(db, user)
        if not any(code in perms for code in codes):
            labels = "、".join(PERMISSIONS.get(code, code) for code in codes)
            raise HTTPException(status_code=403, detail=f"没有权限：需要「{labels}」权限")
        return user

    return checker
