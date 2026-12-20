/* monaco 兼容垫片（第三十六批 · 移动端控制台报错治理）
 *
 * 复现：snap-mobile-g.cjs（iPhone Safari UA + navigator.clipboard=undefined
 * 模拟内网 http://IP 部署的非安全上下文），修复前 9 条报错，见 mobile-g-verify.json。
 *
 * 根因（两条，均为 monaco 内部行为，堆栈指向 MonacoWrapper chunk）：
 * 1) BrowserClipboardService 在 Safari 系 UA（含 DevTools iPhone 模拟、真机
 *    iOS Safari、无 Chrome 字样的 WebView）下安装 WebKit 剪贴板 workaround：
 *    每次 click/keydown 都执行 navigator.clipboard.write([new ClipboardItem(...)])。
 *    非安全上下文 navigator.clipboard 为 undefined → 每次交互抛
 *    "Cannot read properties of undefined (reading 'write')"；
 *    且每次点击会 cancel 上一次 DeferredPromise，产生 unhandled "Canceled"。
 * 2) 编辑器卸载时 wordHighlighter 的 Delayer.dispose() → cancel() 把
 *    CancellationError（name:'Canceled'）作为 unhandled rejection 抛出
 *    （路由切换/关抽屉必现），控制台刷 "Uncaught (in promise) Canceled"。
 *
 * 对策（不改 node_modules，与 monaco 版本解耦）：
 * a) navigator.clipboard 缺失时只补 write（唯一无保护入口）为 no-op。
 *    writeText/readText 保持缺失——monaco 自身对它们有 try/catch 降级
 *    （execCommand），补了反而会吞掉降级路径。真实复制能力不受影响
 *    （应用层 copyText 亦有 execCommand 降级，见 Rules.vue）。
 * b) ClipboardItem 缺失时补最小实现，构造时把传入的 promise 挂上
 *    .catch()——workaround 的 DeferredPromise 被 cancel 时即为已处理，
 *    不再触发 unhandledrejection。
 * c) unhandledrejection 兜底只吞 name==='Canceled' 的取消信号（与 VS Code
 *    errors.js「ignore errors from cancelled promises」同口径），覆盖第 2 类
 *    及一切 monaco 取消竞态；其余 rejection 原样暴露，不掩盖真实错误。
 */

/* ── a) 非安全上下文 navigator.clipboard 降级 shim ── */
if (typeof navigator !== 'undefined' && !navigator.clipboard) {
  try {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: {
        /* WebKit workaround 的唯一无保护入口；非安全上下文本就写不了剪贴板 */
        write: async () => {},
      },
    });
  } catch {
    /* 极端环境不可重定义时放弃，报错最多维持原状 */
  }
}

/* ── b) ClipboardItem 最小垫片（非安全上下文同样缺失） ── */
if (typeof window !== 'undefined' && typeof window.ClipboardItem === 'undefined') {
  window.ClipboardItem = class ClipboardItem {
    constructor(items) {
      this._items = items || {};
      this.types = Object.keys(this._items);
      /* 把挂起的数据 promise 标记为已处理：workaround 后续 cancel 时
         不再冒 unhandledrejection（取消属预期行为，见上方注释 1） */
      for (const key of this.types) {
        Promise.resolve(this._items[key]).catch(() => {});
      }
    }
    async getType(type) {
      const data = await Promise.resolve(this._items[type]);
      return new Blob([typeof data === 'string' ? data : String(data)], { type });
    }
  };
}

/* ── c) Canceled 取消信号不进控制台 ── */
if (typeof window !== 'undefined') {
  window.addEventListener('unhandledrejection', (e) => {
    const name = e.reason && e.reason.name;
    if (name === 'Canceled' || name === 'CancellationError') {
      e.preventDefault();
    }
  });
}
