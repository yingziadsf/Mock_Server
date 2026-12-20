"""系统设置 API：全局设置项的读取与保存。

前端「系统设置」页面（/settings）的数据源：
- GET  /settings  —— 读取全部设置（含默认值兜底）
- PUT  /settings  —— 合并保存（仅接受已知键，数值越界自动钳制；未提交的键不覆盖）

设置物理存储见 services/settings_store.py（data/settings.json）。
时间服务四项（type / url / timeout / sync_interval）保存后立即生效：
后台同步协程每轮重新读取配置，此处再触发一次即时同步，启用时无需重启服务。
协议类型支持 http（自建 time_server）与 ntp / sntp（标准时间服务器），
「测试连接」走 POST /settings/time-service/test 现场探测一次。
"""
import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import get_current_user, get_user_permissions, require_permission
from core.database import get_db
from models import User
from services import time_client
from services.audit import audit
from services.settings_store import load_settings, save_settings

router = APIRouter()

# 时间服务相关键：这些键变更时保存后触发一次即时同步
_TIME_SERVICE_KEYS = ("time_service_type", "time_service_url",
                      "time_service_timeout", "time_service_sync_interval")

# 敏感键：暴露内网时间服务地址/拓扑、AI 网关地址与密钥，读取需 system:manage；
# 其余键（monitor_refresh_interval 等）登录即可读 —— Monitor 页刷新间隔
# 对全部用户生效，不能因权限把功能弄哑。
_SENSITIVE_KEYS = _TIME_SERVICE_KEYS + ("ai_models",)


class AiModelConfig(BaseModel):
    """AI 模型条目：每项独立 api_base/api_key/model，
    qwen / minimax 共用网关或独立部署均兼容。"""
    label: str
    api_base: str
    model: str
    api_key: Optional[str] = ""


def _mask_key(key: str) -> str:
    """api_key 掩码展示：*** + 后 4 位；空密钥保持空。"""
    key = key or ""
    if not key:
        return ""
    return "***" + key[-4:]


def _is_masked_key(key: str) -> bool:
    """判断前端回传的 api_key 是否为掩码样式或空（= 不修改原密钥）。"""
    return not key or key.startswith("***")


def _merge_ai_model_secrets(saved_models: list, new_models: Optional[list]) -> Optional[list]:
    """PUT 合并：条目 api_key 为空/掩码样式时保留库中原值，
    前端无需回传明文密钥。按 (api_base, model) 匹配，label 兜底。"""
    if new_models is None:
        return None

    def _lookup(item):
        for old in saved_models:
            if not isinstance(old, dict):
                continue
            if (old.get("api_base") == item.get("api_base")
                    and old.get("model") == item.get("model")):
                return old
        for old in saved_models:
            if isinstance(old, dict) and old.get("label") == item.get("label"):
                return old
        return None

    merged = []
    for item in new_models:
        item = dict(item)
        if _is_masked_key(item.get("api_key") or ""):
            old = _lookup(item)
            item["api_key"] = (old or {}).get("api_key") or ""
        merged.append(item)
    return merged


class SettingsUpdate(BaseModel):
    """系统设置更新项；全部可选 —— 未提交（None）的键不覆盖现有值。"""

    monitor_refresh_interval: Optional[int] = Field(
        None, ge=1, le=60, description="请求监控自动刷新间隔（秒）")
    log_retention_days: Optional[int] = Field(
        None, ge=0, le=3650, description="请求日志保留天数；0 表示永久保留")
    max_log_entries: Optional[int] = Field(
        None, ge=100, le=1000000, description="请求日志最大条数，超出自动清理最旧日志")
    time_service_type: Optional[str] = Field(
        None, description="时间服务协议类型：http / ntp / sntp")
    time_service_url: Optional[str] = Field(
        None, description="时间服务地址；留空表示不启用，系统使用本机本地时间。"
                          "http 填 URL；ntp/sntp 填「主机 或 主机:端口」")
    time_service_timeout: Optional[int] = Field(
        None, ge=1, le=60, description="时间服务单次调用超时（秒）")
    time_service_sync_interval: Optional[int] = Field(
        None, ge=1, le=3600, description="时间服务后台同步间隔（秒）")
    ai_enabled: Optional[bool] = Field(
        None, description="AI 生成脚本总开关")
    ai_models: Optional[List[AiModelConfig]] = Field(
        None, description="AI 模型列表；api_key 留空/掩码表示不修改原密钥")
    ai_default_model: Optional[str] = Field(
        None, description="默认 AI 模型（对应模型条目的 label）")
    ai_timeout: Optional[int] = Field(
        None, ge=5, le=300, description="AI 生成单次模型调用超时（秒）")
    terminal_enabled: Optional[bool] = Field(
        None, description="Web 终端总开关（关闭后拒绝新建终端连接）")
    terminal_max_sessions: Optional[int] = Field(
        None, ge=1, le=20, description="单用户并发终端会话上限")
    terminal_idle_minutes: Optional[int] = Field(
        None, ge=1, le=480, description="终端空闲超时（分钟），无输入/输出自动断开")
    terminal_file_preview_enabled: Optional[bool] = Field(
        None, description="终端文件预览/编辑开关（Ctrl+点击文件名打开；关闭后接口拒绝）")
    terminal_shell_fetch_enabled: Optional[bool] = Field(
        None, description="shell 通道兜底取文件（SFTP 打不开时经当前 shell 只读读取）")
    proxy_enabled: Optional[bool] = Field(
        None, description="TCP 代理总开关（同端口 HTTP CONNECT / SOCKS5）")
    proxy_allowed_targets: Optional[List[str]] = Field(
        None, description="代理目标白名单；空列表=不限制。条目语法 host[:port]")


def _check_time_service(svc_type: str, addr: str) -> Optional[str]:
    """时间服务「类型 + 地址」组合校验（与前端一致，防绕过）；
    返回错误说明，None = 通过。空地址 = 不启用，任意类型均合法。"""
    if not addr:
        return None
    if svc_type == "http":
        if not addr.lower().startswith(("http://", "https://")):
            return "HTTP 类型地址必须以 http:// 或 https:// 开头"
        return None
    if svc_type in ("ntp", "sntp"):
        try:
            time_client.parse_ntp_address(addr)
        except ValueError as e:
            return str(e)
        return None
    return "不支持的时间服务类型: %s" % svc_type


def _check_proxy_whitelist(entries) -> Optional[str]:
    """代理目标白名单校验（与前端同一语法，复用 proxy_service.parse_whitelist
    单一语法源）；返回错误说明，None = 通过。"""
    from services.proxy_service import parse_whitelist
    try:
        parse_whitelist(entries)
    except ValueError as e:
        return str(e)
    return None


@router.get("")
async def get_settings(user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)):
    """读取设置：敏感键（时间服务地址等）仅 system:manage 可见，
    其余键登录即可读（Monitor 刷新间隔对全部用户生效）。"""
    data = load_settings()
    perms = await get_user_permissions(db, user)
    models = data.get("ai_models") or []
    if "system:manage" not in perms:
        data = {k: v for k, v in data.items() if k not in _SENSITIVE_KEYS}
        # AI 模型下拉仍需条目名称：仅回传 label/model，不含网关地址与密钥
        data["ai_models"] = [
            {"label": m.get("label"), "model": m.get("model")}
            for m in models if isinstance(m, dict)
        ]
    # api_key 对所有人掩码（含 system:manage），明文密钥不出接口
    data["ai_models"] = [
        {**m, "api_key": _mask_key(m.get("api_key") or "")}
        for m in data.get("ai_models") or [] if isinstance(m, dict)
    ]
    # S27: 时间服务同步健康状态（全部登录用户可见，便于排查）
    data["time_service_status"] = time_client.get_status()
    return data


@router.put("")
async def update_settings(req: SettingsUpdate,
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(require_permission("system:manage"))):
    # pydantic 2.x（master）用 model_dump，pydantic 1.10（py37 分支）用 dict
    data = req.model_dump() if hasattr(req, "model_dump") else req.dict()
    # 合并语义：剔除未提交的键（None），避免部分更新把其他配置重置
    data = {k: v for k, v in data.items() if v is not None}
    # 时间服务「类型 + 地址」组合校验：类型可与地址分开提交，按合并后结果校验
    if "time_service_type" in data or "time_service_url" in data:
        merged_cfg = load_settings()
        svc_type = str(data.get("time_service_type")
                       or merged_cfg.get("time_service_type") or "http").strip().lower()
        addr = str(data.get("time_service_url")
                   or merged_cfg.get("time_service_url") or "").strip()
        err = _check_time_service(svc_type, addr)
        if err:
            raise HTTPException(status_code=422, detail=err)
    if "proxy_allowed_targets" in data:
        err = _check_proxy_whitelist(data["proxy_allowed_targets"])
        if err:
            raise HTTPException(status_code=422, detail=err)
    if "ai_models" in data:
        data["ai_models"] = _merge_ai_model_secrets(
            load_settings().get("ai_models") or [], data["ai_models"])
    saved = save_settings(data)
    await audit(db, user.username, "settings.update", "settings", None,
                {"keys": sorted(data.keys())})
    await db.commit()
    # 时间服务配置变更：立即按新配置同步一次（失败自动回退本地时间，不阻塞保存）
    if any(k in data for k in _TIME_SERVICE_KEYS):
        try:
            await time_client.sync_once_async()
        except Exception:
            pass
    return saved


class TimeServiceTestRequest(BaseModel):
    """时间服务测试连接参数：按前端当前输入现场探测，不写入设置。"""
    time_service_type: Optional[str] = "http"
    time_service_url: str = ""
    time_service_timeout: Optional[int] = Field(None, ge=1, le=60)


@router.post("/time-service/test")
async def test_time_service(req: TimeServiceTestRequest,
                            user: User = Depends(require_permission("system:manage"))):
    """测试连接：按给定类型/地址现场探测一次，返回
    {ok, server_time, offset_seconds, latency_ms, error}；
    与后台同步共用 time_client.probe，按钮结果即真实同步行为。"""
    svc_type = (req.time_service_type or "http").strip().lower()
    addr = (req.time_service_url or "").strip()
    if not addr:
        raise HTTPException(status_code=422, detail="请先填写时间服务地址")
    err = _check_time_service(svc_type, addr)
    if err:
        raise HTTPException(status_code=422, detail=err)
    timeout = float(req.time_service_timeout or 3)
    # 探测含网络阻塞（UDP/HTTP + 超时），放线程池避免卡事件循环
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, lambda: time_client.probe(svc_type, addr, timeout))
