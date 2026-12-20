"""操作审计日志（S29）：记录谁在什么时候对什么做了什么。

与 request_logs（请求流量日志）互补——本表只记「管理面写操作」。
保留策略复用 log_retention_days（services/log_collector.py 统一清理）。
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from services import time_client


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=time_client.get_now, nullable=False)
    # 操作者用户名（username，JWT sub）；删除后仍保留原名
    actor: Mapped[str] = mapped_column(String(50), nullable=False)
    # 动作码，如 user.create / user.update / rule.delete / settings.update / package.upload
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    # 目标类型：user / role / rule / log / settings / package
    target_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # 目标标识：数值 id 的字符串形式，或包文件名；无目标（如清空日志）可为空
    target_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # 细节（JSON 字符串：改动摘要 / 数量等；不含敏感原文）
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
