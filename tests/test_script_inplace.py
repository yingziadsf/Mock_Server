# -*- coding: utf-8 -*-
"""增强赋值（+= -= *= 等）回归：RestrictedPython 把 `n += 1` 编译成
`n = _inplacevar_("+=", n, 1)`，名字必须由沙箱 globals 提供。

历史问题：_build_globals 未注入 _inplacevar_，脚本一用 += 就报
NameError: name '_inplacevar_' is not defined（RP 7+/8+ 已不再由
RestrictedPython.Guards 提供该函数）。

验证：
  1. 12 个运算符逐个可执行且结果正确；
  2. str / list 的 += 语义与 CPython 一致（list 原地扩展）；
  3. 循环里累加可用；
  4. 下标增强赋值仍按 RP 策略被拒绝（sandbox_policy，不放宽）。
运行：python tests/test_script_inplace.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import (  # noqa: E402
    build_request_context, execute_script,
)

PASSED = []
FAILED = []

BASE_CFG = {"allow_thread_isolation": False, "allow_memory_monitor": False,
            "timeout": 5}


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def run(src):
    req = build_request_context("POST", "/api/test", {}, {}, "{}", "127.0.0.1")
    return execute_script(src, BASE_CFG, req)


# (标签, 脚本, 期望值)
CASES = [
    ("iadd", "def handle(request):\n    n = 1\n    n += 41\n    return {'v': n}", 42),
    ("isub", "def handle(request):\n    n = 10\n    n -= 3\n    return {'v': n}", 7),
    ("imul", "def handle(request):\n    n = 6\n    n *= 7\n    return {'v': n}", 42),
    ("itruediv", "def handle(request):\n    n = 84\n    n /= 2\n    return {'v': n}", 42.0),
    ("ifloordiv", "def handle(request):\n    n = 85\n    n //= 2\n    return {'v': n}", 42),
    ("imod", "def handle(request):\n    n = 100\n    n %= 58\n    return {'v': n}", 42),
    ("ipow", "def handle(request):\n    n = 2\n    n **= 5\n    return {'v': n + 10}", 42),
    ("ilshift", "def handle(request):\n    n = 21\n    n <<= 1\n    return {'v': n}", 42),
    ("irshift", "def handle(request):\n    n = 84\n    n >>= 1\n    return {'v': n}", 42),
    ("iand", "def handle(request):\n    n = 42\n    n &= 63\n    return {'v': n}", 42),
    ("ior", "def handle(request):\n    n = 40\n    n |= 2\n    return {'v': n}", 42),
    ("ixor", "def handle(request):\n    n = 32\n    n ^= 10\n    return {'v': n}", 42),
]

CONTAINER_CASES = [
    ("str-iadd", "def handle(request):\n    s = 'a'\n    s += 'b'\n    return {'v': s}", "ab"),
    ("list-iadd", "def handle(request):\n    x = [1]\n    x += [2, 3]\n    return {'v': x}", [1, 2, 3]),
    ("loop-iadd", "def handle(request):\n    t = 0\n    for i in range(5):\n        t += i * 2\n    return {'v': t}", 20),
]


def main():
    for label, src, expect in CASES + CONTAINER_CASES:
        r = run(src)
        got = (r.get("script_output") or {}).get("v")
        ok = bool(r.get("success")) and got == expect
        check(label, ok, "got=%r err=%r" % (got, r.get("error")))

    # 下标增强赋值：RP 编译期拒绝，属既定安全策略，不应因本次修复而放开
    for label, src in (
        ("dict-subscript-rejected",
         "def handle(request):\n    d = {'k': 1}\n    d['k'] += 41\n    return {'v': d['k']}"),
        ("list-subscript-rejected",
         "def handle(request):\n    a = [2, 3]\n    a[1] *= 14\n    return {'v': a[1]}"),
    ):
        r = run(src)
        ok = (r.get("success") is False and r.get("error_type") == "sandbox_policy")
        check(label, ok, "success=%r type=%r" % (r.get("success"), r.get("error_type")))

    print("\n".join("PASS: %s" % n for n in PASSED))
    if FAILED:
        print("\n".join("FAIL: %s" % n for n in FAILED))
        print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
        return 1
    print("\n%d passed, 0 failed" % len(PASSED))
    return 0


if __name__ == "__main__":
    sys.exit(main())
