<template>
      <div class="editor-main">
        <!-- 编辑器标签页（第三十七批，PC / 移动统一）：原「静态响应 / Python 脚本 /
             响应模板」标题提升为页签名。静态模式只展示「静态响应」一个页签；
             脚本模式展示「Python 脚本」+「响应模板」两个页签。
             页签切换用 v-show 保留两个 Monaco 实例（撤销历史 / 光标不丢），
             切换后补一次 layout()（隐藏容器里的编辑器宽度为 0，需重排）。
             :key=响应模式 —— 页签列表随模式增减时 naive segment 滑动胶囊
             不自愈定位（宽高留旧值），整条重挂载让胶囊重新对位。 -->
        <n-tabs
          :key="form.response_type"
          v-model:value="activeTab"
          type="segment"
          size="small"
          class="editor-tabs"
          animated
        >
          <n-tab v-if="form.response_type === 'STATIC'" name="static">静态响应</n-tab>
          <template v-else>
            <n-tab name="script">Python 脚本</n-tab>
            <n-tab name="template">响应模板</n-tab>
          </template>
        </n-tabs>

        <!-- 静态响应 / Python 脚本：同一面板，内容随响应模式切换 -->
        <section v-show="activeTab !== 'template'" class="editor-pane">
          <div class="editor-pane__head">
            <!-- 美化：仅作用于本编辑器；
                 编辑器中选中文本时仅格式化选中部分，未选中则格式化全部 -->
            <n-button
              v-if="!readOnly"
              class="editor-beautify"
              text
              type="primary"
              size="small"
              title="选中文本后点击仅美化选中部分；未选中则美化全部内容"
              @click="form.response_type === 'SCRIPT'
                ? beautifyEditor(scriptEditorRef, 'python')
                : beautifyEditor(staticEditorRef, staticEditorLanguage)"
            >
              <template #icon><FormatPainterOutlined /></template>
              美化
            </n-button>
            <n-dropdown
              v-if="form.response_type === 'SCRIPT' && !readOnly"
              trigger="click"
              :options="templateOptions"
              @select="insertTemplate"
            >
              <n-button
                class="editor-template"
                text
                type="primary"
                size="small"
                title="插入常用脚本模板，或从请求报文一键生成取值脚本；内容为空或还是默认示例时整体替换，否则插入到光标处（有选区则替换选区）"
              >
                <template #icon><CodeOutlined /></template>
                插入模板
              </n-button>
            </n-dropdown>
            <span class="editor-head-spacer"></span>
            <n-button
              v-if="form.response_type === 'SCRIPT'"
              text
              type="primary"
              size="small"
              @click="helpVisible = true"
            >
              <template #icon><QuestionCircleOutlined /></template>
              脚本配置说明
            </n-button>
            <span
              v-else
              class="editor-pane__hint is-interactive"
              :class="{ 'is-expanded': hintExpanded }"
              :title="formatHintFull"
              @click="hintExpanded = !hintExpanded"
            >{{ hintExpanded ? formatHintFull : formatHint }}</span>
          </div>
          <MonacoWrapper
            v-if="form.response_type === 'STATIC'"
            ref="staticEditorRef"
            v-model="form.static_body"
            :language="staticEditorLanguage"
            auto-language
            :bordered="false"
            :read-only="readOnly"
            :height="editorHeight"
          />
          <MonacoWrapper v-else ref="scriptEditorRef" v-model="form.script_content" language="python" :bordered="false" :read-only="readOnly" :height="editorHeight" lint />
        </section>

        <section v-if="form.response_type === 'SCRIPT'" v-show="activeTab === 'template'" class="editor-pane editor-pane--template">
          <div class="editor-pane__head">
            <!-- 美化：仅作用于模板编辑器 -->
            <n-button
              v-if="!readOnly"
              class="editor-beautify"
              text
              type="primary"
              size="small"
              title="选中文本后点击仅美化选中部分；未选中则美化全部内容"
              @click="beautifyEditor(templateEditorRef, templateEditorLanguage)"
            >
              <template #icon><FormatPainterOutlined /></template>
              美化
            </n-button>
            <span class="editor-head-spacer"></span>
            <span class="editor-pane__hint" title="模板中可用 ${变量名} 引用脚本产出的响应变量，未被引用的变量原样返回">支持 &#36;{变量名} 占位符，未引用处原样返回</span>
          </div>
          <MonacoWrapper ref="templateEditorRef" v-model="form.response_template" :language="templateEditorLanguage" auto-language :bordered="false" :read-only="readOnly" :height="editorHeight" />
        </section>

        <!-- 下半区（第五十五批）：「响应变量 / 接口详情」页签，segment 切换与上方
             编辑器页签同一交互。静态模式仅「接口详情」页签（响应变量只服务
             脚本+模板）；脚本模式两页签、默认「响应变量」。面板切换用 v-show，
             表格已填行/滚动状态不丢。 -->
        <n-tabs
          :key="'sub-' + form.response_type"
          v-model:value="subTab"
          type="segment"
          size="small"
          class="editor-tabs"
          animated
        >
          <n-tab v-if="form.response_type === 'SCRIPT'" name="vars">响应变量</n-tab>
          <n-tab name="detail">接口详情</n-tab>
        </n-tabs>

        <section
          v-if="form.response_type === 'SCRIPT'"
          v-show="subTab === 'vars'"
          class="side-card side-card--vars"
          :class="{ 'is-readonly': readOnly }"
        >
          <div class="side-card__head">
            <span class="side-card__title">响应变量</span>
            <span class="side-card__hint">脚本与模板均可引用</span>
          </div>
          <n-data-table
            :columns="varColumns"
            :data="form.response_variables"
            :pagination="false"
            size="small"
            :row-key="(row) => row._uid"
          />
          <n-button v-if="!readOnly" dashed block @click="addVar">
            <template #icon><PlusOutlined /></template>
            添加变量
          </n-button>
        </section>

        <section v-show="subTab === 'detail'" class="side-card side-card--detail">
          <!-- 头部「接口详情」标题与提示行已按需求移除（页签名即标题），内容直出 -->
          <ApiDetailCard />
        </section>
      </div>

    <!-- 从请求报文生成取值脚本弹窗（生成结果经 insertScriptCode 插入编辑器） -->
    <GenScriptDialog
      v-model:show="genVisible"
      @generate="(code) => insertScriptCode(code, '已生成并插入取值脚本')"
    />

    <!-- AI 生成脚本弹窗（生成结果经 insertScriptCode 插入编辑器） -->
    <AiScriptDialog
      v-model:show="aiVisible"
      :sandbox-config="aiSandboxConfig"
      @insert="(code) => insertScriptCode(code, '已生成并插入脚本')"
    />

</template>

<script setup>
/* S24: 编辑器主体区（脚本/静态 + 响应模板 + 变量表/接口详情），从 RuleEdit.vue 抽出。
 * 第三十七批：静态响应 / Python 脚本 / 响应模板三节标题提升为标签页
 * （PC / 移动统一）；静态模式单页签，脚本模式双页签。
 * 第五十五批：下半区由「响应变量表（仅脚本）」扩为「响应变量 / 接口详情」页签。 */
import { ref, computed, inject, onMounted, watch, nextTick } from 'vue';
import { useViewport } from '@/composables/useViewport';
import { NButton, NDataTable, NDropdown, NTab, NTabs } from 'naive-ui';
import { CodeOutlined, FormatPainterOutlined, PlusOutlined, QuestionCircleOutlined } from '@vicons/antd';
import MonacoWrapper from '@/editor/MonacoWrapper.vue';
import GenScriptDialog from './GenScriptDialog.vue';
import AiScriptDialog from './AiScriptDialog.vue';
import ApiDetailCard from './ApiDetailCard.vue';
import { formatCode } from '@/utils/beautify';
import { message } from '@/utils/naive-discrete';
import { settingsApi } from '@/api';
import { DEFAULT_SCRIPT_TEMPLATE, SCRIPT_TEMPLATES } from './scriptTemplates';

const {
  form, sandbox, formatLabel, formatHint, formatHintFull, staticEditorLanguage, templateEditorLanguage,
  helpVisible, varColumns, addVar,
} = inject('ruleForm');

/* 提示语展开态（第三十九批）：短句常显（clamp ≤2 行），点击切换长句全文；
   悬停 title 亦给出全文（桌面）。 */
const hintExpanded = ref(false);

/* 第二十九批：只读态由 RuleEdit.vue provide，三个 Monaco 同步进入 readOnly，
   编辑类按钮隐藏；第三十一批把手机档 320px 定值改成动态视口高，
   矮屏（如 568×320 横屏）不再让编辑器吃掉整个首屏。 */
const injectedReadOnly = inject('ruleReadOnly', null);
const readOnly = computed(() => !!injectedReadOnly?.value);
const { isMobile } = useViewport();
const editorHeight = computed(() => (isMobile.value ? 'min(320px, 44dvh)' : '460px'));

/* ── 标签页（第三十七批）────────────────────────────────────────────
   静态模式 → 仅「静态响应」；脚本模式 → 「Python 脚本」+「响应模板」。
   响应模式切换时回到第一个页签；页签切换后对三个编辑器补 layout()：
   v-show 隐藏过的容器宽度为 0，Monaco 不会自愈，显示后必须重排。 */
const activeTab = ref('static');

/* ── 下半区页签（第五十五批）────────────────────────────────────────
   静态模式 → 仅「接口详情」；脚本模式 → 「响应变量」（默认）+「接口详情」。
   响应模式切换时回到该模式的默认页签。 */
const subTab = ref(form.response_type === 'SCRIPT' ? 'vars' : 'detail');

watch(
  () => form.response_type,
  (t) => {
    activeTab.value = t === 'SCRIPT' ? 'script' : 'static';
    subTab.value = t === 'SCRIPT' ? 'vars' : 'detail';
  }
);

watch(activeTab, async () => {
  await nextTick();
  for (const r of [staticEditorRef, scriptEditorRef, templateEditorRef]) {
    const comp = r?.value ?? r;
    try { comp?.getEditor?.()?.layout?.(); } catch { /* 编辑器未就绪时忽略 */ }
  }
});

/* AI 弹窗用沙箱配置：当前规则沙箱开关 + 脚本超时（与 buildPayload 同口径） */
const aiSandboxConfig = computed(() => ({ ...sandbox, timeout: form.script_timeout }));

/* ── 编辑器实例引用与「美化」按钮（选中文本优先，未选中格式化全部） ── */
const scriptEditorRef = ref(null);
const staticEditorRef = ref(null);
const templateEditorRef = ref(null);

function beautifyEditor(editorRef, language) {
  // 注意：模板表达式里引用的 ref 会被 Vue 自动解包，传入的实参是
  // 组件实例而非 ref 对象；这里两种形态都兼容，取到 Monaco 编辑器为止。
  const comp = editorRef?.value ?? editorRef;
  const ed = comp?.getEditor?.();
  if (!ed) return;
  const model = ed.getModel();
  if (!model) return;
  const sel = ed.getSelection();
  const hasSel = sel && !sel.isEmpty();
  const range = hasSel ? sel : model.getFullModelRange();
  const text = model.getValueInRange(range);
  const formatted = formatCode(text, language);
  if (formatted === null) {
    message.warning('当前内容格式暂不支持自动美化');
    return;
  }
  if (formatted === text) {
    message.info(hasSel ? '选中文本已是格式化状态' : '内容已是格式化状态');
    return;
  }
  const startOffset = model.getOffsetAt(range.getStartPosition());
  ed.executeEdits('beautify', [{ range, text: formatted, forceMoveMarkers: true }]);
  // 替换后重新选中刚格式化的区域，便于连续对同一片段操作
  const endPos = model.getPositionAt(startOffset + formatted.length);
  ed.setSelection({
    startLineNumber: range.startLineNumber,
    startColumn: range.startColumn,
    endLineNumber: endPos.lineNumber,
    endColumn: endPos.column,
  });
  message.success(hasSel ? '已格式化选中文本' : '已格式化全部内容');
}

/* AI 生成入口按系统设置「启用 AI 生成脚本」开关显隐（默认关，取不到设置不显示） */
const aiEnabled = ref(false);
onMounted(() => {
  settingsApi.get()
    .then((s) => { aiEnabled.value = s.ai_enabled !== false; })
    .catch(() => { aiEnabled.value = false; });
});

/* ── 「插入模板」下拉：内置脚本模板（SOAP 解析等）+ 从请求报文生成 + AI 生成 ── */
const templateOptions = computed(() => [
  ...SCRIPT_TEMPLATES.map((t) => ({ label: t.label, key: t.key })),
  { type: 'divider', key: 'd1' },
  { label: '报文生成脚本…', key: '__gen__' },
  ...(aiEnabled.value ? [{ label: 'AI 生成脚本…', key: '__ai__' }] : []),
]);

/* 从请求报文生成弹窗 / AI 生成弹窗 */
const genVisible = ref(false);
const aiVisible = ref(false);

function insertTemplate(key) {
  if (key === '__gen__') {
    genVisible.value = true;
    return;
  }
  if (key === '__ai__') {
    aiVisible.value = true;
    return;
  }
  const tpl = SCRIPT_TEMPLATES.find((t) => t.key === key);
  if (!tpl) return;
  insertScriptCode(tpl.code, '已插入模板');
}

/* 代码写入编辑器：内容为空或还是默认示例 → 整体替换；
   否则插入光标处（有选区则替换选区） */
function insertScriptCode(code, okMsg) {
  const comp = scriptEditorRef?.value ?? scriptEditorRef;
  const ed = comp?.getEditor?.();
  if (!ed) {
    form.script_content = code;
    message.success(okMsg || '已插入模板');
    return;
  }
  const model = ed.getModel();
  if (!model) return;
  const current = model.getValue();
  const wholeReplace = !current.trim() || current === DEFAULT_SCRIPT_TEMPLATE;
  const sel = ed.getSelection();
  const range = wholeReplace ? model.getFullModelRange()
    : (sel && !sel.isEmpty() ? sel : null);
  if (range) {
    ed.executeEdits('insert-template', [{ range, text: code, forceMoveMarkers: true }]);
  } else {
    const pos = ed.getPosition();
    ed.executeEdits('insert-template', [{
      range: {
        startLineNumber: pos.lineNumber,
        startColumn: pos.column,
        endLineNumber: pos.lineNumber,
        endColumn: pos.column,
      },
      text: code,
      forceMoveMarkers: true,
    }]);
  }
  ed.focus();
  message.success((okMsg || '已插入模板') + (wholeReplace ? '（替换全部内容）' : ''));
}

</script>

<style scoped>
/* ─────────────── 主体区（第三十七批）：标签页 + 单编辑器面 + 下半区页签 ───────────────
   原「脚本 / 模板左右对照双栏」退役：标题提升为标签页后，同一时刻只展示
   一个编辑器面（v-show 切换，实例不销毁）。下半区（第五十五批）为
   「响应变量 / 接口详情」segment 页签，样式与上方编辑器页签共用 .editor-tabs。 */
.editor-main {
  display: flex;
  flex-direction: column;
  gap: var(--sp-4);
  /* 建立层叠上下文：把 Monaco 内部高 z-index 浮层（补全/悬浮提示）关在
     编辑器区内，滚动时不会盖住吸顶的页头操作行 */
  position: relative;
  z-index: 0;
}
/* 标签页行（第三十八批）：切换框与下方编辑器卡片同宽（此前 fit-content
   时两个页签标题贴挤在左侧）。segment 轨道 n-tabs-rail 铺满且为 flex，
   tab-wrapper 均分宽度、标题居中 —— 滑动胶囊宽按页签实测宽自动跟随。 */
.editor-tabs {
  width: 100%;
  max-width: 100%;
}
.editor-tabs :deep(.n-tabs-rail) {
  display: flex;
}
.editor-tabs :deep(.n-tabs-tab-wrapper) {
  flex: 1 1 0;
  min-width: 0;
  display: flex;
}
/* 均分后不再需要 naive 给第 2+ 页签加的左间隔垫片（n-tabs-tab-pad） */
.editor-tabs :deep(.n-tabs-tab-pad) {
  display: none;
}
.editor-tabs :deep(.n-tabs-tab-wrapper > .n-tabs-tab) {
  flex: 1;
  display: flex;
  justify-content: center;
  /* segment 页签默认零水平内边距（_common.mjs tabPaddingSmallSegment:
     "4px 0"、tabGap 0），补 14px 防长文案贴边（滑动胶囊自动跟随）。 */
  padding-left: 14px;
  padding-right: 14px;
}

/* 编辑器卡片（2026-10-27 边界框改版）：标题条 + 编辑器面合成一张卡片，
   与下方「响应变量」side-card 同构 —— 编辑器边界即卡片边界，一眼可辨。
   Monaco 侧传 :bordered=false，避免卡片框与编辑器框双重描边。 */
.editor-pane {
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-container);
  border: 1px solid var(--border-base);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.editor-pane__head {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  background: var(--bg-page);
  border-bottom: 1px solid var(--border-split);
  flex: none;
}
/* 头部弹性占位：美化按钮紧跟名称，右侧说明/操作推到行尾 */
.editor-head-spacer {
  flex: 1;
}
/* 美化按钮：紧跟编辑器名称 */
.editor-beautify {
  flex: none;
}
/* 插入模板按钮：紧跟美化按钮 */
.editor-template {
  flex: none;
}
/* 提示语（第三十九批）：短句一行常显、超长最多两行（clamp+省略号），
   悬停 title / 点击展开全文（.is-expanded 摘掉 clamp）。 */
.editor-pane__hint {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  cursor: help;
  word-break: break-word;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.editor-pane__hint.is-expanded {
  display: block;
}
.editor-pane__hint.is-interactive {
  cursor: pointer;
}

.side-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
  padding: var(--sp-4);
  background: var(--bg-container);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
}
.side-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-3);
}
.side-card__title {
  font-size: var(--fs-base);
  font-weight: 600;
  color: var(--text-primary);
}
.side-card__hint {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}

/* 只读态：变量表可查看，但内部输入框 / 按钮全部不可交互 */
.side-card--vars.is-readonly :deep(.n-data-table),
.side-card--vars.is-readonly :deep(.n-button) {
  pointer-events: none;
}

@media (max-width: 767px) {
  /* 行距 4px：提示语贴近上方按钮行（第三十九批，原 12px 显得割裂） */
  .editor-pane__head { flex-wrap: wrap; gap: var(--sp-1) var(--sp-3); }
  .editor-pane__hint { flex: 1 1 100%; }
}
</style>
