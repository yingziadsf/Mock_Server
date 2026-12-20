# -*- coding: utf-8 -*-
"""第三方包端到端回归（HTTP 层）：上传 .py → 规则沙箱选中 → 试跑 import。

运行：C:\\Python313\\python.exe tests/test_custom_package_e2e.py [port]

与 test_custom_package_import.py 的关系：那个是进程内 + worker 子进程的函数级
回归；本脚本走真实 FastAPI 服务（登录 → multipart 上传 → /scripts/test 试跑），
断言的是用户现场那条完整链路。自起自停服务，测前备份 / 测后还原 data/mock.db。
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT, "backend")
DB = os.path.join(ROOT, "data", "mock.db")
DB_BAK = DB + ".e2e_bak"
PORT = sys.argv[1] if len(sys.argv) > 1 else "5099"
BASE = "http://127.0.0.1:%s/mock/mock_server/api" % PORT

PKG_FILE = "e2e_probe_mod.py"
PKG_CODE = b"def greet():\n    return 'hello-e2e'\n"
PASSED, FAILED = [], []


def req(method, path, token=None, body=None, timeout=60):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def upload_py(token, filename, content):
    boundary = "----e2e" + uuid.uuid4().hex
    body = b"".join([
        ("--%s\r\n" % boundary).encode(),
        ('Content-Disposition: form-data; name="file"; filename="%s"\r\n' % filename).encode(),
        b"Content-Type: text/x-python\r\n\r\n",
        content,
        ("\r\n--%s--\r\n" % boundary).encode(),
    ])
    r = urllib.request.Request(
        BASE + "/scripts/upload-package", data=body, method="POST",
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def wait_up():
    health = BASE + "/auth/crypto-key"
    for _ in range(60):
        time.sleep(1)
        try:
            with urllib.request.urlopen(health, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
    return False


def trial(token, script, custom_packages, timeout=15):
    return req("POST", "/scripts/test", token, body={
        "script_content": script,
        "sandbox_config": {
            "allow_import": True,
            "import_mode": "custom",
            "custom_packages": custom_packages,
            "timeout": 10,
        },
        "body": "{}",
    }, timeout=timeout)


def main():
    had_db = os.path.isfile(DB)
    if had_db:
        shutil.copyfile(DB, DB_BAK)

    log_path = os.path.join(ROOT, "server-e2e.log")
    env = dict(os.environ)
    env["MOCK_PORT"] = PORT
    srv = None
    rc = 1
    try:
        with open(log_path, "wb") as logf:
            srv = subprocess.Popen([sys.executable, "main.py"], cwd=BACKEND,
                                   env=env, stdout=logf, stderr=subprocess.STDOUT)
        if not wait_up():
            print("SERVER START FAILED")
            return 2
        print("server up on %s" % PORT)

        st, d = req("POST", "/auth/login",
                    body={"username": "admin", "password": "admin123"})
        tok = d.get("access_token")
        check("login-admin", st == 200 and bool(tok), "st=%s %s" % (st, str(d)[:120]))
        if not tok:
            return 1

        st, d = upload_py(tok, PKG_FILE, PKG_CODE)
        check("upload-.py-成功且解析出模块名",
              st == 200 and d.get("modules") == ["e2e_probe_mod"],
              "st=%s %s" % (st, str(d)[:160]))

        script = ("def handle(request):\n"
                  "    import e2e_probe_mod\n"
                  "    return {'v': e2e_probe_mod.greet()}\n")
        st, d = trial(tok, script, [PKG_FILE])
        check("试跑-选中包可 import 并拿到返回值",
              st == 200 and d.get("success") is True
              and (d.get("script_output") or {}).get("v") == "hello-e2e",
              "st=%s success=%s err=%s out=%s" % (
                  st, d.get("success"), (d.get("error") or "")[:140],
                  d.get("script_output")))

        st, d = trial(tok, script, [])
        check("试跑-未选中包仍被策略拒绝",
              st == 200 and d.get("success") is False
              and "禁止导入" in (d.get("error") or ""),
              "st=%s err=%s" % (st, (d.get("error") or "")[:140]))

        st, d = upload_py(tok, "e2e-bad-name.py", PKG_CODE)
        check("上传-非法 .py 文件名被 422 拒绝且提示清晰",
              st in (400, 422) and "import" in json.dumps(d, ensure_ascii=False),
              "st=%s %s" % (st, str(d)[:160]))

        st, d = req("DELETE", "/scripts/package/" + PKG_FILE, tok)
        check("删除-package 清理成功", st == 200, "st=%s %s" % (st, str(d)[:120]))

        raise SystemExit(0 if not FAILED else 1)
    finally:
        if srv is not None:
            srv.terminate()
            try:
                srv.wait(10)
            except Exception:
                srv.kill()
        # 兜底清包文件（API 删除失败的场景）
        pkg_dir = os.path.join(ROOT, "data", "packages")
        for name in (PKG_FILE, "e2e-bad-name.py"):
            try:
                os.remove(os.path.join(pkg_dir, name))
            except OSError:
                pass
        if had_db and os.path.isfile(DB_BAK):
            shutil.copyfile(DB_BAK, DB)
            os.remove(DB_BAK)
        print("PASSED %d" % len(PASSED))
        for n in PASSED:
            print("  ok  %s" % n)
        if FAILED:
            print("FAILED %d" % len(FAILED))
            for n in FAILED:
                print("  X   %s" % n)
        total = len(PASSED) + len(FAILED)
        print("RESULT %d/%d" % (len(PASSED), total))


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        sys.exit(e.code)
