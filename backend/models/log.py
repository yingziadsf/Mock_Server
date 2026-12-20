from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from services import time_client


class RequestLog(Base):
    __tablename__ = "request_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 索引：/logs/stats 的聚合与 QPS 时间窗、保留策略按时间清理、方法/状态码筛选
    # 都靠这三个索引做覆盖扫描，避免日志表增大后每次统计都全表扫大字段
    timestamp: Mapped[datetime] = mapped_column(
        DateTime, default=time_client.get_now, nullable=False, index=True)
    method: Mapped[str] = mapped_column(String(10), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    query_string: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    request_headers: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    request_body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    response_status: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    response_headers: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    response_body: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 脚本 print 输出（JSON 字符串数组；静态规则 / 无输出时为 NULL）
    script_print_output: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 客户端 IP（request.client.host；反向代理场景取 X-Forwarded-For 首段）
    client_ip: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    # 命中规则名称（规则删除后日志保留原名称，不随规则删除而丢失）
    rule_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, index=True)
    matched_rule_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
