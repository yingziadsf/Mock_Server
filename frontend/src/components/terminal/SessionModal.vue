<template>
  <n-modal
    :show="show"
    preset="card"
    size="small"
    :title="editing ? '编辑会话' : '新建会话'"
    class="term-session-modal"
    :bordered="false"
    :segmented="{ content: true, footer: true }"
    @update:show="(v) => emit('update:show', v)"
  >
    <n-form ref="formRef" :model="form" :rules="rules" size="small"
            label-placement="top" require-mark-placement="right-hanging">
      <div class="term-form-grid">
        <n-form-item label="会话名称" path="name">
          <n-input v-model:value="form.name" placeholder="如：生产 web-01" maxlength="100" />
        </n-form-item>
        <n-form-item label="分组" path="group_name">
          <n-input v-model:value="form.group_name" placeholder="可留空" maxlength="100" />
        </n-form-item>
        <n-form-item label="主机地址" path="host">
          <n-input v-model:value="form.host" placeholder="主机名或 IP" maxlength="255" />
        </n-form-item>
        <n-form-item label="端口" path="port">
          <n-input-number v-model:value="form.port" :min="1" :max="65535" :show-button="false" class="term-port-input" />
        </n-form-item>
        <n-form-item label="用户名" path="username">
          <n-input v-model:value="form.username" placeholder="SSH 登录用户名" maxlength="100" />
        </n-form-item>
        <n-form-item label="认证方式" path="auth_type">
          <n-radio-group v-model:value="form.auth_type" size="small">
            <n-radio-button value="password">密码</n-radio-button>
            <n-radio-button value="key">私钥</n-radio-button>
          </n-radio-group>
        </n-form-item>
      </div>

      <n-form-item v-if="form.auth_type === 'password'" :label="editing ? '密码（留空保持原密码）' : '密码'" path="secret">
        <n-input
          v-model:value="form.secret"
          type="password"
          show-password-on="click"
          :placeholder="editing ? '不修改请留空' : 'SSH 登录密码'"
        />
      </n-form-item>
      <template v-else>
        <n-form-item :label="editing ? '私钥（留空保持原私钥）' : '私钥（PEM 全文）'" path="secret">
          <n-input
            v-model:value="form.secret"
            type="textarea"
            :rows="3"
            :placeholder="editing ? '不修改请留空' : '-----BEGIN RSA PRIVATE KEY-----\n…\n-----END RSA PRIVATE KEY-----'"
            class="term-key-input"
          />
        </n-form-item>
        <n-form-item label="私钥口令（无口令留空）" path="passphrase">
          <n-input
            v-model:value="form.passphrase"
            type="password"
            show-password-on="click"
            :placeholder="editing && editing.has_passphrase ? '不修改请留空' : '私钥未加密则留空'"
          />
        </n-form-item>
      </template>

      <n-form-item label="备注" path="note">
        <n-input v-model:value="form.note" type="textarea" :rows="1" maxlength="500" placeholder="用途说明（可留空）" />
      </n-form-item>

      <p class="term-form-tip">
        <LockOutlined class="term-form-tip__icon" />
        凭据经 AES-GCM 加密保存在服务端，接口不回传明文；会话默认仅自己可见，可在列表「分享」给其他用户。
      </p>
    </n-form>

    <template #footer>
      <div class="term-modal-footer">
        <n-button size="small" quaternary @click="emit('update:show', false)">取消</n-button>
        <n-button size="small" type="primary" :loading="saving" @click="submit">
          {{ editing ? '保存修改' : '创建会话' }}
        </n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup>
import { reactive, ref, watch } from 'vue';
import { LockOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { useTerminalStore } from '@/store/terminal';

const props = defineProps({
  show: { type: Boolean, default: false },
  /* 编辑对象（会话行）；null = 新建；duplicate=true 时以副本新建 */
  editing: { type: Object, default: null },
  duplicate: { type: Boolean, default: false },
});
const emit = defineEmits(['update:show', 'saved']);

const store = useTerminalStore();
const formRef = ref(null);
const saving = ref(false);

const blank = () => ({
  name: '', group_name: '', host: '', port: 22,
  username: '', auth_type: 'password', secret: '', passphrase: '', note: '',
});
const form = reactive(blank());

const isEdit = () => props.editing && !props.duplicate;

const rules = {
  name: { required: true, message: '请填写会话名称', trigger: ['blur', 'input'] },
  host: { required: true, message: '请填写主机地址', trigger: ['blur', 'input'] },
  username: { required: true, message: '请填写用户名', trigger: ['blur', 'input'] },
  port: { type: 'number', required: true, message: '请填写端口', trigger: ['blur', 'change'] },
  secret: {
    validator(rule, value) {
      if (isEdit() && !value) return true; // 编辑留空 = 保持原凭据
      if (!value) return new Error(props.editing?.auth_type === 'key' || form.auth_type === 'key' ? '请粘贴私钥全文' : '请填写密码');
      if (form.auth_type === 'key' && !value.includes('PRIVATE KEY')) {
        return new Error('私钥需为 PEM 格式（-----BEGIN … PRIVATE KEY-----）');
      }
      return true;
    },
    trigger: ['blur', 'input'],
  },
};

watch(() => props.show, (open) => {
  if (!open) return;
  Object.assign(form, blank());
  if (props.editing) {
    const s = props.editing;
    Object.assign(form, {
      name: props.duplicate ? `${s.name} 副本` : s.name,
      group_name: s.group_name || '',
      host: s.host,
      port: s.port,
      username: s.username,
      auth_type: s.auth_type,
      secret: '',
      passphrase: '',
      note: s.note || '',
    });
  }
  formRef.value?.restoreValidation();
});

async function submit() {
  try {
    await formRef.value?.validate();
  } catch {
    return;
  }
  saving.value = true;
  try {
    const payload = {
      name: form.name.trim(),
      group_name: form.group_name.trim(),
      host: form.host.trim(),
      port: form.port,
      username: form.username.trim(),
      auth_type: form.auth_type,
      note: form.note.trim(),
    };
    if (form.secret) payload.secret = form.secret;
    if (form.auth_type === 'key') payload.passphrase = form.passphrase || '';
    let saved;
    if (isEdit()) {
      saved = await store.updateSession(props.editing.id, payload);
      message.success('会话已保存');
    } else {
      if (!payload.secret) {
        message.warning('请填写密码或私钥');
        saving.value = false;
        return;
      }
      saved = await store.createSession(payload);
      message.success('会话已创建');
    }
    emit('update:show', false);
    emit('saved', saved);
  } catch (e) {
    // 403/422 等由 request 拦截器统一 toast；此处兜底网络异常
    if (e && !e.__notified) message.error(e?.message || '保存失败');
  } finally {
    saving.value = false;
  }
}
</script>

<!-- 非 scoped：n-modal 传送到 body，卡片根节点不带本组件 data-v 属性，
     scoped 选择器匹配不到（宽度/内边距会失效）。这里用唯一类名
     .term-session-modal 作全局约束，内部元素选择器随之生效。 -->
<style>
/* 紧凑弹窗：480px 宽 + small 控件 + 收紧卡片内边距 / 表单反馈区，
   整高一屏内放得下，不再需要滚动 */
.term-session-modal {
  width: 480px;
  max-width: var(--overlay-max-width);
}
.term-session-modal .n-card-header {
  padding: 12px 16px 8px;
}
.term-session-modal .n-card-header__main {
  font-size: var(--fs-md);
}
.term-session-modal .n-card-content {
  padding: 10px 16px 6px;
}
.term-session-modal .n-card__footer {
  padding: 10px 16px;
}
.term-session-modal .n-form-item-label {
  font-size: var(--fs-xs);
  padding: 0 0 2px;
}
.term-session-modal .n-form-item-feedback-wrapper {
  min-height: 16px;
  padding: 0;
}
.term-session-modal .term-form-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  column-gap: var(--sp-3);
}
.term-session-modal .term-port-input {
  width: 100%;
}
.term-session-modal .term-key-input textarea {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
}
.term-session-modal .term-form-tip {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  line-height: 1.5;
}
.term-session-modal .term-form-tip__icon {
  width: 12px;
  height: 12px;
  flex: 0 0 auto;
  color: var(--success-text);
}
.term-session-modal .term-modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
}
@media (max-width: 767px) {
  .term-session-modal .term-form-grid {
    grid-template-columns: 1fr;
  }
}
</style>