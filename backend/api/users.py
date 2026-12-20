"""用户管理 API：用户 CRUD、角色分配、直接授权、头像上传。

权限约定（core/permissions.py）：
  - 列表/详情：拥有任一 user:* 权限即可（进入用户管理页的门槛）
  - 新增/修改/删除：分别需要 user:create / user:update / user:delete
  - 头像上传/移除：跟随 user:update
安全防护：
  - 不能删除当前登录账号自己；
  - 不能删除超级管理员（默认 admin）；
  - 用户编码 username 创建后不可修改（JWT sub 以它签发）。
"""
import re
from pathlib import Path
from typing import Dict, List, Optional, Set

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import (
    ensure_grantable_permissions, ensure_grantable_roles, is_superadmin,
    require_permission,
)
from core.config import DATA_DIR, DEFAULT_ADMIN_USERNAME
from core.database import get_db
from core.permissions import PERMISSIONS
from core.security import hash_password, verify_password
from models.user import Role, User, role_permissions, user_permissions, user_roles
from services import time_client
from services.audit import audit

router = APIRouter()

# 头像存储：data/avatars/，经 main.py 挂载为 /mock/mock_server/avatars/
AVATAR_DIR = DATA_DIR / "avatars"
AVATAR_URL_PREFIX = "/mock/mock_server/avatars"
ALLOWED_IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
}
MAX_AVATAR_SIZE = 2 * 1024 * 1024  # 2MB
UPLOAD_CHUNK_SIZE = 64 * 1024      # 分块读取，避免大文件全量进内存


def _sniff_image_magic(data: bytes) -> Optional[str]:
    """纯 Python 魔数嗅探，返回 content-type；无法识别返回 None。

    不用 imghdr（CPython 3.13 已移除，而 master 分支跑 py3.13）。
    支持 PNG / JPEG / GIF / WEBP(RIFF....WEBP) / BMP。
    """
    if not data or len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:2] == b"BM":
        return "image/bmp"
    return None

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{2,50}$")

# 进入用户管理页（拉列表）的门槛权限
USER_MANAGE_PERMS = ["user:create", "user:update", "user:delete"]


# ── 序列化（批量，避免 N+1） ────────────────────────────────────────
async def _serialize_users(db: AsyncSession, users: List[User]) -> List[dict]:
    ids = [u.id for u in users]
    user_roles_map: Dict[int, List[int]] = {}
    role_name_map: Dict[int, str] = {}
    if ids:
        rows = (await db.execute(
            select(user_roles.c.user_id, user_roles.c.role_id, Role.name)
            .join(Role, Role.id == user_roles.c.role_id)
            .where(user_roles.c.user_id.in_(ids))
            .order_by(Role.id)
        )).all()
        for uid, rid, name in rows:
            user_roles_map.setdefault(uid, []).append(rid)
            role_name_map[rid] = name
    all_role_ids = list(role_name_map.keys())
    role_perms_map: Dict[int, List[str]] = {}
    if all_role_ids:
        rows = (await db.execute(
            select(role_permissions.c.role_id, role_permissions.c.permission)
            .where(role_permissions.c.role_id.in_(all_role_ids))
        )).all()
        for rid, perm in rows:
            role_perms_map.setdefault(rid, []).append(perm)
    direct_map: Dict[int, List[str]] = {}
    if ids:
        rows = (await db.execute(
            select(user_permissions.c.user_id, user_permissions.c.permission)
            .where(user_permissions.c.user_id.in_(ids))
        )).all()
        for uid, perm in rows:
            direct_map.setdefault(uid, []).append(perm)

    items = []
    for u in users:
        rids = user_roles_map.get(u.id, [])
        perms: Set[str] = set()
        for rid in rids:
            perms.update(role_perms_map.get(rid, []))
        direct = sorted(direct_map.get(u.id, []))
        perms.update(direct)
        items.append({
            "id": u.id,
            "username": u.username,
            "display_name": u.display_name,
            "avatar": u.avatar,
            "roles": [role_name_map[rid] for rid in rids],
            "role_ids": rids,
            "permissions": sorted(perms),
            "direct_permissions": direct,
            "is_superadmin": is_superadmin(u),
            "created_at": u.created_at.isoformat(sep="T", timespec="seconds"),
        })
    return items


async def _serialize_one(db: AsyncSession, user: User) -> dict:
    return (await _serialize_users(db, [user]))[0]


# ── 校验工具 ────────────────────────────────────────────────────────
def _validate_username(username: str) -> str:
    username = username.strip()
    if not USERNAME_PATTERN.match(username):
        raise HTTPException(status_code=422,
                            detail="用户编码需为 2-50 位字母、数字、下划线或中划线")
    return username


def _validate_permission_codes(codes: List[str]) -> List[str]:
    invalid = [c for c in codes if c not in PERMISSIONS]
    if invalid:
        raise HTTPException(status_code=422, detail=f"未知权限编码：{', '.join(invalid)}")
    return sorted(set(codes))


async def _validate_role_ids(db: AsyncSession, role_ids: List[int]) -> List[int]:
    if not role_ids:
        return []
    found = (await db.execute(
        select(Role.id).where(Role.id.in_(role_ids))
    )).scalars().all()
    missing = set(role_ids) - set(found)
    if missing:
        raise HTTPException(status_code=422, detail=f"角色不存在：{', '.join(map(str, sorted(missing)))}")
    return sorted(set(role_ids))


async def _sync_user_roles(db: AsyncSession, user: User, role_ids: List[int]):
    await db.execute(delete(user_roles).where(user_roles.c.user_id == user.id))
    if role_ids:
        await db.execute(user_roles.insert(),
                         [{"user_id": user.id, "role_id": rid} for rid in role_ids])


async def _sync_user_permissions(db: AsyncSession, user: User, perms: List[str]):
    await db.execute(delete(user_permissions).where(user_permissions.c.user_id == user.id))
    if perms:
        await db.execute(user_permissions.insert(),
                         [{"user_id": user.id, "permission": p} for p in perms])


def _delete_avatar_file(avatar_url: Optional[str]):
    """删除头像物理文件（失败静默——文件缺失不阻塞数据操作）。"""
    if not avatar_url or not avatar_url.startswith(AVATAR_URL_PREFIX):
        return
    name = avatar_url.rsplit("/", 1)[-1]
    # 只清理本目录内的文件名，防止路径注入
    if not re.match(r"^u\d+_[A-Za-z0-9]+\.[A-Za-z0-9]+$", name):
        return
    try:
        Path(AVATAR_DIR, name).unlink(missing_ok=True)
    except OSError:
        pass


# ── 用户 CRUD ───────────────────────────────────────────────────────
@router.get("")
async def list_users(page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=200),
                     keyword: Optional[str] = None, db: AsyncSession = Depends(get_db),
                     _user: User = Depends(require_permission(USER_MANAGE_PERMS))):
    query = select(User)
    count_query = select(func.count(User.id))
    if keyword:
        like = f"%{keyword}%"
        cond = or_(User.username.like(like), User.display_name.like(like))
        query = query.where(cond)
        count_query = count_query.where(cond)
    total = (await db.execute(count_query)).scalar() or 0
    rows = (await db.execute(
        query.order_by(User.id).offset((page - 1) * size).limit(size)
    )).scalars().all()
    return {"total": total, "page": page, "size": size,
            "items": await _serialize_users(db, list(rows))}


class UserCreatePayload(BaseModel):
    username: str
    password: str
    display_name: Optional[str] = None
    role_ids: List[int] = []
    direct_permissions: List[str] = []


@router.post("")
async def create_user(payload: UserCreatePayload, db: AsyncSession = Depends(get_db),
                      _user: User = Depends(require_permission("user:create"))):
    username = _validate_username(payload.username)
    if len(payload.password) < 6:
        raise HTTPException(status_code=422, detail="密码至少 6 位")
    exists = (await db.execute(
        select(func.count(User.id)).where(User.username == username)
    )).scalar()
    if exists:
        raise HTTPException(status_code=422, detail=f"用户编码 {username} 已存在")
    role_ids = await _validate_role_ids(db, payload.role_ids)
    perms = _validate_permission_codes(payload.direct_permissions)
    # 提权防护：非超管只能授出自己拥有的权限/角色（S6 权限子集约束）
    await ensure_grantable_permissions(db, _user, perms)
    await ensure_grantable_roles(db, _user, role_ids)

    display_name = (payload.display_name or "").strip() or None
    if display_name and len(display_name) > 50:
        raise HTTPException(status_code=422, detail="用户名称不能超过 50 个字符")
    user = User(username=username, hashed_password=hash_password(payload.password),
                display_name=display_name, created_at=time_client.get_now())
    db.add(user)
    await db.flush()
    await _sync_user_roles(db, user, role_ids)
    await _sync_user_permissions(db, user, perms)
    await audit(db, _user.username, "user.create", "user", user.id,
                {"username": username, "role_ids": role_ids, "permissions": perms})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=422, detail=f"用户编码 {username} 已存在")
    await db.refresh(user)
    return await _serialize_one(db, user)


class UserUpdatePayload(BaseModel):
    display_name: Optional[str] = None
    password: Optional[str] = None
    # 修改自己的密码时必填（防会话被盗后静默改密）
    current_password: Optional[str] = None
    # None = 不修改；[] = 清空
    role_ids: Optional[List[int]] = None
    direct_permissions: Optional[List[str]] = None


@router.put("/{user_id}")
async def update_user(user_id: int, payload: UserUpdatePayload,
                      db: AsyncSession = Depends(get_db),
                      current: User = Depends(require_permission("user:update"))):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")

    # 超管目标保护：仅超管本人可改（含改密）。持有 user:update 的普通
    # 管理员不能改超管账号 —— 否则可直接改掉 admin 口令接管系统。
    if is_superadmin(user) and not is_superadmin(current):
        raise HTTPException(status_code=403, detail="超级管理员账号仅本人可修改")

    # 自我保护：非超管不能修改自己的角色/直接权限（防给自己提权）；
    # 超管（admin）允许自改——终端等高危码须 admin 在用户管理给自己显式添加。
    # display_name / password 任何人可自改。
    if user.id == current.id and not is_superadmin(current) and (
            payload.role_ids is not None or payload.direct_permissions is not None):
        raise HTTPException(status_code=403, detail="不能修改自己的角色与直接权限")

    if payload.display_name is not None:
        display_name = payload.display_name.strip()
        if len(display_name) > 50:
            raise HTTPException(status_code=422, detail="用户名称不能超过 50 个字符")
        user.display_name = display_name or None
    if payload.password:
        if len(payload.password) < 6:
            raise HTTPException(status_code=422, detail="密码至少 6 位")
        # 修改自己的密码需验证当前密码（防会话被盗静默改密）
        if user.id == current.id:
            if not payload.current_password or not verify_password(
                    payload.current_password, user.hashed_password):
                raise HTTPException(status_code=403, detail="当前密码校验失败")
        user.hashed_password = hash_password(payload.password)
        user.must_change_password = False
    if payload.role_ids is not None:
        role_ids = await _validate_role_ids(db, payload.role_ids)
        await ensure_grantable_roles(db, current, role_ids)
        await _sync_user_roles(db, user, role_ids)
    if payload.direct_permissions is not None:
        perms = _validate_permission_codes(payload.direct_permissions)
        await ensure_grantable_permissions(db, current, perms)
        await _sync_user_permissions(db, user, perms)
    await audit(db, current.username, "user.update", "user", user.id,
                {"username": user.username,
                 "changed": [k for k, v in payload.dict().items() if v is not None]})
    await db.commit()
    await db.refresh(user)
    return await _serialize_one(db, user)


@router.delete("/{user_id}")
async def delete_user(user_id: int, db: AsyncSession = Depends(get_db),
                      current: User = Depends(require_permission("user:delete"))):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.id == current.id:
        raise HTTPException(status_code=403, detail="不能删除当前登录的账号")
    if is_superadmin(user):
        raise HTTPException(status_code=403, detail="超级管理员账号不允许删除")
    _delete_avatar_file(user.avatar)
    await db.execute(delete(user_roles).where(user_roles.c.user_id == user.id))
    await db.execute(delete(user_permissions).where(user_permissions.c.user_id == user.id))
    # 终端数据清理（SQLite 外键级联默认关闭，显式执行）：
    # 断开其拥有会话的活跃连接 → 删会话及其分享行 → 删其作为被分享者的分享行。
    from models.terminal import TerminalSession, terminal_session_shares
    from services.terminal_service import terminal_service
    owned_ids = list((await db.execute(
        select(TerminalSession.id).where(TerminalSession.user_id == user.id)
    )).scalars())
    for sid in owned_ids:
        await terminal_service.close_by_session(sid, reason="会话所有者已被删除")
    if owned_ids:
        await db.execute(delete(terminal_session_shares).where(
            terminal_session_shares.c.session_id.in_(owned_ids)))
        await db.execute(delete(TerminalSession).where(TerminalSession.id.in_(owned_ids)))
    await db.execute(delete(terminal_session_shares).where(
        terminal_session_shares.c.user_id == user.id))
    await audit(db, current.username, "user.delete", "user", user.id,
                {"username": user.username})
    await db.delete(user)
    await db.commit()
    return {"message": f"用户 {user.username} 已删除"}


# ── 头像 ────────────────────────────────────────────────────────────
@router.post("/{user_id}/avatar")
async def upload_avatar(user_id: int, file: UploadFile = File(...),
                        db: AsyncSession = Depends(get_db),
                        current: User = Depends(require_permission("user:update"))):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if is_superadmin(user) and not is_superadmin(current):
        raise HTTPException(status_code=403, detail="超级管理员账号仅本人可修改")
    content_type = (file.content_type or "").lower()
    ext = ALLOWED_IMAGE_TYPES.get(content_type)
    if ext is None:
        raise HTTPException(status_code=422,
                            detail="仅支持 PNG / JPG / GIF / WebP / BMP 格式图片")
    # S11：分块累计读取，超限即中止（不再 file.read() 全量进内存）
    chunks = []
    size = 0
    while True:
        chunk = await file.read(UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_AVATAR_SIZE:
            raise HTTPException(status_code=422, detail="头像图片不能超过 2MB")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=422, detail="上传的文件为空")
    # S26：魔数校验，防止伪造 content-type 上传非图片（如 HTML/SVG/脚本）
    sniffed = _sniff_image_magic(data)
    if sniffed is None:
        raise HTTPException(status_code=422, detail="文件内容不是有效的 PNG / JPG / GIF / WebP / BMP 图片")
    if sniffed != content_type:
        raise HTTPException(status_code=422, detail="文件实际格式与声明的 Content-Type 不一致")

    AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    _delete_avatar_file(user.avatar)  # 替换旧头像
    filename = f"u{user.id}_{time_client.epoch_ms()}{ext}"
    (AVATAR_DIR / filename).write_bytes(data)
    user.avatar = f"{AVATAR_URL_PREFIX}/{filename}"
    await audit(db, current.username, "user.avatar.upload", "user", user.id,
                {"username": user.username, "filename": filename, "size": len(data)})
    await db.commit()
    await db.refresh(user)
    return await _serialize_one(db, user)


@router.delete("/{user_id}/avatar")
async def remove_avatar(user_id: int, db: AsyncSession = Depends(get_db),
                        current: User = Depends(require_permission("user:update"))):
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if is_superadmin(user) and not is_superadmin(current):
        raise HTTPException(status_code=403, detail="超级管理员账号仅本人可修改")
    _delete_avatar_file(user.avatar)
    user.avatar = None
    await audit(db, current.username, "user.avatar.remove", "user", user.id,
                {"username": user.username})
    await db.commit()
    await db.refresh(user)
    return await _serialize_one(db, user)
