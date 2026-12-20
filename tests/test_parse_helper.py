# -*- coding: utf-8 -*-
"""parse 解析辅助（parse 全局对象）与脚本模板回归测试。
运行：python tests/test_parse_helper.py"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.parse_helper import PARSE_HELPER  # noqa: E402
from services.script_sandbox import build_request_context, execute_script  # noqa: E402
from services.soap_helper import SOAP11_NS, SOAP_HELPER  # noqa: E402

PASSED = []
FAILED = []

# 默认沙箱策略：不允许导入（parse 辅助必须零配置可用）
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
    req = build_request_context("POST", "/api/test", {}, {}, body, "127.0.0.1")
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


def load_templates():
    """从前端 scriptTemplates.js 提取模板源码（单源常量，验证「插入模板」可直接用）。"""
    path = os.path.join(os.path.dirname(__file__), "..", "frontend", "src",
                        "pages", "rule", "scriptTemplates.js")
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    out = {}
    for m in re.finditer(r"const (\w+)_TEMPLATE = `([\s\S]*?)`;", src):
        out[m.group(1).lower()] = m.group(2)
    return out


if __name__ == "__main__":
    # ══════════ 1. parse.json ══════════
    r = PARSE_HELPER.json('{"user_id": 1, "name": "张三"}')
    check("json-ok", r["ok"] is True and r["data"] == {"user_id": 1, "name": "张三"},
          "r=%r" % (r,))
    check("json-list", PARSE_HELPER.json("[1, 2]")["data"] == [1, 2])
    r = PARSE_HELPER.json('{"bad"')
    check("json-invalid", r["ok"] is False and "JSON 解析失败" in r["error"], "r=%r" % (r,))
    r = PARSE_HELPER.json("")
    check("json-empty", r["ok"] is False and "请求体为空" in r["error"], "r=%r" % (r,))
    r = PARSE_HELPER.json(None)
    check("json-none", r["ok"] is False and "字符串" in r["error"], "r=%r" % (r,))

    # ══════════ 2. parse.form ══════════
    r = PARSE_HELPER.form("username=alice&age=18")
    check("form-ok", r["ok"] is True and r["data"] == {"username": "alice", "age": "18"},
          "r=%r" % (r,))
    r = PARSE_HELPER.form("tag=a&tag=b&c=1")
    check("form-duplicate", r["data"] == {"tag": ["a", "b"], "c": "1"}, "r=%r" % (r,))
    r = PARSE_HELPER.form("name=%E5%BC%A0%E4%B8%89&blank=")
    check("form-decode", r["data"] == {"name": "张三", "blank": ""}, "r=%r" % (r,))
    r = PARSE_HELPER.form("")
    check("form-empty", r["ok"] is False and "请求体为空" in r["error"], "r=%r" % (r,))

    # ══════════ 3. parse.xml ══════════
    r = PARSE_HELPER.xml("<order><id>1</id><item><sku>A</sku></item></order>")
    check("xml-ok", r["ok"] is True and r["root"] == "order", "r=%r" % (r,))
    check("xml-data", r["data"] == {"id": "1", "item": {"sku": "A"}}, "data=%r" % r["data"])
    r = PARSE_HELPER.xml('<ns:root xmlns:ns="u"><ns:name>x</ns:name></ns:root>')
    check("xml-ns-strip", r["ok"] is True and r["root"] == "root"
          and r["data"] == {"name": "x"}, "r=%r" % (r,))
    r = PARSE_HELPER.xml("<m><item>text<x>1</x></item></m>")
    check("xml-mixed-text", r["data"].get("item") == {"#text": "text", "x": "1"},
          "data=%r" % r["data"])
    r = PARSE_HELPER.xml("<m><tag>a</tag><tag>b</tag></m>")
    check("xml-duplicate", r["data"].get("tag") == ["a", "b"], "data=%r" % r["data"])
    r = PARSE_HELPER.xml("<broken>")
    check("xml-invalid", r["ok"] is False and "XML 解析失败" in r["error"], "r=%r" % (r,))
    r = PARSE_HELPER.xml("")
    check("xml-empty", r["ok"] is False and "请求体为空" in r["error"], "r=%r" % (r,))
    deep = "<a>" * 40 + "x" + "</a>" * 40
    r = PARSE_HELPER.xml(deep)
    check("xml-too-deep", r["ok"] is False and r["error"], "r=%r" % (r,))

    # ══════════ 4. parse.soap ≡ soap.parse ══════════
    r = PARSE_HELPER.soap(SOAP11_REQ)
    ref = SOAP_HELPER.parse(SOAP11_REQ)
    check("parse-soap-equiv", r == ref and r["ok"] is True and r["method"] == "getUser",
          "r=%r" % (r,))

    # ══════════ 5. 沙箱全链路（默认策略即用，无需开导入） ══════════
    run_script(
        "sandbox-json",
        "def handle(request):\n"
        "    info = parse.json(request.body)\n"
        '    return {"ok": info["ok"], "uid": info["data"].get("user_id")}\n',
        SB_OFF, '{"user_id": 7}', expect_success=True,
        expect_output={"ok": True, "uid": 7})
    run_script(
        "sandbox-form",
        "def handle(request):\n"
        "    info = parse.form(request.body)\n"
        '    return {"user": info["data"].get("username")}\n',
        SB_OFF, "username=bob", expect_success=True,
        expect_output={"user": "bob"})
    run_script(
        "sandbox-xml",
        "def handle(request):\n"
        "    info = parse.xml(request.body)\n"
        '    return {"root": info["root"], "id": info["data"].get("id")}\n',
        SB_OFF, "<order><id>9</id></order>", expect_success=True,
        expect_output={"root": "order", "id": "9"})
    run_script(
        "sandbox-soap",
        "def handle(request):\n"
        "    info = parse.soap(request.body)\n"
        '    return {"m": info["method"]}\n',
        SB_OFF, SOAP11_REQ, expect_success=True, expect_output={"m": "getUser"})
    run_script(
        "sandbox-parse-error-no-raise",
        "def handle(request):\n"
        "    info = parse.json(request.body)\n"
        '    return {"ok": info["ok"], "err": bool(info["error"])}\n',
        SB_OFF, "not json", expect_success=True,
        expect_output={"ok": False, "err": True})

    # ══════════ 6. 「插入模板」模板可直接使用（从 scriptTemplates.js 提取） ══════════
    tpls = load_templates()
    check("tpl-loaded", set(tpls) == {"json", "soap", "xml", "form"},
          "keys=%r" % sorted(tpls))

    if "json" in tpls:
        run_script(
            "tpl-json", tpls["json"], SB_OFF, '{"user_id": 1}',
            expect_success=True,
            expect_output={"code": 0, "user_name": "张三", "is_active": True})
    if "soap" in tpls:
        run_script(
            "tpl-soap-ok", tpls["soap"], SB_OFF, SOAP11_REQ,
            expect_success=True, response_contains="getUserResponse")
        run_script(
            "tpl-soap-fault", tpls["soap"], SB_OFF, "<broken>",
            expect_success=True, response_contains="soap:Client")
    if "xml" in tpls:
        run_script(
            "tpl-xml", tpls["xml"], SB_OFF, "<order><id>42</id></order>",
            expect_success=True,
            response_contains="<result><id>42</id><status>OK</status></result>")
    if "form" in tpls:
        run_script(
            "tpl-form", tpls["form"], SB_OFF, "username=carol&x=1",
            expect_success=True,
            expect_output={"code": 0, "msg": "ok", "username": "carol"})

    # ══════════ 7. 响应生成规则（/scripts/test 接口与线上同源逻辑） ══════════
    try:
        from api.scripts import ScriptTestRequest, test_script  # noqa: E402

        async def call_test(**kw):
            return await test_script(ScriptTestRequest(**kw), None, None)

        def run_endpoint(name, expect_body_contains, **kw):
            res = asyncio.run(call_test(**kw))
            body = res.get("response_body") or ""
            ok = res.get("success") is True and expect_body_contains in body
            check(name, ok, "success=%r body=%r error=%r"
                  % (res.get("success"), body[:150], res.get("error")))

        # ① return dict 无模板 → dict 直接作为 JSON 响应
        run_endpoint(
            "ep-return-dict-no-template", '"user_name": "张三"',
            script_content="def handle(request):\n"
                           "    return {\"user_name\": \"张三\", \"is_active\": True}\n",
            body='{"user_id": 1}', sandbox_config=SB_OFF)
        # ② 配了响应模板 → ${变量} 替换（优先于 return dict 直出）
        run_endpoint(
            "ep-template-wins", "name=张三",
            script_content="def handle(request):\n    return {\"n\": \"张三\"}\n",
            body="{}", sandbox_config=SB_OFF,
            response_template="name=${n}", response_variables=[{"key": "n"}])
        # ③ 设置了 response["body"] → 用 body（未配模板时优先于 return dict）
        run_endpoint(
            "ep-body-wins", "from-body",
            script_content="def handle(request, response):\n"
                           "    response[\"body\"] = \"from-body\"\n"
                           "    return {\"x\": 1}\n",
            body="{}", sandbox_config=SB_OFF)
    except Exception as e:  # noqa: BLE001
        check("ep-import-run", False, "接口层测试执行异常: %r" % (e,))

    # ── 汇总 ───────────────────────────────────────────────
    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  ok  %s" % n)
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        for n in FAILED:
            print("  XX  %s" % n)
        sys.exit(1)
    print("ALL PASSED")
