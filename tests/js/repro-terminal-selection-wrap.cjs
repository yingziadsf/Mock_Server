/* 终端选区「方框」复现 · 窄终端折行场景
 *
 * 用户截图：窄终端里 ls -ltr 的长行折行，选中 .sh 文件名后蓝色选区
 * 向下覆盖多行成一块矩形。本脚本复现折行 + 多种选择动作（拖选 / 双击 /
 * 拖到下方空白 / 拖到下方有内容行），dump 选区模型与渲染 div 几何并截图。
 *
 * 用法：node tests/js/repro-terminal-selection-wrap.cjs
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
  .wrap{width:420px;height:340px;padding:6px;background:#fff}
  #t{width:100%;height:100%}
</style>
</head><body>
<div class="wrap"><div id="t"></div></div>
<script src="/xterm.js"></script>
<script type="module">
import { installSelectionClamp } from '/terminal-selection.js';

// 与用户截图同形：窄终端 + ls -ltr，长行折行
const LS = [
  '[root@94-xh6ls bin]# ls -ltr',
  'total 128',
  '-rw-r--r-- 1 root root 2048 Dec  3 08:43 dbc_loader.bat',
  '-rw-r--r-- 1 root root 3192 Dec  3 08:43 dbc_admin.bat',
  '-rwxr-xr-x 1 root root 512 Dec  3 12:16 dbc_admin.sh',
  '[root@94-xh6ls bin]# ',
];

window.__make = (opts) => {
  const host = document.getElementById('t');
  host.innerHTML = '';
  document.querySelector('.wrap').style.width = (opts.wrapPx || 420) + 'px';
  const term = new Terminal({
    cols: opts.cols || 38, rows: 16,
    fontSize: opts.fontSize || 16,
    lineHeight: opts.lineHeight || 1.2,
    cursorBlink: false,
    theme: { background: '#ffffff', foreground: '#1a1a2e', selectionBackground: '#2563EB' },
  });
  term.open(host);
  const clamped = opts.clamp ? installSelectionClamp(term) : false;
  term.write(LS.join('\\r\\n') + '\\r\\n');
  window.__term = term;
  return { clamped, cols: term.cols, rows: term.rows };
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
  for (let i = 0; i < 12; i++) {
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
  const divs = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    return {
      inline: d.getAttribute('style'),
      rect: { x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1) },
    };
  });
  return {
    rawStart: fmt(model.selectionStart), rawEnd: fmt(model.selectionEnd),
    startLength: model.selectionStartLength, mode: svc._activeSelectionMode,
    fs: fmt(model.finalSelectionStart), fe: fmt(model.finalSelectionEnd),
    text: term.getSelection(), divCount: divs.length, divs,
  };
};

window.__clear = () => { window.__term.clearSelection(); return true; };
window.__ready = true;
</script>
</body></html>`;

(async () => {
  const port = 9480 + (process.pid % 150);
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

  const udd = path.join(os.tmpdir(), `termsel-wrap-${Date.now()}`);
  const dbg = 9700 + (process.pid % 150);
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--force-device-scale-factor=1',
    `--remote-debugging-port=${dbg}`, `--user-data-dir=${udd}`,
    '--window-size=900,600', 'about:blank',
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

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  for (let i = 0; i < 40; i++) {
    try { if (await evalJs('window.__ready === true')) break; } catch {}
    await sleep(250);
  }

  async function press(cell, c, r) {
    await send('Input.dispatchMouseEvent', {
      type: 'mousePressed',
      x: cell.screenLeft + (c + 0.5) * cell.cw,
      y: cell.screenTop + (r + 0.5) * cell.ch,
      button: 'left', buttons: 1, clickCount: 1,
    });
  }
  async function moveTo(cell, c, r, steps = 8) {
    const x2 = cell.screenLeft + (c + 0.5) * cell.cw;
    const y2 = cell.screenTop + (r + 0.5) * cell.ch;
    const cur = await evalJs('JSON.stringify(window.__lastPt || null)').then((s) => JSON.parse(s));
    let x1 = cur ? cur[0] : x2, y1 = cur ? cur[1] : y2;
    for (let i = 1; i <= steps; i++) {
      await send('Input.dispatchMouseEvent', {
        type: 'mouseMoved',
        x: x1 + ((x2 - x1) * i) / steps,
        y: y1 + ((y2 - y1) * i) / steps,
        button: 'left', buttons: 1,
      });
      await sleep(10);
    }
    await evalJs(`window.__lastPt = ${JSON.stringify([x2, y2])}`);
  }
  async function release(cell, c, r) {
    const x = cell.screenLeft + (c + 0.5) * cell.cw;
    const y = cell.screenTop + (r + 0.5) * cell.ch;
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
    await sleep(80);
    await evalJs('window.__lastPt = null');
  }
  async function drag(cell, c1, r1, c2, r2, steps = 8) {
    await evalJs('window.__clear()');
    await press(cell, c1, r1);
    await evalJs(`window.__lastPt = ${JSON.stringify([cell.screenLeft + (c1 + 0.5) * cell.cw, cell.screenTop + (r1 + 0.5) * cell.ch])}`);
    await moveTo(cell, c2, r2, steps);
    await release(cell, c2, r2);
    return JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));
  }

  const report = {};
  for (const clamp of [true, false]) {
    await evalJs(`JSON.stringify(window.__make(${JSON.stringify({ clamp, cols: 38, fontSize: 16 })}))`);
    await sleep(250);
    const cell = JSON.parse(await evalJs('JSON.stringify(window.__cell())'));
    const lines = JSON.parse(await evalJs('JSON.stringify(window.__lines())'));
    const r = { cell, lines };
    // 折行结构：找出 dbc_admin.sh 所在的视觉行（续行）
    const shRow = lines.findIndex((l) => l && l.wrapped && l.text.includes('dbc_admin.sh'));
    r.shRow = shRow;
    const row = shRow >= 0 ? shRow : 5;
    // A: 在文件名行内横向拖（不跨越）
    r.a_inline = await drag(cell, 2, row, 12, row);
    // B: 从文件名行拖到下一视觉行（行首）
    r.b_nextRow = await drag(cell, 2, row, 0, row + 1);
    // C: 双击文件名（第 6 列）
    await evalJs('window.__clear()');
    const bx = cell.screenLeft + (6 + 0.5) * cell.cw;
    const by = cell.screenTop + (row + 0.5) * cell.ch;
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: bx, y: by, button: 'left', buttons: 1, clickCount: 2 });
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: bx, y: by, button: 'left', buttons: 0, clickCount: 2 });
    await sleep(120);
    r.c_dblclick = JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));
    // D: 三击整行
    await evalJs('window.__clear()');
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: bx, y: by, button: 'left', buttons: 1, clickCount: 3 });
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: bx, y: by, button: 'left', buttons: 0, clickCount: 3 });
    await sleep(120);
    r.d_tripleclick = JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));
    report[`clamp=${clamp}`] = r;

    // 截图（clamp=true 时把 A 场景选区留着）
    if (clamp) {
      await drag(cell, 2, row, 12, row + 1);
      const shot = await send('Page.captureScreenshot', { format: 'png' });
      fs.writeFileSync(path.resolve(ROOT, `terminal-wrap-${clamp}.png`), Buffer.from(shot.data, 'base64'));
    }
  }

  fs.writeFileSync(path.resolve(ROOT, 'terminal-selection-wrap.json'), JSON.stringify(report, null, 2));
  for (const [k, v] of Object.entries(report)) {
    console.log('\n### ' + k, 'shRow=' + v.shRow, JSON.stringify(v.cell));
    v.lines.forEach((l) => l && console.log(`   row${l.i} wrapped=${l.wrapped} ${JSON.stringify(l.text)}`));
    for (const s of ['a_inline', 'b_nextRow', 'c_dblclick', 'd_tripleclick']) {
      const d = v[s];
      console.log(` ${s}: raw=${JSON.stringify(d.rawStart)}->${JSON.stringify(d.rawEnd)} len=${d.startLength} mode=${d.mode} fs=${JSON.stringify(d.fs)} fe=${JSON.stringify(d.fe)} divs=${d.divCount}`);
      console.log(`    text=${JSON.stringify(d.text)}`);
      d.divs.forEach((x) => console.log('    ', x.inline, '| rect=' + JSON.stringify(x.rect)));
    }
  }
  cleanup();
  process.exit(0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
