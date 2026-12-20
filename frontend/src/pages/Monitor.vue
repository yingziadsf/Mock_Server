<template>
  <div class="page-view">
    <!-- 顶部统计（第三十七批合并单卡；第三十八批改参考图 banner 轮播样式）：
         窄屏（≤1023）一屏一个指标、底部居中圆点指示（激活长胶囊），
         3 秒自动播放（悬停/按住暂停，prefers-reduced-motion 停播），可手滑；
         宽屏（≥1024）四指标平铺（用户拍板），不显圆点。 -->
    <n-card class="stat-strip" :bordered="false">
      <div
        class="stat-track"
        ref="statTrackRef"
        @pointerenter="statAutoPaused = true"
        @pointerleave="statAutoPaused = false"
        @pointerdown="statAutoPaused = true"
        @scroll.passive="onStatScroll"
      >
        <!-- 首屏用骨架屏占位；后续自动刷新时保留旧值，避免 3 秒一次的闪烁 -->
        <div
          v-for="card in statCards"
          :key="card.key"
          class="stat-item"
          :ref="(el) => setStatRef(card.key, el)"
        >
          <n-skeleton v-if="firstLoading" text width="60%" />
          <template v-else>
            <div :class="['stat-value', `is-${card.severity}`]">{{ card.value }}</div>
            <div class="stat-label">{{ card.label }}</div>
            <div v-if="card.trend" :class="['stat-trend', `is-${card.trend.dir}`]">
              <span class="trend-arrow" aria-hidden="true">{{ card.trend.arrow }}</span>
              <span>{{ card.trend.text }}</span>
            </div>
          </template>
        </div>
      </div>
      <!-- 圆点指示器（窄屏轮播态）：与参考图 banner 同款——激活为长胶囊、
           未激活为短横，横向居中于卡片底部；点击可跳转对应指标 -->
      <div v-if="statCarousel" class="stat-dots">
        <button
          v-for="(card, i) in statCards"
          :key="card.key"
          type="button"
          :class="['stat-dot', { 'is-active': i === statIndex }]"
          :aria-label="`查看${card.label}`"
          @click="statGoTo(i)"
        />
      </div>
    </n-card>

    <n-card class="page-card mobile-plain-card" :bordered="false">
      <!-- 过滤栏：三合一搜索框（第三十三批）。
           路径 / 方法 / 状态码三个筛选合并为一个输入框，按内容智能识别：
           方法名（GET/POST/…）→ method；三位数字（100-599）→ status_code；
           其余文本 → 路径模糊匹配。同一时刻只启用一种，与原三控件 AND 语义等价。
           宽度 356px = 占位描述文案渲染宽 334px + 内边距（第三十七批，
           不再拉满工具栏）；手机档由 .mobile-toolbar 规则改为弹性宽。 -->
      <div class="toolbar mobile-toolbar">
        <n-input
          v-model:value="searchKeyword"
          class="mon-search"
          style="width: 356px"
          placeholder="搜索路径 / 方法 / 状态码（如 GET、404、/api/users）"
          clearable
          @update:value="onSearchInput"
          @keyup.enter="onFilterChange"
          @clear="onFilterChange"
        />
        <div class="spacer"></div>
        <!-- 自动刷新开关：手机档收起（开关移除，定时刷新保持默认开启，
             移动列表靠 refreshLoaded 静默续拉） -->
        <template v-if="!isMobile">
          <span>自动刷新</span>
          <n-switch v-model:value="autoRefresh" @update:value="onAutoRefreshChange" />
        </template>
        <!-- 无 log:delete 权限：按钮禁用，悬停说明缺哪个权限（有权限时组件零包装直出）。
             手机档文字收进 .btn-label（mobile-cards.css 隐藏），只留图标。 -->
        <PermTip :allowed="canClearLog" :text="tip('log:delete')">
          <n-popconfirm :disabled="!canClearLog" @positive-click="handleClear">
            <template #trigger>
              <n-button type="error" secondary class="mtool-icon-btn" :disabled="!canClearLog" title="清空日志">
                <template #icon>
                  <AnimatableIcon><DeleteOutlined /></AnimatableIcon>
                </template>
                <span class="btn-label">清空日志</span>
              </n-button>
            </template>
            确定清空所有日志吗？
          </n-popconfirm>
        </PermTip>
        <n-button class="mtool-icon-btn" title="刷新" @click="reload()">
          <template #icon>
            <AnimatableIcon><ReloadOutlined /></AnimatableIcon>
          </template>
          <span class="btn-label">刷新</span>
        </n-button>
      </div>

      <!-- 请求列表表格
           首屏用骨架屏；后续翻页/刷新沿用表格自带 loading 遮罩，
           因为此时表格里已有内容，骨架屏反而会造成布局跳动。
           行点击打开详情：经 row-props 注入 onClick。 -->
      <n-skeleton v-if="firstLoading" text :repeat="6" />
      <!-- 手机档：日志表格 → 卡片流（第二十九批），点击进全屏详情 -->
      <MobileCardList
        v-else-if="isMobile"
        :items="mobItems"
        :loading="mobLoading"
        :failed="mobFailed"
        :has-more="mobHasMore"
        :show-more="false"
        :actions-width="64"
        empty-text="暂无请求日志"
        :card-label="(row) => '查看 ' + row.method + ' ' + row.path + ' 的请求详情'"
        @activate="openDetail"
        @load-more="onMobLoadMore"
      >
        <template #card="{ item }">
          <div class="mcard">
            <div class="mcard__top">
              <span class="mcard__tag" :class="`mcard__tag--${item.method.toLowerCase()}`">{{ item.method }}</span>
              <span class="mcard__title" :title="item.rule_name || item.path">{{ item.rule_name || '未命中规则' }}</span>
              <span class="mcard__status" :class="{ 'is-err': item.response_status >= 400 }">
                <i class="dot"></i>{{ item.response_status }}
              </span>
            </div>
            <div class="mcard__path"><span class="mcard__path-text">{{ item.path }}</span></div>
            <div class="mcard__meta">
              <span>{{ formatTime(item.timestamp) }}</span>
              <span class="spacer"></span>
              <span>{{ item.duration_ms }} ms</span>
              <span class="mcard__time">{{ item.client_ip || '-' }}</span>
            </div>
          </div>
        </template>
        <template #actions="{ item }">
          <button
            type="button"
            class="swipe-action swipe-action--delete"
            :disabled="!canClearLog"
            :title="!canClearLog ? tip('log:delete') : '删除该日志'"
            aria-label="删除该日志"
            @click="askDelete(item)"
          >删除</button>
        </template>
      </MobileCardList>
      <ProDataTable
        v-else
        :key="tableKey"
        class="log-table"
        :columns="mergedColumns"
        :data="logs"
        :loading="loading && !firstLoading"
        :pagination="paginationProp"
        :scroll-x="scrollX"
        :table-layout="tableLayout"
        :scrollbar-props="scrollbarProps"
        :on-unstable-column-resize="onColumnResize"
        remote
        :row-key="(row) => row.id"
        :row-props="rowProps"
        size="medium"
        striped
        @dblclick="resetColumnWidths"
      />
    </n-card>

    <!-- 删除二次确认（手机档左滑操作） -->
    <n-modal
      preset="dialog"
      :show="!!pendingDelete"
      :style="{ maxWidth: '92vw' }"
      title="删除日志"
      positive-text="删除"
      negative-text="取消"
      @update:show="(v) => { if (!v) cancelDelete(); }"
      @positive-click="confirmDelete"
    >
      <span v-if="pendingDelete">确定删除 {{ formatTime(pendingDelete.timestamp) }} 的这条请求日志吗？</span>
    </n-modal>

    <!-- 详情抽屉：从右侧滑出，占屏 2/3；上部请求概要，下部报文页签
         （segment 页签 + 单 Monaco 编辑器占满剩余高度）。 -->
    <n-drawer v-model:show="detailVisible" placement="right" :width="drawerWidth">
      <n-drawer-content title="请求详情" closable>
        <template v-if="current">
          <div class="detail-wrap">
          <!-- 请求概要：紧凑网格，键值平铺 -->
          <div class="detail-grid">
            <div class="detail-cell">
              <span class="detail-cell__label">方法</span>
              <span class="detail-cell__value">{{ current.method }}</span>
            </div>
            <div class="detail-cell">
              <span class="detail-cell__label">状态码</span>
              <span class="detail-cell__value">
                <span :class="['status-badge', current.response_status < 400 ? 'is-ok' : 'is-err']">
                  <span class="dot"></span>{{ current.response_status }}
                </span>
              </span>
            </div>
            <div class="detail-cell">
              <span class="detail-cell__label">耗时</span>
              <span class="detail-cell__value detail-cell__value--mono">{{ current.duration_ms }} ms</span>
            </div>
            <div class="detail-cell">
              <span class="detail-cell__label">客户端 IP</span>
              <span class="detail-cell__value detail-cell__value--mono">{{ current.client_ip || '-' }}</span>
            </div>
            <div class="detail-cell detail-cell--full">
              <span class="detail-cell__label">路径</span>
              <span class="detail-cell__value detail-cell__value--mono detail-cell__value--break">{{ current.path }}</span>
            </div>
            <div class="detail-cell detail-cell--full">
              <span class="detail-cell__label">查询参数</span>
              <span class="detail-cell__value detail-cell__value--mono detail-cell__value--break">{{ current.query_string || '-' }}</span>
            </div>
            <div class="detail-cell detail-cell--full">
              <span class="detail-cell__label">命中规则</span>
              <span class="detail-cell__value">{{ current.rule_name || '-' }}<span v-if="current.matched_rule_id" class="detail-cell__sub">#{{ current.matched_rule_id }}</span></span>
            </div>
            <div class="detail-cell detail-cell--full">
              <span class="detail-cell__label">时间</span>
              <span class="detail-cell__value detail-cell__value--mono">{{ formatTime(current.timestamp) }}</span>
            </div>
          </div>
          <!-- 报文页签区（与脚本测试弹窗同款 segment 页签）：请求头 / 请求体 /
               响应头 / 响应体 / 脚本 print 输出 / 原始报文，单 Monaco 实例复用 -->
          <div class="detail-tabs-wrap">
            <n-tabs
              v-model:value="detailTab"
              type="segment"
              size="small"
              class="detail-tabs"
              animated
            >
              <n-tab name="headers">请求头</n-tab>
              <n-tab name="body">请求体</n-tab>
              <n-tab name="resp_headers">响应头</n-tab>
              <n-tab name="resp_body">响应体</n-tab>
              <n-tab name="print">脚本 print 输出</n-tab>
              <n-tab name="raw">原始报文</n-tab>
            </n-tabs>
            <div class="detail-editor-frame">
              <n-skeleton v-if="detailLoading" text :repeat="8" />
              <MonacoWrapper
                v-else
                :model-value="detailContent"
                :language="detailLanguage"
                auto-language
                height="100%"
                read-only
              />
            </div>
          </div>
          </div>
        </template>
      </n-drawer-content>
    </n-drawer>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, nextTick, watch, h } from 'vue';
import { animate, stagger } from '@motionone/dom';
import { NButton, NPopconfirm, NTab, NTabs, NTag } from 'naive-ui';
import { DeleteOutlined, ReloadOutlined } from '@vicons/antd';
import { ProDataTable } from 'pro-naive-ui';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { usePermission, wrapDisabled } from '@/utils/permission';
import AnimatableIcon from '@/components/AnimatableIcon.vue';
import MonacoWrapper from '@/editor/MonacoWrapper.vue';
import { useResizableColumns } from '@/composables/useResizableColumns';
import { PermTip } from '@/components/PermTip';
import { logsApi, settingsApi } from '@/api';
import { useViewport } from '@/composables/useViewport';
import { useInfiniteMobile } from '@/composables/useInfiniteMobile';
import MobileCardList from '@/components/MobileCardList.vue';

/* 清空日志 = log:delete 操作；无权限时按钮禁用并提示缺失的权限（第十七批） */
const { can, tip } = usePermission();
const canClearLog = can('log:delete');
const loading = ref(false);
/** 仅首次加载为 true，用于决定是否显示骨架屏 */
const firstLoading = ref(true);
const logs = ref([]);
const stats = ref({ total_requests: 0, avg_duration_ms: 0, error_rate: 0, qps: 0 });
const autoRefresh = ref(true);
let timer = null;

const filters = reactive({ path: '', method: null, status_code: null });
const pagination = reactive({ current: 1, pageSize: 20, total: 0 });

const detailVisible = ref(false);
const current = ref(null);
const pendingDelete = ref(null);

/* 手机档走卡片流；断点口径与 useViewport / layout-mobile.css 一致（≤767 / ≤1023）。
   详情抽屉在手机档改为全屏，避免 375px 下报文页签被挤成一行放不下。 */
/* 第三十一批：断点全部走 useViewport 单例，不再自维护 innerWidth + resize */
/* 第三十二批：移动端日志列表改为无限滚动 */
const { isMobile, isTablet } = useViewport();
const drawerWidth = computed(() =>
  isMobile.value ? '100%' : (isTablet.value ? '94vw' : '66.67vw')
);

const {
  items: mobItems, loading: mobLoading, failed: mobFailed, hasMore: mobHasMore,
  loadMore: mobLoadMore, refresh: mobRefresh, refreshLoaded: mobRefreshLoaded,
} = useInfiniteMobile(
  (page, size) => {
    const params = { page, size };
    if (filters.path) params.path = filters.path;
    if (filters.method) params.method = filters.method;
    if (filters.status_code) params.status_code = filters.status_code;
    // 移动档统计此前恒为 0（只有桌面 reload() 才拉 /logs/stats）；
    // 现在列表拉取时并联统计，首屏 / 无限滚动 / 自动刷新三条路径全部覆盖。
    return Promise.all([logsApi.list(params), logsApi.stats()]).then(([logData, statData]) => {
      stats.value = statData;
      const snap = pickSnapshot(statData);
      if (snap) persistSeenStats(snap);
      return logData;
    });
  },
  (e) => notifyError(e, '加载失败')
);
function onMobLoadMore() { mobFailed.value = false; mobLoadMore(); }

const statRefs = {};
function setStatRef(key, el) {
  if (el) statRefs[key] = el;
}

/* 统计卡片阈值（可按实际压测口径调整）
   - 平均耗时：>800ms 视为「差」，>300ms 视为「需关注」
   - 错误率：>=5% 视为「差」，>0 视为「需关注」
   阈值集中在此处，便于未来做成可配置项。 */
const THRESHOLDS = {
  avgDurationMs: { warn: 300, danger: 800 },
  errorRate: { warn: 0, danger: 0.05 },
};

/** 按阈值把数值映射为语义等级：ok / warn / danger */
function severityOf(value, { warn, danger }) {
  if (value >= danger) return 'danger';
  if (value > warn) return 'warn';
  return 'ok';
}

/* 「上次」快照：与上一次查看本页面时的统计值做环比。
   - sessionStorage 固化本次会话的比对基准：F5 刷新、菜单重进均不重置，
     避免刷新后基准退化为「几秒前的上一次轮询」而全部显示持平；
   - localStorage 记录最近一次展示的值，跨会话/跨标签页作为下一次的「上次」。
   后端 /logs/stats 不返回时序数据，上次查看快照是唯一可比基准；
   没有任何历史快照时（首次使用）不显示环比，而不是与初始 0 值做假比对。 */
const SESSION_BASELINE_KEY = 'mock_server_monitor_baseline';
const LAST_STATS_KEY = 'mock_server_monitor_last_stats';
const SNAPSHOT_KEYS = ['total_requests', 'avg_duration_ms', 'error_rate', 'qps'];

/** 从任意对象提取合法的四指标快照；缺字段或非数值返回 null */
function pickSnapshot(source) {
  if (!source || typeof source !== 'object') return null;
  const snap = {};
  for (const key of SNAPSHOT_KEYS) {
    const value = Number(source[key]);
    if (!Number.isFinite(value)) return null;
    snap[key] = value;
  }
  return snap;
}

/** 读取本次会话的比对基准；首次进入会话时从 localStorage 继承上次快照并固化 */
function loadSessionBaseline() {
  try {
    const raw = sessionStorage.getItem(SESSION_BASELINE_KEY);
    if (raw !== null) return pickSnapshot(JSON.parse(raw));
    const last = pickSnapshot(JSON.parse(localStorage.getItem(LAST_STATS_KEY) || 'null'));
    sessionStorage.setItem(SESSION_BASELINE_KEY, JSON.stringify(last));
    return last;
  } catch (e) {
    return null;
  }
}

/** 记住刚展示的统计值，供下一次查看时作为「上次」 */
function persistSeenStats(snapshot) {
  try {
    localStorage.setItem(LAST_STATS_KEY, JSON.stringify(snapshot));
  } catch (e) {
    /* 存储不可用时静默降级：仅失去环比，不影响数据展示 */
  }
}

const prevStats = ref(loadSessionBaseline());

/** 生成趋势指示；首次加载或无可比数据时返回 null（不显示） */
function buildTrend(current, previous, { higherIsWorse = true, unit = '' } = {}) {
  if (previous === null || previous === undefined) return null;
  const delta = current - previous;
  // 变化幅度小于 1% 视为持平，避免数值抖动导致箭头频繁闪烁
  const base = Math.abs(previous) || 1;
  if (Math.abs(delta) / base < 0.01) {
    return { dir: 'flat', arrow: '—', text: '与上次持平' };
  }
  const rising = delta > 0;
  const dir = (rising === higherIsWorse) ? 'up' : 'down';
  const arrow = rising ? '↑' : '↓';
  const pct = (Math.abs(delta) / base) * 100;
  const shown = pct >= 100 ? '>100' : pct.toFixed(pct < 10 ? 1 : 0);
  return { dir, arrow, text: `较上次 ${shown}%${unit}` };
}

const statCards = computed(() => {
  const s = stats.value;
  const p = prevStats.value;
  return [
    {
      key: 'total',
      label: '总请求数',
      value: s.total_requests,
      severity: 'neutral',
      trend: buildTrend(s.total_requests, p?.total_requests, { higherIsWorse: false }),
    },
    {
      key: 'avg',
      label: '平均耗时',
      value: `${s.avg_duration_ms} ms`,
      severity: severityOf(s.avg_duration_ms, THRESHOLDS.avgDurationMs),
      trend: buildTrend(s.avg_duration_ms, p?.avg_duration_ms),
    },
    {
      key: 'err',
      label: '错误率',
      value: `${(s.error_rate * 100).toFixed(1)}%`,
      severity: severityOf(s.error_rate, THRESHOLDS.errorRate),
      trend: buildTrend(s.error_rate, p?.error_rate),
    },
    {
      key: 'qps',
      label: '当前 QPS',
      value: s.qps,
      severity: 'neutral',
      trend: buildTrend(s.qps, p?.qps, { higherIsWorse: false }),
    },
  ];
});

/* ── 统计轨道自动轮播（第三十七批建，第三十八批改 banner 样式）──────
   窄屏（≤1023）= 轮播态：一屏一个指标 + 底部圆点指示，3 秒一档自动播放，
   滚到末尾回第 0 档；悬停 / 按住暂停；prefers-reduced-motion 时彻底不播。
   宽屏（≥1024）四指标平铺无溢出，定时器空转不滚、圆点不渲染。 */
const statTrackRef = ref(null);
const statAutoPaused = ref(false);
const statIndex = ref(0);
let statAutoTimer = null;

/* 轮播态 = 手机/平板档（≤1023），与 CSS @media (max-width: 1023px) 同源口径 */
const statCarousel = computed(() => isMobile.value || isTablet.value);

function statItems() {
  const el = statTrackRef.value;
  return el ? [...el.querySelectorAll('.stat-item')] : [];
}

function statGoTo(i) {
  const items = statItems();
  if (!items.length) return;
  const n = items.length;
  const idx = ((i % n) + n) % n;
  const el = statTrackRef.value;
  el.scrollTo({ left: idx * items[0].offsetWidth, behavior: 'smooth' });
  statIndex.value = idx;
}

/* 手滑/程序滚动都会走这里：按 scrollLeft 对齐最近一档，圆点跟手 */
function onStatScroll() {
  if (!statCarousel.value) return;
  const items = statItems();
  if (!items.length) return;
  const w = items[0].offsetWidth || 1;
  const idx = Math.min(items.length - 1, Math.max(0, Math.round(statTrackRef.value.scrollLeft / w)));
  if (idx !== statIndex.value) statIndex.value = idx;
}

function statAdvance() {
  if (!statCarousel.value) return;
  statGoTo(statIndex.value + 1);
}

function startStatAuto() {
  stopStatAuto();
  if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  statAutoTimer = setInterval(() => {
    if (!statAutoPaused.value) statAdvance();
  }, 3000);
}

function stopStatAuto() {
  if (statAutoTimer) {
    clearInterval(statAutoTimer);
    statAutoTimer = null;
  }
}

/* 列宽策略与规则表一致：定宽列只放取值域有限的字段，
   主列（路径）吃掉剩余宽度并设 min-width 保底。
   时间列用等宽数字，避免逐行刷新时列内宽度跳动。 */
const columns = [
  {
    title: '时间',
    key: 'timestamp',
    width: 180,
    minWidth: 140,
    resizable: true,
    render: (row) => h('span', { class: 'cell-time' }, formatTime(row.timestamp)),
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
    title: '规则名称',
    key: 'rule_name',
    minWidth: 140,
    resizable: true,
    render: (row) =>
      h('span', { class: 'cell-ellipsis', title: row.rule_name || '' }, row.rule_name || '-'),
  },
  {
    title: '路径',
    key: 'path',
    minWidth: 200,
    resizable: true,
    render: (row) =>
      h('span', { class: 'cell-ellipsis cell-path', title: row.path }, row.path),
  },
  {
    title: '客户端 IP',
    key: 'client_ip',
    width: 140,
    minWidth: 110,
    resizable: true,
    render: (row) => h('span', { class: 'cell-mono' }, row.client_ip || '-'),
  },
  {
    title: '耗时',
    key: 'duration_ms',
    width: 100,
    minWidth: 80,
    resizable: true,
    align: 'right',
    render: (row) => h('span', { class: 'cell-time' }, `${row.duration_ms} ms`),
  },
  {
    title: '状态码',
    key: 'response_status',
    width: 100,
    minWidth: 70,
    resizable: true,
    align: 'center',
    render: (row) =>
      h('span', { class: ['status-badge', row.response_status < 400 ? 'is-ok' : 'is-err'] }, [
        h('span', { class: 'dot' }),
        String(row.response_status),
      ]),
  },
  {
    title: '操作',
    key: 'op',
    width: 80,
    minWidth: 70,
    align: 'center',
    render: (row) =>
      /* render 生成的 DOM 无 data-v，样式见下方非 scoped 区。
         外层 span 拦截点击冒泡：避免点删除时触发行点击打开详情。 */
      h('span', { class: 'op-cell', onClick: (e) => e.stopPropagation() }, [
        h(
          NPopconfirm,
          { onPositiveClick: () => handleDelete(row) },
          {
            trigger: () => wrapDisabled(
              !canClearLog.value,
              h(
                NButton,
                { text: true, type: 'error', size: 'small', disabled: !canClearLog.value },
                { default: () => '删除' }
              )
            ),
            default: () => `确定删除这条 ${formatTime(row.timestamp)} 的日志吗？`,
          }
        ),
      ]),
  },
];

/* ── 列宽拖动治理（第二十四批，见 composables/useResizableColumns.js）───
   拖动某列时其他列宽度保持不动；总宽超出容器时出现横向滚动条。 */
const {
  mergedColumns,
  scrollX,
  tableLayout,
  scrollbarProps,
  tableKey,
  onColumnResize,
  resetColumnWidths,
} = useResizableColumns(columns, { minScrollX: 1020 });

/** 时间列：后端返回 ISO 串，此处做窄列友好化 */
function formatTime(value) {
  if (!value) return '-';
  return String(value).replace('T', ' ').slice(0, 19);
}

/** Antd 语义色 → naive tag 类型 */
function methodType(m) {
  return { GET: 'primary', POST: 'success', PUT: 'warning', DELETE: 'error', PATCH: 'info' }[m] || 'default';
}

function pretty(obj) {
  if (!obj) return '-';
  try {
    return JSON.stringify(obj, null, 2);
  } catch {
    return String(obj);
  }
}

function prettyText(text) {
  if (!text) return '-';
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

/* 详情弹窗：五个内容区的编辑器文本（头/体格式化 + 语言嗅探） */
const requestHeadersText = computed(() => pretty(current.value?.request_headers));
const responseHeadersText = computed(() => pretty(current.value?.response_headers));
const requestBodyText = computed(() => prettyText(current.value?.request_body));
const responseBodyText = computed(() => prettyText(current.value?.response_body));

/** 请求/响应体语言：合法 JSON 用 json 高亮，其余 plaintext */
function bodyLang(text) {
  if (!text) return 'plaintext';
  try {
    JSON.parse(text);
    return 'json';
  } catch {
    return 'plaintext';
  }
}

/* 详情弹窗：脚本 print 输出（字符串数组逐行拼接；无数据时占位） */
const printOutputText = computed(() => {
  const lines = current.value?.script_print_output;
  if (!Array.isArray(lines) || lines.length === 0) return '（无 print 输出）';
  return lines.join('\n');
});

/* 详情弹窗：原始报文 = 完整原始请求（请求行 + 请求头 + 空行 + 请求体）。
   日志未存原始文本，用已有字段还原 HTTP/1.1 报文格式。 */
const rawRequestText = computed(() => {
  const c = current.value;
  if (!c) return '';
  let headers = c.request_headers;
  if (typeof headers === 'string') {
    try { headers = JSON.parse(headers); } catch { headers = null; }
  }
  const target = c.path + (c.query_string ? '?' + c.query_string : '');
  const lines = [`${c.method || ''} ${target || ''} HTTP/1.1`];
  if (headers && typeof headers === 'object') {
    for (const [k, v] of Object.entries(headers)) {
      lines.push(`${k}: ${Array.isArray(v) ? v.join(', ') : v}`);
    }
  }
  lines.push('');
  lines.push(c.request_body || '');
  return lines.join('\n');
});

/* 详情弹窗：报文页签（segment 页签 + 单 Monaco 实例复用） */
const detailTab = ref('headers');
const detailContent = computed(() => ({
  headers: requestHeadersText.value,
  body: requestBodyText.value,
  resp_headers: responseHeadersText.value,
  resp_body: responseBodyText.value,
  print: printOutputText.value,
  raw: rawRequestText.value,
}[detailTab.value] || ''));

/** 页签语言：请求/响应体按 JSON 嗅探，请求/响应头格式化后为 JSON，其余纯文本 */
const detailLanguage = computed(() => {
  if (detailTab.value === 'body') return bodyLang(current.value?.request_body);
  if (detailTab.value === 'resp_body') return bodyLang(current.value?.response_body);
  if (detailTab.value === 'headers') return current.value?.request_headers ? 'json' : 'plaintext';
  if (detailTab.value === 'resp_headers') return current.value?.response_headers ? 'json' : 'plaintext';
  return 'plaintext';
});

/* naive 远程分页：页码/页大小变化经回调驱动 reload */
const paginationProp = computed(() => ({
  page: pagination.current,
  pageSize: pagination.pageSize,
  itemCount: pagination.total,
  showSizePicker: true,
  pageSizes: [20, 50, 100],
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
    const params = { page: pagination.current, size: pagination.pageSize };
    if (filters.path) params.path = filters.path;
    if (filters.method) params.method = filters.method;
    if (filters.status_code) params.status_code = filters.status_code;
    const [logData, statData] = await Promise.all([logsApi.list(params), logsApi.stats()]);
    logs.value = logData.items;
    pagination.total = logData.total;
    stats.value = statData;
    // 记住当前展示值作为「上次」，供下次查看时环比；
    // 本次会话内比对基准保持不变（见 loadSessionBaseline）。
    const snapshot = pickSnapshot(statData);
    if (snapshot) persistSeenStats(snapshot);
  } catch (e) {
    notifyError(e, '加载失败');
  } finally {
    loading.value = false;
    firstLoading.value = false;
  }
}

/** 整行可点：点击打开详情弹窗（表格行与手机卡片共用同一入口）。
    列表行只带轻量字段（性能瘦身），报文内容按 id 异步拉详情接口；
    抽屉立即打开（概要字段列表里已有），报文页签区加载中显骨架屏。 */
const detailLoading = ref(false);
let detailSeq = 0;
async function openDetail(row) {
  current.value = row;
  detailVisible.value = true;
  const seq = ++detailSeq;
  detailLoading.value = true;
  try {
    const full = await logsApi.get(row.id);
    if (seq === detailSeq) current.value = full;
  } catch (e) {
    if (seq === detailSeq) notifyError(e, '加载请求详情失败');
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}
function rowProps(row) {
  return {
    style: { cursor: 'pointer' },
    onClick: () => openDetail(row),
  };
}

/* ── 三合一搜索（第三十三批）────────────────────────────────────────
   输入框内容按优先级解析为单一过滤条件，与原三个控件各自独立时的
   AND 语义等价（同一时刻只启用一种）：
     1. 整串是 HTTP 方法名（大小写不敏感）→ method；
     2. 整串是三位数字 100-599 → status_code；
     3. 其余 → path 模糊匹配。
   输入防抖 300ms；回车 / 清除按钮立即触发。 */
const searchKeyword = ref('');
function applySearchFilter() {
  const kw = searchKeyword.value.trim();
  const upper = kw.toUpperCase();
  if (/^(GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)$/.test(upper)) {
    filters.method = upper;
    filters.path = '';
    filters.status_code = null;
  } else if (/^\d{3}$/.test(kw) && Number(kw) >= 100 && Number(kw) <= 599) {
    filters.status_code = Number(kw);
    filters.path = '';
    filters.method = null;
  } else {
    filters.path = kw;
    filters.method = null;
    filters.status_code = null;
  }
}
let filterTimer = null;
function onSearchInput() {
  clearTimeout(filterTimer);
  filterTimer = setTimeout(onFilterChange, 300);
}
function onFilterChange() {
  clearTimeout(filterTimer);
  applySearchFilter();
  // 移动端无限滚动：重置并拉第一页；桌面走表格远程分页
  if (isMobile.value) mobRefresh();
  else reload(1);
}
function askDelete(row) { pendingDelete.value = row; }
function cancelDelete() { pendingDelete.value = null; }
async function confirmDelete() {
  const row = pendingDelete.value;
  pendingDelete.value = null;
  if (row) await handleDelete(row);
}

/* 统一刷新入口：移动端重置无限滚动列表，桌面替换当前页（保留分页位置）。
   自动刷新定时器与清空日志都走这里。 */
function refreshData() {
  if (isMobile.value) mobRefresh();
  else reload();
}

/* 清空日志：无 log:delete 权限时按钮已禁用，此处兜底后端 403。
   失败时也要刷新，让列表与统计回到服务端真实状态。 */
async function handleClear() {
  try {
    await logsApi.clear();
    message.success('日志已清空');
  } catch (e) {
    notifyError(e, '清空日志失败');
  }
  refreshData();
}

/* 删除单条日志：与清空同属 log:delete 权限。
   桌面当前页删空且不在第一页时回退一页，避免停留在空页。 */
async function handleDelete(row) {
  try {
    await logsApi.remove(row.id);
    message.success('日志已删除');
    if (!isMobile.value && logs.value.length <= 1 && pagination.current > 1) {
      pagination.current -= 1;
    }
  } catch (e) {
    notifyError(e, '删除日志失败');
  }
  refreshData();
}

function onAutoRefreshChange(checked) {
  if (checked) { startTimer(); }
  else { stopTimer(); }
}

/* 自动刷新间隔：默认 3 秒，可由系统设置（monitor_refresh_interval）覆盖。
   挂载时异步读取，读到后若自动刷新已开启则按新间隔重启定时器。 */
const refreshIntervalMs = ref(3000);

function startTimer() {
  stopTimer();
  timer = setInterval(() => {
    // 桌面：替换当前页；移动：仅重拉已加载窗口（保持滚动位置，新日志滑到底再取）
    if (isMobile.value) mobRefreshLoaded();
    else reload();
  }, refreshIntervalMs.value);
}

function stopTimer() {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
}

onMounted(async () => {
  // 读取系统设置中的刷新间隔（失败静默，保持默认 3 秒）
  settingsApi
    .get()
    .then((s) => {
      const sec = Number(s.monitor_refresh_interval);
      if (Number.isFinite(sec) && sec >= 1 && sec <= 60) {
        refreshIntervalMs.value = sec * 1000;
        if (autoRefresh.value) startTimer();
      }
    })
    .catch(() => {});
  // 移动端走无限滚动首屏加载，桌面走表格远程分页
  if (isMobile.value) {
    await mobRefresh();
    firstLoading.value = false;
  } else {
    await reload();
  }
  // 等 DOM 完成一次更新：reload()/mobRefresh() 中把 firstLoading 置为 false 后，
  // 统计卡片会从骨架屏切换为真实内容，此处需等新内容渲染完再取元素。
  await nextTick();
  const els = Object.values(statRefs).map((el) => el?.$el || el).filter(Boolean);
  if (els.length) {
    animate(els, { opacity: [0, 1], y: [20, 0] }, { duration: 0.25, delay: stagger(0.05), easing: 'ease-in-out' });
  }
  if (autoRefresh.value) startTimer();
  startStatAuto();
});

/* 视口跨过 767px 断点（第三十七批修复）：表格与卡片流是两套数据模型
   （logs / mobItems），切换前只在 onMounted 按当时档位拉过一次，
   换档后另一套恒为空——必须按新档位重新拉取，否则列表一直空白。 */
watch(isMobile, async () => {
  firstLoading.value = true;
  if (isMobile.value) await mobRefresh();
  else await reload();
  firstLoading.value = false;
});

onBeforeUnmount(() => {
  stopTimer();
  stopStatAuto();
});
</script>

<style>
/* 注意：本页样式不能加 scoped —— 表格状态码徽标经 columns[].render() 渲染，
   vnode 归属于 n-data-table 的渲染上下文，不携带本组件 data-v 属性，
   scoped 选择器会失配。类名均带页面语义，全局化无泄漏风险。 */
/* 统计条（第三十七批合并单卡，第三十八批改参考图 banner 轮播样式）：
   宽屏 ≥1024：flex:1 四列平铺全展示；≤1023：一屏一个指标 + 底部圆点指示，
   scroll-snap mandatory 吸附 + JS 自动轮播（见 statGoTo/statAdvance）。 */
.stat-strip {
  border-radius: var(--radius-lg);
}
.stat-track {
  display: flex;
  gap: var(--sp-4);
  overflow-x: auto;
  scroll-snap-type: x proximity;
  scrollbar-width: none;
}
.stat-track::-webkit-scrollbar {
  display: none;
}
.stat-item {
  flex: 1 1 0;
  min-width: 0;
  text-align: center;
  scroll-snap-align: start;
}
/* 窄屏（≤1023）banner 轮播态：条目铺满整屏宽度、零间隙 mandatory 吸附；
   数值放大到 banner 观感（手机档原 --fs-2xl 的 !important 规则不再需要） */
@media (max-width: 1023px) {
  .stat-track {
    gap: 0;
    scroll-snap-type: x mandatory;
  }
  .stat-item {
    flex: 0 0 100%;
    min-width: 0;
    max-width: none;
    scroll-snap-align: center;
    /* content-box 下 flex-basis:100% 不含内边距会溢出轨道（实测 303→335），
       border-box 保证一屏一个指标严格贴轨 */
    box-sizing: border-box;
    padding: var(--sp-2) var(--sp-4) var(--sp-1);
  }
  .stat-value {
    font-size: var(--fs-3xl);
    line-height: 1.25;
  }
}
/* 圆点指示器（仅窄屏轮播态渲染）：横向居中于卡片底部。
   形态对齐参考图「● — —」——激活为品牌色长胶囊，未激活为弱化短横。 */
.stat-dots {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding-top: var(--sp-2);
}
.stat-dot {
  appearance: none;
  border: none;
  padding: 0;
  width: 10px;
  height: 3px;
  border-radius: 999px;
  background: var(--text-tertiary);
  opacity: .45;
  cursor: pointer;
  transition: width .25s ease, height .25s ease, opacity .25s ease, background .25s ease;
}
.stat-dot.is-active {
  width: 20px;
  height: 4px;
  opacity: 1;
  background: var(--brand-600);
}

/* 状态码徽标：浅底 + 深色文字，对比度 5.59:1 / 5.57:1，满足 WCAG AA。
   相比纯彩色文字，色块面积更大，低视力用户更易识别，也便于快速扫读。 */
.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-xs);
  font-weight: 600;
  font-family: var(--font-mono);
  padding: 2px 10px;
  border-radius: 999px;
  line-height: 1.6;
}
.status-badge .dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  flex: none;
}
.status-badge.is-ok {
  background: var(--success-bg);
  color: var(--success-text);
  border: 1px solid var(--success-border);
}
.status-badge.is-err {
  background: var(--error-bg);
  color: var(--error-text);
  border: 1px solid var(--error-border);
}

/* 统计数值按语义着色：中性指标用品牌色，健康度指标按阈值切换。
   所有取值均来自 tokens.css，且在白底/深底两套主题下都满足 WCAG AA。 */
.stat-value.is-neutral { color: var(--stat-neutral); }
.stat-value.is-ok      { color: var(--stat-ok); }
.stat-value.is-warn    { color: var(--stat-warn); }
.stat-value.is-danger  { color: var(--stat-danger); }

/* 趋势指示条：紧贴数值下方，字号更小、字重更轻，避免与主数值争夺注意力 */
.stat-trend {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 4px;
  font-size: var(--fs-xs);
  line-height: 1.4;
}
.stat-trend .trend-arrow {
  font-family: var(--font-mono);
  font-weight: 700;
}
/* up = 变差（红），down = 变好（绿）。对「越大越好」的指标，
   方向语义已在 buildTrend 中通过 higherIsWorse 翻转，故此处只用颜色语义。 */
.stat-trend.is-up   { color: var(--trend-up); }
.stat-trend.is-down { color: var(--trend-down); }
.stat-trend.is-flat { color: var(--trend-flat); }

/* 手机档趋势条压一档字号；数值字号已由 ≤1023 轮播态统一放大到 --fs-3xl，
   不再需要旧的 --fs-2xl !important 规则（会压过轮播态字号） */
@media (max-width: 767px) {
  .stat-trend {
    font-size: 11px;
  }
}

/* 表格操作列（render 生成，无 data-v，须放在非 scoped 区） */
.op-cell {
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
/* 表格 IP 列等宽字体 */
.cell-mono {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-secondary);
}

/* ── 详情抽屉（右侧滑出，占屏 2/3）──
   概要 + 报文页签整体填满抽屉内容区，编辑器占满页签区剩余高度。
   height:100% 提供定高（滚动容器高度确定），flex:1 才有剩余空间可分。 */
.detail-wrap {
  display: flex;
  flex-direction: column;
  gap: 16px;
  height: 100%;
}

/* 请求概要网格：紧凑键值平铺，替代旧的 n-descriptions 边框表 */
.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 1px;
  background: var(--border-split);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.detail-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 12px;
  background: var(--bg-container);
}
.detail-cell--full {
  grid-column: 1 / -1;
}
.detail-cell__label {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  font-weight: 500;
}
.detail-cell__value {
  font-size: var(--fs-sm);
  color: var(--text-primary);
  font-weight: 600;
  line-height: 1.5;
}
.detail-cell__value--mono {
  font-family: var(--font-mono);
  font-weight: 500;
}
.detail-cell__value--break {
  word-break: break-all;
}
.detail-cell__sub {
  margin-left: 6px;
  font-size: var(--fs-xs);
  font-weight: 400;
  color: var(--text-tertiary);
  font-family: var(--font-mono);
}

/* 报文页签区：segment 页签 + Monaco 撑满剩余高度（与脚本测试弹窗同规格） */
.detail-tabs-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
  min-height: 0;
}
.detail-tabs {
  flex-shrink: 0;
}
/* Monaco 外框：flex:1 撑满剩余高度，min-height 保证窄高窗口下编辑器可见
   （不足时抽屉内容区整体滚动兜底） */
.detail-editor-frame {
  flex: 1;
  min-height: 180px;
  display: flex;
}
</style>
