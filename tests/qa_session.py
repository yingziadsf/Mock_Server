# -*- coding: utf-8 -*-
"""qa_session.py: 单进程 UI 验证会话驱动。

流程：备份 mock.db（sqlite backup API）→ 起本地服务（5000）→ admin 登录取 token
写 _uiqa_token.txt → 运行传入的 node 快照/验证脚本 → 停服务（精确 PID）→ 还原 mock.db。

用法: C:/Python313/python.exe tests/qa_session.py <node_script> [脚本参数...]
退出码：node 脚本的退出码（0=通过）；基础设施失败为 2。

约定（项目记忆）：跨 turn 长驻子进程会被回收，服务必须与验证同进程内起停；
测前备份测后还原 mock.db；只杀本驱动起的 python PID，不动其它 python。
"""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(ROOT, "backend")
DB_PATH = os.path.join(ROOT, "data", "mock.db")
BAK_PATH = os.path.join(ROOT, ".workbuddy", "qa-mock.db.bak")
TOKEN_PATH = os.path.join(ROOT, "_uiqa_token.txt")
PORT = os.environ.get("QA_PORT", "5000")
API = "http://127.0.0.1:%s/mock/mock_server/api" % PORT
HEALTH = API + "/auth/crypto-key"
PY = os.environ.get("QA_PY", r"C:\Python313\python.exe")


def log(msg):
    print("[qa] %s" % msg, flush=True)


def backup_db():
    if not os.path.exists(DB_PATH):
        log("mock.db 不存在，跳过备份")
        return
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(BAK_PATH)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    log("mock.db 已备份 -> %s" % BAK_PATH)


def restore_db():
    if not os.path.exists(BAK_PATH):
        return
    shutil.copyfile(BAK_PATH, DB_PATH)
    log("mock.db 已还原")


def req_json(method, path, body=None, token=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(r, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def wait_health(srv, timeout=40):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if srv.poll() is not None:
            raise RuntimeError("server exited early rc=%s" % srv.returncode)
        try:
            r = urllib.request.urlopen(HEALTH, timeout=2)
            if r.status == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("server health check timeout")


def port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    node_script = os.path.abspath(sys.argv[1])
    extra = sys.argv[2:]

    if not port_free(PORT):
        log("端口 %s 被占用，无法起测试服务" % PORT)
        return 2

    backup_db()
    log_path = os.path.join(ROOT, ".workbuddy", "qa-server.log")
    env = dict(os.environ)
    env["MOCK_PORT"] = PORT
    srv = None
    try:
        with open(log_path, "wb") as logf:
            srv = subprocess.Popen(
                [PY, "main.py"], cwd=BACKEND, env=env,
                stdout=logf, stderr=subprocess.STDOUT)
        wait_health(srv)
        log("server up on %s (pid %s)" % (PORT, srv.pid))

        tok = req_json("POST", "/auth/login",
                       {"username": "admin", "password": "admin123"})
        token = tok.get("access_token")
        if not token:
            raise RuntimeError("admin login failed: %s" % tok)
        with open(TOKEN_PATH, "w", encoding="utf-8") as f:
            f.write(token)
        log("token written -> %s" % TOKEN_PATH)

        rc = subprocess.call(["node", node_script] + extra)
        log("node script rc=%s" % rc)
        return rc
    finally:
        if srv is not None and srv.poll() is None:
            srv.terminate()
            try:
                srv.wait(10)
            except Exception:
                srv.kill()
            log("server stopped (pid %s)" % srv.pid)
        restore_db()


if __name__ == "__main__":
    sys.exit(main())
