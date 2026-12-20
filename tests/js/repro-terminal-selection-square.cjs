/* 终端选区「方框」复现：真实 xterm 5.3 + CDP 鼠标拖选
 *
 * 背景：用户在终端里选中 .sh 文件名后，蓝色选区向下拉伸覆盖下方多行，
 * 形成一块矩形。本脚本在 headless Edge 里用真实 mousePressed/mouseMoved/
 * mouseReleased 复现，并 dump 每个 .xterm-selection div 的几何与内联样式，
 * 定位是「选区模型算错」还是「渲染层高度算错」。
 *
 * 用法：node tests/js/repro-terminal-selection-square.cjs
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
<style>html,body{margin:0;background:#fff}#t{width:900px;height:420px;padding:8px 0 8px 8px}</style>
</head><body>
<div id="t"></div>
<script src="/xterm.js"></script>
<script type="module">
import { installSelectionClamp } from '/terminal-selection.js';

const LS = [
  '[root@94-xh6ls bin]# ls -ltr',
  'total 128',
  '-rw-r--r-- 1 root root 2048 Dec  3 08:43 dbc_loader.bat',
  '-rw-r--r-- 1 root root 3192 Dec  3 08:43 dbc_admin.bat',
  '-rwxr-xr-x 1 root root  512 Dec  3 12:16 dbc_admin.sh',
  '',
  'drwxr-xr-x 2 root root 4096 Dec  3 12:16 conf',
  '[root@94-xh6ls bin]# ',
];

window.__make = (opts) => {
  const host = document.getElementById('t');
  host.innerHTML = '';
  const term = new Terminal({
    cols: 80, rows: 14,
    fontSize: opts.fontSize || 14,
    lineHeight: opts.lineHeight || 1.2,
    letterSpacing: opts.letterSpacing || 0,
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
  return {
    screenLeft: r.left, screenTop: r.top,
    cw: r.width / term.cols, ch: rr.height,
    cssCellHeight: term._core._renderService.dimensions.css.cell.height,
    cssCellWidth: term._core._renderService.dimensions.css.cell.width,
    dpr: window.devicePixelRatio,
  };
};

window.__selInfo = () => {
  const term = window.__term;
  const svc = term._core._selectionService;
  const model = svc._model;
  const fmt = (p) => (p ? [p[0], p[1]] : null);
  const divs = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    const cs = getComputedStyle(d);
    return {
      inline: d.getAttribute('style'),
      computedHeight: cs.height,
      rect: { x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(1) },
    };
  });
  return {
    rawStart: fmt(model.selectionStart),
    rawEnd: fmt(model.selectionEnd),
    startLength: model.selectionStartLength,
    mode: svc._activeSelectionMode,
    fs: fmt(model.finalSelectionStart),
    fe: fmt(model.finalSelectionEnd),
    text: term.getSelection(),
    divCount: divs.length,
    divs,
  };
};

window.__clear = () => {
  window.__term.clearSelection();
  return true;
};

window.__ready = true;
</script>
</body></html>`;

(async () => {
  const port = 9460 + (process.pid % 200);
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
    const type = u.endsWith('.css') ? 'text/css' : 'text/javascript';
    res.writeHead(200, { 'Content-Type': type });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));

  const udd = path.join(os.tmpdir(), `termsel-sq-${Date.now()}`);
  const dbg = 9600 + (process.pid % 200);
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--force-device-scale-factor=1',
    `--remote-debugging-port=${dbg}`, `--user-data-dir=${udd}`,
    '--window-size=1000,600', 'about:blank',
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
  let ready = false;
  for (let i = 0; i < 40; i++) {
    try { ready = await evalJs('window.__ready === true'); } catch {}
    if (ready) break;
    await sleep(250);
  }
  if (!ready) throw new Error('page not ready');

  // 真实鼠标拖选：从 (c1,r1) 拖到 (c2,r2)，坐标为 cell 中心
  async function drag(cell, c1, r1, c2, r2, opts = {}) {
    const x1 = cell.screenLeft + (c1 + 0.5) * cell.cw;
    const y1 = cell.screenTop + (r1 + 0.5) * cell.ch;
    const x2 = cell.screenLeft + (c2 + 0.5) * cell.cw;
    const y2 = cell.screenTop + (r2 + 0.5) * cell.ch;
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: x1, y: y1, button: 'left', buttons: 1, clickCount: 1 });
    const steps = opts.steps || 6;
    for (let i = 1; i <= steps; i++) {
      const x = x1 + ((x2 - x1) * i) / steps;
      const y = y1 + ((y2 - y1) * i) / steps;
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'left', buttons: 1 });
      await sleep(8);
    }
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: x2, y: y2, button: 'left', buttons: 0, clickCount: 1 });
    await sleep(60);
  }

  const report = {};
  for (const clamp of [true, false]) {
    for (const [fontSize, lineHeight] of [[14, 1.2], [16, 1.2], [14, 1.0]]) {
      const key = `clamp=${clamp} fs=${fontSize} lh=${lineHeight}`;
      await evalJs(`JSON.stringify(window.__make(${JSON.stringify({ clamp, fontSize, lineHeight })}) )`);
      await sleep(220);
      const cell = await evalJs('JSON.stringify(window.__cell())').then(JSON.parse);

      // S1: 同一行内横向拖选（文件名行 row 4，从 col 0 拖到 col 20）
      await evalJs('window.__clear()');
      await drag(cell, 0, 4, 20, 4);
      const s1 = JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));
      // S2: 拖到行尾之外（col 79 同行）
      await evalJs('window.__clear()');
      await drag(cell, 10, 4, 79, 4);
      const s2 = JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));
      // S3: 从行首拖到下一行行首（跨一行，终点是空行）
      await evalJs('window.__clear()');
      await drag(cell, 0, 4, 0, 5);
      const s3 = JSON.parse(await evalJs('JSON.stringify(window.__selInfo())'));
      report[key] = { cell, s1, s2, s3 };
    }
  }

  // 截图（最后一种配置）
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.resolve(ROOT, 'terminal-selection-repro.png'), Buffer.from(shot.data, 'base64'));

  fs.writeFileSync(path.resolve(ROOT, 'terminal-selection-repro.json'), JSON.stringify(report, null, 2));

  // 摘要
  for (const [k, v] of Object.entries(report)) {
    console.log('\n### ' + k);
    console.log('cell', JSON.stringify(v.cell));
    for (const s of ['s1', 's2', 's3']) {
      const d = v[s];
      console.log(` ${s}: fs=${JSON.stringify(d.fs)} fe=${JSON.stringify(d.fe)} mode=${d.mode} divs=${d.divCount} text=${JSON.stringify(d.text)}`);
      d.divs.forEach((x) => console.log('    ', x.inline, '| computedH=' + x.computedHeight, '| rect=' + JSON.stringify(x.rect)));
    }
  }
  cleanup();
  process.exit(0);
})().catch((e) => {
  console.error('ERROR', e);
  process.exit(1);
});
