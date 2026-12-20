"""AI 生成规则脚本接口：
- POST /ai/generate-script  —— 按需求描述/示例数据生成沙箱脚本（含校验重试闭环）
- POST /ai/test-connection  —— 模型连通性探测（系统设置页用）

模型配置存于系统设置（services/settings_store.py 的 ai_* 键），
生成服务见 services/ai_service.py。
"""
from typing import Optional

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import require_permission
from core.database import get_db
from models import MockRule, User
from services import ai_service
from services.audit import audit
from services.settings_store import load_settings

router = APIRouter()


class AiGenerateRequest(BaseModel):
    need: str = Field(..., min_length=1, description="脚本需求描述")
    sample: Optional[str] = Field(None, description="示例数据（请求报文等），可选")
    model_key: Optional[str] = Field(None, description="模型 label；空 = 默认模型")
    sandbox_config: Optional[dict] = Field(
        None, description="沙箱配置；空且给了 rule_id 时取规则已存配置")
    rule_id: Optional[int] = Field(None, description="关联规则 ID（取其沙箱配置），可选")
    prev_script: Optional[str] = Field(None, description="上一版脚本（细化场景）")
    feedback: Optional[str] = Field(None, description="修改反馈（细化场景）")


class AiTestConnectionRequest(BaseModel):
    model_key: Optional[str] = Field(None, description="已保存模型的 label")
    api_base: Optional[str] = Field(None, description="未保存配置的网关地址")
    model: Optional[str] = Field(None, description="未保存配置的模型名")
    api_key: Optional[str] = Field(None, description="密钥；空/掩码样式自动取库中现值")
    timeout: Optional[int] = Field(None, ge=1, le=60, description="探测超时（秒）")


@router.post("/generate-script")
async def generate_script(req: AiGenerateRequest, db: AsyncSession = Depends(get_db),
                          user: User = Depends(require_permission(["rule:update", "system:manage"]))):
    sandbox_cfg = req.sandbox_config
    if req.rule_id is not None:
        rule = await db.get(MockRule, req.rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="规则不存在")
        if sandbox_cfg is None and rule.sandbox_config:
            try:
                sandbox_cfg = json.loads(rule.sandbox_config)
            except ValueError:
                sandbox_cfg = None

    try:
        result = await ai_service.generate_script(
            need=req.need, sample=req.sample, model_key=req.model_key,
            sandbox_config=sandbox_cfg,
            prev_script=req.prev_script, feedback=req.feedback)
    except ai_service.AiServiceError as e:
        await audit(db, user.username, "ai.generate_script", "rule", req.rule_id,
                    {"success": False, "error_type": e.type,
                     "model": req.model_key, "attempts": 0})
        await db.commit()
        return {
            "success": False, "script": None, "explanation": None,
            "required_sandbox": {}, "check": None, "attempts": 0,
            "model": req.model_key, "error": e.message, "error_type": e.type,
        }

    await audit(db, user.username, "ai.generate_script", "rule", req.rule_id,
                {"success": result["success"], "error_type": result["error_type"],
                 "model": result["model"], "attempts": result["attempts"]})
    await db.commit()
    return result


@router.post("/test-connection")
async def test_connection(req: AiTestConnectionRequest,
                          user: User = Depends(require_permission("system:manage"))):
    timeout = req.timeout or 10
    if req.api_base and req.model:
        api_key = req.api_key or ""
        if not api_key or api_key.startswith("***"):
            # 掩码/空密钥：从库中按 label 或 (api_base, model) 找现值
            saved = [m for m in (load_settings().get("ai_models") or [])
                     if isinstance(m, dict)]
            match = next((m for m in saved if req.model_key and m.get("label") == req.model_key), None)
            if match is None:
                match = next((m for m in saved
                              if m.get("api_base") == req.api_base.rstrip("/")
                              and m.get("model") == req.model), None)
            api_key = (match or {}).get("api_key") or ""
        cfg = {"api_base": req.api_base.rstrip("/"), "model": req.model, "api_key": api_key}
    else:
        try:
            cfg = ai_service.get_model_config(req.model_key)
        except ai_service.AiServiceError as e:
            return {"ok": False, "error": e.message, "error_type": e.type,
                    "latency_ms": 0}
    return ai_service.test_connection(cfg, timeout=timeout)
