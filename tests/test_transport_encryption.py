# -*- coding: utf-8 -*-
"""传输加密冒烟（信封往返 + 原始字节不出明文）。
对已启动的服务（默认 127.0.0.1:5000）跑 HTTP 断言：
  1. 公钥自举接口可取、无私钥泄漏；
  2. 信封登录/取用户信息功能正确，且**原始响应字节**不含明文口令、
     JWT、用户名/权限等用户信息（F12/抓包看到的就是这些字节）；
  3. 无 X-Enc-Key 的明文调用仍然兼容（既有测试/运维脚本不受影响）；
  4. 密文被篡改 → 400；密钥解包失败 → 400。
用法：python tests/test_transport_encryption.py [port]"""
import base64
import http.client
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))

from Crypto.Cipher import PKCS1_OAEP
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Random import get_random_bytes

from core.transport_crypto import AAD_BODY, AAD_TOKEN, open_sealed, seal

HOST = "127.0.0.1"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5000
API = "/mock/mock_server/api"
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
    else:
        FAILED.append("%s -> %s" % (name, detail))


def raw_req(method, path, headers=None, body=None):
    """原始 HTTP 请求：返回 (status, 响应头 dict, 响应原始字节)。"""
    conn = http.client.HTTPConnection(HOST, PORT, timeout=20)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = dict((k.lower(), v) for k, v in resp.getheaders())
        return resp.status, hdrs, raw
    finally:
        conn.close()


def envelope(pub_pem, body=None, token=None):
    """按前端 utils/transport-crypto.js 的线格式打包请求。"""
    aes_key = get_random_bytes(32)
    enc_key = base64.b64encode(PKCS1_OAEP.new(
        RSA.import_key(pub_pem), hashAlgo=SHA256).encrypt(aes_key)).decode("ascii")
    headers = {"X-Enc-Key": enc_key}
    data = None
    if token is not None:
        iv, blob = seal(aes_key, token.encode("utf-8"), AAD_TOKEN)
        headers["X-Enc-Token-Iv"] = iv
        headers["X-Enc-Token"] = blob
    if body is not None:
        iv, blob = seal(aes_key, json.dumps(body).encode("utf-8"), AAD_BODY)
        headers["X-Enc-Iv"] = iv
        headers["Content-Type"] = "application/json"
        data = json.dumps({"payload": blob}).encode("utf-8")
    return aes_key, headers, data


def open_resp(aes_key, hdrs, raw):
    wrapper = json.loads(raw.decode("utf-8"))
    return json.loads(open_sealed(
        aes_key, hdrs["x-enc-iv"], wrapper["payload"], b"resp").decode("utf-8"))


def main():
    # ── 1. 公钥自举（明文，仅含公开信息）─────────────────────────
    st, hdrs, raw = raw_req("GET", API + "/auth/crypto-key")
    pem = ""
    try:
        pem = json.loads(raw.decode("utf-8")).get("public_key_pem", "")
    except Exception:
        pass
    check("crypto-key-200", st == 200, "st=%s" % st)
    check("crypto-key-pem", pem.startswith("-----BEGIN PUBLIC KEY-----"), pem[:80])
    check("crypto-key-no-private", b"PRIVATE KEY" not in raw, "")

    # ── 2. 信封登录：功能正确 + 原始字节无明文口令/token ──────────
    body = {"username": "admin", "password": "admin123"}
    key, headers, data = envelope(pem, body=body)
    check("login-req-no-plaintext", b"admin123" not in data, "")
    st, hdrs, raw = raw_req("POST", API + "/auth/login", headers, data)
    check("enc-login-200", st == 200, "st=%s raw=%s" % (st, raw[:200]))
    check("enc-login-raw-no-password", b"admin123" not in raw, "")
    check("enc-login-raw-no-password-key", b'"password"' not in raw, "")
    check("enc-login-raw-no-token-key", b'"access_token"' not in raw, "")
    check("enc-login-raw-no-username-key", b'"username"' not in raw, "")
    check("enc-login-sealed-body", json.loads(raw.decode("utf-8")).keys() == {"payload"},
          raw[:120])
    login = open_resp(key, hdrs, raw) if st == 200 else {}
    token = login.get("access_token", "")
    check("enc-login-roundtrip", bool(token) and "must_change_password" in login,
          str(list(login)))
    check("enc-login-raw-no-jwt", not token or token.encode("utf-8") not in raw, "")

    # ── 3. 信封取用户信息：原始字节无明文用户信息 ─────────────────
    if token:
        key2, headers2, _ = envelope(pem, token=token)
        st, hdrs2, raw2 = raw_req("GET", API + "/auth/me", headers2)
        check("enc-me-200", st == 200, "st=%s raw=%s" % (st, raw2[:200]))
        me = open_resp(key2, hdrs2, raw2) if st == 200 else {}
        check("enc-me-roundtrip", me.get("username") == "admin", str(me)[:200])
        check("enc-me-raw-no-userinfo",
              b'"username"' not in raw2 and b'"permissions"' not in raw2
              and b'"display_name"' not in raw2, raw2[:120])
        check("enc-me-raw-no-jwt", token.encode("utf-8") not in raw2, "")
        check("enc-me-raw-no-auth-header", b"Bearer" not in raw2, "")

    # ── 4. 明文调用兼容（既有测试/运维脚本不受影响）──────────────
    data_plain = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        "http://%s:%s%s/auth/login" % (HOST, PORT, API),
        data=data_plain, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            plain_login = json.loads(resp.read().decode("utf-8") or "{}")
            st_plain = resp.status
    except urllib.error.HTTPError as e:
        st_plain, plain_login = e.code, {}
    check("plain-login-compat", st_plain == 200 and plain_login.get("access_token"),
          "st=%s" % st_plain)

    # ── 5. 篡改密文 → 400（响应仍加密）──────────────────────────
    key3, headers3, data3 = envelope(pem, body={"username": "admin", "password": "x" * 8})
    wrapper = json.loads(data3.decode("utf-8"))
    payload = wrapper["payload"]
    flipped = ("A" if payload[len(payload) // 2] != "A" else "B")
    wrapper["payload"] = payload[:len(payload) // 2] + flipped + payload[len(payload) // 2 + 1:]
    tampered = json.dumps(wrapper).encode("utf-8")
    st, hdrs3, raw3 = raw_req("POST", API + "/auth/login", headers3, tampered)
    check("tamper-400", st == 400, "st=%s" % st)
    if st == 400:
        detail = open_resp(key3, hdrs3, raw3).get("detail", "")
        check("tamper-encrypted-error", "解密失败" in detail, detail)
        check("tamper-raw-no-detail", b'"detail"' not in raw3, raw3[:120])

    # ── 6. 坏密钥包 → 明文 400（不含敏感信息）────────────────────
    key4, headers4, data4 = envelope(pem, body={"username": "admin", "password": "y" * 8})
    headers4["X-Enc-Key"] = base64.b64encode(b"not-an-rsa-ciphertext" * 20).decode("ascii")
    st, hdrs4, raw4 = raw_req("POST", API + "/auth/login", headers4, data4)
    check("bad-key-400", st == 400, "st=%s" % st)

    # ── 7. 加密 token 无效 → 401，错误响应也不出明文 ─────────────
    key5, headers5, _ = envelope(pem, token="bad-token")
    st, hdrs5, raw5 = raw_req("GET", API + "/auth/me", headers5)
    check("bad-token-401", st == 401, "st=%s" % st)
    check("bad-token-raw-no-detail", b'"detail"' not in raw5, raw5[:120])
    if st == 401 and "x-enc-iv" in hdrs5:
        detail5 = open_resp(key5, hdrs5, raw5).get("detail", "")
        check("bad-token-encrypted-error", bool(detail5), detail5)

    # ── 8. multipart 上传：token 头加密、文件体直通、响应仍密文 ──
    if token:
        me_id = me.get("id")
        if me_id is None:  # 前面 me 未取到时兜底再取一次
            key_m, headers_m, _ = envelope(pem, token=token)
            st_m, hdrs_m, raw_m = raw_req("GET", API + "/auth/me", headers_m)
            me_id = open_resp(key_m, hdrs_m, raw_m).get("id") if st_m == 200 else None
        if me_id is not None:
            png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                   b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
                   b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
            boundary = "----encTestBoundary42"
            mp = (b"--" + boundary.encode() + b"\r\n"
                  b'Content-Disposition: form-data; name="file"; filename="t.png"\r\n'
                  b"Content-Type: image/png\r\n\r\n" + png + b"\r\n"
                  b"--" + boundary.encode() + b"--\r\n")
            key6, headers6, _ = envelope(pem, token=token)
            headers6["Content-Type"] = "multipart/form-data; boundary=" + boundary
            st, hdrs6, raw6 = raw_req(
                "POST", "%s/users/%s/avatar" % (API, me_id), headers6, mp)
            check("multipart-upload-200", st == 200, "st=%s raw=%s" % (st, raw6[:200]))
            check("multipart-req-token-sealed",
                  b"Bearer" not in json.dumps(headers6).encode("utf-8"), "")
            check("multipart-resp-sealed",
                  json.loads(raw6.decode("utf-8")).keys() == {"payload"}, raw6[:120])
            check("multipart-raw-no-avatar-url",
                  b"avatar" not in raw6 and b".png" not in raw6, raw6[:120])
            if st == 200:
                up = open_resp(key6, hdrs6, raw6)
                check("multipart-roundtrip", bool(up.get("avatar")), str(up)[:200])
            # 清理：删除刚上传的头像
            key7, headers7, _ = envelope(pem, token=token)
            raw_req("DELETE", "%s/users/%s/avatar" % (API, me_id), headers7)

    # ── 汇总 ────────────────────────────────────────────────────
    for name in PASSED:
        print("PASS", name)
    for item in FAILED:
        print("FAIL", item)
    print("PASSED=%d FAILED=%d" % (len(PASSED), len(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
