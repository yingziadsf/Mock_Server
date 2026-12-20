<template>
  <n-config-provider
    :locale="zhCN"
    :date-locale="dateZhCN"
    :theme="naiveTheme"
    :theme-overrides="naiveThemeOverrides"
  >
    <!-- 顶层只按「顶级路由」分组换页（登录/改密/管理布局三者互切），
         管理布局内部切菜单由 AdminLayout 内的子 router-view 做过渡，
         布局本身不重建 → 侧边栏/顶栏不闪、折叠状态不丢 -->
    <Transition :name="$route.meta.transition || 'fade'" mode="out-in">
      <router-view v-slot="{ Component }">
        <component :is="Component" :key="String($route.matched[0]?.path ?? '')" />
      </router-view>
    </Transition>
  </n-config-provider>
</template>

<script setup>
import { onMounted, onBeforeUnmount } from 'vue';
import { zhCN, dateZhCN } from 'naive-ui';
import { triggerRipple } from '@/utils/ripple';
import { useTheme } from '@/composables/useTheme';
import { useNaiveTheme } from '@/composables/naive-theme';
import { useIdleSession } from '@/composables/useIdleSession';

// 主题解析结果同时驱动两件事：
//  1. tokens.css 的 [data-theme='dark'] 令牌翻转（useTheme 内部维护）；
//  2. naive-ui 的 darkTheme 基础算法（本组件）。
// 两者缺一不可：前者管自绘样式与表面色令牌，后者管 naive 内部的
// 遮罩透明度、滚动条、骨架屏渐变等派生视觉。
const { resolved } = useTheme();
const { naiveTheme, naiveThemeOverrides } = useNaiveTheme();
void resolved;

// 空闲会话守卫挂在根组件：登录页也在其覆盖范围内，登录后无需重新挂载即可生效
useIdleSession();

// 全局按钮涟漪效果（捕获阶段，覆盖所有 n-button）
function onGlobalClick(event) {
  const btn = event.target.closest('.n-button');
  if (btn) triggerRipple({ clientX: event.clientX, clientY: event.clientY, currentTarget: btn });
}

onMounted(() => document.addEventListener('click', onGlobalClick, true));
onBeforeUnmount(() => document.removeEventListener('click', onGlobalClick, true));
</script>
