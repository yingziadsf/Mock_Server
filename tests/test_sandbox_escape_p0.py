# -*- coding: utf-8 -*-
"""S1/S2 沙箱逃逸回归（P0）。运行：C:\\Python313\\python.exe tests/test_sandbox_escape_p0.py"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services.script_sandbox import execute_script, build_request_context  # noqa: E402

PASSED = []
FAILED = []


def run(name, script, sandbox_config, expect_success=None, expect_error_contains=None,
        req_obj=None):
    req = req_obj or {"method": "GET", "path": "/t", "query_params": {}, "headers": {},
                      "body": "", "client_ip": "127.0.0.1"}
    r = execute_script(script, sandbox_config, req)
    ok = True
    detail = []
    if expect_success is True and not r["success"]:
        ok = False
        detail.append("期望成功实际失败: %s" % r["error"])
    if expect_success is False and r["success"]:
        ok = False
        detail.append("期望失败实际成功")
    if expect_error_contains:
        err = r["error"] or ""
        if expect_error_contains not in err:
            ok = False
            detail.append("错误信息不含 %r，实际: %s" % (expect_error_contains, err[:200]))
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, "; ".join(detail)))


def fs_cfg(extra=None):
    base = {
        "allow_import": True,
        "import_mode": "stdlib",
        "allow_filesystem": True,
        "fs_allowed_dir": SANDBOX_DIR,
        "allow_thread_isolation": False,
        "allow_memory_monitor": False,
        "timeout": 5,
    }
    if extra:
        base.update(extra)
    return base


if __name__ == "__main__":
    SANDBOX_DIR = tempfile.mkdtemp(prefix="mock_sb_")
    inside = os.path.join(SANDBOX_DIR, "ok.txt")
    with open(inside, "w") as f:
        f.write("hello")
    outside = os.path.join(os.path.dirname(SANDBOX_DIR), "escape.txt")

    # S1: os.system 透传必须灭
    run("S1-os-system",
        "def handle(request):\n    import os\n    os.system('echo pwn')\n    return {}\n",
        fs_cfg(), expect_success=False, expect_error_contains="禁止访问模块属性")

    run("S1-from-os-import-system",
        "def handle(request):\n    from os import system\n    return {}\n",
        fs_cfg(), expect_success=False, expect_error_contains="禁止访问模块属性")

    run("S1-os-popen",
        "def handle(request):\n    import os\n    os.popen('whoami')\n    return {}\n",
        fs_cfg(), expect_success=False, expect_error_contains="禁止访问模块属性")

    run("S1-os-execv",
        "def handle(request):\n    import os\n    os.execv('/bin/sh', ['sh'])\n    return {}\n",
        fs_cfg(), expect_success=False, expect_error_contains="禁止访问模块属性")

    run("S1-os-environ-blocked",
        "def handle(request):\n    import os\n    return {'e': str(os.environ)}\n",
        fs_cfg(), expect_success=False, expect_error_contains="禁止访问模块属性")

    run("S1-os-proxy-write-blocked",
        "def handle(request):\n    import os\n    os.getcwd = 1\n    return {}\n",
        fs_cfg(), expect_success=False)

    # S1: 白名单内正常路径
    run("S1-os-stat-inside",
        "def handle(request):\n    import os\n    return {'size': os.stat(%r).st_size}\n" % inside,
        fs_cfg(), expect_success=True)

    run("S1-os-stat-outside",
        "def handle(request):\n    import os\n    os.stat(%r)\n    return {}\n" % outside,
        fs_cfg(), expect_success=False, expect_error_contains="沙箱策略限制")

    run("S1-os-sep-ok",
        "def handle(request):\n    import os\n    return {'sep': os.sep, 'join': os.path.join('a','b')}\n",
        fs_cfg(), expect_success=True)

    # S2: io.FileIO / open_code 绕过
    run("S2-io-fileio-outside",
        "def handle(request):\n    import io\n    io.FileIO(%r)\n    return {}\n" % outside,
        fs_cfg(), expect_success=False, expect_error_contains="沙箱策略限制")

    run("S2-io-open-code-outside",
        "def handle(request):\n    import io\n    io.open_code(%r)\n    return {}\n" % outside,
        fs_cfg(), expect_success=False, expect_error_contains="沙箱策略限制")

    run("S2-io-fileio-subclass",
        "def handle(request):\n    import io\n    class F(io.FileIO):\n        pass\n    return {}\n",
        fs_cfg(), expect_success=False)

    run("S2-io-bytesio-ok",
        "def handle(request):\n    import io\n    b = io.BytesIO(b'x')\n    return {'n': len(b.getvalue())}\n",
        fs_cfg(), expect_success=True)

    run("S2-io-fileio-inside",
        "def handle(request):\n    import io\n    f = io.FileIO(%r, 'r')\n    data = f.read(5)\n    f.close()\n    return {'d': data.decode()}\n" % inside,
        fs_cfg(), expect_success=True)

    run("S2-builtin-open-outside",
        "def handle(request):\n    open(%r).read()\n    return {}\n" % outside,
        fs_cfg(), expect_success=False, expect_error_contains="沙箱策略限制")

    run("S2-builtin-open-inside",
        "def handle(request):\n    return {'t': open(%r).read()}\n" % inside,
        fs_cfg(), expect_success=True)

    # 沙箱关闭时导入仍被拦
    run("import-blocked-when-fs-off",
        "def handle(request):\n    import os\n    return {}\n",
        {"allow_import": True, "import_mode": "stdlib", "allow_filesystem": False,
         "allow_thread_isolation": False, "allow_memory_monitor": False, "timeout": 5},
        expect_success=False, expect_error_contains="文件系统模块")

    # ── S8: RequestContext.__getitem__ 下划线 key 逃逸 ──────────────
    real_req = build_request_context("GET", "/t", {}, {}, "", "127.0.0.1")
    sb_off = {"allow_import": False, "allow_thread_isolation": False,
              "allow_memory_monitor": False, "timeout": 5}

    run("S8-getitem-class",
        "def handle(request):\n    request['__class__']\n    return {}\n",
        sb_off, expect_success=False, req_obj=real_req)

    run("S8-getitem-getattribute",
        "def handle(request):\n    request['__getattribute__']\n    return {}\n",
        sb_off, expect_success=False, req_obj=real_req)

    run("S8-getitem-init",
        "def handle(request):\n    request['__init__']\n    return {}\n",
        sb_off, expect_success=False, req_obj=real_req)

    run("S8-getitem-normal-ok",
        "def handle(request):\n    return {'m': request['method']}\n",
        sb_off, expect_success=True, req_obj=real_req)

    # ── S8: write guard 下划线属性写/删 ───────────────────────────
    run("S8-setattr-dunder-class",
        "def handle(request):\n    class A(object):\n        pass\n    a = A()\n"
        "    a.__class__ = A\n    return {}\n",
        sb_off, expect_success=False)

    run("S8-builtin-setattr-dunder",
        "def handle(request):\n    class A(object):\n        pass\n    a = A()\n"
        "    setattr(a, '__class__', A)\n    return {}\n",
        sb_off, expect_success=False)

    run("S8-delattr-dunder",
        "def handle(request):\n    class A(object):\n        pass\n    a = A()\n"
        "    delattr(a, '__dict__')\n    return {}\n",
        sb_off, expect_success=False)

    run("S8-setattr-normal-ok",
        "def handle(request):\n    class A(object):\n        pass\n    a = A()\n"
        "    a.x = 5\n    return {'v': a.x}\n",
        sb_off, expect_success=True)

    run("S8-builtin-setattr-normal-ok",
        "def handle(request):\n    class A(object):\n        pass\n    a = A()\n"
        "    setattr(a, 'y', 7)\n    return {'v': a.y}\n",
        sb_off, expect_success=True)

    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  [PASS] %s" % n)
    print("FAILED: %d" % len(FAILED))
    for n in FAILED:
        print("  [FAIL] %s" % n)
    sys.exit(1 if FAILED else 0)
