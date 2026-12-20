# -*- coding: utf-8 -*-
"""test_terminal_files：终端远程文件（SFTP 查看/编辑/大文件）回归测试。

对已启动的服务（默认 127.0.0.1:5000）跑断言。
本地起 paramiko 回环 SSH 服务（密码认证 + echo shell + exec 模拟
wc/tail/grep + 真实文件系统 SFTP 子系统，root=临时目录）：

  1. 会话建立 → ready.conn_id；OSC 7 钩子注入后 shell 仍可正常回显
  2. /file/open 类型分流：text / image(PNG) / archive(ZIP) / binary(NUL) /
     目录 400 / 不存在 404；编码嗅探（UTF-8 / GBK / BOM）
  3. /file/read + /file/write 往返：修改保存回读一致；BOM 保留；GBK 按
     原编码写回；mtime 冲突 → 409
  4. /file/meta 总行数（exec wc）；/file/lines 行区间（含末尾无换行行、
     CRLF 剥离、越界空、按需扩展扫描）；/file/search（exec grep 语义）；
     /file/tail 末尾 N 行；/file/download 字节一致
  5. /file/stat 批量探测（hover 链接数据源）
  6. 权限与归属：无 token 401；伪造 conn_id 404

用法：python tests/test_terminal_files.py [port]
依赖：paramiko / websockets（后端 requirements 已含）。
"""
import asyncio
import base64
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import paramiko  # noqa: E402
import websockets  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "5000"
BASE = "http://127.0.0.1:%s/mock/mock_server/api" % PORT
WS_URL = "ws://127.0.0.1:%s/mock/mock_server/api/terminal/ws" % PORT
ORIGIN = "http://127.0.0.1:%s" % PORT
PASSED, FAILED = [], []

SSH_USER, SSH_PASS = "fileuser", "filepass"


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


def req(method, path, token=None, body=None, raw=False):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            payload = resp.read()
            if raw:
                return resp.status, payload
            return resp.status, json.loads(payload.decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def login(username, password):
    st, d = req("POST", "/auth/login", body={"username": username, "password": password})
    return d.get("access_token"), st, d


# ══════════════════════════════════════════════════════════════════
# 回环 SSH 服务：shell（echo）+ exec（wc/tail/grep 模拟）+ SFTP 子系统
# ══════════════════════════════════════════════════════════════════
from paramiko import SFTPAttributes, SFTPHandle, SFTPServer  # noqa: E402
from paramiko.sftp import (  # noqa: E402
    SFTP_FAILURE, SFTP_NO_SUCH_FILE, SFTP_OK,
)
from paramiko.sftp_si import SFTPServerInterface  # noqa: E402


class _FileHandle(SFTPHandle):
    """文件句柄：SFTP 读写都带显式 offset，seek 后读写即可。"""

    def __init__(self, fobj):
        super().__init__()
        self.fobj = fobj

    def read(self, offset, length):
        try:
            self.fobj.seek(offset)
            return self.fobj.read(length)
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)

    def write(self, offset, data):
        try:
            self.fobj.seek(offset)
            self.fobj.write(data)
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)
        return SFTP_OK

    def close(self):
        try:
            self.fobj.close()
        except Exception:
            pass
        return super().close()


class _RootedSFTP(SFTPServerInterface):
    """文件系统版 SFTP 接口（paramiko 默认全 OP_UNSUPPORTED）：
    client 的 /x/y → root/x/y（临时目录为根，拒绝 .. 逃逸）。

    _HIDDEN 前缀模拟「SFTP 命名空间看不到、shell 能看到」的路径：
      /container/  容器内路径（C2 应读到）
      /exec-only/  仅 exec 通道可见（C1 应读到）
    """

    _HIDDEN = ("/container/", "/exec-only/")

    def __init__(self, server, root=""):
        super().__init__(server)
        self.root = os.path.abspath(root)

    def _is_hidden(self, path):
        p = str(path).replace("\\", "/")
        return any(p.startswith(h) for h in self._HIDDEN)

    def _real(self, path):
        p = str(path).replace("\\", "/")
        clean = []
        for part in p.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if clean:
                    clean.pop()
                continue
            clean.append(part)
        return os.path.join(self.root, *clean) if clean else self.root

    def canonicalize(self, path):
        real = self._real(path)
        rel = os.path.relpath(real, self.root).replace("\\", "/")
        return "/" if rel == "." else "/" + rel

    def open(self, path, flags, attr):
        if self._is_hidden(path):
            return SFTP_NO_SUCH_FILE
        real = self._real(path)
        try:
            if flags & (os.O_WRONLY | os.O_RDWR):
                fobj = os.fdopen(os.open(real, flags, 0o666), "r+b")
            else:
                fobj = os.fdopen(os.open(real, flags, 0o666), "rb")
            return _FileHandle(fobj)
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)

    def stat(self, path):
        if self._is_hidden(path):
            return SFTP_NO_SUCH_FILE
        try:
            return SFTPAttributes.from_stat(os.stat(self._real(path)))
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)

    def lstat(self, path):
        if self._is_hidden(path):
            return SFTP_NO_SUCH_FILE
        try:
            return SFTPAttributes.from_stat(os.lstat(self._real(path)))
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)

    def remove(self, path):
        try:
            os.remove(self._real(path))
            return SFTP_OK
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)

    def rename(self, oldpath, newpath):
        src, dst = self._real(oldpath), self._real(newpath)
        if not os.path.exists(src):
            return SFTP_NO_SUCH_FILE
        if os.path.exists(dst):
            return SFTP_FAILURE  # 与 POSIX rename 不覆盖语义一致
        try:
            os.rename(src, dst)
            return SFTP_OK
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)

    def list_folder(self, path):
        try:
            names = os.listdir(self._real(path))
            out = []
            for n in names:
                st = os.stat(os.path.join(self._real(path), n))
                out.append(SFTPAttributes.from_stat(st, filename=n))
            return out
        except IOError as e:
            return SFTPServer.convert_errno(e.errno)


class _Srv(paramiko.ServerInterface):
    def __init__(self, root):
        self.root = root

    def check_auth_password(self, username, password):
        if username == SSH_USER and password == SSH_PASS:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_pty_request(self, channel, term, width, height,
                                  pixelwidth, pixelheight, modes):
        return True

    def check_channel_shell_request(self, channel):
        threading.Thread(target=self._echo_loop, args=(channel,),
                         daemon=True).start()
        return True

    def _echo_loop(self, chan):
        try:
            chan.settimeout(0.5)
            chan.sendall(b"loopback-file-ssh ready\r\n")
            buf = b""
            while True:
                try:
                    data = chan.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                buf += data
                while True:
                    idx = -1
                    for i, byte in enumerate(buf):
                        if byte in (10, 13):
                            idx = i
                            break
                    if idx < 0:
                        break
                    line, buf = buf[:idx], buf[idx + 1:]
                    if line:
                        self._handle_line(chan, line)
        except Exception:
            pass

    def _handle_line(self, chan, line):
        """真实 shell 的输入回显；取文件命令额外模拟标记应答（方案 C）。"""
        if b"__MOCKF;" in line:
            # 键入行原样回显（bash 形态），随后输出标记 + base64 载荷
            chan.sendall(line.replace(b"\x15", b"") + b"\r\n")
            self._sim_fetch(chan, line)
            return
        chan.sendall(b"echo:" + line + b"\r\n")

    def _sim_fetch(self, chan, line):
        text = line.decode("utf-8", "replace")
        m = re.search(r"__MOCKF;([0-9a-f]{8});(\d+);", text)
        if not m:
            return
        sess, seq = m.group(1), m.group(2)
        m2 = re.search(r"base64 < ('.*?'|\S+)", text)
        token = m2.group(1) if m2 else ""
        if token.startswith("'") and token.endswith("'"):
            token = token[1:-1].replace("'\"'\"'", "'")
        real = os.path.join(self.root, *token.lstrip("/").split("/"))
        try:
            with open(real, "rb") as f:
                data = f.read()
            readable, size = 1, len(data)
        except Exception:
            data, readable, size = b"", 0, -1
        chan.sendall(b"\x1b]__MOCKF;" + sess.encode() + b";" + seq.encode() +
                     b";" + str(size).encode() + b";" +
                     str(readable).encode() + b"\x07")
        chan.sendall(base64.b64encode(data))
        chan.sendall(b"\x1b]__MOCKFE;" + sess.encode() + b";" +
                     seq.encode() + b"\x07")
        chan.sendall(b"\r\n$ ")

    def check_channel_subsystem_request(self, channel, name):
        if name == "sftp":
            sftp = paramiko.SFTPServer(channel, name, self, _RootedSFTP,
                                       root=self.root)
            sftp.start()
            return True
        return False

    def check_channel_exec_request(self, channel, command):
        threading.Thread(target=self._exec, args=(channel, command),
                         daemon=True).start()
        return True

    # ── exec 模拟（后端只跑 wc / tail / grep / base64）─────────────
    def _exec(self, chan, command):
        try:
            cmd = command.decode("utf-8", "replace") \
                if isinstance(command, bytes) else command
            if "/container/" in cmd:
                # 模拟登录用户在宿主命名空间看不到容器内路径
                chan.send_exit_status(9)
            else:
                chan.sendall(_sim_exec(self.root, cmd))
                chan.send_exit_status(0)
        except Exception:
            try:
                chan.send_exit_status(1)
            except Exception:
                pass
        finally:
            # 等客户端读完并关闭（不能抢在 exec SUCCESS 响应前关闭通道，
            # 否则客户端 _wait_for_event 会收到 Channel closed）
            import time as _t
            t0 = _t.time()
            while chan.active and _t.time() - t0 < 10:
                _t.sleep(0.05)
            try:
                chan.close()
            except Exception:
                pass


def _sim_exec(root, command):
    """极简 POSIX 命令模拟：wc -l / tail -n / grep（覆盖后端调用形态）。"""
    if isinstance(command, bytes):
        command = command.decode("utf-8", "replace")
    try:
        tokens = _shlex_split(command)
    except Exception:
        return b""
    if not tokens:
        return b""
    def rp(p):  # /x/y → root/x/y
        return os.path.join(root, *p.lstrip("/").split("/")) if p else root

    # 方案 C1 exec 取文件：base64 < path
    if "base64" in tokens:
        k = tokens.index("base64")
        if k + 2 < len(tokens) and tokens[k + 1] == "<":
            with open(rp(tokens[k + 2]), "rb") as f:
                return base64.b64encode(f.read())

    if tokens[0] == "wc" and len(tokens) >= 3 and tokens[1] == "-l":
        # 形态：wc -l < '/path'
        path = tokens[-1]
        with open(rp(path), "rb") as f:
            data = f.read()
        return (str(data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0))
                + "\n").encode()

    if tokens[0] == "tail":
        n = 10
        if "-n" in tokens:
            n = int(tokens[tokens.index("-n") + 1])
        path = tokens[-1]
        with open(rp(path), "rb") as f:
            data = f.read()
        lines = data.split(b"\n")
        if lines and lines[-1] == b"":
            lines.pop()
        keep = lines[-n:]
        out = b"\n".join(keep)
        if out:
            out += b"\n" if data.endswith(b"\n") else b""
        return out

    if tokens[0] == "grep":
        flags = set()
        max_hits = None
        i = 1
        while i < len(tokens) and tokens[i] != "--":
            t = tokens[i]
            if t in ("-n", "-a", "-F", "-E", "-i"):
                flags.add(t)
            elif t == "-m":
                i += 1
                max_hits = int(tokens[i])
            i += 1
        i += 1  # 跳过 --
        pattern = tokens[i]
        path = tokens[i + 1]
        with open(rp(path), "rb") as f:
            data = f.read()
        out = []
        for idx, line in enumerate(data.split(b"\n"), start=1):
            hay = line.lower() if "-i" in flags else line
            needle = pattern.lower() if "-i" in flags else pattern
            found = (needle.encode() if isinstance(needle, str) else needle) in hay \
                if "-F" in flags else _regex_search(pattern, line, "-i" in flags)
            if found:
                out.append(str(idx).encode() + b":" + line)
                if max_hits and len(out) >= max_hits:
                    break
        return b"\n".join(out) + (b"\n" if out else b"")
    return b""


def _shlex_split(s):
    import shlex
    return _strip_redirect(shlex.split(s))


def _strip_redirect(tokens):
    """丢掉 2> / > / >> 重定向（含目标，形如 '2>/dev/null' 或 '2>' + 目标）；
    保留 wc 用到的 '<'。"""
    import re
    out = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if re.match(r"^\d*[<>]", t) and t != "<":
            i += 1
            if i < len(tokens) and not re.match(r"^\d*[<>]", tokens[i]):
                i += 1  # 跳过重定向目标
            continue
        out.append(t)
        i += 1
    return out


def _regex_search(pattern, line, ignore_case):
    import re
    flags = re.IGNORECASE if ignore_case else 0
    return re.search(pattern, line.decode("utf-8", "replace"), flags) is not None


class LoopbackSSH:
    """随机端口起一个回环 SSH 服务（shell + exec + SFTP，root=临时目录）。"""

    def __init__(self, root, port=0):
        self.root = root
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", port))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.host_key = paramiko.RSAKey.generate(2048)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def _accept_loop(self):
        self.sock.settimeout(0.5)
        while not self.stop.is_set():
            try:
                client, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client):
        transport = None
        try:
            transport = paramiko.Transport(client)
            transport.add_server_key(self.host_key)
            transport.start_server(server=_Srv(self.root))
            # 多通道：shell / exec / sftp 各自的回调线程负责服务，
            # accept 只完成通道打开握手（shell 的回显在 shell_request 回调里起）
            while not self.stop.is_set() and transport.is_active():
                try:
                    chan = transport.accept(2)
                except Exception:
                    break
                if chan is None:
                    continue
        except Exception:
            pass
        finally:
            try:
                if transport:
                    transport.close()
            except Exception:
                pass

    def close(self):
        self.stop.set()
        try:
            self.sock.close()
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════
# WS 辅助
# ══════════════════════════════════════════════════════════════════
async def ws_recv_json(ws, timeout=15):
    while True:
        msg = await asyncio.wait_for(ws.recv(), timeout=timeout)
        if isinstance(msg, str):
            return json.loads(msg)


async def open_terminal(token, session_id, encoding=None):
    """hostkey TOFU → ready → 返回 (ws, ready消息)。encoding = 会话字符集。"""
    ws = await websockets.connect(WS_URL, origin=ORIGIN)
    payload = {
        "type": "auth", "token": token, "session_id": session_id,
        "cols": 100, "rows": 30,
    }
    if encoding:
        payload["encoding"] = encoding
    await ws.send(json.dumps(payload))
    msg = await ws_recv_json(ws)
    if msg.get("type") == "hostkey":
        await ws.send(json.dumps({"type": "hostkey_confirm", "trust": True}))
        msg = await ws_recv_json(ws)
    return ws, msg


async def drain_until(ws, marker, timeout=10):
    import functools
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    buf = b""
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.recv(), timeout=2)
        except asyncio.TimeoutError:
            continue
        if isinstance(msg, bytes):
            buf += msg
            if marker in buf:
                return True
    return False


async def collect_frames(ws, timeout=2.0):
    """收集一段时间内的 WS 帧：文本控制帧 → list，二进制 → 拼接字节流。"""
    frames, blob = [], b""
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            msg = await asyncio.wait_for(ws.recv(), timeout=0.3)
        except asyncio.TimeoutError:
            continue
        if isinstance(msg, bytes):
            blob += msg
        else:
            try:
                frames.append(json.loads(msg))
            except Exception:  # noqa: BLE001
                pass
    return frames, blob


# ══════════════════════════════════════════════════════════════════
def make_fixtures(root):
    """临时目录里造测试文件。"""
    with open(os.path.join(root, "hello.txt"), "w", encoding="utf-8") as f:
        f.write("hello mock server\n第二行中文\n")
    with open(os.path.join(root, "conf.ini"), "w", encoding="gbk") as f:
        f.write("[section]\n键=中文值\nport=5000\n")
    with open(os.path.join(root, "bom.txt"), "wb") as f:
        f.write(b"\xef\xbb\xbf" + "带 BOM 的内容\n".encode("utf-8"))
    lines = []
    for i in range(1, 5001):
        if 4990 <= i <= 5000:
            lines.append("win-line %d\r\n" % i)  # 末尾 11 行 CRLF
        else:
            lines.append("log line %d needle-%d\n" % (i, i % 97))
    with open(os.path.join(root, "big.log"), "w", encoding="utf-8", newline="") as f:
        f.writelines(lines)
    with open(os.path.join(root, "data.zip"), "wb") as f:
        f.write(b"PK\x03\x04" + b"\x00" * 64)
    with open(os.path.join(root, "logo.png"), "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    with open(os.path.join(root, "crash.bin"), "wb") as f:
        f.write(b"binary\x00data\x01\x02")
    # 方案 C 夹具：SFTP 命名空间看不到、shell 可见的两类路径
    os.makedirs(os.path.join(root, "container"), exist_ok=True)
    with open(os.path.join(root, "container", "secret.txt"), "w",
              encoding="utf-8") as f:
        f.write("容器内文件内容\nsecond line\n")
    os.makedirs(os.path.join(root, "exec-only"), exist_ok=True)
    with open(os.path.join(root, "exec-only", "via-exec.txt"), "w",
              encoding="utf-8") as f:
        f.write("exec 通道可见的内容\n")
    os.mkdir(os.path.join(root, "subdir"))
    # 删除测试残留的中间文件（写回走「临时文件 + rename」，可重复跑）
    for stale in ("hello.txt.bak", "hello.txt.mocktmp-x", "hello.txt.mockold-x"):
        p = os.path.join(root, stale)
        if os.path.exists(p):
            os.remove(p)


def main():
    admin_token, st, d = login("admin", "admin123")
    if not admin_token:
        print("FATAL: admin login failed:", st, d)
        return 1

    # ── 0. admin 自授 terminal:use（可重复跑，保留其它直接权限）──────
    st, users = req("GET", "/users?size=200", token=admin_token)
    items = users if isinstance(users, list) else users.get("items", [])
    admin_row = next((u for u in items if u.get("username") == "admin"), None)
    if not admin_row:
        print("FATAL: admin not found")
        return 1
    direct = list(admin_row.get("direct_permissions") or [])
    if "terminal:use" not in direct:
        direct.append("terminal:use")
        st, d = req("PUT", "/users/%s" % admin_row["id"], token=admin_token,
                    body={"direct_permissions": direct})
        check("grant terminal:use to admin", st == 200, "got %s %s" % (st, d))
        admin_token, st, d = login("admin", "admin123")

    # ── 1. 回环 SSH + 测试文件 + 会话 ─────────────────────────────
    root = tempfile.mkdtemp(prefix="mock_term_files_")
    make_fixtures(root)
    sshd = LoopbackSSH(root)
    try:
        st, sess = req("POST", "/terminal/sessions", token=admin_token, body={
            "name": "files-test", "host": "127.0.0.1", "port": sshd.port,
            "username": SSH_USER, "auth_type": "password", "secret": SSH_PASS,
        })
        check("create session", st == 200, "got %s %s" % (st, sess))
        sid = sess["id"]

        async def scenario():
            ws, ready = await open_terminal(admin_token, sid)
            try:
                check("ws ready with conn_id",
                      ready.get("type") == "ready" and bool(ready.get("conn_id")),
                      str(ready))
                conn_id = ready["conn_id"]
                # OSC 7 钩子注入后 shell 仍正常回显
                await drain_until(ws, b"echo:", timeout=8)  # 排掉钩子回显
                await ws.send(b"ping-after-hook\r")
                echoed = await drain_until(ws, b"echo:ping-after-hook", timeout=10)
                check("shell works after CWD hook injection", echoed)

                # ── 2. open 类型分流 ─────────────────────────────
                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/hello.txt"})
                check("open text: kind/editable/encoding",
                      st == 200 and meta.get("kind") == "text"
                      and meta.get("editable") is True
                      and meta.get("encoding") == "utf-8", str(meta))
                hello_mtime = meta.get("mtime")

                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/missing.txt"})
                check("open missing -> 404", st == 404, "got %s %s" % (st, meta))

                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/subdir"})
                check("open dir -> 400", st == 400, "got %s %s" % (st, meta))

                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/data.zip"})
                check("open zip -> archive", st == 200 and meta.get("kind") == "archive", str(meta))
                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/logo.png"})
                check("open png -> image", st == 200 and meta.get("kind") == "image", str(meta))
                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/crash.bin"})
                check("open NUL bin -> binary", st == 200 and meta.get("kind") == "binary", str(meta))

                # ── 2b. 方案 C：SFTP 打不开 → shell 通道兜底 ──────
                # /exec-only/：SFTP 不可见、exec 通道可读 → C1 命中
                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id,
                                     "path": "/exec-only/via-exec.txt"})
                check("shell fallback C1: via=exec + readonly",
                      st == 200 and meta.get("via") == "shell"
                      and meta.get("shell_channel") == "exec"
                      and meta.get("editable") is False
                      and meta.get("readonly") is True, str(meta)[:160])
                check("shell fallback C1: content",
                      "exec 通道可见的内容" in (meta.get("content") or ""),
                      str(meta.get("content"))[:60])

                # /container/：SFTP 与 exec 都看不到，当前 shell 可见 → C2 命中
                frames, _blob0 = await collect_frames(ws, 0.2)
                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id,
                                     "path": "/container/secret.txt"})
                check("shell fallback C2: via=pty + readonly",
                      st == 200 and meta.get("via") == "shell"
                      and meta.get("shell_channel") == "pty"
                      and meta.get("readonly") is True, str(meta)[:160])
                check("shell fallback C2: content",
                      "容器内文件内容" in (meta.get("content") or ""),
                      str(meta.get("content"))[:60])
                # 控制帧带注入命令原文（前端据此剥回显）；载荷不上 WS
                frames, blob = await collect_frames(ws, 2.0)
                cmds = [f.get("cmd") for f in frames
                        if f.get("type") == "shell_fetch"]
                check("shell fetch: control frame carries cmd",
                      bool(cmds) and "__MOCKF;" in (cmds[0] or ""),
                      str(cmds)[:120])
                b64mark = base64.b64encode("容器内文件内容".encode("utf-8"))[:12]
                check("shell fetch: payload stripped from WS",
                      b64mark not in blob, repr(blob[:120]))
                # 容器内文件可重复打开（每次新序号，扫描器复位）
                st, meta2 = req("POST", "/terminal/file/open", token=admin_token,
                                body={"conn_id": conn_id,
                                      "path": "/container/secret.txt"})
                check("shell fallback: repeatable",
                      st == 200 and meta2.get("shell_channel") == "pty",
                      str(meta2)[:120])
                # 不存在文件仍报 404（shell 通道不掩盖错误）
                st, meta3 = req("POST", "/terminal/file/open", token=admin_token,
                                body={"conn_id": conn_id,
                                      "path": "/container/nope.txt"})
                check("shell fallback: missing stays 404", st == 404,
                      "got %s %s" % (st, meta3))

                # ── 3. 编码嗅探 + 读 + 写 ─────────────────────────
                st, meta = req("POST", "/terminal/file/open", token=admin_token,
                               body={"conn_id": conn_id, "path": "/conf.ini"})
                st, rd = req("POST", "/terminal/file/read", token=admin_token,
                             body={"conn_id": conn_id, "path": "/conf.ini"})
                check("read gbk: encoding + content",
                      st == 200 and rd.get("encoding") in ("gbk", "gb18030")
                      and "中文值" in rd.get("content", ""), str(rd))
                gbk_enc = rd.get("encoding")

                st, rd = req("POST", "/terminal/file/read", token=admin_token,
                             body={"conn_id": conn_id, "path": "/bom.txt"})
                check("read BOM file: has_bom + stripped",
                      st == 200 and rd.get("has_bom") is True
                      and rd.get("content", "").startswith("带 BOM"), str(rd))

                new_content = "hello mock server\n修改后的第二行\n"
                st, wr = req("POST", "/terminal/file/write", token=admin_token, body={
                    "conn_id": conn_id, "path": "/hello.txt",
                    "content": new_content, "encoding": "utf-8",
                    "has_bom": False, "expect_mtime": hello_mtime,
                })
                check("write utf-8 -> ok", st == 200 and wr.get("ok") is True, str(wr))
                with open(os.path.join(root, "hello.txt"), "rb") as f:
                    disk = f.read()
                check("write lands on disk", disk.decode("utf-8") == new_content, repr(disk[:60]))

                # mtime 冲突（旧 mtime 重放）。SFTP stat 的 mtime 是秒级精度：
                # 上一步写回若与本次检查落在同一秒，磁盘 mtime 不会变化，
                # 重放会得到 200——主动把磁盘文件 mtime 推到未来，让冲突
                # 条件稳定成立（此前连跑偶发挂、单跑过，纯时间运气）。
                os.utime(os.path.join(root, "hello.txt"),
                         (hello_mtime + 10, hello_mtime + 10))
                st, wr = req("POST", "/terminal/file/write", token=admin_token, body={
                    "conn_id": conn_id, "path": "/hello.txt",
                    "content": "stale", "encoding": "utf-8",
                    "has_bom": False, "expect_mtime": hello_mtime,
                })
                check("stale mtime -> 409", st == 409, "got %s %s" % (st, wr))

                # BOM 写回保留
                st, rd = req("POST", "/terminal/file/read", token=admin_token,
                             body={"conn_id": conn_id, "path": "/bom.txt"})
                st, wr = req("POST", "/terminal/file/write", token=admin_token, body={
                    "conn_id": conn_id, "path": "/bom.txt",
                    "content": rd["content"].replace("内容", "改过内容"),
                    "encoding": rd["encoding"], "has_bom": True,
                    "expect_mtime": rd["mtime"],
                })
                with open(os.path.join(root, "bom.txt"), "rb") as f:
                    check("BOM preserved on write", f.read(3) == b"\xef\xbb\xbf")

                # GBK 按原编码写回
                st, rd = req("POST", "/terminal/file/read", token=admin_token,
                             body={"conn_id": conn_id, "path": "/conf.ini"})
                st, wr = req("POST", "/terminal/file/write", token=admin_token, body={
                    "conn_id": conn_id, "path": "/conf.ini",
                    "content": rd["content"] + "extra=1\n",
                    "encoding": gbk_enc, "has_bom": False,
                    "expect_mtime": rd["mtime"],
                })
                with open(os.path.join(root, "conf.ini"), "rb") as f:
                    gbk_disk = f.read()
                try:
                    gbk_disk.decode("utf-8")
                    still_gbk = False
                except UnicodeDecodeError:
                    still_gbk = "中文值".encode("gbk") in gbk_disk
                check("GBK encoded round-trip", still_gbk)

                # 不再生成备份文件，目录里也不留临时文件
                check("no .bak backup created",
                      not os.path.exists(os.path.join(root, "hello.txt.bak")))
                leftovers = [n for n in os.listdir(root)
                             if n.startswith("hello.txt.mock")]
                check("no temp files left", not leftovers, leftovers)

                # ── 4. 大文件：meta / lines / search / tail / download ──
                st, meta = req("POST", "/terminal/file/meta", token=admin_token,
                               body={"conn_id": conn_id, "path": "/big.log"})
                check("meta total_lines == 5000",
                      st == 200 and meta.get("total_lines") == 5000, str(meta))
                big_size = meta.get("size")

                st, res = req("POST", "/terminal/file/lines", token=admin_token, body={
                    "conn_id": conn_id, "path": "/big.log",
                    "start_line": 1, "count": 10})
                check("lines 1..10",
                      st == 200 and [l["n"] for l in res["lines"]] == list(range(1, 11))
                      and res["lines"][0]["t"].startswith("log line 1 "), str(res)[:200])

                st, res = req("POST", "/terminal/file/lines", token=admin_token, body={
                    "conn_id": conn_id, "path": "/big.log",
                    "start_line": 4995, "count": 100})
                ns = [l["n"] for l in res["lines"]]
                check("lines tail incl. CRLF strip + eof + total",
                      st == 200 and ns == list(range(4995, 5001))
                      and res["eof"] is True and res["total_lines"] == 5000
                      and res["lines"][-1]["t"] == "win-line 5000"
                      and "\r" not in res["lines"][-2]["t"], str(res)[:300])

                st, res = req("POST", "/terminal/file/lines", token=admin_token, body={
                    "conn_id": conn_id, "path": "/big.log",
                    "start_line": 9000, "count": 10})
                check("lines beyond eof -> empty",
                      st == 200 and res["lines"] == [] and res["total_lines"] == 5000, str(res)[:200])

                # 二分点扫描（跳跃行号触发扩展扫描）
                st, res = req("POST", "/terminal/file/lines", token=admin_token, body={
                    "conn_id": conn_id, "path": "/big.log",
                    "start_line": 2500, "count": 3})
                check("lines jump to 2500",
                      st == 200 and [l["n"] for l in res["lines"]] == [2500, 2501, 2502]
                      and res["lines"][0]["t"].startswith("log line 2500 "), str(res)[:200])

                st, res = req("POST", "/terminal/file/search", token=admin_token, body={
                    "conn_id": conn_id, "path": "/big.log", "query": "needle-42"})
                expected = [i for i in range(1, 5001) if i % 97 == 42]
                check("search fixed-string hits",
                      st == 200 and [h["line"] for h in res["hits"]] == expected,
                      "got %s want %s" % (res.get("hits") and [h['line'] for h in res['hits']], expected))

                st, res = req("POST", "/terminal/file/tail", token=admin_token, body={
                    "conn_id": conn_id, "path": "/big.log", "lines": 5})
                check("tail 5 lines with start_line",
                      st == 200 and [l["n"] for l in res["lines"]] == [4996, 4997, 4998, 4999, 5000]
                      and res["start_line"] == 4996 and res["total_lines"] == 5000, str(res)[:300])

                st, payload = req("POST", "/terminal/file/download", token=admin_token,
                                  body={"conn_id": conn_id, "path": "/big.log"}, raw=True)
                with open(os.path.join(root, "big.log"), "rb") as f:
                    want = f.read()
                check("download bytes identical", st == 200 and payload == want,
                      "got %s bytes want %s" % (len(payload) if payload else 0, len(want)))

                # ── 5. stat 批量（hover 数据源）──────────────────
                st, res = req("POST", "/terminal/file/stat", token=admin_token, body={
                    "conn_id": conn_id, "cwd": "", "paths": ["/hello.txt", "/nope.txt", "relative.txt"]})
                items = {i["raw"]: i for i in res.get("items", [])}
                check("stat batch: exists/missing",
                      st == 200 and items.get("/hello.txt", {}).get("exists") is True
                      and items.get("/nope.txt", {}).get("exists") is False
                      and items.get("relative.txt", {}).get("exists") is False, str(res)[:300])
                # 未切换过 shell 的会话：不启用「乐观链接」（shell_fallback=False）
                check("stat: no shell_fallback before shell switch",
                      res.get("shell_fallback") is False,
                      str(res.get("shell_fallback")))

                # ── 6. 权限与归属 ────────────────────────────────
                st, _ = req("POST", "/terminal/file/open", body={"conn_id": conn_id, "path": "/hello.txt"})
                check("no token -> 401", st == 401, "got %s" % st)
                st, _ = req("POST", "/terminal/file/open", token=admin_token,
                            body={"conn_id": "deadbeef", "path": "/hello.txt"})
                check("fake conn_id -> 404", st == 404, "got %s" % st)

                # ── 7. 文件预览总开关（系统设置）─────────────────
                st, _d = req("PUT", "/settings", token=admin_token,
                             body={"terminal_file_preview_enabled": False})
                check("settings: disable file preview", st == 200,
                      "got %s %s" % (st, _d))
                st, _d = req("POST", "/terminal/file/open", token=admin_token,
                             body={"conn_id": conn_id, "path": "/hello.txt"})
                check("preview off -> open 403", st == 403, "got %s %s" % (st, _d))
                st, _d = req("POST", "/terminal/file/stat", token=admin_token,
                             body={"conn_id": conn_id, "cwd": "",
                                   "paths": ["/hello.txt"]})
                check("preview off -> stat 403", st == 403, "got %s" % st)
                st, _d = req("PUT", "/settings", token=admin_token,
                             body={"terminal_file_preview_enabled": True})
                check("settings: re-enable file preview", st == 200,
                      "got %s" % st)
                st, _d = req("POST", "/terminal/file/open", token=admin_token,
                             body={"conn_id": conn_id, "path": "/hello.txt"})
                check("preview on -> open 200", st == 200, "got %s %s" % (st, _d))

                # ── 8. 字符集强制重解码（弹窗切换）───────────────
                st, rd = req("POST", "/terminal/file/read", token=admin_token,
                             body={"conn_id": conn_id, "path": "/conf.ini",
                                   "encoding": "utf-8"})
                check("forced utf-8 on gbk file -> lossy",
                      st == 200 and rd.get("lossy") is True
                      and "中文值" not in rd.get("content", ""), str(rd)[:200])
                st, rd = req("POST", "/terminal/file/read", token=admin_token,
                             body={"conn_id": conn_id, "path": "/conf.ini",
                                   "encoding": "gbk"})
                check("forced gbk -> clean decode",
                      st == 200 and rd.get("lossy") is False
                      and "中文值" in rd.get("content", ""), str(rd)[:200])
                st, res = req("POST", "/terminal/file/lines", token=admin_token, body={
                    "conn_id": conn_id, "path": "/conf.ini",
                    "start_line": 1, "count": 10, "encoding": "gbk"})
                check("lines with gbk decode override",
                      st == 200 and any("中文值" in l["t"] for l in res["lines"]),
                      str(res)[:200])

                # ── 9. 默认解码字符集 = 当前会话字符集 ───────────
                ws2, ready2 = await open_terminal(admin_token, sid, encoding="gbk")
                try:
                    check("ws ready with gbk session",
                          ready2.get("type") == "ready" and bool(ready2.get("conn_id")),
                          str(ready2))
                    conn2 = ready2["conn_id"]
                    st, meta2 = req("POST", "/terminal/file/open", token=admin_token,
                                    body={"conn_id": conn2, "path": "/conf.ini"})
                    check("open default = session charset (gbk)",
                          st == 200 and meta2.get("encoding") == "gbk"
                          and meta2.get("session_encoding") == "gbk",
                          str(meta2)[:200])
                    st, meta3 = req("POST", "/terminal/file/open", token=admin_token,
                                    body={"conn_id": conn_id, "path": "/conf.ini"})
                    check("utf-8 session + gbk file -> sniff gb18030",
                          st == 200 and meta3.get("encoding") == "gb18030",
                          str(meta3)[:200])
                finally:
                    try:
                        await ws2.close()
                    except Exception:
                        pass

                # write 后 lines 索引按 mtime 失效（写 hello.txt 不影响 big.log，跳过）
            finally:
                try:
                    await ws.close()
                except Exception:
                    pass

        asyncio.run(scenario())

        # 清理会话
        st, _ = req("DELETE", "/terminal/sessions/%s" % sid, token=admin_token)
        check("cleanup session", st == 200, "got %s" % st)
    finally:
        sshd.close()
        shutil.rmtree(root, ignore_errors=True)

    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
