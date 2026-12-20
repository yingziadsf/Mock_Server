# -*- coding: utf-8 -*-
"""test_terminal_su_hook_live：OSC7 钩子重注入的真机端到端验证（含修复前后对照）。

与 test_terminal_cwd_hook.py（假通道驱动逻辑）互补：这里连**真实 sshd +
真实 bash + 真实 su**，用同一套流程跑两遍：

  A. 关掉重注入（把 _reinject_cwd_hook 换成 no-op）= 修复前的行为
     → `su -` 之后不再有任何 OSC7，`cd /tmp` 后前端 cwd 仍停在旧值（bug 复现）；
  B. 开启重注入 = 修复后
     → 自动补注入一行钩子，OSC7 直接给到 /root，`cd /tmp` 后跟随 /tmp。

其余断言：注入行回显确实进字节流（前端过滤器才有东西可剥）、没有语法错误、
提权身份保留。

前置：docker 容器 mocksu（python:3.12-slim + openssh-server）
  docker start mocksu          # 22 → 宿主机 2222
  fileuser/filepass → su - root（rootpass）

用法：python tests/test_terminal_su_hook_live.py [port]
"""
import asyncio
import os
import re
import socket
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

import paramiko  # noqa: E402

from services.terminal_service import (                      # noqa: E402
    CWD_HOOK, CWD_HOOK_REINJECT, TerminalConnection,
)

HOST = os.environ.get("MOCKSU_HOST", "127.0.0.1")
PORT = int(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MOCKSU_PORT", "2222"))
USER = os.environ.get("MOCKSU_USER", "fileuser")
PASSWORD = os.environ.get("MOCKSU_PASS", "filepass")
SU_PASS = os.environ.get("MOCKSU_SU_PASS", "rootpass")

OSC7_RE = re.compile(rb"\x1b\]7;file://([^\x07]*)\x07")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


class FakeWS(object):
    def __init__(self):
        self.chunks = []
        self.frames = []

    async def send_json(self, obj):
        self.frames.append(obj)

    async def send_bytes(self, data):
        self.chunks.append(data)

    def text(self):
        return b"".join(self.chunks).decode("utf-8", "replace")

    def osc7_paths(self):
        return [m.group(1).decode("utf-8", "replace")
                for m in OSC7_RE.finditer(b"".join(self.chunks))]


async def wait_until(pred, timeout=8.0, step=0.1):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(step)
    return False


def make_row():
    return types.SimpleNamespace(
        id=1, name="mocksu", host=HOST, port=PORT, username=USER,
        auth_type="password", secret_encrypted="", passphrase_encrypted=None)


async def _noop():
    """把重注入做成空操作（复现修复前行为用）。"""
    return None


async def run_session(reinject, tag):
    """跑一遍「登录 → 注入首屏钩子 → su - → cd /tmp」，返回 (ws, conn)。"""
    print("\n[%s] 连接 %s:%d（%s）" % (tag, HOST, PORT, USER))
    transport = paramiko.Transport((HOST, PORT))
    transport.connect(username=USER, password=PASSWORD)
    chan = transport.open_session()
    chan.get_pty(term="xterm-256color", width=100, height=30)
    chan.invoke_shell()

    ws = FakeWS()
    conn = TerminalConnection(ws, USER, 1, make_row(), "tok", 100, 30, "127.0.0.1")
    conn.chan = chan
    conn.transport = transport
    conn.start_pumps()
    if conn._watchdog_task is not None:
        conn._watchdog_task.cancel()
        conn._watchdog_task = None
    if not reinject:
        conn._reinject_cwd_hook = _noop   # 只在当前实例上关掉

    # 等价 open_connection 的 _inject_cwd_hook
    chan.sendall((CWD_HOOK + "\n").encode("ascii"))
    await wait_until(lambda: len(ws.osc7_paths()) >= 1, 8.0)
    check("[%s] 首屏钩子输出 OSC7" % tag, bool(ws.osc7_paths()))
    check("[%s] 首屏 cwd = /home/fileuser" % tag,
          bool(ws.osc7_paths()) and ws.osc7_paths()[-1].endswith("/home/fileuser"),
          ws.osc7_paths()[-1:] or None)

    # 用户输入必须走 conn.send_input（浏览器侧路径），这样才会经过
    # LineAssembler 的切换命令识别；直接写 chan 只是在模拟服务端注入。
    await conn.send_input(b"su -\r")
    await wait_until(lambda: "Password:" in ws.text(), 6.0)
    check("[%s] su 弹出密码提示" % tag, "Password:" in ws.text())
    await conn.send_input((SU_PASS + "\r").encode("ascii"))
    # 等新 shell 出提示符 + 等待窗跑完（MIN_SILENCE 0.7s，巡检 0.1s）
    await asyncio.sleep(3.0)
    await conn.send_input(b"cd /tmp && echo MARK-$PWD\r")
    await asyncio.sleep(2.0)
    return ws, conn


async def close_session(conn):
    conn.closed = True
    for t in (conn._pump_task, conn._hook_task):
        if t is not None:
            t.cancel()
    try:
        conn.chan.close()
    except Exception:  # noqa: BLE001
        pass
    try:
        conn.transport.close()
    except Exception:  # noqa: BLE001
        pass


async def main():
    sock = socket.socket()
    try:
        sock.settimeout(3.0)
        sock.connect((HOST, PORT))
    except Exception as e:  # noqa: BLE001
        print("SKIP: 连不上 %s:%d（%s）——需要 docker start mocksu" % (HOST, PORT, e))
        return 2
    finally:
        sock.close()

    # ── A. 修复前：关掉重注入，复现 bug ──────────────────────────────
    ws, conn = await run_session(False, "修复前")
    try:
        rooted = [p for p in ws.osc7_paths() if p.endswith("/root")]
        check("[修复前] su 后没有 /root 的 OSC7（复现）", not rooted, rooted[:2])
        tmp = [p for p in ws.osc7_paths() if p.endswith("/tmp")]
        check("[修复前] cd /tmp 后前端 cwd 仍不更新（复现）", not tmp, tmp[:2])
        check("[修复前] 命令确实执行了（shell 内部 cwd 已是 /tmp）",
              "MARK-/tmp" in ws.text())
    finally:
        await close_session(conn)

    # ── B. 修复后：自动重注入 ───────────────────────────────────────
    ws, conn = await run_session(True, "修复后")
    try:
        paths = ws.osc7_paths()
        check("[修复后] 出现 /root 的 OSC7",
              any(p.endswith("/root") for p in paths), paths[-3:])
        check("[修复后] cd /tmp 后 OSC7 跟随",
              any(p.endswith("/tmp") for p in paths), paths[-3:])
        frames = [f for f in ws.frames
                  if isinstance(f, dict) and f.get("type") == "cwd_hook"]
        check("[修复后] 下发 cwd_hook 控制帧", len(frames) == 1, ws.frames)
        check("[修复后] 控制帧带重注入原文",
              bool(frames) and frames[0].get("cmd") == CWD_HOOK_REINJECT)
        raw = b"".join(ws.chunks)
        idx = raw.find(b"__mock_osc7")
        check("[修复后] 注入行回显进了字节流（供前端剥除）", idx >= 0,
              "锚点未在字节流中找到")
        if idx >= 0:
            print("    回显上下文:", repr(raw[max(0, idx - 40):idx + 80]))
        low = ws.text().lower()
        check("[修复后] 无语法错误 / Bad substitution",
              "syntax error" not in low and "bad substitution" not in low)
        check("[修复后] 提权身份保留（提示符为 #）", "#" in ws.text())
    finally:
        await close_session(conn)

    print("\n%d passed, %d failed, %d total"
          % (len(PASSED), len(FAILED), len(PASSED) + len(FAILED)))
    if FAILED:
        for f in FAILED:
            print("  FAILED:", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
