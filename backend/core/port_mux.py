"""同端口 TCP 分流（方案 B）：HTTP CONNECT / SOCKS5 代理与 Web 服务共用一个端口。

在 socket 层按首字节嗅探分流：
  - b"\\x05"      → SOCKS5 代理（services/proxy_service）
  - b"CONNECT "  → HTTP CONNECT 代理（services/proxy_service）
  - 其余          → 原样管道转发给内部 uvicorn（FastAPI / WebSocket，0 字节修改）

架构：公网端口（config.HOST:config.PORT）由本模块监听；uvicorn 只绑
127.0.0.1 内部端口（__main__ bootstrap 预绑定后经 config.MUX_BACKEND_ADDR 传入）。
Web 流量经「客户端 ↔ mux ↔ loopback uvicorn」双跳，半关闭（EOF）会传播，
WebSocket 终端等长连接语义不受影响。

双跳副作用：uvicorn 看到的 peer 退化为 127.0.0.1，故 mux 登记
「loopback 源端口 → 真实客户端」映射，由 ClientIpScopeMiddleware 在 ASGI
层改写 scope["client"]（不注入字节），请求监控 / 登录限流 / 终端审计的
client_ip 保持真实值。

Python 3.7 兼容：不用 3.8+ 语法。
"""
import asyncio
import logging
import socket
import time
from typing import Dict, Optional, Tuple

logger = logging.getLogger("port_mux")

SNIFF_TIMEOUT = 10.0            # 首字节嗅探超时
TUNNEL_IDLE_TIMEOUT = 3600.0    # 管道双向读空闲超时（SSH keepalive 不会触发）
_WEB_CONNECT_RETRIES = 3        # 内部 uvicorn 未就绪时的有界重试（启动竞态）
_PEER_TTL = 300.0               # peer 映射陈旧清理阈值（秒）

# (loopback_ip, 源端口) -> (真实_ip, 真实_端口, 登记时戳)
_peer_map = {}  # type: Dict[Tuple[str, int], Tuple[str, int, float]]


def _register_peer(local_addr, real_peer) -> None:
    if not local_addr or not real_peer:
        return
    now = time.time()
    # 惰性 GC：插入时清理陈旧项，映射表不会无限增长
    stale = [k for k, v in _peer_map.items() if now - v[2] > _PEER_TTL]
    for k in stale:
        _peer_map.pop(k, None)
    _peer_map[(local_addr[0], local_addr[1])] = (
        real_peer[0], real_peer[1], now)


def _unregister_peer(local_addr) -> None:
    if local_addr:
        _peer_map.pop((local_addr[0], local_addr[1]), None)


def _lookup_real_peer(client) -> Optional[Tuple[str, int]]:
    if not client:
        return None
    entry = _peer_map.get((client[0], client[1]))
    return (entry[0], entry[1]) if entry else None


class ClientIpScopeMiddleware:
    """纯 ASGI 中间件：把经 mux 双跳后退化为 127.0.0.1 的 scope["client"]
    改写回真实客户端 (ip, port)。查不到映射时原样放行（直跑 uvicorn 场景）。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") in ("http", "websocket") and scope.get("client"):
            real = _lookup_real_peer(tuple(scope["client"]))
            if real:
                scope = dict(scope)
                scope["client"] = (real[0], real[1])
        await self.app(scope, receive, send)


def _half_close(writer) -> None:
    """把写半侧关掉（EOF 传播）。裸 socket shutdown 主路径最稳
    （Windows proactor 的 write_eof 行为不可赌），失败退回 write_eof。"""
    try:
        sock = writer.transport.get_extra_info("socket")
        if sock is not None:
            sock.shutdown(socket.SHUT_WR)
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        if writer.can_write_eof():
            writer.write_eof()
    except Exception:  # noqa: BLE001
        pass


async def _pump(src, dst) -> int:
    """单向搬运；EOF/空闲超时时对 dst 写半侧发 shutdown。返回搬运字节数。"""
    total = 0
    try:
        while True:
            try:
                data = await asyncio.wait_for(src.read(65536),
                                              TUNNEL_IDLE_TIMEOUT)
            except asyncio.TimeoutError:
                break
            if not data:
                break
            total += len(data)
            dst.write(data)
            await dst.drain()
    except Exception:  # noqa: BLE001 —— 任一端异常断开按 EOF 收尾
        pass
    _half_close(dst)
    return total


async def pipe_streams(r1, w1, r2, w2) -> Tuple[int, int]:
    """双向管道：返回 (r1→w2 字节数, r2→w1 字节数)。结束后两端写半侧均已关闭，
    调用方负责 close()。半关闭语义保证 WebSocket/SSH 会话收尾不挂死。"""
    n12, n21 = await asyncio.gather(_pump(r1, w2), _pump(r2, w1))
    return n12, n21


async def _web_path(reader, writer, buf: bytes, real_peer,
                    backend_addr) -> None:
    """非代理流量：原样转发给内部 uvicorn（嗅探缓冲首字节补回，0 修改）。"""
    upstream = None
    for i in range(_WEB_CONNECT_RETRIES):
        try:
            upstream = await asyncio.open_connection(
                backend_addr[0], backend_addr[1])
            break
        except OSError:
            if i == _WEB_CONNECT_RETRIES - 1:
                break
            await asyncio.sleep(0.1)
    if upstream is None:
        try:
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\n"
                         b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        except Exception:  # noqa: BLE001
            pass
        writer.close()
        return
    up_reader, up_writer = upstream
    local_addr = up_writer.get_extra_info("sockname")
    _register_peer(local_addr, real_peer)
    try:
        up_writer.write(buf)
        await up_writer.drain()
        await pipe_streams(reader, writer, up_reader, up_writer)
    except Exception:  # noqa: BLE001
        pass
    finally:
        _unregister_peer(local_addr)
        for w in (writer, up_writer):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass


def _make_handler(backend_addr):
    async def _handle(reader, writer):
        real_peer = writer.get_extra_info("peername") or ("", 0)
        client_ip = real_peer[0] if real_peer else ""
        try:
            try:
                first = await asyncio.wait_for(reader.read(1), SNIFF_TIMEOUT)
            except asyncio.TimeoutError:
                writer.close()
                return
            if not first:
                writer.close()
                return
            if first == b"\x05":
                # 延迟 import：core → services 反向依赖防循环
                from services import proxy_service
                await proxy_service.handle_socks5(reader, writer, first, client_ip)
            elif first == b"C":
                try:
                    more = await asyncio.wait_for(reader.readexactly(7),
                                                  SNIFF_TIMEOUT)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError):
                    writer.close()
                    return
                buf = first + more
                if buf == b"CONNECT ":
                    from services import proxy_service
                    await proxy_service.handle_connect(
                        reader, writer, buf, client_ip)
                else:
                    await _web_path(reader, writer, buf, real_peer, backend_addr)
            else:
                await _web_path(reader, writer, first, real_peer, backend_addr)
        except Exception:  # noqa: BLE001 —— 单连接异常不拖垮监听器
            logger.exception("[port_mux] 连接处理异常 %s", client_ip)
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass
    return _handle


async def start_mux(public_host, public_port, backend_addr):
    """启动同端口分流监听；端口被占/无权限时只告警并返回 None（Web 不受影响）。"""
    try:
        server = await asyncio.start_server(
            _make_handler(backend_addr), host=public_host, port=public_port)
    except OSError as e:
        logger.warning(
            "[port_mux] 同端口 TCP 代理监听失败 %s:%s（%s）；"
            "公网端口可能被残留旧进程占用，代理与外部 Web 访问均会受影响，"
            "请先 pkill 旧的 python main.py 进程再重启服务",
            public_host, public_port, e)
        return None
    logger.info("[port_mux] 同端口分流已启动 %s:%s → 127.0.0.1 内部 %s（HTTP "
                "CONNECT / SOCKS5 / Web）", public_host, public_port,
                backend_addr[1])
    return server


async def stop_mux(server) -> None:
    if server is None:
        return
    server.close()
    try:
        await server.wait_closed()
    except Exception:  # noqa: BLE001
        pass
