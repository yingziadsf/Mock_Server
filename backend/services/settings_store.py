"""系统设置存储：data/settings.json 键值对。

- 键集合以 DEFAULT_SETTINGS 为准，未知键读写时一律忽略；
- 读取时与默认值合并兜底（文件缺失 / 损坏 / 越界值回退默认）；
- 写入用「临时文件 + os.replace」原子替换，避免断电留下半截 JSON。

Python 3.7 兼容：不使用 3.8+ 语法（walrus / PEP 585 / PEP 604）。
"""
import json
import os
import threading
from typing import Dict, Optional

from core.config import (
    DATA_DIR,
    MAX_LOG_ENTRIES as _CFG_MAX_LOG_ENTRIES,
    TIME_SERVICE_URL as _CFG_TIME_URL,
    TIME_SERVICE_TIMEOUT as _CFG_TIME_TIMEOUT,
    TIME_SERVICE_SYNC_INTERVAL as _CFG_TIME_SYNC_INTERVAL,
)

SETTINGS_FILE = DATA_DIR / "settings.json"

# 时间服务协议类型白名单：http=自建 time_server 的 GET /now；
# ntp / sntp = 标准 NTP/SNTP 时间服务器（UDP 123，共用一个客户端实现）
TIME_SERVICE_TYPES = ("http", "ntp", "sntp")

# 已知设置项及默认值（新增设置项在此登记，前后端同步）
# 时间服务默认值取自 backend/config.ini / 环境变量：
# 已按 config.ini 配置部署的服务器升级后无需改动，设置页保存一次即完成迁移。
DEFAULT_SETTINGS = {
    # 请求监控自动刷新间隔（秒），范围 1~60
    "monitor_refresh_interval": 3,
    # 请求日志保留天数；0 = 永久保留（不按时间清理），范围 0~3650
    "log_retention_days": 0,
    # 请求日志最大条数；超出后自动清理最旧日志，范围 100~1000000
    # 种子取自 config.MAX_LOG_ENTRIES（仅此处消费，S25 单源收敛）
    "max_log_entries": int(_CFG_MAX_LOG_ENTRIES),
    # 时间服务协议类型：http / ntp / sntp（老配置无此键，按 http 迁移）
    "time_service_type": "http",
    # 时间服务地址；空 = 不启用时间同步（全部使用本机本地时间）。
    # http 填 URL；ntp/sntp 填「主机 或 主机:端口」（默认端口 123）
    "time_service_url": str(_CFG_TIME_URL or ""),
    # 时间服务单次调用超时（秒），范围 1~60
    "time_service_timeout": int(float(_CFG_TIME_TIMEOUT or 3)),
    # 时间服务后台同步间隔（秒），范围 1~3600
    "time_service_sync_interval": int(_CFG_TIME_SYNC_INTERVAL or 60),
    # 请求/响应体日志模式（S22）：masked=脱敏敏感字段 / full=原文 / off=不记录
    "log_body_mode": "masked",
    # AI 生成脚本：总开关
    "ai_enabled": True,
    # AI 模型列表：[{label, api_base, model, api_key}]，每项独立网关地址，
    # qwen / minimax 共用网关或独立部署均兼容
    "ai_models": [],
    # 默认模型（对应 ai_models 条目的 label）；空 = 取列表第一项
    "ai_default_model": "",
    # AI 生成单次模型调用超时（秒），范围 5~300
    "ai_timeout": 120,
    # Web 终端（仿 Xshell）总开关：关闭后 WS 通道拒绝新连接（存量连接不受影响）
    "terminal_enabled": True,
    # 单用户并发终端会话上限，范围 1~20（全局上限另见 terminal_service.GLOBAL_MAX）
    "terminal_max_sessions": 5,
    # 终端空闲超时（分钟）：无任何输入/输出超过此时长自动断开，范围 1~480
    "terminal_idle_minutes": 30,
    # 终端文件预览/编辑（Ctrl+点击文件名打开弹窗）总开关：
    # 关闭后终端不再探测文件链接、SFTP 文件接口一律拒绝
    "terminal_file_preview_enabled": True,
    # shell 通道兜底取文件（方案 C）：SFTP 打不开时（su 提权 / 容器内文件 /
    # SFTP 故障）经当前 shell 只读读取，单次 ≤2MB。关闭后仅保留 SFTP 路径。
    "terminal_shell_fetch_enabled": True,
    # TCP 代理总开关（同端口 HTTP CONNECT / SOCKS5，给 DataGrip / VS Code 用）：
    # 关闭时代理协议一律拒绝，Web 流量不受影响
    "proxy_enabled": False,
    # 代理目标白名单：["host[:port]", ...]，空列表 = 不限制。
    # host 支持精确 / *.example.com / CIDR / *；port 支持 22、22,3306、3000-4000、*
    "proxy_allowed_targets": [],
}

# 越界钳制范围（与 DEFAULT_SETTINGS 键一一对应）
_BOUNDS = {
    "monitor_refresh_interval": (1, 60),
    "log_retention_days": (0, 3650),
    "max_log_entries": (100, 1000000),
    "time_service_timeout": (1, 60),
    "time_service_sync_interval": (1, 3600),
    "ai_timeout": (5, 300),
    "terminal_max_sessions": (1, 20),
    "terminal_idle_minutes": (1, 480),
}

# 写文件互斥：设置保存为低频操作，进程内一把锁足够
_write_lock = threading.Lock()


def _normalize_ai_models(value):
    """AI 模型列表规整：只保留含 api_base 与 model 的条目，api_base 去尾斜杠。"""
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value:
        if not isinstance(item, dict):
            continue
        api_base = str(item.get("api_base") or "").strip().rstrip("/")
        model = str(item.get("model") or "").strip()
        if not api_base or not model:
            continue
        cleaned.append({
            "label": str(item.get("label") or model).strip(),
            "api_base": api_base,
            "model": model,
            "api_key": str(item.get("api_key") or ""),
        })
    return cleaned


def _normalize_proxy_targets(value):
    """代理白名单规整：字符串列表，去首尾空白与空行，条数/长度超限截断。"""
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value:
        s = str(item or "").strip()
        if s:
            cleaned.append(s[:200])
        if len(cleaned) >= 50:
            break
    return cleaned


def _clamp(key: str, value) -> object:
    """数值项钳制到合法范围；非法类型回退默认值。"""
    if key == "time_service_type":
        v = str(value if value is not None else "").strip().lower()
        return v if v in TIME_SERVICE_TYPES else DEFAULT_SETTINGS[key]
    if key == "proxy_enabled":
        return value if isinstance(value, bool) else DEFAULT_SETTINGS[key]
    if key == "proxy_allowed_targets":
        return _normalize_proxy_targets(value)
    lo, hi = _BOUNDS.get(key, (None, None))
    if lo is None:
        return value
    try:
        v = int(value)
    except (TypeError, ValueError):
        return DEFAULT_SETTINGS[key]
    return max(lo, min(hi, v))


def load_settings() -> Dict[str, object]:
    merged = dict(DEFAULT_SETTINGS)
    try:
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for key in DEFAULT_SETTINGS:
                    if key in data:
                        merged[key] = _clamp(key, data[key])
    except Exception:
        # 文件损坏时静默回退默认值（不抛出：设置读取不应阻塞页面）
        pass
    return merged


def save_settings(values: Optional[dict]) -> Dict[str, object]:
    """合并写入：只接受已知键，返回写入后的完整设置。"""
    merged = load_settings()
    if isinstance(values, dict):
        for key in DEFAULT_SETTINGS:
            if key in values:
                if key == "ai_models":
                    merged[key] = _normalize_ai_models(values[key])
                else:
                    merged[key] = _clamp(key, values[key])
    with _write_lock:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(SETTINGS_FILE))
    return merged
