/**
 * 传输层信封加密（与 backend/core/transport_crypto.py 的线格式严格对齐）
 *
 * 目的：登录口令、JWT、用户信息在传输链路上不出明文——F12 网络面板 /
 * 抓包工具只能看到密文（HTTPS 也做不到这一点，DevTools 显示的是解密后内容）。
 *
 * 线格式：
 *   X-Enc-Key        base64(RSA-OAEP-SHA256(MGF1-SHA256, aes_key 32B))
 *   X-Enc-Token-Iv / X-Enc-Token   AES-GCM 加密后的 JWT（Authorization 头不再出现明文 token）
 *   X-Enc-Iv + body {"payload": base64(cipher‖tag)}   AES-GCM 加密后的 JSON 请求体
 *   响应同构：X-Enc-Iv + body {"payload": ...}（用同一 aes_key）
 *
 * 为什么不用 WebCrypto：内网 http 非 secure context，crypto.subtle 不可用；
 * 只用 crypto.getRandomValues（任何上下文都可用）+ node-forge 纯 JS 实现。
 * 每请求换新 aes_key、每消息换新随机 12B nonce，AAD 区分 token/body/resp。
 */
import axios from 'axios';
import forge from 'node-forge';

const KEY_URL = '/mock/mock_server/api/auth/crypto-key';
const AAD_TOKEN = 'token';
const AAD_BODY = 'body';
const AAD_RESP = 'resp';
const NONCE_LEN = 12;
const TAG_LEN = 16;

let pubKeyPromise = null;

/** 拉取并缓存服务端 RSA 公钥（免认证自举接口） */
function ensurePubKey() {
  if (!pubKeyPromise) {
    pubKeyPromise = axios
      .get(KEY_URL)
      .then((res) => forge.pki.publicKeyFromPem(res.data.public_key_pem))
      .catch((e) => {
        pubKeyPromise = null;
        throw e;
      });
  }
  return pubKeyPromise;
}

/** 随机字节 → forge 二进制串（getRandomValues 在非 secure context 下也可用） */
function randomBytes(n) {
  const buf = new Uint8Array(n);
  crypto.getRandomValues(buf);
  let out = '';
  for (let i = 0; i < n; i += 1) out += String.fromCharCode(buf[i]);
  return out;
}

function aesGcmSeal(key, plaintextBytes, aad) {
  const iv = randomBytes(NONCE_LEN);
  const cipher = forge.cipher.createCipher('AES-GCM', key);
  cipher.start({ iv, additionalData: aad, tagLength: TAG_LEN * 8 });
  cipher.update(forge.util.createBuffer(plaintextBytes));
  cipher.finish();
  const sealed = cipher.output.getBytes() + cipher.mode.tag.getBytes();
  return { iv: forge.util.encode64(iv), payload: forge.util.encode64(sealed) };
}

function aesGcmOpen(key, ivB64, payloadB64, aad) {
  const sealed = forge.util.decode64(payloadB64);
  if (sealed.length <= TAG_LEN) throw new Error('传输加密数据格式错误');
  const tag = sealed.slice(sealed.length - TAG_LEN);
  const ct = sealed.slice(0, sealed.length - TAG_LEN);
  const decipher = forge.cipher.createDecipher('AES-GCM', key);
  decipher.start({
    iv: forge.util.decode64(ivB64),
    additionalData: aad,
    tagLength: TAG_LEN * 8,
    tag: forge.util.createBuffer(tag),
  });
  decipher.update(forge.util.createBuffer(ct));
  if (!decipher.finish()) throw new Error('传输加密数据校验失败');
  return decipher.output.getBytes();
}

/**
 * 打包一次 API 请求。
 * @param {object} opts
 * @param {*}      [opts.body]  JSON 请求体（对象）；缺省表示无 body（GET/DELETE/multipart）
 * @param {string} [opts.token] 明文 JWT；缺省表示未登录（登录请求）
 * @returns {{key: string, headers: object, data: object|undefined}}
 *          key 供响应用同一 aes_key 解密（挂在 axios config 上）
 */
export async function sealApiRequest({ body, token } = {}) {
  const key = randomBytes(32);
  const pub = await ensurePubKey();
  const headers = {
    'X-Enc-Key': forge.util.encode64(
      pub.encrypt(key, 'RSA-OAEP', {
        md: forge.md.sha256.create(),
        mgf1: { md: forge.md.sha256.create() },
      })
    ),
  };
  if (token) {
    const sealedToken = aesGcmSeal(key, forge.util.encodeUtf8(token), AAD_TOKEN);
    headers['X-Enc-Token-Iv'] = sealedToken.iv;
    headers['X-Enc-Token'] = sealedToken.payload;
  }
  let data;
  if (body !== undefined && body !== null) {
    const sealedBody = aesGcmSeal(key, forge.util.encodeUtf8(JSON.stringify(body)), AAD_BODY);
    headers['X-Enc-Iv'] = sealedBody.iv;
    data = { payload: sealedBody.payload };
  }
  return { key, headers, data };
}

/**
 * 解开响应信封。response 未加密（如 crypto-key 自举、静态资源）时原样返回。
 * @param {string} key        请求时生成的 aes_key（axios config.__encKey）
 * @param {*}      data       响应 JSON（应形如 {payload: "..."}）
 * @param {object} headers    响应头（取 x-enc-iv）
 */
export function openApiEnvelope(key, data, headers) {
  const iv = headers && (headers['x-enc-iv'] || headers['X-Enc-Iv']);
  if (!key || !iv || !data || typeof data.payload !== 'string') return data;
  const plain = aesGcmOpen(key, iv, data.payload, AAD_RESP);
  return JSON.parse(forge.util.decodeUtf8(plain));
}

/**
 * Web 终端 WS 鉴权帧的 token 信封（与 HTTP X-Enc-Token 同款线格式）。
 * WS 不走 axios 拦截器，auth / auth_refresh 帧用本函数把 JWT 密文化，
 * 服务端 api/terminal.py 用 unwrap_aes_key + open_sealed(AAD_TOKEN) 解包。
 * @param {string} token 明文 JWT
 * @returns {Promise<{enc_key: string, token_iv: string, token: string}>}
 */
export async function sealWsToken(token) {
  const key = randomBytes(32);
  const pub = await ensurePubKey();
  const sealed = aesGcmSeal(key, forge.util.encodeUtf8(token), AAD_TOKEN);
  return {
    enc_key: forge.util.encode64(
      pub.encrypt(key, 'RSA-OAEP', {
        md: forge.md.sha256.create(),
        mgf1: { md: forge.md.sha256.create() },
      })
    ),
    token_iv: sealed.iv,
    token: sealed.payload,
  };
}
