/**
 * 会话存储 / token 解析（滑动窗口 + 空闲超时）
 *
 * 数据源仍是 localStorage，保持与既有实现一致（刷新页面不掉登录）：
 *   access_token           当前 token（其 exp 即「最后一次操作 + 空闲超时」）
 *   session_idle_seconds   空闲超时秒数，后端随登录/续期响应下发（唯一源头）
 *   session_last_activity  最后一次活动时刻（毫秒），跨标签页共享
 *
 * Token payload：{ sub, iat, sat, exp }
 *   sat = 会话起始时刻，exp = min(iat + 空闲超时, sat + 绝对上限)。
 *   本地不做任何推算，只读 exp —— 服务端与浏览器永远同一口径。
 */

const TOKEN_KEY = 'access_token';
const IDLE_KEY = 'session_idle_seconds';
const ACTIVITY_KEY = 'session_last_activity';

/* 后端未下发时的兜底，与 core/config.py 的 JWT_IDLE_MINUTES 默认值保持一致 */
const DEFAULT_IDLE_SECONDS = 300;

/* 本地已就「会话结束」提示过的时间戳：用于抑制紧随其后的 401 重复弹窗
   （空闲踢出时，本地计时器与在途轮询的 401 几乎同时到达） */
let sessionEndedAt = 0;

function b64UrlToJson(segment) {
  const pad = segment.length % 4 === 0 ? '' : '='.repeat(4 - (segment.length % 4));
  const b64 = (segment + pad).replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(b64);
  const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
  return JSON.parse(new TextDecoder().decode(bytes));
}

/** 解析 JWT payload（不验签，仅取 exp/sat）。失败返回 null */
export function decodeToken(token) {
  if (!token || typeof token !== 'string') return null;
  const parts = token.split('.');
  if (parts.length !== 3) return null;
  try {
    return b64UrlToJson(parts[1]);
  } catch {
    return null;
  }
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}

/** token 过期时刻（毫秒时间戳）；无法解析返回 0 */
export function tokenExpMs(token = getToken()) {
  const payload = decodeToken(token);
  return payload && payload.exp ? payload.exp * 1000 : 0;
}

/** 会话起始时刻（毫秒时间戳），用于识别是否已顶到会话绝对上限 */
export function sessionStartMs(token = getToken()) {
  const payload = decodeToken(token);
  if (!payload) return 0;
  const sat = payload.sat || payload.iat;
  return sat ? sat * 1000 : 0;
}

/** 空闲超时毫秒数（以后端下发为准） */
export function getIdleMs() {
  const seconds = Number(localStorage.getItem(IDLE_KEY));
  const valid = Number.isFinite(seconds) && seconds > 0 ? seconds : DEFAULT_IDLE_SECONDS;
  return valid * 1000;
}

/**
 * 安装后端下发的 token。
 *
 * force=true 用于登录：无条件覆盖，开启全新会话。
 * force=false 用于心跳续期：只在「新 token 过期更晚」时覆盖 —— 并发请求或
 * 心跳的响应可能乱序到达，晚到但 exp 更早的 token 必须丢弃，否则会把刚
 * 续上的会话又缩回去，表现为随机掉线。
 *
 * @returns {boolean} 是否实际写入
 */
export function installToken(token, idleSeconds, force = false) {
  if (!token) return false;
  if (idleSeconds > 0) localStorage.setItem(IDLE_KEY, String(idleSeconds));
  const next = tokenExpMs(token);
  const current = force ? 0 : tokenExpMs();
  if (!next || next <= current) return false;
  localStorage.setItem(TOKEN_KEY, token);
  /* token 变更广播：Web 终端等长连接组件据此同步新 token
     （心跳续期只写 localStorage，不经过 Pinia，watch store 感知不到） */
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('mock-token-installed'));
  }
  return true;
}

export function markActivity(timestamp = Date.now()) {
  localStorage.setItem(ACTIVITY_KEY, String(timestamp));
}

export function readActivity() {
  return Number(localStorage.getItem(ACTIVITY_KEY)) || 0;
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(IDLE_KEY);
  localStorage.removeItem(ACTIVITY_KEY);
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('mock-token-cleared'));
  }
}

/** 本地已处理过会话结束（清 token + 跳登录 + 提示） */
export function noteSessionEnded() {
  sessionEndedAt = Date.now();
}

export function sessionEndedRecently(withinMs = 5000) {
  return Date.now() - sessionEndedAt < withinMs;
}
