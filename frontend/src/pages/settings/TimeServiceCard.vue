<template>
    <n-card class="page-card" :bordered="false" title="时间服务">
      <div class="setting-stack">
        <div class="setting-row">
          <div class="setting-row__label">时间服务地址</div>
          <n-select
            v-model:value="timeServiceType"
            :options="typeOptions"
            :disabled="timeSaveState === 'loading'"
            class="setting-control setting-control--xs"
          />
          <n-input
            v-model:value="timeServiceUrl"
            :disabled="timeSaveState === 'loading'"
            :placeholder="urlPlaceholder"
            class="setting-control setting-control--lg"
            clearable
          />
          <n-button
            :loading="testing"
            :disabled="!String(timeServiceUrl || '').trim() || timeSaveState === 'loading'"
            @click="testTimeConnection"
          >
            <template #icon><LinkOutlined /></template>
            测试连接
          </n-button>
          <div class="setting-row__desc">
            HTTP：部署在独立服务器上的时间服务（见 time_service/time_server.py）；
            NTP / SNTP：标准时间服务器（UDP 123，SNTP 与 NTP 报文一致）；
            留空表示不启用，系统全部使用本机本地时间；服务不可用时自动回退本机时间
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-row__label">调用超时</div>
          <n-input-number
            v-model:value="timeServiceTimeout"
            :min="1"
            :max="60"
            :disabled="timeSaveState === 'loading'"
            class="setting-control setting-control--sm"
          >
            <template #suffix>秒</template>
          </n-input-number>
          <div class="setting-row__desc">
            单次调用时间服务的超时时间，超时视为调用失败、走本地时间回退（1~60 秒）
          </div>
        </div>
        <div class="setting-row">
          <div class="setting-row__label">同步间隔</div>
          <n-input-number
            v-model:value="timeServiceSyncInterval"
            :min="1"
            :max="3600"
            :disabled="timeSaveState === 'loading'"
            class="setting-control setting-control--sm"
          >
            <template #suffix>秒</template>
          </n-input-number>
          <div class="setting-row__desc">
            后台按此间隔拉取权威时间、修正本机与时钟的漂移（1~3600 秒）
          </div>
        </div>
        <div class="setting-actions">
          <n-button
            type="primary"
            class="btn-save"
            :class="{ 'is-success': timeSaveState === 'success' }"
            :loading="timeSaveState === 'loading'"
            @click="saveTimeSettings"
          >
            <template #icon>
              <CheckOutlined v-if="timeSaveState === 'success'" />
              <SaveOutlined v-else />
            </template>
            {{ timeSaveState === 'success' ? '完成' : '保存' }}
          </n-button>
        </div>
      </div>
    </n-card>

</template>

<script setup>
import { ref, computed, onMounted } from 'vue';
import { SaveOutlined, CheckOutlined, LinkOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { settingsApi } from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';

/* ── 时间服务设置：由 backend/config.ini 迁移至此，保存后立即生效 ── */
/* 协议类型：http=自建 time_server；ntp/sntp=标准时间服务器（UDP 123） */
const timeServiceType = ref('http');
const timeServiceUrl = ref('');
const timeServiceTimeout = ref(3);
const timeServiceSyncInterval = ref(60);
const testing = ref(false);
const { state: timeSaveState, run: runTimeSave } = useSaveButton();

const typeOptions = [
  { label: 'HTTP', value: 'http' },
  { label: 'NTP', value: 'ntp' },
  { label: 'SNTP', value: 'sntp' },
];

const urlPlaceholder = computed(() =>
  timeServiceType.value === 'http'
    ? '如 http://192.168.1.100:9001，留空不启用'
    : '如 192.168.1.100 或 ntp.example.com:123，留空不启用'
);

function validateAddress() {
  const addr = String(timeServiceUrl.value || '').trim();
  if (!addr) return null; // 空 = 不启用，任意类型均合法
  if (timeServiceType.value === 'http') {
    if (!/^https?:\/\//i.test(addr)) {
      return 'HTTP 类型地址必须以 http:// 或 https:// 开头';
    }
    return null;
  }
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(addr)) {
    return 'NTP/SNTP 地址为主机名或 IP（可带 :端口），不带协议前缀';
  }
  if (!/^(\[[0-9A-Fa-f:]+\]|[A-Za-z0-9._-]+)(:\d{1,5})?$/.test(addr)) {
    return 'NTP/SNTP 地址格式错误，形如 192.168.1.100 或 192.168.1.100:123';
  }
  return null;
}

async function testTimeConnection() {
  const addr = String(timeServiceUrl.value || '').trim();
  const err = validateAddress();
  if (err) {
    message.error(err);
    return;
  }
  if (!addr) {
    message.warning('请先填写时间服务地址');
    return;
  }
  testing.value = true;
  try {
    const r = await settingsApi.testTimeService({
      time_service_type: timeServiceType.value,
      time_service_url: addr,
      time_service_timeout: timeServiceTimeout.value,
    }, (Number(timeServiceTimeout.value || 3) + 10) * 1000);
    if (r && r.ok) {
      const off = Number(r.offset_seconds || 0);
      message.success(
        `连接成功：服务器时间 ${r.server_time || '-'}，`
        + `偏移 ${off >= 0 ? '+' : ''}${off.toFixed(3)} 秒，`
        + `延迟 ${r.latency_ms} ms`
      );
    } else {
      message.error(`连接失败：${(r && r.error) || '未知错误'}`);
    }
  } catch (e) {
    notifyError(e, '测试连接失败');
  } finally {
    testing.value = false;
  }
}

async function saveTimeSettings() {
  const url = String(timeServiceUrl.value || '').trim();
  const err = validateAddress();
  if (err) {
    message.error(err);
    return;
  }
  if (!timeServiceTimeout.value || timeServiceTimeout.value < 1) {
    message.error('调用超时必须为 1~60 的整数（秒）');
    return;
  }
  if (!timeServiceSyncInterval.value || timeServiceSyncInterval.value < 1) {
    message.error('同步间隔必须为 1~3600 的整数（秒）');
    return;
  }
  try {
    await runTimeSave(async () => {
      const s = await settingsApi.update({
        time_service_type: timeServiceType.value,
        time_service_url: url,
        time_service_timeout: timeServiceTimeout.value,
        time_service_sync_interval: timeServiceSyncInterval.value,
      });
      timeServiceType.value = s.time_service_type || 'http';
      timeServiceUrl.value = s.time_service_url || '';
      timeServiceTimeout.value = s.time_service_timeout;
      timeServiceSyncInterval.value = s.time_service_sync_interval;
      message.success(
        url
          ? '时间服务配置已保存，已按新配置立即同步'
          : '已保存：时间服务未启用，系统使用本机本地时间'
      );
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

onMounted(() => {
  settingsApi.get().then((s) => {
    timeServiceType.value = s.time_service_type || 'http';
    timeServiceUrl.value = s.time_service_url || '';
    timeServiceTimeout.value = s.time_service_timeout || 3;
    timeServiceSyncInterval.value = s.time_service_sync_interval || 60;
  }).catch(() => {});
});
</script>

<style scoped>
/* 设置行结构类已提升为全局组件类（styles/global.css），不再重复定义。
   历史：本文件曾用 --text-1 / --text-3（tokens.css 未登记），说明文字
   实际继承正文色与标题同色；成功态按钮的 #18a058 字面量绿也已移除，
   与全局约定一致（成功反馈由对勾图标 + 「完成」文案表达）。 */
</style>
