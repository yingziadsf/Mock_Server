<template>
        <h4 class="adv-section-title">沙箱策略</h4>
        <div class="sandbox-grid">
          <!-- 允许导入模块：启用后可选三种导入模式 -->
          <div class="sandbox-card" :class="{ 'is-active': sandbox.allow_import }">
            <div class="sandbox-card-head" @click="toggleSandboxHead($event, 'allow_import')">
              <span class="sandbox-card-title">允许导入模块</span>
              <n-checkbox v-model:checked="sandbox.allow_import">启用</n-checkbox>
            </div>
            <div class="sandbox-card-body">
              <n-radio-group
                v-model:value="sandbox.import_mode"
                :disabled="!sandbox.allow_import"
                size="small"
              >
                <n-radio value="whitelist">
                  白名单
                  <n-tooltip trigger="hover" placement="top" :disabled="!sandbox.allow_import">
                    <template #trigger>
                      <QuestionCircleOutlined class="wh-question" />
                    </template>
                    <div class="wh-tip">
                      <div class="wh-tip__title">白名单模块（完整列表）</div>
                      <div v-for="cat in whitelistCategories" :key="cat.category" class="wh-tip__row">
                        <span class="wh-tip__cat">{{ cat.category }}</span>
                        <span class="wh-tip__mods">{{ cat.modules.join('、') }}</span>
                      </div>
                    </div>
                  </n-tooltip>
                </n-radio>
                <n-radio value="stdlib" :disabled="!canHighRisk">Python 标准库</n-radio>
                <n-radio value="custom" :disabled="!canHighRisk">自定义</n-radio>
              </n-radio-group>
              <p class="sandbox-card-hint">{{ importModeHint }}</p>
              <p v-if="!canHighRisk" class="sandbox-card-hint" style="color: var(--warning, #d97706)">
                {{ highRiskTip }}（非白名单导入属高危能力）
              </p>
              <template v-if="sandbox.allow_import && sandbox.import_mode === 'custom'">
                <!-- 搜索选择框：数据源为系统设置页维护的第三方包仓库；
                     多选标签自带叉号可取消选择，依赖缺失/未选中时给出提示。 -->
                <n-select
                  v-model:value="sandbox.custom_packages"
                  multiple
                  filterable
                  clearable
                  size="small"
                  :options="pkgOptions"
                  :filter="pkgSelectFilter"
                  :loading="!!pkgsLoading"
                  placeholder="搜索选择第三方包（在 系统设置 → 第三方包仓库 上传维护）"
                  @update:value="onPkgSelect"
                />
                <p class="sandbox-card-hint">
                  包列表来自「系统设置 → 第三方包仓库」；有必须依赖的包需同时选中其依赖包，
                  依赖未上传时请先到系统设置页面上传；可选依赖不强制。
                </p>
              </template>
            </div>
          </div>

          <!-- 允许文件系统操作：启用后必须配置操作目录 -->
          <div class="sandbox-card" :class="{ 'is-active': sandbox.allow_filesystem }">
            <div class="sandbox-card-head" @click="toggleSandboxHead($event, 'allow_filesystem')">
              <span class="sandbox-card-title">允许文件系统操作</span>
              <PermTip :allowed="canHighRisk" :text="highRiskTip">
                <n-checkbox v-model:checked="sandbox.allow_filesystem" :disabled="!canHighRisk">启用</n-checkbox>
              </PermTip>
            </div>
            <div class="sandbox-card-body">
              <div class="fs-dir">
                <span class="fs-dir__label">操作目录 <span class="req-mark">*</span></span>
                <n-input
                  v-model:value="sandbox.fs_allowed_dir"
                  :disabled="!sandbox.allow_filesystem"
                  :status="fsDirError ? 'error' : undefined"
                  placeholder="绝对路径，如 /opt/mock_files"
                  @blur="validateFsDir"
                  @update:value="() => { if (fsDirError) validateFsDir(); }"
                />
              </div>
              <p v-if="fsDirError" class="fs-dir__err">启用文件系统操作时，操作目录为必填项</p>
              <p class="sandbox-card-hint">
                脚本仅能读写该目录内的文件（open / os / shutil / pathlib），越界访问将被拒绝。
              </p>
            </div>
          </div>

          <!-- 允许网络请求 -->
          <div class="sandbox-card" :class="{ 'is-active': sandbox.allow_network }">
            <div class="sandbox-card-head" @click="toggleSandboxHead($event, 'allow_network')">
              <span class="sandbox-card-title">允许网络请求</span>
              <PermTip :allowed="canHighRisk" :text="highRiskTip">
                <n-checkbox v-model:checked="sandbox.allow_network" :disabled="!canHighRisk">启用</n-checkbox>
              </PermTip>
            </div>
            <div class="sandbox-card-body">
              <p class="sandbox-card-hint">开启后脚本可导入 urllib / socket / http 等网络模块发起请求。</p>
            </div>
          </div>

          <!-- 允许黑名单函数 -->
          <div class="sandbox-card" :class="{ 'is-active': sandbox.allow_blacklist_functions }">
            <div class="sandbox-card-head" @click="toggleSandboxHead($event, 'allow_blacklist_functions')">
              <span class="sandbox-card-title">允许黑名单函数</span>
              <PermTip :allowed="canHighRisk" :text="highRiskTip">
                <n-checkbox v-model:checked="sandbox.allow_blacklist_functions" :disabled="!canHighRisk">启用</n-checkbox>
              </PermTip>
            </div>
            <div class="sandbox-card-body">
              <p class="sandbox-card-hint">开启后 eval / exec / compile / globals / locals / input 可用，存在安全风险，仅测试环境建议开启。</p>
            </div>
          </div>

          <!-- 内存监控 -->
          <div class="sandbox-card" :class="{ 'is-active': sandbox.allow_memory_monitor }">
            <div class="sandbox-card-head" @click="toggleSandboxHead($event, 'allow_memory_monitor')">
              <span class="sandbox-card-title">内存监控（建议保持）</span>
              <n-checkbox v-model:checked="sandbox.allow_memory_monitor">启用</n-checkbox>
            </div>
            <div class="sandbox-card-body">
              <p class="sandbox-card-hint">tracemalloc 采样追踪脚本内存峰值，超过 100MB 强制终止，防止 OOM。</p>
            </div>
          </div>

          <!-- 线程隔离 -->
          <div class="sandbox-card" :class="{ 'is-active': sandbox.allow_thread_isolation }">
            <div class="sandbox-card-head" @click="toggleSandboxHead($event, 'allow_thread_isolation')">
              <span class="sandbox-card-title">线程隔离（建议保持）</span>
              <n-checkbox v-model:checked="sandbox.allow_thread_isolation">启用</n-checkbox>
            </div>
            <div class="sandbox-card-body">
              <p class="sandbox-card-hint">脚本在独立守护线程中执行，超时后强制中断，避免阻塞主线程。</p>
            </div>
          </div>

          <!-- 执行超时 -->
          <div class="sandbox-card sandbox-card--always">
            <div class="sandbox-card-head">
              <span class="sandbox-card-title">执行超时</span>
            </div>
            <div class="sandbox-card-body">
              <span class="num-field">
                超时
                <n-input-number v-model:value="form.script_timeout" :min="1" :max="60" style="width: 110px" />
                <span class="num-unit">秒（1~60）</span>
              </span>
            </div>
          </div>
        </div>

</template>

<script setup>
/* S24: 沙箱策略卡片区（从 RuleEdit.vue 抽出，经 inject 共享状态）。 */
import { inject } from 'vue';
import {
  NCheckbox, NInput, NInputNumber, NRadio, NRadioGroup, NSelect, NSwitch, NTag, NTooltip,
} from 'naive-ui';
import { QuestionCircleOutlined } from '@vicons/antd';

const {
  sandbox, form, toggleSandboxHead, importModeHint,
  whitelistCategories, canHighRisk, highRiskTip, HIGH_RISK_KEYS,
  fsDirError, validateFsDir,
  packages, pkgsLoading, pkgOptions, pkgSelectFilter, onPkgSelect,
} = inject('ruleForm');
</script>

<style scoped>
/* 注意：本组件样式不使用 scoped 之外的全局类名；
   adv-section-title / num-field / num-unit 与 ChaosConfigCard 共用，各自复制一份。 */
.adv-section-title {
  margin: 0 0 var(--sp-3);
}

/* ── 沙箱策略卡片：视觉规范与混沌卡片一致（未启用置灰 / 启用高亮）。
   抽屉宽度为 2/3 屏，卡片网格自适应多列（窄屏单列）。 ── */
.sandbox-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: var(--sp-3);
}
@media (max-width: 767px) {
  .sandbox-grid {
    grid-template-columns: 1fr;
  }
}

.sandbox-card {
  background: var(--bg-container);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  transition:
    border-color var(--dur-fast) var(--ease-out),
    background-color var(--dur-fast) var(--ease-out),
    box-shadow var(--dur-fast) var(--ease-out);
}

.sandbox-card.is-active {
  background: var(--bg-hover);
  border-color: var(--brand-500);
  box-shadow: var(--shadow-sm);
}

.sandbox-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-3) var(--sp-4);
  border-bottom: 1px solid var(--border-split);
  cursor: pointer;
  user-select: none;
}

.sandbox-card-head .n-checkbox {
  cursor: pointer;
}

.sandbox-card-title {
  font-size: var(--fs-base);
  font-weight: 600;
  color: var(--text-secondary);
  transition: color var(--dur-fast) var(--ease-out);
}

.sandbox-card.is-active .sandbox-card-title {
  color: var(--brand-700);
}

.sandbox-card-body {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--sp-2);
  padding: var(--sp-3) var(--sp-4) var(--sp-4);
  transition: opacity var(--dur-fast) var(--ease-out);
}

/* 未激活：子选项置灰（控件本身已因 :disabled 失去可操作性） */
.sandbox-card:not(.is-active):not(.sandbox-card--always) .sandbox-card-body {
  opacity: 0.55;
}

.sandbox-card-hint {
  margin: 0;
  font-size: var(--fs-xs);
  line-height: 1.6;
  color: var(--text-tertiary);
}

/* 导入模式问号：radio label 内联；裸 @vicons 图标必须显式约束
   svg 宽高，否则默认 300×150 塌缩/溢出（项目已知坑） */
.wh-question {
  margin-left: 2px;
  width: 14px;
  height: 14px;
  font-size: 14px;
  color: var(--brand-500);
  vertical-align: -2px;
  cursor: help;
  overflow: hidden;
}
.wh-question svg {
  width: 14px;
  height: 14px;
}

/* 白名单 tooltip 分类展示（naive tooltip 内容随本组件 data-v 渲染） */
.wh-tip {
  max-width: 320px;
}
.wh-tip__title {
  margin-bottom: 6px;
  font-weight: 600;
}
.wh-tip__row {
  display: flex;
  gap: 8px;
  padding: 2px 0;
  font-size: 12px;
  line-height: 1.6;
}
.wh-tip__cat {
  flex: none;
  width: 96px;
  opacity: 0.75;
}
.wh-tip__mods {
  font-family: var(--font-mono);
  word-break: break-all;
}

/* 自定义包标签列表 */
.pkg-tags {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-2);
  max-width: 100%;
}

/* 文件系统操作目录：必填样式 */
.fs-dir {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
}
.fs-dir__label {
  font-size: var(--fs-xs);
  color: var(--text-secondary);
}
.req-mark {
  color: var(--error-text, #d03050);
}
.fs-dir__err {
  margin: 0;
  font-size: var(--fs-xs);
  color: var(--error-text, #d03050);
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


@media (prefers-reduced-motion: reduce) {
  .sandbox-card {
    transition: none;
  }
}

</style>
