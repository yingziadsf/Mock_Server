# -*- coding: utf-8 -*-
"""run_all.py：一键跑全部测试（独立模式，不依赖 pytest）。
用法：python tests/run_all.py [port]
退出码：0=全绿，1=有失败。"""
import subprocess
import sys
import os

TESTS = [
    "test_transport_encryption.py",
    "test_auth_matrix.py",
    "test_sandbox_escape_p0.py",
    "test_import_modes.py",
    "test_script_request_ux.py",
    "test_soap_helper.py",
    "test_parse_helper.py",
    "test_script_check.py",
    "test_script_errors.py",
    "test_time_service_types.py",
    "test_ai_generate.py",
    "test_subprocess_queue_deadlock.py",
    "test_limits.py",
    "test_concurrent_rules.py",
    "test_terminal.py",
    "test_terminal_files.py",
    "test_shell_fetch_scan.py",
    "test_proxy_mux.py",
    "test_p0_http_smoke.py",
    "test_p1_http_smoke.py",
    "test_p2_http_smoke.py",
    "test_p3_http_smoke.py",
]

def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "5000"
    here = os.path.dirname(os.path.abspath(__file__))
    failed = []
    for t in TESTS:
        path = os.path.join(here, t)
        if not os.path.isfile(path):
            print("SKIP (not found):", t)
            continue
        print("\n" + "=" * 60)
        print("RUNNING:", t)
        print("=" * 60)
        rc = subprocess.call([sys.executable, path, port])
        if rc != 0:
            failed.append(t)
    print("\n" + "=" * 60)
    if failed:
        print("FAILED tests:", ", ".join(failed))
    else:
        print("ALL TESTS PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
