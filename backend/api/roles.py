"""角色管理 API：角色的增删改查与权限配置。

角色是权限的集合，用户可绑定多个角色（见 users.py）。
角色管理能力归属于「修改用户」权限（user:update）——
权限体系里没有独立的"角色管理"权限项，配置角色本质是在调整用户权限的来源。
删除角色会级联解除所有用户的绑定，不影响用户本身。
"""
from collections import defaultdict
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import ensure_grantable_permissions, is_superadmin, require_permission
from core.database import get_db
from core.permissions import PERMISSIONS
from models.user import Role, Role as RoleModel, role_permissions, user_roles
from services.audit import audit

router = APIRouter()

# 内置角色名（init_db 播种）：非超管不允许删除
BUILTIN_ROLE_NAME = "管理员"


async def _serialize_roles(db: AsyncSession, roles: List[Role]) -> List[dict]:
    rids = [r.id for r in roles]
    perm_map: Dict[int, List[str]] = defaultdict(list)
    count_map: Dict[int, int] = defaultdict(int)
    if rids:
        rows = (await db.execute(
            select(role_permissions.c.role_id, role_permissions.c.permission)
            .where(role_permissions.c.role_id.in_(rids))
        )).all()
        for rid, perm in rows:
            perm_map[rid].append(perm)
        rows = (await db.execute(
            select(user_roles.c.role_id, func.count(user_roles.c.user_id))
            .where(user_roles.c.role_id.in_(rids))
            .group_by(user_roles.c.role_id)
        )).all()
        for rid, cnt in rows:
            count_map[rid] = cnt
    return [{
        "id": r.id,
        "name": r.name,
        "description": r.description,
        "permissions": sorted(perm_map.get(r.id, [])),
        "user_count": count_map.get(r.id, 0),
        "created_at": r.created_at.isoformat(sep="T", timespec="seconds"),
    } for r in roles]


async def _sync_role_permissions(db: AsyncSession, role: Role, perms: List[str]):
    await db.execute(delete(role_permissions).where(role_permissions.c.role_id == role.id))
    if perms:
        await db.execute(role_permissions.insert(),
                         [{"role_id": role.id, "permission": p} for p in perms])


def _validate_payload(payload: "RolePayload"):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="角色名称不能为空")
    if len(name) > 50:
        raise HTTPException(status_code=422, detail="角色名称不能超过 50 个字符")
    invalid = [c for c in payload.permissions if c not in PERMISSIONS]
    if invalid:
        raise HTTPException(status_code=422, detail=f"未知权限编码：{', '.join(invalid)}")
    return name


@router.get("")
async def list_roles(db: AsyncSession = Depends(get_db),
                     _user=Depends(require_permission(["user:create", "user:update", "user:delete"]))):
    rows = (await db.execute(select(Role).order_by(Role.id))).scalars().all()
    return {"items": await _serialize_roles(db, list(rows))}


class RolePayload(BaseModel):
    name: str
    description: Optional[str] = None
    permissions: List[str] = []


@router.post("")
async def create_role(payload: RolePayload, db: AsyncSession = Depends(get_db),
                      current=Depends(require_permission("user:update"))):
    name = _validate_payload(payload)
    exists = (await db.execute(
        select(func.count(RoleModel.id)).where(RoleModel.name == name)
    )).scalar()
    if exists:
        raise HTTPException(status_code=422, detail=f"角色名称「{name}」已存在")
    # 提权防护：权限授予仅限超管，非超管即便持有 user:update 也不能给角色配任何权限（S6，权限严格化）
    await ensure_grantable_permissions(db, current, payload.permissions)
    description = (payload.description or "").strip() or None
    role = RoleModel(name=name, description=description)
    db.add(role)
    await db.flush()
    await _sync_role_permissions(db, role, sorted(set(payload.permissions)))
    await audit(db, current.username, "role.create", "role", role.id,
                {"name": name, "permissions": sorted(set(payload.permissions))})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=422, detail=f"角色名称「{name}」已存在")
    await db.refresh(role)
    return (await _serialize_roles(db, [role]))[0]


@router.put("/{role_id}")
async def update_role(role_id: int, payload: RolePayload,
                      db: AsyncSession = Depends(get_db),
                      current=Depends(require_permission("user:update"))):
    role = await db.get(RoleModel, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    name = _validate_payload(payload)
    dup = (await db.execute(
        select(func.count(RoleModel.id)).where(RoleModel.name == name, RoleModel.id != role_id)
    )).scalar()
    if dup:
        raise HTTPException(status_code=422, detail=f"角色名称「{name}」已存在")
    await ensure_grantable_permissions(db, current, payload.permissions)
    role.name = name
    role.description = (payload.description or "").strip() or None
    await _sync_role_permissions(db, role, sorted(set(payload.permissions)))
    await audit(db, current.username, "role.update", "role", role.id,
                {"name": name, "permissions": sorted(set(payload.permissions))})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=422, detail=f"角色名称「{name}」已存在")
    await db.refresh(role)
    return (await _serialize_roles(db, [role]))[0]


@router.delete("/{role_id}")
async def delete_role(role_id: int, db: AsyncSession = Depends(get_db),
                      current=Depends(require_permission("user:update"))):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    if role.name == BUILTIN_ROLE_NAME and not is_superadmin(current):
        raise HTTPException(status_code=403, detail="内置「管理员」角色仅超级管理员可删除")
    await db.execute(delete(user_roles).where(user_roles.c.role_id == role_id))
    await db.execute(delete(role_permissions).where(role_permissions.c.role_id == role_id))
    await audit(db, current.username, "role.delete", "role", role.id,
                {"name": role.name})
    await db.delete(role)
    await db.commit()
    return {"message": f"角色「{role.name}」已删除，相关用户绑定已解除"}
