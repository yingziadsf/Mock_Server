/* 终端选区「往下延伸成方块」全路径复现（真实 xterm 5.3 + CDP 鼠标事件）
 *
 * 上一次修复假设「mouseup 丢失 → 拖拽监听残留」，守卫判据是
 * _dragScrollIntervalTimer 仍在。本脚本把所有可能让 selectionEnd 自己
 * 往下跑的路径都跑一遍，逐条记录：
 *   - 守卫是否真的装上（__mockSelectionDragGuard）
 *   - 收尾次数（__mockSelectionGuardHits）
 *   - selectionStart/End、finalSelection、_activeSelectionMode
 *   - DOM 里 .xterm-selection 矩形数量与几何（多行满宽块 = 方块）
 *
 * 场景（每场景都先 clearSelection）：
 *   s1 单击行内 → 松开 → 移开鼠标
 *   s2 行内横向拖选 → 松开 → 移开鼠标
 *   s3 拖选文件名 → 松开 → 往下移动鼠标
 *   s4 双击选词 → 松开 → 往下移动鼠标
 *   s5 拖到终端外（y 超出）→ 在 document 上松开 → 再移动
 *   s6 拖选 → 在终端内松开 → 用滚轮滚动
 *   s7 折行行：拖选文件名（跨视觉行）
 *   s8 三击选中整行 → 移开鼠标
 *
 * 用法：node tests/js/repro-selection-stretch.cjs
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const PAGE = `<!doctype html>
<html><head>
<meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css">
<style>
  html,body{margin:0;background:#111}
  /* 与线上一致：终端窄，ls -ltr 的长行会折行 */
  .wrap{width:470px;height:360px;padding:8px;background:#fff}
  #t{width:100%;height:100%}
</style>
</head><body>
<div class="wrap"><div id="t"></div></div>
<script src="/xterm.js"></script>
<script type="module">
import { installSelectionClamp, installSelectionDragGuard } from '/terminal-selection.js';

// 前两行是长行（会折行），后几行是短行——和用户截图同形
const LS = [
  '[root@94-xh6ls bin]# ls -ltr',
  'total 128',
  '-rw-r--r-- 1 root root 2048 Dec  3 08:42 dbc_loader.bat',
  '-rw-r--r-- 1 root root 3192 Dec  3 08:42 dbc_admin.bat',
  '-rwxr-xr-x 1 root root 512 Dec  3 08:00 dbc_admin.sh',
  '[root@94-xh6ls bin]# ',
];

window.__make = (opts) => {
  const host = document.getElementById('t');
  host.innerHTML = '';
  document.querySelector('.wrap').style.width = (opts.wrapPx || 470) + 'px';
  const term = new Terminal({
    cols: opts.cols || 44, rows: 18,
    fontSize: opts.fontSize || 15,
    lineHeight: 1.2,
    cursorBlink: false,
    theme: { background: '#ffffff', foreground: '#1a1a2e' },
  });
  term.open(host);
  const clamped = installSelectionClamp(term);
  const dispose = installSelectionDragGuard(term);
  term.write(LS.join('\\r\\n') + '\\r\\n');
  window.__term = term;
  window.__disposeGuard = dispose;
  return { clamped, guard: !!term.__mockSelectionDragGuard, cols: term.cols, rows: term.rows };
};

window.__cell = () => {
  const term = window.__term;
  const screen = document.querySelector('.xterm-screen');
  const r = screen.getBoundingClientRect();
  const rowEl = document.querySelector('.xterm-rows > div');
  const rr = rowEl.getBoundingClientRect();
  return { screenLeft: r.left, screenTop: r.top, cw: r.width / term.cols, ch: rr.height, cols: term.cols };
};

window.__lines = () => {
  const buf = window.__term.buffer.active;
  const out = [];
  for (let i = 0; i < 14; i++) {
    const l = buf.getLine(i);
    if (!l) { out.push(null); continue; }
    out.push({ i, wrapped: l.isWrapped, text: l.translateToString(true) });
  }
  return out;
};

window.__selInfo = () => {
  const term = window.__term;
  const svc = term._core._selectionService;
  const model = svc._model;
  const fmt = (p) => (p ? [p[0], p[1]] : null);
  const screen = document.querySelector('.xterm-screen').getBoundingClientRect();
  const divs = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    return {
      x: +(r.x - screen.x).toFixed(0), y: +(r.y - screen.y).toFixed(0),
      w: +r.width.toFixed(0), h: +r.height.toFixed(0),
    };
  });
  // 方块判定：某个矩形高度覆盖 >=2 行，或存在高度 > 1.6 行高的矩形
  const cellH = document.querySelector('.xterm-rows > div').getBoundingClientRect().height;
  const tallest = divs.reduce((m, d) => Math.max(m, d.h), 0);
  return {
    rawStart: fmt(model.selectionStart), rawEnd: fmt(model.selectionEnd),
    startLength: model.selectionStartLength, mode: svc._activeSelectionMode,
    fs: fmt(model.finalSelectionStart), fe: fmt(model.finalSelectionEnd),
    dragging: !!svc._dragScrollIntervalTimer, dragAmt: svc._dragScrollAmount,
    text: term.getSelection(), divCount: divs.length,
    tallestRows: +(tallest / cellH).toFixed(2),
    divs,
  };
};

window.__clear = () => { window.__term.clearSelection(); return true; };
window.__ready = true;
</script>
</body></html>`;

(async () => {
  const port = 9520 + (process.pid % 120);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/' || u === '/index.html') {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(PAGE);
      return;
    }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
      '/terminal-selection.js': path.join(ROOT, 'frontend/src/utils/terminal-selection.js'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end('nope'); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));

  const udd = path.join(os.tmpdir(), `termsel-stretch-${Date.now()}`);
  const dbg = 9760 + (process.pid % 120);
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--force-device-scale-factor=1',
    `--remote-debugging-port=${dbg}`, `--user-data-dir=${udd}`,
    '--window-size=1000,700', 'about:blank',
  ], { stdio: 'ignore' });
  const cleanup = () => {
    try { edge.kill(); } catch {}
    try { server.close(); } catch {}
    try { fs.rmSync(udd, { recursive: true, force: true }); } catch {}
  };
  process.on('exit', cleanup);

  let wsUrl;
  const t0 = Date.now();
  const getJson = (u) => new Promise((res, rej) => http.get(u, (r) => {
    let b = ''; r.on('data', (c) => (b += c));
    r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { rej(e); } });
  }).on('error', rej));
  while (Date.now() - t0 < 20000) {
    try {
      const l = await getJson(`http://127.0.0.1:${dbg}/json/list`);
      const pg = l.find((x) => x.type === 'page');
      if (pg) { wsUrl = pg.webSocketDebuggerUrl; break; }
    } catch {}
    await sleep(250);
  }
  if (!wsUrl) throw new Error('edge devtools not up');

  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pend = new Map();
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString());
    if (m.id && pend.has(m.id)) {
      const p = pend.get(m.id); pend.delete(m.id);
      m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result);
    }
  });
  const send = (method, params = {}) => new Promise((res, rej) => {
    const k = ++id; pend.set(k, { res, rej });
    ws.send(JSON.stringify({ id: k, method, params }));
  });
  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 600));
    return r.result.value;
  };
  const info = async () => JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  for (let i = 0; i < 40; i++) {
    try { if (await evalJs('window.__ready === true')) break; } catch {}
    await sleep(250);
  }

  let cell = null;
  let lines = null;
  const pt = (c, r) => ({
    x: cell.screenLeft + (c + 0.5) * cell.cw,
    y: cell.screenTop + (r + 0.5) * cell.ch,
  });

  async function press(c, r, clickCount = 1, modifiers = 0) {
    const p = pt(c, r);
    await send('Input.dispatchMouseEvent', {
      type: 'mousePressed', x: p.x, y: p.y, button: 'left', buttons: 1, clickCount, modifiers,
    });
  }
  async function moveTo(c, r, buttons = 0, steps = 6) {
    const p = pt(c, r);
    const from = JSON.parse(await evalJs('JSON.stringify(window.__lastPt || null)')) || [p.x, p.y];
    for (let i = 1; i <= steps; i++) {
      await send('Input.dispatchMouseEvent', {
        type: 'mouseMoved',
        x: from[0] + ((p.x - from[0]) * i) / steps,
        y: from[1] + ((p.y - from[1]) * i) / steps,
        button: 'left', buttons,
      });
      await sleep(8);
    }
    await evalJs(`window.__lastPt = ${JSON.stringify([p.x, p.y])}`);
  }
  async function release(c, r, clickCount = 1, modifiers = 0) {
    const p = pt(c, r);
    await send('Input.dispatchMouseEvent', {
      type: 'mouseReleased', x: p.x, y: p.y, button: 'left', buttons: 0, clickCount, modifiers,
    });
    await sleep(80);
    await evalJs('window.__lastPt = null');
  }
  async function moveOutside(buttons = 0) {
    // 移到终端下方很远处（仍在同一 document 上），模拟鼠标在空白处移动
    const x = cell.screenLeft + cell.cw * 5;
    const y = cell.screenTop + cell.ch * 17.5;
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'left', buttons });
    await sleep(60);
    await evalJs(`window.__lastPt = ${JSON.stringify([x, y])}`);
  }

  const report = {};
  await evalJs(`JSON.stringify(window.__make(${JSON.stringify({ cols: 44 })}))`);
  await sleep(300);
  cell = JSON.parse(await evalJs('JSON.stringify(window.__cell())'));
  lines = JSON.parse(await evalJs('JSON.stringify(window.__lines())'));
  report.setup = {
    init: JSON.parse(await evalJs(`JSON.stringify({ guard: !!window.__term.__mockSelectionDragGuard, hits: window.__term.__mockSelectionGuardHits || 0 })`)),
    cell, lines,
  };
  // 选目标行：折行后 dbc_admin.sh 的「.sh 段」落在续行（wrapped=true）
  const shRow = lines.findIndex((l) => l && l.wrapped && l.text.includes('admin.sh'));
  const shRowAny = lines.findIndex((l) => l && l.text.includes('admin.sh'));
  report.setup.shRow = shRow;
  report.setup.shRowAny = shRowAny;
  if (shRow < 0 || !lines[shRow]) {
    console.log('!! 未找到 admin.sh 续行，先打印折行结构：');
    lines.forEach((l) => l && console.log(`  row${l.i} wrapped=${l.wrapped} len=${l.text.length} ${JSON.stringify(l.text)}`));
    console.log('cell=', JSON.stringify(cell));
    fs.writeFileSync(path.resolve(ROOT, 'terminal-selection-stretch.json'), JSON.stringify(report, null, 2));
    cleanup();
    process.exit(2);
  }
  const shCol = lines[shRow].text.indexOf('admin.sh');
  // 短行：直接用第一个 ls 内容行（row2 首段），列取固定偏移避免折行陷阱
  const shortRow = lines.findIndex((l) => l && !l.wrapped && l.text.includes('-rw-'));
  const shortCol = 6;
  report.setup.shCol = shCol;
  report.setup.shortRow = shortRow;
  report.setup.shortCol = shortCol;

  const scen = {};

  // s1 单击行内 → 松开 → 移开鼠标
  await evalJs('window.__clear()');
  await press(shortCol + 3, shortRow);
  await release(shortCol + 3, shortRow);
  const s1a = await info();
  await moveTo(shortCol + 6, shortRow + 3, 0);
  await sleep(120);
  const s1b = await info();
  scen.s1_click_then_move = { afterClick: s1a, afterMove: s1b };

  // s2 行内横向拖选 → 松开 → 移开鼠标
  await evalJs('window.__clear()');
  await press(shortCol, shortRow);
  await moveTo(shortCol + 12, shortRow, 1);
  await release(shortCol + 12, shortRow);
  const s2a = await info();
  await moveTo(shortCol + 4, shortRow + 3, 0);
  await sleep(120);
  const s2b = await info();
  scen.s2_drag_then_move = { afterDrag: s2a, afterMove: s2b };

  // s3 拖选文件名 → 松开 → 往下移动
  await evalJs('window.__clear()');
  await press(shortCol, shortRow);
  await moveTo(shortCol + 14, shortRow, 1);
  await release(shortCol + 14, shortRow);
  const s3a = await info();
  await moveTo(shortCol + 2, shRow + 2, 0);
  await sleep(120);
  const s3b = await info();
  scen.s3_drag_name_then_move_down = { afterDrag: s3a, afterMove: s3b };

  // s4 双击选词 → 松开 → 往下移动
  await evalJs('window.__clear()');
  const dx = pt(shortCol + 4, shortRow);
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: dx.x, y: dx.y, button: 'left', buttons: 1, clickCount: 2 });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: dx.x, y: dx.y, button: 'left', buttons: 0, clickCount: 2 });
  await sleep(120);
  const s4a = await info();
  await moveTo(shortCol + 8, shortRow + 4, 0);
  await sleep(120);
  const s4b = await info();
  scen.s4_dblclick_then_move = { afterDbl: s4a, afterMove: s4b };

  // s5 拖到终端外松开 → 再移动（mouseup 落在视口外）
  await evalJs('window.__clear()');
  await press(shortCol, shortRow);
  const outX = cell.screenLeft + cell.cw * 6;
  const outY = cell.screenTop + cell.ch * 16.4; // 终端已到视口底部附近
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: outX, y: outY, button: 'left', buttons: 1 });
  await sleep(60);
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: outX, y: outY, button: 'left', buttons: 0, clickCount: 1 });
  await sleep(90);
  const s5a = await info();
  await moveTo(shortCol + 3, shortRow + 2, 0);
  await sleep(120);
  const s5b = await info();
  scen.s5_release_outside_then_move = { afterRelease: s5a, afterMove: s5b };

  // s6 拖选 → 终端内松开 → 滚轮
  await evalJs('window.__clear()');
  await press(shortCol, shortRow);
  await moveTo(shortCol + 10, shortRow, 1);
  await release(shortCol + 10, shortRow);
  const s6a = await info();
  await send('Input.dispatchMouseEvent', {
    type: 'mouseWheel', x: cell.screenLeft + cell.cw * 4, y: cell.screenTop + cell.ch * 4,
    deltaX: 0, deltaY: 120, button: 'none', buttons: 0,
  });
  await sleep(150);
  const s6b = await info();
  scen.s6_drag_then_wheel = { afterDrag: s6a, afterWheel: s6b };

  // s7 折行行：选中 .sh 文件名（跨视觉行）
  await evalJs('window.__clear()');
  await press(shCol, shRow);
  await moveTo(shCol + 11, shRow, 1);
  await release(shCol + 11, shRow);
  await sleep(90);
  scen.s7_wrapped_pick = await info();

  // s8 三击整行 → 移开鼠标
  await evalJs('window.__clear()');
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: dx.x, y: dx.y, button: 'left', buttons: 1, clickCount: 3 });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: dx.x, y: dx.y, button: 'left', buttons: 0, clickCount: 3 });
  await sleep(120);
  const s8a = await info();
  await moveTo(shortCol + 2, shortRow + 3, 0);
  await sleep(120);
  const s8b = await info();
  scen.s8_triple_then_move = { afterTriple: s8a, afterMove: s8b };

  report.scenarios = scen;
  report.guardFinal = JSON.parse(await evalJs(
    `JSON.stringify({ guard: !!window.__term.__mockSelectionDragGuard, hits: window.__term.__mockSelectionGuardHits || 0, err: window.__term.__mockSelectionGuardError || null })`));

  fs.writeFileSync(path.resolve(ROOT, 'terminal-selection-stretch.json'), JSON.stringify(report, null, 2));

  const fmt = (d) => `fs=${JSON.stringify(d.fs)} fe=${JSON.stringify(d.fe)} mode=${d.mode} drag=${d.dragging} divs=${d.divCount} tallestRows=${d.tallestRows}`;
  console.log('setup:', JSON.stringify(report.setup.init), 'cell=', JSON.stringify(cell));
  console.log(`shRow=${report.setup.shRow} shCol=${report.setup.shCol} shortRow=${report.setup.shortRow} shortCol=${report.setup.shortCol}`);
  lines.forEach((l) => l && console.log(`  row${l.i} wrapped=${l.wrapped} len=${l.text.length} ${JSON.stringify(l.text)}`));
  for (const [k, v] of Object.entries(scen)) {
    console.log('\n## ' + k);
    if (typeof v.divCount === 'number') {
      console.log('  ' + fmt(v));
      v.divs.forEach((x) => console.log(`     div x=${x.x} y=${x.y} w=${x.w} h=${x.h}`));
      continue;
    }
    for (const [stage, d] of Object.entries(v)) {
      console.log(`  ${stage}: ${fmt(d)}`);
      if (d.divCount > 1 || d.tallestRows > 1.5) {
        d.divs.forEach((x) => console.log(`     div x=${x.x} y=${x.y} w=${x.w} h=${x.h}`));
      }
    }
  }
  console.log('\nguardFinal:', JSON.stringify(report.guardFinal));
  cleanup();
  process.exit(0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
