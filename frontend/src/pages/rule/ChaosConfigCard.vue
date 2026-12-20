<template>
        <h4 class="adv-section-title">混沌配置（故障注入）</h4>
        <div class="chaos-grid--drawer">
          <!-- 延迟注入 -->
          <div class="chaos-card" :class="{ 'is-active': chaos.delay.enabled }">
            <div class="chaos-card-head" @click="toggleChaosHead($event, chaos.delay)">
              <span class="chaos-card-title">延迟注入</span>
              <n-checkbox v-model:checked="chaos.delay.enabled">启用</n-checkbox>
            </div>
            <div class="chaos-card-body">
              <n-radio-group v-model:value="chaos.delay.delay_type" :disabled="!chaos.delay.enabled">
                <n-radio value="fixed">固定延迟</n-radio>
                <n-radio value="random">随机延迟</n-radio>
                <n-radio value="percent">百分比延迟</n-radio>
              </n-radio-group>
              <n-space wrap align="center">
                <template v-if="chaos.delay.delay_type === 'fixed'">
                  <span class="num-field">
                    延迟
                    <n-input-number v-model:value="chaos.delay.delay_ms" :min="0" :disabled="!chaos.delay.enabled" style="width: 130px" />
                    <span class="num-unit">ms</span>
                  </span>
                </template>
                <template v-else-if="chaos.delay.delay_type === 'random'">
                  <span class="num-field">
                    <n-input-number v-model:value="chaos.delay.min_ms" :min="0" :disabled="!chaos.delay.enabled" style="width: 120px" />
                    <span class="num-unit">ms</span>
                  </span>
                  <span>~</span>
                  <span class="num-field">
                    <n-input-number v-model:value="chaos.delay.max_ms" :min="0" :disabled="!chaos.delay.enabled" style="width: 120px" />
                    <span class="num-unit">ms</span>
                  </span>
                </template>
                <template v-else>
                  <span class="num-field">
                    概率
                    <n-input-number v-model:value="chaos.delay.percent" :min="0" :max="100" :disabled="!chaos.delay.enabled" style="width: 110px" />
                    <span class="num-unit">%</span>
                  </span>
                  <span class="num-field">
                    延迟
                    <n-input-number v-model:value="chaos.delay.delay_ms" :min="0" :disabled="!chaos.delay.enabled" style="width: 130px" />
                    <span class="num-unit">ms</span>
                  </span>
                </template>
              </n-space>
            </div>
          </div>

          <!-- 超时注入 -->
          <div class="chaos-card" :class="{ 'is-active': chaos.timeout.enabled }">
            <div class="chaos-card-head" @click="toggleChaosHead($event, chaos.timeout)">
              <span class="chaos-card-title">超时注入</span>
              <n-checkbox v-model:checked="chaos.timeout.enabled">启用</n-checkbox>
            </div>
            <div class="chaos-card-body">
              <n-radio-group v-model:value="chaos.timeout.timeout_type" :disabled="!chaos.timeout.enabled">
                <n-radio value="connect">连接超时</n-radio>
                <n-radio value="read">读取超时</n-radio>
                <n-radio value="write">写入超时</n-radio>
              </n-radio-group>
              <span class="num-field">
                超时时间
                <n-input-number v-model:value="chaos.timeout.timeout_ms" :min="0" :disabled="!chaos.timeout.enabled" style="width: 140px" />
                <span class="num-unit">ms</span>
              </span>
            </div>
          </div>

          <!-- 错误响应注入 -->
          <div class="chaos-card" :class="{ 'is-active': chaos.error.enabled }">
            <div class="chaos-card-head" @click="toggleChaosHead($event, chaos.error)">
              <span class="chaos-card-title">错误响应注入</span>
              <n-checkbox v-model:checked="chaos.error.enabled">启用</n-checkbox>
            </div>
            <div class="chaos-card-body">
              <n-radio-group v-model:value="chaos.error.error_type" :disabled="!chaos.error.enabled">
                <n-radio value="server_error">HTTP 5xx</n-radio>
                <n-radio value="custom">自定义错误码</n-radio>
              </n-radio-group>
              <n-space wrap align="center">
                <span class="num-field">
                  状态码
                  <n-input-number v-model:value="chaos.error.status_code" :min="100" :max="599" :disabled="!chaos.error.enabled" style="width: 110px" />
                </span>
                <span class="num-field">
                  响应体
                  <n-input v-model:value="chaos.error.body" placeholder="可选" :disabled="!chaos.error.enabled" style="width: 240px" />
                </span>
              </n-space>
            </div>
          </div>

          <!-- 连接断开 / 重置：无子选项，仅启用开关 -->
          <div class="chaos-card" :class="{ 'is-active': chaos.disconnect.enabled }">
            <div class="chaos-card-head" @click="toggleChaosHead($event, chaos.disconnect)">
              <span class="chaos-card-title">连接断开 / 重置</span>
              <n-checkbox v-model:checked="chaos.disconnect.enabled">启用</n-checkbox>
            </div>
            <div class="chaos-card-body">
              <p class="chaos-card-hint">勾选后，匹配请求的连接将被立即断开，模拟服务端连接重置。</p>
            </div>
          </div>
        </div>

</template>

<script setup>
/* S24: 混沌配置卡片区（从 RuleEdit.vue 抽出，经 inject 共享状态）。 */
import { inject } from 'vue';
import { NCheckbox, NInput, NInputNumber, NRadio, NRadioGroup, NSelect } from 'naive-ui';

const { chaos, toggleChaosHead } = inject('ruleForm');
</script>

<style scoped>
/* adv-section-title / num-field / num-unit 与 SandboxPolicyCard 共用，各自复制一份。 */
.adv-section-title {
  margin: 0 0 var(--sp-3);
}


/* 数字输入 + 单位后缀：naive 的 n-input-number 无 addon-after，
   用 flex 内联组合等价表达（视觉为单位文本紧贴输入框右侧） */
.num-field {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  white-space: nowrap;
}
.num-unit {
  color: var(--text-secondary);
  font-size: var(--fs-sm);
}


/* ─────────────── 混沌配置：卡片式分组 ───────────────
   每张卡片封装一个「启用」多选框及其子选项，状态由 is-active 驱动：
   · 未勾选：白底 + 灰边框 + 弱化标题，子选项整体降不透明度置灰；
   · 勾选后：主题色边框（--brand-500）+ 微深背景（--bg-hover，与品牌同色相），
     子选项恢复不透明度且其 :disabled 绑定同步放开。
   卡片现居高级设置抽屉内（固定 480px 宽），恒为单列。 */
.chaos-grid--drawer {
  display: grid;
  grid-template-columns: 1fr;
  gap: var(--sp-4);
}

.chaos-card {
  background: var(--bg-container);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  transition:
    border-color var(--dur-fast) var(--ease-out),
    background-color var(--dur-fast) var(--ease-out),
    box-shadow var(--dur-fast) var(--ease-out);
}

.chaos-card.is-active {
  background: var(--bg-hover);
  border-color: var(--brand-500);
  box-shadow: var(--shadow-sm);
}

.chaos-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border-bottom: 1px solid var(--border-split);
  cursor: pointer;
  user-select: none;
}

.chaos-card-title {
  font-size: var(--fs-base);
  font-weight: 600;
  color: var(--text-secondary);
  transition: color var(--dur-fast) var(--ease-out);
}

.chaos-card.is-active .chaos-card-title {
  color: var(--brand-700);
}

.chaos-card-body {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--sp-2);
  padding: var(--sp-3) var(--sp-4) var(--sp-4);
  transition: opacity var(--dur-fast) var(--ease-out);
}

/* 未激活：子选项置灰（控件本身已因 :disabled 失去可操作性） */
.chaos-card:not(.is-active) .chaos-card-body {
  opacity: 0.55;
}

/* 连接断开卡片无子选项，仅保留一句说明 */
.chaos-card-hint {
  margin: 0;
  font-size: var(--fs-sm);
  color: var(--text-tertiary);
}


@media (prefers-reduced-motion: reduce) {
  .chaos-card,
  .chaos-card-title,
  .chaos-card-body {
    transition: none;
  }
}

</style>
