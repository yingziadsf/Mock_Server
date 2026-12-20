/**
 * 空闲会话管理（滑动窗口 + 空闲超时）
 *
 * 行为约定（与后端 core/auth.py 的会话模型配套）：
 *   1. 用户操作（鼠标 / 键盘 / 滚轮 / 触摸 / 滚动）→ 记录活动时刻；
 *      当 token 剩余寿命不足半个空闲窗口时，静默调用 POST /auth/refresh 续期，
 *      把 exp 顺延 —— 这就是「正在操作就自动延期」。
 *   2. 用户停手 → 不再续期，token 的 exp 自然到期。
 *      本地计时器在 min(最后活动 + 空闲超时, token.exp) 到点后清会话、跳登录页
 *      —— 这就是「停止操作之后再踢下线」，不提前告警，直接踢。
 *   3. 续期只能把 exp 推到「会话起始 + 绝对上限」（默认 24 小时），
 *      顶到上限后 Token 返回的 exp 不再前移，标记 refreshExhausted。
 *
 * 为什么不把续期挂在普通业务请求上：监控页每 3 秒轮询一次日志，若任意请求
 * 都续期，用户关掉显示器离开，会话也会被轮询永久续命，空闲超时形同虚设。
 * 续期因此只由本模块的活动心跳触发，与业务请求完全解耦。
 *
 * 跨标签页：活动时刻写入 localStorage 共享，任一标签页的操作都算「用户在操作」，
 * 避免后台标签页独自空闲把前台正在使用的会话踢掉。
 */
import { onBeforeUnmount, onMounted } from 'vue';
import { useRouter } from 'vue-router';
import { authApi } from '@/api';
import { useAuthStore } from '@/store/auth';
import { message } from '@/utils/naive-discrete';
import {
  clearSession,
  getIdleMs,
  getToken,
  installToken,
  markActivity,
  noteSessionEnded,
  readActivity,
  tokenExpMs,
} from '@/utils/session';

/* 真正代表「人在操作」的事件。全部用捕获阶段监听：
   Monaco 编辑器等组件会拦停冒泡，冒泡阶段监听会漏掉编辑器内的打字与滚动。 */
const ACTIVITY_EVENTS = [
  'mousemove',
  'mousedown',
  'pointerdown',
  'keydown',
  'wheel',
  'touchstart',
  'touchmove',
  'scroll',
  'click',
];

const TICK_MS = 1000;
/* 活动时刻写入 localStorage 的节流间隔（跨标签页同步用，无需高频） */
const ACTIVITY_WRITE_MS = 5000;
/* 两次续期的最大频率，防止在绝对上限附近反复打请求 */
const REFRESH_MIN_INTERVAL_MS = 20000;

export function useIdleSession() {
  const router = useRouter();
  const authStore = useAuthStore();

  let lastActivity = Date.now();
  let lastActivityWrite = 0;
  let lastRefreshAt = 0;
  let refreshExhausted = false;
  let hadToken = !!getToken();
  let tickTimer = null;

  /* 有 token 但没在登录页，说明会话已结束（另一标签页登出 / 本地过期） */
  function redirectToLogin() {
    if (router.currentRoute.value.path !== '/login') {
      router.push('/login');
    }
  }

  function endSession(notify) {
    clearSession();
    authStore.logout();
    if (notify) {
      noteSessionEnded(); // 抑制紧随其后的 401 重复弹窗
      message.warning(notify, { duration: 4000 });
    }
    redirectToLogin();
  }

  function touch(force = false) {
    const now = Date.now();
    lastActivity = now;
    if (force || now - lastActivityWrite > ACTIVITY_WRITE_MS) {
      lastActivityWrite = now;
      markActivity(now);
    }
  }

  function idleNoticeText() {
    const minutes = Math.round(getIdleMs() / 60000);
    return `超过 ${minutes} 分钟未操作，已自动退出登录`;
  }

  /* 活动心跳：仅在「用户确实还在操作」且「token 快到期」时续期 */
  async function maybeRefresh(now, exp) {
    if (refreshExhausted) return;
    if (now - lastRefreshAt < REFRESH_MIN_INTERVAL_MS) return;
    const idle = getIdleMs();
    if (exp - now > idle / 2) return; // 寿命还充裕，不打扰
    if (now - lastActivity > idle / 2) return; // 用户已停手，让它自然过期

    lastRefreshAt = now;
    try {
      const data = await authApi.refresh();
      const nextExp = tokenExpMs(data.access_token);
      installToken(data.access_token, data.idle_timeout);
      // 服务端给不出完整的空闲窗口 → 已顶到会话绝对上限，再续也无意义
      if (!nextExp || nextExp - Date.now() < getIdleMs()) refreshExhausted = true;
    } catch {
      // 401 由 request 拦截器统一收尾（清 token + 跳登录 + 提示）
    }
  }

  function tick() {
    const token = getToken();

    if (!token) {
      if (hadToken) {
        hadToken = false;
        redirectToLogin(); // 会话已在别处结束，此处静默跟随
      }
      return;
    }

    if (!hadToken) {
      // 登录 / 换账号：重置活动基线，否则基线还停在页面打开时刻会立刻被判定空闲
      hadToken = true;
      lastActivityWrite = 0;
      touch(true);
    }

    const now = Date.now();
    const shared = readActivity();
    if (shared > lastActivity) lastActivity = shared; // 别的标签页在操作

    const exp = tokenExpMs(token);
    const deadline = Math.min(
      lastActivity + getIdleMs(),
      exp > 0 ? exp : Number.POSITIVE_INFINITY
    );

    if (now >= deadline) {
      endSession(
        refreshExhausted ? '登录已超过最长有效期，请重新登录' : idleNoticeText()
      );
      return;
    }

    if (exp > 0) maybeRefresh(now, exp);
  }

  /* 回到前台立即结算一次：后台标签页的定时器会被浏览器降到约每分钟一次，
     不主动结算会让「切回来还是登录态」的假象多停留几十秒 */
  function onVisibilityChange() {
    if (!document.hidden) tick();
  }

  function touchHandler() {
    touch();
  }

  onMounted(() => {
    ACTIVITY_EVENTS.forEach((name) =>
      document.addEventListener(name, touchHandler, { capture: true, passive: true })
    );
    document.addEventListener('visibilitychange', onVisibilityChange);
    if (getToken()) touch(true); // 页面加载本身算一次操作
    tickTimer = setInterval(tick, TICK_MS);
  });

  onBeforeUnmount(() => {
    ACTIVITY_EVENTS.forEach((name) =>
      document.removeEventListener(name, touchHandler, { capture: true })
    );
    document.removeEventListener('visibilitychange', onVisibilityChange);
    if (tickTimer) clearInterval(tickTimer);
    tickTimer = null;
  });

  return { kickNow: (reason) => endSession(reason) };
}

export default useIdleSession;
