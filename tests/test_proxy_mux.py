# -*- coding: utf-8 -*-
"""TCP 代理同端口分流（方案 B）回归测试。
覆盖：HTTP CONNECT 转发（二进制载荷一致）/407 重试/凭据错 3 次断开、
SOCKS5 握手（RFC1929 认证成功/失败）、白名单（拒绝/放行/空=不限）、
开关关闭（代理协议被拒而 Web 流量正常）、非代理字节原样转发、
真实凭据（bcrypt + terminal:use + 审计落库）、白名单校验（settings API 同源）、
半关闭传播（目标关闭 → 客户端读到 EOF）。
运行：python tests/test_proxy_mux.py"""
import asyncio
import base64
import os
import socket
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import models  # noqa: F401,E402  注册全部表
from models import AuditLog, User  # noqa: E402
from models.user import user_permissions  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from core import port_mux  # noqa: E402
from core.security import hash_password  # noqa: E402
from services import proxy_service  # noqa: E402
from services.settings_store import _clamp, DEFAULT_SETTINGS  # noqa: E402

PASSED = []
FAILED = []


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


# ── 测试配置（monkeypatch，结束后不残留）─────────────────────
SETTINGS = {"proxy_enabled": True, "proxy_allowed_targets": []}
_orig_load_settings = proxy_service.load_settings
_orig_authenticate = proxy_service._authenticate
_orig_session_local = proxy_service.SessionLocal

FAKE_USERS = {"alice": ("pw", ""), "bob": ("pw", "no_permission")}


async def _fake_authenticate(username, password, client_ip):
    entry = FAKE_USERS.get(username)
    if entry and entry[0] == password:
        return username, entry[1]
    return username or "", "auth_failed"


# ── 本地假目标/假 Web 后端（echo）────────────────────────────
async def _echo_handler(reader, writer):
    try:
        while True:
            data = await asyncio.wait_for(reader.read(65536), 15)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    try:
        writer.close()
    except Exception:
        pass


async def _collect_handler(reader, writer):
    """读到 EOF 再一次性回显并关闭（半关闭传播测试用）。"""
    try:
        data = await asyncio.wait_for(reader.read(), 15)
        writer.write(data)
        await writer.drain()
    except Exception:
        pass
    try:
        writer.close()
    except Exception:
        pass


def _b64(user, pw):
    return base64.b64encode(("%s:%s" % (user, pw)).encode()).decode()


async def _read_until(reader, marker=b"\r\n\r\n", timeout=5):
    buf = b""
    while marker not in buf:
        chunk = await asyncio.wait_for(reader.read(1024), timeout)
        if not chunk:
            break
        buf += chunk
    return buf


async def _read_exact(reader, n, timeout=5):
    return await asyncio.wait_for(reader.readexactly(n), timeout)


async def _read_all(reader, timeout=5):
    return await asyncio.wait_for(reader.read(), timeout)


async def _connect_request(mux_port, target, auth=None, raw=False):
    """发起 CONNECT；auth=(user,pw) 时带 Proxy-Authorization。"""
    reader, writer = await asyncio.open_connection("127.0.0.1", mux_port)
    hdr = "CONNECT %s HTTP/1.1\r\nHost: %s\r\n" % (target, target)
    if auth:
        hdr += "Proxy-Authorization: Basic %s\r\n" % _b64(*auth)
    hdr += "\r\n"
    writer.write(hdr.encode())
    await writer.drain()
    if raw:
        return reader, writer
    resp = await _read_until(reader)
    return reader, writer, resp


async def _socks5_handshake(mux_port, user=None, pw=None):
    """SOCKS5 认证握手；返回 (reader, writer, 已读缓冲)。"""
    reader, writer = await asyncio.open_connection("127.0.0.1", mux_port)
    writer.write(b"\x05\x01\x02")
    await writer.drain()
    resp = await _read_exact(reader, 2)
    if resp != b"\x05\x02":
        return reader, writer, resp, b""
    u = (user or "").encode()
    p = (pw or "").encode()
    writer.write(b"\x01" + bytes([len(u)]) + u + bytes([len(p)]) + p)
    await writer.drain()
    auth_resp = await _read_exact(reader, 2)
    return reader, writer, resp, auth_resp


async def main():
    # ── 临时 SQLite（真实凭据 + 审计断言用）──────────────────
    import tempfile
    tmpdir = tempfile.mkdtemp(prefix="proxy_mux_test_")
    db_path = os.path.join(tmpdir, "t.db").replace("\\", "/")
    engine = create_async_engine("sqlite+aiosqlite:///" + db_path)
    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    TSession = async_sessionmaker(engine, expire_on_commit=False)
    async with TSession() as db:
        u1 = User(username="real1", hashed_password=hash_password("pw123"))
        u2 = User(username="real2", hashed_password=hash_password("pw123"))
        db.add_all([u1, u2])
        await db.flush()
        await db.execute(user_permissions.insert().values(
            user_id=u1.id, permission="terminal:use"))
        await db.commit()
    proxy_service.SessionLocal = TSession

    # ── 本地假目标 / 假 Web 后端 / mux ────────────────────────
    echo_srv = await asyncio.start_server(_echo_handler, "127.0.0.1", 0)
    echo_port = echo_srv.sockets[0].getsockname()[1]
    web_srv = await asyncio.start_server(_echo_handler, "127.0.0.1", 0)
    web_port = web_srv.sockets[0].getsockname()[1]
    collect_srv = await asyncio.start_server(_collect_handler, "127.0.0.1", 0)
    collect_port = collect_srv.sockets[0].getsockname()[1]
    proxy_service.load_settings = lambda: dict(SETTINGS)
    proxy_service._authenticate = _fake_authenticate
    mux_server = await port_mux.start_mux(
        "127.0.0.1", 0, ("127.0.0.1", web_port))
    check("mux-start", mux_server is not None)
    mux_port = mux_server.sockets[0].getsockname()[1]
    target = "127.0.0.1:%d" % echo_port

    try:
        # ══════════ 1. CONNECT 成功转发（二进制载荷一致）══════════
        payload = os.urandom(2048) + b"\r\n\x00\xff"
        r, w, resp = await _connect_request(mux_port, target, auth=("alice", "pw"))
        check("connect-200", resp.startswith(b"HTTP/1.1 200"), "resp=%r" % resp[:40])
        w.write(payload)
        await w.drain()
        back = await _read_exact(r, len(payload))
        check("connect-echo-binary", back == payload,
              "len=%d/%d" % (len(back), len(payload)))
        w.close()

        # ══════════ 2. 无凭据 407 → 同连接带凭据重试成功 ══════════
        r, w, resp = await _connect_request(mux_port, target)
        check("connect-407-nocred", b"407" in resp[:40], "resp=%r" % resp[:40])
        check("connect-407-www-auth",
              b"Proxy-Authenticate: Basic" in resp, "resp=%r" % resp[:120])
        hdr = ("CONNECT %s HTTP/1.1\r\nHost: %s\r\n"
               "Proxy-Authorization: Basic %s\r\n\r\n"
               % (target, target, _b64("alice", "pw"))).encode()
        w.write(hdr)
        await w.drain()
        resp2 = await _read_until(r)
        check("connect-retry-200", resp2.startswith(b"HTTP/1.1 200"),
              "resp=%r" % resp2[:40])
        w.write(b"retry-ok")
        await w.drain()
        check("connect-retry-echo", (await _read_exact(r, 8)) == b"retry-ok")
        w.close()

        # ══════════ 3. 错误凭据：3 次 407 后断开 ══════════
        bad_hdr = ("CONNECT %s HTTP/1.1\r\nHost: %s\r\n"
                   "Proxy-Authorization: Basic %s\r\n\r\n"
                   % (target, target, _b64("alice", "wrong"))).encode()
        r, w, resp = await _connect_request(mux_port, target,
                                            auth=("alice", "wrong"))
        check("connect-badcred-407", b"407" in resp[:40], "resp=%r" % resp[:40])
        for i in range(2):
            w.write(bad_hdr)
            await w.drain()
            resp = await _read_until(r)
            check("connect-badcred-407-%d" % (i + 2), b"407" in resp[:40],
                  "resp=%r" % resp[:40])
        # 第 4 次：连接已被服务端关闭
        try:
            w.write(bad_hdr)
            await w.drain()
            tail = await _read_all(r, timeout=3)
            check("connect-badcred-closed", tail == b"", "tail=%r" % tail[:40])
        except Exception as e:
            check("connect-badcred-closed", True, "closed-by-reset %s" % e)
        w.close()

        # ══════════ 4. 无权限 → 403（非 407）══════════
        r, w, resp = await _connect_request(mux_port, target, auth=("bob", "pw"))
        check("connect-noperm-403", b"403" in resp[:40], "resp=%r" % resp[:40])
        check("connect-noperm-body", "权限".encode("utf-8") in resp,
              "resp=%r" % resp[-80:])
        w.close()

        # ══════════ 5. SOCKS5 认证成功 → 建通转发 ══════════
        r, w, m1, m2 = await _socks5_handshake(mux_port, "alice", "pw")
        check("socks5-method", m1 == b"\x05\x02", "m1=%r" % m1)
        check("socks5-auth-ok", m2 == b"\x01\x00", "m2=%r" % m2)
        ipb = bytes(int(x) for x in "127.0.0.1".split("."))
        req = b"\x05\x01\x00\x01" + ipb + bytes([echo_port >> 8, echo_port & 255])
        w.write(req)
        await w.drain()
        reply = await _read_exact(r, 10)
        check("socks5-rep-ok", reply[1] == 0x00, "reply=%r" % reply)
        w.write(b"socks-echo")
        await w.drain()
        check("socks5-echo", (await _read_exact(r, 10)) == b"socks-echo")
        w.close()

        # ══════════ 6. SOCKS5 认证失败 → 01 01 断开 ══════════
        r, w, m1, m2 = await _socks5_handshake(mux_port, "alice", "bad")
        check("socks5-auth-fail", m2 == b"\x01\x01", "m2=%r" % m2)
        tail = await _read_all(r, timeout=3)
        check("socks5-auth-fail-close", tail == b"", "tail=%r" % tail[:20])
        w.close()

        # ══════════ 7. 白名单：拒绝 / 放行 / 空=不限 ══════════
        SETTINGS["proxy_allowed_targets"] = ["10.0.0.0/8:22"]
        r, w, resp = await _connect_request(mux_port, target, auth=("alice", "pw"))
        check("wl-deny-403", b"403" in resp[:40], "resp=%r" % resp[:40])
        w.close()
        r, w, m1, m2 = await _socks5_handshake(mux_port, "alice", "pw")
        w.write(b"\x05\x01\x00\x01" + ipb + bytes([echo_port >> 8, echo_port & 255]))
        await w.drain()
        reply = await _read_exact(r, 10)
        check("wl-deny-socks-rep", reply[1] == 0x02, "reply=%r" % reply)
        w.close()
        SETTINGS["proxy_allowed_targets"] = ["127.0.0.1:*"]
        r, w, resp = await _connect_request(mux_port, target, auth=("alice", "pw"))
        check("wl-allow-200", resp.startswith(b"HTTP/1.1 200"), "resp=%r" % resp[:40])
        w.close()
        SETTINGS["proxy_allowed_targets"] = []
        r, w, resp = await _connect_request(mux_port, target, auth=("alice", "pw"))
        check("wl-empty-unlimited", resp.startswith(b"HTTP/1.1 200"),
              "resp=%r" % resp[:40])
        w.close()

        # ══════════ 8. 开关关闭：代理被拒 + Web 流量正常 ══════════
        SETTINGS["proxy_enabled"] = False
        r, w, resp = await _connect_request(mux_port, target, auth=("alice", "pw"))
        check("off-connect-403", b"403" in resp[:40], "resp=%r" % resp[:40])
        check("off-connect-body", "已关闭".encode("utf-8") in resp,
              "resp=%r" % resp[-60:])
        w.close()
        r, w = await asyncio.open_connection("127.0.0.1", mux_port)
        w.write(b"\x05\x01\x02")
        await w.drain()
        m = await _read_all(r, timeout=3)
        check("off-socks-ff", m == b"\x05\xff", "m=%r" % m)
        w.close()
        r, w = await asyncio.open_connection("127.0.0.1", mux_port)
        web_blob = b"GET / HTTP/1.1\r\nHost: x\r\n\r\n"
        w.write(web_blob)
        await w.drain()
        back = await _read_exact(r, len(web_blob))
        check("off-web-passthrough", back == web_blob,
              "back=%r" % back)
        w.close()
        SETTINGS["proxy_enabled"] = True

        # ══════════ 9. 非代理字节原样转发（首字节不丢）══════════
        for i, blob in enumerate([
                b"GET /mock/mock_server/api/settings HTTP/1.1\r\n\r\n",
                b"SSH-2.0-OpenSSH_9.0\r\n",
                b"\x16\x03\x01\x00\x50" + os.urandom(64)]):
            r, w = await asyncio.open_connection("127.0.0.1", mux_port)
            w.write(blob)
            await w.drain()
            back = await _read_exact(r, len(blob))
            check("passthrough-%d" % i, back == blob,
                  "back=%r" % back[:30])
            w.close()

        # ══════════ 10. 半关闭传播：目标关闭 → 客户端读到 EOF ══════════
        r, w = await asyncio.open_connection("127.0.0.1", mux_port)
        w.write(b"POST /x HTTP/1.1\r\n\r\nhalf-close-payload")
        await w.drain()
        sock = w.transport.get_extra_info("socket")
        sock.shutdown(socket.SHUT_WR)
        back = await _read_all(r, timeout=5)
        check("half-close-eof", back.endswith(b"half-close-payload"),
              "back=%r" % back[-30:])
        w.close()
        # CONNECT 隧道内的半关闭
        r, w, resp = await _connect_request(
            mux_port, "127.0.0.1:%d" % collect_port, auth=("alice", "pw"))
        check("half-close-tunnel-200", resp.startswith(b"HTTP/1.1 200"),
              "resp=%r" % resp[:40])
        w.write(b"tunnel-half-close")
        await w.drain()
        w.transport.get_extra_info("socket").shutdown(socket.SHUT_WR)
        back = await _read_all(r, timeout=5)
        check("half-close-tunnel-eof", back == b"tunnel-half-close",
              "back=%r" % back)
        w.close()

        # ══════════ 11. 真实凭据（bcrypt + terminal:use + 审计）══════════
        proxy_service._authenticate = _orig_authenticate
        r, w, resp = await _connect_request(mux_port, target,
                                            auth=("real1", "pw123"))
        check("real-auth-200", resp.startswith(b"HTTP/1.1 200"),
              "resp=%r" % resp[:40])
        w.write(b"real-echo")
        await w.drain()
        check("real-auth-echo", (await _read_exact(r, 9)) == b"real-echo")
        w.close()
        r, w, resp = await _connect_request(mux_port, target,
                                            auth=("real2", "pw123"))
        check("real-noperm-403", b"403" in resp[:40], "resp=%r" % resp[:40])
        w.close()
        r, w, resp = await _connect_request(mux_port, target,
                                            auth=("real1", "bad"))
        check("real-badpw-407", b"407" in resp[:40], "resp=%r" % resp[:40])
        w.close()
        async with TSession() as db:
            rows = (await db.execute(select(AuditLog))).scalars().all()
            actions = [(a.action, a.actor, a.detail or "") for a in rows]
        check("audit-connect", any(
            a == "proxy.connect" and u == "real1" and "http-connect" in d
            for a, u, d in actions), "actions=%r" % actions[:5])
        check("audit-reject-noperm", any(
            a == "proxy.reject" and "no_permission" in d for a, u, d in actions))
        check("audit-reject-disabled", any(
            a == "proxy.reject" and "disabled" in d for a, u, d in actions))
        check("audit-disconnect", any(
            a == "proxy.disconnect" and "bytes_up" in d for a, u, d in actions))

        # ══════════ 12. 白名单校验（settings API 同源）══════════
        from api.settings import _check_proxy_whitelist
        check("wl-check-ok", _check_proxy_whitelist(
            ["10.0.0.0/8:22,3306", "*.corp.local:*", "[::1]:22"]) is None)
        check("wl-check-empty-ok", _check_proxy_whitelist([]) is None)
        check("wl-check-bad-port", _check_proxy_whitelist(["db.x:abc"]) is not None)
        check("wl-check-bad-range", _check_proxy_whitelist(["db.x:3000-2000"]) is not None)
        check("wl-check-bad-cidr", _check_proxy_whitelist(["10.0.0.0/999:22"]) is not None)
        check("wl-check-bad-v6", _check_proxy_whitelist(["[::1:22"]) is not None)
        check("wl-check-too-many", _check_proxy_whitelist(
            ["h%d:22" % i for i in range(51)]) is not None)

        # ══════════ 13. 设置钳制（settings_store）══════════
        check("clamp-proxy-enabled", _clamp("proxy_enabled", True) is True)
        check("clamp-proxy-enabled-bad",
              _clamp("proxy_enabled", "yes") is DEFAULT_SETTINGS["proxy_enabled"])
        check("clamp-proxy-wl", _clamp(
            "proxy_allowed_targets", [" a ", "", "b:22"]) == ["a", "b:22"])
        check("clamp-proxy-wl-bad", _clamp("proxy_allowed_targets", "x") == [])
        check("default-proxy-off", DEFAULT_SETTINGS.get("proxy_enabled") is False)
        check("default-proxy-wl", DEFAULT_SETTINGS.get("proxy_allowed_targets") == [])

        # ══════════ 14. ClientIp 映射 + ASGI 中间件 ══════════
        port_mux._register_peer(("127.0.0.1", 55555), ("10.9.9.9", 4444))
        check("peer-lookup",
              port_mux._lookup_real_peer(("127.0.0.1", 55555)) == ("10.9.9.9", 4444))
        check("peer-miss", port_mux._lookup_real_peer(("127.0.0.1", 1)) is None)
        seen = {}

        async def _fake_app(scope, receive, send):
            seen["client"] = scope.get("client")

        mw = port_mux.ClientIpScopeMiddleware(_fake_app)
        await mw({"type": "websocket", "client": ("127.0.0.1", 55555)}, None, None)
        check("clientip-mw-ws", seen["client"] == ("10.9.9.9", 4444),
              "seen=%r" % seen)
        await mw({"type": "http", "client": ("127.0.0.1", 1)}, None, None)
        check("clientip-mw-miss", seen["client"] == ("127.0.0.1", 1),
              "seen=%r" % seen)
        port_mux._unregister_peer(("127.0.0.1", 55555))
    finally:
        proxy_service.load_settings = _orig_load_settings
        proxy_service._authenticate = _orig_authenticate
        proxy_service.SessionLocal = _orig_session_local
        await port_mux.stop_mux(mux_server)
        for srv in (echo_srv, web_srv, collect_srv):
            srv.close()
        await engine.dispose()

    # ── 汇总 ───────────────────────────────────────────────
    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  ok  %s" % n)
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        for n in FAILED:
            print("  FAIL %s" % n)
        sys.stdout.flush()
        # 有残留非 daemon 线程（bcrypt/驱动层）时 threading._shutdown 会挂住
        # 解释器退出，测试收尾强制退出
        os._exit(1)
    print("ALL OK")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    asyncio.run(main())
