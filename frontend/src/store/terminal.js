/* ══════════════════════════════════════════════════════════════════
   Web 终端 · 会话与标签页状态（Pinia）

   连接对象（TerminalConnection）挂在 tab 上但 markRaw 脱离响应式——
   WebSocket / xterm 实例不能被 Proxy 包裹。连接生命周期独立于组件：
   页面被 keep-alive 缓存时切菜单不断线；登出（token 清空）统一收尾。
   ══════════════════════════════════════════════════════════════════ */
import { computed, markRaw, reactive, ref, watch } from 'vue';
import { defineStore } from 'pinia';
import { terminalApi } from '@/api';
import { TerminalConnection, normalizeEncoding } from '@/utils/terminal-connection';
import { purgeConnTabs } from '@/utils/terminal-file-viewer';

const PANEL_KEY = 'mock_terminal_panel_collapsed';
const FONT_KEY = 'mock_terminal_font_size';
const ENC_KEY_PREFIX = 'mock_terminal_encoding_';
const ENCS_KEY = 'mock_terminal_encodings';
const SETTINGS_KEY = 'mock_terminal_settings';

/* 终端字体选项（仿 Xshell 外观设置）：value 入库，stack 进 xterm */
export const TERMINAL_FONTS = [
  { value: 'cascadia', label: 'Cascadia Code', stack: "'Cascadia Code', Consolas, 'JetBrains Mono', 'Courier New', monospace" },
  { value: 'consolas', label: 'Consolas', stack: "Consolas, 'Cascadia Code', 'Courier New', monospace" },
  { value: 'jetbrains', label: 'JetBrains Mono', stack: "'JetBrains Mono', Consolas, 'Courier New', monospace" },
  { value: 'courier', label: 'Courier New', stack: "'Courier New', Consolas, monospace" },
];

/* 终端全局设置默认值（仿 Xshell「默认会话属性」，本机 localStorage 持久化）：
   copyPasteMode  mouse = 选中即复制 + 右键粘贴；
                  keyboard = Ctrl+C 复制 + Ctrl+V 粘贴
   两模式统一：Ctrl+C 有选中→复制，无选中→SIGINT（不关闭会话）
   keepAlive      SSH 协议层心跳，防远端主机空闲断开（间隔秒，0=关）
   scrollback     回滚缓冲区保留行数 */
export const TERMINAL_DEFAULT_SETTINGS = {
  copyPasteMode: 'mouse',
  keepAlive: false,
  keepAliveInterval: 60,
  scrollback: 5000,
  cursorStyle: 'bar',
  cursorBlink: true,
  fontFamily: 'cascadia',
};

function clampInt(value, min, max, fallback) {
  const n = Math.round(Number(value));
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, n));
}

export function normalizeTerminalSettings(raw) {
  const s = { ...TERMINAL_DEFAULT_SETTINGS, ...(raw && typeof raw === 'object' ? raw : {}) };
  s.copyPasteMode = s.copyPasteMode === 'keyboard' ? 'keyboard' : 'mouse';
  s.keepAlive = !!s.keepAlive;
  s.keepAliveInterval = clampInt(s.keepAliveInterval, 5, 300, 60);
  s.scrollback = clampInt(s.scrollback, 0, 100000, 5000);
  s.cursorStyle = ['block', 'bar', 'underline'].includes(s.cursorStyle) ? s.cursorStyle : 'bar';
  s.cursorBlink = !!s.cursorBlink;
  s.fontFamily = TERMINAL_FONTS.some((f) => f.value === s.fontFamily) ? s.fontFamily : 'cascadia';
  return s;
}

function loadSettings() {
  try {
    return normalizeTerminalSettings(JSON.parse(localStorage.getItem(SETTINGS_KEY) || 'null'));
  } catch {
    return { ...TERMINAL_DEFAULT_SETTINGS };
  }
}

/* 字符集偏好按会话持久化：同一台主机上次切到 GBK，下次连接直接沿用。
   内存 map（sessionId → encoding）是唯一运行时来源，localStorage 与
   服务端偏好（/terminal/preferences）都是它的落地副本。 */
const encMap = ref(loadLocalEncodings());

function loadLocalEncodings() {
  const out = {};
  try {
    const raw = localStorage.getItem(ENCS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        Object.entries(parsed).forEach(([k, v]) => { out[k] = normalizeEncoding(v); });
      }
      return out;
    }
    // 旧版本按会话分散存储（mock_terminal_encoding_<id>）：迁移成一条
    for (let i = 0; i < localStorage.length; i += 1) {
      const k = localStorage.key(i);
      if (k && k.startsWith(ENC_KEY_PREFIX)) {
        out[k.slice(ENC_KEY_PREFIX.length)] = normalizeEncoding(localStorage.getItem(k));
      }
    }
    if (Object.keys(out).length) localStorage.setItem(ENCS_KEY, JSON.stringify(out));
  } catch { /* 隐私模式等读取失败：按无缓存处理 */ }
  return out;
}

function saveLocalEncodings() {
  try {
    localStorage.setItem(ENCS_KEY, JSON.stringify(encMap.value));
  } catch { /* 写入失败不影响使用 */ }
}

function savedEncoding(sessionId) {
  return encMap.value[sessionId] || 'utf-8';
}

/* ── 偏好回写（防抖批量 PUT）────────────────────────────────────
   任何设置变化 500ms 后合并提交；失败静默——本地缓存仍然生效，
   下次改动会再试一次，不打断终端使用。 */
let prefsTimer = 0;
let prefsPending = {};
let prefsMuted = false;

function schedulePrefsSave(patch) {
  if (prefsMuted) return;
  prefsPending = { ...prefsPending, ...patch };
  if (prefsTimer) clearTimeout(prefsTimer);
  prefsTimer = setTimeout(() => {
    prefsTimer = 0;
    const payload = prefsPending;
    prefsPending = {};
    if (!Object.keys(payload).length) return;
    terminalApi.savePreferences(payload).catch(() => { /* 离线/无权限：留待下次 */ });
  }, 500);
}

function persistEncoding(sessionId, enc) {
  encMap.value[sessionId] = normalizeEncoding(enc);
  saveLocalEncodings();
  schedulePrefsSave({ encodings: { ...encMap.value } });
}

let tabSeq = 0;

export const useTerminalStore = defineStore('terminal', () => {
  /* ── 保存的会话 ─────────────────────────────────────────────── */
  const sessions = ref([]);
  const sessionsLoaded = ref(false);
  const sessionsLoading = ref(false);

  async function loadSessions(force = false) {
    if (sessionsLoaded.value && !force) return;
    sessionsLoading.value = true;
    try {
      sessions.value = await terminalApi.listSessions();
      sessionsLoaded.value = true;
    } finally {
      sessionsLoading.value = false;
    }
  }

  async function createSession(payload) {
    const created = await terminalApi.createSession(payload);
    sessions.value.push(created);
    sortSessions();
    return created;
  }

  async function updateSession(id, payload) {
    const updated = await terminalApi.updateSession(id, payload);
    const idx = sessions.value.findIndex((s) => s.id === id);
    if (idx >= 0) sessions.value.splice(idx, 1, updated);
    sortSessions();
    // 已打开标签的展示信息同步（连接参数下次重连生效）
    tabs.value.forEach((t) => {
      if (t.sessionId === id) {
        t.title = updated.name;
        t.host = updated.host;
        t.port = updated.port;
        t.username = updated.username;
      }
    });
    return updated;
  }

  async function removeSession(id) {
    await terminalApi.removeSession(id);
    sessions.value = sessions.value.filter((s) => s.id !== id);
    // 后端已断开该会话的活跃连接；前端同步关标签
    tabs.value.filter((t) => t.sessionId === id).forEach((t) => closeTab(t.id));
  }

  /* 分享会话给其他用户（仅 owner）：整体替换分享对象，回写 shared_with。
     被分享者刷新列表后即可见可连；凭据始终不出接口。 */
  async function shareSession(id, userIds) {
    const updated = await terminalApi.updateShares(id, userIds);
    const idx = sessions.value.findIndex((s) => s.id === id);
    if (idx >= 0) sessions.value.splice(idx, 1, updated);
    return updated;
  }

  function sortSessions() {
    sessions.value.sort((a, b) =>
      (a.group_name || '').localeCompare(b.group_name || '')
      || a.name.localeCompare(b.name));
  }

  /* ── 标签页与连接 ───────────────────────────────────────────── */
  const tabs = ref([]);
  const activeTabId = ref(null);
  const activeTab = computed(() => tabs.value.find((t) => t.id === activeTabId.value) || null);

  function openTab(session) {
    const id = `t${++tabSeq}`;
    // 必须 reactive()：连接回调闭包持有的是这个对象本身，若用裸对象 push 进
    // ref 数组，回调改的是「代理背后的原始对象」，视图不会收到任何更新
    // （状态点 / hostkey 弹窗 / 延迟全部静默失效）。
    const tab = reactive({
      id,
      sessionId: session.id,
      title: session.name,
      host: session.host,
      port: session.port,
      username: session.username,
      status: 'connecting',
      detail: '',
      latency: null,
      cols: 80,
      rows: 24,
      encoding: savedEncoding(session.id),
      hostKey: null,
      conn: null,
      // 远程文件打开（Ctrl+点击）：WS 就绪后的连接 id + OSC 7 跟踪的当前目录
      connId: null,
      cwd: '',
    });
    const conn = new TerminalConnection({
      sessionId: session.id,
      cols: 80,
      rows: 24,
      encoding: tab.encoding,
      keepAliveInterval: keepaliveSeconds(),
      onStatus: (status, detail) => {
        tab.status = status;
        tab.detail = detail || '';
        if (status !== 'hostkey') tab.hostKey = null;
      },
      onHostKey: (msg) => { tab.hostKey = msg; },
      onReady: (msg) => {
        tab.cols = msg.cols;
        tab.rows = msg.rows;
        // 记录服务端连接 id：远程文件 API（SFTP）按它定位活跃 SSH 连接
        if (msg.conn_id) tab.connId = msg.conn_id;
      },
      onExit: () => {
        tab.latency = null;
        if (tab.status !== 'connected') tab.connId = null;
      },
      onError: () => { tab.latency = null; },
      onLatency: (ms) => { tab.latency = ms; },
      onEncoding: (enc) => { tab.encoding = enc; persistEncoding(session.id, enc); },
    });
    tab.conn = markRaw(conn);
    tabs.value.push(tab);
    activeTabId.value = id;
    conn.connect();
    return tab;
  }

  function closeTab(id) {
    const idx = tabs.value.findIndex((t) => t.id === id);
    if (idx < 0) return;
    const tab = tabs.value[idx];
    if (tab.conn) tab.conn.close();
    purgeConnTabs(tab.connId); // 联动关闭该连接打开的文件查看页签
    tabs.value.splice(idx, 1);
    if (activeTabId.value === id) {
      const next = tabs.value[Math.min(idx, tabs.value.length - 1)];
      activeTabId.value = next ? next.id : null;
    }
  }

  function reconnectTab(id) {
    const tab = tabs.value.find((t) => t.id === id);
    if (!tab) return;
    const session = sessions.value.find((s) => s.id === tab.sessionId);
    if (!session) {
      tab.status = 'error';
      tab.detail = '会话已被删除，无法重连';
      return;
    }
    if (tab.conn) tab.conn.close();
    tab.hostKey = null;
    tab.latency = null;
    tab.detail = '';
    tab.connId = null;
    tab.cwd = '';
    const conn = new TerminalConnection({
      sessionId: session.id,
      cols: tab.cols || 80,
      rows: tab.rows || 24,
      encoding: tab.encoding || 'utf-8',
      keepAliveInterval: keepaliveSeconds(),
      onStatus: (status, detail) => {
        tab.status = status;
        tab.detail = detail || '';
        if (status !== 'hostkey') tab.hostKey = null;
      },
      onHostKey: (msg) => { tab.hostKey = msg; },
      onReady: (msg) => {
        tab.cols = msg.cols;
        tab.rows = msg.rows;
        if (msg.conn_id) tab.connId = msg.conn_id;
      },
      onExit: () => { tab.latency = null; },
      onError: () => { tab.latency = null; },
      onLatency: (ms) => { tab.latency = ms; },
      onEncoding: (enc) => { tab.encoding = enc; persistEncoding(session.id, enc); },
    });
    tab.conn = markRaw(conn);
    // 重连后 xterm 重新接入输出（TerminalPane watch conn 变化）
    conn.connect();
  }

  function closeAll() {
    tabs.value.forEach((t) => { if (t.conn) t.conn.close(); });
    tabs.value = [];
    activeTabId.value = null;
  }

  /* 登出 / 切账号：偏好按账号隔离，内存与本地缓存一起清掉；
     置 prefsMuted 抑制 watch 触发的回写（token 已失效，发出去只会 401） */
  function resetLocalPreferences() {
    prefsMuted = true;
    settings.value = { ...TERMINAL_DEFAULT_SETTINGS };
    panelCollapsed.value = false;
    fontSize.value = 14;
    encMap.value = {};
    prefsLoaded.value = false;
    if (prefsTimer) {
      clearTimeout(prefsTimer);
      prefsTimer = 0;
    }
    prefsPending = {};
    try {
      [SETTINGS_KEY, ENCS_KEY, PANEL_KEY, FONT_KEY].forEach((k) => localStorage.removeItem(k));
    } catch { /* 隐私模式 */ }
    setTimeout(() => { prefsMuted = false; }, 60);
  }

  /* 字符集切换：先本地生效 + 持久化；连接已建立时发控制帧，
     服务端 ack 会再经 onEncoding 校正一次。hostkey 等待期服务端只认
     hostkey_confirm 帧，此时不发——TerminalPane 在 connected 后补同步。 */
  function setTabEncoding(tabId, enc) {
    const tab = tabs.value.find((t) => t.id === tabId);
    if (!tab) return;
    tab.encoding = normalizeEncoding(enc);
    persistEncoding(tab.sessionId, tab.encoding);
    if (tab.conn && (tab.status === 'connected' || tab.status === 'connecting')) {
      tab.conn.setEncoding(tab.encoding);
    }
  }

  /* ── 界面偏好（本地缓存 + 按账号入库）───────────────────────── */
  const panelCollapsed = ref(localStorage.getItem(PANEL_KEY) === '1');
  watch(panelCollapsed, (v) => {
    localStorage.setItem(PANEL_KEY, v ? '1' : '0');
    schedulePrefsSave({ ui: { panelCollapsed: v, fontSize: fontSize.value } });
  });
  const fontSize = ref(Number(localStorage.getItem(FONT_KEY)) || 14);
  watch(fontSize, (v) => {
    const clamped = Math.max(10, Math.min(24, v));
    fontSize.value = clamped;
    localStorage.setItem(FONT_KEY, String(clamped));
    schedulePrefsSave({ ui: { panelCollapsed: panelCollapsed.value, fontSize: clamped } });
  });

  /* ── 终端设置（仿 Xshell 会话属性，全局生效） ───────────────── */
  const settings = ref(loadSettings());
  function updateSettings(patch) {
    settings.value = normalizeTerminalSettings({ ...settings.value, ...patch });
    try {
      localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings.value));
    } catch { /* 隐私模式等写入失败不影响使用 */ }
    schedulePrefsSave({ settings: settings.value });
  }
  /* ── 按账号加载偏好（服务端权威，本地只作首屏缓存）───────────
     换浏览器 / 清缓存后从这里恢复：设置面板、界面偏好、每会话字符集。
     服务端还没有记录（首次启用本功能）时，把本地已有偏好推上去。 */
  const prefsLoaded = ref(false);
  async function loadPreferences(force = false) {
    if (prefsLoaded.value && !force) return;
    prefsLoaded.value = true;
    let remote;
    try {
      remote = await terminalApi.getPreferences();
    } catch {
      return; // 接口不可用 / 无权限：继续用本地缓存
    }
    if (!remote) return;
    if (remote.settings) {
      settings.value = normalizeTerminalSettings(remote.settings);
      try {
        localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings.value));
      } catch { /* 隐私模式 */ }
    } else {
      schedulePrefsSave({ settings: settings.value });
    }
    if (remote.ui) {
      panelCollapsed.value = !!remote.ui.panelCollapsed;
      fontSize.value = clampInt(remote.ui.fontSize, 10, 24, 14);
    } else {
      schedulePrefsSave({
        ui: { panelCollapsed: panelCollapsed.value, fontSize: fontSize.value },
      });
    }
    const remoteEnc = remote.encodings || {};
    if (Object.keys(remoteEnc).length) {
      encMap.value = { ...encMap.value, ...remoteEnc };
      saveLocalEncodings();
    } else if (Object.keys(encMap.value).length) {
      schedulePrefsSave({ encodings: { ...encMap.value } });
    }
  }

  /* 会话保持生效间隔（秒）：开关关闭 = 0 */
  const keepaliveSeconds = () =>
    (settings.value.keepAlive ? settings.value.keepAliveInterval : 0);
  // 设置变更即时同步全部活跃连接（WS keepalive 控制帧，服务端回 ack）
  watch(() => [settings.value.keepAlive, settings.value.keepAliveInterval], () => {
    const interval = keepaliveSeconds();
    tabs.value.forEach((t) => {
      if (t.conn && t.status === 'connected') t.conn.setKeepalive(interval);
    });
  });

  /* ── 会话生命周期联动 ───────────────────────────────────────── */
  // 登出 / 会话被踢：关闭全部连接与标签；
  // token 续期（活动心跳只写 localStorage）：经 session.js 广播事件同步新 token。
  if (typeof window !== 'undefined') {
    window.addEventListener('mock-token-cleared', () => {
      closeAll();
      sessions.value = [];
      sessionsLoaded.value = false;
      // 偏好按账号隔离：登出/被踢时清掉内存与本地缓存，避免换账号串数据
      resetLocalPreferences();
    });
    window.addEventListener('mock-token-installed', () => {
      tabs.value.forEach((t) => {
        if (t.conn && t.status === 'connected') t.conn.refreshToken();
      });
    });
  }

  return {
    sessions, sessionsLoaded, sessionsLoading, loadSessions,
    createSession, updateSession, removeSession, shareSession,
    tabs, activeTabId, activeTab, openTab, closeTab, reconnectTab, closeAll,
    setTabEncoding,
    panelCollapsed, fontSize,
    settings, updateSettings,
    prefsLoaded, loadPreferences, resetLocalPreferences,
  };
});