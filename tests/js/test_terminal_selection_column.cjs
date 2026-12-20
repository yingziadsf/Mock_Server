/* 真实 xterm 选区回归：列选择（Alt 起手拖）裁边 + 反向拖选收口（第六十五批）
 *
 * 现场形态：切换用户后框选目录里的文件名，选择框往下外扩——
 *   ① Alt 起手拖 = xterm SelectionMode.COLUMN，矩形原样按两个角画，
 *      拖到提示符行 / 空白行上就多铺一行（之前钳位对列模式直接放行）；
 *   ② 从下往上拖时 startRow 取的是裸 selectionStart（底边），钳位整条被跳过，
 *      结果 3 行满宽色块。
 *
 * 按用户截图还原屏幕（200 列、ls -lt、文件名挂链接、末行提示符），
 * headless Edge + CDP 真实鼠标事件，断言 xterm 选区层（.xterm-selection div）
 * 的行数/列范围与 getSelection() 文本。
 * 用法：node tests/js/test_terminal_selection_column.cjs
 *   SHOT=1          另存每个手势的局部截图到 %TEMP%/selcol/（默认不截图）
 *   TERM_SEL_JS=…   指定其它版本的 terminal-selection.js 做修复前后对照
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const SHOT = !!process.env.SHOT;
const OUT = path.join(os.tmpdir(), 'selcol');
if (SHOT) fs.mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let pass = 0;
let fail = 0;
const rec = (name, ok, detail = '') => {
  if (ok) { pass += 1; console.log('PASS ' + name); } else { fail += 1; console.log('FAIL ' + name + (detail ? ' -> ' + detail : '')); }
};

const HOST = 'jcrmcachetools-crm205-6ccbdc67f4-wrjpg';
const P_BIN = `[root@${HOST} bin]# `;
const P_HOME = `[root@${HOST} home]# `;
const G = '\x1b[0;32m';   // ls --color：可执行文件名
const DIR = '\x1b[0;34m'; // 目录
const R = '\x1b[0m';

const BIN_LINES = [
  `${P_HOME}cd cachetools`,
  `${P_BIN}ls -lt`,
  'total 16',
  '-rw-rw-r-- 1 tbcs tbcs 238 Oct 10 08:42 dbc_loader.bat',
  '-rw-rw-r-- 1 tbcs tbcs 235 Oct 10 08:42 dbc_admin.bat',
  `-rwxr-xr-x 1 tbcs tbcs 241 Oct 29 08:00 ${G}dbc_admin.sh${R}`,
  `-rwxr-xr-x 1 tbcs tbcs 288 Oct 29 08:00 ${G}dbc_health.sh${R}`,
  P_BIN,
];
const HOME_LINES = [
  '-rw-r--r-- 1 root root  393 Apr 23  2026 readinessProbe.json',
  '-rw-r--r-- 1 root root  393 Apr 23  2026 livenessProbe.sh',
  `-rw-r--r-- 1 root root 2620 Apr 23  2026 ${G}datasource.bean${R}`,
  `drwxr-xr-x 3 root root   26 Oct 10 10:06 ${DIR}agentlib${R}`,
  `drwxr-xr-x 1 root root  210 Oct 29 08:00 ${DIR}cachetools${R}`,
  `drwx------ 2 tbcs tbcs   92 Oct 29 08:00 ${DIR}tbcs${R}`,
];

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css">
<style>html,body{margin:0;background:#fff}#t{padding:8px}</style>
</head><body><div id="t"></div><script src="/xterm.js"></script><script type="module">
import { installSelectionClamp, installSelectionDragGuard } from '/terminal-selection.js';
window.__make = (opts) => {
  const host = document.getElementById('t');
  if (window.__term) { try { window.__term.dispose(); } catch (e) {} }
  host.innerHTML = '';
  const term = new Terminal({ cols: opts.cols, rows: opts.rows, fontSize: 14, cursorBlink: false,
    cursorStyle: 'bar', cursorWidth: 2,
    theme: { background: '#fff', foreground: '#1a1a2e', cursor: '#2563EB', selectionBackground: '#DBEAFE',
      green: '#237804', blue: '#2563EB' } });
  term.open(host);
  window.__clamp = installSelectionClamp(term);
  installSelectionDragGuard(term);
  // 文件名链接（模拟 registerFileLinks：双击文件名时 xterm 选中链接范围）
  term.registerLinkProvider({ provideLinks(y, cb) {
    const line = term.buffer.active.getLine(y - 1);
    const text = line ? line.translateToString(true) : '';
    const links = [];
    const re = /[A-Za-z0-9_-]+\\.[A-Za-z0-9]+/g; let m;
    while ((m = re.exec(text)) !== null) {
      links.push({ text: m[0], range: { start: { x: m.index + 1, y }, end: { x: m.index + m[0].length + 1, y } },
        activate() {} });
    }
    cb(links.length ? links : undefined);
  } });
  window.__term = term;
  return new Promise((res) => term.write(opts.data, () => {
    term.focus();
    res({ cols: term.cols, rows: term.rows, clamp: window.__clamp });
  }));
};
window.__cell = () => {
  const term = window.__term;
  const r = document.querySelector('.xterm-screen').getBoundingClientRect();
  const rr = document.querySelector('.xterm-rows > div').getBoundingClientRect();
  return { left: r.left, top: r.top, cw: r.width / term.cols, ch: rr.height };
};
window.__geom = () => {
  const term = window.__term; const b = term.buffer.active;
  let D = -1;
  for (let y = b.length - 1; y >= 0; y -= 1) {
    const t = b.getLine(y).translateToString(true).trimEnd();
    if (t.endsWith('bin]#')) { D = y; break; }
  }
  return { baseY: b.baseY, ydisp: b.viewportY, cursorY: b.baseY + b.cursorY, cursorX: b.cursorX, D };
};
window.__sel = () => {
  const term = window.__term;
  const svc = term._core._selectionService; const m = svc._model;
  const c = window.__cell();
  const divs = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    return { row: Math.round((r.top - c.top) / c.ch), rows: Math.round(r.height / c.ch),
      c0: +((r.left - c.left) / c.cw).toFixed(2), c1: +((r.right - c.left) / c.cw).toFixed(2) };
  });
  return { mode: svc._activeSelectionMode, fs: m.finalSelectionStart ? [...m.finalSelectionStart] : null,
    fe: m.finalSelectionEnd ? [...m.finalSelectionEnd] : null, dragAmt: svc._dragScrollAmount,
    text: term.getSelection(), divs };
};
window.__ready = true;
</script></body></html>`;

(async () => {
  const port = 9700 + (process.pid % 200);
  const dbg = 9900 + (process.pid % 200);
  const udd = path.join(os.tmpdir(), `selcol-${Date.now()}`);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(PAGE); return; }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
      '/terminal-selection.js': process.env.TERM_SEL_JS || path.join(ROOT, 'frontend/src/utils/terminal-selection.js'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));
  const edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--force-device-scale-factor=1', `--remote-debugging-port=${dbg}`,
    `--user-data-dir=${udd}`, '--window-size=1900,1000', 'about:blank'], { stdio: 'ignore' });
  const cleanup = () => { try { edge.kill(); } catch {} try { server.close(); } catch {} };
  process.on('exit', cleanup);
  const getJson = (u) => new Promise((res, rej) => http.get(u, (r) => {
    let b = ''; r.on('data', (c) => (b += c)); r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { rej(e); } });
  }).on('error', rej));
  let wsUrl; const t0 = Date.now();
  while (Date.now() - t0 < 20000) {
    try { const l = await getJson(`http://127.0.0.1:${dbg}/json/list`); const pg = l.find((x) => x.type === 'page'); if (pg) { wsUrl = pg.webSocketDebuggerUrl; break; } } catch {}
    await sleep(250);
  }
  if (!wsUrl) throw new Error('edge not up');
  const ws = new WebSocket(wsUrl); let id = 0; const pend = new Map();
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString());
    if (m.method === 'Runtime.exceptionThrown') console.error('PAGE_EXC', JSON.stringify(m.params.exceptionDetails).slice(0, 600));
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); }
  });
  const send = (method, params = {}) => new Promise((res, rej) => { const k = ++id; pend.set(k, { res, rej }); ws.send(JSON.stringify({ id: k, method, params })); });
  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500));
    return r.result.value;
  };
  await send('Page.enable'); await send('Runtime.enable');
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  for (let i = 0; i < 40; i += 1) { try { if (await evalJs('window.__ready === true')) break; } catch {} await sleep(200); }

  const mouse = (type, x, y, extra = {}) => send('Input.dispatchMouseEvent', {
    type, x, y, button: type === 'mouseMoved' ? 'none' : 'left',
    buttons: type === 'mouseReleased' ? 0 : (type === 'mouseMoved' && extra.buttons == null ? 0 : 1),
    clickCount: 1, ...extra,
  });

  const filler = (n) => Array.from({ length: n }, (_, i) => `-rw-r--r-- 1 root root  3192 Dec  3 12:16 filler_${String(i).padStart(3, '0')}.log`);
  const LINES = () => [...HOME_LINES, ...BIN_LINES];

  async function scenario(tag, data) {
    const meta = await evalJs(`window.__make(${JSON.stringify({ cols: 200, rows: 38, data })})`);
    await sleep(250);
    const cell = await evalJs('window.__cell()');
    const g = await evalJs('window.__geom()');
    const D = g.D;                             // 提示符行（缓冲区绝对行）
    const vy = (absRow) => absRow - g.ydisp;   // 视口行
    const ctx = { tag, meta, g, D, B: D - 2, C: D - 1, cell, vy,
      px: (col) => cell.left + (col + 0.5) * cell.cw,
      py: (vr) => cell.top + (vr + 0.5) * cell.ch };
    rec(`${tag}: 钳位已安装 + 提示符行已定位`, meta.clamp === true && D > 0, JSON.stringify({ meta, D }));
    return ctx;
  }
  async function moves(x1, y1, x2, y2, steps, extra) {
    for (let k = 1; k <= steps; k += 1) {
      await mouse('mouseMoved', x1 + ((x2 - x1) * k) / steps, y1 + ((y2 - y1) * k) / steps, { buttons: 1, ...extra });
      await sleep(15);
    }
  }
  async function drag(c, from, to, extra = {}) {
    await mouse('mousePressed', c.px(from[0]), c.py(c.vy(from[1])), { modifiers: extra.mod || 0 });
    await sleep(30);
    await moves(c.px(from[0]), c.py(c.vy(from[1])), c.px(to[0]), c.py(c.vy(to[1])), 8, { modifiers: extra.mod || 0 });
    await sleep(120);
    const during = await evalJs('window.__sel()');
    if (!extra.hold) {
      await mouse('mouseReleased', c.px(to[0]), c.py(c.vy(to[1])), { modifiers: extra.mod || 0 });
      await sleep(80);
    }
    const st = await evalJs('window.__sel()');
    return { during, st };
  }
  // 选区层总行数（多段 div 的高度和）与覆盖的视口行范围
  const rowsOf = (st) => st.divs.reduce((a, d) => a + d.rows, 0);
  // 局部截图：倒数第 4 个文件行起共 9 行（含提示符行下方的空白行），2 倍图
  async function shot(c, name) {
    if (!SHOT) return;
    const { cell } = c;
    const clip = { x: cell.left, y: cell.top + c.vy(c.B - 2) * cell.ch, width: cell.cw * 62, height: cell.ch * 9, scale: 2 };
    const s = await send('Page.captureScreenshot', { format: 'png', clip });
    fs.writeFileSync(path.join(OUT, `${name}.png`), Buffer.from(s.data, 'base64'));
  }

  /* ── 布局 1：提示符在屏幕最后一行（有回滚，baseY>0）────────────── */
  const L1 = [...filler(40), ...LINES()].join('\r\n');

  let c = await scenario('L1', L1);

  // ① Alt 列选拖到提示符行：矩形应停在最后一个文件行（2 行），不铺到提示符
  let r = await drag(c, [41, c.B], [52, c.D], { mod: 1 });
  rec('L1 Alt 列选 → 提示符行：进入列模式', r.st.mode === 3, String(r.st.mode));
  rec('L1 Alt 列选 → 提示符行：矩形 2 行（不铺到提示符行）', rowsOf(r.st) === 2
    && r.st.fs[1] === c.B && r.st.fe[1] === c.C, JSON.stringify({ fs: r.st.fs, fe: r.st.fe, divs: r.st.divs }));
  rec('L1 Alt 列选 → 提示符行：拖拽过程中同样 2 行', rowsOf(r.during) === 2, JSON.stringify(r.during.divs));
  rec('L1 Alt 列选 → 提示符行：文本只含两个文件名的列片段',
    r.st.text === 'bc_admin.sh\r\nbc_health.s', JSON.stringify(r.st.text));
  await shot(c, `L1-alt-to-prompt${process.env.SHOT_SUFFIX || ''}`);

  // ② Alt 列选正当多行（底边行有内容）：原样保留
  r = await drag(c, [41, c.B], [52, c.C], { mod: 1 });
  rec('L1 Alt 列选 → 最后一个文件行：2 行矩形保持', rowsOf(r.st) === 2
    && r.st.fe[1] === c.C, JSON.stringify({ fe: r.st.fe, divs: r.st.divs }));

  // ③ 普通拖选到提示符行（第六十四批行为，不得回归）：收回起点行
  r = await drag(c, [41, c.B], [41, c.D]);
  rec('L1 普通拖选 → 提示符行：仍收回起点行（无回归）', rowsOf(r.st) === 1
    && r.st.fs[1] === c.B && r.st.fe[1] === c.B && r.st.text === 'bc_admin.sh',
    JSON.stringify({ fs: r.st.fs, fe: r.st.fe, text: r.st.text }));

  // ④ 反向拖：按下点在提示符行（手滑一行），往上拖到文件名行 → 之前 3 行满宽
  r = await drag(c, [41, c.D], [41, c.B]);
  rec('L1 反向拖（提示符行起手 → 上拖）：不再满宽多行', rowsOf(r.st) === 1
    && r.st.fe[1] === c.B && r.st.fs[1] === c.B, JSON.stringify({ fs: r.st.fs, fe: r.st.fe, divs: r.st.divs }));
  rec('L1 反向拖：文本只有起点行的文件名片段', r.st.text === 'bc_admin.sh', JSON.stringify(r.st.text));
  await shot(c, `L1-reverse-from-prompt${process.env.SHOT_SUFFIX || ''}`);

  // ⑤ 正当的反向多行选择（底边行有内容）保持
  r = await drag(c, [45, c.C], [41, c.B]);
  rec('L1 反向拖（文件行起手 → 上拖到另一文件行）：多行选择保持', rowsOf(r.st) === 2
    && r.st.fs[1] === c.B && r.st.fe[1] === c.C, JSON.stringify({ fs: r.st.fs, fe: r.st.fe, divs: r.st.divs }));

  // ⑥ 双击文件名后下拖（词模式）到提示符行：收回该词（先单击一次，第二击才算 detail=2）
  await mouse('mousePressed', c.px(41), c.py(c.vy(c.B)));
  await mouse('mouseReleased', c.px(41), c.py(c.vy(c.B)));
  await sleep(60);
  await mouse('mousePressed', c.px(41), c.py(c.vy(c.B)), { clickCount: 2 });
  await sleep(30);
  const dbl = await evalJs('window.__sel()');
  rec('L1 双击文件名：进入词模式并选中整个文件名', dbl.mode === 1 && dbl.text === 'dbc_admin.sh',
    JSON.stringify({ mode: dbl.mode, text: dbl.text }));
  await moves(c.px(41), c.py(c.vy(c.B)), c.px(41), c.py(c.vy(c.D)), 8);
  await sleep(120);
  await mouse('mouseReleased', c.px(41), c.py(c.vy(c.D)));
  await sleep(80);
  r = { st: await evalJs('window.__sel()') };
  rec('L1 双击后下拖到提示符行：仍只选中该文件名（无回归）', rowsOf(r.st) === 1
    && r.st.text === 'dbc_admin.sh', JSON.stringify({ text: r.st.text, divs: r.st.divs }));

  // ⑦ 普通拖出终端下边缘（第六十一批行为，不得回归）
  await mouse('mousePressed', c.px(41), c.py(c.vy(c.B)));
  await sleep(30);
  const below = c.cell.top + 38 * c.cell.ch + 14;
  await moves(c.px(41), c.py(c.vy(c.B)), c.px(41), below, 6);
  await sleep(220);
  const outDrag = await evalJs('window.__sel()');
  await mouse('mouseReleased', c.px(41), below);
  await sleep(80);
  const outRel = await evalJs('window.__sel()');
  rec('L1 拖出下边缘：拖拽中与松手后都是 1 行（无回归）',
    rowsOf(outDrag) === 1 && rowsOf(outRel) === 1 && outRel.fe[1] === c.B,
    JSON.stringify({ during: outDrag.divs, after: outRel.divs }));

  /* ── 布局 2：清屏后 ls，提示符下方全是空白行（baseY=0）────────── */
  const L2 = LINES().join('\r\n');
  c = await scenario('L2', L2);

  // ⑧ Alt 列选一路拖到下面两行空白：矩形停在最后一个文件行
  r = await drag(c, [41, c.B], [52, c.D + 2], { mod: 1 });
  rec('L2 Alt 列选 → 下方空白行：矩形 2 行（不铺空白行）', rowsOf(r.st) === 2
    && r.st.fe[1] === c.C, JSON.stringify({ fe: r.st.fe, divs: r.st.divs }));
  await shot(c, `L2-alt-to-blank${process.env.SHOT_SUFFIX || ''}`);

  // ⑨ Alt 列选从空白行起手往上拖到文件行：顶边空白... 底边空白裁掉
  r = await drag(c, [52, c.D + 2], [41, c.B], { mod: 1 });
  rec('L2 Alt 列选（空白行起手 → 上拖到文件行）：矩形 2 行', rowsOf(r.st) === 2
    && r.st.fs[1] === c.B && r.st.fe[1] === c.C, JSON.stringify({ fs: r.st.fs, fe: r.st.fe, divs: r.st.divs }));

  // ⑩ 普通拖选到提示符行再往下空白（第六十一/六十四批行为，不得回归）
  r = await drag(c, [41, c.B], [41, c.D + 2]);
  rec('L2 普通拖选 → 下方空白：收回起点行（无回归）', rowsOf(r.st) === 1
    && r.st.fe[1] === c.B && r.st.text === 'bc_admin.sh', JSON.stringify({ fe: r.st.fe, text: r.st.text }));

  console.log('---');
  console.log(`total=${pass + fail} pass=${pass} fail=${fail}`);
  cleanup(); process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
