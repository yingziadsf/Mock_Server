# -*- coding: utf-8 -*-
"""SOAP 解析辅助（soap 全局对象）回归测试。
运行：python tests/test_soap_helper.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import build_request_context, execute_script  # noqa: E402
from services.soap_helper import SOAP11_NS, SOAP12_NS, SOAP_HELPER  # noqa: E402

PASSED = []
FAILED = []

# 默认沙箱策略：不允许导入（soap 辅助必须零配置可用）
SB_OFF = {
    "allow_import": False,
    "allow_thread_isolation": False,
    "allow_memory_monitor": False,
    "timeout": 5,
}

SOAP11_REQ = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<soap:Envelope xmlns:soap="%s">'
    "<soap:Body>"
    '<getUser xmlns="http://example.com/service">'
    "<name>张三</name><id>10086</id>"
    "</getUser>"
    "</soap:Body></soap:Envelope>" % SOAP11_NS
)


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def run_script(name, script, cfg, body, expect_success=None, expect_error_contains=None,
               response_contains=None, expect_output=None):
    req = build_request_context("POST", "/soap", {}, {}, body, "127.0.0.1")
    r = execute_script(script, cfg, req)
    ok = True
    detail = []
    if expect_success is True and not r["success"]:
        ok = False
        detail.append("期望成功实际失败: %s" % (r["error"] or "")[:200])
    if expect_success is False and r["success"]:
        ok = False
        detail.append("期望失败实际成功")
    if expect_error_contains:
        err = r["error"] or ""
        if expect_error_contains not in err:
            ok = False
            detail.append("错误信息不含 %r，实际: %s" % (expect_error_contains, err[:200]))
    if expect_output is not None and r.get("script_output") != expect_output:
        ok = False
        detail.append("script_output=%r 期望 %r" % (r.get("script_output"), expect_output))
    if response_contains:
        resp_body = (r.get("response") or {}).get("body") or ""
        if response_contains not in resp_body:
            ok = False
            detail.append("响应体不含 %r，实际: %s" % (response_contains, resp_body[:200]))
    check(name, ok, "; ".join(detail))


if __name__ == "__main__":
    # ── 1. parse 成功：method/namespace/params（命名空间前缀剥离） ──
    info = SOAP_HELPER.parse(SOAP11_REQ)
    check("parse-ok", info["ok"] is True, "error=%s" % info.get("error"))
    check("parse-method", info["method"] == "getUser", "method=%r" % info["method"])
    check("parse-namespace", info["namespace"] == "http://example.com/service",
          "ns=%r" % info["namespace"])
    check("parse-params", info["params"] == {"name": "张三", "id": "10086"},
          "params=%r" % info["params"])

    # ── 2. 嵌套参数 → 嵌套 dict；混合文本 → #text 键 ──────────────
    nested = (
        '<soap:Envelope xmlns:soap="%s"><soap:Body>'
        "<query><user><name>李四</name><age>30</age></user>"
        "<page>1</page></query>"
        "</soap:Body></soap:Envelope>" % SOAP11_NS
    )
    info2 = SOAP_HELPER.parse(nested)
    check("parse-nested", info2["ok"] is True, "error=%s" % info2.get("error"))
    check("parse-nested-params",
          info2["params"] == {"user": {"name": "李四", "age": "30"}, "page": "1"},
          "params=%r" % info2["params"])

    mixed = (
        '<soap:Envelope xmlns:soap="%s"><soap:Body>'
        "<m><item>text<x>1</x></item></m>"
        "</soap:Body></soap:Envelope>" % SOAP11_NS
    )
    info2b = SOAP_HELPER.parse(mixed)
    check("parse-mixed-text",
          info2b["params"].get("item") == {"#text": "text", "x": "1"},
          "params=%r" % info2b["params"])

    # 同名重复元素 → list
    dup = (
        '<soap:Envelope xmlns:soap="%s"><soap:Body>'
        "<m><tag>a</tag><tag>b</tag></m>"
        "</soap:Body></soap:Envelope>" % SOAP11_NS
    )
    info2c = SOAP_HELPER.parse(dup)
    check("parse-duplicate-tags", info2c["params"].get("tag") == ["a", "b"],
          "params=%r" % info2c["params"])

    # ── 3. SOAP 1.2 命名空间识别 ─────────────────────────────────
    soap12 = (
        '<?xml version="1.0"?>'
        '<env:Envelope xmlns:env="%s"><env:Body>'
        "<ping><host>1.2.3.4</host></ping>"
        "</env:Body></env:Envelope>" % SOAP12_NS
    )
    info3 = SOAP_HELPER.parse(soap12)
    check("parse-soap12", info3["ok"] is True and info3["method"] == "ping"
          and info3["params"] == {"host": "1.2.3.4"}, "info=%r" % info3)

    # ── 3b. Header 提取：第一个元素的参数 dict（含嵌套） ─────────
    with_header = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soap:Envelope xmlns:soap="%s" xmlns:ns="http://www.dgg.net.cn">'
        "<soap:Header>"
        "<ns:Head>"
        "<ns:sysparm1>mdm</ns:sysparm1>"
        "<ns:sysparm2>001</ns:sysparm2>"
        "<ns:sysparm3>5fbb0d5f</ns:sysparm3>"
        "</ns:Head>"
        "</soap:Header>"
        "<soap:Body>"
        "<ns:BusiMsg><ns:BusiData><ns:x>1</ns:x></ns:BusiData></ns:BusiMsg>"
        "</soap:Body></soap:Envelope>" % SOAP11_NS
    )
    info_h = SOAP_HELPER.parse(with_header)
    check("parse-header", info_h["ok"] is True, "error=%s" % info_h.get("error"))
    check("parse-header-params",
          info_h["header"] == {"sysparm1": "mdm", "sysparm2": "001", "sysparm3": "5fbb0d5f"},
          "header=%r" % info_h["header"])
    check("parse-header-body-untouched",
          info_h["params"] == {"BusiData": {"x": "1"}},
          "params=%r" % info_h["params"])

    header_nested = (
        '<soap:Envelope xmlns:soap="%s"><soap:Header>'
        "<auth><token>tk</token><meta><k>v</k></meta></auth>"
        "</soap:Header><soap:Body><ping/></soap:Body></soap:Envelope>" % SOAP11_NS
    )
    info_h2 = SOAP_HELPER.parse(header_nested)
    check("parse-header-nested",
          info_h2["header"] == {"token": "tk", "meta": {"k": "v"}},
          "header=%r" % info_h2["header"])

    # 无 Header / 空 Header → {}
    check("parse-no-header", SOAP_HELPER.parse(SOAP11_REQ)["header"] == {}, "")
    empty_header = (
        '<soap:Envelope xmlns:soap="%s"><soap:Header/></soap:Header>'
        "<soap:Body><ping/></soap:Body></soap:Envelope>" % SOAP11_NS
    )
    check("parse-empty-header", SOAP_HELPER.parse(empty_header)["header"] == {}, "")

    # ── 4. 失败场景：ok=False 不抛异常 ───────────────────────────
    bad = SOAP_HELPER.parse("<not-xml")
    check("parse-invalid-xml", bad["ok"] is False and bad["error"], "info=%r" % bad)

    not_soap = SOAP_HELPER.parse("<user><name>x</name></user>")
    check("parse-not-soap", not_soap["ok"] is False and "Envelope" in not_soap["error"],
          "info=%r" % not_soap)

    no_body = SOAP_HELPER.parse(
        '<soap:Envelope xmlns:soap="%s"><soap:Header/></soap:Envelope>' % SOAP11_NS)
    check("parse-no-body", no_body["ok"] is False and "Body" in no_body["error"],
          "info=%r" % no_body)

    empty_body = SOAP_HELPER.parse(
        '<soap:Envelope xmlns:soap="%s"><soap:Body/></soap:Envelope>' % SOAP11_NS)
    check("parse-empty-body", empty_body["ok"] is False and "方法" in empty_body["error"],
          "info=%r" % empty_body)

    deep = "<m>" * 40 + "x" + "</m>" * 40
    deep_req = ('<soap:Envelope xmlns:soap="%s"><soap:Body>%s</soap:Body></soap:Envelope>'
                % (SOAP11_NS, deep))
    deep_r = SOAP_HELPER.parse(deep_req)
    check("parse-too-deep", deep_r["ok"] is False and "嵌套" in deep_r["error"],
          "info=%r" % deep_r)

    check("parse-empty-str", SOAP_HELPER.parse("")["ok"] is False, "")
    check("parse-none", SOAP_HELPER.parse(None)["ok"] is False, "")

    # ── 5. envelope 包裹正确 ────────────────────────────────────
    env = SOAP_HELPER.envelope("<ping>1</ping>")
    check("envelope-wrap",
          env.startswith("<?xml") and "<soap:Body><ping>1</ping></soap:Body>" in env
          and SOAP11_NS in env, "env=%r" % env[:120])
    check("envelope-roundtrip", SOAP_HELPER.parse(env)["ok"] is True, "")

    # ── 6. response 生成 round-trip + 特殊字符转义 ────────────────
    resp = SOAP_HELPER.response(
        "getUser", {"id": "10086", "name": "张三 & <三>"}, namespace="http://example.com/service")
    check("response-shape", "getUserResponse" in resp and SOAP11_NS in resp,
          "resp=%r" % resp[:150])
    back = SOAP_HELPER.parse(resp)
    check("response-roundtrip",
          back["ok"] is True and back["method"] == "getUserResponse"
          and back["params"] == {"id": "10086", "name": "张三 & <三>"},
          "back=%r" % back)

    # 嵌套 + list 互逆
    resp2 = SOAP_HELPER.response("q", {"user": {"name": "a"}, "tag": ["x", "y"]})
    back2 = SOAP_HELPER.parse(resp2)
    check("response-nested-roundtrip",
          back2["params"] == {"user": {"name": "a"}, "tag": ["x", "y"]},
          "back2=%r" % back2)

    # 空方法名 → fault
    check("response-empty-method", "<faultcode>" in SOAP_HELPER.response("", {}),
          "")

    # ── 7. fault 内容正确 ──────────────────────────────────────
    fault = SOAP_HELPER.fault("soap:Client", "Invalid <request>", detail="bad id")
    check("fault-shape", "Fault" in fault and "<faultcode>soap:Client</faultcode>" in fault
          and "<faultstring>Invalid &lt;request&gt;</faultstring>" in fault
          and "<detail>bad id</detail>" in fault, "fault=%r" % fault[:200])
    check("fault-roundtrip", SOAP_HELPER.parse(fault)["ok"] is True, "")
    fault2 = SOAP_HELPER.fault("soap:Server", "err")
    check("fault-no-detail", "<detail>" not in fault2, "fault=%r" % fault2[:200])

    # ── 8. 沙箱全链路：默认配置（allow_import=False）下可用 ─────────
    run_script(
        "sandbox-soap-full-chain",
        "def handle(request, response):\n"
        "    info = soap.parse(request.body)\n"
        "    if not info[\"ok\"]:\n"
        "        response[\"body\"] = soap.fault(\"soap:Client\", info[\"error\"])\n"
        "        return {}\n"
        "    response[\"body\"] = soap.response(\n"
        "        info[\"method\"],\n"
        "        {\"id\": \"1\", \"name\": info[\"params\"].get(\"name\", \"\")},\n"
        "        namespace=info[\"namespace\"])\n"
        "    return {}\n",
        SB_OFF, SOAP11_REQ, expect_success=True,
        response_contains="getUserResponse")

    # ── 9. soap.fault 走 response body（非法 XML 输入） ───────────
    run_script(
        "sandbox-soap-fault",
        "def handle(request, response):\n"
        "    info = soap.parse(request.body)\n"
        "    if not info[\"ok\"]:\n"
        "        response[\"body\"] = soap.fault(\"soap:Client\", info[\"error\"])\n"
        "    return {}\n",
        SB_OFF, "<broken", expect_success=True,
        response_contains="<faultcode>soap:Client</faultcode>")

    # ── 9b. 脚本内提取 Header 字段（沙箱全链路） ──────────────────
    run_script(
        "sandbox-soap-header",
        "def handle(request, response):\n"
        "    info = soap.parse(request.body)\n"
        "    head = info[\"header\"]\n"
        "    response[\"body\"] = soap.response(\n"
        "        \"echo\", {\"from_header\": head.get(\"sysparm1\", \"\")})\n"
        "    return {}\n",
        SB_OFF, with_header, expect_success=True,
        response_contains="<from_header>mdm</from_header>")

    # ── 10. 辅助对象方法经 safer_getattr 正常调用 ─────────────────
    run_script(
        "sandbox-soap-attr-access",
        "def handle(request):\n"
        "    has = hasattr(soap, \"parse\") and hasattr(soap, \"response\")\n"
        "    body = soap.envelope(\"<ping/>\")\n"
        "    return {\"has\": has, \"wrapped\": \"<soap:Body><ping/></soap:Body>\" in body}\n",
        SB_OFF, SOAP11_REQ, expect_success=True,
        expect_output={"has": True, "wrapped": True})

    # 顶层 def 外直接引用 soap（全局对象注入位置验证）
    run_script(
        "sandbox-soap-global-visible",
        "HAS = hasattr(soap, \"parse\") and hasattr(soap, \"fault\")\n"
        "def handle(request):\n"
        "    return {\"has\": HAS}\n",
        SB_OFF, SOAP11_REQ, expect_success=True,
        expect_output={"has": True})

    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  ok -", n)
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        for n in FAILED:
            print("  FAIL -", n)
        sys.exit(1)
    print("ALL PASS")
    sys.exit(0)
