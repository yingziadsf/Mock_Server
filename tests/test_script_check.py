# -*- coding: utf-8 -*-
"""脚本实时语法检查（check_script_syntax + POST /scripts/check）回归测试。
运行：python tests/test_script_check.py"""
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import check_script_syntax  # noqa: E402

PASSED = []
FAILED = []


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def load_templates():
    """从前端 scriptTemplates.js 提取模板源码（插入模板回归：模板不得有语法错误）。"""
    path = os.path.join(os.path.dirname(__file__), "..", "frontend", "src",
                        "pages", "rule", "scriptTemplates.js")
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    out = {}
    for m in re.finditer(r"const (\w+)_TEMPLATE = `([\s\S]*?)`;", src):
        out[m.group(1).lower()] = m.group(2)
    return out


OK_SCRIPT = 'def handle(request):\n    return {"a": 1}\n'

if __name__ == "__main__":
    # ══════════ 1. 合法脚本 ══════════
    r = check_script_syntax(OK_SCRIPT)
    check("ok-script", r == {"errors": [], "warnings": []}, "r=%r" % (r,))
    r = check_script_syntax(
        'def handle(request, response):\n'
        '    response["status_code"] = 200\n'
        '    return {"x": request.json()}\n')
    check("ok-script-two-args", r == {"errors": [], "warnings": []}, "r=%r" % (r,))

    # ══════════ 2. 空脚本 ══════════
    for name, src in (("empty", ""), ("blank", "   \n\t\n")):
        r = check_script_syntax(src)
        check(name, r == {"errors": [], "warnings": []}, "r=%r" % (r,))

    # ══════════ 3. Python 语法错误（精确行号） ══════════
    r = check_script_syntax('def handle(request)\n    return {}\n')
    ok = (len(r["errors"]) == 1 and r["errors"][0]["line"] == 1
          and "语法错误" in r["errors"][0]["message"] and not r["warnings"])
    check("syntax-error-line1", ok, "r=%r" % (r,))
    r = check_script_syntax('def handle(request):\n    x = 1\n    return (\n')
    # 未闭合括号的报错行随 Python 版本略有差异（3.7 报末行 / 3.10+ 报括号行）
    ok = (len(r["errors"]) == 1 and r["errors"][0]["line"] in (2, 3, 4)
          and "语法错误" in r["errors"][0]["message"])
    check("syntax-error-line3", ok, "r=%r" % (r,))
    # 语法错误时只报语法错误，不叠加缺 handle 警告
    r = check_script_syntax('x = (1\n')
    check("syntax-error-no-warning", bool(r["errors"]) and not r["warnings"],
          "r=%r" % (r,))

    # ══════════ 4. 沙箱策略拦截（语法合法但编译被拒） ══════════
    r = check_script_syntax(
        'def handle(request):\n'
        '    return {"a": request.body.__class__}\n')
    ok = (len(r["errors"]) == 1
          and "沙箱拦截" in r["errors"][0]["message"]
          and r["errors"][0]["line"] in (1, 2))
    check("sandbox-blocked", ok, "r=%r" % (r,))

    # ══════════ 5. 入口函数 handle 检查（警告级） ══════════
    r = check_script_syntax('x = 1\n')
    ok = (not r["errors"] and len(r["warnings"]) == 1
          and "handle" in r["warnings"][0]["message"])
    check("no-handle-warning", ok, "r=%r" % (r,))
    r = check_script_syntax('def helper():\n    return 1\n')
    check("nested-def-no-handle", bool(r["warnings"]), "r=%r" % (r,))
    r = check_script_syntax('class A:\n    pass\n')
    check("class-only-no-handle", bool(r["warnings"]), "r=%r" % (r,))

    # ══════════ 6. /scripts/check 接口层（与 /test 同款直调） ══════════
    try:
        from api.scripts import ScriptCheckRequest, check_script  # noqa: E402

        async def call_check(script):
            return await check_script(ScriptCheckRequest(script_content=script), None)

        r = asyncio.run(call_check(OK_SCRIPT))
        check("ep-ok", r == {"errors": [], "warnings": []}, "r=%r" % (r,))
        r = asyncio.run(call_check('def handle(request)\n    return {}\n'))
        check("ep-syntax-error", len(r["errors"]) == 1
              and "语法错误" in r["errors"][0]["message"], "r=%r" % (r,))
        r = asyncio.run(call_check(""))
        check("ep-empty", r == {"errors": [], "warnings": []}, "r=%r" % (r,))
    except Exception as e:  # noqa: BLE001
        check("ep-import-run", False, "接口层测试执行异常: %r" % (e,))

    # ══════════ 7. 「插入模板」模板无语法错误（与编辑器波浪线一致） ══════════
    tpls = load_templates()
    check("tpl-loaded", set(tpls) == {"json", "soap", "xml", "form"},
          "keys=%r" % sorted(tpls))
    for key, code in sorted(tpls.items()):
        r = check_script_syntax(code)
        check("tpl-clean-" + key, not r["errors"], "r=%r" % (r,))

    # ── 汇总 ───────────────────────────────────────────────
    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  ok  %s" % n)
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        for n in FAILED:
            print("  FAIL %s" % n)
        sys.exit(1)
    print("ALL OK")
    sys.exit(0)
