<template>
  <n-card class="page-card" :bordered="false" title="Web 终端">
    <div class="setting-stack">
      <div class="setting-row">
        <div class="setting-row__label">启用 Web 终端</div>
        <n-switch v-model:value="terminalEnabled" :disabled="saveState === 'loading'" />
        <div class="setting-row__desc">
          关闭后终端菜单立即隐藏，所有用户无法建立新的终端连接（已建立的连接不受影响）；
          会话管理接口同步停用。开启时拥有「使用 Web 终端」权限的用户才能看到终端菜单
        </div>
      </div>
      <div class="setting-row">
        <div class="setting-row__label">单用户并发会话上限</div>
        <n-input-number
          v-model:value="maxSessions"
          :min="1"
          :max="20"
          :disabled="saveState === 'loading'"
          class="setting-control setting-control--sm"
        >
          <template #suffix>个</template>
        </n-input-number>
        <div class="setting-row__desc">
          同一用户同时保持的 SSH 连接数上限；范围 1 ~ 20（全系统硬上限 20）。保存后立即生效
        </div>
      </div>
      <div class="setting-row">
        <div class="setting-row__label">空闲断开时间</div>
        <n-input-number
          v-model:value="idleMinutes"
          :min="1"
          :max="480"
          :disabled="saveState === 'loading'"
          class="setting-control setting-control--sm"
        >
          <template #suffix>分钟</template>
        </n-input-number>
        <div class="setting-row__desc">
          终端无任何输入超过该时长后自动断开（看门狗周期 15 秒，实际断开可能略晚）；
          范围 1 ~ 480。保存后对新建连接生效
        </div>
      </div>
      <div class="setting-row">
        <div class="setting-row__label">启用文件预览</div>
        <n-switch v-model:value="filePreviewEnabled" :disabled="saveState === 'loading'" />
        <div class="setting-row__desc">
          开启后终端里 Ctrl+点击文件名可在弹窗中查看/编辑远程文件（含大文件查看、
          下载、字符集切换）；关闭后终端不再探测文件链接，文件查看/编辑接口一律拒绝
        </div>
      </div>
      <div class="setting-row">
        <div class="setting-row__label">shell 通道兜底（切用户 / 容器）</div>
        <n-switch v-model:value="shellFetchEnabled" :disabled="saveState === 'loading'" />
        <div class="setting-row__desc">
          开启后，SFTP 打不开的文件（su/sudo 提权后的文件、docker exec 进入容器后的
          文件、SFTP 子系统故障）会经当前 shell 只读读取，单次上限 2 MB；命令与结果
          均记入终端审计。关闭后仅保留 SFTP 路径（此类文件将无法打开）
        </div>
      </div>
      <div class="proxy-section-title">TCP 代理（SSH / 数据库直连）</div>
      <div class="setting-row">
        <div class="setting-row__label">启用 TCP 代理</div>
        <n-switch v-model:value="proxyEnabled" :disabled="saveState === 'loading'" />
        <div class="setting-row__desc">
          开启后本端口同时提供 HTTP CONNECT / SOCKS5 代理（与 Web 服务共用同一端口），
          供 DataGrip、VS Code 等外部工具建立 SSH / 数据库 TCP 连接；
          认证使用系统登录用户名/密码（需「使用 Web 终端」权限）。保存后立即生效
        </div>
      </div>
      <div class="setting-row">
        <div class="setting-row__label">允许的目标</div>
        <n-input
          v-model:value="proxyTargets"
          type="textarea"
          :rows="3"
          :disabled="saveState === 'loading'"
          class="setting-control"
          placeholder="10.0.0.0/8:22,3306&#10;db.example.com:5432&#10;*.corp.local:*"
        />
        <div class="setting-row__desc">
          每行一条，留空 = 不限制。格式 host[:port]：host 支持精确主机名/IP、
          *.example.com（子域）、CIDR（如 10.0.0.0/8）、*；port 支持 22、22,3306、
          3000-4000、*，省略 = 任意端口。使用方式：代理地址填 http://服务器IP:端口
          （与 Web 服务同端口），账号填系统用户名/密码。VS Code Remote-SSH 在 ssh
          config 配置 ProxyCommand connect.exe -H 服务器IP:端口 -P 用户名:密码 %h %p；
          DataGrip 在 Settings → HTTP Proxy 选手动代理填服务器与端口并勾选认证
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
import { ref, onMounted } from 'vue';
import { SaveOutlined, CheckOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { settingsApi } from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';
import { useFeaturesStore } from '@/store/features';

const features = useFeaturesStore();
const terminalEnabled = ref(true);
const maxSessions = ref(5);
const idleMinutes = ref(30);
const filePreviewEnabled = ref(true);
const shellFetchEnabled = ref(true);
const proxyEnabled = ref(false);
const proxyTargets = ref('');
const { state: saveState, run: runSave } = useSaveButton();

function validateTargets() {
  const lines = proxyTargets.value.split('\n').map((s) => s.trim()).filter(Boolean);
  if (lines.length > 50) return '允许的目标超过 50 行上限';
  for (const line of lines) {
    if (line.length > 200) return `条目过长（超过 200 字符）：${line.slice(0, 30)}…`;
    if (/\s/.test(line)) return `条目不能包含空格：${line}`;
  }
  return '';
}

async function save() {
  if (!maxSessions.value || maxSessions.value < 1 || maxSessions.value > 20) {
    message.error('并发会话上限必须为 1~20 的整数');
    return;
  }
  if (!idleMinutes.value || idleMinutes.value < 1 || idleMinutes.value > 480) {
    message.error('空闲断开时间必须为 1~480 的整数');
    return;
  }
  const targetErr = validateTargets();
  if (targetErr) {
    message.error(targetErr);
    return;
  }
  const targets = proxyTargets.value.split('\n').map((s) => s.trim()).filter(Boolean);
  try {
    await runSave(async () => {
      const s = await settingsApi.update({
        terminal_enabled: terminalEnabled.value,
        terminal_max_sessions: maxSessions.value,
        terminal_idle_minutes: idleMinutes.value,
        terminal_file_preview_enabled: filePreviewEnabled.value,
        terminal_shell_fetch_enabled: shellFetchEnabled.value,
        proxy_enabled: proxyEnabled.value,
        proxy_allowed_targets: targets,
      });
      // 用后端钳制后的结果回显
      terminalEnabled.value = s.terminal_enabled;
      maxSessions.value = s.terminal_max_sessions;
      idleMinutes.value = s.terminal_idle_minutes;
      filePreviewEnabled.value = s.terminal_file_preview_enabled ?? true;
      shellFetchEnabled.value = s.terminal_shell_fetch_enabled ?? true;
      proxyEnabled.value = s.proxy_enabled ?? false;
      proxyTargets.value = (s.proxy_allowed_targets || []).join('\n');
      // 开关状态即时同步到菜单 / 路由守卫（无需刷新页面）
      features.applySettings(s);
      message.success('Web 终端设置已保存');
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

onMounted(() => {
  settingsApi.get().then((s) => {
    terminalEnabled.value = s.terminal_enabled ?? true;
    maxSessions.value = s.terminal_max_sessions || 5;
    idleMinutes.value = s.terminal_idle_minutes || 30;
    filePreviewEnabled.value = s.terminal_file_preview_enabled ?? true;
    shellFetchEnabled.value = s.terminal_shell_fetch_enabled ?? true;
    proxyEnabled.value = s.proxy_enabled ?? false;
    proxyTargets.value = (s.proxy_allowed_targets || []).join('\n');
  }).catch(() => {});
});
</script>

<style scoped>
.proxy-section-title {
  margin: 10px 0 2px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-color-2, #666);
}
</style>