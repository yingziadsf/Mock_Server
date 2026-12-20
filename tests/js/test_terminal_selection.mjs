/* terminal-selection 单测（node 直跑）
 * 覆盖：getLineVisibleEnd / clampSelectionPoint / trimTrailingBlanks / installSelectionClamp
 * 用法：node tests/js/test_terminal_selection.mjs
 */
import {
  getLineVisibleEnd,
  clampSelectionPoint,
  trimTrailingBlanks,
  installSelectionClamp,
  isBlankCellChars,
  looksLikeShellPrompt,
} from '../../frontend/src/utils/terminal-selection.js';

let pass = 0;
let fail = 0;
const rec = (name, ok, detail = '') => {
  if (ok) {
    pass += 1;
    console.log('PASS ' + name);
  } else {
    fail += 1;
    console.log('FAIL ' + name + (detail ? ' -> ' + detail : ''));
  }
};

/** mock IBufferLine：cells = [{chars, width}] */
function mockLine(cells) {
  return {
    length: cells.length,
    getCell(i) {
      const c = cells[i];
      if (!c) return undefined;
      return {
        getChars: () => (c.chars == null ? '' : c.chars),
        getWidth: () => (c.width == null ? 1 : c.width),
      };
    },
    translateToString(trimRight) {
      const s = cells.map((c) => c.chars || '').join('');
      return trimRight ? s.replace(/\s+$/, '') : s;
    },
  };
}

function cellsFromStr(s, cols) {
  const cells = [];
  for (let i = 0; i < cols; i++) {
    const ch = s[i] || '';
    cells.push({ chars: ch, width: ch ? 1 : 0 });
  }
  // 把字符串末尾之后的 cell 设为空 cell（width 0）
  return cells;
}

/* ── isBlankCellChars ─────────────────────────────────────────── */
rec('blank: empty', isBlankCellChars('') === true);
rec('blank: space', isBlankCellChars(' ') === true);
rec('blank: nbsp', isBlankCellChars(' ') === true);
rec('blank: letter', isBlankCellChars('a') === false);
rec('blank: cjk', isBlankCellChars('中') === false);

/* ── getLineVisibleEnd ────────────────────────────────────────── */
{
  // "hello" + 空 cell
  const line = mockLine([
    { chars: 'h', width: 1 },
    { chars: 'e', width: 1 },
    { chars: 'l', width: 1 },
    { chars: 'l', width: 1 },
    { chars: 'o', width: 1 },
    { chars: '', width: 0 },
    { chars: '', width: 0 },
    { chars: '', width: 0 },
  ]);
  rec('visibleEnd hello+null', getLineVisibleEnd(line, 20) === 5, String(getLineVisibleEnd(line, 20)));
}
{
  // "hi  " 尾部写入空格 → 不计
  const line = mockLine([
    { chars: 'h', width: 1 },
    { chars: 'i', width: 1 },
    { chars: ' ', width: 1 },
    { chars: ' ', width: 1 },
  ]);
  rec('visibleEnd trailing spaces', getLineVisibleEnd(line, 20) === 2, String(getLineVisibleEnd(line, 20)));
}
{
  // 宽字符「中」占 2 列
  const line = mockLine([
    { chars: 'a', width: 1 },
    { chars: '中', width: 2 },
    { chars: '', width: 0 },
    { chars: '', width: 0 },
  ]);
  rec('visibleEnd wide char', getLineVisibleEnd(line, 20) === 3, String(getLineVisibleEnd(line, 20)));
}
{
  // 全空白
  const line = mockLine([
    { chars: ' ', width: 1 },
    { chars: '', width: 0 },
    { chars: ' ', width: 1 },
  ]);
  rec('visibleEnd all blank', getLineVisibleEnd(line, 20) === 0, String(getLineVisibleEnd(line, 20)));
}
{
  // 中间空格保留： "a b" 末尾在 3
  const line = mockLine([
    { chars: 'a', width: 1 },
    { chars: ' ', width: 1 },
    { chars: 'b', width: 1 },
    { chars: ' ', width: 1 },
    { chars: ' ', width: 1 },
  ]);
  rec('visibleEnd mid spaces kept', getLineVisibleEnd(line, 20) === 3, String(getLineVisibleEnd(line, 20)));
}
rec('visibleEnd null line', getLineVisibleEnd(null, 20) === 0);

/* ── clampSelectionPoint ──────────────────────────────────────── */
{
  const line = mockLine([
    { chars: 'h', width: 1 },
    { chars: 'i', width: 1 },
    { chars: '', width: 0 },
  ]);
  const a = clampSelectionPoint(line, [10, 3], 20);
  rec('clamp past end', a[0] === 2 && a[1] === 3, JSON.stringify(a));
  const b = clampSelectionPoint(line, [1, 3], 20);
  rec('clamp within content', b[0] === 1 && b[1] === 3, JSON.stringify(b));
}

/* ── trimTrailingBlanks ───────────────────────────────────────── */
rec(
  'trim single line',
  trimTrailingBlanks('hello   ') === 'hello',
  JSON.stringify(trimTrailingBlanks('hello   ')),
);
rec(
  'trim multi lf',
  trimTrailingBlanks('a  \nb \n\n  c  ') === 'a\nb\n\n  c',
  JSON.stringify(trimTrailingBlanks('a  \nb \n\n  c  ')),
);
rec(
  'trim crlf',
  trimTrailingBlanks('a  \r\nb\t\r\n') === 'a\r\nb\r\n',
  JSON.stringify(trimTrailingBlanks('a  \r\nb\t\r\n')),
);
rec('trim empty', trimTrailingBlanks('') === '');
rec('trim mid spaces kept', trimTrailingBlanks('a  b') === 'a  b');

/* ── installSelectionClamp（mock xterm 内部结构）──────────────── */
{
  function makeFakeTerm() {
    const lines = [
      mockLine([
        { chars: 'h', width: 1 },
        { chars: 'i', width: 1 },
        { chars: '', width: 0 },
        { chars: '', width: 0 },
      ]),
      mockLine([
        { chars: 'x', width: 1 },
        { chars: '', width: 0 },
      ]),
      mockLine([
        { chars: '', width: 0 },
        { chars: '', width: 0 },
      ]),
    ];
    // 模拟 SelectionModel：final* 在原型 getter 上
    class FakeModel {
      constructor() {
        this.selectionStart = [0, 0];
        this.selectionEnd = [8, 0];
        this.selectionStartLength = 0;
        this.isSelectAllActive = false;
      }
      areSelectionValuesReversed() {
        return false;
      }
      get finalSelectionStart() {
        return this.selectionStart;
      }
      get finalSelectionEnd() {
        return this.selectionEnd;
      }
    }
    const model = new FakeModel();
    const selService = { _model: model, _activeSelectionMode: 0 };
    const term = {
      cols: 20,
      buffer: {
        active: {
          getLine(y) {
            return lines[y];
          },
        },
      },
      _core: { _selectionService: selService },
    };
    return { term, model, selService };
  }

  const { term, model, selService } = makeFakeTerm();
  rec('install ok', installSelectionClamp(term) === true);
  rec('install flag', term.__mockSelectionClampInstalled === true);
  // 选区终点 8 → 行可见末尾 2
  rec(
    'clamp finalEnd',
    model.finalSelectionEnd[0] === 2 && model.finalSelectionEnd[1] === 0,
    JSON.stringify(model.finalSelectionEnd),
  );
  // 起点 0 在内容内，不改
  rec('finalStart unchanged', model.finalSelectionStart[0] === 0);
  // 内容内终点不夹
  model.selectionEnd = [1, 0];
  rec('in-content end kept', model.finalSelectionEnd[0] === 1);
  // 列选择模式不夹
  selService._activeSelectionMode = 3;
  model.selectionEnd = [8, 0];
  rec('column mode skip', model.finalSelectionEnd[0] === 8);
  // 二次安装幂等
  rec('install idempotent', installSelectionClamp(term) === true);

  // 跨行溢出到空白行：终点回退到上一有内容行末尾
  selService._activeSelectionMode = 0;
  model.selectionStart = [0, 0];
  model.selectionEnd = [10, 1]; // 行1 只有 x（可见末尾 1），更糟时是空行
  // 行1 visibleEnd=1，10>1 → 钳到 [1,1]
  rec(
    'clamp end row1',
    model.finalSelectionEnd[0] === 1 && model.finalSelectionEnd[1] === 1,
    JSON.stringify(model.finalSelectionEnd),
  );
  // 终点落在全空白行：收回起点行末尾（不再跨行回退到「上一有内容行」）
  // 旧行为会返回行1末尾，选区从行0跨到行1、中间整行满宽 → 用户投诉的方块
  model.selectionEnd = [10, 2]; // 行2 全空白 → max=0 → 收回起点行
  const fe2 = model.finalSelectionEnd;
  rec(
    'blank row end collapses to start row',
    fe2[0] === 2 && fe2[1] === 0,
    JSON.stringify(fe2),
  );
  // 但用户真的把终点停在有内容的行上时，跨行选择保持原样（不吃掉多行选择）
  model.selectionEnd = [1, 1];
  const fe3 = model.finalSelectionEnd;
  rec(
    'multi-row selection kept when end row has content',
    fe3[0] === 1 && fe3[1] === 1,
    JSON.stringify(fe3),
  );

  /* 拖出终端下边缘：xterm 的 _dragScroll 会把终点钉成「整行宽 + 缓冲区最后
     一行」。缓冲区已到底时没有更多内容可选，这个扩展是纯假的（su/容器会话
     里 ls 输出填满屏幕、要选的文件贴着下边缘，一抖就出界 → 一块多行色块）。 */
  term.buffer.active.baseY = 2;
  term.buffer.active.viewportY = 2;   // 已到底，滚不动了
  selService._dragScrollAmount = 3;   // 指针在终端下边缘外
  model.selectionStart = [0, 0];
  model.selectionEnd = [20, 1];
  const fe4 = model.finalSelectionEnd;
  rec(
    'dragScroll at buffer bottom collapses to start row',
    fe4[0] === 2 && fe4[1] === 0,
    JSON.stringify(fe4),
  );

  // 缓冲区还能往下滚 → 不干预：那是用户真的想往下多选几行
  term.buffer.active.viewportY = 0;
  model.selectionStart = [0, 0];
  model.selectionEnd = [20, 1];
  selService._dragScrollAmount = 3;
  const fe5 = model.finalSelectionEnd;
  rec(
    'dragScroll with scrollable buffer keeps end row',
    fe5[0] === 1 && fe5[1] === 1,
    JSON.stringify(fe5),
  );
}

/* ── 终点落进提示符行（第六十四批）─────────────────────────────
   su/sudo -i/容器里 ls 输出填满屏幕、提示符留在最后一行：用户从倒数第二行
   文件名往下带一点，终点进提示符行。提示符行非空，45.1b 的空白行分支管不到
   → 选区跨到提示符，中间行满宽 = 多行色块。 */
{
  function makePromptTerm(cursorY, cursorBaseY = 0) {
    const lines = [
      mockLine(cellsFromStr('svc_mod_13.sh', 20)),
      mockLine(cellsFromStr('[root@host opt]# ', 20)),
      mockLine(cellsFromStr('', 20)),
    ];
    class FakeModel {
      constructor() {
        this.selectionStart = [2, 0];
        this.selectionEnd = [10, 1];
        this.selectionStartLength = 0;
        this.isSelectAllActive = false;
      }
      get finalSelectionStart() { return this.selectionStart; }
      get finalSelectionEnd() { return this.selectionEnd; }
    }
    const model = new FakeModel();
    const selService = { _model: model, _activeSelectionMode: 0 };
    const term = {
      cols: 20,
      buffer: {
        active: {
          type: 'normal',
          baseY: cursorBaseY,
          cursorY,
          getLine: (y) => lines[y],
        },
      },
      _core: { _selectionService: selService },
    };
    return { term, model };
  }

  // 光标停在提示符行（shell 刚出提示符）→ 收回起点行
  const a = makePromptTerm(1);
  installSelectionClamp(a.term);
  // 注意：selectionStart 必须先读一次让 getter 生效；finalSelectionEnd 读时
  // startRow 来自 model.selectionStart
  const fa = a.model.finalSelectionEnd;
  rec(
    'prompt row end (cursor row) collapses to start row',
    fa[0] === 13 && fa[1] === 0,
    JSON.stringify(fa),
  );

  // 光标不在提示符行（比如它上面还有一行输出被用户按住）→ 文本判据兜住
  const b = makePromptTerm(2, 0);
  installSelectionClamp(b.term);
  const fb = b.model.finalSelectionEnd;
  rec(
    'prompt row end (prompt text) collapses to start row',
    fb[0] === 13 && fb[1] === 0,
    JSON.stringify(fb),
  );

  // 终点行是普通输出（不是提示符，也不是光标行）→ 多行选择保持
  const c = makePromptTerm(2, 0);
  c.term.buffer.active.getLine = (y) => (y === 1
    ? mockLine(cellsFromStr('total 176', 20))
    : (y === 0 ? mockLine(cellsFromStr('svc_mod_13.sh', 20)) : mockLine(cellsFromStr('', 20))));
  installSelectionClamp(c.term);
  const fc = c.model.finalSelectionEnd;
  rec(
    'ordinary row end keeps multi-row selection',
    fc[0] === 9 && fc[1] === 1,
    JSON.stringify(fc),
  );

  // 备用屏幕（vim）不做提示符收口：光标行就是编辑行
  const d = makePromptTerm(1, 0);
  d.term.buffer.active.type = 'alternate';
  d.term.buffer.active.getLine = (y) => (y === 1
    ? mockLine(cellsFromStr('#!/bin/sh', 20))
    : (y === 0 ? mockLine(cellsFromStr('echo hi', 20)) : mockLine(cellsFromStr('', 20))));
  installSelectionClamp(d.term);
  const fd = d.model.finalSelectionEnd;
  rec(
    'alternate buffer skips prompt collapse',
    fd[0] === 9 && fd[1] === 1,
    JSON.stringify(fd),
  );

  // looksLikeShellPrompt 直判
  rec('prompt: bash root', looksLikeShellPrompt('[root@94-xh6ls opt]# ') === true);
  rec('prompt: user path', looksLikeShellPrompt('fileuser@host:~$ ') === true);
  rec('prompt: zsh arrow', looksLikeShellPrompt('~/code git:(main) ❯ ') === true);
  rec('prompt: bare hash', looksLikeShellPrompt('# ') === true);
  rec('prompt: ls line', looksLikeShellPrompt('-rw-r--r-- 1 root root 3192 x.sh') === false);
  rec('prompt: total', looksLikeShellPrompt('total 176') === false);
  rec('prompt: echo dollar', looksLikeShellPrompt('echo $') === false);
}

/* ── 第六十五批：列选择裁边 + 反向拖选收口 ───────────────────────
   ① Alt 起手拖 = xterm SelectionMode.COLUMN，之前整条钳位对它直接放行：
      矩形按两个角原样画，拖到提示符行 / 空白行就多铺一行（用户截图形态）。
   ② startRow 之前取裸 selectionStart（鼠标按下点）；从下往上拖时它是选区
      底边，row > startRow 恒不成立 → 钳位整条被跳过 → 满宽多行色块。 */
{
  const COLS = 80;
  const NAME_ROW = '-rwxr-xr-x 1 tbcs tbcs 241 Oct 29 08:00 dbc_admin.sh'; // 可见末尾 52
  function make(opts = {}) {
    const lines = [
      mockLine(cellsFromStr(NAME_ROW, COLS)),
      mockLine(cellsFromStr('-rwxr-xr-x 1 tbcs tbcs 288 Oct 29 08:00 dbc_health.sh', COLS)),
      mockLine(cellsFromStr(opts.cursorText || '[root@host bin]# ', COLS)),
      mockLine(cellsFromStr('', COLS)),
      mockLine(cellsFromStr('', COLS)),
    ];
    // 与 xterm SelectionModel 同口径：reversed 时两端由 getter 交换
    class M {
      constructor() {
        this.selectionStart = [41, 0];
        this.selectionEnd = [52, 2];
        this.selectionStartLength = 0;
        this.isSelectAllActive = false;
      }
      areSelectionValuesReversed() {
        const s = this.selectionStart; const e = this.selectionEnd;
        if (!s || !e) return false;
        return s[1] > e[1] || (s[1] === e[1] && s[0] > e[0]);
      }
      get finalSelectionStart() { return this.areSelectionValuesReversed() ? this.selectionEnd : this.selectionStart; }
      get finalSelectionEnd() {
        if (!this.selectionEnd || this.areSelectionValuesReversed()) {
          return [this.selectionStart[0] + this.selectionStartLength, this.selectionStart[1]];
        }
        return this.selectionEnd;
      }
    }
    const model = new M();
    const selService = { _model: model, _activeSelectionMode: 3 };
    const term = {
      cols: COLS,
      buffer: { active: { type: opts.type || 'normal', baseY: 0, cursorY: 2, getLine: (y) => lines[y] } },
      _core: { _selectionService: selService },
    };
    installSelectionClamp(term);
    return { term, model, selService, lines };
  }

  // 列选：矩形拖到提示符行（光标行 2）→ 底边裁到上一行
  let t = make();
  let fe = t.model.finalSelectionEnd;
  let fs = t.model.finalSelectionStart;
  rec('column: cursor row trimmed off bottom', fe[0] === 52 && fe[1] === 1 && fs[1] === 0,
    JSON.stringify([fs, fe]));

  // 列选：拖到下面两行空白 → 一路裁到最后一行有内容的行
  t = make();
  t.model.selectionEnd = [52, 4];
  fe = t.model.finalSelectionEnd;
  rec('column: trailing blank rows trimmed', fe[1] === 1 && fe[0] === 52, JSON.stringify(fe));

  // 列选：底边行在选区列范围内有内容 → 原样保留（不吃掉正当的多行列选）
  t = make();
  t.model.selectionEnd = [52, 1];
  fe = t.model.finalSelectionEnd;
  rec('column: content bottom row kept', fe[1] === 1 && fe[0] === 52, JSON.stringify(fe));

  // 列选：整段都在空白行 → 两端收到中间同一行，至少留一行且不互相越过
  t = make();
  t.model.selectionStart = [41, 3];
  t.model.selectionEnd = [52, 4];
  fe = t.model.finalSelectionEnd;
  fs = t.model.finalSelectionStart;
  rec('column: all-junk keeps one row', fe[1] === 3 && fs[1] === 3, JSON.stringify([fs, fe]));

  // 列选反向（底边是鼠标按下点）：顶边落在提示符行、底边落在空白行 → 全是无可选内容的行，
  // 先裁底沿一路收到顶沿，两端落在同一行（不互相越过、至少留一行）
  t = make();
  t.model.selectionStart = [41, 4];   // 按下点：空白行（底边）
  t.model.selectionEnd = [52, 2];     // 拖到：提示符行（顶边，光标行）
  fe = t.model.finalSelectionEnd;
  fs = t.model.finalSelectionStart;
  rec('column reversed: all-junk ends collapse to same row', fe[1] === 2 && fs[1] === 2,
    JSON.stringify([fs, fe]));

  // 列选反向：底边落在空白行、顶边有内容 → 只裁底沿
  t = make();
  t.model.selectionStart = [41, 4];   // 按下点：空白行（底边）
  t.model.selectionEnd = [52, 0];     // 拖到：第一行文件名（顶边）
  fe = t.model.finalSelectionEnd;
  fs = t.model.finalSelectionStart;
  rec('column reversed: blank bottom trimmed, content top kept', fe[1] === 1 && fs[1] === 0,
    JSON.stringify([fs, fe]));

  // 备用屏幕（vim）：光标行就是正文，不按「提示符行」裁
  t = make({ type: 'alternate', cursorText: 'x'.repeat(60) });
  fe = t.model.finalSelectionEnd;
  rec('column: alternate buffer keeps cursor row', fe[1] === 2 && fe[0] === 52, JSON.stringify(fe));

  // 普通模式反向拖：按下点在提示符行（手滑），往上拖到文件名行 → 收回到左上角那一行
  t = make();
  t.selService._activeSelectionMode = 0;
  t.model.selectionStart = [41, 2];
  t.model.selectionEnd = [41, 0];
  fs = t.model.finalSelectionStart;
  fe = t.model.finalSelectionEnd;
  rec('reverse drag: collapses to top row end', fs[0] === 41 && fs[1] === 0 && fe[0] === 52 && fe[1] === 0,
    JSON.stringify([fs, fe]));
  // 反向时**不能**写回裸 selectionStart（按下点）：那等于把锚点挪走，
  // 之后继续往上拖会变成「上一行..释放行」的多行块（真实 xterm 回归里实测到）
  rec('reverse drag: raw anchor left untouched (no write-back on reversed)',
    JSON.stringify(t.model.selectionStart) === JSON.stringify([41, 2])
    && JSON.stringify(t.model.selectionEnd) === JSON.stringify([41, 0]),
    JSON.stringify([t.model.selectionStart, t.model.selectionEnd]));
  // 再读一次仍稳定（松手后不弹回）
  fe = t.model.finalSelectionEnd;
  rec('reverse drag: stable on re-read', fe[0] === 52 && fe[1] === 0, JSON.stringify(fe));
  // 继续往上拖到更上面一行（模拟后续 mousemove）：仍是单行，不变成多行块
  t.model.selectionEnd = [41, 0];
  t.lines.unshift(null);
  t.term.buffer.active.getLine = (y) => (y === 0 ? mockLine(cellsFromStr('total 16', COLS)) : t.lines[y - 1]);
  t.model.selectionStart = [41, 2];
  t.model.selectionEnd = [45, 0];
  fs = t.model.finalSelectionStart;
  fe = t.model.finalSelectionEnd;
  rec('reverse drag keeps single row after anchor stays on prompt',
    fs[1] === 0 && fe[1] === 0 && fe[0] === 8, JSON.stringify([fs, fe])); // "total 16" 可见末尾 8

  // 反向拖、另一端落在起点行可见末尾之后 → 两端收到同一点（起点侧由列钳位收），不翻出反选区
  t = make();
  t.selService._activeSelectionMode = 0;
  t.model.selectionStart = [60, 2];
  t.model.selectionEnd = [70, 0];
  fs = t.model.finalSelectionStart;
  fe = t.model.finalSelectionEnd;
  rec('reverse drag: far end collapses to same point',
    JSON.stringify(fs) === JSON.stringify([52, 0]) && JSON.stringify(fe) === JSON.stringify([52, 0]),
    JSON.stringify([fs, fe]));

  // 反向拖、按下点在空白行（下方空白区）→ 同样收回左上角行
  t = make();
  t.selService._activeSelectionMode = 0;
  t.model.selectionStart = [41, 4];
  t.model.selectionEnd = [41, 0];
  fs = t.model.finalSelectionStart;
  fe = t.model.finalSelectionEnd;
  rec('reverse drag from blank row collapses', fs[1] === 0 && fe[0] === 52 && fe[1] === 0,
    JSON.stringify([fs, fe]));

  // 正当的反向多行选择（底边行有内容）保持
  t = make();
  t.selService._activeSelectionMode = 0;
  t.model.selectionStart = [45, 1];
  t.model.selectionEnd = [41, 0];
  fs = t.model.finalSelectionStart;
  fe = t.model.finalSelectionEnd;
  rec('reverse drag: content bottom row keeps multi-row selection',
    fs[0] === 41 && fs[1] === 0 && fe[0] === 45 && fe[1] === 1, JSON.stringify([fs, fe]));
}

console.log('---');
console.log(`total=${pass + fail} pass=${pass} fail=${fail}`);
process.exit(fail ? 1 : 0);
