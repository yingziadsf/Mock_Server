/* ══════════════════════════════════════════════════════════════════
   主导航 · 单一数据源（第二十八批 · 移动端适配）

   桌面侧边栏的 n-menu 与手机底部 Tab 共用同一份菜单定义和同一套权限口径，
   避免两处各自判断「用户管理 / 系统设置」是否可见而逐渐漂移。
   权限码唯一源头仍是后端 core/permissions.py，这里只做前端可见性过滤。
   ══════════════════════════════════════════════════════════════════ */
import { computed, h } from 'vue';
import { NIcon } from 'naive-ui';
import {
  ApartmentOutlined,
  CodeOutlined,
  DashboardOutlined,
  SettingOutlined,
  TeamOutlined,
} from '@vicons/antd';
import { useAuthStore } from '@/store/auth';
import { useFeaturesStore } from '@/store/features';

/* permission 字段是过滤策略标记，不是权限码本身：
   user     → 拥有任一 user:* 权限（与路由 requiresPermissions 同口径）
   system   → 拥有 system:manage
   terminal → 拥有 terminal:use 且系统设置 terminal_enabled 开启（Web 终端）
   mobileHide=true 的项不进手机底部 Tab（终端在小屏上体验受限，
   仍可通过 URL 直达，页面内有提示）。 */
export const NAV_ITEMS = [
  { label: '规则管理', key: '/rules', icon: ApartmentOutlined },
  { label: '请求监控', key: '/monitor', icon: DashboardOutlined },
  { label: '终端', key: '/terminal', icon: CodeOutlined, permission: 'terminal', mobileHide: true },
  { label: '用户管理', key: '/users', icon: TeamOutlined, permission: 'user' },
  { label: '系统设置', key: '/settings', icon: SettingOutlined, permission: 'system' },
];

/* n-menu 的 icon 需要 render 函数（包一层 NIcon 提供尺寸语义）；
   底部 Tab 则直接把 icon 组件交给 <n-icon :component>，两种消费形态
   共用同一份 NAV_ITEMS，不各写一份菜单。 */
export function renderMenuIcon(Icon) {
  return () => h(NIcon, null, { default: () => h(Icon) });
}

export function useNavItems() {
  const authStore = useAuthStore();
  const features = useFeaturesStore();
  return computed(() => {
    const perms = authStore.user?.permissions || [];
    const canManageUsers = perms.some((p) => p.startsWith('user:'));
    const canManageSystem = perms.includes('system:manage');
    // 终端菜单 = 权限 + 系统设置总开关双重条件：管理员关闭 Web 终端后
    // 菜单立即消失（features store 由 AdminLayout 拉取、设置保存后回写）
    const canUseTerminal = perms.includes('terminal:use') && features.terminalEnabled;
    return NAV_ITEMS.filter((item) => {
      if (item.permission === 'user') return canManageUsers;
      if (item.permission === 'system') return canManageSystem;
      if (item.permission === 'terminal') return canUseTerminal;
      return true;
    });
  });
}

/** itemsOverride：手机档传入过滤掉 mobileHide 项的列表（AdminLayout） */
export function useMenuOptions(itemsOverride) {
  const items = itemsOverride || useNavItems();
  return computed(() =>
    items.value.map((item) => ({
      label: item.label,
      key: item.key,
      icon: renderMenuIcon(item.icon),
    }))
  );
}
