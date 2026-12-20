<template>
  <div class="page-view" :data-readonly="readOnly ? '1' : undefined">
    <n-card class="page-card" :bordered="false">
      <!-- 页头：返回 + 标题块 + 全局操作（启用 / 测试 / 保存）。
           方案 C：操作收进顶栏，与保存形成「脚本 → 测试 → 保存」闭环。
           第三十七批（手机档）：返回按钮图标化（文字收进 .btn-label），
           「启用」开关移除（列表卡片左滑仍可启停，表单 is_active 保持原值/默认启用）。 -->
      <div class="page-header">
        <n-button class="back-btn" title="返回" @click="goBack">
          <template #icon><ArrowLeftOutlined /></template>
          <span class="btn-label">返回</span>
        </n-button>
        <div class="page-header__title">
          <div class="page-header__main">
            {{ readOnly ? '规则详情' : (isEdit ? '编辑规则' : '新建规则') }}<template v-if="isEdit && form.name"> · {{ form.name }}</template>
          </div>
          <div class="page-header__sub">{{ headerSub }}</div>
        </div>
        <div class="spacer"></div>
        <template v-if="readOnly">
          <span class="readonly-state" :class="{ 'is-off': !form.is_active }">
            <i class="readonly-state__dot" aria-hidden="true"></i>
            {{ form.is_active ? '已启用' : '已停用' }}
          </span>
        </template>
        <template v-else>
          <span v-if="!isMobile" class="page-header__switch">
            <span class="page-header__switch-label">启用</span>
            <n-switch v-model:value="form.is_active" size="small" />
          </span>
          <n-button class="head-op-btn" title="测试" @click="openTest">
            <template #icon><ExperimentOutlined /></template>
            <span class="btn-label">测试</span>
          </n-button>
          <n-button
            type="primary"
            class="btn-save head-op-btn"
            :class="{ 'is-success': saving === 'success' }"
            :loading="saving === 'loading'"
            title="保存"
            @click="handleSave"
          >
            <template #icon>
              <CheckOutlined v-if="saving === 'success'" />
              <SaveOutlined v-else />
            </template>
            <span class="btn-label">{{ saving === 'success' ? '完成' : '保存' }}</span>
          </n-button>
        </template>
      </div>

      <!-- 只读模式提示：无权限用户从卡片进入时明确告知「能看不能改」 -->
      <div v-if="readOnly" class="readonly-banner" role="status">
        当前账号没有「修改规则」权限，本页为只读模式：可查看全部配置，不能修改或保存。
      </div>


      <!-- 基本信息压缩行：方案 C 将原半屏表单压缩为一行，
           进入页面首屏即见编辑器。字段等距平铺，窄屏自动换行。 -->
      <n-form
        label-placement="top"
        ref="formRef"
        :model="form"
        :rules="formRules"
        :show-require-mark="true"
        class="basic-form"
      >
        <div class="basic-row">
          <n-form-item label="规则名称" path="name" class="basic-item basic-item--name">
            <n-input v-model:value="form.name" :disabled="readOnly" placeholder="如：获取用户列表" />
          </n-form-item>
          <!-- 匹配路径查重：输入时实时比对「启用中」规则的匹配路径，
               重复即在字段下方给出提示（详见脚本区 pathConflict 注释） -->
          <n-form-item
            label="匹配路径（支持通配符 *）"
            path="path"
            class="basic-item basic-item--path"
            :validation-status="pathFeedback ? pathFeedbackStatus : undefined"
            :feedback="pathFeedback"
          >
            <n-input v-model:value="form.path" :disabled="readOnly" placeholder="如：/api/users 或 /api/users/*" />
          </n-form-item>
          <n-form-item label="HTTP 方法" path="method" class="basic-item basic-item--method">
            <n-select v-model:value="form.method" :options="methodOptions" :disabled="readOnly" />
          </n-form-item>
          <n-form-item label="响应模式" class="basic-item basic-item--mode">
            <n-radio-group v-model:value="form.response_type" :disabled="readOnly">
              <n-radio-button value="STATIC">静态</n-radio-button>
              <n-radio-button value="SCRIPT">脚本</n-radio-button>
            </n-radio-group>
          </n-form-item>
          <n-form-item label="响应格式" class="basic-item basic-item--format">
            <n-select v-model:value="form.response_format" :options="formatOptions" :disabled="readOnly" />
          </n-form-item>
        </div>
      </n-form>

      <EditorPane />

      <!-- 高级设置入口条：方案 C 将沙箱策略与混沌配置收纳进右侧抽屉，
           默认收起、不占版面；入口条展示启用摘要，整条可点击打开。 -->
      <button v-if="!readOnly" type="button" class="adv-entry" @click="advVisible = true">
        <span class="adv-entry__title">高级设置：沙箱策略 · 混沌配置</span>
        <span class="adv-entry__badge" :class="{ 'adv-entry__badge--on': chaosEnabledCount > 0 }">
          {{ advBadgeText }}
        </span>
        <span class="spacer"></span>
        <span class="adv-entry__btn">
          打开设置抽屉
          <RightOutlined class="adv-entry__arrow" />
        </span>
      </button>
      <!-- 只读态不开放编辑抽屉，只保留配置摘要供查看 -->
      <div v-else class="adv-summary">
        <span class="adv-summary__title">高级设置：沙箱策略 · 混沌配置</span>
        <span class="adv-summary__badge">{{ advBadgeText }}</span>
      </div>


    <!-- 高级设置抽屉：方案 C 的低频配置收纳区（沙箱策略 + 混沌配置）。
         沙箱策略与混沌配置同为卡片式分组交互：未启用置灰，启用后主题色高亮；
         抽屉宽度三档统一（第三十一批）：手机全屏 / 平板 94vw / 桌面 2/3 屏。 -->
    <n-drawer v-if="!readOnly" v-model:show="advVisible" placement="right" :width="drawerWidth">
      <n-drawer-content title="高级设置" closable>
        <p class="adv-desc">低频配置收纳于此，保存时随规则一起提交。</p>


        <SandboxPolicyCard />
        <n-divider style="margin: 20px 0 16px" />
        <ChaosConfigCard />

        <template #footer>
          <n-button type="primary" @click="advVisible = false">完成</n-button>
        </template>
      </n-drawer-content>
    </n-drawer>

    </n-card>

    <TestPanel v-if="!readOnly" />
    <!-- 脚本配置说明抽屉 -->
    <n-drawer v-model:show="helpVisible" placement="right" :width="drawerWidth">
      <n-drawer-content title="脚本配置说明" closable>
        <ScriptHelp />
      </n-drawer-content>
    </n-drawer>

  </div>
</template>

<script setup>
/* S24: RuleEdit 主文件 - 页头 / 基本信息 / 抽屉壳 / 保存编排。
 * 共享状态由 useRuleForm() 提供，子组件经 provide/inject 获取。 */
import { provide, ref, computed, onMounted } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  NButton, NDivider, NForm, NFormItem, NInput, NRadioButton, NRadioGroup, NSelect, NSwitch,
} from 'naive-ui';
import {
  ArrowLeftOutlined, CheckOutlined, ExperimentOutlined, SaveOutlined,
} from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { usePermission } from '@/utils/permission';
import { useViewport } from '@/composables/useViewport';

import ScriptHelp from '@/pages/ScriptHelp.vue';
import { rulesApi } from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';
import { useRuleForm } from './rule/useRuleForm';
import EditorPane from './rule/EditorPane.vue';
import SandboxPolicyCard from './rule/SandboxPolicyCard.vue';
import ChaosConfigCard from './rule/ChaosConfigCard.vue';
import TestPanel from './rule/TestPanel.vue';

const route = useRoute();
const router = useRouter();
const rf = useRuleForm();
provide('ruleForm', rf);

const {
  isEdit, form, sandbox, formRules, methodOptions, formatOptions,
  headerSub, pathFeedback, pathFeedbackStatus,
  helpVisible, advVisible, drawerWidth,
  chaosEnabledCount, advBadgeText,
  checkPathConflict, validateFsDir, canHighRisk, HIGH_RISK_KEYS,
  buildPayload, loadRule, loadSandboxInfo, loadPackages,
  openTest,
} = rf;

const { state: saving, run: runSave } = useSaveButton();
const formRef = ref(null);

/* 只读模式（第二十九批）：无 rule:update 权限、或经 /rules/view/:id 进入时，
   页面只展示不保存。provide 给 EditorPane，由其把 Monaco 同步设为 readOnly。
   桌面 /rules/edit/:id 仍由路由守卫拦截，行为不变。 */
const { has: hasPerm } = usePermission();
/* 手机档（第三十七批）：返回按钮图标化、隐藏「启用」开关（useRuleForm 内
   已有一份 useViewport 单例订阅，这里只是取用同一组 ref，不重复监听） */
const { isMobile } = useViewport();
const readOnly = computed(() =>
  route.meta.readOnly === true || (isEdit.value && !hasPerm('rule:update'))
);
provide('ruleReadOnly', readOnly);

function goBack() {
  router.push('/rules');
}

async function handleSave() {
  if (readOnly.value) return;
  const conflict = await checkPathConflict();
  if (conflict && form.is_active) {
    message.error(`不允许保存：匹配路径与启用中的规则 #${conflict.id}「${conflict.name}」重复`);
    return;
  }
  try {
    await formRef.value?.validate();
  } catch {
    message.error('请检查表单必填项');
    return;
  }
  if (form.response_type === 'SCRIPT' && sandbox.allow_filesystem && !validateFsDir()) {
    message.error('已启用「允许文件系统操作」，请先在高级设置中填写操作目录');
    advVisible.value = true;
    return;
  }
  if (form.response_type === 'SCRIPT' && !canHighRisk.value) {
    const highRiskOn = HIGH_RISK_KEYS.some((k) => sandbox[k]);
    const importHighRisk = sandbox.allow_import && ['stdlib', 'custom'].includes(sandbox.import_mode);
    if (highRiskOn || importHighRisk) {
      message.error('配置沙箱高危能力（文件系统/网络/动态执行/非白名单导入）需要「修改规则」或「系统管理」权限');
      advVisible.value = true;
      return;
    }
  }
  const payload = buildPayload();
  try {
    await runSave(async () => {
      if (isEdit.value) {
        await rulesApi.update(route.params.id, payload);
        message.success('规则已更新');
      } else {
        await rulesApi.create(payload);
        message.success('规则已创建');
      }
      await new Promise((r) => setTimeout(r, 450));
      router.push('/rules');
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

onMounted(async () => {
  loadSandboxInfo();
  loadPackages();
  try {
    await loadRule();
  } catch (e) {
    notifyError(e, '加载规则失败');
  }
});
</script>

<style scoped>
/* ══════════════════════════════════════════════════════════
   方案 C 布局重组（第十四批）：
   页头行 → 基本信息压缩行 → 编辑器/变量分栏 → 高级设置入口条。
   原「锚点导航 + 三段长页」结构整体退役。
   ══════════════════════════════════════════════════════════ */

/* ─────────────── 页头行：返回 + 标题块 + 全局操作 ───────────────
   吸顶：页面随 .layout-content 滚动，本行 sticky 固定在滚动区顶部，
   返回 / 标题 / 启用 / 测试 / 保存 始终可见。
   吸顶块扩展为「整个卡片顶部」：向上吃掉 n-card-content 首子元素的
   padding-top（--n-padding-bottom）、向左右吃掉卡片水平内边距
   （--n-padding-left），使吸顶块与卡片同宽同顶，「页顶区域 + 操作行」
   整块一起吸顶，滚动时操作行保持原垂直位置、不贴边位移。
   背景叠层：底为卡片表面色（--bg-container）防透底；顶部两角各叠一块
   L×L 的反圆角缺口（圆弧内透明、弧外填页面底色 --bg-page），使吸顶块
   顶部圆角与卡片 --radius-lg 圆角完全一致——否则滚动后卡片圆角滚走，
   「固定区域」的左上/右上角会退化成直角。
   原 margin-bottom 间距并入 padding-bottom，让背景一直覆盖到分隔线以下，
   分隔线用 ::after 画在原位置（保持内容宽度），吸顶后不出现透明缺口。 */
.page-header {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin: calc(-1 * var(--n-padding-bottom, 20px)) calc(-1 * var(--n-padding-left, 20px)) 0;
  padding: var(--n-padding-bottom, 20px) var(--n-padding-left, 20px) calc(var(--sp-4) * 2);
  background:
    radial-gradient(circle at bottom right, transparent 0, transparent var(--radius-lg), var(--bg-page) var(--radius-lg)) left top / var(--radius-lg) var(--radius-lg) no-repeat,
    radial-gradient(circle at bottom left, transparent 0, transparent var(--radius-lg), var(--bg-page) var(--radius-lg)) right top / var(--radius-lg) var(--radius-lg) no-repeat,
    var(--bg-container);
}
.page-header::after {
  content: '';
  position: absolute;
  left: var(--n-padding-left, 20px);
  right: var(--n-padding-left, 20px);
  bottom: var(--sp-4);
  height: 1px;
  background: var(--border-split);
}
/* .spacer 在 global.css 中仅定义于 .toolbar 下，此处补充等价语义 */
.page-header .spacer,
.adv-entry .spacer {
  flex: 1;
}
.page-header__title {
  min-width: 0;
  margin-right: var(--sp-2);
}
.page-header__main {
  max-width: 420px;
  font-size: var(--fs-md);
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.page-header__sub {
  max-width: 420px;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  line-height: 1.5;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.page-header__switch {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
}
.page-header__switch-label {
  font-size: var(--fs-sm);
  color: var(--text-secondary);
}

/* ─────────────── 基本信息压缩行 ───────────────
   四个高频字段一行平铺：名称固定、路径弹性伸缩、方法与模式固定窄栏。 */
.basic-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-3) var(--sp-4);
}
.basic-item--name {
  flex: 0 1 260px;
  min-width: 200px;
}
.basic-item--path {
  flex: 1 1 280px;
  min-width: 220px;
}
.basic-item--method {
  flex: 0 0 130px;
}
.basic-item--mode {
  flex: 0 0 auto;
}
/* 响应模式切换按钮：选中态改为「整块填充」而非仅描边高亮。
   naive radio-button 选中态默认只变边框与文字色（底色保持透明），
   此处覆写选中态的填充 / 文字 / 描边变量为品牌填充 + 反白文字；
   分隔竖线（n-radio__splitor）取自 --n-button-border-color-active，随变量联动。
   变量走 tokens.css 令牌，深色主题自动换为浅蓝底 + 深字（7.63:1）。 */
.basic-item--mode :deep(.n-radio-group) {
  --n-button-color-active: var(--brand-600) !important;
  --n-button-text-color-active: var(--on-brand) !important;
  --n-button-border-color-active: var(--brand-600) !important;
}
.basic-item--format {
  flex: 0 0 140px;
}
@media (max-width: 767px) {
  /* 手机档（第三十七批）：名称 / 匹配路径 / HTTP 方法三行纵排并收紧行距；
     响应模式 + 响应格式共享一行（各占一半，min-width:0 防互相挤压溢出）。
     间距收紧双管齐下：basic-row 行 gap 12→4px，再压标签下留白与反馈行
     占位——naive n-form-item 始终为 feedback 预留 min-height（cssr 第 91 行），
     三输入框堆叠时这两处是间距大头。 */
  .basic-row {
    gap: var(--sp-1) 0;
  }
  .basic-item--name,
  .basic-item--path,
  .basic-item--method {
    flex: 1 1 100%;
  }
  /* 响应模式 + 响应格式共享一行：flex-basis 必须是 ~50% 而不是 0——
     basis:0 的条目在换行判定里「不占宽」，会被塞进 method（basis 100%）
     同一行，挤成 0 宽、标签竖排溢出（第三十七批实测 w=0,left=339）。
     basis 50%×2 = 100%：method 行满后必然换行，两者恰好配成一行。 */
  .basic-item--mode,
  .basic-item--format {
    flex: 1 1 calc(50% - 2px);
    min-width: 0;
  }
  .basic-row :deep(.n-form-item) {
    /* naive 主题变量以内联 style 绑在 n-form-item 根上（FormItem.mjs cssVars），
       样式表覆盖必须 !important，否则静默失效（第三十七批的收紧其实没生效，
       本批补 !important 后才真正压下来）。压掉三处常驻占位：
       label 行 min-height 26px（--n-label-height）、label 下留白 6px、
       feedback 常驻 24px —— 它们才是「输入框与下个标签之间发宽」的大头。 */
    --n-label-height: 0px !important;
    --n-label-padding: 0 0 2px 0 !important;
    --n-feedback-height: 4px !important;
    --n-feedback-padding: 0 !important;
  }
}

/* ─────────────── 高级设置入口条 ───────────────
   整条为真实 <button>（键盘可达），展示低频配置摘要并打开抽屉。 */
.adv-entry {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  width: 100%;
  margin-top: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  font: inherit;
  color: inherit;
  text-align: left;
  background: var(--bg-hover);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
  cursor: pointer;
  transition:
    border-color var(--dur-fast) var(--ease-out),
    box-shadow var(--dur-fast) var(--ease-out);
}
.adv-entry:hover {
  border-color: var(--brand-300);
  box-shadow: var(--shadow-sm);
}
.adv-entry__title {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-body);
}
.adv-entry__badge {
  padding: 2px var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  background: var(--bg-container);
  border: 1px solid var(--border-split);
  border-radius: 999px;
}
.adv-entry__badge--on {
  color: var(--brand-600);
  background: var(--brand-50);
  border-color: var(--brand-200);
}
.adv-entry__btn {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--brand-600);
  white-space: nowrap;
}
.adv-entry__arrow {
  font-size: var(--fs-xs);
}

/* ─────────────── 高级设置抽屉内部 ─────────────── */
.adv-desc {
  margin: 0 0 var(--sp-4);
  font-size: var(--fs-sm);
  color: var(--text-tertiary);
}

/* ─────────────── 只读模式（第二十九批） ─────────────── */
.readonly-banner {
  margin: var(--sp-3) 0 0;
  padding: var(--sp-3) var(--sp-4);
  font-size: var(--fs-sm);
  line-height: 1.5;
  color: var(--info-text);
  background: var(--info-bg);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
}
.readonly-state {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-2);
  flex: 0 0 auto;
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--success-text);
}
.readonly-state.is-off { color: var(--text-tertiary); }
.readonly-state__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: currentColor;
}
.adv-summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-3);
  margin-top: var(--sp-4);
  padding: var(--sp-3) var(--sp-4);
  background: var(--bg-hover);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
}
.adv-summary__title {
  font-size: var(--fs-sm);
  font-weight: 600;
  color: var(--text-body);
}
.adv-summary__badge {
  padding: 2px var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  background: var(--bg-container);
  border: 1px solid var(--border-split);
  border-radius: 999px;
}

/* 手机档页头（第三十九批）：单行收口——返回 / 测试 / 保存 全部图标化为 34px
   圆形，与页面标题同一行（原测试/保存整行文字按钮挤到标题下方）。
   文字收进 .btn-label 隐藏，title 保留完整语义。 */
@media (max-width: 767px) {
  .page-header {
    flex-wrap: nowrap;
    gap: var(--sp-2);
    padding-bottom: var(--sp-3);
  }
  .page-header::after { bottom: var(--sp-2); }
  .page-header__title { flex: 1 1 0; min-width: 0; margin-right: 0; }
  .page-header__main,
  .page-header__sub { max-width: 100%; }
  .page-header .spacer { display: none; }
  .page-header .back-btn,
  .page-header .head-op-btn {
    width: 34px;
    min-width: 34px;
    height: 34px;
    min-height: 34px;
    padding: 0;
    border-radius: 50%;
    flex: 0 0 auto;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .page-header .back-btn .btn-label,
  .page-header .head-op-btn .btn-label { display: none; }
  /* naive icon 槽自带 --n-icon-margin:6px 且 margin-left:0——藏文字后图标左偏，
     归零边距 + 隐藏空 content 槽，图标正居中（同监控页第三十八批）。
     ⚠ .n-button__icon / .n-button__content / svg 都是子组件内部节点，
     scoped 下必须 :deep() 否则选择器静默失配（本批实测 dx=-3 即没匹配上）。 */
  .page-header .back-btn :deep(.n-button__icon),
  .page-header .head-op-btn :deep(.n-button__icon) {
    margin: 0 !important;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }
  .page-header .back-btn :deep(.n-button__content),
  .page-header .head-op-btn :deep(.n-button__content) { display: none; }
  .page-header .back-btn :deep(.n-button__icon svg),
  .page-header .head-op-btn :deep(.n-button__icon svg) { width: 18px; height: 18px; }
}
</style>
