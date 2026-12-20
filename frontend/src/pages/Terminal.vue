<template>
  <div class="terminal-page">
    <!-- 手机档提示：功能可用，但小屏 + 软键盘体验受限 -->
    <n-alert v-if="isMobile && mobileHintVisible" type="info" closable class="term-mobile-hint"
             @close="mobileHintVisible = false">
      终端建议在平板 / 桌面使用；手机上可连接，但快捷键与软键盘体验受限。
    </n-alert>

    <div class="term-layout">
      <!-- 手机档遮罩：会话面板以抽屉形式浮在终端上方 -->
      <div v-if="isMobile && panelVisible" class="term-panel-scrim" @click="mobilePanelOpen = false"></div>

      <!-- ── 左栏：会话列表 ─────────────────────────────────── -->
      <aside class="term-panel" :class="{ 'is-hidden': !panelVisible }">
        <div class="term-panel__head">
          <span class="term-panel__title">会话</span>
          <span class="term-panel__count">{{ store.sessions.length }}</span>
          <span class="term-panel__grow"></span>
          <n-tooltip trigger="hover" :delay="400">
            <template #trigger>
              <button type="button" class="term-icon-btn" aria-label="新建会话" @click="openCreate">
                <PlusOutlined />
              </button>
            </template>
            新建会话
          </n-tooltip>
          <n-tooltip trigger="hover" :delay="400">
            <template #trigger>
              <button type="button" class="term-icon-btn" aria-label="刷新会话列表" @click="refreshSessions">
                <ReloadOutlined :class="{ 'is-spinning': store.sessionsLoading }" />
              </button>
            </template>
            刷新列表
          </n-tooltip>
        </div>
        <div class="term-panel__search">
          <n-input v-model:value="filterText" size="small" placeholder="搜索名称 / 主机 / 分组…" clearable>
            <template #prefix><SearchOutlined class="term-search-icon" /></template>
          </n-input>
        </div>

        <div class="term-panel__list">
          <n-spin :show="store.sessionsLoading && !store.sessionsLoaded" size="small">
            <template v-if="groupedSessions.length">
              <div v-for="group in groupedSessions" :key="group.name" class="term-group">
                <button type="button" class="term-group__head" @click="toggleGroup(group.name)">
                  <DownOutlined class="term-group__caret" :class="{ 'is-folded': foldedGroups.has(group.name) }" />
                  <component :is="group.name === '共享给我' ? ShareAltOutlined : FolderOutlined" class="term-group__icon" />
                  <span class="term-group__name">{{ group.name }}</span>
                  <span class="term-group__count">{{ group.items.length }}</span>
                </button>
                <div v-show="!foldedGroups.has(group.name)" class="term-group__body">
                  <div
                    v-for="s in group.items"
                    :key="s.id"
                    class="term-session"
                    :class="{ 'is-active': activeSessionIds.has(s.id), 'is-shared': !s.is_owner }"
                    role="button"
                    tabindex="0"
                    :title="sessionTitle(s)"
                    @dblclick="connectSession(s)"
                    @keydown.enter.prevent="connectSession(s)"
                    @contextmenu.prevent="openContextMenu($event, s)"
                  >
                    <span class="term-status-dot" :class="`is-${sessionStatus(s.id)}`" aria-hidden="true"></span>
                    <span class="term-session__meta">
                      <span class="term-session__name">
                        <span class="term-session__name-text">{{ s.name }}</span>
                        <span v-if="!s.is_owner" class="term-session__badge">共享</span>
                        <span v-else-if="(s.shared_with || []).length" class="term-session__badge term-session__badge--out">
                          {{ s.shared_with.length }} 人
                        </span>
                      </span>
                      <span class="term-session__host">
                        {{ s.username }}@{{ s.host }}:{{ s.port }}<template v-if="!s.is_owner"> · 来自 {{ s.owner_name }}</template>
                      </span>
                    </span>
                    <span class="term-session__actions">
                      <button type="button" class="term-icon-btn term-icon-btn--mini" aria-label="连接"
                              @click.stop="connectSession(s)">
                        <PlayCircleOutlined />
                      </button>
                      <template v-if="s.is_owner">
                        <button type="button" class="term-icon-btn term-icon-btn--mini" aria-label="分享会话"
                                @click.stop="openShare(s)">
                          <ShareAltOutlined />
                        </button>
                        <button type="button" class="term-icon-btn term-icon-btn--mini" aria-label="编辑会话"
                                @click.stop="openEdit(s)">
                          <EditOutlined />
                        </button>
                        <button type="button" class="term-icon-btn term-icon-btn--mini term-icon-btn--danger"
                                aria-label="删除会话" @click.stop="confirmDelete(s)">
                          <DeleteOutlined />
                        </button>
                      </template>
                    </span>
                  </div>
                </div>
              </div>
            </template>
            <div v-else-if="store.sessionsLoaded" class="term-panel__empty">
              <template v-if="filterText">没有匹配「{{ filterText }}」的会话</template>
              <template v-else>
                <p>还没有保存的会话</p>
                <n-button size="small" type="primary" ghost @click="openCreate">
                  <template #icon><PlusOutlined /></template>
                  新建会话
                </n-button>
              </template>
            </div>
          </n-spin>
        </div>
        <div class="term-panel__foot">双击连接 · 右键更多操作</div>
      </aside>

      <!-- ── 右栏：标签工作区 ───────────────────────────────── -->
      <section class="term-workspace">
        <n-tabs
          v-if="store.tabs.length"
          type="card"
          size="small"
          class="term-tabs"
          :value="store.activeTabId"
          @update:value="(v) => (store.activeTabId = v)"
          @close="(id) => store.closeTab(id)"
        >
          <template #prefix>
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <button type="button" class="term-icon-btn term-tabs__toggle"
                        :aria-label="panelVisible ? '收起会话面板' : '展开会话面板'" @click="togglePanel">
                  <MenuFoldOutlined v-if="panelVisible" />
                  <MenuUnfoldOutlined v-else />
                </button>
              </template>
              {{ panelVisible ? '收起会话面板' : '展开会话面板' }}
            </n-tooltip>
          </template>
          <template #suffix>
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <button type="button" class="term-icon-btn term-tabs__new" aria-label="新建会话" @click="openCreate">
                  <PlusOutlined />
                </button>
              </template>
              新建会话
            </n-tooltip>
          </template>
          <n-tab-pane
            v-for="tab in store.tabs"
            :key="tab.id"
            :name="tab.id"
            :tab="renderTab(tab)"
            closable
            display-directive="show:lazy"
            class="term-tab-pane"
          >
            <TerminalPane :tab="tab" />
          </n-tab-pane>
        </n-tabs>

        <!-- 空态：没有打开的标签 -->
        <div v-else class="term-empty">
          <div class="term-empty__bar">
            <n-tooltip trigger="hover" :delay="400">
              <template #trigger>
                <button type="button" class="term-icon-btn"
                        :aria-label="panelVisible ? '收起会话面板' : '展开会话面板'" @click="togglePanel">
                  <MenuFoldOutlined v-if="panelVisible" />
                  <MenuUnfoldOutlined v-else />
                </button>
              </template>
              {{ panelVisible ? '收起会话面板' : '展开会话面板' }}
            </n-tooltip>
          </div>
          <div class="term-empty__hero">
            <div class="term-empty__glyph" aria-hidden="true">
              <CodeOutlined />
              <span class="term-empty__cursor"></span>
            </div>
            <h2 class="term-empty__title">Web 终端</h2>
            <p class="term-empty__sub">
              经本服务器 SSH 到远程主机，无需安装 Xshell 等客户端。<br />
              凭据加密保存在服务端，连接全程走加密 WebSocket 通道。
            </p>
            <div class="term-empty__actions">
              <n-button type="primary" @click="openCreate">
                <template #icon><PlusOutlined /></template>
                新建会话
              </n-button>
            </div>
            <div v-if="quickSessions.length" class="term-empty__quick">
              <span class="term-empty__quick-label">快速连接</span>
              <div class="term-empty__chips">
                <button
                  v-for="s in quickSessions"
                  :key="s.id"
                  type="button"
                  class="term-chip"
                  :title="`${s.username}@${s.host}:${s.port}`"
                  @click="connectSession(s)"
                >
                  <span class="term-status-dot" :class="`is-${sessionStatus(s.id)}`" aria-hidden="true"></span>
                  <span class="term-chip__name">{{ s.name }}</span>
                  <span class="term-chip__host">{{ s.host }}</span>
                </button>
              </div>
            </div>
            <div class="term-empty__hints">
              <template v-if="mouseMode">
                <span>选中即复制</span>
                <span><kbd>Ctrl</kbd>+<kbd>V</kbd> 粘贴</span>
                <span><kbd>Ctrl</kbd>+<kbd>F</kbd> 搜索</span>
              </template>
              <template v-else>
                <span><kbd>Ctrl</kbd>+<kbd>C</kbd> 复制</span>
                <span><kbd>Ctrl</kbd>+<kbd>V</kbd> 粘贴</span>
                <span><kbd>Ctrl</kbd>+<kbd>F</kbd> 搜索</span>
              </template>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- 远程文件查看/编辑弹窗（Ctrl+点击终端文件名打开；页面级单例） -->
    <FileViewerModal />

    <!-- 右键菜单（会话项） -->
    <n-dropdown
      trigger="manual"
      placement="bottom-start"
      :show="ctxMenu.show"
      :x="ctxMenu.x"
      :y="ctxMenu.y"
      :options="ctxOptions"
      @select="onCtxSelect"
      @clickoutside="ctxMenu.show = false"
    />

    <!-- 会话表单（新建 / 编辑 / 副本） -->
    <SessionModal
      v-model:show="sessionModalShow"
      :editing="editingSession"
      :duplicate="duplicateMode"
    />

    <!-- 分享会话给其他用户（仅 owner） -->
    <ShareSessionModal
      v-model:show="shareModalShow"
      :session="sharingSession"
    />

    <!-- 首连主机密钥确认（TOFU） -->
    <HostKeyDialog
      :show="!!hostKeyTab && !hkDismissed"
      :info="hostKeyTab ? hostKeyTab.hostKey : null"
      @update:show="(v) => { if (!v) hkDismissed = true; }"
      @confirm="onHostKeyConfirm"
    />
  </div>
</template>

<script>
/* keep-alive 按组件名缓存：切菜单不断线（AdminLayout include="TerminalPage"） */
export default { name: 'TerminalPage' };
</script>

<script setup>
import { computed, h, onActivated, onMounted, reactive, ref, watch } from 'vue';
import {
  CodeOutlined,
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  FolderOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  ShareAltOutlined,
} from '@vicons/antd';
import { message, dialog } from '@/utils/naive-discrete';
import { NIcon } from 'naive-ui';
import { renderMenuIcon } from '@/composables/useNavigation';
import { useTerminalStore } from '@/store/terminal';
import { useViewport } from '@/composables/useViewport';
import TerminalPane from '@/components/terminal/TerminalPane.vue';
import SessionModal from '@/components/terminal/SessionModal.vue';
import ShareSessionModal from '@/components/terminal/ShareSessionModal.vue';
import HostKeyDialog from '@/components/terminal/HostKeyDialog.vue';
import FileViewerModal from '@/components/terminal/FileViewerModal.vue';

const store = useTerminalStore();
const { isMobile } = useViewport();

/* ── 会话列表 ─────────────────────────────────────────────────── */
const filterText = ref('');
const foldedGroups = ref(new Set());
const mobileHintVisible = ref(true);
const mobilePanelOpen = ref(false);

const panelVisible = computed(() =>
  isMobile.value ? mobilePanelOpen.value : !store.panelCollapsed);

function togglePanel() {
  if (isMobile.value) mobilePanelOpen.value = !mobilePanelOpen.value;
  else store.panelCollapsed = !store.panelCollapsed;
}

const filteredSessions = computed(() => {
  const kw = filterText.value.trim().toLowerCase();
  if (!kw) return store.sessions;
  return store.sessions.filter((s) =>
    [s.name, s.host, s.username, s.group_name, s.note]
      .some((v) => (v || '').toLowerCase().includes(kw)));
});

const groupedSessions = computed(() => {
  const map = new Map();
  filteredSessions.value.forEach((s) => {
    // 自己的会话按分组聚合；他人分享来的统一归入「共享给我」并排在最后
    const name = s.is_owner ? (s.group_name || '未分组') : '共享给我';
    if (!map.has(name)) map.set(name, { name, items: [] });
    map.get(name).items.push(s);
  });
  return [...map.values()].sort(
    (a, b) => (a.name === '共享给我') - (b.name === '共享给我'));
});

/* 会话项悬停提示：连接信息 + 备注 + 归属/分享说明 */
function sessionTitle(s) {
  const lines = [`${s.username}@${s.host}:${s.port}`];
  if (s.note) lines.push(s.note);
  if (!s.is_owner) lines.push(`由 ${s.owner_name} 分享 · 只读可连接`);
  else if ((s.shared_with || []).length) {
    lines.push(`已分享给：${s.shared_with.map((u) => u.display_name).join('、')}`);
  }
  lines.push('双击连接');
  return lines.join('\n');
}

function toggleGroup(name) {
  const next = new Set(foldedGroups.value);
  if (next.has(name)) next.delete(name);
  else next.add(name);
  foldedGroups.value = next;
}

/* 会话状态点：取该会话所有标签里「最活跃」的状态 */
const activeSessionIds = computed(() => new Set(store.tabs.map((t) => t.sessionId)));
function sessionStatus(sessionId) {
  const tabs = store.tabs.filter((t) => t.sessionId === sessionId);
  if (!tabs.length) return 'idle';
  if (tabs.some((t) => t.status === 'connected')) return 'connected';
  if (tabs.some((t) => t.status === 'connecting' || t.status === 'hostkey')) return 'connecting';
  return 'disconnected';
}

const quickSessions = computed(() => store.sessions.slice(0, 8));

/* 空态快捷键提示跟终端设置的复制粘贴模式联动（同 TerminalPane 口径） */
const mouseMode = computed(() => store.settings.copyPasteMode === 'mouse');

async function refreshSessions() {
  try {
    await store.loadSessions(true);
  } catch {
    message.error('会话列表加载失败');
  }
}

function connectSession(s) {
  store.openTab(s);
  if (isMobile.value) mobilePanelOpen.value = false;
}

/* ── 右键菜单（按归属裁剪：被分享者只可连接） ─────────────────── */
const ctxMenu = reactive({ show: false, x: 0, y: 0, session: null });
const ctxOptions = computed(() => {
  const owner = ctxMenu.session ? ctxMenu.session.is_owner : true;
  const opts = [
    { key: 'connect', label: '连接', icon: renderMenuIcon(PlayCircleOutlined) },
  ];
  if (owner) {
    opts.push(
      { key: 'edit', label: '编辑', icon: renderMenuIcon(EditOutlined) },
      { key: 'share', label: '分享', icon: renderMenuIcon(ShareAltOutlined) },
      { key: 'duplicate', label: '创建副本', icon: renderMenuIcon(FolderOutlined) },
      { type: 'divider', key: 'd1' },
      {
        key: 'delete',
        label: () => h('span', { style: { color: 'var(--error-text)' } }, '删除'),
        icon: () => h(NIcon, { style: { color: 'var(--error-text)' } }, { default: () => h(DeleteOutlined) }),
      },
    );
  }
  return opts;
});

function openContextMenu(ev, s) {
  ctxMenu.show = false;
  ctxMenu.session = s;
  ctxMenu.x = ev.clientX;
  ctxMenu.y = ev.clientY;
  // 先关再开：同一位置连续右键也能重新定位
  requestAnimationFrame(() => { ctxMenu.show = true; });
}

function onCtxSelect(key) {
  ctxMenu.show = false;
  const s = ctxMenu.session;
  if (!s) return;
  if (key === 'connect') connectSession(s);
  else if (key === 'edit') openEdit(s);
  else if (key === 'share') openShare(s);
  else if (key === 'duplicate') openDuplicate(s);
  else if (key === 'delete') confirmDelete(s);
}

/* ── 会话表单 ─────────────────────────────────────────────────── */
const sessionModalShow = ref(false);
const editingSession = ref(null);
const duplicateMode = ref(false);

function openCreate() {
  editingSession.value = null;
  duplicateMode.value = false;
  sessionModalShow.value = true;
}
function openEdit(s) {
  editingSession.value = s;
  duplicateMode.value = false;
  sessionModalShow.value = true;
}
function openDuplicate(s) {
  editingSession.value = s;
  duplicateMode.value = true;
  sessionModalShow.value = true;
}

/* ── 分享会话（仅 owner） ─────────────────────────────────────── */
const shareModalShow = ref(false);
const sharingSession = ref(null);
function openShare(s) {
  if (!s.is_owner) return;
  sharingSession.value = s;
  shareModalShow.value = true;
}

function confirmDelete(s) {
  const hasLive = store.tabs.some((t) => t.sessionId === s.id);
  dialog.warning({
    title: '删除会话',
    content: `确定删除「${s.name}」？${hasLive ? '该会话的活跃连接将被断开，' : ''}保存的凭据一并删除，不可恢复。`,
    positiveText: '删除',
    negativeText: '取消',
    onPositiveClick: async () => {
      try {
        await store.removeSession(s.id);
        message.success('会话已删除');
      } catch {
        message.error('删除失败');
      }
    },
  });
}

/* ── 标签渲染 ─────────────────────────────────────────────────── */
function renderTab(tab) {
  return () => h('span', { class: 'term-tab-label' }, [
    h('span', { class: ['term-status-dot', `is-${tab.status}`], 'aria-hidden': 'true' }),
    h('span', { class: 'term-tab-label__text' }, tab.title),
  ]);
}

/* ── 主机密钥确认 ─────────────────────────────────────────────── */
const hostKeyTab = computed(() => store.tabs.find((t) => t.hostKey) || null);
/* 确认后到 ready 之间 tab.hostKey 仍在（状态未变），用本地标记立即收窗；
   新的 hostkey 帧（重连 / 其他标签）到达时重置。 */
const hkDismissed = ref(false);
watch(() => (hostKeyTab.value ? hostKeyTab.value.hostKey : null), () => {
  hkDismissed.value = false;
});
function onHostKeyConfirm(trust) {
  const tab = hostKeyTab.value;
  if (tab && tab.conn) tab.conn.confirmHostKey(trust);
}

/* ── 生命周期 ─────────────────────────────────────────────────── */
onMounted(() => {
  // 偏好按账号从服务端恢复（换浏览器/清缓存不丢）；失败静默用本地缓存
  store.loadPreferences();
  store.loadSessions().catch(() => message.error('会话列表加载失败'));
});
onActivated(() => {
  // keep-alive 切回：静默刷新列表（其他标签页可能改过会话）
  store.loadSessions(true).catch(() => {});
});

/* 进入手机档时收起浮层，避免遮罩盖住终端 */
watch(isMobile, (mobile) => {
  if (mobile) mobilePanelOpen.value = false;
});
</script>

<style scoped>
.terminal-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-height: 0;
}
.term-mobile-hint {
  flex: 0 0 auto;
}
.term-layout {
  position: relative;
  flex: 1 1 auto;
  display: flex;
  gap: var(--sp-3);
  min-height: 0;
}

/* ── 左栏：会话面板 ─────────────────────────────────────────── */
.term-panel {
  flex: 0 0 264px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--bg-container);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-lg);
  overflow: hidden;
}
.term-panel.is-hidden {
  display: none;
}
.term-panel__head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-3) var(--sp-3) var(--sp-2);
}
.term-panel__title {
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text-primary);
}
.term-panel__count {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  background: var(--bg-page);
  border-radius: 999px;
  padding: 0 8px;
  line-height: 18px;
}
.term-panel__grow {
  flex: 1;
}
.term-panel__search {
  flex: 0 0 auto;
  padding: 0 var(--sp-3) var(--sp-2);
}
.term-search-icon {
  width: 14px;
  height: 14px;
  color: var(--text-tertiary);
}
.term-panel__list {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 0 var(--sp-2) var(--sp-2);
  /* 滚动条用页面自己的视觉语言 */
  scrollbar-width: thin;
  scrollbar-color: var(--border-base) transparent;
}
.term-panel__list::-webkit-scrollbar {
  width: 8px;
}
.term-panel__list::-webkit-scrollbar-track {
  background: transparent;
}
.term-panel__list::-webkit-scrollbar-thumb {
  background: var(--border-base);
  border-radius: 4px;
}
.term-panel__list::-webkit-scrollbar-thumb:hover {
  background: var(--text-tertiary);
}
.term-panel__empty {
  padding: var(--sp-6) var(--sp-3);
  text-align: center;
  font-size: var(--fs-sm);
  color: var(--text-tertiary);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-3);
}
.term-panel__empty p {
  margin: 0;
}
.term-panel__foot {
  flex: 0 0 auto;
  padding: var(--sp-2) var(--sp-3);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  border-top: 1px solid var(--border-split);
}

/* 分组 */
.term-group__head {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  width: 100%;
  padding: var(--sp-2) var(--sp-1);
  border: none;
  background: transparent;
  cursor: pointer;
  color: var(--text-secondary);
  font-size: var(--fs-xs);
  font-weight: 600;
  text-align: left;
}
.term-group__head:hover {
  color: var(--brand-600);
}
.term-group__caret {
  width: 10px;
  height: 10px;
  transition: transform var(--dur-fast) var(--ease-out);
}
.term-group__caret.is-folded {
  transform: rotate(-90deg);
}
.term-group__icon {
  width: 13px;
  height: 13px;
}
.term-group__name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.term-group__count {
  color: var(--text-tertiary);
  font-weight: 400;
}

/* 会话项 */
.term-session {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2);
  border-radius: var(--radius-md);
  cursor: pointer;
  transition: background var(--dur-fast) var(--ease-out);
  user-select: none;
}
.term-session:hover {
  background: var(--bg-hover);
}
.term-session.is-active {
  background: var(--bg-selected);
}
.term-session__meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.term-session__name {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--text-primary);
}
.term-session__name-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.term-session__badge {
  flex: 0 0 auto;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--info-bg);
  color: var(--info-text);
  font-size: 10px;
  font-weight: 500;
  line-height: 16px;
}
.term-session__badge--out {
  background: var(--bg-hover);
  color: var(--text-tertiary);
}
.term-session__host {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.term-session__actions {
  flex: 0 0 auto;
  display: none;
  align-items: center;
  gap: 2px;
}
.term-session:hover .term-session__actions,
.term-session:focus-within .term-session__actions {
  display: inline-flex;
}

/* 图标按钮（面板 / 工具条共用） */
.term-icon-btn {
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
.term-icon-btn:hover {
  background: var(--bg-hover);
  color: var(--brand-600);
}
.term-icon-btn :deep(svg) {
  width: 15px;
  height: 15px;
}
.term-icon-btn--mini {
  width: 24px;
  height: 24px;
}
.term-icon-btn--mini :deep(svg) {
  width: 13px;
  height: 13px;
}
.term-icon-btn--danger:hover {
  color: var(--error-text);
}
.is-spinning {
  animation: term-spin 1s linear infinite;
}
@keyframes term-spin {
  to { transform: rotate(360deg); }
}

/* ── 右栏：工作区 ───────────────────────────────────────────── */
.term-workspace {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-container);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-lg);
  overflow: hidden;
}
.term-tabs {
  height: 100%;
  display: flex;
  flex-direction: column;
  --n-tab-padding: 6px 12px;
}
.term-tabs :deep(.n-tabs-nav) {
  padding: var(--sp-1) var(--sp-2) 0;
}
.term-tabs :deep(.n-tabs-pane-wrapper) {
  flex: 1;
  min-height: 0;
}
.term-tabs :deep(.n-tab-pane) {
  height: 100%;
  padding: 0;
}
.term-tabs__toggle,
.term-tabs__new {
  margin: 0 var(--sp-1);
}
/* 标签标题（render 函数产物，不带 scoped id，用 :deep 命中） */
.term-tabs :deep(.term-tab-label) {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 180px;
}
.term-tabs :deep(.term-tab-label__text) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 状态点（面板 / 标签 / 快捷片共用） */
.term-status-dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text-disabled);
}
.term-status-dot.is-connected {
  background: var(--success-text);
}
.term-status-dot.is-connecting {
  background: var(--warning-text);
  animation: term-dot-pulse 1.2s var(--ease-inout) infinite;
}
.term-status-dot.is-disconnected {
  background: var(--error-text);
}
@keyframes term-dot-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.35; }
}

/* ── 空态 ───────────────────────────────────────────────────── */
.term-empty {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.term-empty__bar {
  flex: 0 0 auto;
  display: flex;
  padding: var(--sp-1) var(--sp-2);
  border-bottom: 1px solid var(--border-split);
}
.term-empty__hero {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
  padding: var(--sp-6);
  text-align: center;
}
.term-empty__glyph {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 84px;
  height: 84px;
  border-radius: var(--radius-lg);
  background: var(--bg-selected);
  color: var(--brand-600);
}
.term-empty__glyph :deep(svg) {
  width: 40px;
  height: 40px;
}
.term-empty__cursor {
  position: absolute;
  right: 18px;
  bottom: 20px;
  width: 3px;
  height: 16px;
  background: var(--brand-600);
  animation: term-cursor-blink 1.1s steps(1) infinite;
}
@keyframes term-cursor-blink {
  50% { opacity: 0; }
}
.term-empty__title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  color: var(--text-primary);
}
.term-empty__sub {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--text-secondary);
  line-height: 1.8;
}
.term-empty__actions {
  margin-top: var(--sp-2);
}
.term-empty__quick {
  margin-top: var(--sp-4);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-2);
  max-width: 560px;
}
.term-empty__quick-label {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.term-empty__chips {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: var(--sp-2);
}
.term-chip {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  padding: 6px 12px;
  border: 1px solid var(--border-base);
  border-radius: 999px;
  background: var(--bg-container);
  cursor: pointer;
  transition: border-color var(--dur-fast) var(--ease-out), background var(--dur-fast) var(--ease-out);
}
.term-chip:hover {
  border-color: var(--brand-600);
  background: var(--bg-hover);
}
.term-chip__name {
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--text-primary);
}
.term-chip__host {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.term-empty__hints {
  margin-top: var(--sp-4);
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: var(--sp-4);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.term-empty__hints kbd {
  display: inline-block;
  padding: 1px 5px;
  border: 1px solid var(--border-base);
  border-bottom-width: 2px;
  border-radius: 4px;
  background: var(--bg-page);
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-secondary);
}

/* ── 手机档：面板改浮层抽屉 ─────────────────────────────────── */
.term-panel-scrim {
  position: absolute;
  inset: 0;
  /* 遮罩色取页面深中性色（同 tokens.css 阴影用字面量的口径） */
  background: rgba(19, 23, 34, 0.45);
  z-index: 20;
  border-radius: var(--radius-lg);
}
@media (max-width: 767px) {
  .term-layout {
    gap: 0;
  }
  .term-panel {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    width: min(280px, 82vw);
    z-index: 21;
    box-shadow: var(--shadow-md);
  }
  .term-empty__hero {
    padding: var(--sp-4);
    justify-content: flex-start;
  }
  .term-empty__hints {
    display: none;
  }
}
</style>