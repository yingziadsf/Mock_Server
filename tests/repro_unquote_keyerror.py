# -*- coding: utf-8 -*-
"""复现「新建规则脚本测试执行报 KeyError: 0」——机制证据（修复前基线）。

场景（QA 实测脚本）：
    decoded = unquote(request)          # 把 RequestContext 对象当字符串传
    → urllib.parse.unquote 内 '%': not in string
    → 旧式序列协议回退 __getitem__(0)
    → RequestContext.__getitem__ 非 str key 抛 KeyError(0)
    → 用户只看到「脚本执行错误: KeyError: 0」

运行：C:\\Python313\\python.exe tests/repro_unquote_keyerror.py [out_file]
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import build_request_context, execute_script  # noqa: E402

USER_SCRIPT = (
    "from urllib.parse import unquote\n"
    "import json\n"
    "\n"
    "def handle(request):\n"
    "    decoded = unquote(request)\n"
    "    value = decoded.split(\"=\", 1)[1]\n"
    "    print(value)\n"
    "    data = json.loads(value)\n"
    "    transactionID = data.get(\"transactionID\")\n"
    "    print(transactionID)\n"
    "    return transactionID\n"
)

FIXED_SCRIPT = (
    "from urllib.parse import unquote\n"
    "import json\n"
    "\n"
    "def handle(request):\n"
    "    decoded = unquote(request.body)\n"
    "    value = decoded.split(\"=\", 1)[1]\n"
    "    print(value)\n"
    "    data = json.loads(value)\n"
    "    transactionID = data.get(\"transactionID\")\n"
    "    print(transactionID)\n"
    "    return {\"transactionID\": transactionID}\n"
)

CFG = {
    "allow_import": True,
    "import_mode": "stdlib",
    "allow_filesystem": False,
    "allow_network": True,
    "allow_thread_isolation": False,
    "allow_memory_monitor": False,
    "timeout": 5,
}

BODY = "data=%7B%22transactionID%22%3A%22T123456%22%7D"


def main():
    out = []
    req = build_request_context("POST", "/api/test", {}, {}, BODY, "127.0.0.1")

    out.append("=== 1. QA 原脚本（unquote(request)） ===")
    r = execute_script(USER_SCRIPT, CFG, req)
    out.append("success=%s" % r["success"])
    out.append("error=%s" % (r["error"] or "").replace("\n", " | "))

    out.append("")
    out.append("=== 2. 机制直证：'%': not in RequestContext ===")
    try:
        hit = "%" not in req
        out.append("in 运算正常返回 %r（不应发生）" % hit)
    except Exception as e:
        out.append("%s: %s" % (type(e).__name__, e))

    out.append("")
    out.append("=== 3. 机制直证：request[0] ===")
    try:
        req[0]
        out.append("request[0] 正常返回（不应发生）")
    except Exception as e:
        out.append("%s: %s" % (type(e).__name__, e))

    out.append("")
    out.append("=== 4. 修正脚本（unquote(request.body) + return dict） ===")
    r2 = execute_script(FIXED_SCRIPT, CFG, req)
    out.append("success=%s" % r2["success"])
    out.append("script_output=%r" % r2["script_output"])
    out.append("print_output=%r" % r2["print_output"])
    out.append("error=%s" % r2["error"])

    text = "\n".join(out)
    targets = sys.argv[1:]
    if targets:
        with open(targets[0], "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
