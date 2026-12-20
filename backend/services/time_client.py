"""时间客户端 —— 系统内所有「获取当前系统时间」的统一入口。

设计说明：
  系统不从本机直接读钟，而是通过调用独立时间服务获取权威时间。服务地址等
  配置的唯一管理入口是「系统设置」页面（data/settings.json，见
  services/settings_store.py）；未在设置页保存过时，回退 backend/config.ini
  的 [time_service] 节 / 环境变量（升级平滑迁移，见 core/config.py）。

  协议类型（time_service_type）：
    http  —— 自建时间服务 time_service/time_server.py 的 GET /now（JSON）
    ntp / sntp —— 标准 NTP/SNTP 时间服务器（UDP 123，SNTP 为 NTP 简化
                  子集，单次查询报文一致，共用同一客户端实现）

  为避免每次取时间都发起一次 HTTP 请求（会拖慢 JWT 签发、日志写入、头像文件名
  等高频调用点），这里采用「时钟偏移 + 周期同步」模型：
    - 后台周期调用时间服务，算出「服务时间 − 本机时间」的偏移（offset）；
    - 任意 get_*() 直接在本机时间上加该偏移返回，零阻塞、无额外延迟；
    - 若调用时间服务失败（网络不可达 / 超时 / 异常），保留上一次成功同步的偏移
      —— 这就是「调用失败时回退到原逻辑拿本机时间」，此时 offset 退化为 0，
      等价于纯本地时间（datetime.now() / datetime.utcnow()）。

  配置每轮同步前都会重新读取（_read_config），设置页修改保存后：
    - 后台协程在一个睡眠周期内自动切换到新地址 / 新间隔；
    - api/settings.py 保存时还会触发一次即时同步，启用即刻生效。

对外同步入口：
  get_now()      -> datetime，本地时区展示，已按服务修正漂移
  get_utc_now()  -> datetime，UTC，已按服务修正漂移（供 JWT 等 UTC 语义使用）
  now_str()      -> str，本地时区 ISO 字符串
  epoch_ms()     -> int，毫秒级 epoch（供头像等文件名时间戳使用）

生命周期（由 main.py 的 lifespan 调起）：
  await sync_once()   启动时先同步一次
  await start()/stop() 启动/停止后台周期同步协程
"""
import asyncio
import json
import logging
import socket
import struct
import threading
import time
from datetime import datetime, timedelta
from typing import Optional, Tuple
from urllib import request

from core import config

logger = logging.getLogger("time_client")

# ── 模块级状态（带锁保护，供读取线程与后台同步协程共享）──────────────
_lock = threading.Lock()
# 服务时间 − 本机时间 的偏移（秒）。0 = 未同步成功过，退化为纯本地时间。
_offset_seconds = 0.0
# 最近一次成功同步的单调时钟时间点（秒）
_last_sync_monotonic = 0.0
_synced_once = False
_sync_task = None  # Optional[asyncio.Task]
# S27: 连续失败计数（限频日志：连续 N 次失败才打一条）
_consecutive_failures = 0
_last_error = ""

# 未启用时间服务时，后台协程按该间隔（秒）轮询配置，等待设置页启用
_POLL_INTERVAL_WHEN_DISABLED = 5


def _read_config() -> Tuple[str, str, float, int]:
    """运行时读取时间服务配置：系统设置（settings.json）优先，
    缺省回退 config 模块（backend/config.ini / 环境变量）。

    返回 (svc_type, url, timeout, sync_interval)；url 为空串表示未启用。
    协议类型 time_service_type ∈ {http, ntp, sntp}，老配置无该键时默认 http。
    """
    svc_type = "http"
    url = ""
    timeout = config.TIME_SERVICE_TIMEOUT
    interval = config.TIME_SERVICE_SYNC_INTERVAL
    try:
        from services.settings_store import load_settings
        s = load_settings()
        # 设置页从未保存过时，load_settings 返回的默认值本身已从
        # config.ini / 环境变量种子迁移（见 settings_store.DEFAULT_SETTINGS）
        url = str(s.get("time_service_url") or "")
        svc_type = str(s.get("time_service_type") or "http").strip().lower() or "http"
        timeout = float(s.get("time_service_timeout") or timeout)
        interval = int(s.get("time_service_sync_interval") or interval)
    except Exception:
        # 设置读取失败不应影响主链路：回退 config 模块值
        url = config.TIME_SERVICE_URL
    return svc_type, url, float(timeout), max(1, int(interval))


def _get_offset() -> float:
    with _lock:
        return _offset_seconds


def get_now() -> datetime:
    """当前时间（本地时区展示，已按权威时间服务修正时钟漂移）。"""
    return datetime.now() + timedelta(seconds=_get_offset())


def get_utc_now() -> datetime:
    """当前 UTC 时间（已按权威时间服务修正时钟漂移）。供 JWT 等 UTC 语义使用。"""
    return datetime.utcnow() + timedelta(seconds=_get_offset())


def now_str() -> str:
    """当前时间字符串（本地时区，秒级精度），等价于原 log_collector.now_str()。"""
    return get_now().isoformat(sep=" ", timespec="seconds")


def epoch_ms() -> int:
    """当前 epoch（毫秒）。供头像文件名等时间戳使用。"""
    return int((time.time() + _get_offset()) * 1000)


def is_enabled() -> bool:
    """是否已配置并启用时间服务（动态读取系统设置）。"""
    return bool(_read_config()[1])


# ── 与服务端交互（同步阻塞，仅内部调用）────────────────
def _fetch_offset() -> Optional[float]:
    """调用时间服务，返回「服务时间 − 本机时间」偏移（秒）；失败返回 None。"""
    global _last_error
    svc_type, addr, timeout, _ = _read_config()
    if not addr:
        return None
    result = probe(svc_type, addr, timeout)
    if not result.get("ok"):
        _last_error = result.get("error") or "未知错误"
        return None
    _last_error = ""
    return float(result["offset_seconds"])


def probe(svc_type: str, address: str, timeout: float = 3.0) -> dict:
    """测试连接（不写入模块状态）：按协议类型向指定地址现场探测一次。

    返回 {ok, server_time, offset_seconds, latency_ms, error}；
    供 /settings/time-service/test 与 _fetch_offset 共用同一实现，
    「测试连接」按钮所见即同步链路真实行为。
    """
    svc_type = str(svc_type or "http").strip().lower() or "http"
    try:
        if svc_type == "http":
            result = _probe_http(str(address or "").strip(), float(timeout))
        elif svc_type in ("ntp", "sntp"):
            # SNTP 是 NTP 的简化子集，单次查询报文格式完全一致（RFC 4330），共用实现
            result = _probe_ntp(str(address or "").strip(), float(timeout))
        else:
            return {"ok": False, "server_time": None, "offset_seconds": None,
                    "latency_ms": None,
                    "error": "不支持的时间服务类型: %s" % svc_type}
        result["error"] = None
        return result
    except Exception as e:
        return {"ok": False, "server_time": None, "offset_seconds": None,
                "latency_ms": None, "error": str(e) or e.__class__.__name__}


def _probe_http(url: str, timeout: float) -> dict:
    """HTTP 时间服务单次探测：GET {url}/now，按 JSON 的 utc_epoch 计算偏移。"""
    if not url:
        raise ValueError("时间服务地址为空")
    t1 = time.time()
    with request.urlopen(url.rstrip("/") + "/now", timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    t4 = time.time()
    server_epoch = float(data["utc_epoch"])
    return {
        "ok": True,
        "server_time": str(data.get("iso") or data.get("utc") or ""),
        "offset_seconds": server_epoch - time.time(),
        "latency_ms": round((t4 - t1) * 1000.0, 1),
    }


# NTP 纪元（1900-01-01）与 Unix 纪元（1970-01-01）的秒差
_NTP_EPOCH_DELTA = 2208988800


def parse_ntp_address(addr: str) -> Tuple[str, int]:
    """NTP/SNTP 地址解析：「主机」或「主机:端口」（默认 123），不带协议前缀。

    支持 IPv6 方括号形式（[::1]:123）。非法格式抛 ValueError（中文说明），
    供设置保存校验与测试连接共用。
    """
    addr = str(addr or "").strip()
    if not addr:
        raise ValueError("NTP/SNTP 地址为空")
    if "://" in addr:
        raise ValueError(
            "NTP/SNTP 地址应为「主机 或 主机:端口」，不带 http:// 等协议前缀")
    host, port = addr, 123
    if addr.startswith("["):  # IPv6 形如 [::1]:123
        rb = addr.find("]")
        if rb < 0:
            raise ValueError("IPv6 地址缺少右方括号，形如 [::1]:123")
        host = addr[1:rb]
        rest = addr[rb + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                raise ValueError("端口格式错误，形如 [::1]:123")
            port = int(rest[1:])
    elif addr.count(":") == 1:
        host, _, port_s = addr.partition(":")
        if not host or not port_s.isdigit():
            raise ValueError(
                "地址格式错误，形如 192.168.1.100 或 192.168.1.100:123")
        port = int(port_s)
    if not host:
        raise ValueError("NTP/SNTP 主机名为空")
    if not (1 <= port <= 65535):
        raise ValueError("端口超出范围 1~65535")
    return host, port


def _ntp_ts_to_unix(raw: bytes) -> float:
    """NTP 64 位时间戳（32 位秒 + 32 位小数，纪元 1900）→ Unix 时间戳（秒）。"""
    sec, frac = struct.unpack("!II", raw[:8])
    return sec - _NTP_EPOCH_DELTA + frac / 4294967296.0


def _probe_ntp(addr: str, timeout: float) -> dict:
    """NTP/SNTP 单次查询（SNTP 模式）：48 字节 UDP 报文一问一答。

    偏移按 RFC 5905 公式 offset = ((T2-T1)+(T3-T4))/2 计算，
    与 HTTP 探测同为「服务时间 − 本机时间」语义；延迟 = (T4-T1)-(T3-T2) 之外
    直接给往返耗时 (T4-T1)。
    """
    host, port = parse_ntp_address(addr)
    pkt = bytearray(48)
    pkt[0] = 0x23  # LI=0 | VN=4 | Mode=3（客户端）
    t1 = time.time()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(max(0.1, float(timeout)))
        sock.sendto(bytes(pkt), (host, port))
        data, _src = sock.recvfrom(512)
    finally:
        sock.close()
    t4 = time.time()
    if len(data) < 48:
        raise ValueError("NTP 应答长度不足 48 字节")
    mode = data[0] & 0x07
    if mode not in (4, 5):
        raise ValueError("应答不是 NTP 报文（mode=%d）" % mode)
    if data[1] == 0:
        raise ValueError("时间服务器未同步（stratum 0 / kiss-of-death）")
    t2 = _ntp_ts_to_unix(data[32:40])
    t3 = _ntp_ts_to_unix(data[40:48])
    if t2 <= 0 or t3 <= 0:
        raise ValueError("NTP 应答时间戳无效")
    return {
        "ok": True,
        "server_time": datetime.fromtimestamp(t3).isoformat(
            sep=" ", timespec="seconds"),
        "offset_seconds": ((t2 - t1) + (t3 - t4)) / 2.0,
        "latency_ms": round((t4 - t1) * 1000.0, 1),
    }


def sync_once() -> bool:
    """同步一次：调用时间服务并缓存偏移。返回是否成功（失败=保留上次偏移=回退本地）。"""
    global _offset_seconds, _synced_once, _last_sync_monotonic
    global _consecutive_failures
    if not is_enabled():
        return False
    off = _fetch_offset()
    if off is None:
        _consecutive_failures += 1
        # S27 限频日志：连续失败 3 次才打一条 warning，防每 5s 刷屏
        if _consecutive_failures == 3 or _consecutive_failures % 30 == 0:
            logger.warning(
                "时间服务同步失败（连续 %d 次）: %s",
                _consecutive_failures, _last_error or "未知错误")
        return False
    if _consecutive_failures > 0:
        logger.info("时间服务同步恢复正常（此前连续失败 %d 次）", _consecutive_failures)
    _consecutive_failures = 0
    with _lock:
        _offset_seconds = off
        _synced_once = True
        _last_sync_monotonic = time.monotonic()
    return True


async def sync_once_async() -> bool:
    """在事件循环线程池中执行一次同步，避免阻塞事件循环。"""
    if not is_enabled():
        return False
    return await asyncio.get_event_loop().run_in_executor(None, sync_once)


# ── 后台周期同步 ──────────────────────────────────────
async def _sync_loop():
    while True:
        # 每轮重新读取配置：设置页改动无需重启即可生效
        _, url, _, interval = _read_config()
        try:
            await sync_once_async()
        except Exception:
            pass  # 同步失败不影响主链路，下次周期继续
        if url:
            await asyncio.sleep(max(1, int(interval)))
        else:
            # 未启用：低频轮询配置，等待设置页启用时间服务
            await asyncio.sleep(_POLL_INTERVAL_WHEN_DISABLED)


async def start():
    """启动时间同步：先立即同步一次，再挂后台周期任务。

    后台任务恒启动，由 _sync_loop 按动态配置决定是否真正同步——
    这样在设置页启用时间服务后无需重启进程。
    """
    global _sync_task
    if _sync_task is not None:
        return
    await sync_once_async()
    _sync_task = asyncio.get_event_loop().create_task(_sync_loop())


async def stop():
    """停止后台周期同步任务。"""
    global _sync_task
    task = _sync_task
    _sync_task = None
    if task:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


def get_status() -> dict:
    """S27: 暴露时间服务同步健康状态（供 settings GET 展示）。"""
    with _lock:
        offset = _offset_seconds
        synced = _synced_once
        last_mono = _last_sync_monotonic
    svc_type, url, timeout, interval = _read_config()
    return {
        "enabled": bool(url),
        "type": svc_type,
        "last_sync": (
            datetime.now() + timedelta(seconds=offset)
        ).isoformat(sep="T", timespec="seconds") if synced else None,
        "last_error": _last_error or None,
        "offset_seconds": round(offset, 3),
        "sync_interval": interval,
        "timeout": timeout,
    }