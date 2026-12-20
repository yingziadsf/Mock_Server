/* ══════════════════════════════════════════════════════════════════
   视口档位 · 响应式唯一源头（第二十八批 · 移动端适配）

   三档：手机 ≤767px / 平板 768–1023px / 桌面 ≥1024px。
   CSS 侧对应 styles/layout-mobile.css 的 @media 字面量 767px / 1023px；
   两处必须同步修改 —— @media 不接受 var()，无法共用同一个变量。

   判定用 matchMedia 而不是「innerWidth 比大小」：与 CSS 媒体查询同源，
   浏览器缩放、设备像素比、滚动条宽度差异下结论一致。
   viewportWidth 只保留给需要具体数值的弹窗/抽屉宽度计算使用。

   模块级单例：多个组件共用同一组 ref，首个订阅者挂载时注册监听，
   最后一个卸载时移除，避免每个页面各挂一个 resize 监听。
   ══════════════════════════════════════════════════════════════════ */
import { ref, computed, onMounted, onBeforeUnmount } from 'vue';

export const MOBILE_MAX = 767;
export const TABLET_MAX = 1023;
export const MOBILE_QUERY = `(max-width: ${MOBILE_MAX}px)`;
export const TABLET_QUERY = `(min-width: ${MOBILE_MAX + 1}px) and (max-width: ${TABLET_MAX}px)`;

const viewportWidth = ref(1280);
const isMobile = ref(false);
const isTablet = ref(false);

let subscribers = 0;
let listening = false;
let mobileMql = null;
let tabletMql = null;

function sync() {
  if (typeof window === 'undefined') return;
  viewportWidth.value = window.innerWidth;
  if (mobileMql && tabletMql) {
    isMobile.value = mobileMql.matches;
    isTablet.value = tabletMql.matches;
  } else {
    // 模块刚加载、尚未建立 MediaQueryList 时的回退，保证首屏不闪桌面布局
    isMobile.value = window.innerWidth <= MOBILE_MAX;
    isTablet.value = window.innerWidth > MOBILE_MAX && window.innerWidth <= TABLET_MAX;
  }
}

function onChange() {
  sync();
}

function addMqlListener(mql) {
  if (!mql) return;
  if (typeof mql.addEventListener === 'function') mql.addEventListener('change', onChange);
  else if (typeof mql.addListener === 'function') mql.addListener(onChange);
}

function removeMqlListener(mql) {
  if (!mql) return;
  if (typeof mql.removeEventListener === 'function') mql.removeEventListener('change', onChange);
  else if (typeof mql.removeListener === 'function') mql.removeListener(onChange);
}

function listen() {
  if (listening || typeof window === 'undefined') return;
  if (window.matchMedia) {
    mobileMql = window.matchMedia(MOBILE_QUERY);
    tabletMql = window.matchMedia(TABLET_QUERY);
    addMqlListener(mobileMql);
    addMqlListener(tabletMql);
  }
  // resize 只负责刷新 viewportWidth 数值；档位由 matchMedia 的 change 驱动
  window.addEventListener('resize', onChange, { passive: true });
  listening = true;
  sync();
}

function unlisten() {
  if (!listening) return;
  removeMqlListener(mobileMql);
  removeMqlListener(tabletMql);
  if (typeof window !== 'undefined') window.removeEventListener('resize', onChange);
  mobileMql = null;
  tabletMql = null;
  listening = false;
}

// 首屏同步一次：组件 setup 读到的就是当前档位，不会先渲染一帧桌面外壳
if (typeof window !== 'undefined') sync();

export function useViewport() {
  onMounted(() => {
    subscribers += 1;
    listen();
    sync();
  });
  onBeforeUnmount(() => {
    subscribers = Math.max(0, subscribers - 1);
    if (subscribers === 0) unlisten();
  });
  return {
    viewportWidth,
    isMobile,
    isTablet,
    isDesktop: computed(() => !isMobile.value && !isTablet.value),
  };
}
