<template>
  <Teleport to="body">
    <div v-if="fv.open" class="tfv-mask">
      <div
        ref="panelRef" class="tfv-panel" :class="{ 'is-max': maximized }"
        :style="panelStyle"
      >
        <!-- 工具栏（VS Code 式）：左 = 保存 / 重新加载 / 编辑 / 下载，
             右 = 字符集 / 关闭；空白处拖动窗口，双击最大化 -->
        <div class="tfv-toolbar">
          <span class="tfv-toolbar__grip" aria-hidden="true"
                @mousedown="onHeadMouseDown" @dblclick="toggleMax">
            <svg viewBox="0 0 10 16"><circle cx="2.5" cy="3" r="1.4"/><circle cx="7.5" cy="3" r="1.4"/><circle cx="2.5" cy="8" r="1.4"/><circle cx="7.5" cy="8" r="1.4"/><circle cx="2.5" cy="13" r="1.4"/><circle cx="7.5" cy="13" r="1.4"/></svg>
          </span>
          <div class="tfv-toolbar__actions">
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <span class="tfv-tbtn-wrap">
                  <button type="button" class="tfv-tbtn" :class="{ 'is-primary': canSave && tab.dirty }"
                          :disabled="!canSave || saving" aria-label="保存"
                          @click="doSave()">
                    <n-spin v-if="saving" :size="12" />
                    <SaveOutlined v-else />
                  </button>
                </span>
              </template>
              {{ saveTip }}
            </n-tooltip>
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <span class="tfv-tbtn-wrap">
                  <button type="button" class="tfv-tbtn" :disabled="!canReload || tab.loading"
                          aria-label="重新加载" @click="reloadViewerTab(tab)">
                    <ReloadOutlined />
                  </button>
                </span>
              </template>
              重新加载（放弃未保存修改，从服务器重读）
            </n-tooltip>
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <span class="tfv-tbtn-wrap">
                  <button type="button" class="tfv-tbtn" :class="{ 'is-active': tab && !tab.readOnly }"
                          :disabled="!canToggleEdit" aria-label="编辑模式"
                          @click="tab.readOnly = !tab.readOnly">
                    <UnlockOutlined v-if="tab && !tab.readOnly" />
                    <LockOutlined v-else />
                  </button>
                </span>
              </template>
              {{ tab && tab.readOnly ? '切换为可编辑' : '切换为只读' }}
            </n-tooltip>
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <span class="tfv-tbtn-wrap">
                  <button type="button" class="tfv-tbtn" :disabled="!tab || tab.viaShell"
                          aria-label="下载到本机" @click="downloadViewerTab(tab)">
                    <DownloadOutlined />
                  </button>
                </span>
              </template>
              {{ tab && tab.viaShell ? 'shell 通道页签不可下载，请在终端中取回' : '下载到本机' }}
            </n-tooltip>
          </div>
          <span class="tfv-toolbar__grow" @mousedown="onHeadMouseDown" @dblclick="toggleMax"></span>
          <div class="tfv-toolbar__right">
            <!-- 字符集切换（文本类页签）：默认 = 会话字符集，切换后重新解码 -->
            <n-tooltip v-if="showEncoding" trigger="hover" :delay="400">
              <template #trigger>
                <n-select
                  class="tfv-enc" size="tiny" :value="encValue(tab)"
                  :options="ENC_OPTIONS" filterable
                  @update:value="(v) => switchEncoding(tab, v)"
                />
              </template>
              解码字符集（默认跟随会话：{{ tab.sessionEncoding }}）；
              切换后按所选字符集重新解码，保存时按所选字符集写回
            </n-tooltip>
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <span class="tfv-tbtn-wrap">
                  <button type="button" class="tfv-tbtn tfv-tbtn--close" aria-label="关闭"
                          @click="tab ? requestCloseTab(tab) : closeViewerAll()">
                    <CloseOutlined />
                  </button>
                </span>
              </template>
              {{ tab && tab.dirty ? '关闭（有未保存修改）' : '关闭（Esc）' }}
            </n-tooltip>
          </div>
        </div>

        <!-- 页签栏：文件名页签 + 当前页签的路径/大小/时间/编码 -->
        <div v-if="fv.tabs.length" class="tfv-tabbar">
          <div class="tfv-tabs">
            <button
              v-for="t in fv.tabs" :key="t.id" type="button"
              class="tfv-tab" :class="{ 'is-active': t.id === fv.activeId }"
              :title="t.path" @click="fv.activeId = t.id"
            >
              <span v-if="t.dirty" class="tfv-tab__dot" title="未保存"></span>
              <span class="tfv-tab__name">{{ t.name }}</span>
              <span
                class="tfv-tab__close" role="button" aria-label="关闭"
                @click.stop="requestCloseTab(t)"
              >
                <CloseOutlined />
              </span>
            </button>
          </div>
          <div v-if="tab" class="tfv-tabbar__meta">
            <span class="tfv-tabbar__path" :title="tab.path">{{ tab.path }}</span>
            <span class="tfv-tabbar__sep" aria-hidden="true">·</span>
            <span>{{ fmtSize(tab.size) }}</span>
            <span class="tfv-tabbar__sep" aria-hidden="true">·</span>
            <span>{{ fmtTime(tab.mtime) }}</span>
            <template v-if="tab.hasBom">
              <span class="tfv-tabbar__sep" aria-hidden="true">·</span><span>BOM</span>
            </template>
            <template v-if="tab.lossy">
              <span class="tfv-tabbar__sep" aria-hidden="true">·</span>
              <span class="tfv-tabbar__warn">有损解码（只读保护）</span>
            </template>
            <template v-if="tab.viaShell">
              <span class="tfv-tabbar__sep" aria-hidden="true">·</span>
              <span class="tfv-tabbar__warn">shell 通道（{{ tab.shellChannel === 'pty' ? '当前会话' : 'exec' }}，只读）</span>
            </template>
          </div>
        </div>

        <!-- 主体 -->
        <div class="tfv-body">
          <template v-if="tab">
            <div v-if="tab.loading" class="tfv-state">
              <n-spin size="medium" />
              <span>正在读取文件…</span>
            </div>
            <div v-else-if="tab.error" class="tfv-state tfv-state--error">
              <FileExclamationOutlined class="tfv-state__icon" />
              <span>{{ tab.error }}</span>
            </div>
            <!-- Monaco 编辑（小文本） -->
            <div v-else-if="tab.mode === 'edit'" class="tfv-editor">
              <MonacoWrapper
                :model-value="tab.content"
                :language="monacoLangOf(tab.name)"
                height="100%"
                :read-only="tab.readOnly"
                bordered
                @update:model-value="(v) => touchContent(tab, v)"
              />
            </div>
            <!-- 大文件虚拟滚动查看器 -->
            <LargeFileViewer v-else-if="tab.mode === 'view'" :tab="tab" />
            <!-- 图片预览 -->
            <div v-else-if="tab.mode === 'image'" class="tfv-image">
              <img v-if="tab.objectUrl" :src="tab.objectUrl" :alt="tab.name" />
              <p class="tfv-image__hint">图片文件不支持在线编辑，可下载后处理</p>
            </div>
            <!-- 二进制 / 压缩包 / 超大文件 -->
            <div v-else class="tfv-binary">
              <div class="tfv-binary__card">
                <FileZipOutlined v-if="tab.kind === 'archive'" class="tfv-binary__icon" />
                <FileExclamationOutlined v-else class="tfv-binary__icon" />
                <p class="tfv-binary__title">
                  <template v-if="tab.mode === 'huge'">文件超过 500 MB，不支持在线预览</template>
                  <template v-else-if="tab.kind === 'archive'">压缩包 / 归档文件，不支持在线编辑</template>
                  <template v-else>二进制文件，不支持在线编辑</template>
                </p>
                <p class="tfv-binary__meta">
                  {{ tab.name }} · {{ fmtSize(tab.size) }} · {{ fmtTime(tab.mtime) }}
                </p>
                <div class="tfv-binary__actions">
                  <n-button type="primary" size="small" @click="downloadViewerTab(tab)">
                    下载到本机
                  </n-button>
                  <n-button v-if="tab.mode !== 'view'" size="small" @click="tryViewBinary(tab)">
                    尝试按文本查看
                  </n-button>
                </div>
                <p class="tfv-binary__hint">
                  <template v-if="tab.kind === 'archive'">可在终端中解包查看：tar -xf / unzip / 7z x</template>
                  <template v-else>可在终端中使用 less / cat / hexdump 查看</template>
                </p>
              </div>
            </div>
          </template>
        </div>

        <!-- 底栏提示 -->
        <div class="tfv-foot">
          <span>Esc 关闭 · Ctrl+S 保存（编辑模式） · 拖动工具栏空白处移动 · 拖动边角调整大小 · 双击工具栏最大化</span>
          <span class="tfv-foot__grow"></span>
          <span v-if="tab && tab.mode === 'edit' && tab.dirty" class="tfv-foot__dirty">
            有未保存的修改
          </span>
        </div>

        <!-- 8 向缩放把手 -->
        <template v-if="!maximized">
          <span v-for="dir in HANDLES" :key="dir" :class="`tfv-rz tfv-rz--${dir}`"
                :data-dir="dir" @mousedown.prevent="onResizeStart($event, dir)"></span>
        </template>
      </div>

      <!-- 确认层：脏关闭 / 保存冲突 -->
      <div v-if="confirmBox" class="tfv-confirm">
        <div class="tfv-confirm__card">
          <p class="tfv-confirm__title">{{ confirmTitle }}</p>
          <p v-if="confirmBox.detail" class="tfv-confirm__detail">{{ confirmBox.detail }}</p>
          <div class="tfv-confirm__actions">
            <template v-if="confirmBox.type === 'close'">
              <n-button size="small" type="primary" :loading="saving" @click="saveThenClose">保存并关闭</n-button>
              <n-button size="small" @click="discardClose">放弃修改</n-button>
              <n-button size="small" quaternary @click="fv.confirm = null">取消</n-button>
            </template>
            <template v-else>
              <n-button size="small" type="primary" :loading="saving" @click="overwriteSave">覆盖保存</n-button>
              <n-button size="small" :loading="saving" @click="reloadInstead">重新加载（放弃我的修改）</n-button>
              <n-button size="small" quaternary @click="fv.confirm = null">取消</n-button>
            </template>
          </div>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
/* 远程文件查看/编辑弹窗：
   - 75vw × 75vh 居中；标题栏拖动；8 向边角缩放；双击标题栏最大化；
   - 全屏遮罩 backdrop-filter 虚化背景并拦截全部鼠标事件（模态，
     弹窗外不可操作系统）；Esc 关闭（脏页签先确认）；Ctrl+S 保存；
   - 页内多文件页签；类型分流 edit/view/image/binary/huge。 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  CloseOutlined,
  DownloadOutlined,
  FileExclamationOutlined,
  FileZipOutlined,
  LockOutlined,
  ReloadOutlined,
  SaveOutlined,
  UnlockOutlined,
} from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import MonacoWrapper from '@/editor/MonacoWrapper.vue';
import LargeFileViewer from './LargeFileViewer.vue';
import { useTheme } from '@/composables/useTheme';
import { TERMINAL_ENCODINGS } from '@/utils/terminal-connection';
import {
  fileViewer as fv,
  activeTab,
  closeViewerTab,
  closeViewerAll,
  downloadViewerTab,
  encValue,
  fmtSize,
  fmtTime,
  monacoLangOf,
  reloadViewerTab,
  requestCloseTab,
  saveViewerTab,
  switchEncoding,
  touchContent,
} from '@/utils/terminal-file-viewer';

const HANDLES = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];
const MIN_W = 560;
const MIN_H = 360;

/* 字符集选项：UTF-8 / UTF-8 BOM（保存带 BOM 的显示变体）+ 终端会话同款列表 */
const ENC_OPTIONS = [
  { value: 'utf-8', label: 'UTF-8' },
  { value: 'utf-8-bom', label: 'UTF-8 BOM' },
  ...TERMINAL_ENCODINGS.filter((e) => e.value !== 'utf-8'),
];

const { isDark } = useTheme();
const panelRef = ref(null);
const saving = ref(false);
const maximized = ref(false);

/* 面板几何（px，相对视口）；初始 null = 居中默认 75% */
const geo = ref(null);

const tab = computed(() => activeTab());
/* 工具栏按钮可用性：集中判断，模板里只读这一个来源 */
const canSave = computed(() => {
  const t = tab.value;
  return !!t && t.mode === 'edit' && t.editable && !t.readOnly && !t.viaShell;
});
const canReload = computed(() => {
  const t = tab.value;
  if (!t) return false;
  return t.mode === 'edit' || t.mode === 'image';
});
const canToggleEdit = computed(() => {
  const t = tab.value;
  return !!t && t.mode === 'edit' && t.editable && !t.lossy;
});
const showEncoding = computed(() => {
  const t = tab.value;
  return !!t && (t.mode === 'edit' || t.mode === 'view') && !t.viaShell;
});
const saveTip = computed(() => {
  const t = tab.value;
  if (!t) return '保存（Ctrl+S）';
  if (t.viaShell) return 'shell 通道页签只读，不能保存';
  if (t.mode !== 'edit' || !t.editable) return '当前文件不可编辑';
  if (t.readOnly) return '只读模式，切换为可编辑后可保存';
  return t.dirty ? '保存到服务器（Ctrl+S）' : '没有未保存的修改';
});
const confirmBox = computed(() => fv.confirm);
const confirmTitle = computed(() => {
  if (!confirmBox.value) return '';
  const t = fv.tabs.find((x) => x.id === confirmBox.value.tabId);
  if (confirmBox.value.type === 'close') {
    return `「${t ? t.name : ''}」有未保存的修改，关闭后将丢失`;
  }
  return '保存冲突';
});

const panelStyle = computed(() => {
  if (maximized.value) {
    return { left: '0px', top: '0px', width: '100vw', height: '100vh', transform: 'none' };
  }
  const g = geo.value;
  if (!g) {
    // 首帧：居中（75vw × 75vh），ensureGeo 量完尺寸后切像素定位
    return {
      width: '75vw', height: '75vh',
      left: '50%', top: '50%', transform: 'translate(-50%, -50%)',
    };
  }
  return {
    left: g.x + 'px', top: g.y + 'px',
    width: g.w + 'px', height: g.h + 'px',
    transform: 'none',
  };
});

/* 首次打开：居中定位（75vw/75vh），记录几何供拖动/缩放 */
function ensureGeo() {
  if (geo.value || !panelRef.value) return;
  const el = panelRef.value;
  const rect = el.getBoundingClientRect();
  geo.value = {
    x: Math.max(0, (window.innerWidth - rect.width) / 2),
    y: Math.max(0, (window.innerHeight - rect.height) / 2),
    w: rect.width, h: rect.height,
  };
}

function clampGeo(x, y, w, h) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  w = Math.max(MIN_W, Math.min(w, vw));
  h = Math.max(MIN_H, Math.min(h, vh));
  x = Math.max(0, Math.min(x, vw - w));
  y = Math.max(0, Math.min(y, vh - h));
  return { x, y, w, h };
}

/* ── 工具栏 / 页签栏拖动 ────────────────────────────────────────
   只有拖动把手与中间空白区可拖；按钮、页签、字符集选择保持自身交互。 */
let drag = null;
function onHeadMouseDown(ev) {
  if (ev.button !== 0 || maximized.value) return;
  if (ev.target.closest('button, input, .n-select, .tfv-tabs, .tfv-toolbar__actions, .tfv-toolbar__right')) return;
  ensureGeo();
  const g = geo.value;
  drag = { sx: ev.clientX, sy: ev.clientY, ox: g.x, oy: g.y };
  document.body.classList.add('tfv-noselect');
  window.addEventListener('mousemove', onDragMove);
  window.addEventListener('mouseup', onDragEnd);
}
function onDragMove(ev) {
  if (!drag) return;
  const g = clampGeo(
    drag.ox + ev.clientX - drag.sx,
    drag.oy + ev.clientY - drag.sy,
    geo.value.w, geo.value.h
  );
  geo.value = { ...geo.value, x: g.x, y: g.y };
}
function onDragEnd() {
  drag = null;
  document.body.classList.remove('tfv-noselect');
  window.removeEventListener('mousemove', onDragMove);
  window.removeEventListener('mouseup', onDragEnd);
}

/* ── 8 向缩放 ─────────────────────────────────────────────────── */
let rsz = null;
function onResizeStart(ev, dir) {
  if (ev.button !== 0 || maximized.value) return;
  ensureGeo();
  const g = geo.value;
  rsz = {
    dir, sx: ev.clientX, sy: ev.clientY,
    ox: g.x, oy: g.y, ow: g.w, oh: g.h,
  };
  document.body.classList.add('tfv-noselect');
  window.addEventListener('mousemove', onResizeMove);
  window.addEventListener('mouseup', onResizeEnd);
}
function onResizeMove(ev) {
  if (!rsz) return;
  const dx = ev.clientX - rsz.sx;
  const dy = ev.clientY - rsz.sy;
  let { ox: x, oy: y, ow: w, oh: h } = rsz;
  if (rsz.dir.includes('e')) w = rsz.ow + dx;
  if (rsz.dir.includes('s')) h = rsz.oh + dy;
  if (rsz.dir.includes('w')) { w = rsz.ow - dx; x = rsz.ox + dx; }
  if (rsz.dir.includes('n')) { h = rsz.oh - dy; y = rsz.oy + dy; }
  if (w < MIN_W && rsz.dir.includes('w')) x = rsz.ox + (rsz.ow - MIN_W);
  if (h < MIN_H && rsz.dir.includes('n')) y = rsz.oy + (rsz.oh - MIN_H);
  geo.value = clampGeo(x, y, w, h);
}
function onResizeEnd() {
  rsz = null;
  document.body.classList.remove('tfv-noselect');
  window.removeEventListener('mousemove', onResizeMove);
  window.removeEventListener('mouseup', onResizeEnd);
}

function toggleMax() {
  maximized.value = !maximized.value;
}

/* 二进制 / 超大文件「尝试按文本查看」：转查看器（大）或编辑器（小） */
function tryViewBinary(t) {
  t.mode = t.tooLarge ? 'huge' : (t.editable ? 'edit' : 'view');
  if (t.mode === 'edit') {
    t.loading = true;
    reloadViewerTab(t);
  }
}

/* ── 保存 / 关闭确认 ──────────────────────────────────────────── */
async function doSave() {
  const t = tab.value;
  if (!t || saving.value) return { ok: false };
  saving.value = true;
  const res = await saveViewerTab(t);
  saving.value = false;
  if (res.conflict) {
    fv.confirm = { type: 'conflict', tabId: t.id, detail: res.detail };
  }
  return res;
}

async function saveThenClose() {
  const box = confirmBox.value;
  const t = fv.tabs.find((x) => x.id === box.tabId);
  if (!t) { fv.confirm = null; return; }
  saving.value = true;
  const res = await saveViewerTab(t);
  saving.value = false;
  if (res.ok) closeViewerTab(t.id);
  else if (res.conflict) fv.confirm = { type: 'conflict', tabId: t.id, detail: res.detail };
}

function discardClose() {
  const box = confirmBox.value;
  if (box) closeViewerTab(box.tabId);
}

async function overwriteSave() {
  const box = confirmBox.value;
  const t = fv.tabs.find((x) => x.id === box.tabId);
  if (!t) { fv.confirm = null; return; }
  saving.value = true;
  const res = await saveViewerTab(t, { force: true });
  saving.value = false;
  if (res.ok) fv.confirm = null;
  else message.error(res.detail || '覆盖保存失败');
}

async function reloadInstead() {
  const box = confirmBox.value;
  const t = fv.tabs.find((x) => x.id === box.tabId);
  fv.confirm = null;
  if (t) await reloadViewerTab(t);
}

/* ── 全局快捷键（弹窗打开期间）：Esc 关闭 / Ctrl+S 保存 ────────── */
function onKeydown(ev) {
  if (!fv.open) return;
  if (ev.key === 'Escape') {
    ev.preventDefault();
    if (fv.confirm) { fv.confirm = null; return; }
    if (tab.value) requestCloseTab(tab.value);
    else closeViewerAll();
  } else if ((ev.ctrlKey || ev.metaKey) && ev.code === 'KeyS') {
    const t = tab.value;
    if (t && t.mode === 'edit' && t.editable && !t.readOnly) {
      ev.preventDefault();
      doSave();
    }
  }
}

/* 弹窗首次打开：下一帧居中定位一次 */
let opened = false;
watch(() => fv.open, (v) => {
  if (v && !opened) {
    opened = true;
    requestAnimationFrame(ensureGeo);
  }
});

onMounted(() => {
  window.addEventListener('keydown', onKeydown, true);
});
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true);
  document.body.classList.remove('tfv-noselect');
});
</script>

<style scoped>
/* ── 遮罩：虚化背景 + 拦截一切交互（模态） ────────────────────── */
.tfv-mask {
  position: fixed;
  inset: 0;
  z-index: 2000;
  background: rgba(10, 14, 24, 0.42);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
}
body.tfv-noselect,
.tfv-noselect * {
  user-select: none !important;
  cursor: default;
}

/* ── 面板：默认 75vw × 75vh ──────────────────────────────────── */
.tfv-panel {
  position: absolute;
  display: flex;
  flex-direction: column;
  min-width: 560px;
  min-height: 360px;
  background: var(--bg-container);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-lg, 0 12px 40px rgba(0, 0, 0, 0.3));
  overflow: hidden;
}

/* ── 工具栏（VS Code 式：动作在左、字符集与关闭在右）──────────── */
.tfv-toolbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 4px var(--sp-2);
  border-bottom: 1px solid var(--border-split);
  background: var(--bg-page-alt);
}
.tfv-toolbar__grip {
  display: inline-flex;
  align-items: center;
  padding: 0 2px;
  color: var(--text-disabled);
  cursor: move;
}
.tfv-toolbar__grip svg {
  width: 10px;
  height: 16px;
  fill: currentColor;
  display: block;
}
.tfv-toolbar__grow {
  flex: 1 1 auto;
  align-self: stretch;
  min-width: 24px;
  cursor: move;
}
.tfv-toolbar__actions,
.tfv-toolbar__right {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: 0 0 auto;
}
.tfv-toolbar__right {
  gap: var(--sp-2);
}
.tfv-tbtn-wrap {
  display: inline-flex;
}
.tfv-tbtn {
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
.tfv-tbtn:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--brand-600);
}
.tfv-tbtn:disabled {
  color: var(--text-disabled);
  cursor: not-allowed;
}
.tfv-tbtn.is-active {
  background: var(--bg-selected);
  color: var(--brand-600);
}
.tfv-tbtn.is-primary {
  color: var(--brand-600);
}
.tfv-tbtn--close:hover:not(:disabled) {
  color: var(--error-text);
}
.tfv-tbtn svg {
  width: 16px;
  height: 16px;
}

/* ── 页签栏（页签 + 当前页签路径/大小/时间）───────────────────── */
.tfv-tabbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-height: 32px;
  padding: 0 var(--sp-2);
  border-bottom: 1px solid var(--border-split);
  background: var(--bg-container);
}
.tfv-tabbar__meta {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: 0 1 auto;
  max-width: 58%;
  min-width: 0;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  font-family: var(--font-mono);
  white-space: nowrap;
}
.tfv-tabbar__path {
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--text-secondary);
}
.tfv-tabbar__sep {
  color: var(--text-disabled);
}
.tfv-tabbar__warn {
  color: var(--warning-text);
}
.tfv-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  overflow-x: auto;
  flex: 1 1 auto;
  min-width: 0;
  scrollbar-width: thin;
}
.tfv-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 220px;
  padding: 3px 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--fs-xs);
  cursor: pointer;
  white-space: nowrap;
}
.tfv-tab:hover {
  background: var(--bg-hover);
}
.tfv-tab.is-active {
  background: var(--bg-container);
  border-color: var(--border-base);
  color: var(--text-primary);
  box-shadow: var(--shadow-sm);
}
.tfv-tab__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--warning-text);
  flex: 0 0 auto;
}
.tfv-tab__name {
  overflow: hidden;
  text-overflow: ellipsis;
}
.tfv-tab__close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  border-radius: 3px;
  color: var(--text-tertiary);
  font-size: 10px;
}
.tfv-tab__close:hover {
  background: var(--bg-hover);
  color: var(--error-text);
}
.tfv-enc {
  width: 118px;
}

/* ── 主体 ────────────────────────────────────────────────────── */
.tfv-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.tfv-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-2);
  color: var(--text-tertiary);
  font-size: var(--fs-sm);
}
.tfv-state--error {
  color: var(--error-text);
}
.tfv-state__icon {
  font-size: 28px;
  width: 28px;
  height: 28px;
}
.tfv-editor {
  flex: 1;
  min-height: 0;
  display: flex;
}
.tfv-editor > * {
  flex: 1;
  min-width: 0;
}
.tfv-image {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-2);
  overflow: auto;
  padding: var(--sp-3);
  background:
    linear-gradient(45deg, var(--bg-page-alt) 25%, transparent 25%),
    linear-gradient(-45deg, var(--bg-page-alt) 25%, transparent 25%),
    linear-gradient(45deg, transparent 75%, var(--bg-page-alt) 75%),
    linear-gradient(-45deg, transparent 75%, var(--bg-page-alt) 75%);
  background-size: 16px 16px;
  background-position: 0 0, 0 8px, 8px -8px, -8px 0;
}
.tfv-image img {
  max-width: 100%;
  max-height: calc(100% - 32px);
  object-fit: contain;
  box-shadow: var(--shadow-md);
  background: #fff;
}
.tfv-image__hint {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.tfv-binary {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--sp-4);
}
.tfv-binary__card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-6) var(--sp-8);
  border: 1px dashed var(--border-base);
  border-radius: var(--radius-lg);
  text-align: center;
  max-width: 460px;
}
.tfv-binary__icon {
  font-size: 34px;
  width: 34px;
  height: 34px;
  color: var(--text-tertiary);
}
.tfv-binary__title {
  margin: 0;
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text-primary);
}
.tfv-binary__meta {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--text-secondary);
  font-family: var(--font-mono);
  word-break: break-all;
}
.tfv-binary__actions {
  display: flex;
  gap: var(--sp-2);
  margin-top: var(--sp-1);
}
.tfv-binary__hint {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}

/* ── 底栏 ────────────────────────────────────────────────────── */
.tfv-foot {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: 3px var(--sp-3);
  border-top: 1px solid var(--border-split);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.tfv-foot__grow {
  flex: 1;
}
.tfv-foot__dirty {
  color: var(--warning-text);
}

/* ── 缩放把手（8 向，视觉上贴边 3px 热区）──────────────────────── */
.tfv-rz {
  position: absolute;
  z-index: 5;
}
.tfv-rz--n { top: -3px; left: 12px; right: 12px; height: 7px; cursor: n-resize; }
.tfv-rz--s { bottom: -3px; left: 12px; right: 12px; height: 7px; cursor: s-resize; }
.tfv-rz--e { right: -3px; top: 12px; bottom: 12px; width: 7px; cursor: e-resize; }
.tfv-rz--w { left: -3px; top: 12px; bottom: 12px; width: 7px; cursor: w-resize; }
.tfv-rz--ne { top: -3px; right: -3px; width: 14px; height: 14px; cursor: ne-resize; }
.tfv-rz--nw { top: -3px; left: -3px; width: 14px; height: 14px; cursor: nw-resize; }
.tfv-rz--se { bottom: -3px; right: -3px; width: 14px; height: 14px; cursor: se-resize; }
.tfv-rz--sw { bottom: -3px; left: -3px; width: 14px; height: 14px; cursor: sw-resize; }

/* ── 确认层（脏关闭 / 冲突）──────────────────────────────────── */
.tfv-confirm {
  position: absolute;
  inset: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(10, 14, 24, 0.35);
}
.tfv-confirm__card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-5) var(--sp-6);
  background: var(--bg-elevated, var(--bg-container));
  border: 1px solid var(--border-base);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-lg, 0 12px 40px rgba(0, 0, 0, 0.3));
  max-width: 420px;
}
.tfv-confirm__title {
  margin: 0;
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text-primary);
}
.tfv-confirm__detail {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--text-secondary);
}
.tfv-confirm__actions {
  display: flex;
  gap: var(--sp-2);
  margin-top: var(--sp-1);
  flex-wrap: wrap;
}
</style>
