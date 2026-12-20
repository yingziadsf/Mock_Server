<template>
  <div class="page-view">
    <!-- ═════════ 手机档（≤767px）：表格 → 卡片流（第二十九批 + 第三十二批） ═════════
         卡片不套 n-card，自身带边框与底色，全宽铺满内容区；
         点击进编辑/详情，左滑露出「启用/停用（合并为一个切换） / 删除」，
         右侧三点按钮已隐藏（点击卡片即进详情，三点冗余）。
         工具栏：搜索框 + 图标化「新建」按钮同一排，不再换行堆叠。 -->
    <template v-if="isMobile">
      <div class="toolbar mobile-toolbar">
        <n-input
          v-model:value="keyword"
          placeholder="搜索规则 ID / 名称 / 路径 / 方法 / 响应类型"
          clearable
          @keyup.enter="mobRefresh()"
          @clear="mobRefresh()"
          @update:value="onSearchChange"
        />
        <div class="spacer"></div>
        <n-button type="primary" class="mtool-icon-btn" :title="'新建规则'" @click="goCreate">
          <template #icon>
            <AnimatableIcon><PlusOutlined /></AnimatableIcon>
          </template>
        </n-button>
      </div>

      <n-skeleton v-if="firstLoading" text :repeat="6" />
      <MobileCardList
        v-else
        :items="mobItems"
        :loading="mobLoading"
        :failed="mobFailed"
        :has-more="mobHasMore"
        :show-more="false"
        :empty-text="keyword ? '没有匹配的规则' : '还没有配置任何 Mock 规则'"
        :card-label="(row) => '查看规则 ' + row.name"
        @activate="openRule"
        @load-more="onMobLoadMore"
      >
        <template #empty-extra>
          <n-button v-if="!keyword" type="primary" @click="goCreate">
            <template #icon>
              <AnimatableIcon><PlusOutlined /></AnimatableIcon>
            </template>
            新建第一条规则
          </n-button>
        </template>

        <template #card="{ item }">
          <div class="mcard">
            <div class="mcard__top">
              <span class="mcard__no">#{{ item.id }}</span>
              <span class="mcard__title" :title="item.name">{{ item.name }}</span>
              <span class="mcard__tag" :class="`mcard__tag--${item.method.toLowerCase()}`">{{ item.method }}</span>
            </div>
            <div class="mcard__path--url">
              <span
                class="path-url"
                :data-rule-id="item.id"
                :data-full-url="fullUrl(item)"
                :title="fullUrl(item)"
              >{{ getDisplayUrl(item) }}</span>
              <button
                type="button"
                class="mcard__copy"
                :title="'复制完整 URL'"
                aria-label="复制完整 URL"
                @click.stop="copyUrl(item)"
              >
                <CopyOutlined />
              </button>
            </div>
            <div class="mcard__meta">
              <span class="mcard__status" :class="{ 'is-off': !item.is_active }">
                <i class="dot"></i>{{ item.is_active ? '已启用' : '已停用' }}
              </span>
              <span>{{ item.response_type === 'SCRIPT' ? '脚本' : '静态' }} · {{ normalizeFormatName(item.effective_format || item.response_format) }}</span>
              <span class="spacer"></span>
              <span class="mcard__time">{{ formatTime(item.updated_at) }}</span>
            </div>
          </div>
        </template>

        <template #actions="{ item }">
          <button
            type="button"
            class="swipe-action"
            :class="item.is_active ? 'swipe-action--toggle' : 'swipe-action--enable'"
            :disabled="!canUpdate"
            :title="!canUpdate ? tip('rule:update') : (item.is_active ? '停用该规则' : '启用该规则')"
            :aria-label="item.is_active ? '停用该规则' : '启用该规则'"
            @click="handleToggle(item)"
          >{{ item.is_active ? '停用' : '启用' }}</button>
          <button
            type="button"
            class="swipe-action swipe-action--delete"
            :disabled="!canDelete"
            :title="!canDelete ? tip('rule:delete') : '删除该规则'"
            aria-label="删除该规则"
            @click="askDelete(item)"
          >删除</button>
        </template>
      </MobileCardList>

      <!-- 删除二次确认：不用 n-popconfirm，避免浮层被 .swipe-card 的 overflow 裁剪 -->
      <n-modal
        preset="dialog"
        :show="!!pendingDelete"
        :style="{ maxWidth: '92vw' }"
        title="删除规则"
        positive-text="删除"
        negative-text="取消"
        @update:show="(v) => { if (!v) cancelDelete(); }"
        @positive-click="confirmDelete"
      >
        <span v-if="pendingDelete">确定删除规则「{{ pendingDelete.name }}」吗？此操作不可撤销。</span>
      </n-modal>
    </template>

    <!-- ═════════ 平板 / 桌面：原表格结构零改动 ═════════ -->
    <n-card v-else class="page-card" :bordered="false">
      <div class="toolbar">
        <n-input
          v-model:value="keyword"
          placeholder="搜索规则 ID / 名称 / 路径 / 方法 / 响应类型"
          style="width: 380px"
          clearable
          @keyup.enter="reload(1)"
          @clear="reload(1)"
          @update:value="onSearchChange"
        />
        <div class="spacer"></div>
        <n-button type="primary" @click="goCreate">
          <template #icon>
            <AnimatableIcon><PlusOutlined /></AnimatableIcon>
          </template>
          新建规则
        </n-button>
      </div>

      <!-- 首屏用骨架屏替代 loading 遮罩，避免空白表格先闪一下再填内容 -->
      <n-skeleton v-if="firstLoading" text :repeat="6" />
      <ProDataTable
        v-else
        :key="tableKey"
        class="rule-table"
        :columns="mergedColumns"
        :data="rules"
        :loading="loading && !firstLoading"
        :pagination="paginationProp"
        :scroll-x="scrollX"
        :table-layout="tableLayout"
        :scrollbar-props="scrollbarProps"
        :on-unstable-column-resize="onColumnResize"
        remote
        :row-key="(row) => row.id"
        size="medium"
        striped
        @dblclick="resetColumnWidths"
      >
        <template #empty>
          <n-empty :description="keyword ? '没有匹配的规则' : '还没有配置任何 Mock 规则'">
            <template #extra>
              <n-button v-if="!keyword" type="primary" @click="goCreate">
                <template #icon>
                  <AnimatableIcon><PlusOutlined /></AnimatableIcon>
                </template>
                新建第一条规则
              </n-button>
            </template>
          </n-empty>
        </template>
      </ProDataTable>
    </n-card>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, nextTick, watch, h } from 'vue';
import { useRouter } from 'vue-router';
import {
  NButton, NTooltip, NPopconfirm, NSpace, NTag, NSwitch, NEmpty,
} from 'naive-ui';
import { PlusOutlined, EditOutlined, DeleteOutlined, CopyOutlined } from '@vicons/antd';
import { ProDataTable } from 'pro-naive-ui';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { usePermission, wrapDisabled } from '@/utils/permission';
import AnimatableIcon from '@/components/AnimatableIcon.vue';
import { useResizableColumns } from '@/composables/useResizableColumns';
import { rulesApi } from '@/api';
import { useViewport } from '@/composables/useViewport';
import { useInfiniteMobile } from '@/composables/useInfiniteMobile';
import MobileCardList from '@/components/MobileCardList.vue';

const router = useRouter();
/* 手机档走卡片流，平板/桌面保留表格；断点唯一源头在 useViewport */
const { isMobile } = useViewport();
/* 第三十二批：移动端列表改为无限滚动（滑到底自动加载更多），不再分页。
   桌面档仍走 ProDataTable 的远程分页，两套数据模型互不干扰。 */
const {
  items: mobItems, loading: mobLoading, failed: mobFailed, hasMore: mobHasMore,
  loadMore: mobLoadMore, refresh: mobRefresh,
} = useInfiniteMobile(
  (page, size) => rulesApi.list({ page, size, keyword: keyword.value || undefined }),
  (e) => notifyError(e, '加载失败')
);
function onMobLoadMore() { mobFailed.value = false; mobLoadMore(); }

const pendingDelete = ref(null);
/* ── 当前登录者的操作权限（第十七批：无权限则禁用控件并说明原因） ──
   rule:update 覆盖「编辑表单」与「启用开关」两类改动，rule:delete 覆盖删除。
   前端禁用只是提前告知，最终拦截点仍是后端 403（api/request.js 统一提示）。 */
const { can, tip } = usePermission();
const canUpdate = can('rule:update');
const canDelete = can('rule:delete');

const loading = ref(false);
/** 仅首次加载为 true，用于决定是否显示骨架屏 */
const firstLoading = ref(true);
const rules = ref([]);
const keyword = ref('');
const pagination = reactive({ current: 1, pageSize: 10, total: 0 });

/* ── 列宽策略 ────────────────────────────────────────────────────────
   把 7 列按「重要性 × 数据长度」分为三档，宽度分配遵循两条规则：

   规则 A：定宽列只放「取值域有限」的字段
     method  90  —— 枚举（GET/POST/…/ALL），最长 6 字符 + tag 内边距
     response_type 110 —— 枚举二值，但中文标签「脚本响应」4 字
     is_active 80 —— 单个 switch，需 ≥44px 触摸目标 + 左右留白
     actions  110 —— 两个 24px 文字按钮 + 间距 + 单元格内边距
     这四列的总和是「不可压缩的固定成本」，剩余宽度才归主列。

   规则 B：主列吃掉剩余宽度，并设 min-width 保证可读下限
     name / path 不写死 width（path 例外，见下）→ 瓜分剩余空间。
     scroll-x = 各列（width ?? minWidth）之和（composable 动态计算），
     视口不足时出现横向滚动条且量程精确到最后一列。

   ── 长文本处理 ──────────────────────────────────────────────────────
   name：**单行省略号截断**（CSS `.cell-ellipsis`），完整值走 `title` 原生提示。

   path：改为展示**完整 URL**（origin + /mock/mock_api + 规则路径），单行不换行。
     URL 过长时由 `measureAndTruncate()` 按字符中点切为 `head…tail`——
     首尾各保留一半，中间只有一处省略号，CSS 仅做舍入兜底。
     完整值走 `title` 原生提示，另配「复制」按钮一键复制完整 URL。
     切换纯 CSS flex 的原因：双段 flex 要么两个 …、要么固定段溢出硬切，
     都做不到「严格的单一中点省略号」；JS 测量按字符切才能保证。

     不换行的原因：路径长度无上限，换行会让行高从 47px 涨到 80px+，
     整表节奏被个别长路径破坏；且多行文本会破坏「一行一规则」的扫描效率——
     管理表格的核心价值是快速比对，不是完整阅读。

   ── naive 系表格与 Antd 的结构差异 ──────────────────────────────────
   n-data-table 不支持 Antd 式 #bodyCell 模板插槽，自定义单元格全部
   改为 columns[].render(row) 渲染函数；分页也由 remote + pagination
   回调驱动（onChange / onUpdatePageSize），不再有 @change 事件。

   ── 无权限控件的提示（第十七批） ─────────────────────────────────────
   naive 的 tooltip 靠监听 trigger 元素自身的 mouseenter 显示，而 disabled
   的表单控件不派发鼠标事件（click / mouseenter 全被抑制），tooltip 永不弹出。
   因此无权限（禁用）时把控件包一层 span 作为触发点；有权限时不包裹，
   保持既有 DOM 结构与间距完全不变；实现见 utils/permission.js 的
   wrapDisabled()，与 PermTip 组件共用同一套「有权限零包装」约定。 */
const columns = [
  {
    title: '规则名称',
    key: 'name',
    minWidth: 200,
    resizable: true,
    render(row) {
      // 规则名称前展示规则编号（规则自增 id），完整名称走 title 原生提示
      return h('div', { class: 'name-cell' }, [
        h('span', { class: 'rule-no', title: `规则编号 #${row.id}` }, `#${row.id}`),
        h('span', { class: 'cell-ellipsis', title: row.name }, row.name),
      ]);
    },
  },
  {
    title: '匹配路径',
    key: 'path',
    width: 440,
    minWidth: 260,
    resizable: true,
    render(row) {
      return h('div', { class: 'path-cell' }, [
        h(
          'span',
          {
            class: 'path-url',
            title: fullUrl(row),
            'data-rule-id': row.id,
            'data-full-url': fullUrl(row),
          },
          getDisplayUrl(row)
        ),
        h(NTooltip, null, { default: () => '复制完整 URL', trigger: () => renderCopyBtn(row) }),
      ]);
    },
  },
  {
    title: '方法',
    key: 'method',
    width: 90,
    minWidth: 70,
    resizable: true,
    align: 'center',
    render: (row) => h(NTag, { type: methodType(row.method), size: 'small', bordered: true }, { default: () => row.method }),
  },
  {
    title: '响应类型',
    key: 'response_type',
    width: 175,
    minWidth: 140,
    resizable: true,
    align: 'center',
    render: (row) => {
      const modeTag = h(
        NTag,
        {
          size: 'small',
          bordered: true,
          type: row.response_type === 'SCRIPT' ? 'info' : 'primary',
        },
        { default: () => (row.response_type === 'SCRIPT' ? '脚本' : '静态') }
      );
      // 优先用 effective_format（后端嗅探结果，auto 模式下也能知道实际是什么格式）
      // 但 text/plain; charset=utf-8 这种是 Content-Type 全串，要规范化成标签值
      const rawFmt = row.effective_format || row.response_format || 'auto';
      const shortName = normalizeFormatName(rawFmt);
      const isAuto = row.response_format === 'auto' || !row.response_format;
      const isPlain = shortName === 'TEXT';
      const fmtTag = !isAuto || !isPlain
        ? h(
            NTag,
            {
              size: 'small',
              bordered: true,
              type: isAuto ? 'success' : 'warning',
              style: 'margin-left: 4px',
              title: isAuto ? `auto 嗅探结果: ${shortName}` : '',
            },
            { default: () => shortName }
          )
        : null;
      return h('span', { style: 'display: inline-flex; align-items: center' }, [modeTag, fmtTag].filter(Boolean));
    },
  },
  {
    title: '启用',
    key: 'is_active',
    width: 80,
    minWidth: 60,
    resizable: true,
    align: 'center',
    render: (row) =>
      h(NTooltip, null, {
        default: () => (canUpdate.value ? '启用 / 停用该规则' : tip('rule:update')),
        trigger: () =>
          wrapDisabled(!canUpdate.value, h(NSwitch, {
            value: row.is_active,
            disabled: !canUpdate.value,
            'onUpdate:value': () => handleToggle(row),
          })),
      }),
  },
  {
    title: '更新时间',
    key: 'updated_at',
    width: 170,
    minWidth: 130,
    resizable: true,
    render: (row) => h('span', { class: 'cell-time' }, formatTime(row.updated_at)),
  },
  {
    title: '操作',
    key: 'actions',
    width: 110,
    align: 'center',
    fixed: 'right',
    render(row) {
      return h(NSpace, { size: 4, wrap: false, justify: 'center' }, {
        default: () => [
          h(NTooltip, null, {
            default: () => (canUpdate.value ? '编辑' : tip('rule:update')),
            trigger: () =>
              wrapDisabled(!canUpdate.value, h(NButton, {
                text: true, type: 'primary', size: 'small',
                disabled: !canUpdate.value,
                onClick: () => goEdit(row),
              }, {
                icon: () => h(AnimatableIcon, null, { default: () => h(EditOutlined) }),
              })),
          }),
          h(NPopconfirm, { disabled: !canDelete.value, onPositiveClick: () => handleDelete(row) }, {
            default: () => '确定删除该规则吗？',
            trigger: () =>
              h(NTooltip, null, {
                default: () => (canDelete.value ? '删除' : tip('rule:delete')),
                trigger: () =>
                  wrapDisabled(!canDelete.value, h(NButton, {
                    text: true, type: 'error', size: 'small',
                    disabled: !canDelete.value,
                  }, {
                    icon: () => h(AnimatableIcon, null, { default: () => h(DeleteOutlined) }),
                  })),
              }),
          }),
        ],
      });
    },
  },
];

/* ── 列宽拖动治理（第二十四批，见 composables/useResizableColumns.js）───
   拖动某列时其他列宽度保持不动；总宽超出容器时出现横向滚动条。
   scroll-x 由 composable 按「width ?? minWidth 之和」动态计算（当前 1265，
   第五十五批：此前写死 1020 低于真实表宽，小屏下滚动条量程不足/直接隐藏，
   末列被 fixed 操作列遮住且拖不到底）；minScrollX 仅作兜底下限。 */
const {
  mergedColumns,
  scrollX,
  tableLayout,
  scrollbarProps,
  tableKey,
  onColumnResize,
  resetColumnWidths,
} = useResizableColumns(columns, { minScrollX: 1020 });

function renderCopyBtn(row) {
  return h(
    NButton,
    { class: 'path-copy', text: true, size: 'small', onClick: () => copyUrl(row) },
    { icon: () => h(CopyOutlined) }
  );
}

/** 时间列：后端返回 ISO 串，此处做窄列友好化（去掉 T，秒位保留） */
function formatTime(value) {
  if (!value) return '-';
  return String(value).replace('T', ' ').slice(0, 19);
}

/** 后端 effective_format 可能是短名（json/xml/html/javascript/csv/text/auto）
 *  也可能是完整 Content-Type（application/json; charset=utf-8），
 *  此处统一归一成大写短名用于展示。 */
function normalizeFormatName(raw) {
  if (!raw) return 'AUTO';
  const r = String(raw).toLowerCase();
  // 后端嗅探直接返回的短名（我们定义过的）
  const shortMap = {
    json: 'JSON', xml: 'XML', html: 'HTML', javascript: 'JS',
    text: 'TEXT', csv: 'CSV', auto: 'AUTO',
  };
  if (shortMap[r]) return shortMap[r];
  // Content-Type 全串
  if (r.includes('json')) return 'JSON';
  if (r.includes('xml')) return 'XML';
  if (r.includes('html')) return 'HTML';
  if (r.includes('javascript') || r.includes('js')) return 'JS';
  if (r.includes('csv')) return 'CSV';
  if (r.includes('text')) return 'TEXT';
  return raw.toUpperCase();
}

/** Antd 语义色 → naive tag 类型/自定义配色（取值全部来自 tokens.css） */
const METHOD_TAG = {
  GET: 'primary',
  POST: 'success',
  PUT: 'warning',
  DELETE: 'error',
  PATCH: { color: 'var(--bg-selected)', textColor: 'var(--brand-700)', borderColor: 'var(--brand-300)' },
  ALL: 'default',
};

function methodType(m) {
  return METHOD_TAG[m] || 'default';
}

/* ── 完整 URL 与复制 ────────────────────────────────────────────────
   管理后台与 Mock 桩同源同端口（见 backend/main.py 的 /mock/mock_api 通配路由），
   故用当前页面 origin 拼接，避免硬编码 host/port。
   完整 URL = origin + /mock/mock_api + 规则 path，如
   http://host:5000/mock/mock_api/api/users。 */
const urlPrefix = `${window.location.origin}/mock/mock_api`;

function fullUrl(record) {
  return `${urlPrefix}${record.path}`;
}

/** 复制文本到剪贴板。优先 Clipboard API（仅 localhost / HTTPS 可用），
    内网 http 部署下 window.isSecureContext 为 false，自动降级到
    隐藏 textarea + execCommand('copy')。 */
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      /* 降级到 execCommand */
    }
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.left = '-9999px';
  ta.style.top = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  document.body.removeChild(ta);
  return ok;
}

async function copyUrl(record) {
  const ok = await copyText(fullUrl(record));
  if (ok) message.success('已复制完整 URL');
  else message.error('复制失败，请手动复制');
}

/* ── 中点截断 ────────────────────────────────────────────────────
   完整 URL = origin + /mock/mock_api + 规则路径，长度无上限。
   纯 CSS 无法给出严格的「单一省略号居中」——flex 两段要么两个 …，
   要么固定段溢出无 …。这里改用 JS 测量：
     1. 取每个 .path-url 的 clientWidth 与等宽字体的字符宽度；
     2. 若放得下完整 URL，不截断；
     3. 否则按字符中点切：head = 前 ceil(n/2) 个字符，tail = 后 floor(n/2) 个，
        中间拼一个 …，保证只有一处省略号、首尾各保留一半。
   ResizeObserver 监听表格体，列宽随窗口/侧栏变化时重测；
   watch(rules) 在列表刷新后重测（DOM 已 post-flush）。 */
const displayedUrlMap = reactive({});

function getDisplayUrl(record) {
  return displayedUrlMap[record.id] !== undefined
    ? displayedUrlMap[record.id]
    : fullUrl(record);
}

let resizeObserver = null;
let measureTimer = null;

function measureAndTruncate() {
  const cells = document.querySelectorAll('.path-url[data-rule-id]');
  if (!cells.length) return;
  // 度量等宽字符宽：临时 span + 100 个 'm'。
  // 字体/字号取自首个 .path-url 的计算样式——桌面（--fs-sm）与移动卡（--fs-xs）
  // 字号不同，探针若写死字号会高估字符宽，导致截断过早。
  const cs = getComputedStyle(cells[0]);
  const probe = document.createElement('span');
  probe.style.cssText =
    'position:absolute;visibility:hidden;white-space:nowrap;' +
    `font-family:${cs.fontFamily};font-size:${cs.fontSize};`;
  document.body.appendChild(probe);
  probe.textContent = 'm'.repeat(100);
  const charWidth = probe.getBoundingClientRect().width / 100;
  document.body.removeChild(probe);
  if (!charWidth) return;

  cells.forEach((cell) => {
    const id = cell.dataset.ruleId;
    const full = cell.dataset.fullUrl || '';
    const avail = cell.clientWidth;
    if (avail <= 0) return;
    const fullWidth = full.length * charWidth;
    if (fullWidth <= avail + charWidth * 0.5) {
      // 放得下（含半个字符的舍入容差），清掉截断记录，恢复完整 URL
      if (displayedUrlMap[id] !== undefined) delete displayedUrlMap[id];
      return;
    }
    // 中点截断：留 1 个字符位给 …
    const availChars = Math.max(2, Math.floor(avail / charWidth) - 1);
    const headChars = Math.ceil(availChars / 2);
    const tailChars = Math.floor(availChars / 2);
    displayedUrlMap[id] =
      full.slice(0, headChars) + '…' + full.slice(full.length - tailChars);
  });
}

function debouncedMeasure() {
  clearTimeout(measureTimer);
  measureTimer = setTimeout(measureAndTruncate, 80);
}

// 列表刷新后（DOM 已 post-flush）重测，避免新增行的 URL 未截断
watch(rules, debouncedMeasure, { flush: 'post' });
// 移动端无限滚动追加新卡片后，同样需要重测中点截断（桌面走 rules，移动走 mobItems）
watch(mobItems, debouncedMeasure, { flush: 'post' });

/* naive 远程分页：页码/页大小变化经回调驱动 reload，itemCount 交给总数 */
const paginationProp = computed(() => ({
  page: pagination.current,
  pageSize: pagination.pageSize,
  itemCount: pagination.total,
  showSizePicker: true,
  pageSizes: [10, 20, 50],
  onChange: (page) => {
    pagination.current = page;
    reload();
  },
  onUpdatePageSize: (pageSize) => {
    pagination.pageSize = pageSize;
    pagination.current = 1;
    reload();
  },
}));

async function reload(page) {
  if (page) pagination.current = page;
  loading.value = true;
  try {
    const data = await rulesApi.list({
      page: pagination.current,
      size: pagination.pageSize,
      keyword: keyword.value || undefined,
    });
    rules.value = data.items;
    pagination.total = data.total;
  } catch (e) {
    notifyError(e, '加载失败');
  } finally {
    loading.value = false;
    firstLoading.value = false;
  }
}

let searchTimer = null;
function onSearchChange() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    // 移动端走无限滚动的 refresh（重置并拉第一页）；桌面走表格远程分页
    if (isMobile.value) mobRefresh();
    else reload(1);
  }, 300);
}

function goCreate() {
  router.push('/rules/create');
}

function goEdit(record) {
  router.push(`/rules/edit/${record.id}`);
}

/* ── 手机卡片交互（第二十九批） ─────────────────────────────────────
   点击整张卡片进编辑页；无 rule:update 权限时改走 /rules/view/:id，
   该路由无权限守卫、页面自动降级为只读（见 RuleEdit.vue）。 */
function openRule(record) {
  router.push(canUpdate.value ? `/rules/edit/${record.id}` : `/rules/view/${record.id}`);
}

/* 卡片列表的精简分页复用表格同一套 pagination / reload（桌面档保留） */
function goPage(page) {
  pagination.current = page;
  reload();
}

/* 删除走独立确认弹窗：n-popconfirm 的浮层会被 .swipe-card 的 overflow 裁掉 */
function askDelete(row) {
  pendingDelete.value = row;
}
function cancelDelete() {
  pendingDelete.value = null;
}
async function confirmDelete() {
  const row = pendingDelete.value;
  pendingDelete.value = null;
  if (row) await handleDelete(row);
}

/* 启停：无 rule:update 权限时开关已禁用，此处再兜一层后端 403（权限可能
   在会话中被管理员改动）。成功与否都刷新列表——失败时让开关回弹到
   服务端的真实状态，避免 UI 停在乐观态。 */
async function handleToggle(record) {
  try {
    await rulesApi.toggle(record.id);
  } catch (e) {
    notifyError(e, '切换启用状态失败');
  }
  if (isMobile.value) mobRefresh();
  else reload();
}

async function handleDelete(record) {
  try {
    await rulesApi.remove(record.id);
    message.success('规则已删除');
  } catch (e) {
    notifyError(e, '删除失败');
  }
  if (isMobile.value) mobRefresh();
  else reload();
}

/** 中点截断的观察目标随档位不同：手机档盯卡片列表容器，桌面盯表格体。
    换档后 v-if 重建 DOM，必须断开旧观察再挂新目标，否则截断永不重测。 */
function attachMeasureObserver() {
  resizeObserver?.disconnect();
  const target = isMobile.value
    ? document.querySelector('.mobile-card-list')
    : (document.querySelector('.rule-table .n-data-table-base-table-body')
      || document.querySelector('.rule-table'));
  if (target && 'ResizeObserver' in window) {
    resizeObserver = new ResizeObserver(debouncedMeasure);
    resizeObserver.observe(target);
  }
}

onMounted(async () => {
  if (isMobile.value) {
    await mobRefresh();
    firstLoading.value = false;
  } else {
    await reload();
  }
  await nextTick();
  measureAndTruncate();
  attachMeasureObserver();
});

/* 视口跨过 767px 断点（第三十七批修复）：表格（rules）与卡片流（mobItems）
   是两套数据模型，此前只在 onMounted 按当时档位拉过一次——换档后另一套
   恒为空，列表看起来「不展示数据」，要切到别的菜单再返回（重新 onMounted）
   才恢复。换档时按新档位重拉（骨架屏过渡）并重建中点截断观察。 */
watch(isMobile, async () => {
  firstLoading.value = true;
  if (isMobile.value) await mobRefresh();
  else await reload();
  firstLoading.value = false;
  await nextTick();
  measureAndTruncate();
  attachMeasureObserver();
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  clearTimeout(measureTimer);
});
</script>

<style>
/* 注意：本页样式不能加 scoped —— 表格单元格经 columns[].render() 渲染，
   vnode 归属于 n-data-table 的渲染上下文，不会携带本组件的 data-v 属性，
   scoped 选择器将全部失配。类名均带页面语义前缀，全局化无泄漏风险。 */
/* 启用状态开关命中区加大，便于触屏操作 */
.rule-table .n-switch {
  min-width: 44px;
}

/* ── 规则名称列：规则编号徽标 + 名称 ───────────────────────────────
   编号取规则自增 id，等宽字体 + 品牌浅底，与名称同行 flex 排布，
   名称列过窄时编号不参与收缩（flex-shrink: 0），名称照常省略号截断。 */
.rule-table .name-cell {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}

.rule-table .name-cell .cell-ellipsis {
  flex: 1 1 auto;
  min-width: 0;
}

.rule-table .rule-no {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  line-height: 18px;
  padding: 0 var(--sp-2);
  border-radius: var(--radius-sm);
  color: var(--brand-700);
  background: var(--bg-selected);
}

/* ── 路径列：完整 URL + 中点截断 + 复制按钮 ─────────────────────────
   匹配路径列展示完整 URL（origin + /mock/mock_api + 规则路径）。
   URL 过长时由 measureAndTruncate() 按「字符中点」截断为 head…tail，
   视觉上首尾各保留一半、中间只有一处省略号；
   CSS 仅做「溢出兜底」——text-overflow: ellipsis 兜住 JS 计算的舍入误差。 */
.path-cell {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  min-width: 0;
  max-width: 440px;  /* 防止超长 URL 把整列撑爆、把其他列挤出屏幕 */
}

.path-url {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;  /* 兜底：JS 计算有舍入，多数情况下多出半字符 */
  white-space: nowrap;
  font-family: var(--font-mono);
  font-size: var(--fs-sm);
  color: var(--text-secondary);
}

/* 复制按钮：平时弱化为三级文字色，悬浮/聚焦时切换品牌色，与链接式操作列区分 */
.path-copy {
  flex-shrink: 0;
  color: var(--text-tertiary);
}

.path-copy:hover,
.path-copy:focus-visible {
  color: var(--brand-600);
}

/* ── 表格信息密度 ────────────────────────────────────────────────────
   size="medium" 下 naive 单元格内边距为 12px 16px 量级，行高约 47px，
   与原 Antd size="middle" 相当。
   不进一步压缩到 size="small"：本表只有 7 列且数据量受分页约束，
   压缩行高带来的「一屏多看几行」收益有限，却会让 switch 与操作按钮
   的触摸目标逼近 WCAG 2.5.5 下限。保持 medium 是密度与可用性的平衡点。

   数值列（方法/响应类型/启用/操作）在 columns 中统一 align:center：
   这些列的内容宽度都远小于列宽，左对齐会形成一片参差的右侧空白，
   居中后各列视觉重心对齐，扫视时更容易定位。

   长文本处理（.cell-ellipsis / .cell-time）定义在
   global.css，与监控页表格共用，避免两处策略漂移。 */

/* 操作列固定在右侧（columns 中 fixed:'right'），
   横向滚动时需要底色遮挡下方内容列。 */
.rule-table .n-data-table-td--fixed-right,
.rule-table .n-data-table-th--fixed-right {
  background: var(--bg-container);
}
</style>
