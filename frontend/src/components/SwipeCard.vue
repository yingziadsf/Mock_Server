<template>
  <!-- 第二十九批 · 移动端列表卡片容器（可左滑露出操作区）
       结构：.swipe-card 裁剪溢出 → 右侧绝对定位操作区 → 上层 surface 平移。
       手势只处理横向：纵向滚动交还浏览器（touch-action: pan-y），
       避免列表页在手机上「滑不动」。

       无障碍：手势不能是唯一入口。surface 是键盘可聚焦的按钮语义，
       右侧常驻 44px「更多操作」按钮可展开同一组操作（WCAG 2.1.1）。 -->
  <div
    class="swipe-card"
    :class="{ 'is-open': open }"
    :style="{ '--swipe-w': '-' + actionsWidth + 'px' }"
  >
    <div
      class="swipe-card__actions"
      :style="{ width: actionsWidth + 'px' }"
      :aria-hidden="open ? undefined : 'true'"
      :inert="open ? undefined : ''"
      @click="emit('update:open', false)"
    >
      <slot name="actions" />
    </div>

    <div
      ref="surfaceRef"
      class="swipe-card__surface"
      :class="{ 'is-dragging': dragging }"
      role="button"
      tabindex="0"
      :aria-label="ariaLabel"
      :aria-expanded="open"
      @click="onSurfaceClick"
      @keydown.enter.prevent="onKeyActivate"
      @keydown.space.prevent="onKeyActivate"
      @touchstart.passive="onTouchStart"
      @touchmove="onTouchMove"
      @touchend="onTouchEnd"
      @touchcancel="onTouchEnd"
    >
      <div class="swipe-card__body"><slot /></div>
      <button
        v-if="swipeable && showMore"
        type="button"
        class="swipe-card__more"
        :aria-label="open ? '收起操作' : '展开操作'"
        :aria-expanded="open"
        @click.stop="toggleOpen"
        @keydown.stop
      >
        <span class="swipe-card__dots" aria-hidden="true"><i></i><i></i><i></i></span>
      </button>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue';

const props = defineProps({
  /** 受控展开状态：由父级列表统一管理，保证同时只有一张卡片展开 */
  open: { type: Boolean, default: false },
  /** 操作区宽度（px）。与 tokens.css --swipe-action-width 保持一致 */
  actionsWidth: { type: Number, default: 192 },
  ariaLabel: { type: String, default: '查看详情' },
  /** 是否渲染右侧「更多操作」三点按钮（手势的无障碍等价入口）。
   *  false 时仅保留左滑手势露出操作区——移动卡片点击即进详情，三点冗余，默认隐藏更干净。 */
  showMore: { type: Boolean, default: true },
});
const emit = defineEmits(['update:open', 'activate']);

const surfaceRef = ref(null);
const dragging = ref(false);
const offset = ref(0);

let startX = 0;
let startY = 0;
let startOffset = 0;
let horizontal = false;
let moved = false;
let suppressClick = false;

/* 无操作插槽的页面传 actionsWidth=0：退化成纯展示卡片，
   不渲染「更多」按钮、也不接管横向手势，避免空白操作区 */
const swipeable = computed(() => props.actionsWidth > 0);
/* 展开终态由 CSS 类 + --swipe-w 变量控制，不用响应式 :style 绑定 transform：
   Vue 的 patchStyle 会在任意一次重渲染时无条件重写 style，
   拖拽首帧刚写入的位移会被冲掉。拖拽期只改 DOM，松手后交还 CSS。 */

function clamp(v, min, max) {
  return Math.min(max, Math.max(min, v));
}

function onTouchStart(e) {
  if (!swipeable.value) return;
  const t = e.touches[0];
  if (!t) return;
  startX = t.clientX;
  startY = t.clientY;
  startOffset = props.open ? -props.actionsWidth : 0;
  offset.value = startOffset;
  horizontal = false;
  moved = false;
  dragging.value = false;
}

function onTouchMove(e) {
  if (!swipeable.value) return;
  const t = e.touches[0];
  if (!t) return;
  const dx = t.clientX - startX;
  const dy = t.clientY - startY;
  if (!moved) {
    if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
    moved = true;
    // 横向位移需明显大于纵向，才判定为左滑而非滚动
    horizontal = Math.abs(dx) > Math.abs(dy) * 1.2;
    if (horizontal) dragging.value = true;
  }
  if (!horizontal) return;
  if (e.cancelable) e.preventDefault();
  offset.value = clamp(startOffset + dx, -props.actionsWidth, 0);
  // 拖拽帧直接写 DOM style：避免每帧触发 Vue 响应式更新
  if (surfaceRef.value) {
    surfaceRef.value.style.transform = `translate3d(${offset.value}px, 0, 0)`;
  }
}

function onTouchEnd() {
  if (!swipeable.value || !horizontal) return;
  const shouldOpen = offset.value < -Math.max(40, props.actionsWidth * 0.35);
  const finalOffset = shouldOpen ? -props.actionsWidth : 0;
  // 先写出终态避免回落闪烁；等父级 open 更新完（微任务）再移除内联 transform，
  // 由 .is-open 的 CSS 规则接管，之后不会再被 Vue patch。
  const el = surfaceRef.value;
  if (el) el.style.transform = `translate3d(${finalOffset}px, 0, 0)`;
  requestAnimationFrame(() => {
    if (surfaceRef.value) surfaceRef.value.style.transform = '';
  });
  dragging.value = false;
  horizontal = false;
  suppressClick = true;
  emit('update:open', shouldOpen);
  // touchend 之后浏览器会补发一次合成 click，需抑制避免误进详情
  setTimeout(() => { suppressClick = false; }, 0);
}

function onSurfaceClick() {
  if (suppressClick) return;
  if (props.open) {
    emit('update:open', false);
    return;
  }
  emit('activate');
}

function onKeyActivate() {
  if (props.open) {
    emit('update:open', false);
    return;
  }
  emit('activate');
}

function toggleOpen() {
  if (!swipeable.value) return;
  emit('update:open', !props.open);
}
</script>
