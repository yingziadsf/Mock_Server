# -*- coding: utf-8 -*-
"""通用请求体解析辅助（mock 脚本沙箱内建 `parse` 全局对象）。

与 `soap` 对象配套：`soap` 负责 SOAP 报文的解析/构造，
`parse` 负责 JSON / 表单 / 通用 XML 等常见格式的解析。
纯宿主实现（不经过沙箱 __import__），默认沙箱策略即用。

脚本内用法（统一返回 {"ok", ..., "error"}，失败不抛异常）：
    r = parse.json(request.body)   # {"ok", "data", "error"}
    r = parse.form(request.body)   # {"ok", "data", "error"}  表单 a=1&b=2
    r = parse.xml(request.body)    # {"ok", "root", "data", "error"}  通用 XML
    r = parse.soap(request.body)   # 同 soap.parse（含 header/method/namespace/params）
"""
import json
from typing import Any, Dict, Union
from urllib.parse import parse_qsl

from services.soap_helper import SOAP_HELPER, _local_name, _to_parse_bytes

try:
    import xml.etree.ElementTree as ET
except Exception:  # pragma: no cover - 标准库必在，防御性兜底
    ET = None


def _fail(error):
    # type: (str) -> Dict[str, Any]
    return {"ok": False, "data": {}, "error": error}


def _merge_param(result, name, value):
    # type: (Dict[str, Any], str, Any) -> None
    """同名重复键合并为 list（与 soap.parse 的 params 结构一致）。"""
    if name in result:
        existing = result[name]
        if isinstance(existing, list):
            existing.append(value)
        else:
            result[name] = [existing, value]
    else:
        result[name] = value


class ParseHelper(object):
    """常见请求体格式解析辅助。脚本内通过全局对象 parse 调用。"""

    def json(self, body):
        # type: (Union[str, bytes]) -> Dict[str, Any]
        """解析 JSON 请求体。

        返回 {"ok", "data", "error"}：data 为解析结果
        （dict / list / 标量，通常为 dict）；失败返回 ok=False + 中文 error。
        """
        if not isinstance(body, (str, bytes)):
            return _fail("请求体必须是字符串，实际为 %s" % type(body).__name__)
        try:
            text = body.decode("utf-8") if isinstance(body, bytes) else body
        except Exception as e:  # noqa: BLE001
            return _fail("请求体解码失败: %s" % e)
        if not text.strip():
            return _fail("请求体为空，无法解析 JSON")
        try:
            data = json.loads(text)
        except Exception as e:  # noqa: BLE001
            return _fail("JSON 解析失败: %s" % e)
        return {"ok": True, "data": data, "error": None}

    def form(self, body):
        # type: (Union[str, bytes]) -> Dict[str, Any]
        """解析表单请求体（application/x-www-form-urlencoded，即 a=1&b=2）。

        返回 {"ok", "data", "error"}：data 为 {字段名: 值} dict，
        同名重复字段合为 list；失败返回 ok=False + 中文 error。
        """
        if not isinstance(body, (str, bytes)):
            return _fail("请求体必须是字符串，实际为 %s" % type(body).__name__)
        try:
            text = body.decode("utf-8") if isinstance(body, bytes) else body
        except Exception as e:  # noqa: BLE001
            return _fail("请求体解码失败: %s" % e)
        if not text.strip():
            return _fail("请求体为空，无法解析表单")
        try:
            pairs = parse_qsl(text, keep_blank_values=True)
        except Exception as e:  # noqa: BLE001
            return _fail("表单解析失败: %s" % e)
        data = {}  # type: Dict[str, Any]
        for name, value in pairs:
            _merge_param(data, name, value)
        return {"ok": True, "data": data, "error": None}

    def xml(self, body):
        # type: (Union[str, bytes]) -> Dict[str, Any]
        """解析通用 XML 请求体（非 SOAP，如 <order><id>1</id></order>）。

        返回 {"ok", "root", "data", "error"}：
        - root：根元素名（不含命名空间前缀）
        - data：根元素的参数 dict（去命名空间，嵌套 dict，
          混合文本用 "#text" 键，同名重复元素合为 list，结构同 soap.parse 的 params）
        失败返回 ok=False + 中文 error，不抛异常。
        """
        if ET is None:
            return _fail("当前环境不支持 XML 解析")
        if not isinstance(body, (str, bytes)):
            return _fail("请求体必须是字符串，实际为 %s" % type(body).__name__)
        if not body.strip():
            return _fail("请求体为空，无法解析 XML")
        try:
            root = ET.fromstring(_to_parse_bytes(body))
        except Exception as e:  # noqa: BLE001
            return _fail("XML 解析失败: %s" % e)
        try:
            data = SOAP_HELPER._children_to_params(root)
        except ValueError as e:
            return _fail(str(e))
        return {"ok": True, "root": _local_name(root.tag),
                "data": data, "error": None}

    def soap(self, body):
        # type: (Union[str, bytes]) -> Dict[str, Any]
        """解析 SOAP 报文（等价 soap.parse）。

        返回 {"ok", "method", "namespace", "params", "header", "error"}，
        详见脚本配置说明「SOAP 解析辅助」章节。
        """
        return SOAP_HELPER.parse(body)


PARSE_HELPER = ParseHelper()
