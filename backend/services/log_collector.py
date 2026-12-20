"""日志采集器：asyncio.Queue 缓冲 + 后台协程批量写入 SQLite"""
import asyncio
import json
import logging
from datetime import timedelta
from typing import Optional

from core.config import SENSITIVE_HEADERS
from models import RequestLog
from models.audit import AuditLog
from services import time_client
from services.settings_store import load_settings

logger = logging.getLogger("log_collector")

# S15: 队列上限，满时丢弃（不阻塞主链路）
_QUEUE_MAXSIZE = 2000

# S22: body 脱敏 key 黑名单（不区分大小写，JSON 递归 / form 替换）
_MASK_KEYS = frozenset([
    "password", "passwd", "pwd", "token", "secret", "authorization",
    "api_key", "apikey", "access_key", "credential", "credentials",
])


def mask_payload(text, content_type: str = "") -> str:
    """S22: 对请求/响应体中的敏感字段脱敏。

    - JSON：递归替换 key 黑名单为 "***"
    - application/x-www-form-urlencoded：替换 key=*** 
    - 其余 content-type 原样返回
    """
    if not text:
        return text
    ct = (content_type or "").lower()
    if "json" in ct:
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return text
        return json.dumps(_mask_obj(data), ensure_ascii=False)
    if "form-urlencoded" in ct:
        parts = text.split("&")
        out = []
        for p in parts:
            k = p.split("=", 1)[0].lower() if "=" in p else p.lower()
            if k in _MASK_KEYS:
                out.append(p.split("=", 1)[0] + "=***")
            else:
                out.append(p)
        return "&".join(out)
    return text


def _mask_obj(obj):
    if isinstance(obj, dict):
        return {k: ("***" if k.lower() in _MASK_KEYS else _mask_obj(v))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_obj(i) for i in obj]
    return obj


class LogCollector:
    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)
        self._task: Optional[asyncio.Task] = None
        self._dropped = 0
        self._draining = False

    @property
    def dropped(self) -> int:
        return self._dropped

    async def start(self):
        # py3.7 的 asyncio.Queue 在构造时绑定当时的事件循环（queue.get() 空
        # 队列挂起的 getter future 用它创建）。模块级单例在导入期构造，若导入
        # 时的默认 loop 与 uvicorn serve loop 不同（python main.py 走
        # Server.run → asyncio.run 新建 loop），worker 的 await queue.get()
        # 会抛「Future attached to a different loop」——worker 静默死亡、日志
        # 停写（队列满只计 dropped），直到关停 stop() 才把异常挖出来。
        # 这里在 running loop 上下文重建 queue，保证与 worker 同 loop；
        # py3.10+ 的 Queue 不再绑 loop（无 _loop 属性），getattr 兜底跳过。
        running = asyncio.get_running_loop()
        if getattr(self.queue, "_loop", running) is not running:
            self.queue = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)
        if self._task is None:
            self._task = asyncio.create_task(self._worker())

    async def stop(self):
        """S15: 排空模式 —— 先把队列里剩余日志落库，再停 worker。"""
        self._draining = True
        if self._task:
            # 给 worker 一个短暂窗口处理剩余队列（最多 5s）
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
            if not self._task.done():
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
            self._task = None
        # 兜底：排空剩余
        await self._flush_remaining()

    async def _flush_remaining(self):
        from core.database import SessionLocal
        batch = []
        while True:
            try:
                batch.append(self.queue.get_nowait())
            except asyncio.QueueEmpty:
                break
        if not batch:
            return
        try:
            async with SessionLocal() as session:
                for kwargs in batch:
                    session.add(RequestLog(**kwargs))
                await session.commit()
        except Exception as e:
            logger.warning("[log_collector] 停机排空写入失败 batch=%d: %s", len(batch), e)

    @staticmethod
    def mask_headers(headers: dict) -> str:
        masked = {}
        for k, v in headers.items():
            masked[k] = "***" if k.lower() in SENSITIVE_HEADERS else v
        return json.dumps(masked, ensure_ascii=False)

    async def enqueue(self, **kwargs):
        try:
            self.queue.put_nowait(kwargs)
        except asyncio.QueueFull:
            self._dropped += 1

    async def _worker(self):
        from core.database import SessionLocal

        while True:
            batch = []
            try:
                item = await self.queue.get()
                batch.append(item)
                # 尽量再取一批（非阻塞），批量写入
                while len(batch) < 50:
                    try:
                        batch.append(self.queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break
            except asyncio.CancelledError:
                return

            try:
                async with SessionLocal() as session:
                    for kwargs in batch:
                        session.add(RequestLog(**kwargs))
                    await session.commit()

                    # 日志保留策略（系统设置页可配，每批动态读取）
                    from sqlalchemy import delete, func, select

                    try:
                        settings = load_settings()
                    except Exception:
                        settings = {}
                    try:
                        retention_days = int(settings.get("log_retention_days") or 0)
                    except (TypeError, ValueError):
                        retention_days = 0
                    try:
                        max_entries = int(settings.get("max_log_entries") or 0)
                    except (TypeError, ValueError):
                        max_entries = 0

                    if retention_days > 0:
                        cutoff = time_client.get_now() - timedelta(days=retention_days)
                        await session.execute(
                            delete(RequestLog).where(RequestLog.timestamp < cutoff))
                        # S29: 操作审计同样按 log_retention_days 清理
                        await session.execute(
                            delete(AuditLog).where(AuditLog.timestamp < cutoff))
                        await session.commit()

                    if max_entries > 0:
                        total = (await session.execute(select(func.count(RequestLog.id)))).scalar() or 0
                        if total > max_entries:
                            overflow = total - max_entries
                            sub = (select(RequestLog.id).order_by(RequestLog.id.asc()).limit(overflow)).subquery()
                            await session.execute(delete(RequestLog).where(RequestLog.id.in_(select(sub.c.id))))
                            await session.commit()
            except Exception as e:  # 日志写入失败不应影响主链路
                logger.exception("[log_collector] 批量写入失败 batch=%d: %s", len(batch), e)

            # S15: 排空模式下处理完当前批次后继续取，队列空才退出
            if self._draining and self.queue.empty():
                return


log_collector = LogCollector()


def now_str() -> str:
    return time_client.get_now().isoformat(sep=" ", timespec="seconds")
