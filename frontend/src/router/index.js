import { createRouter, createWebHistory } from 'vue-router';
import { useAuthStore } from '@/store/auth';
import { useFeaturesStore } from '@/store/features';
import { message } from '@/utils/naive-discrete';
import { hasPermission, permissionTip } from '@/utils/permission';

const routes = [
  { path: '/login', component: () => import('@/pages/Login.vue'), meta: { transition: 'fade-slide', public: true } },
  // 强制改密页（S9）：must_change_password 账号登录后必须先改密
  { path: '/change-password', component: () => import('@/pages/ChangePassword.vue'), meta: { transition: 'fade-slide' } },
  // AdminLayout 是常驻父路由：切菜单只替换内容区子路由，
  // 侧边栏/顶栏不重挂载（不闪屏），侧边栏折叠状态也不会被重置。
  {
    path: '/',
    component: () => import('@/components/AdminLayout.vue'),
    children: [
      { path: '', redirect: '/rules' },
      { path: 'monitor', component: () => import('@/pages/Monitor.vue'), meta: { title: '请求监控', transition: 'fade' } },
      { path: 'rules', component: () => import('@/pages/Rules.vue'), meta: { title: '规则管理', transition: 'fade' } },
      { path: 'rules/create', component: () => import('@/pages/RuleEdit.vue'), meta: { title: '新建规则', transition: 'slide-right' } },
      // 规则详情（第二十九批）：无 rule:update 权限者从手机卡片点击进入的只读视图。
      // 与编辑页共用 RuleEdit.vue，靠 meta.readOnly 降级为「只能看不能改」；
      // 不挂 requiresPermissions，否则路由守卫会把只读用户弹回列表。
      {
        path: 'rules/view/:id',
        component: () => import('@/pages/RuleEdit.vue'),
        meta: { title: '规则详情', transition: 'slide-left', readOnly: true },
      },
      // 编辑已有规则 = rule:update 操作，无该权限者不该进到表单里再被后端拒绝；
      // 直接输 URL 会被守卫拦下并提示（列表页的编辑按钮也已同步禁用）。
      // 新建（/rules/create）不受限：后端 create 接口本身不要求权限。
      {
        path: 'rules/edit/:id',
        component: () => import('@/pages/RuleEdit.vue'),
        meta: { title: '编辑规则', transition: 'slide-left', requiresPermissions: ['rule:update'] },
      },
      // Web 终端（第四十五批）：terminal:use 权限才能进入；
      // 页面组件名 TerminalPage 被 AdminLayout keep-alive 缓存，切菜单不断线
      {
        path: 'terminal',
        component: () => import('@/pages/Terminal.vue'),
        meta: { title: '终端', transition: 'fade', requiresPermissions: ['terminal:use'] },
      },
      // 用户管理（第十五批）：拥有任一 user:* 权限才能进入
      {
        path: 'users',
        component: () => import('@/pages/Users.vue'),
        meta: { title: '用户管理', transition: 'fade', requiresPermissions: ['user:create', 'user:update', 'user:delete'] },
      },
      // 系统设置：监控刷新间隔、第三方包仓库（写接口挂 system:manage 权限码，
      // 包列表对 rule:update 也可见 —— 规则编辑自定义导入模式需要选包）
      {
        path: 'settings',
        component: () => import('@/pages/Settings.vue'),
        meta: { title: '系统设置', transition: 'fade', requiresPermissions: ['system:manage'] },
      },
    ],
  },
];

const router = createRouter({
  history: createWebHistory('/mock/mock_server/'),
  routes,
});

router.beforeEach(async (to, from, next) => {
  to.meta.transition = to.meta.transition || 'fade';
  const token = localStorage.getItem('access_token');
  if (!to.meta.public && !token) {
    next('/login');
    return;
  }
  if (to.path === '/login' && token) {
    next('/rules');
    return;
  }
  // 带 token 但用户信息未加载（刷新页面 / 直接输 URL）时先拉取 /me，
  // 侧边栏权限菜单与路由级权限判断都依赖它
  const authStore = useAuthStore();
  if (token && !authStore.user) {
    try {
      await authStore.fetchMe();
    } catch {
      // 401 由 request 拦截器统一处理（清 token + 跳登录）
      next('/login');
      return;
    }
  }
  // 强制改密（S9）：must_change_password 账号只能待在改密页
  if (authStore.user?.must_change_password && to.path !== '/change-password') {
    next('/change-password');
    return;
  }
  if (to.path === '/change-password' && authStore.user && !authStore.user.must_change_password) {
    // 已改过密还手动输 URL → 直接进主页
    next('/rules');
    return;
  }
  // 路由级权限：requiresPermissions 数组任一满足即可（OR 语义）。
  // 拦截时**必须给出提示**：静默 next('/rules') 会让用户只看到页面被弹回
  // 首页，误以为是链接失效或系统故障，无法判断是「权限不够」。
  if (to.meta.requiresPermissions && !hasPermission(to.meta.requiresPermissions)) {
    message.warning(`${permissionTip(to.meta.requiresPermissions)}，无法访问该页面`, {
      duration: 4000,
    });
    next('/rules');
    return;
  }
  // Web 终端总开关（系统设置 terminal_enabled）：关闭后菜单已隐藏，
  // 直接输 URL / 旧书签也要拦下并说明原因（后端 WS 侧同样复检）。
  if (to.path === '/terminal') {
    const features = useFeaturesStore();
    await features.load(true);
    if (!features.terminalEnabled) {
      message.warning('Web 终端已被管理员停用，无法访问该页面', { duration: 4000 });
      next('/rules');
      return;
    }
  }
  next();
});

export default router;
