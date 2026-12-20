"""Web 终端（仿 Xshell）数据模型。

terminal_sessions —— 用户保存的 SSH 会话（按用户私有）：
  密码 / 私钥 / 私钥口令一律 AES-GCM 静态加密入库（core/secret_box.py），
  任何接口不回传明文；编辑时「留空 = 保持原凭据」。

terminal_audit —— 终端连接审计（会话级）：谁、何时、连了哪台、多久、为何断开。
  与 audit_logs（管理面写操作审计）互补，命令级审计不在一期范围。
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Table, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base
from services import time_client

# 会话分享（多对多）：owner 把自己的会话分享给其他用户。
# 被分享者可见 + 可连接，但不能编辑/删除/再分享（owner 专属）。
# SQLite 默认不启用外键级联，删除会话/用户时由 API 层显式清理本表。
terminal_session_shares = Table(
    "terminal_session_shares",
    Base.metadata,
    Column("session_id", Integer,
           ForeignKey("terminal_sessions.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", Integer,
           ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class TerminalSession(Base):
    __tablename__ = "terminal_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 归属用户（owner）：会话默认私有；可经 terminal_session_shares 分享给
    # 其他用户（被分享者可见可连，不可改删）。超管也不自动列别人的会话。
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # 分组名（自由文本，前端按此聚合展示；空 = 未分组）
    group_name: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, default=22, nullable=False)
    username: Mapped[str] = mapped_column(String(100), nullable=False)
    # password = 密码认证；key = 私钥认证（secret 存 PEM 私钥全文）
    auth_type: Mapped[str] = mapped_column(String(10), default="password", nullable=False)
    # AES-GCM 密文（sb1: 前缀），见 core/secret_box.py
    secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    # 私钥口令（仅 auth_type=key 时可能有值），同样加密存储
    passphrase_encrypted: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    note: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=time_client.get_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=time_client.get_now, onupdate=time_client.get_now, nullable=False)


class TerminalPreference(Base):
    """终端个人偏好（每用户一行）。

    终端设置面板（复制粘贴模式 / 心跳 / 回滚行数 / 光标 / 字体）、界面
    偏好（面板折叠、字号）、每会话字符集都存这里：换浏览器、清缓存后
    仍按账号恢复。localStorage 只作为首屏即时缓存，服务端才是权威。
    """
    __tablename__ = "terminal_preferences"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    # JSON 文本：设置面板（copyPasteMode / keepAlive / keepAliveInterval /
    # scrollback / cursorStyle / cursorBlink / fontFamily）
    settings: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # JSON 文本：{panelCollapsed: bool, fontSize: 10-24}
    ui: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    # JSON 文本：{"<session_id>": "<encoding>"}
    encodings: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=time_client.get_now, onupdate=time_client.get_now, nullable=False)


class TerminalAudit(Base):
    __tablename__ = "terminal_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime, default=time_client.get_now, nullable=False, index=True)
    username: Mapped[str] = mapped_column(String(50), nullable=False)
    session_name: Mapped[str] = mapped_column(String(100), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    # connect = 建立连接；disconnect = 连接结束
    event: Mapped[str] = mapped_column(String(20), nullable=False)
    client_ip: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    # 断开原因（正常退出 / 空闲超时 / 登录过期 / 网络错误等）；connect 时为空
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    # 会话持续秒数（仅 disconnect 记录）
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)