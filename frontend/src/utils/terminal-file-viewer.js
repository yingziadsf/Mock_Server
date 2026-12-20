/* ══════════════════════════════════════════════════════════════════
   Web 终端 · 远程文件查看/编辑 · 状态与动作控制器（单例单源）

   FileViewerModal.vue 只做渲染，全部状态与动作都在这里（reactive 单例），
   终端页签切换 / 组件重建不影响弹窗状态。页签数据结构：
     { id, connId, host, kind(text|image|archive|binary), mime,
       path, name, size, mtime, encoding, hasBom, tooLarge,
       mode(edit|view|image|binary|huge), editable, readOnly, lossy,
       content, savedContent, dirty, loading, error, objectUrl }
   ══════════════════════════════════════════════════════════════════ */
import { reactive } from 'vue';
import { terminalApi } from '@/api';
import { message } from '@/utils/naive-discrete';
import { useFeaturesStore } from '@/store/features';

export const fileViewer = reactive({
  open: false,
  tabs: [],
  activeId: null,
  /** 确认层：{type:'close'|'conflict', tabId, detail?}，null=不显示 */
  confirm: null,
});

/* 浏览器实测调试句柄（同 __mockMonaco / __mockTerminalPanes 惯例）：
   可直接注入假页签校验弹窗布局，不必先连 SSH。 */
if (typeof window !== 'undefined') window.__mockFileViewer = fileViewer;

let seq = 0;

/* ── 展示工具 ─────────────────────────────────────────────────── */
export function fmtSize(n) {
  const v = Number(n) || 0;
  if (v < 1024) return v + ' B';
  if (v < 1024 * 1024) return (v / 1024).toFixed(1) + ' KB';
  if (v < 1024 * 1024 * 1024) return (v / 1024 / 1024).toFixed(1) + ' MB';
  return (v / 1024 / 1024 / 1024).toFixed(2) + ' GB';
}

export function fmtTime(ts) {
  if (!ts) return '—';
  try {
    return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false });
  } catch {
    return '—';
  }
}

const LANG_MAP = {
  js: 'javascript', mjs: 'javascript', cjs: 'javascript', jsx: 'javascript',
  ts: 'typescript', tsx: 'typescript',
  json: 'json', py: 'python', sh: 'shell', bash: 'shell', zsh: 'shell',
  yaml: 'yaml', yml: 'yaml', xml: 'xml', svg: 'xml', html: 'html',
  htm: 'html', css: 'css', scss: 'scss', less: 'less', md: 'markdown',
  sql: 'sql', java: 'java', c: 'c', h: 'c', cpp: 'cpp', hpp: 'cpp',
  cc: 'cpp', cs: 'csharp', go: 'go', rs: 'rust', rb: 'ruby', php: 'php',
  ini: 'ini', cfg: 'ini', conf: 'ini', toml: 'ini', properties: 'ini',
  lua: 'lua', pl: 'perl', swift: 'swift', kt: 'kotlin',
};

export function extOf(name) {
  const i = String(name || '').lastIndexOf('.');
  return i >= 0 ? name.slice(i + 1).toLowerCase() : '';
}

export function monacoLangOf(name) {
  return LANG_MAP[extOf(name)] || 'plaintext';
}

/* ── 打开 ─────────────────────────────────────────────────────── */
function routeMode(meta) {
  if (meta.too_large) return 'huge';
  if (meta.kind === 'image') return 'image';
  if (meta.kind === 'text') return meta.editable ? 'edit' : 'view';
  return 'binary';
}

export async function openRemoteFile(terminalTab, sel) {
  // 总开关（系统设置）：关闭后不发起任何文件请求（后端 403 是最终防线）
  if (!useFeaturesStore().terminalFilePreviewEnabled) {
    message.warning('文件预览功能已在系统设置中关闭');
    return;
  }
  const connId = terminalTab && terminalTab.connId;
  if (!connId) {
    message.warning('终端未连接，无法打开文件');
    return;
  }
  let meta;
  try {
    meta = await terminalApi.openFile({
      conn_id: connId, cwd: (sel && sel.cwd) || '', path: (sel && sel.path) || '',
    });
  } catch (e) {
    message.error(e.message || '打开文件失败');
    return;
  }
  // shell 通道（方案 C）：SFTP 打不开时后端经当前 shell 只读读取，内容随
  // open 一并返回 → 直接建只读页签，不再发 /file/read（SFTP 必然失败）。
  const viaShell = meta.via === 'shell';
  const existed = fileViewer.tabs.find(
    (t) => t.connId === connId && t.path === meta.path
  );
  if (existed) {
    fileViewer.activeId = existed.id;
    fileViewer.open = true;
    return;
  }
  const mode = viaShell
    ? (meta.kind === 'text' ? 'edit' : 'binary')
    : routeMode(meta);
  const tab = reactive({
    id: 'f' + (++seq),
    connId,
    host: terminalTab.host,
    kind: meta.kind,
    mime: meta.mime,
    path: meta.path,
    name: meta.name,
    size: meta.size,
    mtime: meta.mtime,
    encoding: meta.encoding,
    sessionEncoding: meta.session_encoding || 'utf-8',
    hasBom: !!meta.has_bom,
    tooLarge: !!meta.too_large,
    editable: viaShell ? false : !!meta.editable,
    viaShell,
    shellChannel: meta.shell_channel || '',
    cwd: (sel && sel.cwd) || '',
    mode,
    readOnly: viaShell,
    lossy: false,
    // shell 通道内容已随 open 下发（只读），不进入 initTab 的二次读取
    content: viaShell ? (meta.content || '') : '',
    savedContent: viaShell ? (meta.content || '') : '',
    dirty: false,
    loading: viaShell ? false : (mode === 'edit' || mode === 'image'),
    error: '',
    objectUrl: null,
  });
  fileViewer.tabs.push(tab);
  fileViewer.activeId = tab.id;
  fileViewer.open = true;
  if (!viaShell) initTab(tab);
}

async function initTab(tab) {
  try {
    if (tab.viaShell) {
      // shell 通道（只读）：重新经 open 端点取一次内容（后端自带 SFTP→shell 降级）
      const meta = await terminalApi.openFile({
        conn_id: tab.connId, cwd: tab.cwd || '', path: tab.path,
      });
      if (meta.via !== 'shell') {
        throw new Error('SFTP 通道已恢复，请关闭页签后重新打开以恢复编辑');
      }
      tab.content = meta.content || '';
      tab.savedContent = meta.content || '';
      tab.encoding = meta.encoding;
      tab.hasBom = !!meta.has_bom;
      tab.size = meta.size;
      tab.kind = meta.kind;
      tab.lossy = !!meta.lossy;
    } else if (tab.mode === 'edit') {
      const res = await terminalApi.readFile({
        conn_id: tab.connId, path: tab.path,
      });
      tab.content = res.content;
      tab.savedContent = res.content;
      tab.encoding = res.encoding;
      tab.hasBom = !!res.has_bom;
      tab.size = res.size;
      tab.mtime = res.mtime;
      tab.lossy = !!res.lossy;
      tab.readOnly = !!res.lossy; // 解码有损（坏字节替换）禁止保存防损坏
    } else if (tab.mode === 'image') {
      const blob = await terminalApi.downloadFile({
        conn_id: tab.connId, path: tab.path,
      });
      if (tab.objectUrl) URL.revokeObjectURL(tab.objectUrl);
      tab.objectUrl = URL.createObjectURL(blob);
    }
    tab.error = '';
  } catch (e) {
    if (e.status === 413 && tab.mode === 'edit') {
      tab.mode = 'view'; // 边缘竞态（打开后又变大）：转查看器
    } else {
      tab.error = e.message || '读取失败';
    }
  } finally {
    tab.loading = false;
  }
}

export function activeTab() {
  return fileViewer.tabs.find((t) => t.id === fileViewer.activeId) || null;
}

export function touchContent(tab, val) {
  tab.content = val;
  tab.dirty = val !== tab.savedContent;
}

/* ── 字符集（编码）切换 ─────────────────────────────────────────
   打开时默认解码字符集 = 当前会话字符集（后端 _default_encoding）；
   弹窗里的选择器可切换：'utf-8-bom' 是「UTF-8 + 保存带 BOM」的显示变体，
   其余值 = Python 编码名（保存/解码同名）。成功返回 true，失败返回 false
   （选择器显示值由 tab.encoding/hasBom 计算，失败自动回显原值）。 */
export function encValue(tab) {
  return tab.hasBom ? 'utf-8-bom' : tab.encoding;
}

export async function switchEncoding(tab, value) {
  if (!tab || (tab.mode !== 'edit' && tab.mode !== 'view')) return false;
  if (tab.viaShell) {
    message.warning('shell 通道页签只读，不支持切换字符集');
    return false;
  }
  const wantBom = value === 'utf-8-bom';
  const enc = wantBom ? 'utf-8' : String(value || 'utf-8');
  if (tab.mode === 'view') {
    // 大文件查看器：改解码口径，查看器 watch 到变化会清缓存重拉
    tab.encoding = enc;
    tab.hasBom = wantBom;
    return true;
  }
  if (tab.dirty) {
    message.warning('有未保存的修改，请先保存或放弃后再切换字符集');
    return false;
  }
  tab.loading = true;
  try {
    const res = await terminalApi.readFile({
      conn_id: tab.connId, path: tab.path, encoding: enc,
    });
    tab.encoding = enc;
    tab.hasBom = wantBom;
    tab.content = res.content;
    tab.savedContent = res.content;
    tab.dirty = false;
    tab.lossy = !!res.lossy;
    if (res.lossy) tab.readOnly = true;
    return true;
  } catch (e) {
    message.error(e.message || '按所选字符集解码失败');
    return false;
  } finally {
    tab.loading = false;
  }
}

/* ── 保存 / 冲突 / 重载 ───────────────────────────────────────── */
export async function saveViewerTab(tab, { force = false } = {}) {
  if (tab.viaShell) {
    message.error('shell 通道页签只读，不能保存（编辑请用 SFTP 可达的路径）');
    return { ok: false };
  }
  try {
    const res = await terminalApi.writeFile({
      conn_id: tab.connId,
      path: tab.path,
      content: tab.content,
      encoding: tab.encoding,
      has_bom: tab.hasBom,
      expect_mtime: force ? null : tab.mtime,
    });
    tab.mtime = res.mtime;
    tab.size = res.size;
    tab.savedContent = tab.content;
    tab.dirty = false;
    message.success('已保存到服务器');
    return { ok: true };
  } catch (e) {
    if (e.status === 409) {
      return { ok: false, conflict: true, detail: e.message };
    }
    message.error(e.message || '保存失败');
    return { ok: false };
  }
}

export async function reloadViewerTab(tab) {
  tab.loading = true;
  await initTab(tab);
  if (tab.mode === 'edit' && !tab.error) {
    tab.dirty = false;
    message.success('已从服务器重新加载');
  }
}

/* ── 下载 ─────────────────────────────────────────────────────── */
export async function downloadViewerTab(tab) {
  if (tab.viaShell) {
    message.warning('该文件在 SFTP 不可达位置（shell 通道只读），请在终端中用 scp/base64 取回');
    return;
  }
  try {
    const blob = await terminalApi.downloadFile({
      conn_id: tab.connId, path: tab.path,
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = tab.name || 'download';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (e) {
    message.error(e.message || '下载失败');
  }
}

/* ── 关闭（带脏保护确认）──────────────────────────────────────── */
export function requestCloseTab(tab) {
  if (tab && tab.dirty) {
    fileViewer.confirm = { type: 'close', tabId: tab.id };
    return;
  }
  closeViewerTab(tab ? tab.id : null);
}

export function closeViewerTab(id) {
  const idx = fileViewer.tabs.findIndex((t) => t.id === id);
  if (idx < 0) return;
  const tab = fileViewer.tabs[idx];
  if (tab.objectUrl) {
    URL.revokeObjectURL(tab.objectUrl);
    tab.objectUrl = null;
  }
  fileViewer.tabs.splice(idx, 1);
  fileViewer.confirm = null;
  if (fileViewer.activeId === id) {
    const next = fileViewer.tabs[Math.min(idx, fileViewer.tabs.length - 1)];
    fileViewer.activeId = next ? next.id : null;
  }
  if (!fileViewer.tabs.length) fileViewer.open = false;
}

export function closeViewerAll() {
  [...fileViewer.tabs].forEach((t) => closeViewerTab(t.id));
  fileViewer.open = false;
  fileViewer.confirm = null;
}

/* 终端页签关闭时联动清理同连接的文件页签（store.closeTab 调用） */
export function purgeConnTabs(connId) {
  if (!connId) return;
  fileViewer.tabs
    .filter((t) => t.connId === connId)
    .forEach((t) => closeViewerTab(t.id));
}
