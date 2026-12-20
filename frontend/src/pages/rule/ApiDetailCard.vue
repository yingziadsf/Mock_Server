<template>
  <!-- 接口详情（第五十五批 · 样式重构）：文档态优先展示，点「编辑」切表单。
       阅读态（默认）：请求/响应参数紧凑记录行（名 + 类型/位置徽标 + 必填星 +
       说明）并排，响应示例默认折叠成一行预览。编辑态：参数表 + 响应示例表单。
       「接口详情」面板标题与「接口说明」分区已按需求移除（页签名即标题，
       description 数据随规则透传保存、仅不再展示/编辑，存量不丢）。
       只读权限（ruleReadOnly）永远停在阅读态，连「编辑」按钮都不渲染。
       纯文档元数据（随规则保存，不参与 mock 执行）。 -->
  <div class="api-detail" :class="{ 'is-readonly': readOnly }">
    <!-- 顶部条：仅保留 读↔编辑 切换（右对齐） -->
    <div class="api-detail__bar">
      <n-button
        v-if="editMode"
        text
        type="primary"
        size="small"
        @click="editMode = false"
      >
        <template #icon><CheckOutlined /></template>
        完成
      </n-button>
      <n-button
        v-else-if="!readOnly"
        text
        type="primary"
        size="small"
        @click="editMode = true"
      >
        <template #icon><EditOutlined /></template>
        编辑
      </n-button>
    </div>

    <!-- ══════════ 阅读态（默认） ══════════ -->
    <template v-if="!editMode">
      <div class="api-read__cols">
        <div class="api-read__col">
          <div class="api-read__col-title">请求参数 · {{ form.api_detail.request_params.length }}</div>
          <template v-if="form.api_detail.request_params.length">
            <div
              v-for="p in form.api_detail.request_params"
              :key="p._uid"
              class="p-row"
            >
              <div class="p-row__line">
                <span class="p-row__name">{{ p.name || '（未命名）' }}</span>
                <span class="p-chip p-chip--type">{{ p.type }}</span>
                <span v-if="p.in" class="p-chip">{{ inLabel(p.in) }}</span>
                <span v-if="p.required" class="p-row__req" title="必填">*</span>
              </div>
              <div v-if="p.note" class="p-row__note">{{ p.note }}</div>
            </div>
          </template>
          <div v-else class="api-read__empty">未填写请求参数</div>
        </div>

        <div class="api-read__col">
          <div class="api-read__col-title">响应参数 · {{ form.api_detail.response_params.length }}</div>
          <template v-if="form.api_detail.response_params.length">
            <div
              v-for="p in form.api_detail.response_params"
              :key="p._uid"
              class="p-row"
            >
              <div class="p-row__line">
                <span class="p-row__name">{{ p.name || '（未命名）' }}</span>
                <span class="p-chip p-chip--type">{{ p.type }}</span>
                <span v-if="p.required" class="p-row__req" title="必填">*</span>
              </div>
              <div v-if="p.note" class="p-row__note">{{ p.note }}</div>
            </div>
          </template>
          <div v-else class="api-read__empty">未填写响应参数</div>
        </div>
      </div>

      <!-- 响应示例：默认折叠成一行预览，点击展开等宽全文（查看是读操作，只读态也允许） -->
      <div class="api-read__example">
        <button
          type="button"
          class="ex-toggle"
          :disabled="!form.api_detail.response_example"
          :aria-expanded="exampleOpen ? 'true' : 'false'"
          @click="exampleOpen = !exampleOpen"
        >
          <span class="api-sec__title">响应示例</span>
          <span v-if="!exampleOpen && form.api_detail.response_example" class="ex-preview">
            {{ examplePreview }}
          </span>
          <span v-else-if="!form.api_detail.response_example" class="ex-preview is-empty">
            未填写响应示例
          </span>
          <span v-if="form.api_detail.response_example" class="ex-chevron">
            <DownOutlined v-if="!exampleOpen" />
            <UpOutlined v-else />
          </span>
        </button>
        <pre v-if="exampleOpen && form.api_detail.response_example" class="ex-pre">{{ form.api_detail.response_example }}</pre>
      </div>
    </template>

    <!-- ══════════ 编辑态：参数表 + 响应示例（接口说明分区已移除） ══════════ -->
    <template v-else>
      <div class="api-sec">
        <div class="api-sec__head">
          <span class="api-sec__title">请求参数</span>
          <span class="api-sec__hint">参数位置：Query / 路径 / 请求头 / 请求体</span>
        </div>
        <n-data-table
          :columns="requestParamColumns"
          :data="form.api_detail.request_params"
          :pagination="false"
          size="small"
          :row-key="(row) => row._uid"
        />
        <n-button v-if="!readOnly" dashed block @click="addReqParam">
          <template #icon><PlusOutlined /></template>
          添加请求参数
        </n-button>
      </div>

      <div class="api-sec">
        <div class="api-sec__head">
          <span class="api-sec__title">响应参数</span>
          <span class="api-sec__hint">响应体字段的含义与类型</span>
        </div>
        <n-data-table
          :columns="responseParamColumns"
          :data="form.api_detail.response_params"
          :pagination="false"
          size="small"
          :row-key="(row) => row._uid"
        />
        <n-button v-if="!readOnly" dashed block @click="addRespParam">
          <template #icon><PlusOutlined /></template>
          添加响应参数
        </n-button>
      </div>

      <div class="api-sec">
        <div class="api-sec__head">
          <span class="api-sec__title">响应示例</span>
          <span class="api-sec__hint">一段真实响应报文示例</span>
        </div>
        <n-input
          v-model:value="form.api_detail.response_example"
          type="textarea"
          class="api-example"
          :rows="5"
          :disabled="readOnly"
          placeholder='{"code": 200, "message": "success", "data": {}}'
        />
      </div>
    </template>
  </div>
</template>

<script setup>
/* S24 子卡：规则编辑页「接口详情」页签内容。
 * 状态/列定义由 useRuleForm() 经 provide('ruleForm') 共享，只做展示与绑定。
 * 样式重构：阅读态（默认）/ 编辑态切换；只读权限恒为阅读态。 */
import { computed, inject, ref } from 'vue';
import { NButton, NDataTable, NInput } from 'naive-ui';
import { CheckOutlined, DownOutlined, EditOutlined, PlusOutlined, UpOutlined } from '@vicons/antd';

const {
  form, requestParamColumns, responseParamColumns, addReqParam, addRespParam, apiInOptions,
} = inject('ruleForm');

const injectedReadOnly = inject('ruleReadOnly', null);
const readOnly = computed(() => !!injectedReadOnly?.value);

/* 读↔编辑切换：只读权限强制阅读态（编辑按钮不渲染） */
const editMode = ref(false);
const exampleOpen = ref(false);

/* 响应示例折叠态预览：取首行，长行由 CSS 截断 */
const examplePreview = computed(() => {
  const ex = form.api_detail.response_example || '';
  return ex.split('\n')[0] || '未填写响应示例';
});

/* 参数位置 value → 表单下拉同款文案（Query/路径/请求头/请求体） */
const IN_LABEL = Object.fromEntries((apiInOptions || []).map((o) => [o.value, o.label]));
function inLabel(v) {
  return IN_LABEL[v] || v;
}
</script>

<style scoped>
.api-detail {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
/* 只读态：编辑态输入框/表格/按钮不可交互（阅读态本就无输入控件） */
.api-detail.is-readonly :deep(.n-input),
.api-detail.is-readonly :deep(.n-data-table),
.api-detail.is-readonly :deep(.n-button) {
  pointer-events: none;
}

/* ── 顶部条：仅 读↔编辑 切换（右对齐；标题已移除） ── */
.api-detail__bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--sp-3);
  min-height: 24px;
}

/* ── 阅读态 ── */
.api-read__cols {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
  padding: var(--sp-3) 0;
  border-top: 1px solid var(--border-split);
  border-bottom: 1px solid var(--border-split);
}
.api-read__col + .api-read__col {
  border-left: 1px solid var(--border-split);
  padding-left: var(--sp-4);
}
.api-read__col-title {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: var(--sp-2);
}
.api-read__empty {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}

/* 参数记录行：一行 名+徽标+必填星，说明另起一行灰字（无说明即单行） */
.p-row {
  padding: var(--sp-1) 0;
}
.p-row__line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.p-row__name {
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-all;
}
.p-chip {
  flex: none;
  font-size: var(--fs-xs);
  line-height: 1.6;
  color: var(--text-tertiary);
  background: var(--bg-page);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  padding: 0 6px;
}
.p-chip--type {
  font-family: var(--font-mono);
}
.p-row__req {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--error-text);
}
.p-row__note {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  line-height: 1.7;
  word-break: break-word;
}

/* 响应示例：折叠条（首行预览） + 展开等宽块 */
.api-read__example {
  display: flex;
  flex-direction: column;
}
.ex-toggle {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  width: 100%;
  padding: var(--sp-2) var(--sp-3);
  background: var(--bg-page);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  cursor: pointer;
  text-align: left;
}
.ex-toggle:disabled {
  cursor: default;
  opacity: 0.75;
}
.ex-preview {
  flex: 1;
  min-width: 0;
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ex-preview.is-empty {
  font-family: inherit;
}
.ex-chevron {
  flex: none;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  display: flex;
  align-items: center;
}
.ex-pre {
  margin: var(--sp-2) 0 0;
  padding: var(--sp-3);
  background: var(--bg-page);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  line-height: 1.6;
  color: var(--text-primary);
  max-height: 280px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
}

/* ── 编辑态（原四分区） ── */
.api-sec {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}
.api-sec__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-3);
}
.api-sec__title {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-primary);
}
.api-sec__hint {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
/* 响应示例：等宽字体，报文缩进对齐一眼可辨 */
.api-example :deep(textarea) {
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
}

@media (max-width: 767px) {
  .api-sec__head { flex-wrap: wrap; }
  /* 窄屏参数双栏回落纵向，分隔线换向 */
  .api-read__cols { grid-template-columns: 1fr; gap: var(--sp-3); }
  .api-read__col + .api-read__col {
    border-left: none;
    padding-left: 0;
    border-top: 1px solid var(--border-split);
    padding-top: var(--sp-3);
  }
}
</style>
