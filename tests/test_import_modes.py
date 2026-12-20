# -*- coding: utf-8 -*-
"""导入模式校验回归（第四十二批）。运行：C:\\Python313\\python.exe tests/test_import_modes.py

覆盖：
  1. custom 模式放行范围 = 白名单 + 常用安全标准库 + 自选第三方包（需求变更）
  2. from X import Y 校验的是 X（from 目标），不是 Y
  3. 发行名 ≠ 导入名的映射（上传包走 modules；sys:: 系统包走分发元数据）
  4. 未选中/越界导入一律拒绝
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services import script_sandbox as sb  # noqa: E402

PASSED = []
FAILED = []

# 模拟包仓库：python-dateutil（发行名）→ dateutil（导入名）
FAKE_META = {
    "python_dateutil-2.8.2-py2.py3-none-any.whl": {
        "modules": ["dateutil"],
        "size": 1, "name": "python-dateutil", "version": "2.8.2", "dependencies": [],
    },
}

DATEUTIL_WHL = "python_dateutil-2.8.2-py2.py3-none-any.whl"


def install_fake_dateutil():
    """dateutil 本机未必安装：注入假模块，让「过校验后真实导入」可断言成功。"""
    if "dateutil" not in sys.modules:
        m = types.ModuleType("dateutil")
        m.tz = object()
        sys.modules["dateutil"] = m


def run(name, script, cfg_over, expect_success, expect_error_contains=None):
    cfg = sb.merge_sandbox_config({
        "allow_import": True,
        "import_mode": "custom",
        "custom_packages": [DATEUTIL_WHL],
    })
    cfg.update(cfg_over or {})
    req = sb.build_request_context("GET", "/t", {}, {}, b"", "text/plain")
    r = sb._run_sync(script, cfg, req, {"body": "", "status_code": 200, "headers": {}})
    ok = True
    detail = []
    if expect_success is True and not r["success"]:
        ok = False
        detail.append("期望成功实际失败: %s" % (r.get("error") or "")[:160])
    if expect_success is False and r["success"]:
        ok = False
        detail.append("期望失败实际成功")
    if expect_success is False and expect_error_contains:
        err = r.get("error") or ""
        if expect_error_contains not in err:
            ok = False
            detail.append("错误不含 %r，实际: %s" % (expect_error_contains, err[:160]))
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, "; ".join(detail)))


def main():
    sb.load_package_meta = lambda: FAKE_META  # 不落盘，包仓库内存模拟
    install_fake_dateutil()

    # ── 1. custom 模式放行范围 ──
    run("C1-custom-白名单-json可导入",
        "def handle(request):\n    from json import loads\n    return {'ok': 1}\n",
        {"custom_packages": []}, True)
    run("C2-custom-标准库-base64可导入（本次需求）",
        "def handle(request):\n    import base64\n    return {'ok': 1}\n",
        {"custom_packages": []}, True)
    run("C3-custom-标准库-subprocess仍禁（任何模式都禁）",
        "def handle(request):\n    import subprocess\n    return {'ok': 1}\n",
        {"custom_packages": []}, False, "禁止导入")
    run("C4-whitelist模式-base64仍拒（回归）",
        "def handle(request):\n    import base64\n    return {'ok': 1}\n",
        {"import_mode": "whitelist", "custom_packages": []}, False, "禁止导入")
    run("C5-stdlib模式-base64可导入（回归）",
        "def handle(request):\n    import base64\n    return {'ok': 1}\n",
        {"import_mode": "stdlib", "custom_packages": []}, True)

    # ── 2. from X import Y 校验对象是 X ──
    run("F1-from选中包导入-from dateutil import tz 过校验",
        "def handle(request):\n    from dateutil import tz\n    return {'ok': 1}\n",
        {}, True)
    run("F2-校验X不校验Y-from nonexistent import dateutil 必须拒",
        "def handle(request):\n    from nonexistent import dateutil\n    return {'ok': 1}\n",
        {}, False, "禁止导入")
    run("F3-发行名直导-from python_dateutil import tz 必须拒",
        "def handle(request):\n    from python_dateutil import tz\n    return {'ok': 1}\n",
        {}, False, "禁止导入")
    run("F4-未选中包-from dateutil import tz 必须拒",
        "def handle(request):\n    from dateutil import tz\n    return {'ok': 1}\n",
        {"custom_packages": []}, False, "禁止导入")

    # ── 3. sys:: 系统包解析（发行名 ≠ 导入名，此前解析为空集被误拦） ──
    mods = sb.custom_modules_for(["sys::python-multipart"])
    if "multipart" in mods:
        PASSED.append("S1-sys包-python-multipart 解析出 multipart")
    else:
        FAILED.append("S1-sys包-python-multipart 解析出 multipart -> 实际 %s" % sorted(mods))
    run("S2-sys包选中后-import multipart 可导入",
        "def handle(request):\n    import multipart\n    return {'ok': 1}\n",
        {"custom_packages": ["sys::python-multipart"]}, True)
    run("S3-sys包选中-无关模块 from dateutil import tz 仍拒",
        "def handle(request):\n    from dateutil import tz\n    return {'ok': 1}\n",
        {"custom_packages": ["sys::python-multipart"]}, False, "禁止导入")
    # S4: python-multipart 0.0.20+ 双顶层名（multipart / python_multipart），
    # 0.0.8（py37 环境）只有 multipart —— 按解析结果条件断言，两环境皆绿。
    if "python_multipart" in sb.custom_modules_for(["sys::python-multipart"]):
        run("S4-sys包双顶层名-python_multipart 同样放行（发行版真实提供）",
            "def handle(request):\n    import python_multipart\n    return {'ok': 1}\n",
            {"custom_packages": ["sys::python-multipart"]}, True)
    else:
        PASSED.append("S4-skip（当前环境发行版仅提供 multipart）")

    print("PASSED %d" % len(PASSED))
    for n in PASSED:
        print("  ok  %s" % n)
    if FAILED:
        print("FAILED %d" % len(FAILED))
        for n in FAILED:
            print("  X   %s" % n)
    print("RESULT %d/%d" % (len(PASSED), len(PASSED) + len(FAILED)))
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
