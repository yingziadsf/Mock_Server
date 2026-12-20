<template>
  <n-modal
    v-model:show="testVisible"
    preset="card"
    :bordered="false"
    class="mobile-full-modal"
    :style="modalStyle"
    :auto-focus="false"
    :mask-closable="false"
    transform-origin="center"
  >
    <template #header>
      <div class="tp-header">
        <span class="tp-header__icon">
          <PlayCircleOutlined style="width: 18px; height: 18px" />
        </span>
        <span class="tp-header__title">脚本测试</span>
        <span class="tp-header__badge">沙箱执行</span>
      </div>
    </template>

    <div class="tp-grid">
      <!-- ══════════ 左栏：请求配置 ══════════ -->
      <section class="tp-card">
        <div class="tp-card__head">
          <span class="tp-card__icon"><SendOutlined /></span>
          <span class="tp-card__title">请求配置</span>
        </div>

        <!-- 方法 + 路径 -->
        <div class="tp-row">
          <n-select
            v-model:value="test.method"
            :options="methodOptions"
            class="tp-method"
            size="small"
          />
          <n-input
            v-model:value="test.path"
            placeholder="/api/endpoint"
            size="small"
            class="tp-path"
          />
        </div>

        <!-- 三项配置页签：查询参数 / 请求头 / 请求体（与右侧结果区同款 segment 页签） -->
        <n-tabs
          v-model:value="reqTab"
          type="segment"
          size="small"
          class="tp-tabs"
          animated
        >
          <n-tab name="query_params">查询参数</n-tab>
          <n-tab name="headers">请求头</n-tab>
          <n-tab name="body">请求体</n-tab>
        </n-tabs>

        <!-- 页签提示行：格式示例（原输入框占位提示）+ 字节数 -->
        <div class="tp-req-hint">
          <span class="tp-req-hint__text">{{ reqHint }}</span>
          <span class="tp-req-hint__meta">
            <span v-if="reqTab === 'body'" class="tp-field__required">*</span>
            {{ reqBytes }} 字节
          </span>
        </div>

        <!-- 页签内容：单 Monaco 实例复用，内容随页签切换；
             auto-language 按内容嗅探 json/xml 等高亮（第四十四批） -->
        <div class="tp-editor-frame">
          <MonacoWrapper
            v-model="reqContent"
            language="json"
            auto-language
            height="100%"
          />
        </div>

        <n-button
          type="primary"
          class="tp-run-btn"
          :loading="testing"
          :disabled="!test.body || !test.body.trim()"
          block
          @click="runTest"
        >
          <template #icon><PlayCircleOutlined /></template>
          执行测试
        </n-button>
      </section>

      <!-- ══════════ 右栏：测试结果 ══════════ -->
      <section class="tp-card">
        <div class="tp-card__head">
          <span class="tp-card__icon"><ThunderboltOutlined /></span>
          <span class="tp-card__title">测试结果</span>
          <n-tag
            v-if="testResult"
            class="tp-status-tag"
            :type="testResult.success ? 'success' : 'error'"
            size="small"
            round
          >
            {{ testResult.success ? '成功' : '失败' }}
            <template v-if="testResult.success && testResult.execution_time_ms != null">
              · {{ testResult.execution_time_ms }} ms
            </template>
          </n-tag>
        </div>

        <template v-if="testResult">
          <!-- 错误提示：【分类】+出错位置+原因+提示（多行），技术详情折叠 -->
          <n-alert
            v-if="!testResult.success && testResult.error"
            type="error"
            :show-icon="true"
            class="tp-alert"
          >
            <div class="tp-alert__text">{{ testResult.error }}</div>
            <details v-if="testResult.error_detail" class="tp-detail">
              <summary>技术详情（排查用）</summary>
              <pre>{{ testResult.error_detail }}</pre>
            </details>
          </n-alert>
          <!-- 警告提示 -->
          <n-alert
            v-if="testResult.warning"
            type="warning"
            :show-icon="true"
            class="tp-alert"
          >
            {{ testResult.warning }}
          </n-alert>

          <!-- 输出切换 Tab + 内容 -->
          <n-tabs
            v-model:value="resultTab"
            type="segment"
            size="small"
            class="tp-tabs"
            animated
          >
            <n-tab name="script_output">脚本输出</n-tab>
            <n-tab name="print_output">print 输出</n-tab>
            <n-tab name="response_body">响应体</n-tab>
          </n-tabs>

          <div class="tp-editor-frame">
            <MonacoWrapper
              :model-value="currentResultContent"
              :language="currentResultLanguage"
              auto-language
              height="100%"
              read-only
            />
          </div>
        </template>

        <!-- 空状态 -->
        <div v-else class="tp-empty">
          <n-empty description="执行测试后在此查看结果" size="small" />
        </div>
      </section>
    </div>
  </n-modal>
</template>

<script setup>
/* S24: 脚本测试弹窗（从 RuleEdit.vue 抽出，经 inject 共享状态）。
   2026-10-27 全新排版：请求体改 Monaco 编辑器，各区域限尺寸，结果区 Tab 切换。 */
import { computed, inject, ref } from 'vue';
import { NAlert, NButton, NEmpty, NInput, NModal, NSelect, NTab, NTabs, NTag } from 'naive-ui';
import { PlayCircleOutlined, SendOutlined, ThunderboltOutlined } from '@vicons/antd';
import MonacoWrapper from '@/editor/MonacoWrapper.vue';
import { useViewport } from '@/composables/useViewport';

const {
  testVisible, testing, testResult, test, runTest,
  pretty, prettyText, printText, methodOptions,
} = inject('ruleForm');

/* 第三十一批：手机档改全屏页（100vw × 100dvh，内部内容区滚动），
   平板/桌面保持 1060px 双栏弹窗。具体布局见 styles/mobile-editor.css。 */
const { isMobile } = useViewport();
const modalStyle = computed(() => (isMobile.value
  ? { width: '100vw', maxWidth: '100vw', height: '100dvh' }
  : { width: 'min(1060px, 94vw)', maxWidth: '1060px' }
));

/* ── 左栏请求配置页签：查询参数 / 请求头 / 请求体，单 Monaco 实例复用 ── */
const reqTab = ref('body');

/* 页签内容双向绑定：get/set 映射到 test 对象的对应字段 */
const reqContent = computed({
  get: () => test[reqTab.value] || '',
  set: (val) => { test[reqTab.value] = val; },
});

/* 页签提示行：格式示例（原输入框占位提示） */
const reqHint = computed(() => ({
  query_params: 'JSON 格式，如 {"id": "123"}',
  headers: 'JSON 格式，如 {"Content-Type": "application/json"}',
  body: 'JSON 格式请求体',
}[reqTab.value]));

/* 当前页签内容字节数（轻量提示） */
const reqBytes = computed(() =>
  new TextEncoder().encode(test[reqTab.value] || '').length
);

/* ── 结果 Tab 切换：单 Monaco 实例复用，内容/语言随 tab 走 ── */
const resultTab = ref('script_output');

const currentResultContent = computed(() => {
  const r = testResult.value;
  if (!r) return '';
  switch (resultTab.value) {
    case 'script_output': return pretty(r.script_output);
    case 'print_output': return printText(r.print_output);
    case 'response_body': return prettyText(r.response_body);
    default: return '';
  }
});

const currentResultLanguage = computed(() =>
  resultTab.value === 'print_output' ? 'plaintext' : 'json'
);
</script>

<style scoped>
/* ══════════ 弹窗头部 ══════════ */
.tp-header {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.tp-header__icon {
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
.tp-header__icon :deep(svg) {
  width: 18px;
  height: 18px;
}
.tp-header__title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}
.tp-header__badge {
  margin-left: auto;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--brand-50);
  color: var(--brand-600);
  font-size: 12px;
  font-weight: 500;
}

/* ══════════ 双栏布局 ══════════ */
.tp-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
  /* 弹窗内容区限高，两栏等高，超长内容在卡片内滚动 */
  height: min(520px, 66vh);
}
@media (max-width: 767px) {
  .tp-grid {
    grid-template-columns: 1fr;
    height: auto;
    max-height: 72vh;
    overflow-y: auto;
  }
}

/* ══════════ 卡片容器 ══════════ */
.tp-card {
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
.tp-card__head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-shrink: 0;
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--border-split);
}
.tp-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  font-size: 16px;
  color: var(--brand-600);
}
.tp-card__icon :deep(svg) {
  width: 16px;
  height: 16px;
}
.tp-card__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

/* ══════════ 行 / 字段 ══════════ */
.tp-row {
  display: flex;
  gap: var(--sp-2);
  flex-shrink: 0;
}
.tp-method {
  width: 100px;
  flex-shrink: 0;
}
.tp-path {
  flex: 1;
  min-width: 0;
}
.tp-field__required {
  color: var(--error-text);
}

/* 页签提示行：格式示例 + 字节数 */
.tp-req-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  font-size: 11px;
  color: var(--text-tertiary);
}
.tp-req-hint__text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tp-req-hint__meta {
  flex-shrink: 0;
}

/* Monaco 外框（2026-10-27 边界框改版后）：边框/圆角由 MonacoWrapper 组件内建
   统一提供，这里只保留布局职责，不再重复描边。
   flex:1 让编辑器填满卡片剩余高度（左右两栏同规格），min-height 保证
   错误提示较高时编辑器仍可见（超出部分在卡片内滚动）。
   display:flex + 子项默认 stretch：MonacoWrapper 根节点（height:100%）
   在框内上下撑满。 */
.tp-editor-frame {
  flex: 1;
  min-height: 120px;
  display: flex;
}

/* ══════════ 执行按钮 ══════════ */
.tp-run-btn {
  flex-shrink: 0;
  margin-top: auto; /* 推到底部 */
  font-weight: 500;
}

/* ══════════ 结果区 ══════════ */
.tp-status-tag {
  margin-left: auto;
}
.tp-alert {
  flex-shrink: 0;
}
/* 报错信息为多行结构化文案（分类/出错位置/原因/提示），保留换行 */
.tp-alert__text {
  white-space: pre-line;
}
/* 技术详情（原始异常 + 脚本调用栈）默认折叠 */
.tp-detail {
  margin-top: 6px;
  font-size: 12px;
}
.tp-detail summary {
  cursor: pointer;
  opacity: 0.75;
}
.tp-detail pre {
  margin: 4px 0 0;
  padding: 6px 8px;
  max-height: 140px;
  overflow: auto;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.05);
  font-size: 11px;
  white-space: pre-wrap;
  word-break: break-all;
}
.tp-tabs {
  flex-shrink: 0;
}
.tp-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}
</style>
