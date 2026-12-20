<template>
  <!-- 手机档主导航（≤767px）：4 个主模块常驻底部，符合拇指操作逻辑。
       作为 .layout-main 的最后一个 flex 子项，不用 position:fixed，
       规避 iOS 地址栏收缩 / 键盘弹出时的错位；安全区由自身 padding 承担。
       导航语义用 nav + aria-current，而非 tablist —— 切换的是路由页面，
       不是同一容器内的 tabpanel。 -->
  <nav class="mobile-tabbar" aria-label="主导航">
    <button
      v-for="item in items"
      :key="item.key"
      type="button"
      class="mobile-tabbar__item"
      :class="{ 'is-active': item.key === activeKey }"
      :aria-current="item.key === activeKey ? 'page' : undefined"
      @click="onSelect(item.key)"
    >
      <n-icon class="mobile-tabbar__icon" :component="item.icon" :size="22" />
      <span class="mobile-tabbar__label">{{ item.label }}</span>
    </button>
  </nav>
</template>

<script setup>
import { NIcon } from 'naive-ui';
import { useRouter } from 'vue-router';

defineProps({
  items: { type: Array, required: true },
  activeKey: { type: String, required: true },
});

const router = useRouter();
function onSelect(key) {
  router.push(key);
}
</script>
