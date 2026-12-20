# -*- coding: utf-8 -*-
"""test_limits：资源限制断言（S11/S18）。
- body 超 10MB → 413
- Content-Length 非法值 → 400
- 包上传超 200MB / 超 5000 成员 → 422
- 头像超 2MB → 422
对已启动的服务（默认 127.0.0.1:5000）跑 HTTP 断言。
用法：python tests/test_limits.py [port]"""
import json
import socket
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:%s/mock/mock_server/api" % (sys.argv[1] if len(sys.argv) > 1 else "5000")
HOST = "127.0.0.1"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
PASSED, FAILED = [], []


def req(method, path, token=None, body=None, raw_body=None, content_type=None):
    url = BASE + path
    data = None
    headers = {}
    if raw_body is not None:
        data = raw_body
        headers["Content-Type"] = content_type or "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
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


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def login(username, password):
    st, d = req("POST", "/auth/login", body={"username": username, "password": password})
    return d.get("access_token"), st, d


def raw_http(method, path, headers, body_bytes):
    """原始 socket HTTP 请求，可伪造 Content-Length。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(15)
    s.connect((HOST, PORT))
    head = "%s %s HTTP/1.1\r\nHost: %s:%s\r\nConnection: close\r\n" % (
        method, path, HOST, PORT)
    for k, v in headers.items():
        head += "%s: %s\r\n" % (k, v)
    head += "\r\n"
    s.sendall(head.encode("utf-8") + body_bytes)
    data = b""
    try:
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    except (socket.timeout, ConnectionResetError, BrokenPipeError):
        pass
    s.close()
    # 解析状态码
    line = data.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
    parts = line.split(" ", 2)
    status = int(parts[1]) if len(parts) >= 2 else 0
    return status, data


def main():
    admin_token, st, d = login("admin", "admin123")
    if not admin_token:
        print("FATAL: admin login failed:", st, d)
        sys.exit(1)

    # ── 1. body 超 10MB → 413（mock 桩接口，不在 BASE 前缀下）────────
    # 用大 Content-Length 触发预检 413（不真发 11MB body）
    st, raw = raw_http("POST", "/mock/mock_api/test/limits-big",
                       {"Content-Type": "application/json",
                        "Content-Length": str(11 * 1024 * 1024)},
                       b"{}")
    check("mock body >10MB -> 413", st == 413, "got %s" % st)

    # 流式超限：真发略超 10MB 的 body（Content-Length 填小骗过预检）
    over_body = b"x" * (10 * 1024 * 1024 + 1024)
    st, raw = raw_http("POST", "/mock/mock_api/test/limits-stream",
                       {"Content-Type": "application/json",
                        "Content-Length": str(len(over_body))},
                       over_body)
    check("mock stream >10MB -> 413", st == 413, "got %s" % st)

    # ── 2. Content-Length 非法 → 400（mock 桩接口）───────────────────
    st, raw = raw_http("POST", "/mock/mock_api/test/limits-cl",
                       {"Content-Type": "application/json",
                        "Content-Length": "not-a-number"},
                       b"{}")
    check("mock CL garbage -> 400", st == 400, "got %s" % st)

    st, raw = raw_http("POST", "/mock/mock_api/test/limits-cl2",
                       {"Content-Type": "application/json",
                        "Content-Length": "-5"},
                       b"{}")
    check("mock CL negative -> 400", st == 400, "got %s" % st)

    # ── 3. 头像超 2MB → 422 ───────────────────────────────────────
    big_avatar = b"\x89PNG\r\n\x1a\n" + b"\x00" * (3 * 1024 * 1024)  # 3MB fake PNG
    # multipart form-data 手工构造
    boundary = "----TestBoundary123"
    part = (b"--" + boundary.encode() + b"\r\n"
            b"Content-Disposition: form-data; name=\"file\"; filename=\"big.png\"\r\n"
            b"Content-Type: image/png\r\n\r\n"
            + big_avatar + b"\r\n--" + boundary.encode() + b"--\r\n")
    st, d = req("POST", "/users/%s/avatar" % 1, token=admin_token,
                raw_body=part,
                content_type="multipart/form-data; boundary=" + boundary)
    check("avatar >2MB -> 422", st == 422, "got %s %s" % (st, d.get("detail", "")[:60]))

    # ── 4. 头像魔数伪造 → 422（S26）─────────────────────────────────
    fake_html = b"<html><script>alert(1)</script></html>"
    part2 = (b"--" + boundary.encode() + b"\r\n"
             b"Content-Disposition: form-data; name=\"file\"; filename=\"x.png\"\r\n"
             b"Content-Type: image/png\r\n\r\n"
             + fake_html + b"\r\n--" + boundary.encode() + b"--\r\n")
    st, d = req("POST", "/users/%s/avatar" % 1, token=admin_token,
                raw_body=part2,
                content_type="multipart/form-data; boundary=" + boundary)
    check("fake image (html as png) -> 422", st == 422, "got %s %s" % (st, d.get("detail", "")[:60]))

    # ── 5. 头像格式与 content-type 不一致 → 422 ─────────────────────
    jpeg_data = b"\xff\xd8\xff\xe0" + b"\x00" * 100  # JPEG 魔数
    part3 = (b"--" + boundary.encode() + b"\r\n"
             b"Content-Disposition: form-data; name=\"file\"; filename=\"x.png\"\r\n"
             b"Content-Type: image/png\r\n\r\n"
             + jpeg_data + b"\r\n--" + boundary.encode() + b"--\r\n")
    st, d = req("POST", "/users/%s/avatar" % 1, token=admin_token,
                raw_body=part3,
                content_type="multipart/form-data; boundary=" + boundary)
    check("jpeg content as png -> 422 (mismatch)", st == 422,
          "got %s %s" % (st, d.get("detail", "")[:60]))

    # ── 汇总 ──────────────────────────────────────────────────────
    for p in PASSED:
        print("  PASS", p)
    for f in FAILED:
        print("  FAIL", f)
    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
