<template>
  <!-- 编辑器边界框（2026-10-27）：编辑器表面统一带 1px 边框 + 圆角，
       与页面其他区域（表单 / 卡片 / 按钮行）明确区分，边界一眼可辨。
       聚焦时边框转品牌色并附 3px 光环（WCAG 2.4.7 可见焦点）。
       bordered=false 用于「编辑器卡片」内嵌场景（卡片自身提供边框，避免双框）。 -->
  <div
    class="monaco-frame"
    :class="{ 'monaco-frame--bare': !bordered, 'is-focused': focused }"
    :style="{ height: resolvedHeight }"
  >
    <div ref="editorContainer" class="monaco-frame__host"></div>
    <!-- 自动换行开关（第四十四批，2026-11-16 独立化+放大）：贴右上角的小图标
         按钮（18px，滚动条已让位 20px 不再遮挡）。点击切换【本编辑器】的自动
         换行（各编辑器独立、互不影响，默认不换行）；开启态品牌实底高亮，
         hover/键盘焦点有可见反馈。
         @mousedown.prevent：不抢编辑器焦点，点击后光标留在原处。 -->
    <button
      type="button"
      class="monaco-wrap-btn"
      :class="{ 'is-on': wrapOn }"
      :title="wrapOn ? '自动换行已开启，点击关闭' : '自动换行已关闭，点击开启'"
      aria-label="切换自动换行"
      @mousedown.prevent
      @click="toggleWrap"
    >
      <svg viewBox="0 0 14 14" aria-hidden="true">
        <!-- 换行意象：两行短线 + 第二行末端回折箭头（折到下一行行首） -->
        <path class="monaco-wrap-btn__glyph" d="M3 4.2h8M3 7.4h5.6a1.8 1.8 0 0 1 0 3.6H7.8M8.9 10l-1.2 1 1.2 1" />
      </svg>
    </button>
  </div>
</template>

<style scoped>
/* 边框规格：1px --border-base / 圆角 --radius-md / 投影 --shadow-sm，
   聚焦环 rgba(var(--brand-rgb), 0.16) —— 全部取自 tokens.css，
   浅/深主题随 [data-theme] 自动翻转。 */
.monaco-frame {
  box-sizing: border-box;
  position: relative; /* 右上角自动换行按钮的定位锚点 */
  width: 100%;
  min-width: 0;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  background: var(--bg-container);
  /* overflow:hidden 裁掉 Monaco 补齐圆角；Monaco 浮层本就裁在自身
     overflow-guard 内，不会因此被截断 */
  overflow: hidden;
  box-shadow: var(--shadow-sm);
  transition: border-color var(--dur-fast) var(--ease-out),
              box-shadow var(--dur-fast) var(--ease-out);
}
.monaco-frame.is-focused {
  border-color: var(--brand-600);
  box-shadow: 0 0 0 3px rgba(var(--brand-rgb), 0.16);
}
/* 内嵌模式：外层卡片已有边框，本框只做布局 */
.monaco-frame--bare {
  border: none;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}
/* 内嵌模式的聚焦指示：卡片会裁外投影，改用内嵌光环贴着编辑器面 */
.monaco-frame--bare.is-focused {
  box-shadow: inset 0 0 0 2px rgba(var(--brand-rgb), 0.4);
}
.monaco-frame__host {
  flex: 1;
  min-height: 0;
  width: 100%;
}
/* ── 换行渲染护栏 CSS 层（第四十九批）────────────────────────────────
   .view-lines 恒 nowrap 是 Monaco 的渲染不变量（换行由 JS 拆 .view-line 实现，
   自带 CSS 即 nowrap）。若被外部样式改坏，.view-line 内部会出现浏览器级软换行：
   行号只增 1、续行无行号、换行按钮失效。此处 scoped 规则（特异性高于一般
   覆盖）与 applyWrap 的内联 nowrap 双层兜底，任何情况下换行只由按钮控制。 */
.monaco-frame :deep(.view-lines) {
  white-space: nowrap;
}
/* ── 滚动条让位（2026-11-14 用户反馈，2026-11-16 随按钮放大调至 20px）──
   Monaco 竖向滚动条轨道是内联 top:0/height:全高的 DOM（JS 渲染），
   会盖住右上角的自动换行按钮（其 .visible 态 z-index:11）。这里把轨道
   整体下移 20px 并缩短等量高度，右上角 20px 让给换行按钮（!important
   覆盖内联样式）。副作用：滚动条滑块按全高映射，拖到最底时滑块底部
   约 20px 被 overflow-guard 裁掉——仅极值处的视觉小瑕疵，不影响拖动。 */
.monaco-frame :deep(.monaco-scrollable-element > .scrollbar.vertical) {
  top: 20px !important;
  height: calc(100% - 20px) !important;
}
/* ── 自动换行开关（第四十四批，2026-11-16 独立化+放大）────────────────
   定位在编辑器右上角（竖向滚动条已让位至此区域下方）；2026-11-16 按用户
   要求在原 14px（与滚动条同宽）基础上放大一圈至 18px，图标 12px。
   各编辑器按钮状态完全独立（实例级 ref，点击不联动其它编辑器）。
   默认态=品牌描边+品牌浅底+品牌色图标（足够醒目、两态都可辨），
   开启态=品牌实底+--on-brand 对比色图标（深浅主题各自适配）；
   z-index 需压过滚动条（.visible 态 11）。
   @mousedown.prevent：不抢编辑器焦点，点击后光标留在原处。 */
.monaco-wrap-btn {
  position: absolute;
  top: 1px;
  right: 1px;
  width: 18px;
  height: 18px;
  padding: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--brand-600);
  border-radius: 3px;
  background: rgba(var(--brand-rgb), 0.12);
  color: var(--brand-600);
  cursor: pointer;
  z-index: 12;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.14);
  transition: color var(--dur-fast) var(--ease-out),
              background var(--dur-fast) var(--ease-out),
              box-shadow var(--dur-fast) var(--ease-out);
}
.monaco-wrap-btn:hover {
  background: rgba(var(--brand-rgb), 0.26);
  box-shadow: 0 2px 4px rgba(0, 0, 0, 0.2);
}
.monaco-wrap-btn:focus-visible {
  outline: 2px solid rgba(var(--brand-rgb), 0.5);
  outline-offset: 1px;
}
.monaco-wrap-btn.is-on {
  color: var(--on-brand, #fff);
  background: var(--brand-600);
}
.monaco-wrap-btn.is-on:hover {
  background: var(--brand-500, var(--brand-600));
}
.monaco-wrap-btn svg {
  width: 12px;
  height: 12px;
  display: block;
}
.monaco-wrap-btn__glyph {
  fill: none;
  stroke: currentColor;
  stroke-width: 1.2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
/* 选中查重高亮（第四十二批）：装饰器类挂在 Monaco 渲染的 span 上，
   scoped 经 :deep() 以宿主为锚点生效。品牌色浅底 + 下缘细线，
   与选区底色（--editor-selection 主题字面量）区分。 */
.monaco-frame__host :deep(.mock-dup-highlight) {
  background: rgba(var(--brand-rgb), 0.14);
  border-radius: 2px;
  box-shadow: inset 0 -2px 0 rgba(var(--brand-rgb), 0.45);
}
</style>

<script setup>
/* 兼容垫片必须最先加载（模块级一次性副作用）：非安全上下文 clipboard shim +
   Canceled 取消信号过滤，详见 monacoCompat.js 注释（第三十六批） */
import './monacoCompat';
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue';
import * as monaco from 'monaco-editor';
import editorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker';
import jsonWorker from 'monaco-editor/esm/vs/language/json/json.worker?worker';
import { useTheme } from '@/composables/useTheme';
import { scriptsApi } from '@/api';
import { registerPythonCompletions } from './pythonCompletions';
import { useViewport } from '@/composables/useViewport';

// 设置 worker 路径（本地化，不请求 CDN）
self.MonacoEnvironment = {
  getWorker: function (workerId, label) {
    if (label === 'json') return new jsonWorker();
    return new editorWorker();
  },
};

/* Python 智能补全：关键字/沙箱内置/异常 + request/response/soap/parse 成员
 * 联想与文档（数据源见 pythonCompletions.js，与脚本配置说明同源） */
registerPythonCompletions(monaco);

/* ── 主题：日间浅色 / 夜间深色，与 tokens.css 设计令牌一脉相承 ──
 * Monaco 主题色值须为字面量（seemly 不吃 var()），此处按 tokens.css
 * 的浅/深两套令牌手工镜像。改令牌时记得同步这里。 */
monaco.editor.defineTheme('mock-light', {
  base: 'vs',
  inherit: true,
  rules: [],
  colors: {
    'editor.background': '#FFFFFF',
    'editor.foreground': '#333333',
    'editor.lineHighlightBackground': '#F0F4FA',
    'editor.selectionBackground': '#93C5FD',
    'editor.inactiveSelectionBackground': '#C5DBF9',
    'editorCursor.foreground': '#2563EB',
    'editorLineNumber.foreground': '#767676',
    'editorLineNumber.activeForeground': '#333333',
    'editorWidget.background': '#FFFFFF',
    'editorWidget.border': '#D9DFEA',
    'editorIndentGuide.background': '#EEF1F6',
    'editorGutter.background': '#FFFFFF',
    'editorBracketMatch.background': '#EFF5FF',
    'editorBracketMatch.border': '#93C5FD',
  },
});

monaco.editor.defineTheme('mock-dark', {
  base: 'vs-dark',
  inherit: true,
  rules: [],
  colors: {
    'editor.background': '#1B2130',
    'editor.foreground': '#D4D4D4',
    'editor.lineHighlightBackground': '#222A3B',
    'editor.selectionBackground': '#2B55A0',
    'editor.inactiveSelectionBackground': '#243552',
    'editorCursor.foreground': '#7AA5F8',
    'editorLineNumber.foreground': '#8C8C8C',
    'editorLineNumber.activeForeground': '#D4D4D4',
    'editorWidget.background': '#242C3F',
    'editorWidget.border': '#3A4356',
    'editorIndentGuide.background': '#2A3140',
    'editorGutter.background': '#1B2130',
    'editorBracketMatch.background': '#2B3B5C',
    'editorBracketMatch.border': '#5D93F0',
  },
});

const props = defineProps({
  modelValue: { type: String, default: '' },
  language: { type: String, default: 'python' },
  height: { type: String, default: '360px' },
  readOnly: { type: Boolean, default: false },
  /* 语法检查开关：开启后输入防抖调用 /scripts/check 画波浪线
     （错误红色 / 缺 handle 入口黄色），仅 python 语言生效 */
  lint: { type: Boolean, default: false },
  /* 边界框开关：默认自带边框；嵌入「编辑器卡片」（外层已有边框）时传 false */
  bordered: { type: Boolean, default: true },
  /* 内容感知语言（第四十四批）：开启后按内容嗅探 json/xml/html 并自动切换
     高亮语言（与 Python 脚本编辑器「关键词高亮」能力对齐），嗅探不出时
     回退 language prop。用于报文/响应类内容格式不固定的编辑器。 */
  autoLanguage: { type: Boolean, default: false },
});

const emit = defineEmits(['update:modelValue']);

/* 第三十一批：弹窗 / 抽屉里的 Monaco 统一传 height="100%"，
   手机档双栏堆叠后父容器高度由内容决定，100% 会形成循环依赖并塌陷。
   在组件内部统一回退到动态视口高，5 个调用点无需各写一遍。
   桌面 / 平板完全不干预，height prop 原样生效。 */
const { isMobile } = useViewport();
const resolvedHeight = computed(() =>
  props.height === '100%' && isMobile.value ? 'min(300px, 42dvh)' : props.height
);

const editorContainer = ref(null);
/* 聚焦态：驱动边界框的品牌色高亮 + 光环 */
const focused = ref(false);
let editor = null;

/* 自动换行（第四十四批）：wordWrap 显式接管（2026-11-16 反馈定稿：各编辑器
   按钮完全独立，点击只影响本编辑器，不联动其它实例；默认不换行）。
   旧行为未显式接管导致「输入不换行、关闭重开又换行」漂移；显式接管后行为确定。
   状态是实例级 ref（不做全局共享/持久化，重建即回默认关）。 */
const wrapOn = ref(false);
/* wordWrap 单一写入口：始终与 wrapOn 同步。建实例 / 外部回填内容 / 切换按钮
   都经它重申一次，杜绝「关闭重开后自动换行」这类选项漂移（重开时内容随
   value 注入，若建实例期布局/过渡把 wordWrap 顶掉，在此被强制拉回）。 */
function applyWrap() {
  if (!editor) return;
  editor.updateOptions({ wordWrap: wrapOn.value ? 'on' : 'off' });
  /* 换行渲染护栏（第四十九批）：Monaco 的换行完全由 JS 按 wordWrap 选项把一个
     模型行拆成多个 .view-line 实现，.view-lines 恒为 nowrap（monaco 自带 CSS
     即如此）。一旦该不变量被外部样式破坏（white-space 变成可换行值），.view-line
     内部会发生浏览器级软换行——行号只增 1、续行无行号、换行按钮完全失效。
     这里用内联样式强制 nowrap，优先级压过任何外部/继承样式，保证换行只由
     wordWrap 选项（本编辑器换行按钮）控制。 */
  const dom = editor.getDomNode && editor.getDomNode();
  const viewLines = dom && dom.querySelector('.view-lines');
  if (viewLines) viewLines.style.whiteSpace = 'nowrap';
}
function toggleWrap() {
  wrapOn.value = !wrapOn.value;
}

/* 只读提示（第四十四批）：只读编辑器被编辑（键入/输入法/粘贴）时 Monaco
   在光标处浮出的中文提示，全部只读查看器统一文案。 */
const READ_ONLY_TIP = { value: '当前为只读模式，不可编辑' };

const { isDark } = useTheme();
function themeName() {
  return isDark.value ? 'mock-dark' : 'mock-light';
}

/* ---------- Python 语法实时检查（lint 开启时）----------
 * 防抖调用后端 /scripts/check（与沙箱真实执行同一编译口径：Python 语法 +
 * RestrictedPython 编译），错误画红色波浪线、缺 handle 入口画黄色提醒。
 * 网络/权限失败静默降级，不打断编辑；过期响应（后发先至）按序号丢弃。 */
const LINT_OWNER = 'mock-python-lint';
let lintTimer = null;
let lintSeq = 0;

function clearLintMarkers() {
  if (!editor) return;
  const model = editor.getModel();
  if (model) monaco.editor.setModelMarkers(model, LINT_OWNER, []);
}

function lintItemsToMarkers(items, severity) {
  const model = editor.getModel();
  if (!model) return [];
  return (items || []).map((it) => {
    const line = Math.min(Math.max(1, it.line || 1), model.getLineCount());
    const startCol = Math.min(
      Math.max(1, it.column || 1),
      model.getLineMaxColumn(line)
    );
    return {
      severity,
      message: it.message,
      source: 'python',
      startLineNumber: line,
      startColumn: startCol,
      endLineNumber: line,
      endColumn: model.getLineMaxColumn(line),
    };
  });
}

async function runLint() {
  if (!editor || !props.lint) return;
  const model = editor.getModel();
  if (!model) return;
  const content = model.getValue();
  const seq = ++lintSeq;
  if (!content.trim()) {
    monaco.editor.setModelMarkers(model, LINT_OWNER, []);
    return;
  }
  try {
    const res = await scriptsApi.check({ script_content: content });
    if (seq !== lintSeq || !editor) return;
    monaco.editor.setModelMarkers(model, LINT_OWNER, [
      ...lintItemsToMarkers(res.errors, monaco.MarkerSeverity.Error),
      ...lintItemsToMarkers(res.warnings, monaco.MarkerSeverity.Warning),
    ]);
  } catch {
    /* 检查失败（断网/无权限）静默：不打断编辑 */
  }
}

function scheduleLint() {
  if (!props.lint) return;
  if (lintTimer) clearTimeout(lintTimer);
  lintTimer = setTimeout(() => {
    lintTimer = null;
    runLint();
  }, 600);
}

/* ---------- 内容感知语言（autoLanguage 开启时）----------
 * 与 Python 脚本编辑器「关键词高亮」能力对齐：报文/响应类内容格式不固定
 * （JSON / XML / SOAP / HTML 都可能），固定 language 会漏高亮或错高亮。
 * 按内容嗅探首字符特征切换模型语言，嗅探不出时回退 language prop
 * （如测试弹窗页签的 json 约定、结果区的 plaintext）。
 * 仅在语言真的变化时 setModelLanguage，避免每键重建 token 干扰输入；
 * 防抖 300ms 跟随内容变化（键入 '{' 即转 json 高亮）。 */
function sniffLanguage(text) {
  const t = (text || '').trim();
  if (!t) return null;
  const c = t[0];
  if (c === '{' || c === '[') return 'json';
  if (c === '<') return /^<!doctype|^<html[\s>]/i.test(t) ? 'html' : 'xml';
  return null;
}

function applyAutoLanguage() {
  if (!editor || !props.autoLanguage) return;
  const model = editor.getModel();
  if (!model) return;
  const want = sniffLanguage(model.getValue()) || props.language || 'plaintext';
  if (model.getLanguageId() !== want) {
    monaco.editor.setModelLanguage(model, want);
  }
}

let autoLangTimer = null;
function scheduleAutoLanguage() {
  if (!props.autoLanguage) return;
  if (autoLangTimer) clearTimeout(autoLangTimer);
  autoLangTimer = setTimeout(() => {
    autoLangTimer = null;
    applyAutoLanguage();
  }, 300);
}

/* ---------- 行号栏宽度随位数动态增宽（第四十一批）----------
 * 第三十九批把行号栏压到 31px（lineNumbersMinChars:2 + lineDecorationsWidth:1）后，
 * 两位数行号出现重叠：Monaco 布局宽 = Math.round(max(行数位数, minChars) × 字宽)，
 * 两位数场景 digitCount 恰为 2 与 minChars 相等——宽度零余量且取整可向下偏，
 * 行号 div 是 text-align:right，文本溢出即侵入左邻区域。
 * 对策：minChars 跟随「模型行数的位数 + 1」动态更新：
 *   1 位行号（1-9 行）→ 2（与现状一致）；2 位（10-99 行）→ 3；3 位（100-999）→ 4 …
 * 恒留 1 字符余量，行号变宽随位数阶梯增长，取整误差被余量吸收。
 * Monaco 原生 lineNumbersDigitCount 已随行数跨位自动参与取 max
 * （digitCount = max(两者)，editorConfiguration.setModelLineCount），
 * 本函数只需保证 minChars 始终 ≥ 位数+1。仅位数跨界时才 updateOptions，
 * 普通输入/删行零开销。折叠带 16px 不动（勿用 showFoldingControls:'never' 换宽）。 */
let curLineMinChars = 0;
function fitLineNumbersWidth() {
  if (!editor) return;
  const model = editor.getModel();
  if (!model) return;
  const digits = String(model.getLineCount()).length;
  const want = Math.max(2, digits + 1);
  if (want === curLineMinChars) return;
  curLineMinChars = want;
  editor.updateOptions({ lineNumbersMinChars: want });
}

/* ---------- 选中/光标查重高亮（第四十二批 + 第四十三批性能治理）----------
 * 选中任意文本（单词 / 多词片段 / 跨行）或光标置于词语上时，比对全文并高亮
 * 所有重复出现处。Monaco 自带的 selectionHighlight/occurrencesHighlight 已
 * 关闭（第四十三批，WordHighlighter 同步扫描是双击延迟主嫌疑），本模块统一
 * 承担两类查重：
 *   - onDidChangeCursorSelection 120ms 防抖后 findMatches 精确匹配（区分大小写）；
 *   - 选区/光标词自身不画（交给 selected-text 渲染 / 光标定位），其余出现处加
 *     .mock-dup-highlight 行内装饰；上限 200 处防大文档卡顿；
 *   - 空白/单字符/超长（>300）选区不触发，避免噪声；光标不在词上时清空；
 *   - 查重结果按 (文本, 模型版本) 缓存：同词重复选中/光标驻留零扫描成本；
 *   - 装饰跳过自身用行列号 O(1) 比较（弃用 getOffsetAt——大文档 400 次
 *     偏移换算可观）。 */
const DUP_CLASS = 'mock-dup-highlight';
const DUP_LIMIT = 200;
let dupDecor = null;
let dupTimer = null;
let dupCache = { text: null, version: -1, matches: null };

function clearDupHighlight() {
  if (dupDecor) dupDecor.clear();
  dupCache = { text: null, version: -1, matches: null };
}

function updateDupHighlight() {
  if (!editor) return;
  const model = editor.getModel();
  if (!model) return;
  if (!dupDecor) dupDecor = editor.createDecorationsCollection([]);
  const sel = editor.getSelection();
  let text;
  let selfRange = null; // 自身（选区 / 光标词）不画装饰
  let hoverText = '与选中内容重复';
  if (sel && !sel.isEmpty()) {
    text = model.getValueInRange(sel);
    if (!text || text.length < 2 || text.length > 300 || !text.trim()) {
      dupDecor.clear();
      return;
    }
    selfRange = sel;
  } else {
    /* 光标置词（无选区）：替代已关闭的 occurrencesHighlight */
    const pos = editor.getPosition();
    if (!pos) { dupDecor.clear(); return; }
    const word = model.getWordAtPosition(pos);
    if (!word || word.word.length < 2) { dupDecor.clear(); return; }
    text = word.word;
    hoverText = '与光标处词语重复';
    selfRange = {
      startLineNumber: pos.lineNumber,
      startColumn: word.startColumn,
      endLineNumber: pos.lineNumber,
      endColumn: word.endColumn,
    };
  }
  /* 缓存命中（同文本 + 模型未编辑）→ 复用匹配结果，零扫描 */
  const version = model.getVersionId();
  let matches;
  if (dupCache.text === text && dupCache.version === version && dupCache.matches) {
    matches = dupCache.matches;
  } else {
    matches = model.findMatches(text, false, false, true, null, false, DUP_LIMIT);
    dupCache = { text, version, matches };
  }
  const decos = [];
  for (const m of matches) {
    const r = m.range;
    if (
      r.startLineNumber === selfRange.startLineNumber &&
      r.startColumn === selfRange.startColumn &&
      r.endLineNumber === selfRange.endLineNumber &&
      r.endColumn === selfRange.endColumn
    ) continue; // 自身由 selected-text / 光标定位表达
    decos.push({
      range: r,
      options: {
        inlineClassName: DUP_CLASS,
        hoverMessage: { value: hoverText },
      },
    });
  }
  dupDecor.set(decos);
}

function scheduleDupHighlight() {
  if (dupTimer) clearTimeout(dupTimer);
  dupTimer = setTimeout(() => {
    dupTimer = null;
    updateDupHighlight();
  }, 120);
}

/* ---------- 滚轮穿透（scroll chaining）----------
 * Monaco 默认独占编辑器区域的鼠标滚轮：滚到顶/底之后页面纹丝不动（与原生滚动链相悖）。
 * 对策：在容器捕获阶段判断编辑器是否已经「到边」——判定口径与 Monaco 自身完全一致
 * （scrollBeyondLastLine 已置 false（第三十四批）：没有末行下方的越界留白，
 * 内容不足一屏时 maxScrollTop=0 即刻到边）——
 * 到边则拦下事件，手动交给最近的祖先滚动容器（本布局即 AdminLayout 的 .layout-content）；
 * 未到边时原样放行给 Monaco。滚轮与拖动滚动条的可滚范围因此完全一致。 */
let cachedScroller = null;

function findScrollParent(el) {
  let p = el ? el.parentElement : null;
  while (p && p !== document.body && p !== document.documentElement) {
    const oy = getComputedStyle(p).overflowY;
    if (oy === 'auto' || oy === 'scroll' || oy === 'overlay') return p;
    p = p.parentElement;
  }
  return null;
}

// 滚动容器不会变（drawer 内的编辑器是另一个实例），缓存一次即可
function getScroller() {
  if (cachedScroller && cachedScroller.isConnected) return cachedScroller;
  cachedScroller = findScrollParent(editorContainer.value);
  return cachedScroller;
}

// deltaMode 归一化成像素：0=像素 1=行 2=页
function wheelPixels(e) {
  if (e.deltaMode === 1) return e.deltaY * 40;
  if (e.deltaMode === 2) return e.deltaY * window.innerHeight;
  return e.deltaY;
}

function onEditorWheel(e) {
  if (!editor || e.ctrlKey || e.metaKey || e.altKey) return; // Ctrl/Cmd+滚轮是缩放，让 Monaco 处理
  const dy = wheelPixels(e);
  if (!dy) return;

  const viewportH = editor.getLayoutInfo().height;
  const scrollTop = editor.getScrollTop();
  const maxScrollTop = Math.max(0, editor.getScrollHeight() - viewportH);
  // 判边只看 Monaco 自身的可滚范围（scrollBeyondLastLine=false 后即纯内容范围）：
  // 滚轮与「拖动滚动条」能滚到的位置完全一致，滚到顶/底之后才把滚动量交给页面；
  // 内容不足一屏时 maxScrollTop=0，滚轮直接交棒给页面。
  // 注意：不能用 行数×行高 / getContentHeight() 去特判「一屏放得下」并直接放行，
  // 那会让短脚本的滚轮与滚动条行为分叉（滚轮滚不动、滚动条能拖到底）。
  const atEdge = maxScrollTop <= 1 || (dy < 0 ? scrollTop <= 1 : scrollTop >= maxScrollTop - 1);
  if (!atEdge) return;

  const scroller = getScroller();
  if (!scroller) return;
  const max = scroller.scrollHeight - scroller.clientHeight;
  const remain = dy < 0 ? scroller.scrollTop : max - scroller.scrollTop;
  if (remain <= 0) return; // 外层也到头了，不拦截（本来就滚不动）

  e.preventDefault();
  e.stopPropagation();
  scroller.scrollTop = Math.max(0, Math.min(max, scroller.scrollTop + dy));
}

onMounted(() => {
  editor = monaco.editor.create(editorContainer.value, {
    value: props.modelValue,
    language: props.language,
    theme: themeName(),
    automaticLayout: true,
    readOnly: props.readOnly,
    /* 只读编辑被编辑时的中文提示（第四十四批），readOnly 热切换时同步更新 */
    readOnlyMessage: READ_ONLY_TIP,
    minimap: { enabled: false },
    fontSize: 13,
    /* 自动换行（第四十四批）：wordWrap 显式接管（默认关，各编辑器右上角按钮
       独立切换）。旧行为未显式接管导致「输入不换行、关闭重开又换行」漂移。 */
    wordWrap: wrapOn.value ? 'on' : 'off',
    // 行号栏减半（第三十九批）+ 动态增宽（第四十一批）：默认
    // lineNumbersMinChars:5 + lineDecorationsWidth:10 把左边灰条撑到 62px
    // （375 实测 .margin 宽）。2+1 后 ≈31px（正半）为 1 位行号基线；行数跨位时
    // fitLineNumbersWidth() 把 minChars 调成 位数+1，行号栏随位数阶梯变宽
    // （2 位行号 → 3 字符宽，以此类推）。折叠控制带 16px 保留（showFoldingControls
    // 默认，勿用 'never' 换宽度——会废掉可点的折叠箭头）。
    lineNumbersMinChars: 2,
    lineDecorationsWidth: 1,
    // 禁止滚进「最后一行下方的留白」（第三十四批补丁）：此前 true 时 iOS 触屏
    // 一滑就把内容顶进越界区，编辑器下半屏变成一大块空白（用户明确投诉）。
    // false 后：滚到底最后一行贴底；内容不足一屏则完全滚不动（滚轮即时交棒给
    // 页面，触屏滑动反而更顺）。勿用 getContentHeight()/行数×行高 去特判
    // 「一屏放得下」，滚轮/滚动条可滚范围一律以 getScrollHeight() 为准（见下方
    // 穿透逻辑），两者始终一致。
    scrollBeyondLastLine: false,
    tabSize: 4,
    /* 关闭 Monaco 内置词高亮（第四十三批）：selectionHighlight/occurrencesHighlight
     * 走 WordHighlighter 同步全文扫描，双击两击各触发一次，大文档是「双击选中
     * 约 1 秒才生效」的主嫌疑。查重高亮（下文）已覆盖任意片段 + 光标词两种
     * 场景且带防抖/缓存/上限，功能等价、成本可控。 */
    selectionHighlight: false,
    occurrencesHighlight: false,
    // 内容不足以滚动时不要把滚轮吃在编辑器里（官方开关，与上面的穿透逻辑互为兜底）
    scrollbar: { alwaysConsumeMouseWheel: false },
  });
  // 捕获阶段注册：必须早于 Monaco 内部（挂在子节点上）的 wheel 监听器
  editorContainer.value.addEventListener('wheel', onEditorWheel, {
    capture: true,
    passive: false,
  });
  // 初始内容可能已有几十上百行，建好即按位数校准行号栏宽（第四十一批）
  fitLineNumbersWidth();
  // 内容感知语言：建好先按初始内容嗅探一次（autoLanguage 开启时）
  applyAutoLanguage();
  // 换行选项重申：建实例同步布局/弹窗过渡可能顶掉 create 期的 wordWrap，
  // 同步 + 下一帧各强制拉回 wrapOn 一次，杜绝「首次不换行、重开又换行」漂移；
  // 同步那次兼作 nowrap 护栏的首帧兜底（create 后立即上内联 white-space）。
  applyWrap();
  requestAnimationFrame(applyWrap);
  editor.onDidChangeModelContent(() => {
    emit('update:modelValue', editor.getValue());
    fitLineNumbersWidth();
    scheduleLint();
    scheduleDupHighlight();
    scheduleAutoLanguage();
  });
  /* 选中查重高亮：选区变化（键入/鼠标/键盘）后比对全文重复 */
  editor.onDidChangeCursorSelection(() => {
    scheduleDupHighlight();
  });
  /* 边界框聚焦态：widget 级焦点（点击/键盘进入编辑器，含只读实例） */
  editor.onDidFocusEditorWidget(() => {
    focused.value = true;
  });
  editor.onDidBlurEditorWidget(() => {
    focused.value = false;
  });
  // 打开已有脚本时立即检查一次（无需等输入）
  if (props.lint) runLint();
  /* 探针/调试钩子（第四十三批）：生产构建无 __vueParentComponent
   * （Vue 仅 dev 构建挂此属性），CDP 冒烟/延迟探针只能经 window.__mockMonaco
   * 拿编辑器实例（findMatches 计时 / 清选区）。多实例时取第一个可见的。 */
  if (typeof window !== 'undefined') {
    const entry = {
      getEditor: () => editor,
      isActive: () => {
        const n = editor && editor.getDomNode && editor.getDomNode();
        return !!(n && n.offsetParent !== null);
      },
    };
    if (!window.__mockMonaco) window.__mockMonaco = { _eds: [] };
    window.__mockMonaco._eds.push(entry);
    window.__mockMonaco.getEditor = () => {
      const eds = window.__mockMonaco._eds;
      for (const e of eds) { try { if (e.isActive()) return e.getEditor(); } catch {} }
      return eds.length ? eds[eds.length - 1].getEditor() : null;
    };
  }
});

/* 首次外部回填标志：loadRule 之类「文档身份」写入用 setValue（不可撤销），
   后续外部更新才走 executeEdits（可撤销）——避免连按 Ctrl+Z 退回到
   mount 默认值并经 v-model 回写表单覆盖真实内容。 */
let externalFilled = false;

watch(
  () => props.modelValue,
  (val) => {
    if (!editor) return;
    const model = editor.getModel();
    if (!model) return;
    const next = val || '';
    if (next === editor.getValue()) return;
    if (!externalFilled) {
      externalFilled = true;
      editor.setValue(next);
      applyWrap(); // 外部回填后重申换行选项（重开弹窗内容经此注入）
      return;
    }
    /* 后续外部更新（罕见）用 executeEdits 整值替换，不用 setValue：
       setValue 会清空撤销历史并把光标/滚动重置回文档头（同类「值回写」事故
       见 Tabularis#731——回写覆盖新键入、撤销失效）。executeEdits 保撤销栈，
       pushUndoStop 让「外部更新」成为独立一步可撤销。
       注意：executeEdits 对 read-only 实例会被 Monaco 静默拒绝
       （codeEditorWidget.executeEdits: read only => return false，不改内容），
       只读查看器（测试面板结果区 / 请求监控详情等单实例页签复用）外部值
       变更会卡在旧内容上。被拒时降级走模型级 pushEditOperations——
       同样保撤销栈、绕过只读门禁（readOnly 是编辑器级选项，模型级编辑不受限）。 */
    const edit = { range: model.getFullModelRange(), text: next };
    if (!editor.executeEdits('external-sync', [edit])) {
      model.pushEditOperations([], [edit], () => null);
    }
    applyWrap();
    editor.pushUndoStop();
    scheduleDupHighlight();
  }
);

/* 语言热切换：测试面板结果区复用同一实例切 json/plaintext；
   autoLanguage 开启时改为「按内容嗅探 + 回退新 language」重新判定 */
watch(
  () => props.language,
  (lang) => {
    if (editor) {
      if (props.autoLanguage) {
        applyAutoLanguage();
      } else {
        const model = editor.getModel();
        if (model) monaco.editor.setModelLanguage(model, lang || 'plaintext');
      }
    }
    if ((lang || '') !== 'python') clearLintMarkers();
  }
);

/* 只读状态热切换（只读提示文案一并保持最新） */
watch(
  () => props.readOnly,
  (ro) => {
    if (editor) editor.updateOptions({ readOnly: ro, readOnlyMessage: READ_ONLY_TIP });
  }
);

/* 自动换行热切换：实例级状态，只影响本编辑器（2026-11-16 独立化） */
watch(wrapOn, applyWrap);

/* 日间/夜间切换：Monaco setTheme 是全局的，所有实例同步翻转 */
watch(isDark, () => {
  monaco.editor.setTheme(themeName());
});

onBeforeUnmount(() => {
  editorContainer.value?.removeEventListener('wheel', onEditorWheel, { capture: true });
  if (lintTimer) clearTimeout(lintTimer);
  lintTimer = null;
  lintSeq++; // 丢弃仍在途的检查响应
  if (autoLangTimer) clearTimeout(autoLangTimer);
  autoLangTimer = null;
  if (dupTimer) clearTimeout(dupTimer);
  dupTimer = null;
  clearLintMarkers();
  if (dupDecor) { dupDecor.clear(); dupDecor = null; }
  if (editor) {
    editor.dispose();
    editor = null;
  }
  cachedScroller = null;
});

/* 暴露编辑器实例：规则编辑页「美化」按钮需要读取选区、
   对选中片段执行 executeEdits（v-model 只覆盖整值读写）。 */
defineExpose({
  getEditor: () => editor,
});
</script>
