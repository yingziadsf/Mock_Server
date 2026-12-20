<template>
  <n-modal
    :show="show"
    preset="card"
    title="确认主机密钥"
    class="hostkey-modal"
    :style="{ width: modalWidth }"
    :mask-closable="false"
    :closable="false"
    :auto-focus="false"
  >
    <div class="hk-target">
      <SafetyCertificateOutlined class="hk-target-icon" aria-hidden="true" />
      <div class="hk-target-meta">
        <span class="hk-target-host">{{ info ? `${info.host}:${info.port}` : '' }}</span>
        <span class="hk-target-sub">首次连接该主机 · {{ info?.key_type || 'ssh' }}</span>
      </div>
    </div>

    <div class="hk-fingerprint">
      <span class="hk-fp-label">SHA256 指纹</span>
      <code class="hk-fp-value">{{ info?.fingerprint || '' }}</code>
    </div>

    <n-alert type="warning" :bordered="false" class="hk-warning">
      无法验证主机身份。请通过其他可信渠道（如控制台执行
      <code>ssh-keygen -lf /etc/ssh/ssh_host_*.pub</code>）核对上述指纹后再信任；
      信任后将记入服务端 known_hosts，之后指纹变更会直接拒绝连接。
    </n-alert>

    <template #footer>
      <div class="hk-footer">
        <n-button @click="onReject">取消连接</n-button>
        <n-button type="primary" @click="onTrust">信任并连接</n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup>
import { computed } from 'vue';
import { SafetyCertificateOutlined } from '@vicons/antd';
import { useViewport } from '@/composables/useViewport';

const props = defineProps({
  show: { type: Boolean, default: false },
  /* 后端 hostkey 帧：{ host, port, key_type, fingerprint } */
  info: { type: Object, default: null },
});
const emit = defineEmits(['update:show', 'confirm']);

const { viewportWidth } = useViewport();
const modalWidth = computed(() => `${Math.min(520, viewportWidth.value - 32)}px`);

function onTrust() {
  emit('confirm', true);
  emit('update:show', false);
}
function onReject() {
  emit('confirm', false);
  emit('update:show', false);
}
</script>

<style scoped>
.hk-target {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-bottom: var(--sp-4);
}
.hk-target-icon {
  width: 36px;
  height: 36px;
  flex: none;
  color: var(--brand-600);
}
.hk-target-meta {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.hk-target-host {
  font-family: var(--font-mono, monospace);
  font-size: 16px;
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-all;
}
.hk-target-sub {
  font-size: 12px;
  color: var(--text-tertiary);
}
.hk-fingerprint {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  padding: var(--sp-3);
  margin-bottom: var(--sp-3);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  background: var(--bg-page);
}
.hk-fp-label {
  font-size: 12px;
  color: var(--text-tertiary);
}
.hk-fp-value {
  font-family: var(--font-mono, monospace);
  font-size: 13px;
  color: var(--text-primary);
  word-break: break-all;
  user-select: all;
}
.hk-warning {
  margin-bottom: var(--sp-2);
}
.hk-warning code {
  font-family: var(--font-mono, monospace);
  font-size: 12px;
}
.hk-footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
}
</style>