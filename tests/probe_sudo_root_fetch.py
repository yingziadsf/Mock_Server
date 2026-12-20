# -*- coding: utf-8 -*-
"""验证：sudo -i 之后，SFTP 看不见 /root 文件，shell 通道（C2 PTY）能读到。

对应第六十四批的「免密码 sudo -i 后不能打开文件」：SFTP stat 走登录用户
fileuser，/root 是 0700 → 全部 ENOENT/EACCES → 链接探测落空。
/file/stat 现在会带 shell_fallback，前端挂乐观链接；点击时 /file/open
的 shell 通道在 root shell 里读。

用法：python tests/probe_sudo_root_fetch.py [port]
"""
import asyncio
import base64
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

import paramiko  # noqa: E402

from services.terminal_service import CWD_HOOK, TerminalConnection  # noqa: E402
from services.terminal_shell_fetch import decode_payload  # noqa: E402

HOST = os.environ.get("MOCKSU_HOST", "127.0.0.1")
PORT = int(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("MOCKSU_PORT", "2222"))
USER = os.environ.get("MOCKSU_USER", "fileuser")
PASSWORD = os.environ.get("MOCKSU_PASS", "filepass")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name if cond else "%s -> %s" % (name, detail))
    print(("  PASS: " if cond else "  FAIL: ") + name + ("" if cond else " -> " + str(detail)))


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
    await asyncio.sleep(1.2)

    check("切换前 shell_switched=False", conn.shell_switched is False)

    # SFTP 视角：登录用户看不到 /root
    sftp = transport.open_sftp_client()
    try:
        sftp.stat("/root/.bashrc")
        sftp_ok = True
    except Exception as e:  # noqa: BLE001
        sftp_ok = False
        print("    SFTP stat /root/.bashrc ->", type(e).__name__, e)
    finally:
        sftp.close()
    check("SFTP 看不到 /root/.bashrc（复现）", not sftp_ok)

    await conn.send_input(b"sudo -i\r")
    await asyncio.sleep(3.0)
    check("sudo -i 后 shell_switched=True", conn.shell_switched is True)

    res = await conn.pty_fetch(".bashrc")
    check("C2 PTY 读到 /root/.bashrc", bool(res.get("readable")) and res.get("size", 0) > 0,
          {k: res.get(k) for k in ("readable", "size")})
    if res.get("readable"):
        data, truncated = decode_payload(res)
        text = data.decode("utf-8", "replace")
        check("内容像 bashrc", "bashrc" in text or "PATH" in text, text[:60])
        check("未截断", not truncated)

    # 容器内场景等价：当前 shell 的命名空间才是用户看到的世界
    await conn.send_input(b"cd /opt/rootfiles\r")
    await asyncio.sleep(1.0)
    res2 = await conn.pty_fetch("svc_mod_40.sh")
    check("C2 读到当前目录的相对路径文件", bool(res2.get("readable")),
          {k: res2.get(k) for k in ("readable", "size")})
    if res2.get("readable"):
        data, _ = decode_payload(res2)
        print("    svc_mod_40.sh =", base64.b64encode(data).decode("ascii")[:40])

    conn.closed = True
    chan.close()
    transport.close()

    print("\n%d passed, %d failed, %d total"
          % (len(PASSED), len(FAILED), len(PASSED) + len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
