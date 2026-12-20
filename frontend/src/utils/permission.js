/* 权限判定与提示文案 —— 前端唯一的权限判定入口（第十七批）
 *
 * 背景：无权限操作此前存在两条「静默路径」——
 *   1. 路由守卫命中 meta.requiresPermissions 时直接 next('/rules')，
 *      用户只看到页面被弹回首页，不知道发生了什么；
 *   2. 后端 403 只在 request 拦截器里处理了 401（登录失效），
 *      规则页 handleToggle / handleDelete 这类没有 try/catch 的调用
 *      会变成未捕获的 Promise rejection，界面毫无反馈。
 *
 * 本模块集中解决两件事：
 *   - can(code)：统一的权限判定（超管兜底 + 数组 OR 语义）；
 *   - permissionTip(code)：与后端 core/auth.require_permission 完全同构的
 *     文案「没有权限：需要「删除规则」权限」。按钮 tooltip、路由拦截、
 *     全局 403 提示三处共用，避免同一个缺失在不同入口说法不一。
 *
 * permissions 数据源是 /auth/me 的 permissions 字段（超管由后端返回全集，
 * 但 terminal:use 须显式授予，见 backend/core/auth.NO_AUTO_GRANT），故前端
 * 判定与后端一致。但权限可能在会话中被管理员改动，前端禁用只是「提前告知」，
 * 真正的拦截始终由后端 403 负责（见 api/request.js）。
 */
import { computed, h } from 'vue';
import { useAuthStore } from '@/store/auth';
import { PERMISSION_LABELS } from '@/api';

/** 单个用户对象的权限判定（超管天然拥有全部权限，与后端同规则）。
 *  例外：terminal:use 不走超管兜底——admin 也须被显式授予才能用终端，
 *  与后端 core/auth.get_user_permissions（NO_AUTO_GRANT）口径一致。 */
function check(user, code) {
  const perms = user?.permissions || [];
  const codes = Array.isArray(code) ? code : [code];
  const bypass = !!user?.is_superadmin;
  return codes.some((c) =>
    c === 'terminal:use' ? perms.includes(c) : (bypass || perms.includes(c)));
}

/** 权限缺失时的统一提示文案；传数组表示「任一满足即可」 */
export function permissionTip(code) {
  const codes = Array.isArray(code) ? code : [code];
  const labels = codes.map((c) => PERMISSION_LABELS[c] || c).join('、');
  return `没有权限：需要「${labels}」权限`;
}

export function usePermission() {
  const authStore = useAuthStore();

  /** 当前用户有效权限集合 */
  const permissions = computed(() => authStore.user?.permissions || []);
  const isSuperadmin = computed(() => !!authStore.user?.is_superadmin);

  /** 立即求值：在 computed / render 中调用即获得响应式 */
  function has(code) {
    return check(authStore.user, code);
  }

  /** 返回 ComputedRef：模板中直接使用（自动解包），JS 中取 .value */
  const can = (code) => computed(() => has(code));

  return { permissions, isSuperadmin, has, can, tip: permissionTip };
}

/** setup 之外的即时判定（路由守卫用） */
export function hasPermission(code) {
  return check(useAuthStore().user, code);
}

/* render 场景（表格 columns[].render）的禁用控件包装。
 *
 * 为什么需要：naive 的 tooltip 靠监听 trigger 元素自身的 mouseenter 显示，
 * 而 disabled 的表单控件不派发任何鼠标事件（click / mouseenter 全被抑制），
 * 提示永远不会出现 —— 必须给控件外面包一个可交互的 span 当触发点。
 *
 * 有权限时**不包装**（原样返回），保证常态 DOM 与视觉零回归；
 * 模板场景请用 components/PermTip 组件（同一约定的组件化封装）。 */
export function wrapDisabled(disabled, node) {
  return disabled ? h('span', { class: 'perm-disabled-wrap' }, [node]) : node;
}
