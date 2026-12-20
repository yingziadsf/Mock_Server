<template>
  <div class="page-view">
    <!-- 请求监控设置：自动刷新间隔（Monitor 轮询周期，进入页面时读取生效） -->
    <n-card class="page-card" :bordered="false" title="请求监控">
      <div class="setting-stack">
        <div class="setting-row">
          <div class="setting-row__label">自动刷新间隔</div>
          <n-input-number
            v-model:value="monitorInterval"
            :min="1"
            :max="60"
            :disabled="monitorSaveState === 'loading'"
            class="setting-control setting-control--sm"
          >
            <template #suffix>秒</template>
          </n-input-number>
          <div class="setting-row__desc">
            请求监控页开启「自动刷新」时的轮询周期；保存后重新进入请求监控页生效
          </div>
        </div>
        <div class="setting-actions">
          <n-button
            type="primary"
            class="btn-save"
            :class="{ 'is-success': monitorSaveState === 'success' }"
            :loading="monitorSaveState === 'loading'"
            @click="saveMonitorSettings"
          >
            <template #icon>
              <CheckOutlined v-if="monitorSaveState === 'success'" />
              <SaveOutlined v-else />
            </template>
            {{ monitorSaveState === 'success' ? '完成' : '保存' }}
          </n-button>
        </div>
      </div>
    </n-card>

    <!-- 请求日志设置：保留天数 + 最大条数（后端 log_collector 按此动态清理） -->
    <n-card class="page-card" :bordered="false" title="请求日志">
      <div class="setting-stack">
        <div class="setting-row">
          <div class="setting-row__label">日志保留天数</div>
          <n-input-number
            v-model:value="logRetentionDays"
            :min="0"
            :max="3650"
            :disabled="logSaveState === 'loading'"
            class="setting-control setting-control--sm"
          >
            <template #suffix>天</template>
          </n-input-number>
          <div class="setting-row__desc">
            超过保留天数的请求日志将自动清理；0 表示永久保留（仅按最大条数清理）。保存后立即生效
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-row__label">日志最大条数</div>
          <n-input-number
            v-model:value="maxLogEntries"
            :min="100"
            :max="1000000"
            :step="100"
            :disabled="logSaveState === 'loading'"
            class="setting-control setting-control--sm"
          >
            <template #suffix>条</template>
          </n-input-number>
          <div class="setting-row__desc">
            超出上限时自动删除最旧的日志；范围 100 ~ 1,000,000
          </div>
        </div>
        <div class="setting-actions">
          <n-button
            type="primary"
            class="btn-save"
            :class="{ 'is-success': logSaveState === 'success' }"
            :loading="logSaveState === 'loading'"
            @click="saveLogSettings"
          >
            <template #icon>
              <CheckOutlined v-if="logSaveState === 'success'" />
              <SaveOutlined v-else />
            </template>
            {{ logSaveState === 'success' ? '完成' : '保存' }}
          </n-button>
        </div>
      </div>
    </n-card>

    <!-- S24: 子组件化（时间服务 / AI 模型 / 第三方包仓库） -->
    <TimeServiceCard />
    <AiModelCard />
    <PackageRepo />
    <!-- Web 终端（第四十五批）：总开关 / 并发上限 / 空闲断开 -->
    <TerminalCard />
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue';
import { SaveOutlined, CheckOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';

import { settingsApi } from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';
import TimeServiceCard from './settings/TimeServiceCard.vue';
import AiModelCard from './settings/AiModelCard.vue';
import PackageRepo from './settings/PackageRepo.vue';
import TerminalCard from './settings/TerminalCard.vue';

/* ── 请求监控刷新间隔 ─────────────────────────────────────────── */
const monitorInterval = ref(3);
const { state: monitorSaveState, run: runMonitorSave } = useSaveButton();

async function saveMonitorSettings() {
  if (!monitorInterval.value || monitorInterval.value < 1) {
    message.error('刷新间隔必须为 1~60 的整数');
    return;
  }
  try {
    await runMonitorSave(async () => {
      await settingsApi.update({ monitor_refresh_interval: monitorInterval.value });
      message.success('已保存；重新进入请求监控页后按新间隔刷新');
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

/* ── 请求日志设置：保留天数 + 最大条数（PUT 合并保存，互不影响其他配置） ── */
const logRetentionDays = ref(0);
const maxLogEntries = ref(10000);
const { state: logSaveState, run: runLogSave } = useSaveButton();

async function saveLogSettings() {
  if (logRetentionDays.value === null || logRetentionDays.value < 0) {
    message.error('日志保留天数必须为 0~3650 的整数');
    return;
  }
  if (!maxLogEntries.value || maxLogEntries.value < 100) {
    message.error('日志最大条数必须为 100~1,000,000 的整数');
    return;
  }
  try {
    await runLogSave(async () => {
      const s = await settingsApi.update({
        log_retention_days: logRetentionDays.value,
        max_log_entries: maxLogEntries.value,
      });
      // 用后端钳制后的结果回显，避免界面显示越界值
      logRetentionDays.value = s.log_retention_days;
      maxLogEntries.value = s.max_log_entries;
      message.success('请求日志设置已保存，即时生效');
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

onMounted(() => {
  settingsApi.get().then((s) => {
    monitorInterval.value = s.monitor_refresh_interval || 3;
    logRetentionDays.value = s.log_retention_days ?? 0;
    maxLogEntries.value = s.max_log_entries || 10000;
  }).catch(() => {});
});
</script>

<style>
/* 设置行结构类（.setting-row / .setting-stack / .setting-actions）已提升为
   全局组件类，见 styles/global.css；此处不再重复定义。 */
</style>
