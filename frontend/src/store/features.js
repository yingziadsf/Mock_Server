/* ══════════════════════════════════════════════════════════════════
   功能开关（系统设置 → 前端可见性联动）

   terminal_enabled 等总开关由管理员在系统设置保存，这里做全局镜像：
   - 侧边栏 / 底部 Tab 菜单过滤（useNavigation）
   - 路由守卫拦截（/terminal）
   - 设置卡片保存成功后即时回写（applySettings），无需刷新页面

   GET /settings 登录即可读（terminal_enabled 非敏感键），
   普通终端用户也能拿到开关状态。读取失败保持默认开启——
   后端连接侧仍会复检开关，前端只是可见性优化，不是安全边界。
   ══════════════════════════════════════════════════════════════════ */
import { ref } from 'vue';
import { defineStore } from 'pinia';
import { settingsApi } from '@/api';

export const useFeaturesStore = defineStore('features', () => {
  const terminalEnabled = ref(true);
  const terminalFilePreviewEnabled = ref(true);
  const loaded = ref(false);
  let loadingPromise = null;

  function applySettings(s) {
    if (!s || typeof s !== 'object') return;
    if (typeof s.terminal_enabled === 'boolean') {
      terminalEnabled.value = s.terminal_enabled;
    }
    if (typeof s.terminal_file_preview_enabled === 'boolean') {
      terminalFilePreviewEnabled.value = s.terminal_file_preview_enabled;
    }
    loaded.value = true;
  }

  /** 拉取一次开关状态；并发调用共享同一请求，force=true 强制刷新 */
  function load(force = false) {
    if (loaded.value && !force) return Promise.resolve();
    if (loadingPromise && !force) return loadingPromise;
    loadingPromise = settingsApi.get()
      .then((s) => { applySettings(s); })
      .catch(() => { /* 读取失败保持默认值，后端仍会兜底拦截 */ })
      .finally(() => { loadingPromise = null; });
    return loadingPromise;
  }

  return { terminalEnabled, terminalFilePreviewEnabled, loaded, load, applySettings };
});