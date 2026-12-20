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
      <div class="ai-header">
        <span class="ai-header__icon">
          <RobotOutlined style="width: 18px; height: 18px" />
        </span>
        <span class="ai-header__title">AI 生成脚本</span>
        <span class="ai-header__badge">{{ badgeText }}</span>
      </div>
    </template>

    <div class="ai-grid">
      <!-- ══════════ 左栏：需求与示例数据 ══════════ -->
      <section class="ai-card">
        <div class="ai-card__head">
          <span class="ai-card__icon"><EditOutlined /></span>
          <span class="ai-card__title">需求描述</span>
        </div>

        <n-input
          v-model:value="need"
          type="textarea"
          :rows="5"
          class="ai-need"
          placeholder="用自然语言描述脚本要做什么，例如：从 JSON 请求体取出 order.id 和 user.level，level 大于 5 时返回 vip=true 和折扣 0.8，否则 vip=false"
        />

        <div class="ai-req-hint">
          <span class="ai-req-hint__text">示例数据（可选）：粘贴请求报文或其他样例，生成更贴合实际</span>
          <span class="ai-req-hint__meta">{{ sampleBytes }} 字节</span>
        </div>

        <div class="ai-editor-frame">
          <MonacoWrapper
            v-model="sample"
            :language="sampleLanguage"
            height="100%"
          />
        </div>

        <div class="ai-model-row">
          <n-select
            v-model:value="modelKey"
            :options="modelOptions"
            :loading="!!modelsLoading"
            size="small"
            class="ai-model-select"
            placeholder="选择模型"
          />
          <n-button
            type="primary"
            class="ai-gen-btn"
            :loading="!!loading"
            :disabled="!canGenerate"
            @click="onGenerate"
          >
            {{ result.script ? '重新生成' : '生成脚本' }}
          </n-button>
        </div>
        <div v-if="configError" class="ai-error">{{ configError }}</div>
      </section>

      <!-- ══════════ 右栏：生成结果 ══════════ -->
      <section class="ai-card">
        <div class="ai-card__head">
          <span class="ai-card__icon"><CodeOutlined /></span>
          <span class="ai-card__title">生成结果</span>
          <span v-if="result.attempts" class="ai-actions">
            <n-tag size="tiny" :bordered="false">第 {{ result.attempts }} 次生成</n-tag>
          </span>
        </div>

        <div class="ai-req-hint">
          <span class="ai-req-hint__text">{{ resultHint }}</span>
        </div>

        <div class="ai-editor-frame">
          <MonacoWrapper
            v-if="result.script || loading"
            v-model="result.script"
            language="python"
            height="100%"
          />
          <div v-else class="ai-empty">生成的脚本会显示在这里，可手动微调后再插入编辑器</div>
        </div>

        <div v-if="result.explanation" class="ai-explain">{{ result.explanation }}</div>
        <div v-if="checkErrors" class="ai-error">{{ checkErrors }}</div>
        <div v-if="sandboxTips.length" class="ai-sandbox-tips">
          <span class="ai-req-hint__text">脚本所需沙箱开关：</span>
          <n-tag v-for="t in sandboxTips" :key="t" size="tiny" type="warning" :bordered="false">{{ t }}</n-tag>
        </div>
        <div v-if="result.error" class="ai-error">{{ result.error }}</div>

        <!-- 细化反馈：对生成结果追加修改意见再生成 -->
        <div v-if="result.script" class="ai-refine-row">
          <n-input
            v-model:value="feedback"
            size="small"
            placeholder="对结果不满意？描述要修改的地方，按反馈重新生成"
            @keyup.enter="onRefine"
          />
          <n-button
            size="small"
            :loading="!!loading"
            :disabled="!feedback.trim()"
            @click="onRefine"
          >
            按反馈修改
          </n-button>
        </div>

        <div class="ai-bottom-actions">
          <n-button class="ai-cancel-btn" @click="emit('update:show', false)">取消</n-button>
          <n-button v-if="result.script" class="ai-mini-btn" @click="onCopy">复制</n-button>
          <n-button
            type="primary"
            class="ai-insert-btn"
            :disabled="!result.script"
            :loading="!!checking"
            @click="onInsert"
          >
            插入编辑器
          </n-button>
        </div>
      </section>
    </div>
  </n-modal>
</template>

<script setup>
/* AI 生成规则脚本弹窗：描述需求（可附示例数据）→ 调内网大模型生成
   沙箱脚本 → 自动静态校验（后端闭环）→ 可追加反馈细化 → 校验后插入编辑器。
   布局与 GenScriptDialog 对齐：左右双栏卡片 + Monaco 编辑器。 */
import { computed, reactive, ref, watch } from 'vue';
import { useViewport } from '@/composables/useViewport';
import { NButton, NInput, NModal, NSelect, NTag } from 'naive-ui';
import { CodeOutlined, EditOutlined, RobotOutlined } from '@vicons/antd';
import MonacoWrapper from '@/editor/MonacoWrapper.vue';
import { aiApi, scriptsApi, settingsApi } from '@/api';
import { message } from '@/utils/naive-discrete';

const props = defineProps({
  show: { type: Boolean, default: false },
  /* 当前规则沙箱配置（useRuleForm 的 sandbox + timeout），
     传给模型提示可用能力，超范围时在结果区提示需开的开关 */
  sandboxConfig: { type: Object, default: null },
});
const emit = defineEmits(['update:show', 'insert']);

/* 第三十一批：手机档改全屏页；平板/桌面保持 1060px 双栏弹窗。 */
const { isMobile } = useViewport();
const modalStyle = computed(() => (isMobile.value
  ? { width: '100vw', maxWidth: '100vw', height: '100dvh' }
  : { width: 'min(1060px, 94vw)', maxWidth: '1060px' }
));

const need = ref('');
const sample = ref('');
const modelKey = ref(null);
const loading = ref(false);
const checking = ref(false);
const modelsLoading = ref(false);
const feedback = ref('');
const configError = ref('');
const models = ref([]);
const defaultModel = ref('');
const aiEnabled = ref(true);

const result = reactive({
  script: '', explanation: '', required_sandbox: {},
  check: null, attempts: 0, error: '', error_type: null,
});

/* ── 模型列表（GET /settings 的 ai_models；管理员含网关信息，普通用户仅名称） ── */
const modelOptions = computed(() =>
  models.value.map((m) => ({ label: m.label || m.model, value: m.label || m.model })));

const badgeText = computed(() => {
  if (!aiEnabled.value) return '功能未启用';
  if (configError.value && !models.value.length) return '未配置模型';
  return modelKey.value || '选择模型';
});

const canGenerate = computed(() =>
  !!need.value.trim() && !!modelKey.value && !loading.value && aiEnabled.value);

const sampleBytes = computed(() => new TextEncoder().encode(sample.value).length);

/* 示例数据高亮：JSON / XML 粗略识别，其余纯文本 */
const sampleLanguage = computed(() => {
  const t = sample.value.trim();
  if (t.startsWith('{') || t.startsWith('[')) return 'json';
  if (t.startsWith('<')) return 'xml';
  return 'plaintext';
});

const resultHint = computed(() => {
  if (loading.value) return '正在生成，请稍候（大模型推理可能需要数十秒）…';
  if (result.error) return '生成未成功';
  if (result.script) return '可直接编辑微调，插入前会自动做一次语法校验';
  return '填写需求后点击「生成脚本」';
});

const checkErrors = computed(() => {
  const errs = result.check && result.check.errors;
  if (!errs || !errs.length) return '';
  return errs.map((e) => `第${e.line}行：${e.message}`).join('\n');
});

/* 脚本所需沙箱开关提示：与当前规则沙箱配置对比，超出的列出来 */
const sandboxTips = computed(() => {
  const rs = result.required_sandbox || {};
  const cur = props.sandboxConfig || {};
  const tips = [];
  const mode = rs.import_mode;
  if (mode && mode !== 'whitelist') {
    tips.push(mode === 'custom' ? '导入模式：自定义（第三方包）' : '导入模式：标准库');
  }
  if (rs.allow_filesystem && !cur.allow_filesystem) tips.push('允许文件系统操作');
  if (rs.allow_network && !cur.allow_network) tips.push('允许网络请求');
  if (!cur.allow_import && (mode || (rs.modules || []).length)) tips.push('允许导入模块');
  if ((rs.custom_packages || []).length) {
    tips.push(`第三方包：${rs.custom_packages.join('、')}`);
  }
  return tips;
});

async function loadModels() {
  modelsLoading.value = true;
  try {
    const data = await settingsApi.get();
    aiEnabled.value = data.ai_enabled !== false;
    models.value = (data.ai_models || []).filter((m) => m && (m.label || m.model));
    defaultModel.value = data.ai_default_model || '';
    const prefer = models.value.find((m) => (m.label || m.model) === defaultModel.value);
    modelKey.value = (prefer || models.value[0] || {}).label || null;
    configError.value = models.value.length
      ? ''
      : '尚未配置 AI 模型，请在「系统设置 → AI 模型配置」中添加后重试';
    if (!aiEnabled.value) configError.value = 'AI 生成功能未启用，请在「系统设置 → AI 模型配置」中开启';
  } catch (e) {
    configError.value = '模型列表加载失败，请刷新重试';
  } finally {
    modelsLoading.value = false;
  }
}
watch(() => props.show, (v) => { if (v) loadModels(); });

function resetResult() {
  result.script = '';
  result.explanation = '';
  result.required_sandbox = {};
  result.check = null;
  result.attempts = 0;
  result.error = '';
  result.error_type = null;
}

async function callGenerate(payload) {
  loading.value = true;
  try {
    const res = await aiApi.generateScript(payload);
    result.script = res.script || '';
    result.explanation = res.explanation || '';
    result.required_sandbox = res.required_sandbox || {};
    result.check = res.check || null;
    result.attempts = res.attempts || 0;
    result.error = res.success ? '' : (res.error || '生成失败，请重试');
    result.error_type = res.error_type || null;
    if (res.success) {
      message.success(`已生成脚本（模型：${res.model || modelKey.value}）`);
    } else {
      message.warning(res.error || '生成失败，请重试');
    }
    return res.success;
  } catch (e) {
    result.error = (e && e.message) || 'AI 服务调用失败，请检查模型配置与网络';
    message.error(result.error);
    return false;
  } finally {
    loading.value = false;
  }
}

function onGenerate() {
  if (!canGenerate.value) return;
  resetResult();
  callGenerate({
    need: need.value,
    sample: sample.value || null,
    model_key: modelKey.value,
    sandbox_config: props.sandboxConfig || null,
  });
}

function onRefine() {
  if (!feedback.value.trim() || !result.script || loading.value) return;
  callGenerate({
    need: need.value,
    sample: sample.value || null,
    model_key: modelKey.value,
    sandbox_config: props.sandboxConfig || null,
    prev_script: result.script,
    feedback: feedback.value,
  });
  feedback.value = '';
}

/* 插入前自动过一次静态语法检查（结果区可能被手改过） */
async function onInsert() {
  if (!result.script) return;
  checking.value = true;
  try {
    const res = await scriptsApi.check({ script_content: result.script });
    if (res.errors && res.errors.length) {
      result.check = res;
      message.error('脚本未通过语法校验，请先修正标红问题');
      return;
    }
    emit('insert', result.script);
    emit('update:show', false);
  } catch (e) {
    message.error('语法检查失败，请重试');
  } finally {
    checking.value = false;
  }
}

async function onCopy() {
  try {
    await navigator.clipboard.writeText(result.script);
    message.success('脚本已复制到剪贴板');
  } catch (e) {
    message.error('复制失败，请手动选中复制');
  }
}
</script>

<style scoped>
/* ══════════ 弹窗头部（与报文生成脚本弹窗同规格） ══════════ */
.ai-header {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.ai-header__icon {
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
.ai-header__icon :deep(svg) {
  width: 18px;
  height: 18px;
}
.ai-header__title {
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
}
.ai-header__badge {
  margin-left: auto;
  padding: 2px 10px;
  border-radius: 999px;
  background: var(--brand-50);
  color: var(--brand-600);
  font-size: 12px;
  font-weight: 500;
}

/* ══════════ 双栏布局 ══════════ */
.ai-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-4);
  height: min(560px, 68vh);
}
@media (max-width: 767px) {
  .ai-grid {
    grid-template-columns: 1fr;
    height: auto;
    max-height: 72vh;
    overflow-y: auto;
  }
}

/* ══════════ 卡片容器（与报文生成脚本弹窗同规格） ══════════ */
.ai-card {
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
.ai-card__head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-shrink: 0;
  padding-bottom: var(--sp-2);
  border-bottom: 1px solid var(--border-split);
}
.ai-card__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  font-size: 16px;
  color: var(--brand-600);
}
.ai-card__icon :deep(svg) {
  width: 16px;
  height: 16px;
}
.ai-card__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}
.ai-actions {
  margin-left: auto;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 6px;
}

.ai-need {
  flex-shrink: 0;
}

/* 提示行：示例数据说明 + 字节数 */
.ai-req-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  font-size: 11px;
  color: var(--text-tertiary);
}
.ai-req-hint__text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ai-req-hint__meta {
  flex-shrink: 0;
}

/* Monaco 外框：flex:1 撑满卡片剩余高度 */
.ai-editor-frame {
  flex: 1;
  min-height: 120px;
  display: flex;
}
.ai-editor-frame .ai-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 18px 12px;
  text-align: center;
  font-size: 12px;
  color: var(--text-tertiary);
  border: 1px dashed var(--border-split);
  border-radius: var(--radius-md, 8px);
}

/* 模型选择 + 生成按钮行 */
.ai-model-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-shrink: 0;
}
.ai-model-select {
  flex: 1;
  min-width: 0;
}
.ai-gen-btn {
  font-weight: 500;
}

/* 结果辅助信息 */
.ai-explain {
  flex-shrink: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--text-secondary);
}
.ai-error {
  flex-shrink: 0;
  font-size: 12px;
  white-space: pre-line;
  color: var(--error-text);
}
.ai-sandbox-tips {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11px;
  color: var(--text-tertiary);
}

/* 细化反馈行 */
.ai-refine-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-shrink: 0;
}

/* ══════════ 底部操作行（推到底部） ══════════ */
.ai-bottom-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
  flex-shrink: 0;
  margin-top: auto;
}
.ai-insert-btn {
  font-weight: 500;
}
</style>
