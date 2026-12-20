/* ══════════════════════════════════════════════════════════════════
   Web 终端 · 鼠标选择边界钳位（选中不越过行内最后一个可见字符）

   问题：xterm.js 拖选可越过行内容末尾，把行尾空白/空 cell 选进高亮，
   复制结果尾部带空白。目标：行内容结束后的空白区不可再拖选扩展，
   选区终点停在最后一个非空白字符之后。

   实现：包装 SelectionModel 的 finalSelectionStart / finalSelectionEnd
   计算结果——渲染、hasSelection、selectionText 都走这两个 getter，
   原地改 selectionEnd[0] = cols（拖拽滚动 / 整行模式）也会被收口。
   列选择（Alt 起手拖，矩形）保留矩形语义，只裁掉首尾「没有可选内容」的行
   （提示符行 / 选区列范围内全空白的行）。复制路径另加 trimTrailingBlanks 兜底。

   另一半问题是「选区自己往下长成一个大方块」：xterm 的 mousedown 在
   document 上挂 mousemove/mouseup，而 _handleMouseMove **不检查鼠标键
   是否仍按下**。只要 mouseup 丢过一次（在窗口外松手、拖拽会话吞掉
   mouseup、切换窗口），监听就永久残留，此后任意一次鼠标移动都会把
   选区终点拉到光标所在行，中间行满宽渲染 → 一块覆盖多行的矩形。
   installSelectionDragGuard 兜住这条路径（见文件末尾）。

   第三处：拖到内容下方的空白区（或拖出终端底边）时，xterm 会把终点行
   设成空白行，中间每一行都按整行满宽渲染 —— 同样是「方块」。这类空白
   行没有任何可选字符，用户拖过去通常是手滑或拖出界，本意仍是选起点
   那一行，因此终点直接收回起点行末尾（clampFinalPoint）。
   ══════════════════════════════════════════════════════════════════ */

/** xterm SelectionMode.COLUMN（enum：NORMAL=0 WORD=1 LINE=2 COLUMN=3） */
const SELECTION_MODE_COLUMN = 3;

/** 单元格字符是否视为「空白」（空 cell / 空格 / NBSP 等） */
export function isBlankCellChars(ch) {
  if (!ch) return true;
  try {
    return !String(ch).trim();
  } catch {
    return true;
  }
}

/**
 * 行内最后一个可见字符的排他列号（空白与空 cell 不计）。
 * 宽字符按 getWidth() 计入两列；width=0 的续格跳过。
 * @param {object} line xterm IBufferLine（或测试用 mock）
 * @param {number} cols 终端列数
 * @returns {number} exclusive end column，全空白行为 0
 */
export function getLineVisibleEnd(line, cols) {
  if (!line) return 0;
  const max = Math.min(
    typeof line.length === 'number' ? line.length : cols,
    cols > 0 ? cols : Number.MAX_SAFE_INTEGER,
  );
  if (typeof line.getCell !== 'function') return 0;
  // 复用同一个 cell 对象：xterm 的 getCell(x) 不传 cell 时每次都 new 一个
  // CellData，一行 200 列就是 200 次分配；而这两个 getter 在有选区时每帧
  // 会被 xterm 读好几次（hasSelection / 渲染请求 / 复制）——这正是「选完
  // 内容之后越来越卡」的来源之一。传 scratch 后零分配，语义不变。
  let scratch;
  for (let i = max - 1; i >= 0; i--) {
    const cell = scratch ? line.getCell(i, scratch) : line.getCell(i);
    if (!cell) continue;
    if (!scratch) scratch = cell;
    const w = typeof cell.getWidth === 'function' ? cell.getWidth() : 1;
    if (w === 0) continue; // 宽字符续格 / 未写入的空 cell
    const ch = typeof cell.getChars === 'function' ? cell.getChars() : '';
    if (isBlankCellChars(ch)) continue;
    return i + Math.max(w, 1);
  }
  return 0;
}

/**
 * 把选区点 [col, row] 钳到该行可见内容末尾（col 越界则收到可见末尾）。
 * @returns {[number, number]} 新坐标（不改入参）
 */
export function clampSelectionPoint(line, point, cols) {
  if (!point) return point;
  const max = getLineVisibleEnd(line, cols);
  return point[0] > max ? [max, point[1]] : [point[0], point[1]];
}

/**
 * 复制文本兜底：去掉每行行尾空白（保留行分隔符形态）。
 * 空行保留为空行，不引入行尾空格。
 */
export function trimTrailingBlanks(text) {
  if (!text) return text || '';
  return String(text)
    .split(/(\r\n|\n|\r)/)
    .map((part, idx) => (idx % 2 === 1 ? part : part.replace(/[ \t\u00a0\u2007\u202f]+$/g, '')))
    .join('');
}

/* ── shell 提示符行识别 ────────────────────────────────────────────
   用户拖选「目录里最后几个文件」时，鼠标往下带一点就会落到**提示符行**
   （`root@host:~# `、`[root@host opt]# `、`➜  dir git:(main) ❯`）。提示符行
   非空（45.1b 的「空白行收口」管不到），终点留在该行 → 选区从起点行一路
   跨到提示符行，中间行按整行满宽渲染 = 一块多行色块（第六十一批之后仍复现
   的形态，第六十四批定位）。

   判据 = 行尾是 shell 提示符结尾符（$ # % ❯ ➜ / PS ...>），且行内有提示符
   常见的上下文（@ ~ / ] : ( 或极短的裸提示符）。只在普通缓冲区使用；
   vim/less 的备用屏幕不适用（那里光标行就是用户正在编辑的行）。
   误判代价：把一行以 # / $ 结尾的真实输出当成提示符 → 收回到起点行，
   用户重新从该行内部起始拖选即可，不破坏数据。 */
const PROMPT_TAIL_RE = /(?:[$#%❯➜]|PS [^>]*>)[ \t]*$/;
const PROMPT_CTX_RE = /[@~/\]:[(]|^[$#%❯➜]$/;

export function looksLikeShellPrompt(text) {
  const t = String(text || '').replace(/[\s\u00a0]+$/g, '');
  if (!t || t.length > 120) return false;
  if (!PROMPT_TAIL_RE.test(t)) return false;
  return PROMPT_CTX_RE.test(t) || t.length <= 3;
}

/**
 * 列选择（Alt 起手拖，xterm SelectionMode.COLUMN）矩形某一端是否「没有可选内容」：
 *   · 光标所在行（shell 刚出的提示符）；备用屏幕不判这条（vim 里光标行就是正文）；
 *   · 选区列范围 [c0, c1) 内全是空白 cell。
 */
function isColumnJunkRow(buf, cols, r, c0, c1, cursorRow) {
  if (r === cursorRow) return true;
  const line = buf.getLine(r);
  if (!line || typeof line.getCell !== 'function') return false;
  const hi = Math.min(c1, typeof line.length === 'number' ? line.length : cols);
  let scratch;
  for (let i = c0; i < hi; i += 1) {
    const cell = scratch ? line.getCell(i, scratch) : line.getCell(i);
    if (!cell) continue;
    if (!scratch) scratch = cell;
    const w = typeof cell.getWidth === 'function' ? cell.getWidth() : 1;
    if (w === 0) continue; // 宽字符续格
    const ch = typeof cell.getChars === 'function' ? cell.getChars() : '';
    if (!isBlankCellChars(ch)) return false;
  }
  return true;
}

/**
 * 给 xterm Terminal 安装选区钳位。需在 term.open() 之后调用。
 * 访问 xterm 内部 SelectionModel（public API 无法设多行选区端点），
 * 失败时返回 false，调用方仍可依赖 trimTrailingBlanks 兜底。
 * @returns {boolean} 是否成功安装
 */
export function installSelectionClamp(term) {
  if (!term) return false;
  if (term.__mockSelectionClampInstalled) return true;

  let core = null;
  try {
    core = term._core;
  } catch {
    core = null;
  }
  const selService = core && core._selectionService;
  const model = selService && selService._model;
  if (!model) return false;

  const cursorRowOf = (buf) => (typeof buf.baseY === 'number' && typeof buf.cursorY === 'number'
    ? buf.baseY + buf.cursorY : -1);

  /* 收口结果写回模型（松手后 _dragScrollAmount 归零，只靠 getter 收口会在下一次
     refresh 弹回去）。只对**正向**选区写裸 selectionEnd；反向时 finalEnd 对应的是
     裸 selectionStart（鼠标按下点），xterm 用 areSelectionValuesReversed 交换两端——
     写它等于把按下点挪走：之后继续往上拖会变成「上一行..释放行」的多行块。
     反向场景没有瞬态量，不写回每次按当下鼠标位置重算即可稳定。 */
  const writeBack = (fixed) => {
    try {
      if (typeof model.areSelectionValuesReversed === 'function' && model.areSelectionValuesReversed()) return;
      const cur = model.selectionEnd;
      // 已经一致就别再改写：getter 每帧被读多次，重复赋值只会让模型在
      // 「钳位值 / 原始值」之间来回翻，触发多余的刷新。
      if (cur && cur[0] === fixed[0] && cur[1] === fixed[1]) return;
      model.selectionEnd = fixed;
    } catch { /* 只读实现时降级 */ }
  };

  /* 列选择矩形（Alt 起手拖）：xterm 原样按两个角画矩形，拖到提示符行 / 空白行上
     矩形就多铺一行甚至几行——「框选文件名，选择框往下外扩」的另一种形态
     （第六十五批定位）。把「没有可选内容」的首尾行裁掉：底边是光标行（提示符）
     或选区列范围内全空白 → 上移；顶边全空白 → 下移。至少保留一行。 */
  const clampColumnCorner = (p) => {
    const buf = term.buffer && term.buffer.active;
    if (!buf || typeof buf.getLine !== 'function' || !p || p.length < 2) return p;
    // 矩形的两个角一律取**裸**坐标（不经 getter，避免递归），getter 只负责映射回自己那一端
    const s = model.selectionStart;
    const e = model.selectionEnd;
    if (!s || !e || s.length < 2 || e.length < 2 || s[1] === e[1]) return p;
    const c0 = Math.min(s[0], e[0]);
    const c1 = Math.max(s[0], e[0]);
    if (c1 - c0 < 1) return p;
    const normal = !buf.type || buf.type === 'normal';
    const cursorRow = normal ? cursorRowOf(buf) : -1;
    const junk = (r) => isColumnJunkRow(buf, term.cols, r, c0, c1, cursorRow);
    /* 两个 getter 各算一次，必须用同一对**裸**角推出同一组上下沿——
       若各自朝对方裁，全空白时会互相越过（顶沿 > 底沿，矩形翻过来）。
       顺序固定：先裁底沿，再裁顶沿，至少保留一行。 */
    const topRaw = Math.min(s[1], e[1]);
    const bottomRaw = Math.max(s[1], e[1]);
    let top = topRaw;
    let bottom = bottomRaw;
    while (bottom > top && junk(bottom)) bottom -= 1;
    while (top < bottom && junk(top)) top += 1;
    if (top === topRaw && bottom === bottomRaw) return p;
    if (p[1] === topRaw) return [p[0], top];
    if (p[1] === bottomRaw) return [p[0], bottom];
    return p;
  };

  /** 把 [col,row] 钳到该行可见末尾；终点落在全空白行时收回起点行 */
  const clampFinalPoint = (p, startRow) => {
    const buf = term.buffer && term.buffer.active;
    if (!buf || typeof buf.getLine !== 'function') return p;
    const row = p[1];
    let col = p[0];
    const lineVisibleEnd = (r) => getLineVisibleEnd(buf.getLine(r), term.cols);
    const max = lineVisibleEnd(row);

    /* 拖出终端下边缘时 xterm 的 _dragScroll 会把终点强行设成
       「整行宽 + 缓冲区最后一行」（selectionEnd[0] = cols，
       row = ydisp + rows）。缓冲区已经到底（没有更多内容可滚出来）时，
       这个扩展是纯假的：用户只是捏着某个文件名往下带了一点点，结果
       选区一路铺到屏幕底部，中间行按满宽渲染 —— 一块盖住好几行的色块。
       与「拖到空白区」同一判据：收回到起点行末尾。
       缓冲区还能继续滚时不干预（那是真的要往下多选几行）。 */
    const dragAmt = selService._dragScrollAmount || 0;
    if (dragAmt > 0 && typeof startRow === 'number' && row > startRow) {
      const vp = typeof buf.viewportY === 'number' ? buf.viewportY : buf.ydisp;
      // 只有明确知道「已到底」才收口；缓冲信息不全时保持原行为（不猜）
      const bufBottom = typeof buf.baseY === 'number' && typeof vp === 'number'
        && vp >= buf.baseY;
      if (bufBottom) {
        const startMax = lineVisibleEnd(startRow);
        if (startMax > 0) {
          const fixed = [startMax, startRow];
          // 写回模型：松手后 _dragScrollAmount 归零，只靠 getter 收口会在
          // 下一次 refresh 时弹回去（渲染与复制都读这两个 getter）
          writeBack(fixed);
          return fixed;
        }
      }
    }

    /* 终点行是提示符行（`root@host:~# `）时同样收回到起点行末尾。
       45.1b 只管「完全空白的行」，而提权/进容器后 `ls` 的输出常常正好
       填满屏幕、提示符留在最后一行：用户从倒数第二行文件名往下带一点，
       终点就落进提示符行（非空 → 不触发空白行分支），选区从该文件名一路
       跨到提示符，中间行满宽渲染 = 多行色块。
       两道判据任一命中即收口：
         · 终点行就是光标所在行（shell 刚出提示符，光标停在提示符末尾，
           用户不会是想把提示符选进去）；
         · 行文本像一个 shell 提示符（自定义 PS1 行尾 $ # % ❯ ➜）。
       备用屏幕（vim/less）不适用——那里光标行正是用户要选的编辑行。 */
    if (typeof startRow === 'number' && row > startRow
        && (!buf.type || buf.type === 'normal')) {
      const cursorRow = cursorRowOf(buf);
      let rowText = '';
      if (typeof buf.getLine === 'function') {
        const lineObj = buf.getLine(row);
        if (lineObj && typeof lineObj.translateToString === 'function') {
          rowText = lineObj.translateToString(true);
        }
      }
      if (row === cursorRow || looksLikeShellPrompt(rowText)) {
        const startMax = lineVisibleEnd(startRow);
        if (startMax > 0) {
          const fixed = [startMax, startRow];
          writeBack(fixed);
          return fixed;
        }
      }
    }

    if (max === 0) {
      /* 终点落在完全没有内容的行（拖到 ls 输出下方的空白区、或拖出终端
         底边）。此时若仍「回退到上一个有内容行」，选区会从起点行一路跨到
         那一行，中间每一行按整行满宽渲染 —— 视觉上就是一整块盖住好几行
         的蓝色方块（用户投诉的形态）。空白行本身没有任何可选的字符，用户
         拖到这里基本是手滑或拖出界，本意仍是选起点那一行，所以直接把终点
         收回起点行的可见末尾。 */
      if (typeof startRow === 'number' && startRow !== row) {
        const startMax = lineVisibleEnd(startRow);
        if (startMax > 0) return [startMax, startRow];
      }
      return [0, row];
    }

    if (col > max) col = max;
    return col === p[0] && row === p[1] ? p : [col, row];
  };

  const wrapFinal = (prop) => {
    // 真实 xterm：getter 在 SelectionModel.prototype；测试 mock 可能挂在实例上
    const proto = Object.getPrototypeOf(model);
    const desc = Object.getOwnPropertyDescriptor(model, prop)
      || Object.getOwnPropertyDescriptor(proto, prop);
    if (!desc || typeof desc.get !== 'function') return false;
    /* 同帧缓存：xterm 在一帧内会多次读这两个 getter（hasSelection、渲染
       请求、selectionText/复制），输入没变时结果必然相同。缓存键覆盖所有
       会影响结果的量：裸坐标、选择模式、列数、拖拽滚动量、缓冲区视口/光标
       位置，以及涉及的两行 line 对象（引用比较，行内容变了或滚动换行都会
       失配）；内容变化另有 onWriteParsed / onRender 兜底失效。 */
    let memoKey = '';
    let memoVal;
    let memoLines = null;
    const invalidate = () => { memoKey = ''; memoLines = null; };
    try {
      if (typeof term.onWriteParsed === 'function') term.onWriteParsed(invalidate);
      if (typeof term.onRender === 'function') term.onRender(invalidate);
    } catch { /* 旧版本无这些事件：退化为每次重算，行为不变 */ }
    Object.defineProperty(model, prop, {
      configurable: true,
      get() {
        const p = desc.get.call(this);
        if (!p || p.length < 2) return p;
        try {
          const mode = selService._activeSelectionMode;
          const rawS = model.selectionStart;
          const rawE = model.selectionEnd;
          const buf = term.buffer && term.buffer.active;
          const hasBuf = !!buf && typeof buf.getLine === 'function';
          const isColumn = mode === SELECTION_MODE_COLUMN;
          // 选区左上角的行。**不能用裸 selectionStart**：那是鼠标按下点，从下往上拖时
          // 它是选区底边，row > startRow 恒不成立 → 整条钳位被跳过，满宽多行色块。
          const start = isColumn ? null : model.finalSelectionStart;
          const startRow = start ? start[1] : undefined;
          const otherRow = isColumn
            ? (rawS && rawE
              ? (p[1] === Math.min(rawS[1], rawE[1]) ? Math.max(rawS[1], rawE[1]) : Math.min(rawS[1], rawE[1]))
              : p[1])
            : (typeof startRow === 'number' ? startRow : p[1]);
          const lineA = hasBuf ? buf.getLine(p[1]) : null;
          const lineB = hasBuf ? buf.getLine(otherRow) : null;
          const vp = hasBuf
            ? (typeof buf.viewportY === 'number' ? buf.viewportY : buf.ydisp)
            : '-';
          const key = `${mode}|${term.cols}|${p[0]},${p[1]}`
            + `|${rawS ? rawS[0] + ',' + rawS[1] : '-'}`
            + `|${rawE ? rawE[0] + ',' + rawE[1] : '-'}`
            + `|${selService._dragScrollAmount || 0}`
            + `|${hasBuf ? buf.baseY : '-'}|${vp}|${hasBuf ? buf.cursorY : '-'}`;
          if (key === memoKey && memoLines && memoLines[0] === lineA && memoLines[1] === lineB) {
            return memoVal;
          }
          let out;
          // 列选择：只裁首尾没有可选内容的行（内部自行取裸坐标，不经 getter）
          if (isColumn) {
            out = clampColumnCorner(p);
          } else if (prop === 'finalSelectionEnd') {
            // finalStart 是选区左上、finalEnd 是右下；两者都可能被拖过内容末尾
            out = clampFinalPoint(p, startRow);
          } else if (!hasBuf) {
            out = p;
          } else {
            const max = getLineVisibleEnd(lineA, term.cols);
            out = p[0] > max ? [max, p[1]] : p;
          }
          memoKey = key;
          memoVal = out;
          memoLines = [lineA, lineB];
          return out;
        } catch {
          return p;
        }
      },
    });
    return true;
  };

  const okStart = wrapFinal('finalSelectionStart');
  const okEnd = wrapFinal('finalSelectionEnd');
  if (!okStart && !okEnd) return false;
  term.__mockSelectionClampInstalled = true;
  return true;
}

/**
 * 拖拽状态泄漏兜底。需在 term.open() 之后调用。
 *
 * xterm 的 SelectionService 在 mousedown 时把 mousemove/mouseup 挂到
 * document 上，mouseup 时移除；但 _handleMouseMove 不校验鼠标键是否
 * 仍按下。只要 mouseup 丢一次（窗口外松手 / 原生 dragstart 接管 /
 * 切窗口），监听就永久残留，之后任何鼠标移动都会把选区终点拉到光标
 * 所在行——中间行按整行满宽渲染，视觉上就是「选区自己往下拉伸覆盖
 * 下方好几行的大方块」。
 *
 * 这里在 document 捕获阶段旁听 mousemove：鼠标键已全部松开却仍在
 * 拖拽态（xterm 内部 dragScroll 定时器还在）时主动收尾；窗口失焦与
 * 原生 dragstart 同样收尾。
 *
 * @returns {() => void} 卸载函数
 */
export function installSelectionDragGuard(term) {
  const noop = () => {};
  if (!term) return noop;
  let svc = null;
  try {
    svc = term._core && term._core._selectionService;
  } catch {
    svc = null;
  }
  if (!svc) return noop;
  const doc = (term.element && term.element.ownerDocument)
    || (typeof document !== 'undefined' ? document : null);
  if (!doc) return noop;
  const win = doc.defaultView;

  const isDragging = () => !!svc._dragScrollIntervalTimer;

  const endDrag = () => {
    if (!isDragging()) return;
    try {
      svc._dragScrollAmount = 0;
      if (typeof svc._removeMouseDownListeners === 'function') svc._removeMouseDownListeners();
      if (typeof svc.refresh === 'function') svc.refresh(true);
      term.__mockSelectionGuardHits = (term.__mockSelectionGuardHits || 0) + 1;
    } catch (e) {
      // xterm 内部结构变动时静默降级；留痕给运行时排查
      term.__mockSelectionGuardError = String(e && e.message ? e.message : e);
    }
  };

  const onDocMouseMove = (ev) => {
    // 正常拖拽时左键仍按下（buttons 含 1）；全松开说明 mouseup 丢了
    if (ev.buttons === 0) endDrag();
  };
  const onDocDragStart = () => endDrag();
  const onWinBlur = () => endDrag();

  /* mouseup：xterm 的 _handleMouseUp 只移除监听，**不清 _dragScrollAmount**
     （只有 _handleMouseMove 会设它）。残留的非零值会让任何还在跑的
     dragScroll 定时器继续「每 50ms 滚一次 + 重绘一次」——松手后仍在空转。 */
  const onDocMouseUp = () => {
    try {
      svc._dragScrollAmount = 0;
    } catch { /* 内部结构变动时静默降级 */ }
  };

  /* mousedown（捕获阶段，早于 xterm 自己的处理）：先清掉上一轮可能残留的
     拖拽态。xterm 的 _addMouseDownListeners 是**直接覆盖**
     _dragScrollIntervalTimer —— 只要上一次 mouseup 丢了（窗口外松手、
     拖拽会话吞掉 mouseup），旧定时器就永久泄漏：它每 50ms 调 _dragScroll，
     在有选区且 _dragScrollAmount 非零时持续滚动 + 重绘，鼠标移到哪都一样，
     泄漏一个多一个 → 「选完内容之后越来越卡」。这里在新的 mousedown 之前
     把它收干净，泄漏就不会再发生。 */
  const onDocMouseDown = () => {
    if (!isDragging()) return;
    try {
      svc._dragScrollAmount = 0;
      if (typeof svc._removeMouseDownListeners === 'function') svc._removeMouseDownListeners();
      term.__mockSelectionGuardHits = (term.__mockSelectionGuardHits || 0) + 1;
    } catch (e) {
      term.__mockSelectionGuardError = String(e && e.message ? e.message : e);
    }
  };

  doc.addEventListener('mousemove', onDocMouseMove, true);
  doc.addEventListener('mouseup', onDocMouseUp, true);
  doc.addEventListener('mousedown', onDocMouseDown, true);
  doc.addEventListener('dragstart', onDocDragStart, true);
  if (win) win.addEventListener('blur', onWinBlur);
  term.__mockSelectionDragGuard = true;

  return () => {
    doc.removeEventListener('mousemove', onDocMouseMove, true);
    doc.removeEventListener('mouseup', onDocMouseUp, true);
    doc.removeEventListener('mousedown', onDocMouseDown, true);
    doc.removeEventListener('dragstart', onDocDragStart, true);
    if (win) win.removeEventListener('blur', onWinBlur);
    term.__mockSelectionDragGuard = false;
  };
}
