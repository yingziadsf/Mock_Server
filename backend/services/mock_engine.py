"""Mock 规则匹配引擎：内存规则字典 + 精确/通配匹配 + 响应生成"""
import json
import re
import time
from typing import Dict, List, Optional, Tuple

from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from sqlalchemy import select

from core.config import MAX_BODY_SIZE
from models import MockRule

from .chaos_injector import ChaosDisconnect, apply_chaos
from .log_collector import log_collector
from .script_sandbox import build_request_context, execute_script_async


def _pattern_to_regex(pattern: str) -> re.Pattern:
    # 通配符 * 匹配任意字符（含 /）
    regex = "".join(".*" if ch == "*" else re.escape(ch) for ch in pattern)
    return re.compile(f"^{regex}$")


def _script_error_body(exec_result: dict) -> dict:
    """脚本执行失败的对外响应体：主报错 + 分类 + 技术细节（与 /scripts/test 同源）。

    error 是中文友好报错（【分类】+出错位置+原因+提示），
    detail 只含用户脚本调用栈，不再混入沙箱内部堆栈。"""
    body = {"error": exec_result["error"]}
    if exec_result.get("error_type"):
        body["error_type"] = exec_result["error_type"]
    if exec_result.get("error_detail"):
        body["detail"] = exec_result["error_detail"]
    return body


from services.response_format import (
    FORMAT_CONTENT_TYPE,
    detect_string_format,
    jsonify_body,
    override_media_type,
)

# S23: 旧名别名（兼容 scripts.py 等既有引用，下版本可移除）
_detect_string_format = detect_string_format
_jsonify_body = jsonify_body
_override_media_type = override_media_type


class MockEngine:
    def __init__(self):
        self.rules: List[dict] = []

    async def reload(self):
        from core.database import SessionLocal

        async with SessionLocal() as session:
            rows = (await session.execute(
                select(MockRule).where(MockRule.is_active.is_(True))
            )).scalars().all()
            self.rules = [self._rule_to_dict(r) for r in rows]

    @staticmethod
    def _rule_to_dict(r: MockRule) -> dict:
        d = {
            "id": r.id,
            "name": r.name,
            "path": r.path,
            "method": r.method.upper(),
            "response_type": r.response_type,
            "response_format": r.response_format,
            "static_body": r.static_body,
            "script_content": r.script_content,
            "script_timeout": r.script_timeout,
            "sandbox_config": json.loads(r.sandbox_config) if r.sandbox_config else None,
            "response_variables": json.loads(r.response_variables) if r.response_variables else [],
            "response_template": r.response_template,
            "chaos_config": json.loads(r.chaos_config) if r.chaos_config else None,
        }
        # S19: 通配规则正则预编译（reload 时一次，match 直接用）
        d["_regex"] = _pattern_to_regex(r.path) if "*" in r.path else None
        return d

    def match(self, path: str, method: str) -> Optional[dict]:
        method = method.upper()
        exact = [r for r in self.rules if r["path"] == path and r["method"] in (method, "ALL")]
        if exact:
            return exact[0]
        wildcard = [r for r in self.rules
                    if r.get("_regex")
                    and r["method"] in (method, "ALL")
                    and r["_regex"].match(path)]
        if wildcard:
            # 更具体的模式（更长）优先
            wildcard.sort(key=lambda r: len(r["path"]), reverse=True)
            return wildcard[0]
        return None

    @staticmethod
    def _substitute_template(template: str, variables: list, script_output: dict) -> str:
        result = template
        defined_keys = {v.get("key") for v in (variables or [])}
        for var in variables or []:
            key = var.get("key")
            placeholder = "${" + key + "}"
            if placeholder not in result:
                continue
            if script_output and key in script_output:
                value = script_output[key]
                if isinstance(value, bool):
                    text = "true" if value else "false"
                elif isinstance(value, (int, float)):
                    text = str(value)
                elif isinstance(value, (dict, list)):
                    text = json.dumps(value, ensure_ascii=False)
                else:
                    text = str(value)
            else:
                text = ""  # 缺少 key -> 空字符串
            result = result.replace(placeholder, text)
        # 模板中引用了未定义变量 -> 原样保留（不做处理）
        return result

    async def handle_mock_request(self, request: Request, path: str) -> Response:
        start = time.perf_counter()
        full_path = "/" + path.lstrip("/")
        method = request.method
        query_string = request.url.query
        query_params = dict(request.query_params)
        headers = dict(request.headers)
        # 客户端 IP：反向代理场景取 X-Forwarded-For 首段，直连取 request.client.host
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            client_ip = fwd.split(",")[0].strip()
        else:
            client_ip = request.client.host if request.client else ""

        # 请求体大小限制（S11）：Content-Length 非法给 400；body 流式累计
        # 超限 413，不再 request.body() 全量二次缓存进内存。
        body = ""
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > MAX_BODY_SIZE:
                    return JSONResponse({"error": "请求体超过 10MB 限制"}, status_code=413)
            except (TypeError, ValueError):
                return JSONResponse({"error": "无效的 Content-Length"}, status_code=400)
        buf = b""
        try:
            async for chunk in request.stream():
                buf += chunk
                if len(buf) > MAX_BODY_SIZE:
                    return JSONResponse({"error": "请求体超过 10MB 限制"}, status_code=413)
        except Exception:
            pass
        body = buf.decode("utf-8", errors="replace")

        log_kwargs = {
            "method": method,
            "path": full_path,
            "query_string": (query_string or None),
            "request_headers": log_collector.mask_headers(headers),
            "request_body": body or None,
            "client_ip": client_ip or None,
            "_content_type": headers.get("content-type", ""),
        }

        rule = self.match(full_path, method)
        if rule is None:
            resp = JSONResponse(
                {"error": f"未匹配的 Mock 规则: {method} {full_path}"}, status_code=404)
            await self._log(log_kwargs, 404, dict(resp.headers), resp.body.decode(), start, None, None)
            return resp

        # 混沌注入
        try:
            chaos_resp = await apply_chaos(rule["chaos_config"], request)
        except ChaosDisconnect:
            async def disconnect_stream():
                raise OSError("connection reset by peer (chaos injected)")
                yield  # pragma: no cover

            await self._log(log_kwargs, 0, {}, "", start, rule["id"], rule["name"])
            return StreamingResponse(disconnect_stream(), status_code=200)

        if chaos_resp is not None:
            await self._log(log_kwargs, chaos_resp.status_code, dict(chaos_resp.headers),
                            chaos_resp.body.decode("utf-8", errors="replace"), start, rule["id"], rule["name"])
            return chaos_resp

        # 响应生成
        if rule["response_type"] == "STATIC":
            content, media_type = _jsonify_body(rule["static_body"] or "")
            media_type = _override_media_type(media_type, rule.get("response_format"))
            resp = Response(content=content, status_code=200, media_type=media_type)
            await self._log(log_kwargs, 200, dict(resp.headers), content, start, rule["id"], rule["name"])
            return resp

        # SCRIPT 模式
        request_ctx = build_request_context(method, full_path, query_params, headers, body, client_ip)
        sandbox_cfg = rule["sandbox_config"] or {}
        if rule["script_timeout"]:
            sandbox_cfg = {**sandbox_cfg, "timeout": rule["script_timeout"]}
        exec_result = await execute_script_async(rule["script_content"] or "", sandbox_cfg, request_ctx)

        if exec_result.get("busy"):
            resp = JSONResponse(_script_error_body(exec_result), status_code=503)
            await self._log(log_kwargs, 503, dict(resp.headers),
                            resp.body.decode("utf-8", errors="replace"), start, rule["id"],
                            rule["name"], print_output=exec_result.get("print_output"))
            return resp

        if not exec_result["success"]:
            resp = JSONResponse(_script_error_body(exec_result), status_code=500)
            await self._log(log_kwargs, 500, dict(resp.headers),
                            resp.body.decode("utf-8", errors="replace"), start, rule["id"],
                            rule["name"], print_output=exec_result.get("print_output"))
            return resp

        resp_ctx = exec_result["response"]
        status_code = int(resp_ctx.get("status_code") or 200)
        resp_headers = resp_ctx.get("headers") or {}

        script_output = exec_result["script_output"]
        resp_body = resp_ctx.get("body")
        if script_output is not None and rule["response_template"]:
            content = self._substitute_template(
                rule["response_template"], rule["response_variables"], script_output)
            media_type = "application/json" if content.strip().startswith(("{", "[")) \
                else "text/plain; charset=utf-8"
        elif script_output is not None and resp_body is None:
            # return {...} 且未配置响应模板、脚本也没设 response["body"]：
            # dict 直接序列化为 JSON 响应（模板「改这里就能用」的默认语义）
            content, media_type = _jsonify_body(script_output)
        else:
            content, media_type = _jsonify_body(resp_body)

        media_type = _override_media_type(media_type, rule.get("response_format"))
        resp = Response(content=content, status_code=status_code, media_type=media_type)
        for k, v in resp_headers.items():
            resp.headers[k] = str(v)
        await self._log(log_kwargs, status_code, dict(resp.headers), content, start, rule["id"],
                        rule["name"], print_output=exec_result.get("print_output"))
        return resp

    async def _log(self, base: dict, status: int, resp_headers: dict, resp_body: str,
                   start: float, rule_id: Optional[int], rule_name: Optional[str] = None,
                   print_output: Optional[list] = None):
        # S22: body 脱敏 —— 默认 masked，settings.log_body_mode 可切 full/off
        from services.log_collector import mask_payload
        from services.settings_store import load_settings
        try:
            body_mode = (load_settings() or {}).get("log_body_mode", "masked")
        except Exception:
            body_mode = "masked"

        req_ct = (base.get("_content_type") or "")
        resp_ct = (resp_headers or {}).get("content-type", "")

        req_body = base.get("request_body")
        if body_mode == "off":
            req_body = None
        elif body_mode == "masked" and req_body:
            req_body = mask_payload(req_body, req_ct)

        out_body = resp_body or None
        if body_mode == "off":
            out_body = None
        elif body_mode == "masked" and out_body:
            out_body = mask_payload(out_body, resp_ct)

        # 用脱敏后的值覆盖 base 中的原始值
        log_base = {k: v for k, v in base.items() if not k.startswith("_")}
        log_base["request_body"] = req_body

        await log_collector.enqueue(
            **log_base,
            response_status=status,
            response_headers=json.dumps(resp_headers, ensure_ascii=False) if resp_headers else None,
            response_body=out_body,
            script_print_output=json.dumps(print_output, ensure_ascii=False) if print_output else None,
            duration_ms=round((time.perf_counter() - start) * 1000, 2),
            matched_rule_id=rule_id,
            rule_name=rule_name,
        )


mock_engine = MockEngine()
