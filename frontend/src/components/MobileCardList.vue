<template>
  <!-- 第三十二批 · 手机档列表容器（表格的替代形态）
       职责：空态 / 卡片流 / 触底无限加载 / 「同时只展开一张」的受控状态。
       字段渲染与操作按钮由各页面经 card / actions 具名插槽提供，
       容器不绑定任何业务模型，Rules / Monitor / Users 三页共用。

       无限滚动：底部 sentinel 进入视口（含 120px 预加载边距）即 emit load-more，
       父级拉下一页并追加；hasMore=false 时显示「已加载全部」，
       failed=true 时显示「加载失败，点击重试」。不再有上一页/下一页导航。 -->
  <div class="mobile-card-list">
    <n-empty v-if="!items.length && !loading" :description="emptyText" class="mobile-card-list__empty">
      <template v-if="$slots['empty-extra']" #extra><slot name="empty-extra" /></template>
    </n-empty>

    <template v-else>
      <SwipeCard
        v-for="(item, index) in items"
        :key="keyOf(item, index)"
        :open="openKey === keyOf(item, index)"
        :actions-width="actionsWidth"
        :show-more="showMore"
        :aria-label="cardLabel(item)"
        @update:open="(val) => onOpenChange(keyOf(item, index), val)"
        @activate="emit('activate', item)"
      >
        <template #default><slot name="card" :item="item" :index="index" /></template>
        <template #actions><slot name="actions" :item="item" :index="index" /></template>
      </SwipeCard>

      <div
        ref="sentinelRef"
        class="mobile-card-list__sentinel"
        :class="{ 'is-clickable': failed && !loading }"
        @click="onSentinelClick"
      >
        <template v-if="loading">
          <n-spin size="small" />
          <span>加载中…</span>
        </template>
        <span v-else-if="failed" class="mobile-card-list__sentinel-err">加载失败，点击重试</span>
        <span v-else-if="hasMore">上拉加载更多</span>
        <span v-else-if="items.length">已加载全部</span>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, watch, onMounted, onBeforeUnmount } from 'vue';
import { NEmpty, NSpin } from 'naive-ui';
import SwipeCard from '@/components/SwipeCard.vue';

const props = defineProps({
  items: { type: Array, required: true },
  itemKey: { type: [String, Function], default: 'id' },
  emptyText: { type: String, default: '暂无数据' },
  actionsWidth: { type: Number, default: 192 },
  showMore: { type: Boolean, default: true },
  loading: { type: Boolean, default: false },
  hasMore: { type: Boolean, default: false },
  failed: { type: Boolean, default: false },
  cardLabel: { type: Function, default: () => '查看详情' },
});
const emit = defineEmits(['activate', 'load-more']);

const openKey = ref(null);
const sentinelRef = ref(null);
let observer = null;
/* 去重：一次加载期间 IntersectionObserver 可能因 rootMargin 多次回调，
   用 pending 挡住，等父级 loading 翻转（loadMore 完成）后再放行。 */
let pending = false;

function keyOf(item, index) {
  if (typeof props.itemKey === 'function') return props.itemKey(item);
  return item?.[props.itemKey] ?? index;
}

function onOpenChange(key, val) {
  openKey.value = val ? key : null;
}

function maybeLoadMore() {
  if (pending || props.failed || !props.hasMore || props.loading) return;
  pending = true;
  emit('load-more');
}

function onSentinelClick() {
  if (props.failed && !props.loading) emit('load-more');
}

watch(
  () => props.loading,
  (v) => { if (!v) pending = false; }
);

onMounted(() => {
  if (sentinelRef.value && 'IntersectionObserver' in window) {
    observer = new IntersectionObserver(
      (entries) => { for (const e of entries) if (e.isIntersecting) maybeLoadMore(); },
      { rootMargin: '120px 0px' }
    );
    observer.observe(sentinelRef.value);
  }
});

onBeforeUnmount(() => {
  observer?.disconnect();
  observer = null;
});
</script>
