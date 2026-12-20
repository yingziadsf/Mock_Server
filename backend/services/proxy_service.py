"""TCP 代理业务层：同端口 HTTP CONNECT / SOCKS5（方案 B）。

DataGrip / VS Code 等外部工具经由 Web 服务同一端口建立 SSH / 数据库 TCP 隧道。
SSH 握手端到端发生在客户端与目标主机之间，本模块只做
「认证 + 白名单 + 并发限额 + 双向字节中转」，不经 paramiko、不进 ASGI。

- 认证：复用系统账号（core.security.verify_password + terminal:use 权限，
  超管不旁路，与 api/terminal.py WS 鉴权同口径），用户名/密码
  走 HTTP Proxy-Authorization: Basic 或 SOCKS5 RFC1929 子协商。
- 白名单：proxy_allowed_targets 设置项，空列表 = 不限制（语法见 parse_whitelist）。
- 审计：proxy.connect / proxy.disconnect / proxy.reject。
- 热生效：每个连接入口重新读取 settings.json，开关/白名单变更对新连接立即生效。

Python 3.7 兼容：不用 3.8+ 语法（walrus / PEP 585 / PEP 604 / asyncio.timeout）。
"""
import asyncio
import base64
import binascii
import ipaddress
import logging
import time
from typing import List, Optional, Tuple

from sqlalchemy import select

from core.auth import get_user_permissions
from core.database import SessionLocal
from core.port_mux import pipe_streams
from core.rate_limit import SlidingWindowLimiter
from core.security import verify_password
from models import User
from services.audit import audit
from services.settings_store import load_settings

logger = logging.getLogger("proxy")

# ── 超时与限额 ─────────────────────────────────────────────────────
HANDSHAKE_TIMEOUT = 10.0        # 单步握手（读请求头/握手帧）超时
TARGET_CONNECT_TIMEOUT = 10.0   # 目标 TCP 建连超时
CONNECT_MAX_HEADER = 8192       # CONNECT 请求头总长上限（字节）
PROXY_MAX_GLOBAL = 50           # 全局并发隧道上限
PROXY_MAX_PER_USER = 10         # 单用户并发隧道上限

# ── 认证失败限流（core/rate_limit 滑动窗口）──────────────────────────
# key = username.lower()|client_ip：5 分钟内失败 ≥5 次锁 10 分钟
_auth_limiter = SlidingWindowLimiter(300, 5, 600)
# 每 IP 失败总量：1 分钟内 ≥30 次锁 10 分钟（防用户名轮换爆破）
_ip_limiter = SlidingWindowLimiter(60, 30, 600)

# ── 并发隧道计数（单事件循环内，无锁即可）───────────────────────────
_active_global = 0
_active_per_user = {}


# ══════════════════════════════════════════════════════════════════
# 白名单：条目语法「host[:port]」
#   host：精确主机名/IP | *.example.com（子域，不匹配裸域）| CIDR | *
#   port：省略=任意 | 22 | 22,3306 | 3000-4000 | *（可混排 22,3306,3000-4000）
#   IPv6 字面量用 [::1]:22 方括号写法；裸 IPv6（含 ≥2 个冒号）视为仅 host
#   空列表 = 不限制；条目间 OR（任一命中即放行）
# ══════════════════════════════════════════════════════════════════
_WL_MAX_ENTRIES = 50
_WL_MAX_ENTRY_LEN = 200


def _parse_port_spec(spec: str, entry: str):
    """端口说明 → [(lo, hi), ...]；'*' 或空 → None（任意）。"""
    spec = (spec or "").strip()
    if not spec or spec == "*":
        return None
    ranges = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, _, hi_s = part.partition("-")
            try:
                lo, hi = int(lo_s), int(hi_s)
            except ValueError:
                raise ValueError("白名单条目端口范围无效：%s（条目：%s）" % (part, entry))
            if lo > hi:
                raise ValueError("白名单条目端口范围起止颠倒：%s（条目：%s）" % (part, entry))
        else:
            try:
                lo = hi = int(part)
            except ValueError:
                raise ValueError("白名单条目端口无效：%s（条目：%s）" % (part, entry))
        if not (1 <= lo <= 65535 and 1 <= hi <= 65535):
            raise ValueError("白名单条目端口超出 1~65535：%s（条目：%s）" % (part, entry))
        ranges.append((lo, hi))
    return ranges or None


def _parse_host_pattern(host: str, entry: str) -> dict:
    """host 部分 → 规则 dict。"""
    host = (host or "").strip()
    if not host:
        raise ValueError("白名单条目缺少主机部分：%s" % entry)
    if host == "*":
        return {"kind": "any"}
    if host.startswith("*."):
        suffix = host[1:].lower()  # ".example.com"
        if len(suffix) < 2:
            raise ValueError("白名单条目通配无效：%s" % entry)
        return {"kind": "wildcard", "suffix": suffix}
    if "/" in host:
        try:
            net = ipaddress.ip_network(host, strict=False)
        except ValueError:
            raise ValueError("白名单条目 CIDR 无效：%s" % entry)
        return {"kind": "cidr", "net": net}
    return {"kind": "exact", "host": host.lower()}


def _split_entry(entry: str) -> Tuple[str, str]:
    """条目 → (host, port_spec)。"""
    entry = entry.strip()
    if entry.startswith("["):
        end = entry.find("]")
        if end < 0:
            raise ValueError("白名单条目 IPv6 括号未闭合：%s" % entry)
        host = entry[1:end]
        rest = entry[end + 1:]
        if rest and not rest.startswith(":"):
            raise ValueError("白名单条目格式无效：%s" % entry)
        return host, rest[1:] if rest.startswith(":") else ""
    if entry.count(":") == 1:
        host, _, port_spec = entry.partition(":")
        return host, port_spec
    # 无冒号（纯主机）或 ≥2 个冒号（裸 IPv6 主机，端口任意）
    return entry, ""


def parse_whitelist(entries) -> List[dict]:
    """校验并解析白名单条目；非法时抛 ValueError（中文说明）。
    供 proxy_service 匹配与 api/settings.py 保存校验共用（前后端同一语法源）。"""
    if entries is None:
        return []
    if not isinstance(entries, list):
        raise ValueError("白名单必须是字符串列表")
    if len(entries) > _WL_MAX_ENTRIES:
        raise ValueError("白名单条目数超过 %d 条上限" % _WL_MAX_ENTRIES)
    rules = []
    for raw in entries:
        entry = str(raw or "").strip()
        if not entry:
            continue
        if len(entry) > _WL_MAX_ENTRY_LEN:
            raise ValueError("白名单条目超过 %d 字符上限：%s" % (_WL_MAX_ENTRY_LEN, entry))
        host, port_spec = _split_entry(entry)
        rules.append({
            "host": _parse_host_pattern(host, entry),
            "ports": _parse_port_spec(port_spec, entry),
            "entry": entry,
        })
    return rules


def _host_matches(pattern: dict, host: str) -> bool:
    kind = pattern["kind"]
    if kind == "any":
        return True
    h = (host or "").lower()
    if kind == "exact":
        return h == pattern["host"]
    if kind == "wildcard":
        return h.endswith(pattern["suffix"]) and len(h) > len(pattern["suffix"])
    if kind == "cidr":
        try:
            return ipaddress.ip_address(h) in pattern["net"]
        except ValueError:
            return False
    return False


def _port_matches(ranges, port: int) -> bool:
    if ranges is None:
        return True
    return any(lo <= port <= hi for lo, hi in ranges)


def whitelist_allows(entries, host: str, port: int) -> bool:
    """空列表 = 不限制；任一条目命中即放行。域名按请求字面值匹配，不做 DNS 解析。"""
    rules = parse_whitelist(entries) if entries else []
    if not rules:
        return True
    for rule in rules:
        if _host_matches(rule["host"], host) and _port_matches(rule["ports"], port):
            return True
    return False


# ══════════════════════════════════════════════════════════════════
# 认证 + 审计 + 并发限额
# ══════════════════════════════════════════════════════════════════
async def _authenticate(username: str, password: str, client_ip: str) -> Tuple[str, str]:
    """系统账号认证 + terminal:use 权限复检（超管不旁路）。
    返回 (actor, reason)；reason == "" 表示通过，actor 为系统用户名。"""
    ukey = "%s|%s" % ((username or "").lower(), client_ip)
    if not _auth_limiter.check(ukey) or not _ip_limiter.check(client_ip):
        return username or "", "limit_exceeded"
    async with SessionLocal() as db:
        user = (await db.execute(
            select(User).where(User.username == username)
        )).scalar_one_or_none()
        if user is None or not verify_password(password or "", user.hashed_password):
            _auth_limiter.record_failure(ukey)
            _ip_limiter.record_failure(client_ip)
            return username or "", "auth_failed"
        perms = await get_user_permissions(db, user)
        if "terminal:use" not in perms:
            _ip_limiter.record_failure(client_ip)
            return user.username, "no_permission"
    _auth_limiter.record_success(ukey)
    _ip_limiter.record_success(client_ip)
    return user.username, ""


async def _audit(actor: str, action: str, target_id, detail) -> None:
    """代理审计：自开事务（audit 只 db.add 不 commit）。"""
    try:
        async with SessionLocal() as db:
            await audit(db, actor or "", action, "proxy", target_id, detail)
            await db.commit()
    except Exception:  # noqa: BLE001 —— 审计失败不反噬隧道
        logger.exception("[proxy] 审计写入失败 action=%s", action)


def _acquire_slot(username: str) -> bool:
    global _active_global
    if _active_global >= PROXY_MAX_GLOBAL:
        return False
    if _active_per_user.get(username, 0) >= PROXY_MAX_PER_USER:
        return False
    _active_global += 1
    _active_per_user[username] = _active_per_user.get(username, 0) + 1
    return True


def _release_slot(username: str) -> None:
    global _active_global
    _active_global = max(0, _active_global - 1)
    n = _active_per_user.get(username, 0) - 1
    if n > 0:
        _active_per_user[username] = n
    else:
        _active_per_user.pop(username, None)


async def _reject(writer, protocol: str, client_ip: str, result: str,
                  actor: str = "", target: str = "",
                  http_status: str = "HTTP/1.1 403 Forbidden",
                  body: str = "", socks_rep: int = 0x02) -> None:
    """统一拒绝：回协议错误应答 + 审计 proxy.reject + 关连接。"""
    try:
        if protocol == "http-connect":
            text = body or result
            payload = text.encode("utf-8")
            writer.write(
                ("%s\r\nContent-Type: text/plain; charset=utf-8\r\n"
                 "Content-Length: %d\r\nConnection: close\r\n\r\n"
                 % (http_status, len(payload))).encode("ascii") + payload)
            await writer.drain()
        else:
            writer.write(bytes([0x05, socks_rep, 0x00, 0x01]) + b"\x00" * 6)
            await writer.drain()
    except Exception:  # noqa: BLE001
        pass
    await _audit(actor or "-", "proxy.reject",
                 ("%s %s" % (protocol, target)).strip(),
                 {"result": result, "client_ip": client_ip})
    try:
        writer.close()
    except Exception:  # noqa: BLE001
        pass


# ══════════════════════════════════════════════════════════════════
# 隧道建立 + 双向中转（含审计）
# ══════════════════════════════════════════════════════════════════
async def _open_tunnel(protocol: str, actor: str, client_ip: str,
                       host: str, port: int, reader, writer,
                       success_reply: bytes) -> None:
    """认证/白名单已通过：建目标连接 → 回成功应答 → 双向中转 → 断开审计。"""
    if not _acquire_slot(actor):
        await _reject(writer, protocol, client_ip, "limit_exceeded", actor,
                      "%s:%d" % (host, port),
                      http_status="HTTP/1.1 503 Service Unavailable",
                      socks_rep=0x01)
        return
    try:
        try:
            t_reader, t_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), TARGET_CONNECT_TIMEOUT)
        except asyncio.TimeoutError:
            await _reject(writer, protocol, client_ip, "target_unreachable",
                          actor, "%s:%d" % (host, port),
                          http_status="HTTP/1.1 504 Gateway Timeout",
                          socks_rep=0x04)
            return
        except OSError as e:
            logger.info("[proxy] 目标不可达 %s:%d (%s)", host, port, e)
            await _reject(writer, protocol, client_ip, "target_unreachable",
                          actor, "%s:%d" % (host, port),
                          http_status="HTTP/1.1 502 Bad Gateway",
                          socks_rep=0x05)
            return
        target = "%s:%d" % (host, port)
        try:
            writer.write(success_reply)
            await writer.drain()
        except Exception:  # noqa: BLE001
            t_writer.close()
            return
        await _audit(actor, "proxy.connect", "%s %s" % (protocol, target),
                     {"protocol": protocol, "client_ip": client_ip})
        start = time.time()
        try:
            up, down = await pipe_streams(reader, writer, t_reader, t_writer)
        except Exception:  # noqa: BLE001
            up = down = 0
        await _audit(actor, "proxy.disconnect", "%s %s" % (protocol, target),
                     {"duration_seconds": round(time.time() - start, 1),
                      "bytes_up": up, "bytes_down": down, "reason": "closed"})
    finally:
        _release_slot(actor)
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


# ══════════════════════════════════════════════════════════════════
# HTTP CONNECT
# ══════════════════════════════════════════════════════════════════
def _parse_connect_target(line: str) -> Tuple[str, int]:
    """CONNECT <host>:<port> HTTP/1.x → (host, port)；支持 [v6]:port。"""
    parts = line.split()
    if len(parts) < 2 or parts[0].upper() != "CONNECT":
        raise ValueError("请求行无效")
    target = parts[1]
    if target.startswith("["):
        end = target.find("]")
        if end < 0:
            raise ValueError("目标地址括号未闭合")
        host = target[1:end]
        rest = target[end + 1:]
        if not rest.startswith(":"):
            raise ValueError("目标地址缺少端口")
        port_s = rest[1:]
    else:
        if target.count(":") != 1:
            raise ValueError("目标地址格式无效（应为 host:port）")
        host, _, port_s = target.partition(":")
    try:
        port = int(port_s)
    except ValueError:
        raise ValueError("目标端口无效")
    if not host or not (1 <= port <= 65535):
        raise ValueError("目标地址无效")
    return host, port


def _parse_basic_auth(header_block: bytes) -> Tuple[str, str]:
    """Proxy-Authorization: Basic base64(user:pass) → (user, pass)；无则 ("", "")。"""
    for raw_line in header_block.split(b"\r\n")[1:]:
        name, sep, value = raw_line.partition(b":")
        if not sep or name.strip().lower() != b"proxy-authorization":
            continue
        value = value.strip()
        if not value.lower().startswith(b"basic "):
            continue
        try:
            decoded = base64.b64decode(value[6:]).decode("utf-8", "replace")
        except (binascii.Error, ValueError):
            continue
        user, _, passwd = decoded.partition(":")
        return user, passwd
    return "", ""


async def _read_connect_header(reader, prefix: bytes) -> bytes:
    """读取 CONNECT 请求头到 \\r\\n\\r\\n（上限 CONNECT_MAX_HEADER）。"""
    buf = prefix
    while b"\r\n\r\n" not in buf:
        chunk = await asyncio.wait_for(reader.read(1024), HANDSHAKE_TIMEOUT)
        if not chunk:
            raise ValueError("连接在握手阶段被关闭")
        buf += chunk
        if len(buf) > CONNECT_MAX_HEADER:
            raise ValueError("请求头超过大小上限")
    return buf[:buf.index(b"\r\n\r\n") + 4]


async def handle_connect(reader, writer, buf: bytes, client_ip: str) -> None:
    """HTTP CONNECT 入口（buf 已含 b'CONNECT ' 前缀）。
    407 重试语义：无/错凭据回 407 保持连接，同一连接最多 3 次（兼容 connect.exe）。"""
    settings = load_settings()
    if not settings.get("proxy_enabled"):
        await _reject(writer, "http-connect", client_ip, "disabled",
                      http_status="HTTP/1.1 403 Forbidden",
                      body="TCP 代理功能已关闭")
        return
    prefix = buf
    for _attempt in range(3):
        try:
            raw = await _read_connect_header(reader, prefix)
            host, port = _parse_connect_target(
                raw.split(b"\r\n", 1)[0].decode("utf-8", "replace"))
        except (ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
            await _reject(writer, "http-connect", client_ip, "handshake_error",
                          http_status="HTTP/1.1 400 Bad Request",
                          body="请求解析失败：%s" % e)
            return
        prefix = b""
        username, password = _parse_basic_auth(raw)
        if not username:
            try:
                writer.write(
                    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                    b"Proxy-Authenticate: Basic realm=\"mock-server-proxy\"\r\n"
                    b"Content-Length: 0\r\n\r\n")
                await writer.drain()
            except Exception:  # noqa: BLE001
                return
            continue
        actor, reason = await _authenticate(username, password, client_ip)
        if reason == "limit_exceeded":
            await _reject(writer, "http-connect", client_ip, "limit_exceeded",
                          actor, "%s:%d" % (host, port),
                          http_status="HTTP/1.1 429 Too Many Requests")
            return
        if reason == "no_permission":
            await _reject(writer, "http-connect", client_ip, "no_permission",
                          actor, "%s:%d" % (host, port),
                          body="无代理使用权限（需「使用 Web 终端」权限）")
            return
        if reason:  # auth_failed → 407 允许客户端带凭据重试
            try:
                writer.write(
                    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                    b"Proxy-Authenticate: Basic realm=\"mock-server-proxy\"\r\n"
                    b"Content-Length: 0\r\n\r\n")
                await writer.drain()
            except Exception:  # noqa: BLE001
                return
            await _audit(actor or username, "proxy.reject", "",
                         {"result": reason, "client_ip": client_ip,
                          "target": "%s:%d" % (host, port)})
            continue
        # 认证通过 → 白名单 → 隧道
        allowed = whitelist_allows(settings.get("proxy_allowed_targets"), host, port)
        if not allowed:
            await _reject(writer, "http-connect", client_ip, "whitelist_denied",
                          actor, "%s:%d" % (host, port))
            return
        await _open_tunnel("http-connect", actor, client_ip, host, port,
                           reader, writer, b"HTTP/1.1 200 Connection Established\r\n\r\n")
        return
    try:
        writer.close()
    except Exception:  # noqa: BLE001
        pass


# ══════════════════════════════════════════════════════════════════
# SOCKS5（仅 CONNECT 命令；RFC1929 用户名口令认证）
# ══════════════════════════════════════════════════════════════════
async def handle_socks5(reader, writer, buf: bytes, client_ip: str) -> None:
    """SOCKS5 入口（buf 已含首字节 0x05）。"""
    settings = load_settings()
    if not settings.get("proxy_enabled"):
        try:
            writer.write(b"\x05\xff")
            await writer.drain()
        except Exception:  # noqa: BLE001
            pass
        await _audit("-", "proxy.reject", "socks5",
                     {"result": "disabled", "client_ip": client_ip})
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
        return
    try:
        nmethods = (await asyncio.wait_for(reader.readexactly(1),
                                           HANDSHAKE_TIMEOUT))[0]
        methods = await asyncio.wait_for(reader.readexactly(nmethods),
                                         HANDSHAKE_TIMEOUT)
        if 0x02 not in methods:
            writer.write(b"\x05\xff")
            await writer.drain()
            await _audit("-", "proxy.reject", "socks5",
                         {"result": "auth_required", "client_ip": client_ip})
            writer.close()
            return
        writer.write(b"\x05\x02")
        await writer.drain()
        # RFC1929 子协商：01 ULEN UNAME PLEN PASSWD
        head = await asyncio.wait_for(reader.readexactly(2), HANDSHAKE_TIMEOUT)
        ulen = head[1]
        uname = await asyncio.wait_for(reader.readexactly(ulen), HANDSHAKE_TIMEOUT)
        plen = (await asyncio.wait_for(reader.readexactly(1),
                                       HANDSHAKE_TIMEOUT))[0]
        passwd = await asyncio.wait_for(reader.readexactly(plen), HANDSHAKE_TIMEOUT)
        username = uname.decode("utf-8", "replace")
        actor, reason = await _authenticate(
            username, passwd.decode("utf-8", "replace"), client_ip)
        if reason == "no_permission":
            await _reject(writer, "socks5", client_ip, "no_permission",
                          actor, socks_rep=0x02)
            return
        if reason:  # auth_failed / limit_exceeded → 子协商失败
            writer.write(b"\x01\x01")
            await writer.drain()
            await _audit(actor or username, "proxy.reject", "socks5",
                         {"result": reason or "auth_failed", "client_ip": client_ip})
            writer.close()
            return
        writer.write(b"\x01\x00")
        await writer.drain()
        # 请求：VER CMD RSV ATYP DST.ADDR DST.PORT
        req = await asyncio.wait_for(reader.readexactly(4), HANDSHAKE_TIMEOUT)
        if req[0] != 0x05:
            raise ValueError("SOCKS 版本无效")
        if req[1] != 0x01:  # 仅 CONNECT
            await _reject(writer, "socks5", client_ip, "cmd_not_supported",
                          actor, socks_rep=0x07)
            return
        atyp = req[3]
        if atyp == 0x01:
            addr = await asyncio.wait_for(reader.readexactly(4), HANDSHAKE_TIMEOUT)
            host = ".".join(str(b) for b in addr)
        elif atyp == 0x03:
            ln = (await asyncio.wait_for(reader.readexactly(1),
                                         HANDSHAKE_TIMEOUT))[0]
            host = (await asyncio.wait_for(reader.readexactly(ln),
                                           HANDSHAKE_TIMEOUT)).decode("utf-8", "replace")
        elif atyp == 0x04:
            addr = await asyncio.wait_for(reader.readexactly(16), HANDSHAKE_TIMEOUT)
            host = str(ipaddress.ip_address(addr))
        else:
            await _reject(writer, "socks5", client_ip, "handshake_error",
                          actor, socks_rep=0x08)
            return
        port_raw = await asyncio.wait_for(reader.readexactly(2), HANDSHAKE_TIMEOUT)
        port = (port_raw[0] << 8) | port_raw[1]
        if not whitelist_allows(settings.get("proxy_allowed_targets"), host, port):
            await _reject(writer, "socks5", client_ip, "whitelist_denied",
                          actor, "%s:%d" % (host, port), socks_rep=0x02)
            return
        await _open_tunnel("socks5", actor, client_ip, host, port,
                           reader, writer,
                           bytes([0x05, 0x00, 0x00, 0x01]) + b"\x00" * 6)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError,
            asyncio.LimitOverrunError, ValueError) as e:
        logger.info("[proxy] SOCKS5 握手失败 %s: %s", client_ip, e)
        await _reject(writer, "socks5", client_ip, "handshake_error",
                      socks_rep=0x01)
    except Exception:  # noqa: BLE001
        logger.exception("[proxy] SOCKS5 处理异常 %s", client_ip)
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
