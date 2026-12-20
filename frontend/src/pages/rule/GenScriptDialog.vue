<template>
  <n-modal
    :show="show"
    preset="card"
    :bordered="false"
    class="mobile-full-modal"
    :style="modalStyle"
    :auto-focus="false"
    :mask-closable="false"
    transform-origin="center"
    @update:show="(v) => emit('update:show', v)"
  >
    <template #header>
      <div class="gs-header">
        <span class="gs-header__icon">
          <CodeOutlined style="width: 18px; height: 18px" />
        </span>
        <span class="gs-header__title">报文生成脚本</span>
        <span class="gs-header__badge">{{ badgeText }}</span>
      </div>
    </template>

    <div class="gs-grid">
      <!-- ══════════ 左栏：请求报文 ══════════ -->
      <section class="gs-card">
        <div class="gs-card__head">
          <span class="gs-card__icon"><FileTextOutlined /></span>
          <span class="gs-card__title">请求报文</span>
        </div>

        <!-- 三项输入页签：请求体 / 请求头 / 查询参数（与脚本测试弹窗同款 segment 页签） -->
        <n-tabs
          v-model:value="reqTab"
          type="segment"
          size="small"
          class="gs-tabs"
          animated
        >
          <n-tab name="body">请求体</n-tab>
          <n-tab name="headers">请求头</n-tab>
          <n-tab name="query">查询参数</n-tab>
        </n-tabs>

        <!-- 页签提示行：格式示例 + 字节数 -->
        <div class="gs-req-hint">
          <span class="gs-req-hint__text">{{ reqHint }}</span>
          <span class="gs-req-hint__meta">
            <span v-if="reqTab === 'body'" class="gs-field__required">*</span>
            {{ reqBytes }} 字节
          </span>
        </div>

        <!-- 页签内容：单 Monaco 实例复用，内容随页签切换 -->
        <div class="gs-editor-frame">
          <MonacoWrapper
            v-model="reqContent"
            :language="reqLanguage"
            auto-language
            height="100%"
          />
        </div>
      </section>

      <!-- ══════════ 右栏：解析到的字段 ══════════ -->
      <section class="gs-card">
        <div class="gs-card__head">
          <span class="gs-card__icon"><UnorderedListOutlined /></span>
          <span class="gs-card__title">解析到的字段</span>
          <span v-if="fields.length" class="gs-actions">
            <n-button size="tiny" class="gs-mini-btn" @click="setAll(true)">全选</n-button>
            <n-button size="tiny" class="gs-mini-btn" @click="setAll(false)">清空</n-button>
          </span>
        </div>

        <div class="gs-req-hint">
          <span class="gs-req-hint__text">{{ parseSummary }}</span>
        </div>

        <div class="gs-list">
          <div v-if="!fields.length" class="gs-empty">粘贴报文后自动解析字段（含嵌套路径，如 order.items[0].sku）</div>
          <label
            v-for="f in fields"
            :key="f.kind + '|' + f.path"
            class="gs-item"
            :style="{ paddingLeft: 10 + f.depth * 16 + 'px' }"
          >
            <n-checkbox v-model:checked="f.checked" size="small" />
            <span class="gs-item__path">{{ f.path }}</span>
            <n-tag size="tiny" :bordered="false">{{ sourceLabel(f) }}</n-tag>
            <span class="gs-item__sample">{{ f.sample }}</span>
          </label>
        </div>
        <div v-if="error" class="gs-error">{{ error }}</div>

        <!-- 生成按钮推到底部（与脚本测试弹窗执行按钮同规格） -->
        <div class="gs-bottom-actions">
          <n-button class="gs-cancel-btn" @click="emit('update:show', false)">取消</n-button>
          <n-button
            type="primary"
            class="gs-gen-btn"
            :disabled="selectedCount === 0"
            @click="onGenerate"
          >
            生成并插入（{{ selectedCount }} 个字段）
          </n-button>
        </div>
      </section>
    </div>
  </n-modal>
</template>

<script setup>
/* 从请求报文生成取值脚本弹窗：粘贴请求头/查询参数/请求体 →
   自动识别格式并解析字段清单（含嵌套路径）→ 勾选后一键生成脚本。
   解析与生成内核在 scriptGenerator.js（与沙箱 parse/soap 语义同构）。
   2026-11-05 布局对齐脚本测试弹窗：左右双栏卡片，输入改 segment 页签 +
   Monaco 编辑器，解析字段移至右栏。 */
import { computed, ref, watch } from 'vue';
import { useViewport } from '@/composables/useViewport';
import { NButton, NCheckbox, NModal, NTab, NTabs, NTag } from 'naive-ui';
import { CodeOutlined, FileTextOutlined, UnorderedListOutlined } from '@vicons/antd';
import MonacoWrapper from '@/editor/MonacoWrapper.vue';
import { extractFields, generateScript, FORMAT_LABEL } from './scriptGenerator';

const props = defineProps({
  show: { type: Boolean, default: false },
});
const emit = defineEmits(['update:show', 'generate']);

/* 第三十一批：手机档改全屏页；平板/桌面保持 1060px 双栏弹窗。 */
const { isMobile } = useViewport();
const modalStyle = computed(() => (isMobile.value
  ? { width: '100vw', maxWidth: '100vw', height: '100dvh' }
  : { width: 'min(1060px, 94vw)', maxWidth: '1060px' }
));

const body = ref('');
const headers = ref('');
const query = ref('');
const fields = ref([]);
const format = ref('none');
const error = ref('');

/* ── 左栏输入页签：请求体 / 请求头 / 查询参数，单 Monaco 实例复用 ── */
const reqTab = ref('body');

/* 页签内容双向绑定：get/set 映射到对应输入字段 */
const reqContent = computed({
  get: () => ({ body: body.value, headers: headers.value, query: query.value })[reqTab.value] || '',
  set: (val) => {
    if (reqTab.value === 'body') body.value = val;
    else if (reqTab.value === 'headers') headers.value = val;
    else query.value = val;
  },
});

/* 页签提示行：格式示例（原输入框占位提示） */
const reqHint = computed(() => ({
  body: '粘贴原始报文（JSON / SOAP / XML / 表单），自动识别格式',
  headers: '每行一条 Key: Value，如 Authorization: Bearer xxx',
  query: 'a=1&b=2 或 JSON，如 id=123&tab=detail',
}[reqTab.value]));

/* 编辑器语法高亮：请求体随识别格式走，请求头/查询参数纯文本 */
const reqLanguage = computed(() => {
  if (reqTab.value !== 'body') return 'plaintext';
  return format.value === 'xml' || format.value === 'soap' ? 'xml' : 'json';
});

/* 当前页签内容字节数（轻量提示） */
const reqBytes = computed(() =>
  new TextEncoder().encode(reqContent.value).length
);

/* ── 解析（输入防抖 300ms；重新解析时保留已勾选状态） ── */
function doParse() {
  const res = extractFields({
    body: body.value,
    headers: headers.value,
    query: query.value,
  });
  format.value = res.format;
  error.value = res.error;
  const prevChecked = new Map(fields.value.map((f) => [f.kind + '|' + f.path, f.checked]));
  fields.value = res.fields.map((f) => ({
    ...f,
    checked: prevChecked.has(f.kind + '|' + f.path) ? prevChecked.get(f.kind + '|' + f.path) : true,
  }));
}

let parseTimer = null;
function scheduleParse() {
  if (parseTimer) clearTimeout(parseTimer);
  parseTimer = setTimeout(doParse, 300);
}
watch([body, headers, query], scheduleParse);
watch(() => props.show, (v) => { if (v) doParse(); });

const parseSummary = computed(() => {
  if (error.value) return '解析失败';
  if (format.value === 'none') return '等待粘贴报文';
  return `识别为 ${FORMAT_LABEL[format.value] || format.value} 报文，勾选要提取的值`;
});

/* 头部徽标：识别到格式后展示格式名 */
const badgeText = computed(() =>
  format.value !== 'none' ? `${FORMAT_LABEL[format.value] || format.value} 报文` : '自动识别格式'
);

const SOURCE_LABEL = { body: '报文', soap_header: 'SOAP Header', header: '请求头', query: '查询参数' };
function sourceLabel(f) {
  return SOURCE_LABEL[f.kind] || f.kind;
}

const selectedCount = computed(() => fields.value.filter((f) => f.checked).length);

function setAll(v) {
  fields.value.forEach((f) => { f.checked = v; });
}

function onGenerate() {
  const selected = fields.value.filter((f) => f.checked);
  if (!selected.length) return;
  emit('generate', generateScript(selected, format.value));
  emit('update:show', false);
}
</script>

<style scoped>
/* ══════════ 弹窗头部（与脚本测试弹窗同规格） ══════════ */
.gs-header {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.gs-header__icon {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  flex-shrink: 0;
  border-radius: var(--radius-md, 10px);
  background: var(--brand-50);
  color: var(--brand-600);
}
.gs-header__icon :deep(svg) {
  width: 18px;
  height: 18px;
}
.gs-header__title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}
.gs-header__badge {
  margin-left: auto;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--brand-50);
  color: var(--brand-600);
  font-size: 12px;
  font-weight: 500;
}

/* ══════════ 双栏布局 ══════════ */
.gs-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
  /* 弹窗内容区限高，两栏等高，超长内容在卡片内滚动 */
  height: min(520px, 66vh);
}
@media (max-width: 767px) {
  .gs-grid {
    grid-template-columns: 1fr;
    height: auto;
    max-height: 72vh;
    overflow-y: auto;
  }
}

/* ══════════ 卡片容器（与脚本测试弹窗同规格） ══════════ */
.gs-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  min-height: 0;
  overflow-y: auto;
  padding: var(--sp-3);
  border-radius: var(--radius-lg, 14px);
  background: var(--bg-page-alt);
  border: 1px solid var(--border-split);
}
.gs-card__head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-shrink: 0;
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--border-split);
}
.gs-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  font-size: 16px;
  color: var(--brand-600);
}
.gs-card__icon :deep(svg) {
  width: 16px;
  height: 16px;
}
.gs-card__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}
.gs-actions {
  margin-left: auto;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}
/* 全选 / 清空：小号胶囊按钮（带描边与浅填充，替代纯文字） */
.gs-mini-btn {
  border-radius: 999px;
  font-size: 11px;
}
.gs-field__required {
  color: var(--error-text);
}

.gs-tabs {
  flex-shrink: 0;
}

/* 页签提示行：格式示例 + 字节数 */
.gs-req-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  font-size: 11px;
  color: var(--text-tertiary);
}
.gs-req-hint__text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.gs-req-hint__meta {
  flex-shrink: 0;
}

/* Monaco 外框：flex:1 撑满卡片剩余高度，min-height 保证可见；
   display:flex + 子项默认 stretch：MonacoWrapper 根节点（height:100%）在框内撑满 */
.gs-editor-frame {
  flex: 1;
  min-height: 120px;
  display: flex;
}

/* ══════════ 字段列表（右栏） ══════════ */
.gs-list {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 120px;
  overflow-y: auto;
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md, 8px);
  background: var(--bg-container);
}
.gs-empty {
  margin: auto;
  padding: 18px 12px;
  text-align: center;
  font-size: 12px;
  color: var(--text-tertiary);
}
.gs-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  cursor: pointer;
  border-bottom: 1px solid var(--border-split);
}
.gs-item:last-child {
  border-bottom: none;
}
.gs-item:hover {
  background: var(--bg-page-alt);
}
.gs-item__path {
  flex-shrink: 0;
  max-width: 46%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-mono, monospace);
  font-size: 12px;
  color: var(--text-primary);
}
.gs-item__sample {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  text-align: right;
  font-family: var(--font-mono, monospace);
  font-size: 11px;
  color: var(--text-tertiary);
}
.gs-error {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--error-text);
}

/* ══════════ 底部操作行（推到底部） ══════════ */
.gs-bottom-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
  flex-shrink: 0;
  margin-top: auto;
}
.gs-gen-btn {
  font-weight: 500;
}
</style>
