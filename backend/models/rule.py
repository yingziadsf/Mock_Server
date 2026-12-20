from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from services import time_client


class MockRule(Base):
    __tablename__ = "mock_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    response_type: Mapped[str] = mapped_column(String(20), nullable=False)  # STATIC / SCRIPT
    static_body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    script_content: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    script_timeout: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=5)
    sandbox_config: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON
    response_variables: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON
    response_template: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    response_format: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, default=None)
    chaos_config: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON
    # 接口详情（第五十五批）：接口说明 / 请求参数 / 响应参数 / 响应示例（JSON，纯文档元数据，不参与 mock 执行）
    api_detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=time_client.get_now, onupdate=time_client.get_now, nullable=False)
