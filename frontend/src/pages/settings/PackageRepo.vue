<template>
  <n-card class="page-card pkg-repo-card" :bordered="false" title="第三方包仓库">
    <!-- 第三方包仓库：上传 + 搜索 + 列表（包名 / 版本 / 依赖 / 删除）。
         规则编辑页（沙箱策略 → 自定义导入模式）从这里选择包。 -->

      <template #header-extra>
        <div class="pkg-toolbar" ref="pkgToolbarRef">
          <!-- 上传按钮：搜索展开时收缩为圆形图标按钮，点击后搜索收起 -->
          <n-upload
            :custom-request="uploadPackageRequest"
            :show-file-list="false"
            accept=".whl,.py"
            multiple
          >
            <n-button
              size="small"
              :dashed="!searchOpen"
              :circle="searchOpen"
              class="pkg-upload-btn"
              :class="{ 'is-compact': searchOpen }"
              @click="onUploadBtnClick"
            >
              <template #icon><UploadOutlined /></template>
              <span v-if="!searchOpen">{{ isMobile ? '上传包' : '上传第三方包（.whl / .py，可多选）' }}</span>
            </n-button>
          </n-upload>
          <!-- 搜索：默认圆形按钮，点击拉长成输入框（右侧带搜索图标）；
               输入框失焦或清空后收缩回圆形。 -->
          <div class="pkg-search" :class="{ 'is-open': searchOpen }">
            <n-input
              v-if="searchOpen"
              v-model:value="searchKeyword"
              size="small"
              placeholder="搜索包名"
              clearable
              :autofocus="true"
              @blur="onSearchBlur"
              @clear="onSearchClear"
            >
              <template #suffix>
                <SearchOutlined class="pkg-search__icon" />
              </template>
            </n-input>
            <n-button
              v-else
              size="small"
              circle
              class="pkg-search-btn"
              @click="searchOpen = true"
            >
              <template #icon><SearchOutlined /></template>
            </n-button>
          </div>
        </div>
      </template>
      <p class="pkg-desc">
        包名与版本从包文件元数据中提取并校验（不直接采用文件名）；上传的包可在
        规则编辑页「高级设置 → 沙箱策略 → 自定义」模式中搜索选择。
      </p>
      <!-- 桌面 / 平板：原有表格（含列宽与依赖三态按钮） -->
      <n-data-table
        v-if="!isMobile"
        :columns="pkgColumns"
        :data="filteredPackages"
        :loading="pkgsLoading"
        :pagination="false"
        :row-key="(row) => row.filename"
        :max-height="390"
        size="small"
      />
      <!-- 手机档（第三十批）：表格 → 卡片流，避免 4 列在 375px 下横向拖动 -->
      <div v-else class="pkg-mobile-list">
        <div v-for="row in filteredPackages" :key="row.filename" class="pkg-mobile-card">
          <div class="pkg-mobile-card__top">
            <span class="pkg-name">{{ row.name }}</span>
            <span
              class="pkg-source-tag"
              :class="row.source === 'system' ? 'pkg-source-tag--system' : 'pkg-source-tag--uploaded'"
            >{{ row.source === 'system' ? '系统' : '上传' }}</span>
            <span class="spacer"></span>
            <span class="pkg-version">{{ row.version || '-' }}</span>
          </div>
          <div class="pkg-file" :title="row.filename">{{ row.filename }}</div>
          <div class="pkg-mobile-card__actions">
            <button
              type="button"
              class="pkg-dep-btn"
              :class="depClass(row)"
              :disabled="!canOpenDeps(row)"
              :title="canOpenDeps(row) ? '点击查看依赖详情' : '该包没有声明任何依赖'"
              @click="canOpenDeps(row) && openDepModal(row)"
            >{{ depLabel(row) }}</button>
            <n-popconfirm v-if="row.source !== 'system'" @positive-click="handleDeletePkg(row)">
              <template #trigger>
                <n-button text type="error" :title="`删除 ${row.name}`">删除</n-button>
              </template>
              确定删除 {{ row.name }}（{{ row.filename }}）吗？已选择该包的规则将无法导入它。
            </n-popconfirm>
            <span v-else class="pkg-mobile-card__system">系统包不可删除</span>
          </div>
        </div>
        <n-empty v-if="!filteredPackages.length" description="暂无第三方包，点右上角上传" />
      </div>
  </n-card>

    <!-- 依赖详情弹窗：展示单个包的全部依赖及上传状态 -->
    <n-modal
      v-model:show="depModalVisible"
      preset="card"
      :title="depModalTitle"
      :style="{ width: isMobile ? '94vw' : '440px', maxWidth: '94vw' }"
      :auto-focus="false"
      :bordered="false"
    >
      <div class="dep-list">
        <div v-for="dep in depModalItems" :key="dep.name" class="dep-item">
          <CheckCircleFilled v-if="dep.present" class="dep-icon dep-icon--ok" />
          <!-- 必须依赖未安装：红色叉号；可选依赖未安装：橙色叉号（不影响使用） -->
          <CloseCircleFilled
            v-else-if="dep.optional"
            class="dep-icon dep-icon--optional-miss"
          />
          <CloseCircleFilled v-else class="dep-icon dep-icon--miss" />
          <span class="dep-name">{{ dep.name }}</span>
          <span v-if="dep.spec" class="dep-spec">{{ dep.spec }}</span>
          <span v-if="dep.optional" class="dep-marker dep-marker--optional">可选依赖</span>
          <span v-else-if="dep.marker" class="dep-marker">条件依赖</span>
        </div>
      </div>
      <p v-if="hasMissingDeps" class="dep-tip">
        标红的必须依赖包尚未上传，请先上传后再在规则中选择该包
      </p>
      <p v-else-if="hasOptionalDeps" class="dep-tip dep-tip--muted">
        标橙的可选依赖不影响使用，仅在启用对应 extra 功能时才需要
      </p>
    </n-modal>

</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, h } from 'vue';
import { NButton, NPopconfirm } from 'naive-ui';
import {
  UploadOutlined, DeleteOutlined,
  CheckCircleFilled, CloseCircleFilled, SearchOutlined,
} from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { scriptsApi } from '@/api';
import { useViewport } from '@/composables/useViewport';

/* 第三十批：手机档走卡片流、依赖弹窗收敛到 94vw；断点统一由 useViewport 提供 */
const { isMobile } = useViewport();

/* 卡片里的依赖三态与表格 columns[].render 保持同一口径 */
function depClass(row) {
  if (row.dep_status === 'ok') return 'pkg-dep-btn--ok';
  if (row.dep_status === 'miss') return 'pkg-dep-btn--miss';
  return 'pkg-dep-btn--none';
}
function depLabel(row) {
  if (row.dep_status === 'none') return '无依赖项';
  return row.dep_status === 'miss' ? '有依赖项（缺失）' : '有依赖项';
}
function canOpenDeps(row) {
  return row.dep_status !== 'none' || (row.dependencies || []).some((d) => d.optional);
}

/* ── 第三方包仓库 ─────────────────────────────────────────────── */
const packages = ref([]);
const pkgsLoading = ref(false);

/* 搜索：默认收起为圆形按钮；展开后按包名/文件名模糊过滤 */
const searchOpen = ref(false);
const searchKeyword = ref('');
const pkgToolbarRef = ref(null);
const filteredPackages = computed(() => {
  const kw = String(searchKeyword.value || '').trim().toLowerCase();
  if (!kw) return packages.value;
  return packages.value.filter(
    (p) =>
      (p.name || '').toLowerCase().includes(kw) ||
      (p.filename || '').toLowerCase().includes(kw)
  );
});

function resetSearchState() {
  searchOpen.value = false;
  searchKeyword.value = '';
}

function onSearchBlur() {
  // 输入框失焦：若为空则收起；有内容时保留展开态便于继续查看结果
  if (!String(searchKeyword.value || '').trim()) {
    searchOpen.value = false;
  }
}
function onSearchClear() {
  searchKeyword.value = '';
  searchOpen.value = false;
}
function onUploadBtnClick() {
  // 点击上传按钮：搜索输入框收缩回圆形按钮
  resetSearchState();
}

/* 点击工具栏外部的空白区域：两个按钮都回到初始态（上传完整文字 + 搜索圆形） */
function handleOutsideClick(e) {
  if (pkgToolbarRef.value && !pkgToolbarRef.value.contains(e.target)) {
    resetSearchState();
  }
}

onMounted(() => {
  document.addEventListener('mousedown', handleOutsideClick);
});
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', handleOutsideClick);
});

async function loadPackages() {
  pkgsLoading.value = true;
  try {
    const data = await scriptsApi.listPackages();
    packages.value = data.items || [];
  } catch (e) {
    notifyError(e, '加载包列表失败');
  } finally {
    pkgsLoading.value = false;
  }
}

/* ── 上传批次聚合 ──
   n-upload 多选时每个文件各触发一次 custom-request，同一次选择的文件共享
   file.batchId。按批串行上传（后端逐个查重，同名同版本的返回 skipped），
   整批结束后统一汇总提示：已上传 / 已有相同版本不需要上传 / 失败。 */
const uploadBatches = new Map();

function uploadPackageRequest({ file, onFinish, onError }) {
  const batchId = file.batchId || 'batch';
  let batch = uploadBatches.get(batchId);
  if (!batch) {
    batch = { entries: [], running: false };
    uploadBatches.set(batchId, batch);
  }
  batch.entries.push({ file, onFinish, onError });
  if (batch.running) return;
  batch.running = true;
  // 延到微任务再开跑：同一批的其他文件在本同步段内继续注册，保证整批一起汇总
  queueMicrotask(() => runUploadBatch(batchId, batch));
}

function uploadErrText(e) {
  const raw = e && e.message;
  return typeof raw === 'string' && raw.trim() ? raw : '未知错误';
}

async function runUploadBatch(batchId, batch) {
  const uploaded = []; // { name, ver, modules, missing }
  const skipped = [];  // 'name（version）'
  const failed = [];   // { label, text, e }
  for (const { file, onFinish, onError } of batch.entries) {
    const fd = new FormData();
    fd.append('file', file.file);
    try {
      const res = await scriptsApi.uploadPackage(fd);
      if (res && res.skipped) {
        // 后端查重命中同名同版本：不需要上传，跳过并纳入汇总提示
        // reason=system_installed 表示服务器已安装（系统包）同版本，标注来源
        const src = res.reason === 'system_installed' ? '，服务器已安装' : '';
        skipped.push(`${res.name}（${res.version || '未知版本'}${src}）`);
        onFinish();
        continue;
      }
      uploaded.push({
        name: res.name,
        ver: res.version ? `（${res.version}）` : '',
        modules: res.modules || [],
        missing: res.missing || [],
      });
      onFinish();
    } catch (e) {
      if (e && e.__notified) {
        // 拦截器已提示过（401/403 等），汇总里只记文件名不再重复弹错
        failed.push({ label: file.name, text: uploadErrText(e), e: null });
      } else {
        failed.push({ label: file.name, text: uploadErrText(e), e });
      }
      onError();
    }
  }
  uploadBatches.delete(batchId);
  if (uploaded.length || skipped.length) await loadPackages();
  showUploadSummary(batch.entries.length, uploaded, skipped, failed);
}

function showUploadSummary(total, uploaded, skipped, failed) {
  // 单文件：保持原有提示格式
  if (total === 1) {
    if (uploaded.length) {
      const r = uploaded[0];
      const missing = r.missing.length
        ? `；${r.missing.join('、')} 尚未上传，请补齐依赖`
        : '';
      message.success(`已上传 ${r.name}${r.ver}，模块：${r.modules.join(', ')}${missing}`);
    } else if (skipped.length) {
      message.warning(`已有相同的版本 ${skipped[0]}，不需要上传`);
    } else if (failed.length) {
      const f = failed[0];
      if (f.e) notifyError(f.e, '上传失败');
      else message.error(`上传失败：${f.text}`);
    }
    return;
  }
  // 多文件：逐个校验后汇总一条提示，其中已有相同版本的单独列出
  const parts = [];
  if (uploaded.length) {
    parts.push(`已上传 ${uploaded.length} 个：${uploaded.map((r) => `${r.name}${r.ver}`).join('、')}`);
  }
  if (skipped.length) {
    parts.push(`已有相同的版本不需要上传：${skipped.join('、')}`);
  }
  if (failed.length) {
    parts.push(`上传失败：${failed.map((f) => `${f.label}（${f.text}）`).join('、')}`);
  }
  const missingTips = uploaded
    .flatMap((r) => r.missing.map((m) => `${r.name} 依赖 ${m}`));
  if (missingTips.length) {
    parts.push(`${missingTips.join('、')} 尚未上传，请补齐依赖`);
  }
  const text = parts.join('；');
  if (failed.length) message.error(text);
  else if (skipped.length || missingTips.length) message.warning(text);
  else message.success(text);
}

async function handleDeletePkg(row) {
  try {
    await scriptsApi.removePackage(row.filename);
    message.success(`已删除 ${row.name}`);
    await loadPackages();
  } catch (e) {
    notifyError(e, '删除包失败');
  }
}

/* ── 依赖详情弹窗 ─────────────────────────────────────────────── */
const depModalVisible = ref(false);
const depModalItems = ref([]);
const depModalTitle = ref('');
const hasMissingDeps = computed(() =>
  depModalItems.value.some((d) => !d.present && !d.optional)
);
const hasOptionalDeps = computed(() => depModalItems.value.some((d) => d.optional));

function openDepModal(row) {
  depModalTitle.value = `依赖包：${row.name}`;
  depModalItems.value = row.dependencies || [];
  depModalVisible.value = true;
}

/* ── 包列表列定义（render 生成的 DOM 无 data-v，样式见非 scoped 区） ── */
const pkgColumns = [
  {
    title: '包名',
    key: 'name',
    minWidth: 220,
    render: (row) =>
      h('div', { class: 'pkg-name-cell' }, [
        h('div', { class: 'pkg-name-row' }, [
          h('span', { class: 'pkg-name' }, row.name),
          row.source === 'system'
            ? h('span', { class: 'pkg-source-tag pkg-source-tag--system' }, '系统')
            : h('span', { class: 'pkg-source-tag pkg-source-tag--uploaded' }, '上传'),
        ]),
        h('span', { class: 'pkg-file', title: row.filename }, row.filename),
      ]),
  },
  {
    title: '版本',
    key: 'version',
    width: 110,
    render: (row) => {
      if (row.version) return h('span', { class: 'pkg-version' }, row.version);
      // 单文件模块（.py）没有版本元数据；wheel 缺 METADATA 时也回落至此
      const isPy = String(row.filename || '').toLowerCase().endsWith('.py');
      return h(
        'span',
        {
          class: 'pkg-version pkg-version--empty',
          title: isPy
            ? '单文件模块（.py）无版本元数据；如需版本展示请上传 .whl 包'
            : '该 wheel 未提供版本元数据（METADATA 缺失）',
        },
        '-'
      );
    },
  },
  {
    title: '依赖',
    key: 'deps',
    width: 130,
    align: 'center',
    render: (row) => {
      if (row.dep_status === 'none') {
        const isPy = String(row.filename || '').toLowerCase().endsWith('.py');
        const optionalCount = (row.dependencies || []).filter((d) => d.optional).length;
        const hasList = optionalCount > 0;
        return h(
          'button',
          {
            type: 'button',
            class: 'pkg-dep-btn pkg-dep-btn--none',
            style: hasList ? { cursor: 'pointer' } : undefined,
            title: isPy
              ? '单文件模块（.py）无依赖元数据；如需依赖检查请上传 .whl 包'
              : hasList
                ? `无必须依赖；含 ${optionalCount} 个可选依赖，点击查看`
                : '该包没有声明任何依赖',
            onClick: hasList ? () => openDepModal(row) : undefined,
          },
          '无依赖项'
        );
      }
      if (row.dep_status === 'ok') {
        return h(
          'button',
          {
            type: 'button',
            class: 'pkg-dep-btn pkg-dep-btn--ok',
            title: '依赖已全部上传，点击查看',
            onClick: () => openDepModal(row),
          },
          [h(CheckCircleFilled, { class: 'pkg-dep-btn__icon' }), '有依赖项']
        );
      }
      return h(
        'button',
        {
          type: 'button',
          class: 'pkg-dep-btn pkg-dep-btn--miss',
          title: '存在未上传的依赖，点击查看',
          onClick: () => openDepModal(row),
        },
        [h(CloseCircleFilled, { class: 'pkg-dep-btn__icon' }), '有依赖项']
      );
    },
  },
  {
    title: '删除',
    key: 'op',
    width: 80,
    align: 'center',
    render: (row) => {
      const isSystem = row.source === 'system';
      if (isSystem) {
        return h(
          NButton,
          {
            text: true,
            type: 'error',
            size: 'small',
            disabled: true,
            title: '系统安装不允许删除',
          },
          { icon: () => h(DeleteOutlined) }
        );
      }
      return h(
        NPopconfirm,
        { onPositiveClick: () => handleDeletePkg(row) },
        {
          trigger: () =>
            h(
              NButton,
              { text: true, type: 'error', size: 'small', title: `删除 ${row.name}` },
              { icon: () => h(DeleteOutlined) }
            ),
          default: () => `确定删除 ${row.name}（${row.filename}）吗？已选择该包的规则将无法导入它。`,
        }
      );
    },
  },
];

onMounted(() => {
  loadPackages();
});
</script>

<style>
/* 注意：依赖按钮 / 表格单元格由 columns[].render() 渲染，无 data-v 属性，
   本页样式不使用 scoped（类名均带 pkg- 前缀，无泄漏风险）。 */
/* ── 包仓库说明文字 ── */
.pkg-desc {
  margin: 0 0 var(--sp-3);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}

/* ── 包仓库工具栏：上传按钮 + 可展开搜索 ──
   默认：上传按钮（完整文字）+ 圆形搜索按钮
   搜索展开：上传按钮收缩为圆形图标 + 搜索拉长成输入框（右侧带搜索图标） */
.pkg-toolbar {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.pkg-upload-btn {
  transition: all 0.3s var(--ease-spring);
}
.pkg-upload-btn.is-compact {
  /* 收缩为圆形后，边框改为实线，且颜色与圆形搜索按钮的圆环一致 */
  border-style: solid;
  border-color: var(--n-border-color, rgb(224, 224, 230));
}
.pkg-search {
  display: flex;
  align-items: center;
}
.pkg-search-btn {
  transition: all 0.3s var(--ease-spring);
  /* 显式指定边框色，保证与圆形上传按钮圆环一致 */
  border-color: var(--n-border-color, rgb(224, 224, 230));
}
/* 搜索展开态：输入框宽度从 0 平滑展开 */
.pkg-search .n-input {
  width: 200px;
  transition: width 0.3s var(--ease-spring);
}
.pkg-search__icon {
  color: var(--text-tertiary);
  font-size: 16px;
}

/* ── 包名列：主名 + 次行文件名 ── */
.pkg-name-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.pkg-name {
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.5;
}
.pkg-name-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.pkg-source-tag {
  flex: none;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
  padding: 1px 7px;
  border-radius: 999px;
  border: 1px solid transparent;
}
.pkg-source-tag--uploaded {
  background: var(--success-bg);
  color: var(--success-text);
  border-color: var(--success-border);
}
.pkg-source-tag--system {
  background: var(--bg-hover);
  color: var(--text-tertiary);
  border-color: var(--border-split);
}
.pkg-file {
  font-size: var(--fs-xs);
  font-family: var(--font-mono);
  color: var(--text-tertiary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.pkg-version {
  font-family: var(--font-mono);
  color: var(--text-secondary);
}
/* 无版本元数据：暗色 + 虚线下划线，hover 有 tooltip 说明原因 */
.pkg-version--empty {
  color: var(--text-tertiary, var(--text-secondary));
  text-decoration: underline dotted;
  text-underline-offset: 3px;
  cursor: help;
}

/* ── 依赖三态按钮 ──
   无依赖：蓝色（按需求给定 rgb(129,216,247)，原值第三分量 287 超出
   0~255 取整为 247）；有依赖齐全：绿色 + 圆形对勾；缺失：红色 + 圆形叉号。 */
.pkg-dep-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 12px;
  font: inherit;
  font-size: var(--fs-xs);
  font-weight: 600;
  line-height: 1.6;
  border-radius: 999px;
  border: 1px solid transparent;
  cursor: pointer;
  white-space: nowrap;
  transition: filter var(--dur-fast) var(--ease-out);
}
.pkg-dep-btn:hover {
  filter: brightness(0.96);
}
.pkg-dep-btn__icon {
  width: 14px;
  height: 14px;
  flex: none;
}
.pkg-dep-btn__icon svg {
  width: 14px;
  height: 14px;
}
.pkg-dep-btn--none {
  background: rgb(129, 216, 247);
  color: #0a4a70;
  border-color: rgba(10, 74, 112, 0.25);
}
.pkg-dep-btn--ok {
  background: var(--success-bg);
  color: var(--success-text);
  border-color: var(--success-border);
}
.pkg-dep-btn--miss {
  background: var(--error-bg);
  color: var(--error-text);
  border-color: var(--error-border);
}

/* ── 依赖详情弹窗 ── */
.dep-list {
  display: flex;
  flex-direction: column;
  /* 超过 8 条出现滚动条：每条约 36px，8 条 ≈ 288px */
  max-height: 288px;
  overflow-y: auto;
  overflow-x: hidden;
}
.dep-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 2px;
  border-bottom: 1px solid var(--border-split);
}
.dep-item:last-child {
  border-bottom: none;
}
.dep-icon {
  width: 16px;
  height: 16px;
  flex: none;
}
.dep-icon svg {
  width: 16px;
  height: 16px;
}
.dep-icon--ok {
  color: var(--success-text);
}
.dep-icon--miss {
  color: var(--error-text);
}
/* 可选依赖未安装：橙色叉号，区别于必须依赖缺失的红色 */
.dep-icon--optional-miss {
  color: #d97706;
}
.dep-name {
  font-weight: 500;
  color: var(--text-primary);
}
.dep-spec {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.dep-marker {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  background: var(--bg-hover);
  border-radius: 999px;
  padding: 1px 8px;
}
/* 可选依赖（extra）：品牌色淡底，与「条件依赖」灰底区分 */
.dep-marker--optional {
  color: var(--brand-600, #2563eb);
  background: color-mix(in srgb, var(--brand-600, #2563eb) 12%, transparent);
}
.dep-tip {
  margin: 10px 0 0;
  font-size: var(--fs-xs);
  color: var(--error-text);
}
.dep-tip--muted {
  color: var(--text-tertiary);
}

/* ── 手机档：包仓库卡片流（第三十批） ────────────────────────────── */
.pkg-mobile-list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
}
.pkg-mobile-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
  padding: var(--sp-3);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
  background: var(--bg-page-alt);
}
.pkg-mobile-card__top {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}
.pkg-mobile-card__top .pkg-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pkg-mobile-card__top .spacer { flex: 1 1 auto; }
.pkg-mobile-card__actions {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  flex-wrap: wrap;
}
.pkg-mobile-card__system {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}

@media (max-width: 767px) {
  /* 标题与工具栏在窄屏分两行，避免「上传包 + 搜索」把标题挤出可视区 */
  .pkg-repo-card > .n-card-header {
    flex-direction: column;
    align-items: flex-start;
    gap: var(--sp-2);
  }
  .pkg-repo-card > .n-card-header .n-card-header__extra {
    width: 100%;
    margin-left: 0;
  }
  .pkg-toolbar { width: 100%; }
  .pkg-search.is-open { flex: 1 1 auto; min-width: 0; }
  .pkg-search .n-input { width: 100%; }
  .pkg-toolbar .n-button { min-height: var(--control-h-lg); }
  .pkg-mobile-card__actions .pkg-dep-btn,
  .pkg-mobile-card__actions .n-button { min-height: var(--control-h-lg); }
  /* 依赖清单改用动态视口高，避免 288px 上限在矮屏里挡住底部说明 */
  .dep-list { max-height: 60dvh; }
}

</style>
