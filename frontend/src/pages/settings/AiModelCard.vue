<template>
  <n-card class="page-card ai-model-card" :bordered="false" title="AI 模型配置">
    <div class="setting-stack">
      <div class="setting-row">
        <div class="setting-row__label">启用 AI 生成脚本</div>
        <n-switch v-model:value="aiEnabled" />
        <div class="setting-row__desc">
          开启后，规则编辑器「插入模板 → AI 生成脚本」可用；调用内网 OpenAI 兼容大模型
          （如 qwen / minimax）按需求描述生成可直接运行的沙箱脚本
        </div>
      </div>

      <!-- 模型条目列表 -->
      <div v-for="(m, idx) in models" :key="idx" class="ai-model-item">
        <div class="ai-model-item__head">
          <span class="ai-model-item__title">模型 {{ idx + 1 }}</span>
          <n-button
            size="tiny"
            quaternary
            type="error"
            :disabled="cfgDisabled"
            @click="removeModel(idx)"
          >
            删除
          </n-button>
        </div>
        <div class="ai-model-fields">
          <div class="ai-model-field">
            <div class="ai-model-field__label">名称</div>
            <n-input
              v-model:value="m.label"
              :disabled="cfgDisabled"
              placeholder="如 Qwen3.6-35B"
            />
          </div>
          <div class="ai-model-field">
            <div class="ai-model-field__label">接口地址</div>
            <n-input
              v-model:value="m.api_base"
              :disabled="cfgDisabled"
              placeholder="OpenAI 兼容网关，如 http://192.168.1.100:8000/v1"
            />
          </div>
          <div class="ai-model-field">
            <div class="ai-model-field__label">模型名</div>
            <n-input
              v-model:value="m.model"
              :disabled="cfgDisabled"
              placeholder="如 qwen3.6-35b"
            />
          </div>
          <div class="ai-model-field">
            <div class="ai-model-field__label">API Key</div>
            <n-input
              v-model:value="m.api_key"
              :disabled="cfgDisabled"
              type="password"
              show-password-on="click"
              placeholder="留空或保持掩码表示不修改原密钥"
            />
          </div>
        </div>
        <div class="ai-model-item__foot">
          <n-button
            size="small"
            :loading="!!m._testing"
            :disabled="cfgDisabled"
            @click="testOne(m)"
          >
            测试连接
          </n-button>
          <span v-if="m._testMsg" :class="m._testOk ? 'ai-test-ok' : 'ai-test-fail'">
            {{ m._testMsg }}
          </span>
        </div>
      </div>

      <n-button dashed block :disabled="cfgDisabled" @click="addModel">
        + 添加模型
      </n-button>

      <div class="setting-row">
        <div class="setting-row__label">默认模型</div>
        <n-select
          v-model:value="defaultModel"
          :options="defaultOptions"
          :disabled="cfgDisabled"
          class="setting-control setting-control--md"
          placeholder="默认取第一个模型"
        />
        <div class="setting-row__desc">AI 生成脚本时的缺省选择，弹窗内可临时切换</div>
      </div>

      <div class="setting-row">
        <div class="setting-row__label">调用超时</div>
        <n-input-number
          v-model:value="aiTimeout"
          :min="5"
          :max="300"
          :disabled="cfgDisabled"
          class="setting-control setting-control--sm"
        >
          <template #suffix>秒</template>
        </n-input-number>
        <div class="setting-row__desc">
          单次模型调用的超时时间（5~300 秒）；生成含自动重试，总耗时最多约 3 倍
        </div>
      </div>

      <div class="setting-actions">
        <n-button
          type="primary"
          class="btn-save"
          :class="{ 'is-success': saveState === 'success' }"
          :loading="saveState === 'loading'"
          @click="save"
        >
          <template #icon>
            <CheckOutlined v-if="saveState === 'success'" />
            <SaveOutlined v-else />
          </template>
          {{ saveState === 'success' ? '完成' : '保存' }}
        </n-button>
      </div>
    </div>
  </n-card>
</template>

<script setup>
/* AI 模型配置：模型列表增删改 + 连通性测试 + 默认模型与超时。
   api_key 以掩码回显（***后4位），留空或保持掩码保存时后端保留原密钥。 */
import { computed, onMounted, ref } from 'vue';
import { NButton, NCard, NInput, NInputNumber, NSelect, NSwitch } from 'naive-ui';
import { SaveOutlined, CheckOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { aiApi, settingsApi } from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';

const aiEnabled = ref(true);
const models = ref([]);
const defaultModel = ref('');
const aiTimeout = ref(120);
const { state: saveState, run: runSave } = useSaveButton();

/* 开关关闭时全部配置项置灰不可编辑（开关与保存按钮本身保持可用） */
const cfgDisabled = computed(() => saveState.value === 'loading' || !aiEnabled.value);

function blankModel() {
  return { label: '', api_base: '', model: '', api_key: '', _testing: false, _testMsg: '', _testOk: false };
}

function addModel() {
  models.value.push(blankModel());
}

function removeModel(idx) {
  models.value.splice(idx, 1);
  if (!models.value.some((m) => (m.label || m.model) === defaultModel.value)) {
    defaultModel.value = '';
  }
}

const defaultOptions = computed(() =>
  models.value
    .filter((m) => (m.label || m.model))
    .map((m) => ({ label: m.label || m.model, value: m.label || m.model })));

async function testOne(m) {
  const apiBase = String(m.api_base || '').trim().replace(/\/+$/, '');
  const model = String(m.model || '').trim();
  if (!/^https?:\/\//i.test(apiBase) || !model) {
    message.error('请先填写接口地址（http/https）与模型名');
    return;
  }
  m._testing = true;
  m._testMsg = '';
  try {
    const res = await aiApi.testConnection({
      api_base: apiBase,
      model,
      api_key: m.api_key || '',
      timeout: 10,
    });
    m._testOk = !!res.ok;
    m._testMsg = res.ok
      ? `连接正常（${res.latency_ms} ms）`
      : `连接失败：${res.error || '未知错误'}`;
    if (res.ok) message.success('模型连接正常');
  } catch (e) {
    m._testOk = false;
    m._testMsg = '连接测试请求失败';
    notifyError(e, '测试连接失败');
  } finally {
    m._testing = false;
  }
}

function validate() {
  for (const m of models.value) {
    const apiBase = String(m.api_base || '').trim();
    const model = String(m.model || '').trim();
    const label = String(m.label || '').trim();
    if (!label) {
      message.error('每个模型条目都需要填写名称');
      return false;
    }
    if (!/^https?:\/\//i.test(apiBase)) {
      message.error(`模型「${label}」的接口地址必须以 http:// 或 https:// 开头`);
      return false;
    }
    if (!model) {
      message.error(`模型「${label}」需要填写模型名`);
      return false;
    }
  }
  const labels = models.value.map((m) => String(m.label || '').trim());
  if (new Set(labels).size !== labels.length) {
    message.error('模型名称不能重复');
    return false;
  }
  return true;
}

async function save() {
  // 开关关闭时配置项已置灰不可编辑，跳过模型校验（避免半截条目挡住开关/超时保存）
  if (aiEnabled.value && !validate()) return;
  try {
    await runSave(async () => {
      const payload = {
        ai_enabled: aiEnabled.value,
        ai_models: models.value.map((m) => ({
          label: String(m.label || '').trim(),
          api_base: String(m.api_base || '').trim().replace(/\/+$/, ''),
          model: String(m.model || '').trim(),
          api_key: m.api_key || '',
        })),
        ai_default_model: defaultModel.value || '',
        ai_timeout: aiTimeout.value,
      };
      const s = await settingsApi.update(payload);
      // 用后端处理结果回显（api_key 掩码、超时钳制、条目规整）
      models.value = (s.ai_models || []).map((m) => ({ ...blankModel(), ...m }));
      aiEnabled.value = s.ai_enabled !== false;
      aiTimeout.value = s.ai_timeout || 120;
      defaultModel.value = s.ai_default_model || '';
      message.success('AI 模型配置已保存');
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

onMounted(() => {
  settingsApi.get().then((s) => {
    aiEnabled.value = s.ai_enabled !== false;
    models.value = (s.ai_models || []).map((m) => ({ ...blankModel(), ...m }));
    aiTimeout.value = s.ai_timeout || 120;
    defaultModel.value = s.ai_default_model || '';
    if (!models.value.length) models.value.push(blankModel());
  }).catch(() => {});
});
</script>

<style scoped>
/* 设置行结构类已提升为全局组件类（styles/global.css），不再重复定义。
   模型条目内的字段标签是表单小标签，独立用 .ai-model-field__label
   （13px / 500 / --text-secondary），不复用行标题的 600 字重。
   成功态按钮的 #18a058 字面量绿已移除，与全局约定一致。 */

/* ── 模型条目卡片 ── */
.ai-model-item {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  padding: var(--sp-3);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
  background: var(--bg-page-alt);
}
.ai-model-item__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.ai-model-item__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}
.ai-model-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-2) var(--sp-4);
}
@media (max-width: 767px) {
  .ai-model-fields {
    grid-template-columns: 1fr;
  }
}
.ai-model-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.ai-model-field__label {
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--text-secondary);
  line-height: 1.5;
}
.ai-model-item__foot {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: 12px;
}
.ai-test-ok {
  color: var(--success-text);
}
.ai-test-fail {
  color: var(--error-text);
}
</style>
