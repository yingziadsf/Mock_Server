# -*- coding: utf-8 -*-
"""第三方包（自定义 .py / .whl）导入链路回归。

运行：C:\\Python313\\python.exe tests/test_custom_package_import.py
（py37 环境：python.exe tests/test_custom_package_import.py）

背景（第六十七批）：包管理里上传并选中的 .py 包，规则脚本 import 时报
No module named 'xxx'。根因是 data/packages 只被 main.py 的 lifespan 追加进
**主进程** sys.path，而脚本默认在 script_worker.py 子进程执行，子进程不加载
main.py，sys.path 里没有包仓库目录 → 策略放行后真实导入仍失败。

覆盖：
  1. 同进程 _run_sync（子进程不可用时的线程池回退路径）能 import 真实 .py 包
  2. 子进程 _execute_script_subprocess（生产默认路径）能 import 真实 .py 包
  3. sys.path 放宽不削弱权限：未选中的包仍被沙箱策略拒绝（不得变成可导入）
  4. .whl 解压目录形态（data/packages/<dist>/包目录）同样能从包仓库导入
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(HERE, "..", "backend")
sys.path.insert(0, BACKEND)

from core.config import DATA_DIR  # noqa: E402
from services import script_sandbox as sb  # noqa: E402

PKG_DIR = DATA_DIR / "packages"
META_FILE = PKG_DIR / "packages.json"

SELECTED_PY = "probe_biz.py"
UNSELECTED_PY = "probe_other.py"
WHL_DIST = "probe_wheel-1.0"          # 等价 .whl 解压目录：packages/probe_wheel-1.0/
WHL_MODULE = "probe_wheel"

PASSED = []
FAILED = []
_OWN_META_KEYS = (SELECTED_PY, UNSELECTED_PY, "probe_wheel-1.0-py3-none-any.whl")


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def setup():
    PKG_DIR.mkdir(parents=True, exist_ok=True)

    _write(PKG_DIR / SELECTED_PY, "def greet():\n    return 'hello-selected'\n")
    _write(PKG_DIR / UNSELECTED_PY, "def greet():\n    return 'hello-unselected'\n")
    _write(PKG_DIR / WHL_DIST / WHL_MODULE / "__init__.py",
           "def greet():\n    return 'hello-wheel'\n")

    meta = _read_meta()
    meta[SELECTED_PY] = {"modules": ["probe_biz"], "size": 40,
                         "name": "probe-biz", "version": "", "dependencies": []}
    meta[UNSELECTED_PY] = {"modules": ["probe_other"], "size": 42,
                           "name": "probe-other", "version": "", "dependencies": []}
    meta["probe_wheel-1.0-py3-none-any.whl"] = {"modules": [WHL_MODULE], "size": 100,
                                                "name": "probe-wheel", "version": "1.0",
                                                "dependencies": []}
    _write_meta(meta)


def _read_meta():
    try:
        data = json.loads(META_FILE.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_meta(meta):
    META_FILE.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) if meta else "{}",
        encoding="utf-8")


def teardown():
    for p in (SELECTED_PY, UNSELECTED_PY):
        try:
            os.remove(str(PKG_DIR / p))
        except OSError:
            pass
    shutil.rmtree(str(PKG_DIR / WHL_DIST), ignore_errors=True)
    shutil.rmtree(str(PKG_DIR / "__pycache__"), ignore_errors=True)
    # 只摘掉本测试写入的 meta 条目（不整体覆盖备份：备份本身若被历史污染会传染）
    meta = _read_meta()
    for k in _OWN_META_KEYS:
        meta.pop(k, None)
    _write_meta(meta)
    for name in ("probe_biz", "probe_other", "probe_wheel"):
        sys.modules.pop(name, None)
    # 还原后清掉本测试追加的 sys.path 项（只删包仓库路径，保留模块级修复的影响面）
    sys.path[:] = [p for p in sys.path
                   if os.path.realpath(p or os.getcwd()) != os.path.realpath(str(PKG_DIR))]


def _cfg(custom_packages):
    return sb.merge_sandbox_config({
        "allow_import": True,
        "import_mode": "custom",
        "custom_packages": custom_packages,
        "timeout": 10,
    })


def _script(modname):
    return ("def handle(request):\n"
            "    import %s\n"
            "    return {'v': %s.greet()}\n" % (modname, modname))


def _run_inprocess(script, custom_packages):
    req = sb.build_request_context("GET", "/t", {}, {}, b"", "127.0.0.1")
    resp = {"status_code": 200, "headers": {}, "body": None}
    return sb._run_sync(script, _cfg(custom_packages), req, resp)


def _run_subprocess(script, custom_packages):
    req = sb.build_request_context("GET", "/t", {}, {}, b"", "127.0.0.1")
    return sb._execute_script_subprocess(script, _cfg(custom_packages), req)


def check(name, result, expect_success, expect_value=None, expect_error_contains=None):
    ok = True
    detail = []
    if bool(result.get("success")) != bool(expect_success):
        ok = False
        detail.append("期望 success=%s 实际 %s，error=%s"
                      % (expect_success, result.get("success"),
                         (result.get("error") or "").splitlines()[:2]))
    if ok and expect_value is not None:
        got = (result.get("script_output") or {}).get("v")
        if got != expect_value:
            ok = False
            detail.append("返回 %r，期望 %r" % (got, expect_value))
    if ok and expect_error_contains:
        err = result.get("error") or ""
        if expect_error_contains not in err:
            ok = False
            detail.append("错误不含 %r，实际: %s" % (expect_error_contains, err[:160]))
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, "; ".join(detail)))


def main():
    setup()
    try:
        # 前置断言：模块级修复确实把包仓库塞进了本进程 sys.path
        real = os.path.realpath(str(PKG_DIR))
        if any(os.path.realpath(p or os.getcwd()) == real for p in sys.path):
            PASSED.append("P0-包仓库已在 sys.path（模块级自动追加）")
        else:
            FAILED.append("P0-包仓库已在 sys.path -> 未找到 %s" % PKG_DIR)

        # 1. 同进程（线程池回退路径）
        check("A1-同进程-选中.py包可导入并执行",
              _run_inprocess(_script("probe_biz"), [SELECTED_PY]),
              True, "hello-selected")

        # 2. 子进程（生产默认路径）
        check("B1-子进程-选中.py包可导入并执行",
              _run_subprocess(_script("probe_biz"), [SELECTED_PY]),
              True, "hello-selected")
        check("B2-子进程-whl解压目录包可导入",
              _run_subprocess(_script(WHL_MODULE), ["probe_wheel-1.0-py3-none-any.whl"]),
              True, "hello-wheel")

        # 3. 权限不因 sys.path 放宽而削弱
        check("C1-子进程-未选中包仍被策略拒绝",
              _run_subprocess(_script("probe_other"), [SELECTED_PY]),
              False, expect_error_contains="禁止导入")
        check("C2-同进程-未选中包仍被策略拒绝",
              _run_inprocess(_script("probe_other"), [SELECTED_PY]),
              False, expect_error_contains="禁止导入")
    finally:
        teardown()

    print("PASSED %d" % len(PASSED))
    for n in PASSED:
        print("  ok  %s" % n)
    if FAILED:
        print("FAILED %d" % len(FAILED))
        for n in FAILED:
            print("  X   %s" % n)
    total = len(PASSED) + len(FAILED)
    print("RESULT %d/%d" % (len(PASSED), total))
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
