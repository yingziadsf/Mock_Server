<template>
  <div class="term-pane" @keydown="onPaneKeydown">
    <!-- 工具栏：状态 + 字符集 / 搜索 / 字号 / 复制粘贴 / 重连 -->
    <div class="term-toolbar">
      <div class="term-toolbar__left">
        <span class="term-status-dot" :class="`is-${tab.status}`" aria-hidden="true"></span>
        <span class="term-toolbar__target">{{ tab.username }}@{{ tab.host }}:{{ tab.port }}</span>
        <span class="term-toolbar__state">{{ statusText }}</span>
      </div>
      <div class="term-toolbar__right">
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <n-select
              :value="tab.encoding"
              :options="ENCODINGS"
              size="small"
              class="term-encoding-select"
              :consistent-menu-width="false"
              aria-label="终端字符集"
              @update:value="(v) => store.setTabEncoding(tab.id, v)"
            />
          </template>
          字符集：按此编码解读远程输出，查看文件乱码时切换（如 GBK）
        </n-tooltip>
        <span class="term-toolbar__sep" aria-hidden="true"></span>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="搜索终端内容"
                    :class="{ 'is-active': searchOpen }" @click="toggleSearch">
              <SearchOutlined />
            </button>
          </template>
          搜索（Ctrl+F）
        </n-tooltip>
        <span class="term-toolbar__sep" aria-hidden="true"></span>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="减小字号"
                    :disabled="store.fontSize <= 10" @click="store.fontSize -= 1">
              <FontSizeOutlined class="term-tool-btn__small" />
            </button>
          </template>
          减小字号
        </n-tooltip>
        <span class="term-font-size">{{ store.fontSize }}px</span>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="增大字号"
                    :disabled="store.fontSize >= 24" @click="store.fontSize += 1">
              <FontSizeOutlined />
            </button>
          </template>
          增大字号
        </n-tooltip>
        <span class="term-toolbar__sep" aria-hidden="true"></span>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="复制选中内容" @click="copySelection">
              <CopyOutlined />
            </button>
          </template>
          {{ copyTip }}
        </n-tooltip>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="粘贴剪贴板内容" @click="pasteClipboard">
              <SnippetsOutlined />
            </button>
          </template>
          {{ pasteTip }}
        </n-tooltip>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="终端设置" @click="settingsOpen = true">
              <SettingOutlined />
            </button>
          </template>
          终端设置（复制粘贴 / 会话保持 / 回滚行数 / 外观）
        </n-tooltip>
        <span class="term-toolbar__sep" aria-hidden="true"></span>
        <n-tooltip trigger="hover" :delay="400">
          <template #trigger>
            <button type="button" class="term-tool-btn" aria-label="重新连接"
                    :disabled="tab.status === 'connected' || tab.status === 'connecting'"
                    @click="store.reconnectTab(tab.id)">
              <ReloadOutlined />
            </button>
          </template>
          重新连接
        </n-tooltip>
      </div>
    </div>

    <!-- 搜索条（xterm-addon-search，VS Code 风格：Aa 区分大小写 / ab 全词匹配 / .* 正则） -->
    <div v-if="searchOpen" class="term-search">
      <n-input
        ref="searchInputRef"
        v-model:value="searchText"
        size="small"
        placeholder="搜索终端内容…（Enter 下一个 / Shift+Enter 上一个）"
        clearable
        @keydown.enter.exact.prevent="findNext"
        @keydown.shift.enter.prevent="findPrev"
        @keyup.esc="toggleSearch"
      >
        <template #suffix>
          <div class="term-search__flags">
            <button
              type="button"
              class="term-search__flag"
              :class="{ 'is-on': searchOptions.caseSensitive }"
              :aria-pressed="searchOptions.caseSensitive"
              aria-label="区分大小写"
              title="区分大小写"
              @mousedown.prevent
              @click="toggleFlag('caseSensitive')"
            >Aa</button>
            <button
              type="button"
              class="term-search__flag"
              :class="{ 'is-on': searchOptions.wholeWord }"
              :aria-pressed="searchOptions.wholeWord"
              aria-label="全词匹配"
              title="全词匹配"
              @mousedown.prevent
              @click="toggleFlag('wholeWord')"
            >ab</button>
            <button
              type="button"
              class="term-search__flag"
              :class="{ 'is-on': searchOptions.regex }"
              :aria-pressed="searchOptions.regex"
              aria-label="使用正则表达式"
              title="使用正则表达式"
              @mousedown.prevent
              @click="toggleFlag('regex')"
            >.*</button>
          </div>
        </template>
      </n-input>
      <span class="term-search__count" :class="{ 'is-error': searchRegexInvalid }" aria-live="polite">{{ searchCountLabel }}</span>
      <button type="button" class="term-tool-btn" aria-label="上一个匹配" @click="findPrev">
        <UpOutlined />
      </button>
      <button type="button" class="term-tool-btn" aria-label="下一个匹配" @click="findNext">
        <DownOutlined />
      </button>
      <button type="button" class="term-tool-btn" aria-label="关闭搜索" @click="toggleSearch">
        <CloseOutlined />
      </button>
    </div>

    <!-- xterm 宿主 -->
    <div class="term-body">
      <div ref="hostRef" class="term-host"></div>
      <!-- 连接中遮罩 -->
      <div v-if="tab.status === 'connecting'" class="term-overlay">
        <n-spin size="large" />
        <p class="term-overlay__text">正在连接 {{ tab.host }}:{{ tab.port }} …</p>
      </div>
      <!-- 断开 / 错误遮罩 -->
      <div v-else-if="tab.status === 'disconnected' || tab.status === 'error'" class="term-overlay">
        <div class="term-overlay__card">
          <DisconnectOutlined class="term-overlay__icon" />
          <p class="term-overlay__title">{{ tab.status === 'error' ? '连接失败' : '连接已断开' }}</p>
          <p class="term-overlay__text">{{ tab.detail || '连接已断开' }}</p>
          <div class="term-overlay__actions">
            <n-button type="primary" size="small" @click="store.reconnectTab(tab.id)">
              <template #icon><ReloadOutlined /></template>
              重新连接
            </n-button>
            <n-button size="small" quaternary @click="store.closeTab(tab.id)">关闭标签</n-button>
          </div>
        </div>
      </div>
    </div>

    <!-- 状态栏 -->
    <div class="term-statusbar">
      <span>{{ tab.host }}:{{ tab.port }}</span>
      <span class="term-statusbar__sep" aria-hidden="true">·</span>
      <span>{{ tab.cols }}×{{ tab.rows }}</span>
      <span class="term-statusbar__sep" aria-hidden="true">·</span>
      <span>{{ tab.latency != null ? `延迟 ${tab.latency}ms` : '延迟 —' }}</span>
      <span class="term-statusbar__sep" aria-hidden="true">·</span>
      <span>{{ encodingLabel }}</span>
      <span class="term-statusbar__grow"></span>
      <span class="term-statusbar__hint">{{ shortcutHint }}</span>
    </div>

    <!-- 终端设置（仿 Xshell 会话属性） -->
    <TerminalSettingsModal v-model:show="settingsOpen" />
  </div>
</template>

<script setup>
import { computed, nextTick, onActivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import { Terminal } from 'xterm';
import { FitAddon } from 'xterm-addon-fit';
import { SearchAddon } from 'xterm-addon-search';
import { WebLinksAddon } from 'xterm-addon-web-links';
import 'xterm/css/xterm.css';
import {
  CloseOutlined,
  CopyOutlined,
  DisconnectOutlined,
  DownOutlined,
  FontSizeOutlined,
  ReloadOutlined,
  SearchOutlined,
  SettingOutlined,
  SnippetsOutlined,
  UpOutlined,
} from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { useTheme } from '@/composables/useTheme';
import { useTerminalStore, TERMINAL_FONTS } from '@/store/terminal';
import { useFeaturesStore } from '@/store/features';
import { TERMINAL_ENCODINGS } from '@/utils/terminal-connection';
import { parseOsc7, registerFileLinks } from '@/utils/terminal-file-links';
import { openRemoteFile } from '@/utils/terminal-file-viewer';
import { installSelectionClamp, installSelectionDragGuard, trimTrailingBlanks } from '@/utils/terminal-selection';
import { resolveCtrlCAction } from '@/utils/terminal-shortcuts';
import TerminalSettingsModal from '@/components/terminal/TerminalSettingsModal.vue';

const props = defineProps({
  tab: { type: Object, required: true },
});

const store = useTerminalStore();
const features = useFeaturesStore();
const { isDark } = useTheme();
const ENCODINGS = TERMINAL_ENCODINGS;
const encodingLabel = computed(() =>
  (ENCODINGS.find((e) => e.value === props.tab.encoding) || {}).label || props.tab.encoding);

/* SYNC-TOKENS：xterm 主题色必须字面量（同 naive-theme.js 约定），
   浅/深两套镜像 tokens.css 的语义色与中性色。 */
const THEMES = {
  light: {
    background: '#FFFFFF',
    foreground: '#1A1A2E',
    cursor: '#2563EB',
    cursorAccent: '#FFFFFF',
    selectionBackground: '#DBEAFE',
    black: '#1A1A2E', red: '#CF1322', green: '#237804', yellow: '#A85C00',
    blue: '#2563EB', magenta: '#A626A4', cyan: '#0E7490', white: '#595959',
    brightBlack: '#767676', brightRed: '#F5222D', brightGreen: '#389E0D',
    brightYellow: '#D48806', brightBlue: '#5D97F2', brightMagenta: '#D3499B',
    brightCyan: '#13A8A8', brightWhite: '#E8E8E8',
  },
  dark: {
    background: '#131722',
    foreground: '#D4D4D4',
    cursor: '#7AA5F8',
    cursorAccent: '#131722',
    selectionBackground: '#2B3B5C',
    black: '#3A4356', red: '#FF7875', green: '#95DE64', yellow: '#FFC069',
    blue: '#7AA5F8', magenta: '#E070C8', cyan: '#5CDBD3', white: '#D4D4D4',
    brightBlack: '#8C8C8C', brightRed: '#FFA39E', brightGreen: '#B7EB8F',
    brightYellow: '#FFE58F', brightBlue: '#9BC0FB', brightMagenta: '#F0A0D8',
    brightCyan: '#87E8DE', brightWhite: '#FFFFFF',
  },
};
/* SYNC-TOKENS：搜索高亮装饰色必须字面量 #RRGGBB（xterm-addon-search 强制格式），
   浅/深两套镜像主题语义：普通匹配淡黄、当前匹配橙色。 */
const SEARCH_DECORATIONS = {
  light: {
    matchBackground: '#FFF1B8', matchBorder: '#E8C547', matchOverviewRuler: '#E8C547',
    activeMatchBackground: '#FFB020', activeMatchBorder: '#E08900', activeMatchColorOverviewRuler: '#E08900',
  },
  dark: {
    matchBackground: '#5C4A1E', matchBorder: '#8A6A1E', matchOverviewRuler: '#8A6A1E',
    activeMatchBackground: '#B07A14', activeMatchBorder: '#D9A227', activeMatchColorOverviewRuler: '#D9A227',
  },
};
const searchDecorations = computed(() => SEARCH_DECORATIONS[isDark.value ? 'dark' : 'light']);
const FONT_STACKS = Object.fromEntries(TERMINAL_FONTS.map((f) => [f.value, f.stack]));
const fontStack = computed(() => FONT_STACKS[store.settings.fontFamily] || FONT_STACKS.cascadia);
/* 复制粘贴模式：mouse = 选中即复制 + 右键粘贴；keyboard = Ctrl+C / Ctrl+V */
const mouseMode = computed(() => store.settings.copyPasteMode === 'mouse');
const copyTip = computed(() => (mouseMode.value
  ? '复制选中（Ctrl+C / Ctrl+Shift+C，鼠标选中即自动复制）'
  : '复制选中（Ctrl+C）'));
const pasteTip = computed(() => (mouseMode.value
  ? '粘贴（Ctrl+V 或终端内点右键）'
  : '粘贴（Ctrl+V）'));
const shortcutHint = computed(() => ((mouseMode.value
  ? '选中即复制 · Ctrl+V / 右键粘贴 · Ctrl+C 复制/中断 · Ctrl+F 搜索'
  : 'Ctrl+C 复制/中断 · Ctrl+V 粘贴 · Ctrl+F 搜索')
  + ' · Ctrl+点击文件名打开'));

const hostRef = ref(null);
const searchInputRef = ref(null);
const searchOpen = ref(false);
const searchText = ref('');
const searchResultIndex = ref(-1);
const searchResultCount = ref(0);
const searchSearched = ref(false); /* 是否已按当前关键词执行过查找 */
const searchRegexInvalid = ref(false); /* 正则模式且表达式非法 */
/* VS Code 式搜索开关：区分大小写 / 全词匹配 / 正则表达式 */
const searchOptions = reactive({ caseSensitive: false, wholeWord: false, regex: false });
/* 匹配计数标签：第几个 / 总数（onDidChangeResults 需开启 decorations 才会触发） */
const searchCountLabel = computed(() => {
  if (!searchText.value || !searchSearched.value) return '';
  if (searchRegexInvalid.value) return '正则无效';
  if (!searchResultCount.value) return '无结果';
  if (searchResultIndex.value < 0) return `共 ${searchResultCount.value} 处`;
  return `${searchResultIndex.value + 1} / ${searchResultCount.value}`;
});
const settingsOpen = ref(false);

let term = null;
let fitAddon = null;
let searchAddon = null;
let resizeObserver = null;
let fitRaf = 0;
let attachedConn = null;
let disposeSelectionGuard = null;
let disposeSearchResults = null;

const statusText = computed(() => ({
  connecting: '连接中…',
  hostkey: '等待主机密钥确认',
  connected: '已连接',
  disconnected: '已断开',
  error: '连接失败',
  closed: '已关闭',
}[props.tab.status] || props.tab.status));

function scheduleFit() {
  if (fitRaf) cancelAnimationFrame(fitRaf);
  fitRaf = requestAnimationFrame(() => {
    fitRaf = 0;
    if (!term || !fitAddon || !hostRef.value) return;
    if (hostRef.value.clientWidth < 10 || hostRef.value.clientHeight < 10) return;
    try {
      fitAddon.fit();
      if (props.tab.conn) props.tab.conn.resize(term.cols, term.rows);
    } catch { /* 宿主尚未布局完成 */ }
  });
}

function attachConn(conn) {
  if (!term || !conn || attachedConn === conn) return;
  attachedConn = conn;
  conn.attach((bytes) => term.write(bytes));
  // 接入时把当前真实窗口尺寸同步给远端
  if (conn.status === 'connected') conn.resize(term.cols, term.rows);
}

/* 聚焦终端命令行：立即 + 下一帧 + 150ms 兜底。
   n-tabs 懒挂载 / 路由过渡期间宿主可能还在 display:none，此时 focus()
   会被静默丢弃，延时重试保证焦点最终落进终端命令行。 */
function focusTerm() {
  if (term) term.focus();
}
function focusTermSoon() {
  focusTerm();
  nextTick(focusTerm);
  setTimeout(focusTerm, 150);
}

onMounted(() => {
  term = new Terminal({
    fontFamily: fontStack.value,
    fontSize: store.fontSize,
    lineHeight: 1.2,
    cursorBlink: store.settings.cursorBlink,
    cursorStyle: store.settings.cursorStyle,
    cursorWidth: 2, // 竖线光标加宽到 2px（默认 1px 太细不易定位）
    scrollback: store.settings.scrollback,
    theme: THEMES[isDark.value ? 'dark' : 'light'],
    allowTransparency: false,
    convertEol: false,
    rightClickSelectsWord: false,
    /* SearchAddon 的 decorations（全匹配高亮 + onDidChangeResults 计数）走
       registerDecoration proposed API，不开此项每次查找直接抛异常（第七十批修复） */
    allowProposedApi: true,
  });
  fitAddon = new FitAddon();
  searchAddon = new SearchAddon();
  disposeSearchResults = searchAddon.onDidChangeResults(({ resultIndex, resultCount }) => {
    searchSearched.value = true;
    searchResultIndex.value = resultIndex;
    searchResultCount.value = resultCount;
  });
  term.loadAddon(fitAddon);
  term.loadAddon(searchAddon);
  term.loadAddon(new WebLinksAddon());
  term.open(hostRef.value);
  // 选区钳位：拖选不越过行内最后一个可见字符（详见 utils/terminal-selection.js）
  installSelectionClamp(term);
  // 拖拽状态兜底：mouseup 丢失后选区会跟着鼠标无限拉伸，这里强制收尾
  disposeSelectionGuard = installSelectionDragGuard(term);
  scheduleFit();
  focusTermSoon(); // 打开终端自动聚焦命令行

  // 浏览器实测调试句柄（同 __mockMonaco 惯例）：按 tabId 定位 term 实例
  if (typeof window !== 'undefined') {
    window.__mockTerminalPanes = window.__mockTerminalPanes || [];
    window.__mockTerminalPanes.push({
      tabId: props.tab.id,
      term,
      // 测试直通车：绕过 Ctrl+Click 直接打开远程文件弹窗
      openFile: (p) => openRemoteFile(props.tab, {
        path: p, cwd: props.tab.cwd || '',
      }),
    });
  }

  /* ── 远程文件打开（Ctrl+点击文件名）─────────────────────────
     ① OSC 7 当前目录跟踪：后端在会话建立时注入 shell 钩子，每次出提示符
        输出 OSC 7（file://host/path），在此解析成 tab.cwd 供相对路径解析。
     ② 文件名链接探测：悬停时提取候选文件名 → 后端 SFTP stat 验证真实
        存在 → 加下划线；Ctrl/⌘+左键打开文件查看/编辑弹窗。 */
  term.parser.registerOscHandler(7, (data) => {
    const p = parseOsc7(data);
    if (p) props.tab.cwd = p;
    return false; // 不独占：其它 OSC 7 处理器继续
  });
  registerFileLinks(term, {
    isEnabled: () => features.terminalFilePreviewEnabled
      && !!(props.tab.conn && props.tab.connId
      && props.tab.status === 'connected'),
    getCwd: () => props.tab.cwd,
    connId: () => props.tab.connId,
    onOpen: (sel) => openRemoteFile(props.tab, sel),
  });

  term.onData((data) => {
    if (props.tab.conn) props.tab.conn.sendInput(data);
  });
  term.onResize(({ cols, rows }) => {
    props.tab.cols = cols;
    props.tab.rows = rows;
  });
  // 快捷键（preventDefault 拦下浏览器默认行为）：
  //   两模式统一：Ctrl+C 有选中→复制，无选中→SIGINT；Ctrl+Shift+C 复制兜底。
  //   Ctrl+C 不再关闭会话（关闭请用标签按钮或远端 exit）。
  //   Ctrl+V = 粘贴（放行浏览器原生 paste，经 xterm textarea 进终端）；
  //   Ctrl+F = 打开终端内搜索（阻止浏览器查找栏）。
  term.attachCustomKeyEventHandler((ev) => {
    if (ev.type !== 'keydown') return true;
    const mod = ev.ctrlKey || ev.metaKey;
    if (mod && !ev.altKey) {
      if (ev.code === 'KeyC') {
        const action = resolveCtrlCAction({
          shiftKey: ev.shiftKey,
          hasSelection: !!(term && term.hasSelection()),
        });
        if (action === 'copy') {
          ev.preventDefault();
          copySelection();
          return false;
        }
        return true; // 无选中：Ctrl+C = 中断信号，交给终端
      }
      if (ev.code === 'KeyV') {
        // Ctrl+V（或 Ctrl+Shift+V）= 粘贴：必须返回 false 让 xterm 跳过本次按键——
        // xterm 内部会把 Ctrl+V 当控制字符 \x16 下发并 preventDefault，
        // 浏览器原生 paste 事件永远不会触发（这正是此前只有 Ctrl+Shift+V 能粘贴的根因）。
        // 整段放行后由浏览器 paste 事件走 xterm 的 paste 监听进终端
        // （http 内网也能取到 clipboardData，无需异步剪贴板 API）。
        // 鼠标模式此前屏蔽键盘粘贴（只走右键），现统一放行 Ctrl+V，右键粘贴仍保留。
        return false;
      }
      if (ev.code === 'KeyF') {
        ev.preventDefault();
        openSearch();
        return false;
      }
    }
    return true;
  });

  // 鼠标选中即复制（仅鼠标模式）：mouseup 时选区已定型，静默写剪贴板，
  // 不弹提示避免拖选过程刷屏；双击选词 / 三击选行同样以 mouseup 收尾。
  hostRef.value.addEventListener('mouseup', onTermMouseup);
  // 浏览器原生复制事件：剥行尾空白（键盘模式右键菜单等入口）
  hostRef.value.addEventListener('copy', onTermCopy);
  // 右键直接粘贴（仅鼠标模式）：拦掉浏览器上下文菜单，读剪贴板写入远端；
  // 键盘模式不拦截，右键保留浏览器原生菜单（含复制/粘贴项）。
  hostRef.value.addEventListener('contextmenu', onTermContextmenu);
  // 点终端任意位置（含外圈 padding 空白）都把焦点拉回命令行
  hostRef.value.addEventListener('mousedown', onTermMousedown);
  // 输入跟随系统输入法：不拦截任何按键 / 组字事件，xterm 原生
  // keydown + CompositionHelper 链路生效——系统输入法切到中文即打中文，
  // 切到英文即英文，打开会话无需任何默认模式开关。

  attachConn(props.tab.conn);
  resizeObserver = new ResizeObserver(scheduleFit);
  resizeObserver.observe(hostRef.value);
});

/* keep-alive 切回：重新 fit + 聚焦（切走期间窗口尺寸可能已变） */
onActivated(() => {
  nextTick(() => {
    scheduleFit();
    focusTermSoon();
  });
});

/* 标签间切换（组件不卸载，只切显示）：激活的标签重新 fit + 聚焦，
   光标只有在聚焦态才闪烁，失焦的标签保持空心光标 */
watch(() => store.activeTabId, (id) => {
  if (id !== props.tab.id) return;
  nextTick(() => {
    scheduleFit();
    focusTermSoon();
  });
});

/* 连接就绪：聚焦 + 补同步字符集。
   hostkey 等待期服务端只认 hostkey_confirm 帧，期间改过的字符集
   在这里（connected 后）补发一次；正常情况 ack 已使两边一致。 */
watch(() => props.tab.status, (status) => {
  if (status !== 'connected') return;
  const conn = props.tab.conn;
  if (conn && conn.encoding !== props.tab.encoding) {
    conn.setEncoding(props.tab.encoding);
  }
  if (store.activeTabId === props.tab.id) focusTermSoon();
});

/* 重连会换新连接对象：重新接入输出 */
watch(() => props.tab.conn, (conn) => {
  attachedConn = null;
  if (term) term.reset();
  attachConn(conn);
});

watch(isDark, (dark) => {
  if (term) term.options.theme = THEMES[dark ? 'dark' : 'light'];
});
watch(() => store.fontSize, (size) => {
  if (term) {
    term.options.fontSize = size;
    scheduleFit();
  }
});
/* 终端设置实时联动（保存即生效，无需重连） */
watch(() => store.settings.scrollback, (v) => {
  if (term) term.options.scrollback = v;
});
watch(() => store.settings.cursorStyle, (v) => {
  if (term) term.options.cursorStyle = v;
});
watch(() => store.settings.cursorBlink, (v) => {
  if (term) term.options.cursorBlink = v;
});
watch(fontStack, (stack) => {
  if (term) {
    term.options.fontFamily = stack;
    scheduleFit(); // 字宽变化 → 重新 fit 并同步远端 PTY
  }
});

/* 关键词变化后旧计数失效：重置，待下一次查找由 onDidChangeResults 更新 */
watch(searchText, () => {
  searchSearched.value = false;
  searchRegexInvalid.value = false;
  searchResultIndex.value = -1;
  searchResultCount.value = 0;
});

function toggleSearch() {
  searchOpen.value = !searchOpen.value;
  if (searchOpen.value) {
    nextTick(() => searchInputRef.value?.focus());
  } else if (term) {
    searchAddon.clearDecorations();
    searchSearched.value = false;
    searchRegexInvalid.value = false;
    searchResultIndex.value = -1;
    searchResultCount.value = 0;
    term.focus();
  }
}
/* Ctrl+F：已打开则聚焦并全选关键词，未打开则打开 */
function openSearch() {
  if (!searchOpen.value) searchOpen.value = true;
  nextTick(() => {
    searchInputRef.value?.focus();
    searchInputRef.value?.select();
  });
}
/* 焦点在工具栏 / 搜索框时的兜底：xterm 自定义处理器只覆盖终端 textarea
   聚焦态；defaultPrevented 说明 xterm 已处理，不重复触发。
   Ctrl+F 打开搜索；Ctrl+C 有选中→复制，无选中→发送 SIGINT（不再关会话）。
   输入框内保留浏览器原生复制语义。 */
function onPaneKeydown(ev) {
  if (ev.defaultPrevented) return;
  if (!(ev.ctrlKey || ev.metaKey) || ev.altKey) return;
  if (ev.code === 'KeyF') {
    ev.preventDefault();
    openSearch();
    return;
  }
  if (ev.code === 'KeyC') {
    const t = ev.target;
    const editable = !!(t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable));
    const action = resolveCtrlCAction({
      shiftKey: ev.shiftKey,
      hasSelection: !!(term && term.hasSelection()),
      editable,
    });
    if (action === 'native') return;
    ev.preventDefault();
    if (action === 'copy') {
      copySelection();
    } else if (props.tab.conn) {
      props.tab.conn.sendInput('\x03');
      focusTerm();
    }
  }
}
/* 带 decorations 查找：抛异常（如 proposedApi 未开）时降级为普通查找，
   保证搜索永远可用——最多损失高亮与计数，不能让 Enter/Shift+Enter 静默失效 */
function runSearch(method, keyword, options) {
  /* 正则模式下非法表达式 addon 内部 new RegExp 会直接抛，先在 UI 层拦截 */
  if (searchOptions.regex) {
    try {
      new RegExp(keyword);
    } catch {
      searchRegexInvalid.value = true;
      searchSearched.value = true;
      searchResultIndex.value = -1;
      searchResultCount.value = 0;
      return false;
    }
  }
  searchRegexInvalid.value = false;
  searchSearched.value = true;
  const opts = { ...options, ...searchOptions };
  try {
    return searchAddon[method](keyword, { ...opts, decorations: searchDecorations.value });
  } catch {
    try {
      searchAddon.clearDecorations();
      return searchAddon[method](keyword, opts);
    } catch { return false; }
  }
}
function findNext() {
  if (searchText.value) runSearch('findNext', searchText.value, { incremental: true });
}
function findPrev() {
  if (searchText.value) runSearch('findPrevious', searchText.value, {});
}
/* 切换开关：立即按新条件从头重查（VS Code 行为），焦点保持在输入框 */
function toggleFlag(key) {
  searchOptions[key] = !searchOptions[key];
}
watch(searchOptions, () => {
  if (searchText.value && searchOpen.value) {
    runSearch('findNext', searchText.value, {});
  }
});

/* 剪贴板写入：安全上下文优先 Clipboard API；http 内网 / 授权被拒时
   回退隐藏 textarea + execCommand('copy')，两条路都失败才提示 */
async function writeClipboard(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch { /* 落入 execCommand 回退 */ }
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none;';
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, ta.value.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  document.body.removeChild(ta);
  return ok;
}

async function copySelection() {
  const sel = term ? term.getSelection() : '';
  if (!sel) {
    message.info('请先在终端中选中要复制的内容');
    return;
  }
  const ok = await writeClipboard(trimTrailingBlanks(sel));
  if (ok) message.success('已复制选中内容');
  else message.warning('复制失败：浏览器限制了剪贴板访问');
  if (term) term.focus();
}

async function pasteClipboard() {
  try {
    const text = await navigator.clipboard.readText();
    if (text && props.tab.conn) {
      props.tab.conn.sendInput(text);
      if (term) term.focus();
    }
  } catch {
    message.info(mouseMode.value
      ? '浏览器限制了剪贴板读取，请允许剪贴板权限后重试'
      : '浏览器限制了剪贴板读取，请在终端内按 Ctrl+V 粘贴');
    if (term) term.focus();
  }
}

/* 鼠标选中即复制（仅鼠标模式）：mouseup 时选区已定型，静默写剪贴板
   （失败不打扰，工具栏复制按钮 / 复制快捷键仍带结果提示）。
   trimTrailingBlanks 去掉行尾空白，与选区钳位双保险。 */
function onTermMouseup() {
  if (!mouseMode.value || !term || !term.hasSelection()) return;
  const sel = term.getSelection();
  if (sel) writeClipboard(trimTrailingBlanks(sel));
  /* 焦点还给终端：writeClipboard 的 execCommand 回退会临时聚焦隐藏 textarea，
     结束后焦点落在 body——不还回去，选中后继续键入的字符全部丢失，
     而且选区进入 inactive 渲染。 */
  term.focus();
}

/* 浏览器原生复制（Ctrl+C / 右键菜单复制）：钳位后 selectionText 一般已无
   行尾空白，这里再剥一层，覆盖键盘模式右键菜单等入口。 */
function onTermCopy(ev) {
  if (!term) return;
  const sel = term.getSelection();
  if (!sel) return;
  const trimmed = trimTrailingBlanks(sel);
  if (trimmed === sel) return;
  if (ev.clipboardData) {
    ev.clipboardData.setData('text/plain', trimmed);
    ev.preventDefault();
  }
}

/* 右键直接粘贴（仅鼠标模式）：拦掉浏览器上下文菜单 */
function onTermContextmenu(ev) {
  if (!mouseMode.value) return;
  ev.preventDefault();
  pasteClipboard();
}

/* 点终端任意位置都把焦点拉回命令行 */
function onTermMousedown() {
  focusTerm();
}

onBeforeUnmount(() => {
  if (resizeObserver) resizeObserver.disconnect();
  if (fitRaf) cancelAnimationFrame(fitRaf);
  if (disposeSelectionGuard) {
    disposeSelectionGuard();
    disposeSelectionGuard = null;
  }
  if (disposeSearchResults) {
    disposeSearchResults.dispose();
    disposeSearchResults = null;
  }
  if (hostRef.value) {
    hostRef.value.removeEventListener('mouseup', onTermMouseup);
    hostRef.value.removeEventListener('copy', onTermCopy);
    hostRef.value.removeEventListener('contextmenu', onTermContextmenu);
    hostRef.value.removeEventListener('mousedown', onTermMousedown);
  }
  if (typeof window !== 'undefined' && window.__mockTerminalPanes) {
    window.__mockTerminalPanes = window.__mockTerminalPanes
      .filter((p) => p.term !== term);
  }
  if (term) term.dispose();
  term = null;
  // 连接归 store 管：组件卸载不关连接（keep-alive 场景）
});
</script>

<style scoped>
.term-pane {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

/* ── 工具栏 ─────────────────────────────────────────────────── */
.term-toolbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  padding: var(--sp-1) var(--sp-2);
  border-bottom: 1px solid var(--border-split);
  background: var(--bg-container);
}
.term-toolbar__left {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}
.term-toolbar__target {
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.term-toolbar__state {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  white-space: nowrap;
}
.term-toolbar__right {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 0 0 auto;
}
.term-toolbar__sep {
  width: 1px;
  height: 16px;
  background: var(--border-split);
  margin: 0 var(--sp-1);
}
.term-encoding-select {
  width: 108px;
  flex: 0 0 auto;
}
.term-encoding-select :deep(.n-base-selection-label) {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
}
.term-font-size {
  font-size: var(--fs-xs);
  color: var(--text-secondary);
  min-width: 34px;
  text-align: center;
}
.term-tool-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  transition: background var(--dur-fast) var(--ease-out), color var(--dur-fast) var(--ease-out);
}
.term-tool-btn:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--brand-600);
}
.term-tool-btn:disabled {
  color: var(--text-disabled);
  cursor: not-allowed;
}
.term-tool-btn.is-active {
  background: var(--bg-selected);
  color: var(--brand-600);
}
.term-tool-btn :deep(svg) {
  width: 15px;
  height: 15px;
}
.term-tool-btn__small :deep(svg) {
  width: 12px;
  height: 12px;
}

/* ── 搜索条 ─────────────────────────────────────────────────── */
.term-search {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  padding: var(--sp-1) var(--sp-2);
  background: var(--bg-page-alt);
  border-bottom: 1px solid var(--border-split);
}
.term-search .n-input {
  max-width: 320px;
}
/* 匹配计数：第几个 / 总数，等宽数字避免跳动 */
.term-search__count {
  flex: 0 0 auto;
  min-width: 64px;
  font-size: 12px;
  line-height: 1;
  color: var(--text-tertiary);
  text-align: center;
  font-variant-numeric: tabular-nums;
  user-select: none;
}
.term-search__count.is-error {
  color: #CF1322; /* SYNC-TOKENS：错误提示色，字面量 */
}
/* VS Code 式搜索开关（Aa / ab / .*）：内嵌输入框右侧，激活态蓝底 */
.term-search__flags {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-right: 2px;
}
.term-search__flag {
  border: none;
  background: transparent;
  cursor: pointer;
  height: 20px;
  min-width: 20px;
  padding: 0 4px;
  border-radius: 3px;
  font-size: 12px;
  line-height: 1;
  color: var(--text-secondary);
  font-family: var(--font-family-mono, monospace);
  user-select: none;
}
.term-search__flag:hover {
  background: var(--bg-hover);
}
/* 激活态：SYNC-TOKENS 主题蓝必须字面量 */
.term-search__flag.is-on {
  background: rgba(37, 99, 235, 0.18);
  color: #2563EB;
  font-weight: 600;
}
.term-search__flag.is-on:hover {
  background: rgba(37, 99, 235, 0.28);
}

/* ── 终端主体 ───────────────────────────────────────────────── */
.term-body {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
}
.term-host {
  position: absolute;
  inset: 0;
  padding: var(--sp-2) 0 var(--sp-2) var(--sp-2);
}
.term-host :deep(.xterm) {
  height: 100%;
}
/* 选区层压在文字层之下（第六十六批）：xterm 靠给每个被选单元格挂
   .xterm-decoration-top（position:relative + z-index:2）把文字抬到
   .xterm-selection（absolute + z-index:1）之上；这个抬升一旦没生效
   （整行重绘 / 单元格 DOM 复用 / 合成层差异），不透明的选区底色
   （浅色 #DBEAFE）就会把文字整片盖住，只剩矩形右边界外的几个字符。
   结构上兜一层：选区层 z-index:0、行层 z-index:1 —— 文字永远在选区之上，
   高亮靠被选单元格自身的背景色照常显示（选区层只兜列选的外圈与空白格）。
   回归：tests/js/test_terminal_selection_visibility.cjs。 */
.term-host :deep(.xterm-selection) {
  z-index: 0 !important;
}
.term-host :deep(.xterm-rows) {
  position: relative;
  z-index: 1;
}
/* 光标闪烁修复：xterm 5.3.0 DOM 渲染器把 bar 光标画成 inset box-shadow，
   而官方 blink 关键帧只切换 border-bottom-style（仅对 underline 生效），
   导致 cursorBlink:true 的 bar 光标从不闪烁。这里用自己的关键帧覆盖：
   50% 时隐藏 box-shadow。闪烁类仅在终端聚焦时由 xterm 挂上，行为不变。 */
.term-host :deep(.xterm-cursor.xterm-cursor-blink.xterm-cursor-bar) {
  animation: term-bar-blink 1s step-end infinite !important;
}
@keyframes term-bar-blink {
  50% { box-shadow: none; }
}
/* 输入跟随系统输入法：不强制 ime-mode，浏览器默认行为即所见即所得 */
.term-host :deep(.xterm-viewport) {
  /* 滚动条用终端自己的视觉语言：细轨 + 半透明品牌色 thumb */
  scrollbar-width: thin;
  scrollbar-color: var(--border-base) transparent;
}
.term-host :deep(.xterm-viewport::-webkit-scrollbar) {
  width: 8px;
}
.term-host :deep(.xterm-viewport::-webkit-scrollbar-track) {
  background: transparent;
}
.term-host :deep(.xterm-viewport::-webkit-scrollbar-thumb) {
  background: var(--border-base);
  border-radius: 4px;
}
.term-host :deep(.xterm-viewport::-webkit-scrollbar-thumb:hover) {
  background: var(--text-tertiary);
}

/* ── 遮罩（连接中 / 断开） ──────────────────────────────────── */
.term-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
  background: var(--bg-container);
  background: color-mix(in srgb, var(--bg-container) 72%, transparent);
  backdrop-filter: blur(2px);
  z-index: 5;
}
.term-overlay__card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-6) var(--sp-8);
  background: var(--bg-elevated);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-md);
  max-width: 420px;
  text-align: center;
}
.term-overlay__icon {
  width: 32px;
  height: 32px;
  color: var(--text-tertiary);
}
.term-overlay__title {
  margin: 0;
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text-primary);
}
.term-overlay__text {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--text-secondary);
  word-break: break-all;
}
.term-overlay__actions {
  display: flex;
  gap: var(--sp-2);
  margin-top: var(--sp-2);
}

/* ── 状态栏 ─────────────────────────────────────────────────── */
.term-statusbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: 3px var(--sp-3);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  border-top: 1px solid var(--border-split);
  background: var(--bg-container);
  font-family: var(--font-mono);
}
.term-statusbar__grow {
  flex: 1;
}
.term-statusbar__hint {
  font-family: var(--font-sans);
}

/* ── 状态点 ─────────────────────────────────────────────────── */
.term-status-dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text-disabled);
}
.term-status-dot.is-connected {
  background: var(--success-text);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--success-text) 18%, transparent);
}
.term-status-dot.is-connecting,
.term-status-dot.is-hostkey {
  background: var(--warning-text);
  animation: term-dot-pulse 1.2s var(--ease-inout) infinite;
}
.term-status-dot.is-disconnected,
.term-status-dot.is-error {
  background: var(--error-text);
}
@keyframes term-dot-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

@media (max-width: 767px) {
  .term-statusbar__hint {
    display: none;
  }
  /* 小屏工具栏让位：字符集收窄、字号数字与状态文案隐藏 */
  .term-encoding-select {
    width: 92px;
  }
  .term-font-size,
  .term-toolbar__state {
    display: none;
  }
}
</style>