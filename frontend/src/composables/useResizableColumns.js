import { computed, ref, toValue } from 'vue';

/* ── 列宽拖动治理（第二十四批）────────────────────────────────────────
   naive-ui n-data-table 的列宽拖动有两处原生缺陷，本 composable 统一治理：

   问题 A：拖动某一列时其他列宽度跟着变。
     表宽被钉死（scroll-x 固定 + 内容层 width:100%），拖宽 A 列多出的
     像素只能从「未写死 width 的列」里扣；再叠加默认 table-layout:auto，
     内容一变列宽就重排。

   问题 B：列被拖宽到超出屏幕后没有横向滚动条。
     列组总宽超出内容层后表格溢出内容层，而滚动条显隐判定用的是内容层
     宽度（恒等于容器宽）→ 判定「不需要横向滚动」→ 滑块永不出现。

   治理策略：
     1. 拖动任意列的第一帧，把所有列「当前渲染宽度」冻结为显式 width——
        此后拖动只改被拖列，其他列纹丝不动。
     2. scroll-x 动态 = 各列宽之和（弹性态取 width ?? minWidth 之和，
        冻结态取冻结宽之和）。总宽超出容器时 naive 滚动条组件
        能正确判定溢出，横向滚动条出现、可拖动滑块查看到最后一列。
     3. 冻结后 table-layout 切为 fixed：列宽完全由 colgroup 决定，
        长内容不再把列撑爆（未冻结前保持 auto，不改既有响应式行为）。
     4. 双击表头拖动手柄恢复默认（回到弹性布局）。

   用法：
     const { mergedColumns, scrollX, tableLayout, onColumnResize, resetColumnWidths }
       = useResizableColumns(columns, { minScrollX: 1020 });
   ProDataTable 上绑定 :columns / :scroll-x / :table-layout /
   :on-unstable-column-resize / @dblclick。 */

  /** 冻结/未冻结状态下都保证列可读的兜底宽度（px） */
const FALLBACK_COL_WIDTH = 128;

export function useResizableColumns(columnsSource, options = {}) {
  /** 仅作下限兜底（列都没写 width/minWidth 时用），不再是主要取值 */
  const minScrollX = Math.max(0, Number(options.minScrollX) || 0);

  /** 冻结态列宽表 { colKey: px }；null = 未拖动过的弹性态 */
  const frozenRef = ref(null);

  /* 表格实例 key：复位时自增强制重挂载。
     naive 的拖动宽度存在组件内部（resizableWidthsRef）且无对外清除
     接口（clearResizableWidth 未暴露），不重挂载的话列宽仍被钉住。 */
  const tableKey = ref(0);

  const baseColumns = computed(() => toValue(columnsSource) || []);

  /** 传给表格的列：冻结后钉死 width（不动 min/max——naive 拖动收敛
      按 column.minWidth/maxWidth 计算，钉死 min/max 会让拖动失效） */
  const mergedColumns = computed(() => {
    const frozen = frozenRef.value;
    const base = baseColumns.value;
    if (!frozen) return base;
    return base.map((col) => {
      const w = frozen[col.key];
      if (w == null) return { ...col };
      return { ...col, width: w };
    });
  });

  /** 弹性态表宽下限 = 各列「width ?? minWidth」之和（第五十五批）。
      naive 把 scroll-x 同时用作 ① 滚动内容层的 min-width ② 滚动条量程基准。
      二者低于真实表宽时会出两类 bug（第五十五批实测复现）：
        a) 容器宽 ∈ [scroll-x, 真实表宽)：滚动条判定「不可滚」直接隐藏，
           末列被 fixed 操作列/边界裁掉一截（「更新时间遮三分之一且无滚动条」）；
        b) 容器宽 < scroll-x：滚动条量程少算「真实表宽 − scroll-x」，
           滑块拖到底仍有列露不出来（「拖动也看不全列」）。
      故弹性态 scroll-x 必须 ≥ 各列宽之和，与冻结态同口径。
      表宽是 max(内容 min-content, 内容层宽)：scroll-x 抬到列宽之和后
      内容层 ≥ 列宽之和 ≥ min-content，表宽 = 内容层宽，滚动条量程精确。 */
  const elasticScrollX = computed(() => baseColumns.value.reduce(
    (acc, col) => acc + (Number(col.width) || Number(col.minWidth) || FALLBACK_COL_WIDTH),
    0
  ));

  /** 拖动后总宽 = 各列宽之和；此时不再下限保护——总宽必须严格等于
      列宽之和，fixed 布局下多出来的空间会被均摊回列、破坏冻结。 */
  const scrollX = computed(() => {
    const frozen = frozenRef.value;
    if (!frozen) return Math.max(minScrollX, Math.ceil(elasticScrollX.value));
    const sum = baseColumns.value.reduce(
      (acc, col) => acc + (frozen[col.key] || Number(col.width) || FALLBACK_COL_WIDTH),
      0
    );
    return Math.ceil(sum);
  });

  /** 冻结后 fixed：列宽只认 colgroup；未冻结维持 naive 默认 auto */
  const tableLayout = computed(() => (frozenRef.value ? 'fixed' : undefined));

  const isFrozen = computed(() => frozenRef.value !== null);

  /**
   * naive 列拖动回调（on-unstable-column-resize），拖动过程中逐帧触发。
   * 首帧先按 DOM 实测宽度整体冻结，之后只更新被拖列。
   * @param {number} _resizedWidth 拖动后的原始宽度（未收敛）
   * @param {number} limitedWidth 按 column.minWidth/maxWidth 收敛后的宽度
   * @param {{ key: string|number, minWidth?: number }} column 被拖列
   * @param {(key: string|number) => number|undefined} getColumnWidth 表头实测宽
   */
  function onColumnResize(_resizedWidth, limitedWidth, column, getColumnWidth) {
    const key = column && column.key;
    if (key === undefined || key === null) return;
    const width = Math.round(Number(limitedWidth));
    if (!Number.isFinite(width) || width <= 0) return;

    const frozen = frozenRef.value;
    const next = frozen ? { ...frozen } : {};
    if (!frozen) {
      // 首帧：此刻 DOM 仍是拖动前的宽度（naive 在回调之后才写入新宽度），
      // 正好把「其他列」钉在原地。
      for (const col of baseColumns.value) {
        const measured = typeof getColumnWidth === 'function' ? getColumnWidth(col.key) : 0;
        next[col.key] = Math.round(Number(measured) || Number(col.width) || FALLBACK_COL_WIDTH);
      }
    }
    next[key] = width;
    frozenRef.value = next;
  }

  /** 双击拖动手柄：恢复弹性布局（列宽跟随容器自适应）。
      自增 tableKey 重挂载表格，清掉 naive 内部残留的拖动宽度。 */
  function resetColumnWidths() {
    if (frozenRef.value) frozenRef.value = null;
    tableKey.value += 1;
  }

  /* 滚动条显隐策略：naive 默认滑块只在悬停/滚动时短暂浮现，表宽超出
     屏幕时用户根本不知道有横向滚动条（问题 B 的体验面）。
     trigger:'none' = 滑块常显；配合 CSS 隐藏 disabled 轨道，
     实现「可滚动才出现、出现即可见」。 */
  const scrollbarProps = { trigger: 'none' };

  return {
    mergedColumns,
    scrollX,
    tableLayout,
    scrollbarProps,
    tableKey,
    isFrozen,
    onColumnResize,
    resetColumnWidths,
  };
}
