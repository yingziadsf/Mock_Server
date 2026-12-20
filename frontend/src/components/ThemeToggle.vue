<template>
  <n-tooltip>
    <template #trigger>
      <button
      type="button"
      class="theme-switch"
      :class="{ 'is-dark': isDark }"
      role="switch"
      :aria-checked="isDark ? 'true' : 'false'"
      :aria-label="ariaLabel"
      @click="toggleTheme"
    >
      <!-- 天空：日 / 夜两套渐变各占一层，用交叉淡入完成「天亮 / 天黑」 -->
      <span class="theme-switch__sky theme-switch__sky--day" aria-hidden="true"></span>
      <span class="theme-switch__sky theme-switch__sky--night" aria-hidden="true"></span>

      <!-- 场景层：云朵（白天）与星星（夜晚）互斥，切换时一进一出 -->
      <span class="theme-switch__scene" aria-hidden="true">
        <Transition name="ts-cloud" :duration="{ enter: 620, leave: 540 }">
          <span v-if="!isDark" class="ts-clouds">
            <span class="ts-cloud ts-cloud--a"></span>
            <span class="ts-cloud ts-cloud--b"></span>
            <span class="ts-cloud ts-cloud--c"></span>
          </span>
        </Transition>

        <Transition name="ts-star" :duration="{ enter: 620, leave: 540 }">
          <span v-if="isDark" class="ts-stars">
            <span class="ts-star ts-star--1"></span>
            <span class="ts-star ts-star--2 ts-star--dot"></span>
            <span class="ts-star ts-star--3"></span>
            <span class="ts-star ts-star--4"></span>
            <span class="ts-star ts-star--5 ts-star--dot"></span>
            <span class="ts-star ts-star--6"></span>
          </span>
        </Transition>
      </span>

      <!-- 圆点即天体本体：浅色是太阳，深色是月亮，二者原地旋转交叉 -->
      <span class="theme-switch__thumb" aria-hidden="true">
        <span class="ts-orb ts-orb--sun"></span>
        <svg class="ts-orb ts-orb--moon" viewBox="0 0 24 24">
          <!-- 两个整圆子路径 + evenodd：内圆在右上「咬」掉一块，得到月牙。
               缺口处透出夜空底色，无需依赖具体背景色，故不用 mask/固定色。 -->
          <path
            class="ts-moon-body"
            fill-rule="evenodd"
            clip-rule="evenodd"
            d="M2.4 12A9.6 9.6 0 1 1 21.6 12A9.6 9.6 0 1 1 2.4 12ZM10 7.8A7.8 7.8 0 1 1 25.6 7.8A7.8 7.8 0 1 1 10 7.8Z"
          />
          <circle class="ts-moon-crater" cx="6.6" cy="9.8" r="1.9" />
          <circle class="ts-moon-crater" cx="7.6" cy="15" r="1.2" />
        </svg>
      </span>
      </button>
    </template>
    {{ ariaLabel }}
  </n-tooltip>
</template>

<script setup>
/* 顶栏主题开关
 *
 * 设计：把「白天 / 夜晚」做成两幅微型插画，圆点即天体本体 ——
 *   浅色态 = 太阳 + 云朵 + 日间天空；深色态 = 月亮 + 星空 + 夜空。
 *   几何比例 64×30 ≈ 2.13:1，白色描边 + 胶囊圆角，在深绿顶栏上自带轮廓。
 *
 * 交互：点击后圆点在轨道内平移，太阳与月亮在原地旋转交叉；
 *   云朵「自底部划出、向顶部划走」，星星「像流星一样自左下划入、向右上划走」，
 *   两条路径方向相反，使整次切换读起来是一条由下至上的连续轨迹。
 *
 * 无障碍：原生 button + role="switch" + aria-checked，Enter/Space 原生可触发，
 *   tooltip 与 aria-label 同源；prefers-reduced-motion 下所有动效压缩至 1ms。
 */
import { computed } from 'vue';
import { useTheme } from '@/composables/useTheme';

const { isDark, toggleTheme } = useTheme();

const ariaLabel = computed(() => (isDark.value ? '切换到浅色模式' : '切换到深色模式'));
</script>

<style scoped>
/* ── 组件私有几何变量（非设计令牌，仅本组件使用） ─────────────────
   64×30 的胶囊：2px 白描边 + 22px 天体。圆点位移量恒为 W - H，
   因为左右内缩量对称（border 2 + 居中余量 2 = 4px）。 */
.theme-switch {
  --ts-w: 64px;
  --ts-h: 30px;
  --ts-rim: 2px;
  --ts-orb: 22px;
  --ts-inset: 4px;

  position: relative;
  box-sizing: border-box;
  display: inline-block;
  flex: 0 0 auto;
  width: var(--ts-w);
  height: var(--ts-h);
  padding: 0;
  border: var(--ts-rim) solid var(--illus-rim);
  border-radius: 999px;
  overflow: hidden;
  background: none;
  cursor: pointer;
  box-shadow: var(--illus-track-shadow);
  transition: transform var(--dur-fast) var(--ease-out),
    box-shadow var(--dur-fast) var(--ease-out);
}

.theme-switch:hover {
  transform: scale(1.05);
  box-shadow: var(--shadow-md);
}

.theme-switch:active {
  transform: scale(0.95);
}

/* 顶栏是深绿底，全局的蓝色焦点环在此辨识度低，改用白色描边 */
.theme-switch:focus-visible {
  outline: 2px solid var(--nav-header-text);
  outline-offset: 3px;
}

/* ── 天空 ─────────────────────────────────────────────────────── */
.theme-switch__sky {
  position: absolute;
  inset: 0;
  border-radius: inherit;
}

.theme-switch__sky--day {
  background: linear-gradient(
    170deg,
    var(--illus-sky-top) 0%,
    var(--illus-sky-mid) 52%,
    var(--illus-sky-bottom) 100%
  );
}

.theme-switch__sky--night {
  background: linear-gradient(
    170deg,
    var(--illus-night-top) 0%,
    var(--illus-night-mid) 52%,
    var(--illus-night-bottom) 100%
  );
  opacity: 0;
  transition: opacity 560ms var(--ease-inout);
}

.theme-switch.is-dark .theme-switch__sky--night {
  opacity: 1;
}

/* ── 场景层（云 / 星） ─────────────────────────────────────────
   两个 Transition 的根元素：本身只作定位容器，位移与淡入淡出全部
   交由子元素各自完成，因此显式声明 :duration，不依赖根元素的过渡时长探测。 */
.theme-switch__scene,
.ts-clouds,
.ts-stars {
  position: absolute;
  inset: 0;
  border-radius: inherit;
}

/* ── 云朵 ─────────────────────────────────────────────────────── */
.ts-cloud {
  position: absolute;
  bottom: -5px;
  border-radius: 999px;
  background: var(--illus-cloud);
  will-change: transform, opacity;
}

.ts-cloud::before,
.ts-cloud::after {
  content: '';
  position: absolute;
  border-radius: 50%;
  background: inherit;
}

/* 大云：轨道中右部 */
.ts-cloud--a {
  left: 20px;
  width: 30px;
  height: 13px;
}
.ts-cloud--a::before {
  left: 3px;
  top: -7px;
  width: 15px;
  height: 15px;
}
.ts-cloud--a::after {
  right: 4px;
  top: -5px;
  width: 11px;
  height: 11px;
}

/* 中云：偏左，大部分被天体压住，只露底部轮廓 */
.ts-cloud--b {
  left: 8px;
  width: 22px;
  height: 10px;
  background: var(--illus-cloud-2);
}
.ts-cloud--b::before {
  left: 3px;
  top: -5px;
  width: 11px;
  height: 11px;
}
.ts-cloud--b::after {
  right: 3px;
  top: -4px;
  width: 9px;
  height: 9px;
}

/* 小云：右端，略微越出内区由圆角自然裁掉 */
.ts-cloud--c {
  left: 40px;
  width: 22px;
  height: 9px;
  background: var(--illus-cloud-3);
}
.ts-cloud--c::before {
  left: 3px;
  top: -5px;
  width: 11px;
  height: 11px;
}
.ts-cloud--c::after {
  right: 3px;
  top: -3px;
  width: 8px;
  height: 8px;
}

/* ── 星星 ─────────────────────────────────────────────────────
   形状落在 ::before、拖尾落在 ::after，本体 <span> 保持透明 ——
   因为 clip-path 会连带裁掉伪元素，形状与拖尾必须分层。 */
.ts-star {
  position: absolute;
  width: var(--s, 6px);
  height: var(--s, 6px);
  color: var(--illus-star);
  will-change: transform, opacity;
}

.ts-star::before {
  content: '';
  position: absolute;
  inset: 0;
  background: currentColor;
  /* 四角星（sparkle）：上下左右四个长尖 + 45° 四个短尖 */
  clip-path: polygon(
    50% 0%,
    60% 40%,
    100% 50%,
    60% 60%,
    50% 100%,
    40% 60%,
    0% 50%,
    40% 40%
  );
}

.ts-star--dot::before {
  clip-path: none;
  border-radius: 50%;
}

/* 流星拖尾：沿运动的反方向（左下）拖出渐隐条，默认不可见，
   仅在进出场动画期间由 ts-trail 关键帧点亮。 */
.ts-star::after {
  content: '';
  position: absolute;
  top: 50%;
  left: calc(-1 * var(--s, 6px) - 13px);
  width: 13px;
  height: 1.5px;
  margin-top: -0.75px;
  border-radius: 1px;
  transform-origin: right center;
  background: linear-gradient(to left, currentColor, transparent);
  opacity: 0;
}

.ts-star--1 {
  --s: 7px;
  left: 9px;
  top: 4px;
}
.ts-star--2 {
  --s: 3px;
  left: 20px;
  top: 12px;
}
.ts-star--3 {
  --s: 6px;
  left: 30px;
  top: 5px;
}
.ts-star--4 {
  --s: 4.5px;
  left: 13px;
  top: 17px;
}
.ts-star--5 {
  --s: 3px;
  left: 34px;
  top: 16px;
}
.ts-star--6 {
  --s: 5px;
  left: 25px;
  top: 19px;
}

/* ── 天体（圆点） ─────────────────────────────────────────────── */
.theme-switch__thumb {
  position: absolute;
  top: var(--ts-inset);
  left: var(--ts-inset);
  width: var(--ts-orb);
  height: var(--ts-orb);
  transform: translateX(0);
  transition: transform 460ms var(--ease-spring);
  will-change: transform;
}

.theme-switch.is-dark .theme-switch__thumb {
  transform: translateX(calc(var(--ts-w) - var(--ts-h)));
}

.ts-orb {
  position: absolute;
  inset: 0;
  transition: opacity 300ms var(--ease-inout),
    transform 520ms cubic-bezier(0.34, 1.4, 0.64, 1);
  will-change: transform, opacity;
}

/* 太阳：径向渐变球体 + 暖色光晕（贴合参考稿的「纯圆」形态，不画光线） */
.ts-orb--sun {
  border-radius: 50%;
  background: radial-gradient(
    circle at 36% 32%,
    var(--illus-sun-core) 0%,
    var(--illus-sun-mid) 48%,
    var(--illus-sun-edge) 100%
  );
  box-shadow: 0 0 7px var(--illus-sun-glow);
  opacity: 1;
  transform: rotate(0deg) scale(1);
}

.theme-switch.is-dark .ts-orb--sun {
  opacity: 0;
  transform: rotate(-110deg) scale(0.32);
}

/* 月亮：缺口落在右上，亮部居左，与参考稿一致 */
.ts-orb--moon {
  opacity: 0;
  transform: rotate(110deg) scale(0.32);
  filter: drop-shadow(0 0 5px var(--illus-moon-glow));
}

.theme-switch.is-dark .ts-orb--moon {
  opacity: 1;
  transform: rotate(0deg) scale(1);
}

.ts-moon-body {
  fill: var(--illus-moon);
}

.ts-moon-crater {
  fill: var(--illus-moon-crater);
  opacity: 0.85;
}

/* ── 进出场动效 ─────────────────────────────────────────────── */

/* 云朵：自底部划出（进入）→ 向顶部划走（离开） */
.ts-cloud-enter-active .ts-cloud,
.ts-cloud-leave-active .ts-cloud {
  transition: transform 560ms var(--ease-out), opacity 480ms var(--ease-out);
}

.ts-cloud-enter-from .ts-cloud {
  opacity: 0;
  transform: translateY(calc(var(--ts-h) * 1.3));
}

.ts-cloud-enter-to .ts-cloud {
  opacity: 1;
  transform: translateY(0);
}

.ts-cloud-leave-to .ts-cloud {
  opacity: 0;
  transform: translateY(calc(var(--ts-h) * -1.9));
}

/* 星星：像流星一样自左下划入、向右上划走，各星错峰出场 */
.ts-star-enter-active .ts-star,
.ts-star-leave-active .ts-star {
  transition: transform 560ms cubic-bezier(0.15, 0.85, 0.25, 1),
    opacity 480ms var(--ease-out);
}

.ts-star-enter-from .ts-star {
  opacity: 0;
  transform: translate(-22px, 15px) scale(0.3);
}

.ts-star-enter-to .ts-star {
  opacity: 1;
  transform: translate(0, 0) scale(1);
}

.ts-star-leave-to .ts-star {
  opacity: 0;
  transform: translate(28px, -20px) scale(0.35);
}

.ts-star-enter-active .ts-star:nth-child(2) {
  transition-delay: 70ms;
}
.ts-star-enter-active .ts-star:nth-child(3) {
  transition-delay: 40ms;
}
.ts-star-enter-active .ts-star:nth-child(4) {
  transition-delay: 110ms;
}
.ts-star-enter-active .ts-star:nth-child(5) {
  transition-delay: 150ms;
}
.ts-star-enter-active .ts-star:nth-child(6) {
  transition-delay: 90ms;
}

.ts-star-leave-active .ts-star:nth-child(2) {
  transition-delay: 60ms;
}
.ts-star-leave-active .ts-star:nth-child(3) {
  transition-delay: 0ms;
}
.ts-star-leave-active .ts-star:nth-child(4) {
  transition-delay: 90ms;
}
.ts-star-leave-active .ts-star:nth-child(5) {
  transition-delay: 130ms;
}
.ts-star-leave-active .ts-star:nth-child(6) {
  transition-delay: 40ms;
}

/* 拖尾只在划动过程中点亮：先长出来，再随位移一同熄灭 */
.ts-star-enter-active .ts-star::after,
.ts-star-leave-active .ts-star::after {
  animation: ts-trail 560ms var(--ease-out) both;
}

@keyframes ts-trail {
  0% {
    opacity: 0;
    transform: scaleX(0.15);
  }
  28% {
    opacity: 0.9;
    transform: scaleX(1);
  }
  72% {
    opacity: 0.42;
    transform: scaleX(1);
  }
  100% {
    opacity: 0;
    transform: scaleX(1);
  }
}

/* 减少动态偏好：保留状态区分，只把时长压到几乎不可感知 */
@media (prefers-reduced-motion: reduce) {
  .theme-switch,
  .theme-switch *,
  .theme-switch *::before,
  .theme-switch *::after {
    transition-duration: 1ms !important;
    animation-duration: 1ms !important;
  }
}
</style>
