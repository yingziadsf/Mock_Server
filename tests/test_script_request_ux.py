# -*- coding: utf-8 -*-
"""RequestContext 误用提示回归（2026-10-27 QA 反馈：unquote(request) 报 KeyError: 0）。
运行：C:\\Python313\\python.exe tests/test_script_request_ux.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import build_request_context, execute_script  # noqa: E402

PASSED = []
FAILED = []

SB_OFF = {
    "allow_import": False,
    "allow_thread_isolation": False,
    "allow_memory_monitor": False,
    "timeout": 5,
}

SB_NET = {
    "allow_import": True,
    "import_mode": "stdlib",
    "allow_filesystem": False,
    "allow_network": True,
    "allow_thread_isolation": False,
    "allow_memory_monitor": False,
    "timeout": 5,
}

BODY = "data=%7B%22transactionID%22%3A%22T123456%22%7D"


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def run_script(name, script, cfg, expect_success=None, expect_error_contains=None,
               expect_warning_contains=None, expect_output=None, body=BODY):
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
    warn = r.get("warning") or ""
    if expect_warning_contains:
        if expect_warning_contains not in warn:
            ok = False
            detail.append("warning 不含 %r，实际: %s" % (expect_warning_contains, warn[:200]))
    else:
        if warn:
            ok = False
            detail.append("不期望 warning 却出现: %s" % warn[:120])
    if expect_output is not None and r.get("script_output") != expect_output:
        ok = False
        detail.append("script_output=%r 期望 %r" % (r.get("script_output"), expect_output))
    check(name, ok, "; ".join(detail))


if __name__ == "__main__":
    # ── 1. QA 实测场景：unquote(request) 把对象当字符串传 ──────────
    run_script(
        "ux-unquote-request-object",
        "from urllib.parse import unquote\n"
        "def handle(request):\n"
        "    decoded = unquote(request)\n"
        "    return {}\n",
        SB_NET, expect_success=False, expect_error_contains="request.body")

    # 必须是 TypeError 引导，不再是裸 KeyError: 0
    req = build_request_context("POST", "/t", {}, {}, BODY, "127.0.0.1")
    try:
        req[0]
        check("ux-getitem-int-key", False, "未抛异常")
    except TypeError as e:
        check("ux-getitem-int-key", "request.body" in str(e), "消息: %s" % e)
    except Exception as e:
        check("ux-getitem-int-key", False, "抛了 %s: %s" % (type(e).__name__, e))

    # 旧式序列协议探测（'%': not in obj）也走同一提示
    try:
        "%" not in req
        check("ux-contains-probe", False, "未抛异常")
    except TypeError as e:
        check("ux-contains-probe", "request.body" in str(e), "消息: %s" % e)
    except Exception as e:
        check("ux-contains-probe", False, "抛了 %s: %s" % (type(e).__name__, e))

    # ── 2. S8 安全语义保持：下划线 key 仍拒绝 ─────────────────────
    for key in ("__class__", "__getattribute__", "__init__", "__dict__", "__globals__"):
        run_script(
            "ux-getitem-block-%s" % key,
            "def handle(request):\n    request[%r]\n    return {}\n" % key,
            SB_OFF, expect_success=False)

    # 合法下标不受影响
    run_script(
        "ux-getitem-legal",
        "def handle(request):\n    return {\"body\": request['body'], \"m\": request['method']}\n",
        SB_OFF, expect_success=True,
        expect_output={"body": BODY, "m": "POST"})

    # ── 3. 返回值契约：非 dict return 显式 warning ────────────────
    run_script(
        "ux-return-str-warning",
        "def handle(request):\n    return \"T123456\"\n",
        SB_OFF, expect_success=True,
        expect_warning_contains="不是 dict")

    run_script(
        "ux-return-dict-ok",
        "def handle(request):\n    return {\"a\": 1}\n",
        SB_OFF, expect_success=True, expect_output={"a": 1})

    run_script(
        "ux-return-none-ok",
        "def handle(request):\n    return None\n",
        SB_OFF, expect_success=True)

    run_script(
        "ux-return-no-value-ok",
        "def handle(request):\n    return\n",
        SB_OFF, expect_success=True)

    # ── 4. QA 脚本修正版整体跑通 ─────────────────────────────────
    run_script(
        "ux-qa-fixed-script",
        "from urllib.parse import unquote\n"
        "import json\n"
        "def handle(request):\n"
        "    decoded = unquote(request.body)\n"
        "    value = decoded.split(\"=\", 1)[1]\n"
        "    data = json.loads(value)\n"
        "    return {\"transactionID\": data.get(\"transactionID\")}\n",
        SB_NET, expect_success=True,
        expect_output={"transactionID": "T123456"})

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
