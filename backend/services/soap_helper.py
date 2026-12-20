# -*- coding: utf-8 -*-
"""SOAP/XML 解析辅助（mock 脚本沙箱内建 `soap` 全局对象）。

纯宿主实现：内部使用 xml.etree.ElementTree，不经过沙箱 __import__，
mock 脚本在默认沙箱策略（allow_import=False）下即可直接使用，
无需开启「允许导入模块」。

脚本内用法：
    info = soap.parse(request.body)
    # {"ok": bool, "method": str, "namespace": str, "params": dict, "error": str|None}
    response["body"] = soap.response("getUser", {"name": "张三"}, namespace="http://example.com/")
    response["body"] = soap.fault("soap:Client", "Invalid request")

安全说明：
- xml.etree 不解析外部实体（XXE 安全）；
- parse 限制嵌套深度（32 层），配合引擎层 10MB 请求体上限兜底；
- 对脚本暴露的方法名不以下划线开头（避开 safer_getattr 拦截），
  返回值仅 dict/str 等安全类型，不暴露 Element 节点对象。
"""
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, Optional, Union

SOAP11_NS = "http://schemas.xmlsoap.org/soap/envelope/"
SOAP12_NS = "http://www.w3.org/2003/05/soap-envelope"

# 嵌套深度上限（防超深嵌套拖垮解析）
MAX_DEPTH = 32

# XML 声明中的 encoding 属性（解析前统一改写为 UTF-8，见 _to_parse_bytes）
_DECL_ENCODING_RE = re.compile(r'(encoding\s*=\s*)([\'"])[^\'"]*\2', re.IGNORECASE)


def _local_name(tag):
    # type: (Any) -> str
    """取标签本地名（去掉 {namespace} 前缀）。"""
    if not isinstance(tag, str):
        return ""
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def _namespace_of(tag):
    # type: (Any) -> str
    """取标签命名空间 URI。"""
    if isinstance(tag, str) and tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _to_parse_bytes(body):
    # type: (Union[str, bytes]) -> bytes
    """统一转为 bytes 交给 ElementTree 解析。

    str 带 <?xml ... encoding="X"?> 声明时，部分解析器对 Unicode 输入严格；
    且 request.body 已按 utf-8 解码，故把声明中的 encoding 改写为 UTF-8
    后重新编码，保证声明与实际字节一致。
    """
    if isinstance(body, bytes):
        return body
    text = body
    if text.lstrip()[:5] == "<?xml":
        text = _DECL_ENCODING_RE.sub(r"\1\2UTF-8\2", text, count=1)
    return text.encode("utf-8")


class SoapHelper(object):
    """SOAP 报文解析/构造辅助。脚本内通过全局对象 soap 调用。"""

    def parse(self, body):
        # type: (Union[str, bytes]) -> Dict[str, Any]
        """解析 SOAP 请求体。

        返回 {"ok", "method", "namespace", "params", "header", "error"}：
        - method：Body 下第一个子元素的本地名（接口方法名）
        - namespace：方法元素的命名空间 URI
        - params：去命名空间的参数 dict，值为文本或嵌套 dict
          （元素既有文本又有子元素时文本存 "#text" 键；同名重复元素合为 list）
        - header：<soap:Header> 下第一个元素的参数 dict（结构同 params），
          无 Header 或 Header 为空时为 {}
        - 解析失败返回 ok=False + 中文 error，不抛异常。
        """
        result = {"ok": False, "method": "", "namespace": "", "params": {}, "header": {}, "error": None}
        if not isinstance(body, (str, bytes)):
            result["error"] = "请求体必须是字符串，实际为 %s" % type(body).__name__
            return result
        if isinstance(body, str):
            if not body.strip():
                result["error"] = "请求体为空，无法解析 SOAP 报文"
                return result
        elif not body.strip():
            result["error"] = "请求体为空，无法解析 SOAP 报文"
            return result

        try:
            root = ET.fromstring(_to_parse_bytes(body))
        except ET.ParseError as e:
            result["error"] = "XML 解析失败: %s" % e
            return result
        except Exception as e:  # noqa: BLE001 - 解析类异常统一收敛为 ok=False
            result["error"] = "XML 解析失败: %s" % e
            return result

        root_local = _local_name(root.tag)
        if root_local == "Envelope":
            body_el = None
            header_el = None
            for child in root:
                local = _local_name(child.tag)
                if local == "Body" and body_el is None:
                    body_el = child
                elif local == "Header" and header_el is None:
                    header_el = child
            if body_el is None:
                result["error"] = "SOAP 报文缺少 Body 元素"
                return result
        elif root_local == "Body":
            body_el = root
            header_el = None
        else:
            result["error"] = "不是 SOAP 报文：根元素应为 Envelope，实际为 <%s>" % root_local
            return result

        # Header 提取：Header 下第一个元素的参数 dict（无 Header / 空 Header → {}）
        header = {}  # type: Dict[str, Any]
        if header_el is not None:
            header_child = None
            for child in header_el:
                header_child = child
                break
            if header_child is not None:
                try:
                    header = self._children_to_params(header_child)
                except ValueError as e:
                    result["error"] = str(e)
                    return result

        method_el = None
        for child in body_el:
            method_el = child
            break
        if method_el is None:
            result["error"] = "SOAP Body 为空，找不到接口方法元素"
            return result

        params = {}  # type: Dict[str, Any]
        try:
            params = self._children_to_params(method_el)
        except ValueError as e:
            result["error"] = str(e)
            return result

        result["ok"] = True
        result["method"] = _local_name(method_el.tag)
        result["namespace"] = _namespace_of(method_el.tag)
        result["params"] = params
        result["header"] = header
        return result

    def envelope(self, body_xml, soap_ns=SOAP11_NS):
        # type: (str, Optional[str]) -> str
        """把一段 XML 包进 SOAP Envelope/Body，返回完整报文字符串。"""
        inner = "" if body_xml is None else str(body_xml)
        ns = soap_ns or SOAP11_NS
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<soap:Envelope xmlns:soap="%s">'
            "<soap:Body>%s</soap:Body>"
            "</soap:Envelope>" % (ns, inner)
        )

    def response(self, method, params, namespace=""):
        # type: (str, Dict[str, Any], str) -> str
        """生成 {method}Response SOAP 应答（完整 Envelope）。

        - params：dict；标量→元素文本，dict→嵌套元素，list→同名重复元素
        - namespace：业务命名空间（方法元素的 xmlns）
        - 内部用 ElementTree 构树序列化，文本自动转义。
        """
        name = "" if method is None else str(method).strip()
        if not name:
            return self.fault("soap:Server", "生成响应失败：方法名为空")
        ns = "" if namespace is None else str(namespace)
        tag = "{%s}%sResponse" % (ns, name) if ns else "%sResponse" % name

        if ns:
            # 命名空间注册为默认命名空间，输出无 ns0: 前缀（贴近常见 SOAP 报文风格）
            ET.register_namespace("", ns)
        resp_el = ET.Element(tag)
        self._fill_element(resp_el, params)
        inner = ET.tostring(resp_el, encoding="unicode")
        return self.envelope(inner)

    def fault(self, faultcode, faultstring, detail=""):
        # type: (str, str, str) -> str
        """生成 SOAP 1.1 Fault 报文（完整 Envelope），文本自动转义。"""
        ET.register_namespace("soap", SOAP11_NS)
        root_el = ET.Element("{%s}Envelope" % SOAP11_NS)
        body_el = ET.SubElement(root_el, "{%s}Body" % SOAP11_NS)
        fault_el = ET.SubElement(body_el, "{%s}Fault" % SOAP11_NS)
        fc = ET.SubElement(fault_el, "faultcode")
        fc.text = "" if faultcode is None else str(faultcode)
        fs = ET.SubElement(fault_el, "faultstring")
        fs.text = "" if faultstring is None else str(faultstring)
        detail_text = "" if detail is None else str(detail)
        if detail_text:
            dt = ET.SubElement(fault_el, "detail")
            dt.text = detail_text
        return (
            '<?xml version="1.0" encoding="UTF-8"?>'
            + ET.tostring(root_el, encoding="unicode")
        )

    def _children_to_params(self, el):
        # type: (Any) -> Dict[str, Any]
        """元素的子元素 → 去命名空间参数 dict（parse 中 params/header 共用）。"""
        result = {}  # type: Dict[str, Any]
        for child in el:
            name = _local_name(child.tag)
            value = self._element_to_value(child, 1)
            if name in result:
                existing = result[name]
                if isinstance(existing, list):
                    existing.append(value)
                else:
                    result[name] = [existing, value]
            else:
                result[name] = value
        return result

    def _element_to_value(self, el, depth):
        # type: (Any, int) -> Any
        """Element → 文本 / 嵌套 dict（"#text" 存混合文本）。"""
        if depth > MAX_DEPTH:
            raise ValueError("SOAP 报文嵌套层级过深（超过 %d 层）" % MAX_DEPTH)
        children = list(el)
        if not children:
            return el.text if el.text is not None else ""
        result = {}  # type: Dict[str, Any]
        text = (el.text or "").strip()
        if text:
            result["#text"] = text
        for child in children:
            name = _local_name(child.tag)
            value = self._element_to_value(child, depth + 1)
            if name in result:
                existing = result[name]
                if isinstance(existing, list):
                    existing.append(value)
                else:
                    result[name] = [existing, value]
            else:
                result[name] = value
        return result

    def _fill_element(self, el, params):
        # type: (Any, Any) -> None
        """params dict → 子元素（与 parse 的结构互逆）。"""
        if not isinstance(params, dict):
            el.text = "" if params is None else str(params)
            return
        for key, value in params.items():
            name = str(key)
            if name == "#text":
                el.text = "" if value is None else str(value)
                continue
            if isinstance(value, list):
                for item in value:
                    child = ET.SubElement(el, name)
                    self._fill_element(child, item)
            else:
                child = ET.SubElement(el, name)
                self._fill_element(child, value)


SOAP_HELPER = SoapHelper()
