# -*- coding: utf-8 -*-
"""响应格式工具（S23）：从 mock_engine 下沉，供 rules.py / mock_engine.py 共用。"""
import json
import re
from typing import Optional, Tuple

# 响应格式 → Content-Type 映射
FORMAT_CONTENT_TYPE = {
    "json": "application/json; charset=utf-8",
    "xml": "application/xml; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "javascript": "application/javascript; charset=utf-8",
    "text": "text/plain; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
}


def detect_string_format(text: str) -> Optional[str]:
    """字符串内容嗅探：根据开头特征判断文件格式。
    返回 FORMAT_CONTENT_TYPE 的 key（json/xml/html/javascript/csv/text），
    或 None 表示不确定交给调用方默认。"""
    head = text.lstrip()[:200].lower()

    if head.startswith("<!doctype html") or head.startswith("<html"):
        return "html"
    if head.startswith("<?xml") or head.startswith("<!doctype xml"):
        return "xml"
    if head.startswith("<") and not head.startswith("<!"):
        html_tags = ("<body", "<div", "<span", "<h1", "<h2", "<p>", "<a ",
                     "<ul", "<ol", "<li", "<img", "<br", "<meta", "<link",
                     "<table", "<input", "<form", "<button")
        if not head.startswith(html_tags):
            return "xml"

    if head.startswith("window.") or head.startswith("var ") or head.startswith("let ") \
            or head.startswith("const ") or head.startswith("function ") \
            or (head.startswith("(") and "function" in head[:60]):
        return "javascript"
    if re.match(r'^[a-zA-Z_$][a-zA-Z0-9_$.]*\s*\(', head) and "<" not in head[:60]:
        return "javascript"

    lines = text.splitlines()[:5]
    if len(lines) >= 2:
        counts = [ln.count(",") for ln in lines if ln.strip()]
        if counts and min(counts) >= 1 and max(counts) - min(counts) <= 1:
            sample = lines[0]
            if "<" not in sample and "{" not in sample and "[" not in sample:
                return "csv"

    return None


def jsonify_body(body) -> Tuple[str, str]:
    """返回 (content, media_type)。dict/list 自动 JSON 序列化；
    字符串则结合内容嗅探判断 json/xml/html/javascript/csv/text。"""
    if isinstance(body, (dict, list)):
        return json.dumps(body, ensure_ascii=False), "application/json"
    if isinstance(body, str):
        text = body.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                json.loads(text)
                return body, "application/json"
            except (json.JSONDecodeError, ValueError):
                pass
        fmt = detect_string_format(text)
        if fmt and fmt in FORMAT_CONTENT_TYPE:
            return body, FORMAT_CONTENT_TYPE[fmt]
        return body, "text/plain; charset=utf-8"
    return json.dumps(body, ensure_ascii=False), "application/json"


def override_media_type(base_media_type: str, response_format: Optional[str]) -> str:
    """根据规则的 response_format 覆盖（或保留自动判断的）Content-Type。"""
    fmt = (response_format or "auto").lower()
    return FORMAT_CONTENT_TYPE.get(fmt, base_media_type)
