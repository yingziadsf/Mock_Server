# -*- coding: utf-8 -*-
"""run_suite_with_server.py: self-contained test runner (start server -> run_all -> kill server).

Conventions (per project memory):
- Long-running child processes may be reaped across session turns, so the test
  server must be started and stopped inside ONE process (this driver).
- Test service port 5099 by default; kill precisely by PID, never touch other
  python processes (resident main.py must not be harmed).

Usage: python tests/run_suite_with_server.py [port]
Exit code: 0 = all tests passed.
"""
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT, "backend")
PORT = sys.argv[1] if len(sys.argv) > 1 else "5099"
HEALTH = "http://127.0.0.1:%s/mock/mock_server/api/auth/crypto-key" % PORT


def main():
    log_path = os.path.join(ROOT, "server-test.log")
    env = dict(os.environ)
    env["MOCK_PORT"] = PORT
    with open(log_path, "wb") as logf:
        srv = subprocess.Popen(
            [sys.executable, "main.py"],
            cwd=BACKEND,
            env=env,
            stdout=logf,
            stderr=subprocess.STDOUT,
        )
    try:
        up = False
        for _ in range(60):
            time.sleep(1)
            if srv.poll() is not None:
                print("SERVER EXITED EARLY rc=%s" % srv.returncode)
                return 2
            try:
                r = urllib.request.urlopen(HEALTH, timeout=2)
                if r.status == 200:
                    up = True
                    break
            except Exception:
                pass
        if not up:
            print("SERVER START FAILED (health check timeout)")
            return 2
        print("server up on port %s (pid %s)" % (PORT, srv.pid))
        rc = subprocess.call(
            [sys.executable, os.path.join(ROOT, "tests", "run_all.py"), PORT]
        )
        return rc
    finally:
        srv.terminate()
        try:
            srv.wait(10)
        except Exception:
            srv.kill()
        print("server stopped (pid %s)" % srv.pid)


if __name__ == "__main__":
    sys.exit(main())
