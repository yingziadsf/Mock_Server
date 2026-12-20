# -*- coding: utf-8 -*-
"""规则脚本报错优化回归：分层报错（脚本错误 / 沙箱拦截 / 系统错误）。

验证：
  1. 报错主信息为统一中文格式【分类】+出错位置+原因+提示，不含 traceback；
  2. error_type 分类准确（script_syntax / script_format / script_runtime /
     sandbox_policy / timeout / input）；
  3. error_detail 只含用户脚本调用栈，不混入 script_sandbox.py 内部栈帧；
  4. /scripts/test 与真实执行两条链路报错同源。
运行：python tests/test_script_errors.py"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import (  # noqa: E402
    build_request_context, execute_script,
)

PASSED = []
FAILED = []


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def run(script, cfg=None, body="{}"):
    req = build_request_context("POST", "/api/test", {}, {}, body, "127.0.0.1")
    return execute_script(script, cfg, req)


BASE_CFG = {"allow_thread_isolation": False, "allow_memory_monitor": False,
            "timeout": 5}


def main():
    # ══════════ 1. 脚本语法错误 ══════════
    r = run('def handle(request)\n    return {}\n', BASE_CFG)
    err = r.get("error") or ""
    ok = (r["success"] is False
          and r.get("error_type") == "script_syntax"
          and err.startswith("【脚本语法错误】")
          and "第 1 行" in err
          and "原因：" in err and "提示：" in err
          and "Traceback" not in err
          and "script_sandbox.py" not in err)
    check("syntax-error", ok, "r=%r" % ({k: r.get(k) for k in ("error", "error_type")},))

    # ══════════ 2. 缺入口函数 ══════════
    r = run('x = 1\n', BASE_CFG)
    err = r.get("error") or ""
    ok = (r["success"] is False
          and r.get("error_type") == "script_format"
          and err.startswith("【脚本格式错误】")
          and "handle" in err)
    check("missing-handle", ok, "r=%r" % (err,))

    # ══════════ 3. 脚本运行错误（KeyError：定位行号 + 中文原因） ══════════
    r = run('def handle(request):\n'
            '    data = request.json()\n'
            '    return {"name": data["missing"]}\n', BASE_CFG, body="{}")
    err = r.get("error") or ""
    detail = r.get("error_detail") or ""
    ok = (r["success"] is False
          and r.get("error_type") == "script_runtime"
          and err.startswith("【脚本运行错误】")
          and "第 3 行" in err and 'data["missing"]' in err
          and "访问了不存在的键" in err and "KeyError" in err
          and "Traceback" not in err
          and "script_sandbox.py" not in detail
          and "KeyError" in detail and "脚本调用栈" in detail)
    check("runtime-keyerror", ok,
          "err=%r detail=%r" % (err[:200], detail[:200]))

    # 运行错误的调用栈含函数名（handle），不混沙箱内部帧
    ok = ("handle" in detail and "script_sandbox" not in detail
          and "Traceback (most recent call last)" not in err)
    check("runtime-detail-clean", ok, "detail=%r" % (detail[:200],))

    # ══════════ 4. 脚本运行错误（NameError：中文解释） ══════════
    r = run('def handle(request):\n    return {"v": undefined_name}\n', BASE_CFG)
    err = r.get("error") or ""
    ok = (r.get("error_type") == "script_runtime"
          and "使用了未定义的变量或名称" in err and "NameError" in err)
    check("runtime-nameerror", ok, "err=%r" % (err[:200],))

    # ══════════ 5. 沙箱策略拦截（导入被拒 → sandbox_policy） ══════════
    r = run('import json\n'
            'def handle(request):\n    return {}\n', BASE_CFG)
    err = r.get("error") or ""
    ok = (r["success"] is False
          and r.get("error_type") == "sandbox_policy"
          and err.startswith("【沙箱策略拦截】")
          and "沙箱策略禁止导入模块" in err
          and "沙箱策略" in err  # 提示如何开启权限
          and "Traceback" not in err)
    check("sandbox-import-blocked", ok, "err=%r" % (err[:200],))

    # ══════════ 6. 沙箱策略拦截（编译期：下划线属性） ══════════
    r = run('def handle(request):\n'
            '    return {"c": request.body.__class__}\n', BASE_CFG)
    err = r.get("error") or ""
    ok = (r["success"] is False
          and r.get("error_type") == "sandbox_policy"
          and err.startswith("【沙箱策略拦截】"))
    check("sandbox-compile-blocked", ok, "err=%r" % (err[:200],))

    # ══════════ 7. 超时（线程隔离路径） ══════════
    r = run('def handle(request):\n    while True:\n        pass\n',
            {"allow_thread_isolation": True, "allow_memory_monitor": False,
             "timeout": 1})
    err = r.get("error") or ""
    ok = (r["success"] is False
          and r.get("error_type") == "timeout"
          and err.startswith("【脚本执行超时】")
          and "超时时间" in err)
    check("timeout-thread", ok, "err=%r" % (err[:200],))

    # ══════════ 8. 成功执行：error 字段为空 ══════════
    r = run('def handle(request):\n    return {"ok": 1}\n', BASE_CFG)
    ok = (r["success"] is True and r.get("error") is None
          and r.get("error_type") is None and r.get("error_detail") is None)
    check("success-no-error-fields", ok, "r=%r" % (r,))

    # ══════════ 9. /scripts/test 与真实执行报错同源 ══════════
    try:
        from api.scripts import ScriptTestRequest, test_script  # noqa: E402

        async def call_test(script, body="{}"):
            return await test_script(
                ScriptTestRequest(script_content=script, body=body),
                None, None)

        res = asyncio.run(call_test('def handle(request)\n    return {}\n'))
        ok = (res["success"] is False
              and res.get("error_type") == "script_syntax"
              and (res.get("error") or "").startswith("【脚本语法错误】"))
        check("ep-syntax-error", ok, "res=%r" % (res.get("error"),))

        res = asyncio.run(call_test(
            'def handle(request):\n    return {"k": request.json()["missing"]}\n'))
        ok = (res["success"] is False
              and res.get("error_type") == "script_runtime"
              and "script_sandbox.py" not in (res.get("error_detail") or ""))
        check("ep-runtime-error", ok, "res=%r" % (res.get("error"),))

        # 参数缺失 → error_type=input
        res = asyncio.run(call_test(None, body="{}"))
        ok = (res["success"] is False and res.get("error_type") == "input"
              and "参数缺失" in (res.get("error") or ""))
        check("ep-missing-script", ok, "res=%r" % (res.get("error"),))
        res = asyncio.run(call_test('def handle(request):\n    return {}\n', body=""))
        ok = (res["success"] is False and res.get("error_type") == "input")
        check("ep-missing-body", ok, "res=%r" % (res.get("error"),))

        res = asyncio.run(call_test('def handle(request):\n    return {"ok": 1}\n'))
        ok = (res["success"] is True and res.get("error") is None
              and res.get("error_type") is None)
        check("ep-success", ok, "res=%r" % (res,))
    except Exception as e:
        check("ep-endpoint", False, "接口直调异常: %r" % (e,))

    print("\n".join("PASS: %s" % n for n in PASSED))
    if FAILED:
        print("\n".join("FAIL: %s" % n for n in FAILED))
        print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
        return 1
    print("\n%d passed, 0 failed" % len(PASSED))
    return 0


if __name__ == "__main__":
    sys.exit(main())
