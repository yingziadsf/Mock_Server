<template>
  <div class="lfv">
    <!-- 工具栏：跳转 / 末尾 / 跟随 / 搜索 -->
    <div class="lfv-toolbar">
      <div class="lfv-toolbar__group">
        <n-input-number
          v-model:value="gotoLine" size="small" :min="1"
          :max="total || 999999999" :show-button="false"
          placeholder="行号" class="lfv-goto" @keyup.enter="jumpToLine()"
        />
        <n-button size="small" secondary @click="jumpToLine()">跳转</n-button>
        <n-button size="small" secondary :loading="tailLoading" @click="jumpToTail">
          末尾
        </n-button>
        <n-button
          size="small" secondary :type="following ? 'primary' : 'default'"
          @click="toggleFollow"
        >
          {{ following ? '跟随中…' : '跟随写入' }}
        </n-button>
      </div>
      <div class="lfv-toolbar__group lfv-toolbar__search">
        <n-input
          v-model:value="query" size="small" clearable
          placeholder="搜索内容（Enter 搜索）" @keyup.enter="doSearch"
        />
        <n-button size="small" secondary :loading="searchLoading" @click="doSearch">
          搜索
        </n-button>
      </div>
      <span class="lfv-toolbar__info">
        {{ total ? `共 ${total.toLocaleString()} 行` : '行数统计中…' }}
      </span>
    </div>

    <!-- 搜索结果面板 -->
    <div v-if="hits.length" class="lfv-hits">
      <div class="lfv-hits__head">
        <span>{{ hitTruncated ? '超过 200 处，仅显示前 200 处' : `找到 ${hits.length} 处` }}</span>
        <n-button text size="tiny" @click="hits = []">关闭</n-button>
      </div>
      <div class="lfv-hits__list">
        <button
          v-for="h in hits" :key="h.line" type="button" class="lfv-hit"
          @click="jumpToLine(h.line)"
        >
          <span class="lfv-hit__no">{{ h.line }}</span>
          <span class="lfv-hit__text">{{ h.text }}</span>
        </button>
      </div>
    </div>

    <!-- 虚拟滚动主体 -->
    <div ref="scrollRef" class="lfv-scroll" @scroll="onScroll">
      <div class="lfv-sizer" :style="{ height: sizerHeight + 'px' }">
        <div
          v-for="row in visibleRows" :key="row.n"
          class="lfv-row" :style="{ top: (row.n - 1) * ROW_H + 'px' }"
        >
          <span class="lfv-row__no">{{ row.n }}</span>
          <span class="lfv-row__text">{{ row.t }}</span>
        </div>
      </div>
      <div v-if="initialLoading" class="lfv-loading">
        <n-spin size="small" />
        <span>正在读取…</span>
      </div>
    </div>
  </div>
</template>

<script setup>
/* 大文件只读查看器：虚拟滚动 + 惰性行区间拉取。
   只渲染可见行（行高固定 20px），行内容按需从后端 /file/lines 取
   （后端有稀疏行索引缓存，翻回已扫区域零扫描）。末尾/跟随走 exec tail
   与增量行拉取，几百 MB 的日志也能秒开末尾。 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { terminalApi } from '@/api';

const props = defineProps({
  tab: { type: Object, required: true },
});

const ROW_H = 20;
const OVERSCAN = 20;

const scrollRef = ref(null);
const total = ref(null);
const gotoLine = ref(1);
const query = ref('');
const hits = ref([]);
const hitTruncated = ref(false);
const following = ref(false);
const initialLoading = ref(true);
const tailLoading = ref(false);
const searchLoading = ref(false);

/* 非响应式行缓存（Map）：version 自增驱动重渲染，避免几万行的响应式开销 */
const cache = new Map();
const version = ref(0);
const firstRow = ref(1);
let viewportRows = 30;
let followTimer = null;
let fetchSeq = 0;

const sizerHeight = computed(() => (total.value || 1) * ROW_H);

const visibleRows = computed(() => {
  version.value; // 依赖：缓存更新后重算
  const rows = [];
  const start = Math.max(1, firstRow.value - 1);
  const end = firstRow.value + viewportRows + 1;
  for (let n = start; n <= end; n++) {
    const t = cache.get(n);
    rows.push({ n, t: t !== undefined ? t : '…' });
  }
  return rows;
});

function fill(lines) {
  lines.forEach((l) => cache.set(l.n, l.t));
  version.value++;
}

async function fetchLines(start, count) {
  const seq = ++fetchSeq;
  const res = await terminalApi.fileLines({
    conn_id: props.tab.connId,
    path: props.tab.path,
    start_line: start,
    count,
    encoding: props.tab.encoding || null,
  });
  if (seq !== fetchSeq) return res;
  fill(res.lines || []);
  if (res.total_lines != null) total.value = res.total_lines;
  return res;
}

/* 把 [start, start+count] 缺失的行一次拉齐（找最大缺失窗口，一次请求） */
async function ensure(start, count) {
  const end = Math.min(start + count - 1, total.value || start + count - 1);
  let missMin = -1;
  let missMax = -1;
  for (let n = start; n <= end; n++) {
    if (!cache.has(n)) {
      if (missMin < 0) missMin = n;
      missMax = n;
    }
  }
  if (missMin < 0) return;
  const COUNT_CAP = 2000;
  const want = Math.min(missMax - missMin + 1, COUNT_CAP);
  try {
    await fetchLines(missMin, want);
  } catch { /* 断连静默：行占位 '…' */ }
  if (cache.size > 400000) cache.clear(); // 防内存涨破（极端翻页）
}

function onScroll() {
  const el = scrollRef.value;
  if (!el) return;
  const first = Math.floor(el.scrollTop / ROW_H) + 1;
  firstRow.value = first;
  ensure(first - OVERSCAN, viewportRows + OVERSCAN * 2);
}

async function jumpToLine(n) {
  const target = Math.max(1, Math.min(Number(n) || 1, total.value || Number(n) || 1));
  if (total.value) {
    scrollRef.value.scrollTop = (target - 1) * ROW_H;
  }
  firstRow.value = target;
  await ensure(target - OVERSCAN, viewportRows + OVERSCAN * 2);
  if (!total.value) {
    // 总行数未知时手动定位（sizer 高度还是占位值）
    scrollRef.value.scrollTop = (target - 1) * ROW_H;
  }
}

async function jumpToTail() {
  tailLoading.value = true;
  try {
    const res = await terminalApi.fileTail({
      conn_id: props.tab.connId, path: props.tab.path, lines: 1000,
      encoding: props.tab.encoding || null,
    });
    fill(res.lines || []);
    if (res.total_lines != null) total.value = res.total_lines;
    if (res.start_line) await jumpToLine(res.start_line);
  } catch { /* 静默 */ } finally {
    tailLoading.value = false;
  }
}

async function doSearch() {
  const q = query.value.trim();
  if (!q) return;
  searchLoading.value = true;
  try {
    const res = await terminalApi.fileSearch({
      conn_id: props.tab.connId, path: props.tab.path, query: q,
      encoding: props.tab.encoding || null,
    });
    hits.value = res.hits || [];
    hitTruncated.value = !!res.truncated;
  } catch (e) { /* 拦截器已弹错误 */ } finally {
    searchLoading.value = false;
  }
}

function toggleFollow() {
  following.value = !following.value;
  if (following.value) {
    followTimer = setInterval(followTick, 2000);
    followTick();
  } else if (followTimer) {
    clearInterval(followTimer);
    followTimer = null;
  }
}

async function followTick() {
  try {
    const base = (total.value || 0) + 1;
    const res = await fetchLines(base, 500);
    if (res.lines && res.lines.length) {
      total.value = res.total_lines != null
        ? res.total_lines
        : base + res.lines.length - 1;
      if (scrollRef.value) scrollRef.value.scrollTop = (total.value || 1) * ROW_H;
    } else if (res.total_lines != null && total.value != null
      && res.total_lines < total.value) {
      // 文件被截断轮转：重置
      cache.clear();
      version.value++;
      total.value = res.total_lines;
      await jumpToLine(1);
    }
  } catch { /* 断连：下轮再试 */ }
}

/* 字符集切换（弹窗选择器 switchEncoding → tab.encoding）：
   清掉行缓存，按新解码口径重拉当前视窗行 */
watch(() => props.tab.encoding, () => {
  cache.clear();
  version.value++;
  ensure(Math.max(1, firstRow.value - OVERSCAN), viewportRows + OVERSCAN * 2);
});

onMounted(async () => {
  viewportRows = Math.max(10, Math.ceil((scrollRef.value?.clientHeight || 600) / ROW_H));
  try {
    const meta = await terminalApi.fileMeta({
      conn_id: props.tab.connId, path: props.tab.path,
    });
    total.value = meta.total_lines;
  } catch { /* wc 失败：按未知行数滚动 */ }
  await ensure(1, viewportRows + OVERSCAN * 2);
  initialLoading.value = false;
});

onBeforeUnmount(() => {
  if (followTimer) clearInterval(followTimer);
});
</script>

<style scoped>
.lfv {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.lfv-toolbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-1) var(--sp-2);
  border-bottom: 1px solid var(--border-split);
  flex-wrap: wrap;
}
.lfv-toolbar__group {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
}
.lfv-goto {
  width: 110px;
}
.lfv-goto :deep(.n-input__input-el) {
  font-family: var(--font-mono);
}
.lfv-toolbar__search {
  flex: 1 1 200px;
  min-width: 180px;
}
.lfv-toolbar__info {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  font-family: var(--font-mono);
  white-space: nowrap;
}
.lfv-hits {
  flex: 0 0 auto;
  max-height: 180px;
  display: flex;
  flex-direction: column;
  border-bottom: 1px solid var(--border-split);
  background: var(--bg-page-alt);
}
.lfv-hits__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 2px var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.lfv-hits__list {
  overflow-y: auto;
  min-height: 0;
}
.lfv-hit {
  display: flex;
  gap: var(--sp-2);
  width: 100%;
  padding: 2px var(--sp-2);
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font-size: var(--fs-xs);
}
.lfv-hit:hover {
  background: var(--bg-hover);
}
.lfv-hit__no {
  flex: 0 0 auto;
  min-width: 56px;
  text-align: right;
  font-family: var(--font-mono);
  color: var(--brand-600);
}
.lfv-hit__text {
  font-family: var(--font-mono);
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.lfv-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  position: relative;
  background: var(--bg-container);
}
.lfv-sizer {
  position: relative;
}
.lfv-row {
  position: absolute;
  left: 0;
  right: 0;
  height: 20px;
  display: flex;
  align-items: center;
  white-space: pre;
}
.lfv-row__no {
  flex: 0 0 auto;
  width: 72px;
  padding-right: 10px;
  text-align: right;
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-tertiary);
  background: var(--bg-container);
  position: sticky;
  left: 0;
  user-select: none;
}
.lfv-row__text {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-primary);
  padding-right: var(--sp-3);
}
.lfv-loading {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-2);
  font-size: var(--fs-sm);
  color: var(--text-tertiary);
  background: var(--bg-container);
}
</style>
