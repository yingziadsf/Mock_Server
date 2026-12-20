"""混沌注入器：延迟 / 超时 / 错误响应 / 连接断开"""
import asyncio
import random
from typing import Optional

from fastapi import Request
from fastapi.responses import Response

# chaos_config JSON 结构：
# {
#   "delay": {"enabled": bool, "delay_type": "fixed"|"random"|"percent",
#             "delay_ms": int, "min_ms": int, "max_ms": int, "percent": int},
#   "timeout": {"enabled": bool, "timeout_type": "connect"|"read"|"write", "timeout_ms": int},
#   "error": {"enabled": bool, "error_type": "server_error"|"custom",
#             "status_code": int, "body": str},
#   "disconnect": {"enabled": bool}
# }


class ChaosDisconnect(Exception):
    """标记需要主动断开连接的信号异常"""


def _clamp(v, lo, hi, default=0):
    """S21 执行侧钳制：防存量脏数据绕过保存校验。"""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


async def apply_chaos(chaos_config: Optional[dict], request: Request) -> Optional[Response]:
    """执行混沌策略。返回 Response 表示应直接短路返回；
    抛出 ChaosDisconnect 表示需要断开连接；返回 None 表示继续正常流程。"""
    if not chaos_config:
        return None

    # 1. 延迟注入
    delay = chaos_config.get("delay") or {}
    if delay.get("enabled"):
        delay_type = delay.get("delay_type", "fixed")
        if delay_type == "fixed":
            await asyncio.sleep(_clamp(delay.get("delay_ms", 0), 0, 60000) / 1000)
        elif delay_type == "random":
            mn = _clamp(delay.get("min_ms", 0), 0, 60000)
            mx = _clamp(delay.get("max_ms", 1000), 0, 60000)
            if mn > mx:
                mn, mx = mx, mn
            await asyncio.sleep(random.randint(mn, mx) / 1000)
        elif delay_type == "percent":
            pct = _clamp(delay.get("percent", 50), 0, 100)
            if random.random() < pct / 100:
                await asyncio.sleep(_clamp(delay.get("delay_ms", 1000), 0, 60000) / 1000)

    # 2. 超时注入（connect/read/write 均以长时间挂起模拟）
    timeout_cfg = chaos_config.get("timeout") or {}
    if timeout_cfg.get("enabled"):
        timeout_ms = _clamp(timeout_cfg.get("timeout_ms", 5000), 0, 60000)
        await asyncio.sleep(timeout_ms / 1000)

    # 3. 错误响应注入
    error_cfg = chaos_config.get("error") or {}
    if error_cfg.get("enabled"):
        status_code = _clamp(error_cfg.get("status_code", 500), 100, 599, 500)
        body = error_cfg.get("body")
        if body is None:
            body = "" if error_cfg.get("error_type") == "custom" else "Internal Server Error (chaos injected)"
        body = str(body)[:10240]
        return Response(content=body, status_code=status_code,
                        media_type="text/plain; charset=utf-8")

    # 4. 连接断开/重置
    disconnect_cfg = chaos_config.get("disconnect") or {}
    if disconnect_cfg.get("enabled"):
        raise ChaosDisconnect()

    return None
