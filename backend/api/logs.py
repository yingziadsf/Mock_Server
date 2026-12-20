import json
import time
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import require_permission
from core.database import get_db
from models import RequestLog
from services import time_client
from services.audit import audit

router = APIRouter()


# 列表轻量列：列表/卡片只渲染这些字段，请求/响应报文大字段不随列表返回
# （2000+ 条日志时单页 payload 曾达数百 KB，是打开页面慢的主因），
# 报文内容走 GET /logs/{log_id} 详情接口按需拉取。
_LIST_COLS = (
    RequestLog.id, RequestLog.timestamp, RequestLog.method, RequestLog.path,
    RequestLog.response_status, RequestLog.duration_ms,
    RequestLog.matched_rule_id, RequestLog.client_ip, RequestLog.rule_name,
)


def _serialize_row(row) -> dict:
    return {
        "id": row.id,
        "timestamp": row.timestamp.isoformat(sep="T", timespec="seconds"),
        "method": row.method,
        "path": row.path,
        "response_status": row.response_status,
        "duration_ms": row.duration_ms,
        "matched_rule_id": row.matched_rule_id,
        "client_ip": row.client_ip,
        "rule_name": row.rule_name,
    }


def _serialize(log: RequestLog) -> dict:
    return {
        "id": log.id,
        "timestamp": log.timestamp.isoformat(sep="T", timespec="seconds"),
        "method": log.method,
        "path": log.path,
        "query_string": log.query_string,
        "request_headers": json.loads(log.request_headers) if log.request_headers else None,
        "request_body": log.request_body,
        "response_status": log.response_status,
        "response_headers": json.loads(log.response_headers) if log.response_headers else None,
        "response_body": log.response_body,
        "script_print_output": _parse_print_output(log.script_print_output),
        "duration_ms": log.duration_ms,
        "matched_rule_id": log.matched_rule_id,
        "client_ip": log.client_ip,
        "rule_name": log.rule_name,
    }


def _parse_print_output(value):
    """脚本 print 输出存库为 JSON 字符串数组；异常数据宽容返回 None。"""
    if not value:
        return None
    try:
        data = json.loads(value)
        return data if isinstance(data, list) else None
    except (json.JSONDecodeError, ValueError, TypeError):
        return None


def _parse_iso(s: str, field: str) -> datetime:
    """解析 ISO 时间字符串，失败抛 422（S17：不再静默跳过）。

    py3.7 的 datetime.fromisoformat 不认 'Z' 后缀，预处理去掉。
    """
    v = s.strip()
    if v.endswith("Z"):
        v = v[:-1]
    try:
        return datetime.fromisoformat(v)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=f"{field} 时间格式不合法（应为 ISO 8601，如 2026-01-01T00:00:00）：{s}")


@router.get("")
async def list_logs(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=200),
                    path: Optional[str] = None, method: Optional[str] = None,
                    status_code: Optional[int] = None,
                    start_time: Optional[str] = None, end_time: Optional[str] = None,
                    db: AsyncSession = Depends(get_db)):
    # 只取轻量列（不读 Text 报文大字段），payload 与磁盘 I/O 双瘦身
    query = select(*_LIST_COLS)
    count_query = select(func.count(RequestLog.id))
    conditions = []
    if path:
        conditions.append(RequestLog.path.like(f"%{path}%"))
    if method:
        conditions.append(RequestLog.method == method.upper())
    if status_code is not None:
        conditions.append(RequestLog.response_status == status_code)
    if start_time:
        try:
            conditions.append(RequestLog.timestamp >= _parse_iso(start_time, "start_time"))
        except HTTPException:
            raise
    if end_time:
        try:
            conditions.append(RequestLog.timestamp <= _parse_iso(end_time, "end_time"))
        except HTTPException:
            raise
    for cond in conditions:
        query = query.where(cond)
        count_query = count_query.where(cond)
    total = (await db.execute(count_query)).scalar() or 0
    rows = (await db.execute(
        query.order_by(RequestLog.id.desc()).offset((page - 1) * size).limit(size)
    )).all()
    return {"total": total, "page": page, "size": size, "items": [_serialize_row(r) for r in rows]}


@router.get("/stats")
async def stats(db: AsyncSession = Depends(get_db)):
    total = (await db.execute(select(func.count(RequestLog.id)))).scalar() or 0
    avg = (await db.execute(select(func.avg(RequestLog.duration_ms)))).scalar() or 0
    errors = (await db.execute(select(func.count(RequestLog.id)).where(
        RequestLog.response_status >= 400))).scalar() or 0
    error_rate = round(errors / total, 4) if total else 0.0

    # QPS：最近 60 秒内的请求数 / 60
    since = time_client.get_now() - timedelta(seconds=60)
    recent = (await db.execute(select(func.count(RequestLog.id)).where(
        RequestLog.timestamp >= since))).scalar() or 0
    qps = round(recent / 60.0, 2)
    # 脚本执行监控（S7）：进行中脚本数 / 历史超时次数
    from services.script_sandbox import script_stats
    from services.log_collector import log_collector
    return {
        "total_requests": total,
        "avg_duration_ms": round(float(avg), 2),
        "error_rate": error_rate,
        "qps": qps,
        "dropped_logs": log_collector.dropped,
        **script_stats(),
    }


@router.get("/{log_id}")
async def get_log(log_id: int, db: AsyncSession = Depends(get_db)):
    """日志详情：返回含请求/响应报文的完整记录。

    列表接口已瘦身（不带报文大字段），点击行/卡片时按 id 拉取本接口。
    路由须注册在 /stats 之后，避免把 stats 误吞为 log_id。"""
    log = await db.get(RequestLog, log_id)
    if log is None:
        raise HTTPException(status_code=404, detail="日志不存在")
    return _serialize(log)


@router.delete("")
async def clear_logs(db: AsyncSession = Depends(get_db),
                     _user=Depends(require_permission("log:delete"))):
    count = (await db.execute(select(func.count(RequestLog.id)))).scalar() or 0
    await audit(db, _user.username, "log.clear", "log", None, {"cleared": count})
    await db.execute(delete(RequestLog))
    await db.commit()
    return {"message": "日志已清空"}


@router.delete("/{log_id}")
async def delete_log(log_id: int, db: AsyncSession = Depends(get_db),
                     _user=Depends(require_permission("log:delete"))):
    """删除单条日志（与清空日志同属 log:delete 权限）。"""
    log = await db.get(RequestLog, log_id)
    if log is None:
        raise HTTPException(status_code=404, detail="日志不存在")
    await audit(db, _user.username, "log.delete", "log", log_id,
                {"path": log.path, "method": log.method})
    await db.delete(log)
    await db.commit()
    return {"message": "日志已删除"}
