from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Table
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from services import time_client

# 用户-角色关联（多对多）。SQLite 默认不启用外键级联，
# 删除时的关联清理由 API 层显式执行，ondelete 仅作声明。
user_roles = Table(
    "user_roles",
    Base.metadata,
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", Integer, ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
)

# 角色-权限关联：permission 直接存权限编码（log:delete 等），
# 不为 6 个固定权限单建权限表——权限字典见 core/permissions.py。
role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", Integer, ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission", String(50), primary_key=True),
)

# 用户直接权限（不经角色），与角色权限取并集作为用户最终权限
user_permissions = Table(
    "user_permissions",
    Base.metadata,
    Column("user_id", Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("permission", String(50), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    # 用户名称（展示名）：为空时前端回退展示用户编码 username
    display_name: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    # 头像 URL（/mock/mock_server/avatars/xxx.png）；为空时前端用名称首词生成文字头像
    avatar: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # 强制改密标记：默认口令播种的账号登录后必须改密（S9）
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=time_client.get_now, nullable=False)


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=time_client.get_now, nullable=False)
