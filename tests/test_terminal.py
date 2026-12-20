# -*- coding: utf-8 -*-
"""test_terminal：Web 终端（仿 Xshell）回归测试。

覆盖：
  1. 会话 CRUD + 凭据不出接口 + 按用户隔离
  2. terminal:use 权限矩阵（无权限用户 REST 403 / WS forbidden）
  3. 终端权限严格化：admin 默认也无 terminal:use（REST 403 / WS forbidden），
     须在用户管理显式自授后方可使用；超管其它权限不受影响
  4. 仅 admin 可授予权限/角色：非超管即使持 user:update 也 403（含自授）
  5. 会话分享：owner 分享 → 被分享者可见可连（WS）但不可改删/再分享（404），
     凭据不出接口；share-candidates 标记 has_terminal；取消分享后不可见/不可连
  6. WS 鉴权：无效首帧 / 无效 token / 跨源 Origin 拒绝
  7. SSH 全链路：测试进程内起 paramiko 回环 SSH 服务（密码认证 + echo shell），
     走完整 WS 通道：hostkey TOFU 确认 → ready → 输入/输出 → resize → 二次连接免确认
  8. 审计落库：terminal_audit connect / disconnect
  9. 删除用户清理其会话与分享行（SQLite 外键级联默认关闭）
  10. 会话保持：keepalive 控制帧 ack / 间隔钳制（5~300）/ 关闭 / 非法值 / 不影响 I/O

对已启动的服务（默认 127.0.0.1:5000）跑断言。
用法：python tests/test_terminal.py [port]
依赖：paramiko / websockets（后端 requirements 已含）。
"""
import asyncio
import json
import os
import socket
import sys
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


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  PASS:", name)
    else:
        FAILED.append("%s -> %s" % (name, detail))
        print("  FAIL:", name, "->", detail)


def req(method, path, token=None, body=None):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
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
# 回环 SSH 服务（paramiko server 模式）：密码认证 + echo shell
# ══════════════════════════════════════════════════════════════════
SSH_USER, SSH_PASS = "termuser", "termpass"


class _EchoServer(paramiko.ServerInterface):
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

    def check_channel_shell_request(self, channel):
        return True

    def check_channel_pty_request(self, channel, term, width, height,
                                  pixelwidth, pixelheight, modes):
        return True


class LoopbackSSH:
    """随机端口起一个回环 SSH 服务；echo shell 把输入原样加前缀回显。"""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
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
            transport.start_server(server=_EchoServer())
            chan = transport.accept(15)
            if chan is None:
                return
            chan.settimeout(0.5)
            chan.sendall(b"loopback-ssh ready\r\n")
            while not self.stop.is_set():
                try:
                    data = chan.recv(4096)
                except socket.timeout:
                    continue
                if not data:
                    break
                chan.sendall(b"echo:" + data)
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
# WS 客户端辅助
# ══════════════════════════════════════════════════════════════════
async def ws_recv_json(ws, timeout=15):
    while True:
        msg = await asyncio.wait_for(ws.recv(), timeout=timeout)
        if isinstance(msg, str):
            return json.loads(msg)
        # 二进制输出帧在控制消息等待期间忽略（调用方需要时自行读）


async def ws_connect_auth(token, session_id, cols=80, rows=24, origin=ORIGIN,
                          encoding=None, keepalive=None):
    kwargs = {"origin": origin} if origin else {}
    ws = await websockets.connect(WS_URL, **kwargs)
    auth = {
        "type": "auth", "token": token, "session_id": session_id,
        "cols": cols, "rows": rows,
    }
    if encoding:
        auth["encoding"] = encoding
    if keepalive is not None:
        auth["keepalive"] = keepalive
    await ws.send(json.dumps(auth))
    return ws


async def ws_expect_error(token, session_id, code, origin=ORIGIN):
    try:
        ws = await ws_connect_auth(token, session_id, origin=origin)
    except websockets.exceptions.InvalidStatusCode as e:
        return e.status_code == 4403 and code == "origin"
    except Exception:
        return code == "origin"
    try:
        msg = await ws_recv_json(ws, timeout=10)
        return msg.get("type") == "error" and msg.get("code") == code
    except Exception:
        return False
    finally:
        try:
            await ws.close()
        except Exception:
            pass


async def ws_full_loop(admin_token, session_id):
    """hostkey TOFU → ready → echo 输入输出 → resize → 正常关闭。"""
    results = {}
    ws = await ws_connect_auth(admin_token, session_id)
    try:
        msg = await ws_recv_json(ws)
        results["hostkey_prompt"] = (
            msg.get("type") == "hostkey"
            and str(msg.get("fingerprint", "")).startswith("SHA256:"))
        await ws.send(json.dumps({"type": "hostkey_confirm", "trust": True}))
        msg = await ws_recv_json(ws)
        results["ready"] = msg.get("type") == "ready"
        # 读掉 banner（二进制），再发输入
        await ws.send(b"hello\r")
        got_echo = False
        deadline = asyncio.get_event_loop().time() + 15
        buf = b""
        while asyncio.get_event_loop().time() < deadline:
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                break
            if isinstance(msg, bytes):
                buf += msg
                if b"echo:hello" in buf:
                    got_echo = True
                    break
        results["echo"] = got_echo
        # resize 不应导致断连
        await ws.send(json.dumps({"type": "resize", "cols": 120, "rows": 40}))
        await ws.send(json.dumps({"type": "ping", "t": 123}))
        pong = await ws_recv_json(ws)
        results["pong"] = pong.get("type") == "pong" and pong.get("t") == 123
        await ws.close()
        results["clean_close"] = True
    except Exception as e:
        results["exception"] = str(e)
    finally:
        try:
            await ws.close()
        except Exception:
            pass
    return results


async def ws_second_connect(admin_token, session_id):
    """二次连接：known_hosts 已信任，不应再弹 hostkey。"""
    ws = await ws_connect_auth(admin_token, session_id)
    try:
        msg = await ws_recv_json(ws)
        return msg.get("type") == "ready"
    except Exception:
        return False
    finally:
        try:
            await ws.close()
        except Exception:
            pass


async def ws_sharee_loop(token, session_id):
    """被分享者连接他人会话：known_hosts 已被 owner 信任 → 直接 ready（也可能
    弹 hostkey，兼容处理）→ echo 往返 → 正常关闭。凭据由服务端解密代用，
    被分享者无需知道密码。返回 {ready, echo, clean_close}。"""
    results = {}
    ws = await ws_connect_auth(token, session_id)
    try:
        msg = await ws_recv_json(ws)
        if msg.get("type") == "hostkey":
            await ws.send(json.dumps({"type": "hostkey_confirm", "trust": True}))
            msg = await ws_recv_json(ws)
        results["ready"] = msg.get("type") == "ready"
        await ws.send(b"sharee\r")
        got_echo = False
        deadline = asyncio.get_event_loop().time() + 15
        buf = b""
        while asyncio.get_event_loop().time() < deadline:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                break
            if isinstance(m, bytes):
                buf += m
                if b"echo:sharee" in buf:
                    got_echo = True
                    break
        results["echo"] = got_echo
        await ws.close()
        results["clean_close"] = True
    except Exception as e:
        results["exception"] = str(e)
    finally:
        try:
            await ws.close()
        except Exception:
            pass
    return results


async def ws_encoding_loop(admin_token, session_id):
    """字符集：GBK 会话中文往返转码 → 会话中途切 UTF-8 → 非法值回退。

    浏览器侧恒 UTF-8：GBK 会话中输入「中文」→ 服务端转 GBK 字节进远端 →
    回环 shell 原样回显 GBK 字节 → 服务端增量解码回 UTF-8 给浏览器。"""
    results = {}
    ws = await ws_connect_auth(admin_token, session_id, encoding="gbk")
    try:
        msg = await ws_recv_json(ws)
        if msg.get("type") == "hostkey":
            await ws.send(json.dumps({"type": "hostkey_confirm", "trust": True}))
            msg = await ws_recv_json(ws)
        results["ready_encoding"] = (
            msg.get("type") == "ready" and msg.get("encoding") == "gbk")

        async def echo_roundtrip(text):
            await ws.send(text.encode("utf-8"))
            want = text.encode("utf-8")
            deadline = asyncio.get_event_loop().time() + 10
            buf = b""
            while asyncio.get_event_loop().time() < deadline:
                try:
                    m = await asyncio.wait_for(ws.recv(), timeout=5)
                except asyncio.TimeoutError:
                    break
                if isinstance(m, bytes):
                    buf += m
                    if b"echo:" in buf and want in buf:
                        return True
            return False

        results["gbk_roundtrip"] = await echo_roundtrip("中文测试\r")
        # 会话中途切换字符集：服务端回 ack 确认生效值
        await ws.send(json.dumps({"type": "encoding", "encoding": "utf-8"}))
        ack = await ws_recv_json(ws)
        results["encoding_ack"] = (
            ack.get("type") == "encoding" and ack.get("encoding") == "utf-8")
        results["utf8_roundtrip"] = await echo_roundtrip("中文测试\r")
        # 非法字符集 → 回退 UTF-8（ack 回生效值）
        await ws.send(json.dumps({"type": "encoding", "encoding": "not-a-charset"}))
        ack = await ws_recv_json(ws)
        results["invalid_fallback"] = ack.get("encoding") == "utf-8"
        await ws.close()
        results["clean_close"] = True
    except Exception as e:
        results["exception"] = str(e)
    finally:
        try:
            await ws.close()
        except Exception:
            pass
    return results


async def ws_keepalive_loop(admin_token, session_id):
    """会话保持（SSH keepalive）：auth 带间隔连接 → 中途调整回 ack（钳制）→
    关闭回 0 → 非法值回 0 → 开关不影响输入输出。"""
    results = {}
    ws = await ws_connect_auth(admin_token, session_id, keepalive=30)
    try:
        msg = await ws_recv_json(ws)
        if msg.get("type") == "hostkey":
            await ws.send(json.dumps({"type": "hostkey_confirm", "trust": True}))
            msg = await ws_recv_json(ws)
        results["ready"] = msg.get("type") == "ready"

        async def set_ka(interval):
            await ws.send(json.dumps({"type": "keepalive", "interval": interval}))
            ack = await ws_recv_json(ws)
            return ack if ack.get("type") == "keepalive" else {}

        ack = await set_ka(120)
        results["ack_120"] = ack.get("interval") == 120
        ack = await set_ka(9999)
        results["clamp_max_300"] = ack.get("interval") == 300
        ack = await set_ka(1)
        results["clamp_min_5"] = ack.get("interval") == 5
        ack = await set_ka(0)
        results["off_ack_0"] = ack.get("interval") == 0
        ack = await set_ka("not-a-number")
        results["invalid_ack_0"] = ack.get("interval") == 0
        # 心跳开关不应影响正常输入输出
        await set_ka(30)
        await ws.send(b"keepalive-probe\r")
        got_echo = False
        deadline = asyncio.get_event_loop().time() + 15
        buf = b""
        while asyncio.get_event_loop().time() < deadline:
            try:
                m = await asyncio.wait_for(ws.recv(), timeout=5)
            except asyncio.TimeoutError:
                break
            if isinstance(m, bytes):
                buf += m
                if b"echo:keepalive-probe" in buf:
                    got_echo = True
                    break
        results["echo_with_ka"] = got_echo
        await ws.close()
        results["clean_close"] = True
    except Exception as e:
        results["exception"] = str(e)
    finally:
        try:
            await ws.close()
        except Exception:
            pass
    return results


async def ws_bad_frames(admin_token, session_id):
    results = {}
    # 无效首帧
    ws = await websockets.connect(WS_URL, origin=ORIGIN)
    await ws.send("not-json")
    msg = await ws_recv_json(ws, timeout=10)
    results["bad_first_frame"] = msg.get("type") == "error"
    await ws.close()
    # 无效 token
    results["bad_token"] = await ws_expect_error("invalid.token.here", session_id, "auth_expired")
    # 跨源 Origin
    results["cross_origin"] = await ws_expect_error(
        admin_token, session_id, "origin", origin="http://evil.example")
    return results


def _cleanup_user(admin_token, users_items, username):
    """可重复跑：删除残留测试用户，返回 None。"""
    for u in users_items:
        if u.get("username") == username:
            req("DELETE", "/users/%s" % u["id"], token=admin_token)


def main():
    print("=" * 60)
    print("test_terminal (port %s)" % PORT)
    print("=" * 60)

    admin_token, st, d = login("admin", "admin123")
    if not admin_token:
        print("FATAL: admin login failed:", st, d)
        sys.exit(1)

    # ── 0. 取 admin 身份 + 准备测试用户（可重复跑：先清理残留）─────────
    # 拉全量（默认分页 size=10 可能漏掉测试用户）
    st, users = req("GET", "/users?size=200", token=admin_token)
    items = users.get("items") or [] if isinstance(users, dict) else []
    admin_row = next((u for u in items if u.get("username") == "admin"), None)
    if not admin_row:
        print("FATAL: admin not found in /users:", st, users)
        sys.exit(1)
    admin_id = admin_row["id"]
    admin_role_ids = admin_row.get("role_ids") or []

    for name in ("term_noperm", "term_sharee", "term_granter"):
        _cleanup_user(admin_token, items, name)

    # ── 0a. 终端权限严格化：admin 默认无 terminal:use ─────────────────
    # 收回 admin 可能残留的 terminal:use 直接权限（保留其它直接权限），
    # 使「未授权」态可重复断言。内置管理员角色已在 init_db 迁移中收回该码。
    other_direct = [p for p in (admin_row.get("direct_permissions") or [])
                    if p != "terminal:use"]
    st, d = req("PUT", "/users/%s" % admin_id, token=admin_token,
                body={"direct_permissions": other_direct})
    check("admin self-edit (revoke terminal) -> 200", st == 200, "got %s %s" % (st, d))

    st, me = req("GET", "/auth/me", token=admin_token)
    check("admin /me lacks terminal:use by default",
          "terminal:use" not in (me.get("permissions") or []), str(me.get("permissions")))
    check("admin /me keeps other superadmin perms",
          "rule:update" in (me.get("permissions") or [])
          and "user:update" in (me.get("permissions") or []),
          str(me.get("permissions")))
    st, d = req("GET", "/terminal/sessions", token=admin_token)
    check("admin ungranted GET sessions -> 403", st == 403, "got %s" % st)
    st, d = req("POST", "/terminal/sessions", token=admin_token,
                body={"name": "x", "host": "127.0.0.1", "username": "u", "secret": "p"})
    check("admin ungranted POST sessions -> 403", st == 403, "got %s" % st)

    # admin 未授权 → WS forbidden（权限复检先于会话归属，session_id 任取）
    async def _admin_ungranted_ws():
        return await ws_expect_error(admin_token, 1, "forbidden")
    check("admin ungranted WS -> forbidden",
          asyncio.run(_admin_ungranted_ws()) is True, "")

    # ── 0b. 创建测试用户 ──────────────────────────────────────────────
    # term_noperm：无任何权限（用于 403 / forbidden）
    st, d = req("POST", "/users", token=admin_token,
                body={"username": "term_noperm", "password": "test123"})
    if st != 200:
        print("FATAL: create term_noperm failed:", st, d)
        sys.exit(1)
    noperm_id = d.get("id")
    noperm_token, st2, _ = login("term_noperm", "test123")
    if not noperm_token:
        print("FATAL: term_noperm login failed:", st2)
        sys.exit(1)

    # term_sharee：先无权限，稍后由 admin 显式授予 terminal:use（测 admin 给他人授权）
    st, d = req("POST", "/users", token=admin_token,
                body={"username": "term_sharee", "password": "test123",
                      "display_name": "分享接收者"})
    if st != 200:
        print("FATAL: create term_sharee failed:", st, d)
        sys.exit(1)
    sharee_id = d.get("id")
    sharee_token, st2, _ = login("term_sharee", "test123")
    if not sharee_token:
        print("FATAL: term_sharee login failed:", st2)
        sys.exit(1)

    # term_granter：持用户管理权限但非超管（测「仅 admin 可授权」）
    st, d = req("POST", "/users", token=admin_token,
                body={"username": "term_granter", "password": "test123",
                      "direct_permissions": ["user:create", "user:update", "user:delete"]})
    if st != 200:
        print("FATAL: create term_granter failed:", st, d)
        sys.exit(1)
    granter_id = d.get("id")
    granter_token, st2, _ = login("term_granter", "test123")
    if not granter_token:
        print("FATAL: term_granter login failed:", st2)
        sys.exit(1)

    loopback = LoopbackSSH()
    session_id = None
    sharee_session_id = None
    try:
        # ── 1. REST 权限矩阵（无权限用户）─────────────────────────────
        st, d = req("GET", "/terminal/sessions", token=noperm_token)
        check("no_perm GET sessions -> 403", st == 403, "got %s" % st)
        st, d = req("POST", "/terminal/sessions", token=noperm_token,
                    body={"name": "x", "host": "127.0.0.1", "username": "u", "secret": "p"})
        check("no_perm POST sessions -> 403", st == 403, "got %s" % st)
        st, d = req("GET", "/terminal/sessions")
        check("anonymous GET sessions -> 401", st == 401, "got %s" % st)

        # ── 1b. 仅 admin 可授予权限/角色 ──────────────────────────────
        # 非超管给他人授直接权限 → 403
        st, d = req("PUT", "/users/%s" % noperm_id, token=granter_token,
                    body={"direct_permissions": ["terminal:use"]})
        check("non-admin grant perms to other -> 403", st == 403, "got %s %s" % (st, d))
        # 非超管给自己授权 → 403（自我保护 + 授权限制）
        st, d = req("PUT", "/users/%s" % granter_id, token=granter_token,
                    body={"direct_permissions": ["terminal:use"]})
        check("non-admin self-grant -> 403", st == 403, "got %s %s" % (st, d))
        # 非超管新建用户时带权限 → 403
        st, d = req("POST", "/users", token=granter_token,
                    body={"username": "term_tmp_x", "password": "test123",
                          "direct_permissions": ["rule:update"]})
        check("non-admin create user with perms -> 403", st == 403, "got %s %s" % (st, d))
        # 非超管分配角色 → 403
        if admin_role_ids:
            st, d = req("PUT", "/users/%s" % noperm_id, token=granter_token,
                        body={"role_ids": admin_role_ids})
            check("non-admin assign role -> 403", st == 403, "got %s %s" % (st, d))
        # 非超管仍可改基础信息（不涉及权限）→ 200
        st, d = req("PUT", "/users/%s" % noperm_id, token=granter_token,
                    body={"display_name": "无权限者"})
        check("non-admin edit display_name -> 200", st == 200, "got %s %s" % (st, d))
        # 非超管不能改超管账号 → 403
        st, d = req("PUT", "/users/%s" % admin_id, token=granter_token,
                    body={"display_name": "hacked"})
        check("non-admin edit superadmin -> 403", st == 403, "got %s %s" % (st, d))

        # ── 1c. admin 显式授权（给自己 + 给他人）──────────────────────
        st, d = req("PUT", "/users/%s" % admin_id, token=admin_token,
                    body={"direct_permissions": other_direct + ["terminal:use"]})
        check("admin self-grant terminal:use -> 200", st == 200, "got %s %s" % (st, d))
        st, me = req("GET", "/auth/me", token=admin_token)
        check("admin /me now has terminal:use",
              "terminal:use" in (me.get("permissions") or []), str(me.get("permissions")))
        # admin 给他人（term_sharee）授终端权限
        st, d = req("PUT", "/users/%s" % sharee_id, token=admin_token,
                    body={"direct_permissions": ["terminal:use"]})
        check("admin grant terminal:use to other -> 200", st == 200, "got %s %s" % (st, d))
        st, d = req("GET", "/terminal/sessions", token=sharee_token)
        check("granted sharee GET sessions -> 200", st == 200, "got %s" % st)

        # ── 2. 会话 CRUD（admin 已授权）───────────────────────────────
        st, d = req("POST", "/terminal/sessions", token=admin_token, body={
            "name": "回环测试机", "group_name": "测试",
            "host": "127.0.0.1", "port": loopback.port,
            "username": SSH_USER, "auth_type": "password",
            "secret": SSH_PASS, "note": "test_terminal 自动创建",
        })
        check("create session -> 200", st == 200, "got %s %s" % (st, d))
        session_id = d.get("id")
        check("create response has no secret", "secret" not in d and "secret_encrypted" not in d,
              json.dumps(d)[:120])
        check("create response has_secret=True", d.get("has_secret") is True, str(d))
        check("create response is_owner=True", d.get("is_owner") is True, str(d))

        st, d = req("GET", "/terminal/sessions", token=admin_token)
        mine = [s for s in d if s.get("id") == session_id] if isinstance(d, list) else []
        check("list contains created session", len(mine) == 1, str(d)[:120])
        if mine:
            check("list item has no secret", "secret" not in mine[0], str(mine[0])[:120])

        # 编辑：留空 secret = 保持原凭据
        st, d = req("PUT", "/terminal/sessions/%s" % session_id, token=admin_token,
                    body={"name": "回环测试机-改", "secret": ""})
        check("update keeps secret when blank",
              st == 200 and d.get("has_secret") is True and d.get("name") == "回环测试机-改",
              "got %s %s" % (st, d))
        # 非法主机 / 认证方式
        st, d = req("PUT", "/terminal/sessions/%s" % session_id, token=admin_token,
                    body={"host": "http://evil.com/x"})
        check("invalid host -> 422", st == 422, "got %s" % st)
        st, d = req("PUT", "/terminal/sessions/%s" % session_id, token=admin_token,
                    body={"auth_type": "key"})
        check("switch auth without secret -> 422", st == 422, "got %s" % st)
        st, d = req("PUT", "/terminal/sessions/999999", token=admin_token, body={"name": "x"})
        check("update nonexistent -> 404", st == 404, "got %s" % st)

        # ── 2b. 会话分享 ──────────────────────────────────────────────
        # 候选列表：含 sharee（has_terminal=True）/ noperm（False），不含自己
        st, cands = req("GET", "/terminal/share-candidates", token=admin_token)
        check("share-candidates -> 200", st == 200, "got %s" % st)
        cmap = {c["id"]: c for c in cands} if isinstance(cands, list) else {}
        check("share-candidates excludes self", admin_id not in cmap, str(cmap.keys()))
        check("share-candidates sharee has_terminal=True",
              cmap.get(sharee_id, {}).get("has_terminal") is True, str(cmap.get(sharee_id)))
        check("share-candidates noperm has_terminal=False",
              cmap.get(noperm_id, {}).get("has_terminal") is False, str(cmap.get(noperm_id)))
        # 无终端权限者不能拉候选
        st, d = req("GET", "/terminal/share-candidates", token=noperm_token)
        check("no_perm share-candidates -> 403", st == 403, "got %s" % st)

        # 分享给不存在用户 → 422
        st, d = req("PUT", "/terminal/sessions/%s/shares" % session_id, token=admin_token,
                    body={"user_ids": [999999]})
        check("share to nonexistent user -> 422", st == 422, "got %s" % st)
        # 分享给自己 → 被剔除（不报错，shared_with 为空）
        st, d = req("PUT", "/terminal/sessions/%s/shares" % session_id, token=admin_token,
                    body={"user_ids": [admin_id]})
        check("share to self ignored", st == 200 and d.get("shared_with") == [],
              "got %s %s" % (st, d))
        # 正式分享给 sharee
        st, d = req("PUT", "/terminal/sessions/%s/shares" % session_id, token=admin_token,
                    body={"user_ids": [sharee_id]})
        check("share to sharee -> 200", st == 200, "got %s %s" % (st, d))
        sw = d.get("shared_with") or []
        check("owner sees shared_with=[sharee]",
              len(sw) == 1 and sw[0].get("id") == sharee_id, str(sw))

        # 被分享者列表可见：is_owner=False、owner_name、无凭据、shared_with 为空
        st, d = req("GET", "/terminal/sessions", token=sharee_token)
        seen = [s for s in d if s.get("id") == session_id] if isinstance(d, list) else []
        check("sharee list sees shared session", len(seen) == 1, str(d)[:160])
        if seen:
            s0 = seen[0]
            check("sharee sees is_owner=False", s0.get("is_owner") is False, str(s0))
            check("sharee sees owner_name", bool(s0.get("owner_name")), str(s0))
            check("sharee sees no secret", "secret" not in s0 and "secret_encrypted" not in s0,
                  str(s0)[:120])
            check("sharee sees empty shared_with", s0.get("shared_with") == [], str(s0))
        # 被分享者不可改 / 删 / 再分享（owner 专属 → 404）
        st, d = req("PUT", "/terminal/sessions/%s" % session_id, token=sharee_token,
                    body={"name": "hacked"})
        check("sharee edit shared session -> 404", st == 404, "got %s" % st)
        st, d = req("DELETE", "/terminal/sessions/%s" % session_id, token=sharee_token)
        check("sharee delete shared session -> 404", st == 404, "got %s" % st)
        st, d = req("PUT", "/terminal/sessions/%s/shares" % session_id, token=sharee_token,
                    body={"user_ids": [noperm_id]})
        check("sharee re-share -> 404", st == 404, "got %s" % st)

        # ── 3. WS 鉴权 ──────────────────────────────────────────────
        from services.terminal_service import normalize_encoding
        check("ENC normalize aliases/fallback",
              normalize_encoding("GB2312") == "gb18030"
              and normalize_encoding("GBK") == "gbk"
              and normalize_encoding(None) == "utf-8"
              and normalize_encoding("evil") == "utf-8",
              "normalize_encoding 口径漂移")

        async def run_ws_parts():
            bad = await ws_bad_frames(admin_token, session_id)
            check("WS bad first frame -> error", bad.get("bad_first_frame") is True, str(bad))
            check("WS bad token -> auth_expired", bad.get("bad_token") is True, str(bad))
            check("WS cross origin -> rejected", bad.get("cross_origin") is True, str(bad))
            forbidden = await ws_expect_error(noperm_token, session_id, "forbidden")
            check("WS no_perm -> forbidden", forbidden is True, "")
            missing = await ws_expect_error(admin_token, 999999, "bad_session")
            check("WS missing session -> bad_session", missing is True, "")

            # ── 4. SSH 全链路（owner=admin）──────────────────────────
            loop = await ws_full_loop(admin_token, session_id)
            check("SSH hostkey TOFU prompt", loop.get("hostkey_prompt") is True, str(loop))
            check("SSH ready after trust", loop.get("ready") is True, str(loop))
            check("SSH echo roundtrip", loop.get("echo") is True, str(loop))
            check("SSH ping/pong after resize", loop.get("pong") is True, str(loop))
            check("SSH clean close", loop.get("clean_close") is True, str(loop))
            second = await ws_second_connect(admin_token, session_id)
            check("SSH second connect skips hostkey", second is True, "")

            # ── 4b. 字符集切换 ──────────────────────────────────────
            enc = await ws_encoding_loop(admin_token, session_id)
            check("ENC ready carries encoding=gbk", enc.get("ready_encoding") is True, str(enc))
            check("ENC GBK Chinese roundtrip", enc.get("gbk_roundtrip") is True, str(enc))
            check("ENC mid-session switch ack", enc.get("encoding_ack") is True, str(enc))
            check("ENC UTF-8 roundtrip after switch", enc.get("utf8_roundtrip") is True, str(enc))
            check("ENC invalid charset falls back", enc.get("invalid_fallback") is True, str(enc))
            check("ENC clean close", enc.get("clean_close") is True, str(enc))

            # ── 4c. 被分享者 WS 连接（凭据服务端代用，hostkey 已信任）──
            sh = await ws_sharee_loop(sharee_token, session_id)
            check("WS sharee ready", sh.get("ready") is True, str(sh))
            check("WS sharee echo roundtrip", sh.get("echo") is True, str(sh))
            check("WS sharee clean close", sh.get("clean_close") is True, str(sh))

            # ── 4d. 会话保持（SSH keepalive 控制帧）──────────────────
            ka = await ws_keepalive_loop(admin_token, session_id)
            check("KA ready with auth keepalive", ka.get("ready") is True, str(ka))
            check("KA mid-session ack 120", ka.get("ack_120") is True, str(ka))
            check("KA clamp max 300", ka.get("clamp_max_300") is True, str(ka))
            check("KA clamp min 5", ka.get("clamp_min_5") is True, str(ka))
            check("KA off ack 0", ka.get("off_ack_0") is True, str(ka))
            check("KA invalid interval -> 0", ka.get("invalid_ack_0") is True, str(ka))
            check("KA echo unaffected", ka.get("echo_with_ka") is True, str(ka))
            check("KA clean close", ka.get("clean_close") is True, str(ka))

        asyncio.run(run_ws_parts())

        # ── 4d. 取消分享 → 被分享者不可见 / 不可连 ────────────────────
        st, d = req("PUT", "/terminal/sessions/%s/shares" % session_id, token=admin_token,
                    body={"user_ids": []})
        check("unshare -> 200 empty shared_with",
              st == 200 and d.get("shared_with") == [], "got %s %s" % (st, d))
        st, d = req("GET", "/terminal/sessions", token=sharee_token)
        check("unshare: sharee no longer sees session",
              isinstance(d, list) and all(s.get("id") != session_id for s in d), str(d)[:160])

        async def _sharee_after_unshare():
            return await ws_expect_error(sharee_token, session_id, "bad_session")
        check("unshare: sharee WS -> bad_session",
              asyncio.run(_sharee_after_unshare()) is True, "")

        # ── 5. 审计落库 ─────────────────────────────────────────────
        import sqlite3
        db_path = os.path.join(os.path.dirname(__file__), "..", "data", "mock.db")
        conn = sqlite3.connect(db_path)
        rows = conn.execute(
            "SELECT event FROM terminal_audit WHERE host='127.0.0.1' AND port=? "
            "ORDER BY id", (loopback.port,)).fetchall()
        events = [r[0] for r in rows]
        check("audit connect recorded", "connect" in events, str(events))
        check("audit disconnect recorded", "disconnect" in events, str(events))
        # 分享操作落管理审计
        share_audit = conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action='terminal.session.share'").fetchone()[0]
        conn.close()
        check("audit share action recorded", share_audit >= 1, "count=%s" % share_audit)

        # ── 5b. 删除用户清理会话与分享行 ──────────────────────────────
        # sharee 自建一个会话；admin 把回环会话再次分享给 sharee；
        # 删除 sharee 后：其自有会话消失、admin 会话的分享行被清理。
        st, d = req("POST", "/terminal/sessions", token=sharee_token, body={
            "name": "sharee自有会话", "host": "127.0.0.1", "port": loopback.port,
            "username": SSH_USER, "auth_type": "password", "secret": SSH_PASS,
        })
        check("sharee create own session -> 200", st == 200, "got %s %s" % (st, d))
        sharee_session_id = d.get("id")
        st, d = req("PUT", "/terminal/sessions/%s/shares" % session_id, token=admin_token,
                    body={"user_ids": [sharee_id]})
        check("re-share to sharee -> 200", st == 200, "got %s" % st)
        st, d = req("DELETE", "/users/%s" % sharee_id, token=admin_token)
        check("delete sharee user -> 200", st == 200, "got %s %s" % (st, d))
        sharee_id = None  # 已删，finally 不再重复删
        conn = sqlite3.connect(db_path)
        own_left = conn.execute(
            "SELECT COUNT(*) FROM terminal_sessions WHERE id=?", (sharee_session_id,)).fetchone()[0]
        share_left = conn.execute(
            "SELECT COUNT(*) FROM terminal_session_shares WHERE session_id=?",
            (session_id,)).fetchone()[0]
        conn.close()
        check("delete user removes owned session", own_left == 0, "left=%s" % own_left)
        check("delete user cleans share rows", share_left == 0, "left=%s" % share_left)
        sharee_session_id = None
        # admin 会话仍在（删的是被分享者，不是 owner 的会话）
        st, d = req("GET", "/terminal/sessions", token=admin_token)
        check("owner session survives sharee deletion",
              isinstance(d, list) and any(s.get("id") == session_id for s in d), str(d)[:160])

        # ── 6. 删除会话 ─────────────────────────────────────────────
        st, d = req("DELETE", "/terminal/sessions/%s" % session_id, token=admin_token)
        check("delete session -> 200", st == 200, "got %s %s" % (st, d))
        session_id = None
        st, d = req("GET", "/terminal/sessions", token=admin_token)
        check("deleted session gone",
              isinstance(d, list) and all(s.get("name") != "回环测试机-改" for s in d), str(d)[:120])
    finally:
        loopback.close()
        if session_id:
            req("DELETE", "/terminal/sessions/%s" % session_id, token=admin_token)
        if sharee_session_id:
            req("DELETE", "/terminal/sessions/%s" % sharee_session_id, token=admin_token)
        for uid in (noperm_id, sharee_id, granter_id):
            if uid:
                req("DELETE", "/users/%s" % uid, token=admin_token)

    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    if FAILED:
        print("FAILED:", "; ".join(FAILED))
        sys.exit(1)
    print("ALL TERMINAL TESTS PASSED")
    sys.exit(0)


if __name__ == "__main__":
    main()