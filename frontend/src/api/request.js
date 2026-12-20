import axios from 'axios';
import router from '@/router';
import { message } from '@/utils/naive-discrete';
import { clearSession, sessionEndedRecently } from '@/utils/session';
import { sealApiRequest, openApiEnvelope } from '@/utils/transport-crypto';

const request = axios.create({
  baseURL: '/mock/mock_server/api',
  timeout: 30000,
});

/* 请求拦截器：传输加密（口令 / token / 业务体全部密文化，
 * F12 网络面板与抓包工具只能看到密文，见 utils/transport-crypto.js）。
 * 明文 JWT 不再进 Authorization 头，改由 X-Enc-Token 携带密文；
 * multipart 上传（头像/第三方包）body 不加密，只加密 token 头。 */
request.interceptors.request.use(async (config) => {
  const token = localStorage.getItem('access_token') || '';
  const isFormData = typeof FormData !== 'undefined' && config.data instanceof FormData;
  const hasBody = !isFormData && config.data !== undefined && config.data !== null;
  const sealed = await sealApiRequest({
    body: hasBody ? config.data : undefined,
    token: token || undefined,
  });
  Object.assign(config.headers, sealed.headers);
  if (hasBody) {
    config.data = sealed.data;
    config.headers['Content-Type'] = 'application/json';
  }
  // aes_key 挂在 config 上供响应拦截器解密（同请求同 key）
  config.__encKey = sealed.key;
  return config;
});

/* 提示去重：多个并发请求同时撞 403 时只弹一条（同文案 1.2s 内合并） */
let lastToast = { text: '', at: 0 };
function toastOnce(text) {
  const now = Date.now();
  if (text === lastToast.text && now - lastToast.at < 1200) return;
  lastToast = { text, at: now };
  message.warning(text, { duration: 4000 });
}

/* 响应拦截器
 *   401 → 登录失效：清 Token + 跳登录页（登录接口自身的 401 是密码错误，
 *         交给登录页提示，这里不弹也不标记）。
 *         文案优先用后端 detail：后端按 X-Auth-Error 把「超过空闲时长被踢」
 *         与「到达会话绝对上限」区分成两句话（见 core/auth.expiry_error）。
 *         本地空闲计时器已经提示过的，5 秒内不再重复弹。
 *   403 → 权限不足：直接弹后端 detail（「没有权限：需要「删除规则」权限」），
 *         这是「无权限操作必有提示」的兜底：前端按钮禁用只是提前告知，
 *         权限可能在会话中被管理员改动，最终拦截点始终在后端。
 * 两类已提示的错误都在 Error 上打 __notified 标记，页面用
 * utils/notice.notifyError 处理时不会重复弹同一条。 */
request.interceptors.response.use(
  (response) => openApiEnvelope(response.config.__encKey, response.data, response.headers),
  (error) => {
    // 错误响应同样带信封（401 detail 等不能出明文），解密失败按原样处理
    if (error.response) {
      try {
        error.response.data = openApiEnvelope(
          error.response.config?.__encKey,
          error.response.data,
          error.response.headers
        );
      } catch {
        /* 保持 error.response.data 原样 */
      }
    }
    const status = error.response?.status;
    const detail = error.response?.data?.detail || error.response?.data?.error || error.message;
    const url = error.config?.url || '';
    const isLoginRequest = url.includes('/auth/login');
    const authError = error.response?.headers?.['x-auth-error'];
    let notified = false;

    if (status === 401 && !isLoginRequest) {
      clearSession();
      if (router.currentRoute.value.path !== '/login') {
        router.push('/login');
      }
      if (!sessionEndedRecently()) {
        toastOnce(authError ? detail : '登录已过期，请重新登录');
      }
      notified = true;
    } else if (status === 403) {
      toastOnce(detail || '没有权限执行该操作');
      notified = true;
    }

    const err = new Error(detail);
    err.status = status;
    err.__notified = notified;
    return Promise.reject(err);
  }
);

export default request;
