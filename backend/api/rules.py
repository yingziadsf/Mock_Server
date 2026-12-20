import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import get_current_user, get_user_permissions, require_permission
from core.database import get_db
from models import MockRule
from models.user import User
from services import time_client
from services.audit import audit
from services.mock_engine import mock_engine
from services.response_format import detect_string_format as _detect_string_format
from services.response_format import jsonify_body as _jsonify_body

router = APIRouter()

RESERVED_PREFIX = "/mock/mock_server"

# 响应格式枚举：None/auto = 自动判断（保持旧行为）
# 合法取值集合在 _validate 中强校验，DEFAULT_CONTENT_TYPE_MAP 提供映射
RESPONSE_FORMAT_CHOICES = ("auto", "json", "xml", "html", "javascript", "text", "csv")


class RulePayload(BaseModel):
    name: str
    path: str
    method: str = "GET"
    response_type: str = "STATIC"
    response_format: Optional[str] = None
    static_body: Optional[str] = None
    script_content: Optional[str] = None
    script_timeout: Optional[int] = 5
    sandbox_config: Optional[dict] = None
    response_variables: Optional[list] = None
    response_template: Optional[str] = None
    chaos_config: Optional[dict] = None
    # 接口详情（第五十五批）：接口说明 / 请求参数 / 响应参数 / 响应示例。
    # 纯文档元数据，静态/脚本模式都可填，不参与 mock 执行。
    api_detail: Optional[dict] = None
    is_active: bool = True


def _validate(payload: RulePayload):
    if not payload.name or not payload.name.strip():
        raise HTTPException(status_code=422, detail="规则名称不能为空")
    path = payload.path.strip()
    if not path:
        raise HTTPException(status_code=422, detail="匹配路径不能为空")
    if not path.startswith("/"):
        raise HTTPException(status_code=422, detail="匹配路径必须以 / 开头")
    if path.startswith(RESERVED_PREFIX):
        raise HTTPException(status_code=422,
                            detail=f"路径前缀 {RESERVED_PREFIX} 被系统保留，不能用于 Mock 规则")
    if payload.method.upper() not in ("GET", "POST", "PUT", "DELETE", "PATCH", "ALL"):
        raise HTTPException(status_code=422, detail="不支持的 HTTP 方法")
    if payload.response_type not in ("STATIC", "SCRIPT"):
        raise HTTPException(status_code=422, detail="response_type 必须为 STATIC 或 SCRIPT")
    if payload.response_format is not None:
        fmt = payload.response_format.strip().lower()
        if fmt not in RESPONSE_FORMAT_CHOICES:
            raise HTTPException(
                status_code=422,
                detail=f"response_format 不合法，可选值：{', '.join(RESPONSE_FORMAT_CHOICES)}"
            )
        payload.response_format = fmt or None
    if payload.script_timeout is not None:
        payload.script_timeout = max(1, min(60, int(payload.script_timeout)))
    # 沙箱策略校验（v2.6）：启用文件系统操作必须配置操作目录；
    # 导入模式必须是三种合法取值；自定义包名必须是字符串数组。
    sc = payload.sandbox_config or {}
    if payload.response_type == "SCRIPT" and isinstance(sc, dict):
        if sc.get("allow_import"):
            mode = sc.get("import_mode") or "whitelist"
            if mode not in ("whitelist", "stdlib", "custom"):
                raise HTTPException(
                    status_code=422,
                    detail="import_mode 不合法，可选值：whitelist / stdlib / custom")
            pkgs = sc.get("custom_packages")
            if pkgs is not None and (
                    not isinstance(pkgs, list)
                    or not all(isinstance(p, str) and p for p in pkgs)):
                raise HTTPException(status_code=422,
                                    detail="custom_packages 必须为包文件名字符串数组")
        if sc.get("allow_filesystem"):
            if not str(sc.get("fs_allowed_dir") or "").strip():
                raise HTTPException(
                    status_code=422,
                    detail="启用「允许文件系统操作」时必须配置操作目录（fs_allowed_dir）")
    # S21: chaos_config 范围校验
    cc = payload.chaos_config
    if cc and isinstance(cc, dict):
        _validate_chaos(cc)
    # 接口详情归一化（第五十五批）：形状不合法 422，全空归一为 None
    payload.api_detail = _normalize_api_detail(payload.api_detail)


# ── 接口详情（第五十五批）────────────────────────────────────────
# 规则编辑页「接口详情」页签的存储结构：纯文档元数据（接口说明 / 请求参数 /
# 响应参数 / 响应示例），静态/脚本模式都可填写，不参与 mock 执行链路。
API_DETAIL_IN_CHOICES = ("query", "path", "header", "body")
API_DETAIL_TYPE_CHOICES = ("string", "number", "boolean", "object", "array")


def _normalize_api_detail(ad):
    """形状校验 + 归一化；全部字段为空时返回 None（不落库）。
    规范形状：
      {
        "description": str,
        "request_params": [{"name", "in", "type", "required", "note"}],
        "response_params": [{"name", "type", "required", "note"}],
        "response_example": str
      }
    """
    if ad is None:
        return None
    if not isinstance(ad, dict):
        raise HTTPException(status_code=422, detail="api_detail 必须为对象")

    def _text(v):
        return "" if v is None else str(v)

    def _rows(key, with_in):
        arr = ad.get(key)
        if arr is None:
            return []
        if not isinstance(arr, list):
            raise HTTPException(status_code=422, detail=f"api_detail.{key} 必须为数组")
        out = []
        for i, item in enumerate(arr):
            if not isinstance(item, dict):
                raise HTTPException(status_code=422, detail=f"api_detail.{key}[{i}] 必须为对象")
            row_type = _text(item.get("type")).strip() or "string"
            if row_type not in API_DETAIL_TYPE_CHOICES:
                raise HTTPException(
                    status_code=422,
                    detail=f"api_detail.{key}[{i}].type 不合法，可选值：{', '.join(API_DETAIL_TYPE_CHOICES)}")
            row = {
                "name": _text(item.get("name")).strip(),
                "type": row_type,
                "required": bool(item.get("required")),
                "note": _text(item.get("note")),
            }
            if with_in:
                loc = _text(item.get("in")).strip() or "query"
                if loc not in API_DETAIL_IN_CHOICES:
                    raise HTTPException(
                        status_code=422,
                        detail=f"api_detail.{key}[{i}].in 不合法，可选值：{', '.join(API_DETAIL_IN_CHOICES)}")
                row["in"] = loc
            out.append(row)
        return out

    description = _text(ad.get("description"))
    response_example = _text(ad.get("response_example"))
    request_params = _rows("request_params", True)
    response_params = _rows("response_params", False)
    if (not description.strip() and not response_example.strip()
            and not request_params and not response_params):
        return None
    return {
        "description": description,
        "request_params": request_params,
        "response_params": response_params,
        "response_example": response_example,
    }


def _validate_chaos(cc: dict):
    """chaos_config 范围校验（S21）：非法值 422。执行侧 chaos_injector 再钳一层防存量脏数据。"""
    def _int_in(d, key, lo, hi, section):
        v = d.get(key)
        if v is None:
            return
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            raise HTTPException(status_code=422,
                                detail=f"chaos_config.{section}.{key} 必须为数字")
        if v < lo or v > hi:
            raise HTTPException(status_code=422,
                                detail=f"chaos_config.{section}.{key} 取值范围 [{lo}, {hi}]，当前 {v}")

    delay = cc.get("delay") or {}
    if isinstance(delay, dict) and delay.get("enabled"):
        _int_in(delay, "delay_ms", 0, 60000, "delay")
        _int_in(delay, "min_ms", 0, 60000, "delay")
        _int_in(delay, "max_ms", 0, 60000, "delay")
        _int_in(delay, "percent", 0, 100, "delay")
        mn, mx = delay.get("min_ms"), delay.get("max_ms")
        if mn is not None and mx is not None and mn > mx:
            raise HTTPException(status_code=422,
                                detail=f"chaos_config.delay.min_ms ({mn}) 不能大于 max_ms ({mx})")

    timeout_cfg = cc.get("timeout") or {}
    if isinstance(timeout_cfg, dict) and timeout_cfg.get("enabled"):
        _int_in(timeout_cfg, "timeout_ms", 0, 60000, "timeout")

    error_cfg = cc.get("error") or {}
    if isinstance(error_cfg, dict) and error_cfg.get("enabled"):
        _int_in(error_cfg, "status_code", 100, 599, "error")
        body = error_cfg.get("body")
        if body is not None and len(str(body)) > 10240:
            raise HTTPException(status_code=422,
                                detail="chaos_config.error.body 不能超过 10KB")


async def _find_path_conflict(db: AsyncSession, path: str,
                              exclude_id: Optional[int] = None) -> Optional[MockRule]:
    """返回与给定匹配路径完全相同的「启用中」规则（可排除自身）。

    重复判定只比对启用中的规则（即「在用的匹配路径」）：未启用的规则不算占用路径，
    允许与其它规则同路径；保存为启用 / 启用规则时才要求路径唯一。
    """
    stmt = select(MockRule).where(MockRule.path == path, MockRule.is_active == True)  # noqa: E712
    if exclude_id is not None:
        stmt = stmt.where(MockRule.id != exclude_id)
    return (await db.execute(stmt.limit(1))).scalars().first()


def _raise_path_conflict(conflict: MockRule, path: str, action: str = "保存"):
    raise HTTPException(
        status_code=409,
        detail=f"匹配路径 {path} 与启用中的规则 #{conflict.id}「{conflict.name}」重复，不允许{action}")


# ── S4-A 沙箱高危能力门 ──────────────────────────────────────────
# 高危能力：文件系统 / 网络 / 动态执行（eval/exec）/ 非白名单导入
# 命中任一 → 需要 rule:update 或 system:manage；纯静态/沙箱全关保持零门槛。
HIGH_RISK_KEYS = ("allow_blacklist_functions", "allow_filesystem", "allow_network")


def _sandbox_is_high_risk(sc) -> bool:
    if not isinstance(sc, dict):
        return False
    if any(sc.get(k) for k in HIGH_RISK_KEYS):
        return True
    return bool(sc.get("allow_import")) and \
        (sc.get("import_mode") or "whitelist") in ("stdlib", "custom")


async def _require_high_risk_permission(db: AsyncSession, user: User):
    """高危沙箱配置的权限闸门：无 rule:update / system:manage 则 403。"""
    perms = await get_user_permissions(db, user)
    if "rule:update" not in perms and "system:manage" not in perms:
        raise HTTPException(
            status_code=403,
            detail="配置沙箱高危能力（文件系统/网络/动态执行/非白名单导入）"
                   "需要「修改规则」或「系统管理」权限")


def _serialize(rule: MockRule) -> dict:
    stored_fmt = rule.response_format  # 可能为 None
    effective_fmt = stored_fmt or "auto"

    # auto 模式下尽量嗅探出实际格式，方便前端列表展示
    if not stored_fmt:
        sniff = None
        if rule.response_type == "STATIC" and rule.static_body:
            sniff = _detect_string_format(rule.static_body) or _jsonify_body(rule.static_body)[1]
        elif rule.response_type == "SCRIPT" and rule.response_template:
            sniff = _detect_string_format(rule.response_template) or _jsonify_body(rule.response_template)[1]
        effective_fmt = sniff or "auto"

    return {
        "id": rule.id,
        "name": rule.name,
        "path": rule.path,
        "method": rule.method,
        "response_type": rule.response_type,
        "response_format": rule.response_format or "auto",
        "effective_format": effective_fmt,
        "static_body": rule.static_body,
        "script_content": rule.script_content,
        "script_timeout": rule.script_timeout,
        "sandbox_config": json.loads(rule.sandbox_config) if rule.sandbox_config else None,
        "response_variables": json.loads(rule.response_variables) if rule.response_variables else [],
        "response_template": rule.response_template,
        "chaos_config": json.loads(rule.chaos_config) if rule.chaos_config else None,
        "api_detail": json.loads(rule.api_detail) if rule.api_detail else None,
        "is_active": rule.is_active,
        "updated_at": rule.updated_at.isoformat(sep="T", timespec="seconds"),
    }


@router.get("")
async def list_rules(page: int = Query(1, ge=1), size: int = Query(10, ge=1, le=200),
                     keyword: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    query = select(MockRule)
    count_query = select(func.count(MockRule.id))
    if keyword:
        like = f"%{keyword}%"
        # 统一搜索框：规则编号 / 规则名称 / 匹配路径 / 方法 / 响应类型
        # （响应类型列同时展示模式标签与格式标签，故响应格式一并命中）
        conds = [
            MockRule.name.like(like),
            MockRule.path.like(like),
            MockRule.method.like(like),
            MockRule.response_type.like(like),
            MockRule.response_format.like(like),
        ]
        # 规则编号：支持列表里展示的「#12」形态，按数字串模糊匹配
        id_kw = keyword.strip().lstrip("#").strip()
        if id_kw:
            conds.append(cast(MockRule.id, String).like(f"%{id_kw}%"))
        # 响应类型的中文标签（列表显示「静态 / 脚本」）也能命中
        type_alias = {"静态": "STATIC", "脚本": "SCRIPT"}.get(keyword.strip())
        if type_alias:
            conds.append(MockRule.response_type == type_alias)
        cond = or_(*conds)
        query = query.where(cond)
        count_query = count_query.where(cond)
    total = (await db.execute(count_query)).scalar() or 0
    rows = (await db.execute(
        query.order_by(MockRule.id.desc()).offset((page - 1) * size).limit(size)
    )).scalars().all()
    return {"total": total, "page": page, "size": size, "items": [_serialize(r) for r in rows]}


@router.post("")
async def create_rule(payload: RulePayload, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_user)):
    _validate(payload)
    # S4-A 沙箱高危能力门：命中高危配置时要求 rule:update / system:manage
    if _sandbox_is_high_risk(payload.sandbox_config):
        await _require_high_risk_permission(db, user)
    path = payload.path.strip()
    # 匹配路径查重：保存为启用时不允许与启用中的规则路径相同
    if payload.is_active:
        conflict = await _find_path_conflict(db, path)
        if conflict is not None:
            _raise_path_conflict(conflict, path)
    rule = MockRule(
        name=payload.name.strip(), path=path, method=payload.method.upper(),
        response_type=payload.response_type, response_format=payload.response_format,
        static_body=payload.static_body,
        script_content=payload.script_content, script_timeout=payload.script_timeout,
        sandbox_config=json.dumps(payload.sandbox_config, ensure_ascii=False) if payload.sandbox_config else None,
        response_variables=json.dumps(payload.response_variables, ensure_ascii=False) if payload.response_variables else None,
        response_template=payload.response_template,
        chaos_config=json.dumps(payload.chaos_config, ensure_ascii=False) if payload.chaos_config else None,
        api_detail=json.dumps(payload.api_detail, ensure_ascii=False) if payload.api_detail else None,
        is_active=payload.is_active, updated_at=time_client.get_now(),
    )
    db.add(rule)
    try:
        await db.flush()  # 取 rule.id 供审计
        await audit(db, user.username, "rule.create", "rule", rule.id,
                    {"name": payload.name, "path": path, "method": payload.method.upper(),
                     "is_active": payload.is_active})
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409,
                            detail=f"匹配路径 {path} 已被启用中的规则占用，不允许保存")
    await db.refresh(rule)
    await mock_engine.reload()
    return _serialize(rule)


@router.get("/check-path")
async def check_path_conflict(path: str = Query(...), exclude_id: Optional[int] = None,
                              db: AsyncSession = Depends(get_db)):
    """匹配路径实时查重（前端输入匹配路径时调用）：
    返回该路径是否已被「启用中」的规则占用，exclude_id 用于编辑时排除自身。"""
    target = path.strip()
    if not target:
        return {"conflict": False, "rule": None}
    conflict = await _find_path_conflict(db, target, exclude_id)
    if conflict is None:
        return {"conflict": False, "rule": None}
    return {
        "conflict": True,
        "rule": {
            "id": conflict.id,
            "name": conflict.name,
            "path": conflict.path,
            "method": conflict.method,
        },
    }


@router.get("/{rule_id}")
async def get_rule(rule_id: int, db: AsyncSession = Depends(get_db)):
    rule = await db.get(MockRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    return _serialize(rule)


@router.put("/{rule_id}")
async def update_rule(rule_id: int, payload: RulePayload, db: AsyncSession = Depends(get_db),
                      _user=Depends(require_permission("rule:update"))):
    rule = await db.get(MockRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    _validate(payload)
    path = payload.path.strip()
    # 匹配路径查重（排除自身）：保存为启用时不允许与启用中的规则路径相同
    if payload.is_active:
        conflict = await _find_path_conflict(db, path, exclude_id=rule_id)
        if conflict is not None:
            _raise_path_conflict(conflict, path)
    rule.name = payload.name.strip()
    rule.path = path
    rule.method = payload.method.upper()
    rule.response_type = payload.response_type
    rule.response_format = payload.response_format
    rule.static_body = payload.static_body
    rule.script_content = payload.script_content
    rule.script_timeout = payload.script_timeout
    rule.sandbox_config = json.dumps(payload.sandbox_config, ensure_ascii=False) if payload.sandbox_config else None
    rule.response_variables = json.dumps(payload.response_variables, ensure_ascii=False) if payload.response_variables else None
    rule.response_template = payload.response_template
    rule.chaos_config = json.dumps(payload.chaos_config, ensure_ascii=False) if payload.chaos_config else None
    rule.api_detail = json.dumps(payload.api_detail, ensure_ascii=False) if payload.api_detail else None
    rule.is_active = payload.is_active
    rule.updated_at = time_client.get_now()
    await audit(db, _user.username, "rule.update", "rule", rule.id,
                {"name": rule.name, "path": path, "is_active": payload.is_active})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409,
                            detail=f"匹配路径 {path} 已被启用中的规则占用，不允许保存")
    await mock_engine.reload()
    return _serialize(rule)


@router.delete("/{rule_id}")
async def delete_rule(rule_id: int, db: AsyncSession = Depends(get_db),
                      _user=Depends(require_permission("rule:delete"))):
    rule = await db.get(MockRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    await audit(db, _user.username, "rule.delete", "rule", rule.id,
                {"name": rule.name, "path": rule.path})
    await db.delete(rule)
    await db.commit()
    await mock_engine.reload()
    return {"message": "规则已删除"}


@router.patch("/{rule_id}/toggle")
async def toggle_rule(rule_id: int, db: AsyncSession = Depends(get_db),
                      _user=Depends(require_permission("rule:update"))):
    """启停规则同样属于「修改规则」：此前漏了校验，
    导致无 rule:update 权限的用户仍可绕过前端开关改规则状态。"""
    rule = await db.get(MockRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    # 启用前查重：启用中的规则不允许与其它启用中规则共用同一匹配路径
    if not rule.is_active:
        conflict = await _find_path_conflict(db, rule.path, exclude_id=rule.id)
        if conflict is not None:
            _raise_path_conflict(conflict, rule.path, action="启用")
    rule.is_active = not rule.is_active
    rule.updated_at = time_client.get_now()
    await audit(db, _user.username, "rule.toggle", "rule", rule.id,
                {"name": rule.name, "path": rule.path, "is_active": rule.is_active})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409,
                            detail=f"匹配路径 {rule.path} 已被启用中的规则占用，不允许启用")
    await mock_engine.reload()
    return _serialize(rule)
