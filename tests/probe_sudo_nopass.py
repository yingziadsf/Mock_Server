# -*- coding: utf-8 -*-
"""诊断：sudo -i（免密码）后重注入的原始字节流形态。

用法：python tests/probe_sudo_nopass.py [port]
前置：docker start mocksu；fileuser 已配 NOPASSWD。
"""
import asyncio
import os
import re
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

OSC7_RE = re.compile(rb"\x1b\]7;file://([^\x07]*)\x07")


class FakeWS(object):
    def __init__(self):
        self.chunks = []
        self.frames = []

    async def send_json(self, obj):
        self.frames.append(obj)

    async def send_bytes(self, data):
        self.chunks.append(data)


async def main():
    transport = paramiko.Transport((HOST, PORT))
    transport.connect(username=USER, password=PASSWORD)
    chan = transport.open_session()
    chan.get_pty(term="xterm-256color", width=100, height=30)
    chan.invoke_shell()

    ws = FakeWS()
    row = types.SimpleNamespace(
        id=1, name="mocksu", host=HOST, port=PORT, username=USER,
        auth_type="password", secret_encrypted="", passphrase_encrypted=None)
    conn = TerminalConnection(ws, USER, 1, row, "tok", 100, 30, "127.0.0.1")
    conn.chan = chan
    conn.transport = transport
    conn.start_pumps()
    if conn._watchdog_task is not None:
        conn._watchdog_task.cancel()
        conn._watchdog_task = None

    chan.sendall((CWD_HOOK + "\n").encode("ascii"))
    await asyncio.sleep(1.5)
    print("== 首屏 OSC7:", [m.group(1).decode("utf8", "replace")
                            for m in OSC7_RE.finditer(b"".join(ws.chunks))])

    stage_head = b"".join(ws.chunks)
    mark = len(stage_head)
    t0 = time.monotonic()
    await conn.send_input(b"sudo -i\r")
    for wait in (1.0, 1.0, 1.0, 2.0):
        await asyncio.sleep(wait)
        print("  t=%.1fs chunks=%d osc7=%d" % (
            time.monotonic() - t0, len(ws.chunks), len(ws.osc7_paths()) if hasattr(ws, "osc7_paths") else -1))

    raw = b"".join(ws.chunks)
    print("\n== OSC7 全量:", [m.group(1).decode("utf8", "replace")
                              for m in OSC7_RE.finditer(raw)])
    print("== 帧:", [f.get("type") for f in ws.frames if isinstance(f, dict)])
    seg = raw[mark:]
    vis = seg.replace(b"\x1b]7;", b"<OSC7;")
    vis = re.sub(rb"\x1b\[[0-9;?]*[a-zA-Z]", lambda m: b"<CSI>" if m.group(0) not in (b"\x1b[K",) else b"<EL>", vis)
    print("\n== sudo 之后的原始片段（len=%d）==" % len(seg))
    print(repr(vis[:4000]))
    print("\n== 可读文本 ==")
    print(re.sub(r"\x1b\][^\x07]*\x07", "", seg.decode("utf8", "replace")))

    # 再发一条命令，确认 cwd 与身份
    await conn.send_input(b"pwd; ls -1 /opt/rootfiles | tail -2\r")
    await asyncio.sleep(1.2)
    raw2 = b"".join(ws.chunks)[mark:]
    print("\n== pwd 之后 OSC7:", [m.group(1).decode("utf8", "replace")
                                   for m in OSC7_RE.finditer(b"".join(ws.chunks))])
    print(re.sub(r"\x1b\][^\x07]*\x07", "", raw2.decode("utf8", "replace"))[-1200:])

    conn.closed = True
    chan.close()
    transport.close()

    # 导出渲染用夹具（真实字节流；Node 侧用 xterm 重放比对提示符份数）
    import base64
    import json
    fx = {
        "head": base64.b64encode(stage_head).decode("ascii"),
        "after_sudo": base64.b64encode(raw[len(stage_head):]).decode("ascii"),
        "hook": CWD_HOOK,
        "reinject": CWD_HOOK_REINJECT,
    }
    out = os.path.join(HERE, "js", "fixtures", "sudo_nopass.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(fx, f)
    print("\n== fixture 已写入", out)


if __name__ == "__main__":
    asyncio.run(main())
