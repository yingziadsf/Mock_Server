# -*- coding: utf-8 -*-
"""时间服务协议类型（http / ntp / sntp）回归测试。
覆盖：NTP 地址解析、NTP 时间戳换算、probe 按类型分发（本地假 NTP/HTTP 服务
端到端）、异常应答（stratum 0 / 非 NTP / 短包 / 超时）、settings 类型钳制。
运行：python tests/test_time_service_types.py"""
import json
import os
import socket
import struct
import sys
import threading
import time

from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from services import time_client  # noqa: E402
from services.settings_store import _clamp, DEFAULT_SETTINGS  # noqa: E402

PASSED = []
FAILED = []


def check(name, ok, detail=""):
    if ok:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


# ── 测试辅助：本地假 NTP 服务器（UDP）────────────────────
NTP_EPOCH_DELTA = 2208988800


def unix_to_ntp_bytes(t):
    sec = int(t)
    frac = int((t - sec) * 4294967296.0)
    return struct.pack("!II", sec + NTP_EPOCH_DELTA, frac)


def start_fake_ntp(resp_builder):
    """启动假 NTP 服务器；resp_builder(request_bytes) -> 应答字节。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

    def serve():
        while True:
            try:
                data, addr = sock.recvfrom(512)
            except OSError:
                break
            try:
                sock.sendto(resp_builder(data), addr)
            except OSError:
                break

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return sock, port


def ntp_response(stratum=5, mode=4, ts2=None, ts3=None):
    """构造 48 字节 NTP 应答报文；ts2/ts3 为 Unix 时间戳（缺省=当前时间）。"""
    now = time.time()
    ts2 = now if ts2 is None else ts2
    ts3 = now if ts3 is None else ts3
    resp = bytearray(48)
    resp[0] = (0 << 6) | (4 << 3) | mode  # LI=0, VN=4, Mode
    resp[1] = stratum
    resp[32:40] = unix_to_ntp_bytes(ts2)
    resp[40:48] = unix_to_ntp_bytes(ts3)
    return bytes(resp)


# ── 测试辅助：本地假 HTTP 时间服务 ────────────────────────
def start_fake_http_time(server_epoch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({
                "status": "ok",
                "utc": "2026-01-01 00:00:00 UTC",
                "utc_epoch": server_epoch,
                "local": "2026-01-01 08:00:00",
                "iso": "2026-01-01T08:00:00",
                "timezone": "UTC",
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, port


if __name__ == "__main__":
    # ══════════ 1. NTP 地址解析 ══════════
    check("addr-host-default-port",
          time_client.parse_ntp_address("192.168.1.100") == ("192.168.1.100", 123),
          "r=%r" % (time_client.parse_ntp_address("192.168.1.100"),))
    check("addr-host-port",
          time_client.parse_ntp_address("ntp.example.com:1230") == ("ntp.example.com", 1230),
          "r=%r" % (time_client.parse_ntp_address("ntp.example.com:1230"),))
    check("addr-trim", time_client.parse_ntp_address("  pool.ntp.org ") == ("pool.ntp.org", 123))
    check("addr-ipv6-bracket",
          time_client.parse_ntp_address("[::1]:1123") == ("::1", 1123),
          "r=%r" % (time_client.parse_ntp_address("[::1]:1123"),))
    check("addr-ipv6-bracket-default",
          time_client.parse_ntp_address("[fe80::1]") == ("fe80::1", 123))
    for name, bad in (("addr-reject-scheme", "ntp://192.168.1.1"),
                      ("addr-reject-http", "http://192.168.1.1:9001"),
                      ("addr-reject-empty", ""),
                      ("addr-reject-bad-port", "192.168.1.1:abc"),
                      ("addr-reject-port-range", "192.168.1.1:70000"),
                      ("addr-reject-no-host", ":123"),
                      ("addr-reject-ipv6-no-bracket-right", "[::1:123")):
        try:
            r = time_client.parse_ntp_address(bad)
            check(name, False, "应抛 ValueError，却返回 %r" % (r,))
        except ValueError as e:
            check(name, bool(str(e)), "空错误信息")

    # ══════════ 2. NTP 时间戳换算 ══════════
    # 2026-01-01 00:00:00 UTC = 1767225600（Unix）；NTP 秒 = +2208988800
    raw = struct.pack("!II", 1767225600 + NTP_EPOCH_DELTA, 0x80000000)
    t = time_client._ntp_ts_to_unix(raw)
    check("ntp-ts-int-second", abs(t - 1767225600.5) < 1e-6, "t=%r" % t)
    raw2 = unix_to_ntp_bytes(1700000000.25)
    t2 = time_client._ntp_ts_to_unix(raw2)
    check("ntp-ts-roundtrip", abs(t2 - 1700000000.25) < 1e-3, "t2=%r" % t2)

    # ══════════ 3. probe：ntp / sntp 端到端（本地假 NTP 服务器）══════════
    fixed_offset = 0.5  # 服务器时间 = 本机时间 + 0.5s
    sock, port = start_fake_ntp(
        lambda req: ntp_response(ts2=time.time() + fixed_offset,
                                 ts3=time.time() + fixed_offset))
    for stype in ("ntp", "sntp"):
        r = time_client.probe(stype, "127.0.0.1:%d" % port, 3)
        ok = (r.get("ok") is True
              and abs(r.get("offset_seconds", 99) - fixed_offset) < 0.25
              and r.get("latency_ms", -1) >= 0
              and r.get("server_time") and r.get("error") is None)
        check("probe-%s-ok" % stype, ok, "r=%r" % (r,))
    sock.close()

    # ══════════ 4. probe：异常应答 ══════════
    sock0, port0 = start_fake_ntp(lambda req: ntp_response(stratum=0))
    r = time_client.probe("ntp", "127.0.0.1:%d" % port0, 3)
    check("probe-stratum0", r.get("ok") is False and "未同步" in (r.get("error") or ""),
          "r=%r" % (r,))
    sock0.close()

    sockm, portm = start_fake_ntp(lambda req: ntp_response(mode=3))
    r = time_client.probe("ntp", "127.0.0.1:%d" % portm, 3)
    check("probe-bad-mode", r.get("ok") is False and "NTP" in (r.get("error") or ""),
          "r=%r" % (r,))
    sockm.close()

    socks, ports = start_fake_ntp(lambda req: ntp_response()[:32])
    r = time_client.probe("ntp", "127.0.0.1:%d" % ports, 3)
    check("probe-short-pkt", r.get("ok") is False and "48" in (r.get("error") or ""),
          "r=%r" % (r,))
    socks.close()

    r = time_client.probe("ntp", "127.0.0.1:1", 0.5)  # UDP 无应答 → 超时
    check("probe-timeout", r.get("ok") is False and r.get("error"), "r=%r" % (r,))

    r = time_client.probe("ptp", "192.168.1.1", 1)  # 不支持的类型
    check("probe-unknown-type", r.get("ok") is False and "不支持" in (r.get("error") or ""),
          "r=%r" % (r,))

    # ══════════ 5. probe：http 端到端（本地假时间服务）══════════
    fixed_offset_h = -1.2
    server, hport = start_fake_http_time(time.time() + fixed_offset_h)
    r = time_client.probe("http", "http://127.0.0.1:%d" % hport, 3)
    ok = (r.get("ok") is True
          and abs(r.get("offset_seconds", 99) - fixed_offset_h) < 0.5
          and r.get("server_time") and r.get("error") is None)
    check("probe-http-ok", ok, "r=%r" % (r,))
    server.shutdown()

    r = time_client.probe("http", "http://127.0.0.1:1", 1)  # 端口无服务
    check("probe-http-fail", r.get("ok") is False and r.get("error"), "r=%r" % (r,))

    # ══════════ 6. settings：time_service_type 钳制 ══════════
    check("default-type-http", DEFAULT_SETTINGS.get("time_service_type") == "http")
    check("clamp-type-lower", _clamp("time_service_type", "NTP") == "ntp",
          "r=%r" % (_clamp("time_service_type", "NTP"),))
    check("clamp-type-valid", _clamp("time_service_type", "sntp") == "sntp")
    check("clamp-type-invalid", _clamp("time_service_type", "ptp") == "http",
          "r=%r" % (_clamp("time_service_type", "ptp"),))
    check("clamp-type-empty", _clamp("time_service_type", "") == "http")
    check("clamp-type-none", _clamp("time_service_type", None) == "http")

    # ── 汇总 ───────────────────────────────────────────────
    print("PASSED: %d" % len(PASSED))
    for n in PASSED:
        print("  ok  %s" % n)
    if FAILED:
        print("FAILED: %d" % len(FAILED))
        for n in FAILED:
            print("  FAIL %s" % n)
        sys.exit(1)
    print("ALL OK")
    sys.exit(0)
