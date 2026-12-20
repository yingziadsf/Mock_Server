"""传输层信封加密（RSA-OAEP + AES-GCM）

目的：登录口令、JWT、用户信息等敏感数据在传输链路上不出明文——
即使被 F12 网络面板 / 抓包工具截获，也只能看到密文。

线格式（前端 utils/transport-crypto.js 与本文件严格对齐）：
  请求：
    X-Enc-Key        base64(RSA-OAEP-SHA256(MGF1-SHA256, aes_key 32B))
    X-Enc-Token-Iv   base64(GCM nonce 12B)      ┐ token 专用，
    X-Enc-Token      base64(cipher‖tag 16B)     ┘ = AES-GCM(明文 JWT)
    X-Enc-Iv         base64(GCM nonce 12B)      ┐ body 专用（GET/DELETE 无 body 则缺省），
    body             {"payload": base64(cipher‖tag)} ┘ = AES-GCM(原 JSON 请求体)
    Authorization 头不再携带明文 token（由 X-Enc-Token 替代，服务端解密后回填）。
  响应（仅当请求带 X-Enc-Key 时）：
    X-Enc-Iv         base64(GCM nonce 12B)
    body             {"payload": base64(cipher‖tag)} = AES-GCM(原 JSON 响应)

安全性质：
  - 每请求一把随机 aes_key、每消息一个随机 nonce，AAD 区分 token/body/resp
    三种用途，杜绝 nonce 复用与跨用途重放；
  - 服务端不保存任何会话态（密钥随请求携带），无需改任何路由/鉴权代码；
  - 无 X-Enc-Key 的请求原样放行（兼容既有测试与运维脚本的明文调用）；
  - multipart 上传（头像/第三方包）body 不加密，只加密 token 头。

残余风险（交付说明中同步）：本方案防被动窃听/抓包，不防页面内主动 hook；
无 TLS 时公钥自举接口可被主动中间人替换。
"""
import asyncio
import base64
import json
import logging
from typing import Optional, Tuple

from Crypto.Cipher import AES, PKCS1_OAEP
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Random import get_random_bytes

from . import config

logger = logging.getLogger(__name__)

# 与 main.ADMIN_PREFIX 保持一致（避免反向依赖 main）
ADMIN_API_PREFIX = "/mock/mock_server/api"

# GCM 参数：key 32B / nonce 12B / tag 16B（tag 拼接在密文之后）
AES_KEY_LEN = 32
NONCE_LEN = 12
TAG_LEN = 16

# AAD 用途串：token / 请求体 / 响应体互不混用
AAD_TOKEN = b"token"
AAD_BODY = b"body"
AAD_RESP = b"resp"

RSA_KEY_FILE = config.DATA_DIR / "transport_rsa.pem"

_rsa_cache = []  # 单元素缓存（惰性初始化）


# ── RSA 密钥对（首启生成，私钥仅存服务端）────────────────────────────
def ensure_rsa_keypair() -> "RSA.RsaKey":
    if _rsa_cache:
        return _rsa_cache[0]
    if RSA_KEY_FILE.exists():
        key = RSA.import_key(RSA_KEY_FILE.read_bytes())
    else:
        key = RSA.generate(2048)
        RSA_KEY_FILE.write_bytes(key.export_key("PEM"))
        try:
            # 与 data/secret.key 同款收紧：POSIX 600；Windows icacls 限当前用户
            import os
            os.chmod(str(RSA_KEY_FILE), 0o600)
            if os.name == "nt":
                import subprocess
                subprocess.run(
                    ["icacls", str(RSA_KEY_FILE), "/inheritance:r",
                     "/grant:r", "%USERNAME%:F"],
                    capture_output=True, timeout=10)
        except Exception:
            pass
    _rsa_cache.append(key)
    return key


def public_key_pem() -> str:
    return ensure_rsa_keypair().publickey().export_key("PEM").decode("ascii")


def unwrap_aes_key(enc_key_b64: str) -> bytes:
    """RSA-OAEP-SHA256 解出请求自带的 aes_key；失败抛异常（调用方转 400）。"""
    plain = PKCS1_OAEP.new(
        ensure_rsa_keypair(), hashAlgo=SHA256
    ).decrypt(_b64d(enc_key_b64))
    if len(plain) != AES_KEY_LEN:
        raise ValueError("aes key length %d" % len(plain))
    return plain


# ── AES-GCM 信封（线格式：base64(nonce) + base64(cipher‖tag)）──────────
def seal(aes_key: bytes, plaintext: bytes, aad: bytes) -> Tuple[str, str]:
    """加密返回 (nonce_b64, blob_b64)，每调用一次换新随机 nonce。"""
    nonce = get_random_bytes(NONCE_LEN)
    cipher = AES.new(aes_key, AES.MODE_GCM, nonce=nonce)
    cipher.update(aad)
    ct, tag = cipher.encrypt_and_digest(plaintext)
    return _b64e(nonce), _b64e(ct + tag)


def open_sealed(aes_key: bytes, nonce_b64: str, blob_b64: str, aad: bytes) -> bytes:
    """解密并校验 GCM tag；key/nonce/tag/AAD 任一不符均抛异常。"""
    blob = _b64d(blob_b64)
    if len(blob) < TAG_LEN:
        raise ValueError("sealed blob too short")
    cipher = AES.new(aes_key, AES.MODE_GCM, nonce=_b64d(nonce_b64))
    cipher.update(aad)
    return cipher.decrypt_and_verify(blob[:-TAG_LEN], blob[-TAG_LEN:])


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


# ── 纯 ASGI 中间件 ─────────────────────────────────────────────────
class TransportCryptoMiddleware:
    """带 X-Enc-Key 的管理 API 请求：解密请求（含 token）→ 路由处理 → 加密 JSON 响应。

    纯 ASGI 实现（不用 BaseHTTPMiddleware）：改写 scope["headers"]（authorization
    回填明文 Bearer、content-length 重算）并替换 receive 重放解密后的 body，
    下游 AuthMiddleware / 各路由无需任何改动。

    receive 语义约束：替换后的 receive 首次给出完整请求体，之后必须挂起，
    直到响应完成才返回 http.disconnect——与 uvicorn 的真实 receive 一致。
    starlette 0.27 BaseHTTPMiddleware 的 listen_for_disconnect 用
    while True: await receive() 等断连，receive 若立即返回非 disconnect
    消息会让事件循环空转饿死（整服务冻结）。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        hdrs = {}
        for k, v in scope.get("headers", []):
            hdrs[k.lower()] = v
        # 只处理「管理 API + 携带信封密钥」的请求；mock 流量/静态资源直通
        if not (path.startswith(ADMIN_API_PREFIX) and b"x-enc-key" in hdrs):
            await self.app(scope, receive, send)
            return

        try:
            aes_key = unwrap_aes_key(hdrs[b"x-enc-key"].decode("ascii"))
        except Exception:
            await _send_plain_error(send, 400, "传输加密密钥解包失败")
            return

        # 1) token：X-Enc-Token → 明文 JWT
        jwt_token = None  # type: Optional[str]
        if b"x-enc-token" in hdrs:
            try:
                jwt_token = open_sealed(
                    aes_key,
                    hdrs.get(b"x-enc-token-iv", b"").decode("ascii"),
                    hdrs[b"x-enc-token"].decode("ascii"),
                    AAD_TOKEN,
                ).decode("utf-8")
            except Exception:
                await _send_sealed_error(send, aes_key, 400, "传输加密令牌解密失败")
                return

        # 2) body：带 X-Enc-Iv 即认为 JSON body 是 {"payload": ...} 信封；
        #    无 X-Enc-Iv（GET/DELETE/multipart 上传）body 原样放行
        body = await _read_body(receive)
        if b"x-enc-iv" in hdrs:
            try:
                wrapper = json.loads(body.decode("utf-8"))
                body = open_sealed(
                    aes_key, hdrs[b"x-enc-iv"].decode("ascii"),
                    wrapper["payload"], AAD_BODY)
            except Exception:
                await _send_sealed_error(send, aes_key, 400, "传输加密请求体解密失败")
                return

        # 3) 回填明文 Authorization + 重算 content-length，剥掉全部 x-enc-* 头
        new_headers = []
        for k, v in scope.get("headers", []):
            lk = k.lower()
            if lk in (b"x-enc-key", b"x-enc-token", b"x-enc-token-iv", b"x-enc-iv"):
                continue
            if lk == b"content-length":
                continue
            if lk == b"authorization" and jwt_token:
                continue
            new_headers.append((k, v))
        if jwt_token:
            new_headers.append((b"authorization", b"Bearer " + jwt_token.encode("utf-8")))
        new_headers.append((b"content-length", str(len(body)).encode("ascii")))
        scope["headers"] = new_headers

        # receive 语义必须与 uvicorn 一致：请求体一次性给出后挂起等断连，
        # 响应完成才回 http.disconnect。starlette 0.27 的 BaseHTTPMiddleware
        # listen_for_disconnect 是 while True: await receive()，若 receive 立即
        # 返回非 disconnect 消息且永不挂起，会让出不了事件循环，
        # 整个服务冻结（发布到 py37/starlette 0.27 环境后登录卡死的根因）。
        body_sent = {"done": False}
        response_done = asyncio.Event()

        async def replay():
            if not body_sent["done"]:
                body_sent["done"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            await response_done.wait()
            return {"type": "http.disconnect"}

        state = {"started": False, "passthrough": False, "start": None,
                 "chunks": [], "flushed": False}

        async def wrapped_send(message):
            mtype = message["type"]
            if mtype == "http.response.start":
                state["started"] = True
                ctype = _resp_header(message, b"content-type") or b""
                if b"application/json" in ctype:
                    state["start"] = message  # 缓冲，等 body 收齐后整体加密
                else:
                    state["passthrough"] = True
                    await send(message)
                return
            if mtype == "http.response.body":
                if state["passthrough"]:
                    await send(message)
                    if not message.get("more_body"):
                        state["flushed"] = True
                        response_done.set()
                    return
                state["chunks"].append(message.get("body", b""))
                if not message.get("more_body"):
                    await _flush_sealed(send, aes_key, state)
                    state["flushed"] = True
                    response_done.set()
                return
            await send(message)

        try:
            await self.app(scope, replay, wrapped_send)
        except Exception:
            logger.exception("TransportCrypto: 下游处理异常")
            if not state["flushed"]:
                # 外层 ServerErrorMiddleware 的 500 是明文——自己先发加密 500 兜住；
                # 已开始缓冲但未 flush 的场景也要兜，避免 downstream 挂死等响应
                await _send_sealed_error(send, aes_key, 500, "服务器内部错误")
            response_done.set()


async def _read_body(receive) -> bytes:
    chunks = []
    more = True
    while more:
        message = await receive()
        if message["type"] == "http.disconnect":
            break  # 客户端提前断连：uvicorn 此后重复回 disconnect，不能空转
        if message["type"] != "http.request":
            continue
        chunks.append(message.get("body", b""))
        more = message.get("more_body", False)
    return b"".join(chunks)


def _resp_header(start_message: dict, name: bytes) -> Optional[bytes]:
    for k, v in start_message.get("headers", []):
        if k.lower() == name:
            return v
    return None


async def _flush_sealed(send, aes_key: bytes, state: dict) -> None:
    """JSON 响应整体加密后发出：body → {"payload": ...}，重写 content-length。"""
    plain = b"".join(state["chunks"])
    nonce_b64, blob_b64 = seal(aes_key, plain, AAD_RESP)
    sealed = json.dumps({"payload": blob_b64}, ensure_ascii=False).encode("utf-8")

    start = state["start"]
    headers = []
    for k, v in start.get("headers", []):
        lk = k.lower()
        if lk in (b"content-length", b"transfer-encoding"):
            continue
        headers.append((k, v))
    headers.append((b"content-length", str(len(sealed)).encode("ascii")))
    headers.append((b"x-enc-iv", nonce_b64.encode("ascii")))

    await send({"type": "http.response.start", "status": start["status"],
                "headers": headers})
    await send({"type": "http.response.body", "body": sealed, "more_body": False})


async def _send_sealed_error(send, aes_key: bytes, status: int, detail: str) -> None:
    """加密错误响应（与正常响应同构，前端解密后照常读 detail）。"""
    state = {"start": {"status": status,
                       "headers": [(b"content-type", b"application/json")]},
             "chunks": [json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")]}
    await _flush_sealed(send, aes_key, state)


async def _send_plain_error(send, status: int, detail: str) -> None:
    """密钥解包失败时无法加密，只能回明文错误（不含任何敏感信息）。"""
    body = json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode("ascii"))]})
    await send({"type": "http.response.body", "body": body, "more_body": False})
