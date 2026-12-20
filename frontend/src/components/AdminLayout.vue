<template>
  <div class="layout-container">
    <!-- 左列：通顶侧边栏（从视口顶部一直延伸到底部）。
         顶部一行 = 系统名称（品牌起点）+ 折叠/展开按钮（右上角），
         下方是主导航菜单；折叠按钮不再放在侧边栏底部。 -->
    <aside class="layout-sider" :class="{ 'is-collapsed': effectiveCollapsed }">
      <div class="sider-top">
        <div
          class="sider-brand"
          role="button"
          tabindex="0"
          aria-label="测试桩管理系统，返回首页"
          @click="onLogoClick"
          @keydown.enter.prevent="onLogoClick"
          @keydown.space.prevent="onLogoClick"
        >
          <img class="sider-brand-logo" :src="logoSrc" alt="" />
          <span class="sider-brand-name">测试桩管理系统</span>
        </div>
        <button
          type="button"
          class="sider-collapse-btn"
          :aria-label="effectiveCollapsed ? '展开侧边栏' : '收起侧边栏'"
          @click="toggleCollapse"
        >
          <!-- 折叠/展开图标：三条上下排列的横线（中线短），中线上带方向箭头。
               展开态：箭头在中线左侧、指向左（收起）；
               收起态：箭头在中线右侧、指向右（展开）。
               悬浮时三条横线从不同方向飞入归位，箭头随后跟进，总时长 < 1.5s。 -->
          <span class="collapse-icon" :class="{ 'is-collapsed': effectiveCollapsed }" aria-hidden="true">
            <span class="ci-line ci-line--top"></span>
            <span class="ci-line ci-line--mid"></span>
            <span class="ci-line ci-line--bottom"></span>
            <span class="ci-arrow"></span>
          </span>
        </button>
      </div>
      <!-- 主导航：与顶部品牌行留出一段呼吸间距，宽度由折叠状态驱动，
           n-menu 同步 collapsed 收成图标态。
           选中态采用「浮动背景条」：一条绝对定位的高亮层跟随当前激活菜单项
           的位置/高度做弹簧过渡，菜单项文字本身不位移、保持稳定；
           快速切换时仅更新目标位置，CSS transition 会从当前动画位置续接。 -->
      <div class="sider-nav" ref="siderNavRef">
        <div class="sider-active-indicator" :style="indicatorStyle" aria-hidden="true" />
        <n-menu
          :value="activeKey"
          :options="menuOptions"
          :collapsed="effectiveCollapsed"
          :collapsed-width="64"
          :collapsed-icon-size="22"
          :indent="20"
          @update:value="onMenuClick"
        />
      </div>
    </aside>
    <!-- 右列：顶栏（页面标题 + 用户区）+ 内容区 -->
    <div class="layout-main">
      <header class="layout-header">
        <span class="header-title">{{ title }}</span>
        <div class="header-user">
        <!-- 用户信息下拉面板：n-popover 触发 click 模式，面板内点击不关闭
             （popover 只在点击外部时收起），主题开关切换后面板保持展开，
             可连续预览日/夜两态；退出登录手动置 show=false 收起面板。
             raw 模式不套 popover 自带卡片样式，.user-menu 自带完整表面样式。 -->
        <n-popover
          trigger="click"
          placement="bottom-end"
          :show-arrow="false"
          raw
          :show="userMenuOpen"
          @update:show="userMenuOpen = $event"
        >
          <template #trigger>
            <button
              type="button"
              class="header-user-trigger"
              :class="{ 'is-open': userMenuOpen }"
              aria-haspopup="menu"
              :aria-expanded="userMenuOpen ? 'true' : 'false'"
              :aria-label="`用户菜单：${displayName}`"
            >
              <!-- 头像：上传了头像显示图片，否则用名称首词生成文字头像（avatarText） -->
              <span class="header-user-avatar" aria-hidden="true">
                <img v-if="avatarUrl" :src="avatarUrl" alt="" />
                <template v-else>{{ avatarFallback }}</template>
              </span>
              <span class="header-user-name">{{ displayName }}</span>
              <DownOutlined class="header-user-caret" aria-hidden="true" />
            </button>
          </template>
          <div class="user-menu" role="menu">
            <!-- 面板头：头像 + 用户名 + 角色说明 -->
            <div class="user-menu__header">
              <span class="user-menu__avatar" aria-hidden="true">
                <img v-if="avatarUrl" :src="avatarUrl" alt="" />
                <template v-else>{{ avatarFallback }}</template>
              </span>
              <span class="user-menu__meta">
                <span class="user-menu__name">{{ displayName }}</span>
                <span class="user-menu__role">{{ roleText }}</span>
              </span>
            </div>
            <div class="user-menu__split" aria-hidden="true"></div>
            <!-- 主题开关行：开关名称在前，插画开关在后 -->
            <div class="user-menu__row user-menu__row--theme">
              <span class="user-menu__row-label">日间 / 暗黑模式</span>
              <ThemeToggle />
            </div>
            <div class="user-menu__split" aria-hidden="true"></div>
            <!-- 退出登录：危险语义悬浮态 -->
            <button
              type="button"
              class="user-menu__row user-menu__logout"
              role="menuitem"
              @click="handleLogout"
            >
              <LogoutOutlined class="user-menu__logout-icon" aria-hidden="true" />
              <span>退出登录</span>
            </button>
          </div>
        </n-popover>
      </div>
      </header>
      <main class="layout-content" ref="contentRef">
        <!-- 内容区子路由过渡：切换菜单只换这里，布局与侧边栏保持不动。
             keep-alive 只缓存终端页（TerminalPage）：SSH 连接与 xterm
             滚动历史在切菜单后保留，其余页面维持原有的每次重建行为。 -->
        <Transition :name="route.meta.transition || 'fade'" mode="out-in" @before-enter="onPageBeforeEnter">
          <router-view v-slot="{ Component }">
            <keep-alive include="TerminalPage">
              <component :is="Component" :key="String(route.name ?? route.path)" />
            </keep-alive>
          </router-view>
        </Transition>
      </main>
      <!-- 手机档主导航：作为 .layout-main 的最后一个 flex 子项，
           不采用 position:fixed，规避 iOS 地址栏收缩与键盘弹出错位。 -->
      <MobileTabBar v-if="isMobile" :items="visibleItems" :active-key="activeKey" />
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch, nextTick, onMounted, onBeforeUnmount } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  DownOutlined,
  LogoutOutlined,
} from '@vicons/antd';
import { useAuthStore } from '@/store/auth';
import { useFeaturesStore } from '@/store/features';
import { avatarText } from '@/utils/avatar';
import ThemeToggle from '@/components/ThemeToggle.vue';
import MobileTabBar from '@/components/MobileTabBar.vue';
import { useViewport } from '@/composables/useViewport';
import { useMenuOptions, useNavItems } from '@/composables/useNavigation';

/* 品牌 Logo：与浏览器页签图标（favicon）同一张 SVG，走 base 前缀以适配
   子路径部署（/mock/mock_server/）。 */
const logoSrc = `${import.meta.env.BASE_URL}favicon.svg`;

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
/* 侧边栏折叠状态：持久化到 localStorage，切菜单/刷新页面都保持收起状态 */
const SIDEBAR_COLLAPSED_KEY = 'mock_server_sidebar_collapsed';
const collapsed = ref(localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === '1');
watch(collapsed, (val) => localStorage.setItem(SIDEBAR_COLLAPSED_KEY, val ? '1' : '0'));

/* 视口三档（第二十八批）：手机档隐藏侧栏、主导航交给底部 Tab；
   平板档保留双列外壳但侧栏默认收成 64px 图标态，用户仍可手动展开；
   桌面档维持原有折叠偏好。断点唯一源头在 composables/useViewport.js。 */
const { isMobile, isTablet } = useViewport();
const navItems = useNavItems();
/* mobileHide 项（终端）不进手机底部 Tab：小屏 + 软键盘体验受限，
   桌面侧栏不受影响；手机仍可通过 URL 直达终端页（页内有提示）。 */
const visibleItems = computed(() =>
  isMobile.value ? navItems.value.filter((item) => !item.mobileHide) : navItems.value
);
const menuOptions = useMenuOptions(visibleItems);
const tabletAutoCollapsed = ref(true);
watch(isTablet, (val) => { if (val) tabletAutoCollapsed.value = true; });
const effectiveCollapsed = computed(() =>
  collapsed.value || (isTablet.value && tabletAutoCollapsed.value)
);
function toggleCollapse() {
  if (isTablet.value) tabletAutoCollapsed.value = !tabletAutoCollapsed.value;
  else collapsed.value = !collapsed.value;
}
/* 用户下拉面板开合状态：退出登录时手动收起（popover 内点击不触发自动关闭） */
const userMenuOpen = ref(false);

/* 用户展示名：优先用户名称 display_name，未设置回退用户编码 username（登录账号） */
const displayName = computed(() =>
  authStore.user?.display_name || authStore.user?.username || '未登录'
);
/* 头像：上传了头像用图片，否则用名称首词生成文字头像（avatarText） */
const avatarUrl = computed(() => authStore.user?.avatar || '');
const avatarFallback = computed(() => avatarText(displayName.value));
/* 面板头角色说明：超管固定「超级管理员」，否则列出角色名，未绑定显示占位 */
const roleText = computed(() => {
  const u = authStore.user;
  if (!u) return '';
  if (u.is_superadmin) return '超级管理员';
  return u.roles?.length ? u.roles.join(' · ') : '未分配角色';
});

/* 顶栏页面标题：布局常驻后标题跟随子路由 meta.title 切换 */
const title = computed(() => route.meta.title || '');

const activeKey = computed(() => {
  if (route.path.startsWith('/rules')) return '/rules';
  if (route.path.startsWith('/terminal')) return '/terminal';
  if (route.path.startsWith('/users')) return '/users';
  if (route.path.startsWith('/settings')) return '/settings';
  return '/monitor';
});

/* 菜单数据与权限过滤收敛到 composables/useNavigation.js：
   桌面侧栏（menuOptions）与手机底部 Tab（navItems）共用同一份定义，
   避免两处权限口径漂移。 */

function onMenuClick(key) {
  router.push(key);
}

function onLogoClick() {
  router.push('/rules');
}

function handleLogout() {
  userMenuOpen.value = false;
  authStore.logout();
  router.push('/login');
}

/* 内容区滚动容器：换页动画前回到顶部，避免新页面带着旧页面的滚动位置 */
const contentRef = ref(null);
function onPageBeforeEnter() {
  if (contentRef.value) contentRef.value.scrollTop = 0;
}

/* ── 侧边栏选中态浮动背景条 ────────────────────────────────────────
   思路：不在菜单项本身上做 transform（会带动文字抖动），而是放一条
   绝对定位的高亮层，按激活项的 offsetTop / offsetHeight 定位。
   切换时只更新目标 top/height，CSS transition 从当前位置续接，
   快速连点也不会「跳回起点」。 */
const siderNavRef = ref(null);
const indicatorStyle = ref({ top: '0px', height: '0px', opacity: '0' });

function updateIndicator() {
  const nav = siderNavRef.value;
  if (!nav) return;
  // naive-ui 在菜单项根节点写入 data-key，直接命中激活项
  const item = nav.querySelector(`.n-menu-item[data-key="${activeKey.value}"]`);
  const target = item?.querySelector('.n-menu-item-content') || item;
  if (!target) {
    indicatorStyle.value = { ...indicatorStyle.value, opacity: '0' };
    return;
  }
  const navRect = nav.getBoundingClientRect();
  const tRect = target.getBoundingClientRect();
  indicatorStyle.value = {
    top: `${tRect.top - navRect.top + nav.scrollTop}px`,
    height: `${tRect.height}px`,
    opacity: '1',
  };
}

let resizeRaf = 0;
function onNavResize() {
  if (resizeRaf) cancelAnimationFrame(resizeRaf);
  resizeRaf = requestAnimationFrame(updateIndicator);
}

watch(activeKey, () => nextTick(updateIndicator));
watch(effectiveCollapsed, () => nextTick(updateIndicator));
watch(menuOptions, () => nextTick(updateIndicator));

onMounted(() => {
  nextTick(updateIndicator);
  window.addEventListener('resize', onNavResize);
  // 功能开关镜像（终端菜单可见性）：登录进布局即拉取一次；
  // 系统设置保存后经 features.applySettings 即时回写，无需刷新
  useFeaturesStore().load().catch(() => {});
});
onBeforeUnmount(() => {
  window.removeEventListener('resize', onNavResize);
  if (resizeRaf) cancelAnimationFrame(resizeRaf);
});
</script>
