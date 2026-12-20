/* 复现：切换用户后拖选目录列表最后两个文件，选区向下外扩。
 * 关键差异：最后一行不是空白，而是**提示符行**（root@host:~#）。
 * 用法：node tests/js/repro-selection-lastfiles.cjs
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const LINES = (n) => {
  const out = ['[root@94-xh6ls opt]# ls -ltr', 'total 176'];
  const names = [];
  for (let i = 1; i <= n; i += 1) names.push(`-rw-r--r-- 1 root root 3192 Dec  3 12:16 svc_mod_${String(i).padStart(2, '0')}.log`);
  out.push(...names);
  return out;
};

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css">
<style>html,body{margin:0;background:#fff}#t{width:760px;padding:8px}</style>
</head><body><div id="t"></div><script src="/xterm.js"></script><script type="module">
import { installSelectionClamp, installSelectionDragGuard } from '/terminal-selection.js';
window.__make = (opts) => {
  document.getElementById('t').innerHTML = '';
  const term = new Terminal({ cols: opts.cols, rows: opts.rows, fontSize: 14, cursorBlink: false,
    theme: { background: '#fff', foreground: '#1a1a2e', selectionBackground: '#2563EB' } });
  term.open(document.getElementById('t'));
  window.__clamp = installSelectionClamp(term);
  installSelectionDragGuard(term);
  term.write(opts.lines.join('\\r\\n'));
  window.__term = term;
  return { cols: term.cols, rows: term.rows, clamp: window.__clamp };
};
window.__cell = () => {
  const term = window.__term;
  const r = document.querySelector('.xterm-screen').getBoundingClientRect();
  const rr = document.querySelector('.xterm-rows > div').getBoundingClientRect();
  return { left: r.left, top: r.top, right: r.right, bottom: r.bottom,
    cw: r.width / term.cols, ch: rr.height, screenH: r.height };
};
window.__sel = () => {
  const term = window.__term;
  const svc = term._core._selectionService;
  const m = svc._model;
  const divs = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    return { y: +r.y.toFixed(1), h: +r.height.toFixed(1), w: +r.width.toFixed(1) };
  });
  return { fs: m.finalSelectionStart ? [...m.finalSelectionStart] : null,
    fe: m.finalSelectionEnd ? [...m.finalSelectionEnd] : null,
    rawEnd: m.selectionEnd ? [...m.selectionEnd] : null,
    dragAmt: svc._dragScrollAmount, text: term.getSelection(),
    maxDivH: divs.length ? Math.max(...divs.map((d) => d.h)) : 0, divs };
};
window.__ready = true;
</script></body></html>`;

(async () => {
  const port = 9700 + (process.pid % 200);
  const dbg = 9900 + (process.pid % 200);
  const udd = path.join(os.tmpdir(), `sel-lf-${Date.now()}`);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(PAGE); return; }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
      '/terminal-selection.js': path.join(ROOT, 'frontend/src/utils/terminal-selection.js'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));
  const edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--force-device-scale-factor=1', `--remote-debugging-port=${dbg}`,
    `--user-data-dir=${udd}`, '--window-size=1000,800', 'about:blank'], { stdio: 'ignore' });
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
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  for (let i = 0; i < 40; i += 1) { try { if (await evalJs('window.__ready === true')) break; } catch {} await sleep(200); }

  const mouse = (type, x, y, extra = {}) => send('Input.dispatchMouseEvent', {
    type, x, y, button: type === 'mouseMoved' ? 'none' : 'left',
    buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1, ...extra,
  });

  async function scenario(name, setup) {
    const meta = await evalJs(`window.__make(${JSON.stringify(setup)})`);
    await sleep(250);
    const cell = await evalJs('window.__cell()');
    const p = await evalJs('window.__term.buffer.active.baseY + window.__term.buffer.active.viewportY');
    console.log(`\n== ${name} cols=${meta.cols} rows=${meta.rows} clamp=${meta.clamp} baseY=${p}`);
    const rows = await evalJs(`Array.from({length: window.__term.rows}, (_, i) => {
      const b = window.__term.buffer.active; const l = b.getLine(b.baseY + i); return l ? l.translateToString(true) : ''; })`);
    rows.forEach((r, i) => { if (i >= rows.length - 4) console.log(`  ${String(i).padStart(2)}| ${r}`); });
    return { cell, rows, meta };
  }

  async function dragTo(cell, c1, r1, c2, r2, outY = 0) {
    const x1 = cell.left + (c1 + 0.5) * cell.cw;
    const y1 = cell.top + (r1 + 0.5) * cell.ch;
    const x2 = cell.left + (c2 + 0.5) * cell.cw;
    const y2 = outY ? cell.bottom + outY : cell.top + (r2 + 0.5) * cell.ch;
    await mouse('mousePressed', x1, y1);
    await sleep(30);
    for (let k = 1; k <= 6; k += 1) {
      await mouse('mouseMoved', x1 + ((x2 - x1) * k) / 6, y1 + ((y2 - y1) * k) / 6);
      await sleep(20);
    }
    await sleep(120);
    await mouse('mouseReleased', x2, y2);
    await sleep(80);
    return evalJs('window.__sel()');
  }

  // 场景 1：内容少（6 行），下方空白 → 拖到最后一行空白
  let s = await scenario('A 内容少 + 拖到空白', { cols: 80, rows: 16, lines: LINES(5) });
  let r = await dragTo(s.cell, 2, 5, 40, 8);
  console.log('  -> fe=%j text=%j maxDivH=%s', r.fe, r.text, r.maxDivH);

  // 场景 2：内容刚好填满整屏，最后一行是提示符；从倒数第 3 行文件拖到提示符行
  let lines2 = [...LINES(13), '[root@94-xh6ls opt]# '];
  let s2 = await scenario('B 满屏 + 拖到提示符行中部', { cols: 80, rows: 16, lines: lines2 });
  r = await dragTo(s2.cell, 2, 13, 20, 15);
  console.log('  -> fe=%j text=%j maxDivH=%s', r.fe, r.text, r.maxDivH);

  // 场景 3：从最后一行文件（14）拖到提示符行（15）行尾
  r = await dragTo(s2.cell, 2, 14, 60, 15);
  console.log('  -> fe=%j text=%j maxDivH=%s', r.fe, r.text, r.maxDivH);

  // 场景 4：拖出终端下边缘 12px
  r = await dragTo(s2.cell, 2, 14, 20, 15, 12);
  console.log('  -> fe=%j text=%j maxDivH=%s', r.fe, r.text, r.maxDivH);

  // 场景 5：正当地跨两行选两个文件（13 → 14 行尾）
  r = await dragTo(s2.cell, 2, 13, 55, 14);
  console.log('  -> fe=%j text=%j maxDivH=%s', r.fe, r.text, r.maxDivH);

  cleanup(); process.exit(0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
