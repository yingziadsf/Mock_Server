/* 统一的操作反馈入口（第十七批）
 *
 * 请求拦截器会对**网络层**错误直接提示（401 登录失效 / 403 权限不足，
 * 见 api/request.js），并在 Error 上打 `__notified` 标记；
 * 页面 catch 里改用 notifyError(e, '删除失败')，就不会出现
 * 「同一个错误被拦截器和页面各弹一次」的重复提示。
 *
 * 页面自有的业务文案（fallback）只在拦截器没提示过时使用，
 * 因为拦截器拿到的是后端 detail，信息比页面兜底文案更准确。
 */
import { message } from '@/utils/naive-discrete';

export function notifyError(e, fallback = '操作失败') {
  if (e && e.__notified) return;
  // e.message 可能是对象（如后端返回 JSON），强制转字符串防显示 "object"
  const raw = e && e.message;
  const msg = typeof raw === 'string' && raw.trim() ? raw : fallback;
  message.error(msg);
}
