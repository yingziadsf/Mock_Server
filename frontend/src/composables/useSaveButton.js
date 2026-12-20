import { ref, onBeforeUnmount } from 'vue';

/**
 * 保存按钮状态机：idle → loading → success → idle（3 秒后自动恢复）。
 *
 * 用法：
 *   const { state, run } = useSaveButton();
 *   async function handleSave() {
 *     await run(async () => {
 *       await settingsApi.update({...});
 *     });
 *   }
 *
 * state 取值：'idle' | 'loading' | 'success'
 * - loading：按钮进入加载态（naive-ui :loading 显示 spinner）
 * - success：显示对勾 + "完成"
 * - 3 秒后自动回到 idle
 * 操作抛错时直接回到 idle（不进入 success），由调用方处理错误提示。
 */
export function useSaveButton() {
  const state = ref('idle');
  let timer = null;

  function clearTimer() {
    if (timer) {
      clearTimeout(timer);
      timer = null;
    }
  }

  async function run(fn) {
    if (state.value === 'loading') return;
    clearTimer();
    state.value = 'loading';
    try {
      await fn();
      state.value = 'success';
      timer = setTimeout(() => {
        state.value = 'idle';
        timer = null;
      }, 3000);
    } catch (e) {
      state.value = 'idle';
      throw e;
    }
  }

  onBeforeUnmount(clearTimer);

  return { state, run };
}
