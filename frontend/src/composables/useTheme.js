/* 主题管理：浅色 / 深色 / 跟随系统
 *
 * 实现要点：
 *   1. 单一数据源是 <html data-theme="...">，tokens.css 中的 [data-theme='dark'] 据此生效；
 *   2. 用户显式选择持久化到 localStorage（key: mock_theme），刷新后保持不变；
 *   3. 未选择过时跟随系统 prefers-color-scheme，并监听其变化实时同步；
 *   4. 首屏防闪烁：在 index.html 的 <head> 内联脚本中提前写入 data-theme，
 *      本模块只负责后续的切换与同步（详见 index.html 中的 theme-init 脚本）。
 */
import { ref, computed, watch } from 'vue';

const STORAGE_KEY = 'mock_theme';

/** 'light' | 'dark' | 'system' —— 用户的显式选择，'system' 表示未选择 */
const preference = ref('system');
/** 实际生效的主题：'light' | 'dark' */
const resolved = ref('light');

const mediaQuery =
  typeof window !== 'undefined' && window.matchMedia
    ? window.matchMedia('(prefers-color-scheme: dark)')
    : null;

/** 系统当前是否为深色 */
function systemPrefersDark() {
  return mediaQuery ? mediaQuery.matches : false;
}

/** 读取初始偏好：localStorage 优先，其次跟随系统 */
function initPreference() {
  let saved = null;
  try {
    saved = localStorage.getItem(STORAGE_KEY);
  } catch {
    // localStorage 不可用（隐私模式等），静默降级为跟随系统
  }
  preference.value = saved === 'light' || saved === 'dark' ? saved : 'system';
  applyTheme();
}

/** 依据 preference 计算并写入 data-theme */
function applyTheme() {
  resolved.value =
    preference.value === 'system'
      ? systemPrefersDark()
        ? 'dark'
        : 'light'
      : preference.value;

  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', resolved.value);
  }
}

/** 用户切换主题；传 'system' 表示恢复跟随系统 */
function setTheme(value) {
  preference.value = value;
  try {
    if (value === 'system') localStorage.removeItem(STORAGE_KEY);
    else localStorage.setItem(STORAGE_KEY, value);
  } catch {
    // 写入失败不影响本次会话内的主题切换
  }
  applyTheme();
}

/** 在浅色与深色之间切换（供单按钮开关使用） */
function toggleTheme() {
  setTheme(resolved.value === 'dark' ? 'light' : 'dark');
}

// 系统主题变化时，仅在「跟随系统」模式下同步
if (mediaQuery) {
  const onSystemChange = () => {
    if (preference.value === 'system') applyTheme();
  };
  if (mediaQuery.addEventListener) mediaQuery.addEventListener('change', onSystemChange);
  else if (mediaQuery.addListener) mediaQuery.addListener(onSystemChange); // Safari < 14
}

initPreference();

export function useTheme() {
  return {
    /** 用户偏好：'light' | 'dark' | 'system' */
    preference,
    /** 实际生效主题：'light' | 'dark' */
    resolved,
    isDark: computed(() => resolved.value === 'dark'),
    setTheme,
    toggleTheme,
  };
}
