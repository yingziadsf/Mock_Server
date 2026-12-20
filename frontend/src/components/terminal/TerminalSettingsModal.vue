<template>
  <n-modal
    :show="show"
    preset="card"
    size="small"
    title="终端设置"
    class="term-settings-modal"
    :bordered="false"
    :segmented="{ content: true, footer: true }"
    @update:show="(v) => emit('update:show', v)"
  >
    <div class="term-settings-body">
      <!-- 键盘与鼠标 -->
      <section class="term-settings-section">
        <h4 class="term-settings-section__title">键盘与鼠标</h4>
        <n-radio-group v-model:value="draft.copyPasteMode" size="small" class="term-settings-mode">
          <n-radio value="mouse">
            鼠标模式
            <span class="term-settings-mode__desc">选中即复制 · Ctrl+V / 右键粘贴 · Ctrl+C 复制/中断</span>
          </n-radio>
          <n-radio value="keyboard">
            键盘模式
            <span class="term-settings-mode__desc">Ctrl+C 复制选中（无选中发送中断信号）· Ctrl+V 粘贴</span>
          </n-radio>
        </n-radio-group>
      </section>

      <!-- 连接 -->
      <section class="term-settings-section">
        <h4 class="term-settings-section__title">连接</h4>
        <div class="term-settings-row">
          <span class="term-settings-row__label">保持会话连接</span>
          <n-switch v-model:value="draft.keepAlive" size="small" />
        </div>
        <div class="term-settings-row" :class="{ 'is-disabled': !draft.keepAlive }">
          <span class="term-settings-row__label">心跳间隔（秒）</span>
          <n-input-number
            v-model:value="draft.keepAliveInterval"
            size="small"
            :min="5"
            :max="300"
            :step="5"
            :disabled="!draft.keepAlive"
            class="term-settings-num"
          />
        </div>
        <p class="term-settings-tip">
          开启后按间隔向主机发送 SSH 协议层心跳，防止主机 / 防火墙因长时间无操作断开连接；
          心跳不产生屏幕输出，也不影响正在运行的程序。对已打开的终端保存后立即生效。
        </p>
      </section>

      <!-- 终端 -->
      <section class="term-settings-section">
        <h4 class="term-settings-section__title">终端</h4>
        <div class="term-settings-row">
          <span class="term-settings-row__label">回滚保留行数</span>
          <n-input-number
            v-model:value="draft.scrollback"
            size="small"
            :min="0"
            :max="100000"
            :step="500"
            class="term-settings-num"
          />
        </div>
        <div class="term-settings-row">
          <span class="term-settings-row__label">光标样式</span>
          <n-select
            v-model:value="draft.cursorStyle"
            size="small"
            :options="CURSOR_STYLES"
            class="term-settings-select"
          />
        </div>
        <div class="term-settings-row">
          <span class="term-settings-row__label">光标闪烁</span>
          <n-switch v-model:value="draft.cursorBlink" size="small" />
        </div>
        <p class="term-settings-tip">回滚行数越大可向上翻看的输出越多，占用内存也越多；0 = 不保留历史输出。</p>
      </section>

      <!-- 外观 -->
      <section class="term-settings-section">
        <h4 class="term-settings-section__title">外观</h4>
        <div class="term-settings-row">
          <span class="term-settings-row__label">字体</span>
          <n-select
            v-model:value="draft.fontFamily"
            size="small"
            :options="FONT_OPTIONS"
            class="term-settings-select"
          />
        </div>
        <div class="term-settings-row">
          <span class="term-settings-row__label">字号（px）</span>
          <n-input-number
            v-model:value="draft.fontSize"
            size="small"
            :min="10"
            :max="24"
            class="term-settings-num"
          />
        </div>
      </section>
    </div>

    <template #footer>
      <div class="term-settings-footer">
        <n-button size="small" quaternary @click="resetDefaults">恢复默认</n-button>
        <span class="term-settings-footer__grow"></span>
        <n-button size="small" quaternary @click="emit('update:show', false)">取消</n-button>
        <n-button size="small" type="primary" @click="save">保存设置</n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup>
import { reactive, watch } from 'vue';
import { message } from '@/utils/naive-discrete';
import { useTerminalStore, TERMINAL_DEFAULT_SETTINGS, TERMINAL_FONTS } from '@/store/terminal';

const props = defineProps({
  show: { type: Boolean, default: false },
});
const emit = defineEmits(['update:show']);

const store = useTerminalStore();
const FONT_OPTIONS = TERMINAL_FONTS.map((f) => ({ value: f.value, label: f.label }));
const CURSOR_STYLES = [
  { value: 'bar', label: '竖线' },
  { value: 'block', label: '方块' },
  { value: 'underline', label: '下划线' },
];

/* 草稿态：打开时从 store 拷贝，保存才写入（取消 = 放弃改动） */
const draft = reactive({ ...TERMINAL_DEFAULT_SETTINGS, fontSize: 14 });

watch(() => props.show, (open) => {
  if (!open) return;
  Object.assign(draft, store.settings, { fontSize: store.fontSize });
});

function save() {
  const { fontSize, ...rest } = draft;
  store.updateSettings(rest);
  store.fontSize = fontSize;
  message.success('终端设置已保存');
  emit('update:show', false);
}

function resetDefaults() {
  Object.assign(draft, TERMINAL_DEFAULT_SETTINGS, { fontSize: 14 });
}
</script>

<!-- 非 scoped：n-modal 传送到 body，卡片根节点不带本组件 data-v 属性，
     用唯一类名 .term-settings-modal 作全局约束（同 SessionModal 约定） -->
<style>
.term-settings-modal {
  width: 520px;
  max-width: var(--overlay-max-width);
}
.term-settings-modal .n-card-header {
  padding: 12px 16px 8px;
}
.term-settings-modal .n-card-header__main {
  font-size: var(--fs-md);
}
.term-settings-modal .n-card-content {
  padding: 10px 16px 6px;
}
.term-settings-modal .n-card__footer {
  padding: 10px 16px;
}
.term-settings-body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  max-height: min(62vh, 560px);
  overflow-y: auto;
}
.term-settings-section__title {
  margin: 0 0 var(--sp-1);
  font-size: var(--fs-xs);
  font-weight: 600;
  color: var(--text-tertiary);
  letter-spacing: 0.04em;
}
.term-settings-mode {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}
.term-settings-mode .n-radio {
  align-items: flex-start;
}
.term-settings-mode__desc {
  display: block;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  line-height: 1.5;
}
.term-settings-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: 3px 0;
}
.term-settings-row.is-disabled .term-settings-row__label {
  color: var(--text-disabled);
}
.term-settings-row__label {
  font-size: var(--fs-sm);
  color: var(--text-primary);
}
.term-settings-num {
  width: 130px;
}
.term-settings-select {
  width: 160px;
}
.term-settings-tip {
  margin: var(--sp-1) 0 0;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  line-height: 1.6;
}
.term-settings-footer {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.term-settings-footer__grow {
  flex: 1;
}
@media (max-width: 767px) {
  .term-settings-num {
    width: 110px;
  }
  .term-settings-select {
    width: 130px;
  }
}
</style>