"""终端凭据静态加密（AES-256-GCM）。

Web 终端保存的 SSH 密码 / 私钥 / 私钥口令属于高敏凭据，入库前必须加密：
  - 密钥派生自 JWT_SECRET（SHA-256，加用途盐），不另存第二把密钥文件；
    data/secret.key 或 MOCK_JWT_SECRET 的既有保护（600 权限）直接复用。
  - 线格式：``sb1:`` + base64(nonce 12B ‖ cipher ‖ tag 16B)，AAD 固定用途串。
  - 注意：JWT_SECRET 变更会使存量凭据不可解（与 token 失效同源），
    此时用户需重新编辑会话填写凭据——接口层把解密失败归一为「凭据失效」提示。

Python 3.7 兼容：pycryptodome 已在 requirements（传输加密同款依赖）。
"""
import base64
import hashlib

from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes

from . import config

_PREFIX = "sb1:"
_AAD = b"terminal-secret"
_NONCE_LEN = 12
_TAG_LEN = 16


def _key() -> bytes:
    """32B AES 密钥：SHA-256(用途盐 + JWT_SECRET)。"""
    return hashlib.sha256(
        ("mock-terminal-secret-box:" + config.JWT_SECRET).encode("utf-8")
    ).digest()


def encrypt_secret(plain: str) -> str:
    """明文凭据 → 密文字符串（每次调用换新随机 nonce）。"""
    nonce = get_random_bytes(_NONCE_LEN)
    cipher = AES.new(_key(), AES.MODE_GCM, nonce=nonce)
    cipher.update(_AAD)
    ct, tag = cipher.encrypt_and_digest(plain.encode("utf-8"))
    return _PREFIX + base64.b64encode(nonce + ct + tag).decode("ascii")


def decrypt_secret(blob: str) -> str:
    """密文 → 明文；格式 / tag / 密钥任一不符抛 ValueError（调用方转友好提示）。"""
    if not isinstance(blob, str) or not blob.startswith(_PREFIX):
        raise ValueError("凭据密文格式无效")
    try:
        raw = base64.b64decode(blob[len(_PREFIX):].encode("ascii"))
    except Exception:
        raise ValueError("凭据密文编码无效")
    if len(raw) < _NONCE_LEN + _TAG_LEN:
        raise ValueError("凭据密文长度无效")
    nonce = raw[:_NONCE_LEN]
    ct, tag = raw[_NONCE_LEN:-_TAG_LEN], raw[-_TAG_LEN:]
    cipher = AES.new(_key(), AES.MODE_GCM, nonce=nonce)
    cipher.update(_AAD)
    try:
        return cipher.decrypt_and_verify(ct, tag).decode("utf-8")
    except Exception:
        # GCM tag 校验失败：密钥已变更或数据被篡改
        raise ValueError("凭据解密失败（密钥可能已变更），请重新编辑会话填写凭据")