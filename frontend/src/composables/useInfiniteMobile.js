/* ══════════════════════════════════════════════════════════════════
   移动端无限滚动组合式 · 第三十二批

   用途：移动端列表不再分页（无上一页/下一页导航），改为「滑到底自动加载更多」。
   把「按页拉取 + 累积追加」的逻辑从各页面抽出来，Rules / Monitor / Users
   三页的移动分支共用同一套语义，避免三处各写一遍且行为漂移。

   约定：
   - fetchPage(page, size) 必须返回 { items: [...], total: number }，与后端
     list_rules / list_logs / list_users 的返回结构一致（total 用于判断是否还有更多）。
   - hasMore = 已加载条数 < total；触底时父级监听 load-more 事件调用 loadMore()。
   - 首屏 / 筛选变化走 refresh()（重置并拉第一页）；自动刷新走 refreshLoaded()
     （仅重拉已加载窗口，保持滚动位置）。
   - 失败不抛出：置 failed=true 并回调 onError，停止自动重试（避免联网失败时狂刷接口）；
     用户点 sentinel 的「重试」会清 failed 再拉一次。
   - 并发保护：inflight 标记防止 IntersectionObserver 在一次加载未完成前重复触发。
   ══════════════════════════════════════════════════════════════════ */
import { ref, computed } from 'vue';

export function useInfiniteMobile(fetchPage, onError) {
  const items = ref([]);
  const current = ref(1);
  const pageSize = ref(50); // 单页批量拉取，减少触底请求的往返次数（后端 size 上限 200）
  const total = ref(0);
  const loading = ref(false);
  const failed = ref(false);
  /* 首屏是否已拉取：用于区分「尚未加载（total 未知，应允许首拉）」与
     「拉取后确实为空（total=0，不应死循环续拉）」。 */
  const loaded = ref(false);
  const hasMore = computed(() => !failed.value && (!loaded.value || items.value.length < total.value));

  let inflight = false;

  async function loadMore() {
    if (inflight || loading.value || failed.value) return;
    // 已拉取且已到末页（已加载条数 ≥ 总数）则不再请求，避免空列表死循环续拉
    if (loaded.value && items.value.length >= total.value) return;
    inflight = true;
    loading.value = true;
    try {
      const data = await fetchPage(current.value, pageSize.value);
      const incoming = data?.items || [];
      items.value = items.value.concat(incoming);
      total.value = typeof data?.total === 'number' ? data.total : items.value.length;
      current.value += 1;
      loaded.value = true;
    } catch (e) {
      failed.value = true;
      if (typeof onError === 'function') onError(e);
    } finally {
      loading.value = false;
      inflight = false;
    }
  }

  function reset() {
    items.value = [];
    current.value = 1;
    total.value = 0;
    loaded.value = false;
    failed.value = false;
  }

  /** 重置并重新拉第一页（搜索/筛选变化、清空、首屏加载用） */
  async function refresh() {
    reset();
    await loadMore();
  }

  /** 自动刷新专用：重拉「已加载的各页」并替换，保持条数与滚动位置不变，
   *  不拉取新页（新数据留待用户下滑触底时 load-more 获取），避免自动刷新
   *  把手机端滚动位置拽回顶部。 */
  async function refreshLoaded() {
    const loadedPages = current.value - 1;
    if (loadedPages <= 0) { await loadMore(); return; }
    loading.value = true;
    try {
      const all = [];
      for (let p = 1; p <= loadedPages; p++) {
        const data = await fetchPage(p, pageSize.value);
        all.push(...(data?.items || []));
        if (typeof data?.total === 'number') total.value = data.total;
      }
      items.value = all;
    } catch (e) {
      failed.value = true;
      if (typeof onError === 'function') onError(e);
    } finally {
      loading.value = false;
    }
  }

  return { items, current, pageSize, total, loading, failed, hasMore, loadMore, refresh, refreshLoaded };
}
