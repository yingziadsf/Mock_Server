/* 选区钳位运行时验证（真实 xterm.js + terminal-selection.js）
 * 起临时静态服务 + headless Edge，写入短行后把选区拉到行尾之外，
 * 断言 final 被钳到可见末尾、getSelection 无行尾空白。
 * 用法：node tests/js/snap-terminal-select.cjs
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
<style>html,body,#t{margin:0;height:100%;width:100%}</style>
</head><body>
<div id="t"></div>
<script src="/xterm.js"></script>
<script type="module">
import { installSelectionClamp, trimTrailingBlanks, getLineVisibleEnd } from '/terminal-selection.js';
const term = new Terminal({ cols: 40, rows: 10, allowProposedApi: false });
term.open(document.getElementById('t'));
const installed = installSelectionClamp(term);
term.write('hi\\r\\n');
// 等一帧让 buffer 落盘
await new Promise(r => setTimeout(r, 50));
const buf = term.buffer.active;
const line0 = buf.getLine(0);
const visibleEnd = getLineVisibleEnd(line0, term.cols);
// 把选区终点硬拉到 30（远超 hi）
const core = term._core;
const model = core._selectionService._model;
model.selectionStart = [0, 0];
model.selectionStartLength = 0;
model.selectionEnd = [30, 0];
const fe = model.finalSelectionEnd;
const sel = term.getSelection();
const pos = term.getSelectionPosition();
// 再测 select() API：length 50 应被钳
term.select(0, 0, 50);
const pos2 = term.getSelectionPosition();
const sel2 = term.getSelection();
window.__result = {
  installed,
  visibleEnd,
  fe: fe ? [fe[0], fe[1]] : null,
  sel: JSON.stringify(sel),
  selTrimmed: JSON.stringify(trimTrailingBlanks(sel)),
  posEnd: pos ? pos.end.x : null,
  pos2End: pos2 ? pos2.end.x : null,
  sel2: JSON.stringify(sel2),
  hasClampFlag: !!term.__mockSelectionClampInstalled,
};
window.__ready = true;
</script>
</body></html>`;

(async () => {
  const port = 9400 + (process.pid % 300);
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
    if (!f || !fs.existsSync(f)) {
      res.writeHead(404);
      res.end('nope');
      return;
    }
    const type = u.endsWith('.css') ? 'text/css' : u.endsWith('.js') ? 'text/javascript' : 'application/octet-stream';
    res.writeHead(200, { 'Content-Type': type });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));

  const udd = path.join(os.tmpdir(), `termsel-${Date.now()}`);
  const dbg = 9500 + (process.pid % 300);
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--force-device-scale-factor=1',
    `--remote-debugging-port=${dbg}`, `--user-data-dir=${udd}`, 'about:blank',
  ], { stdio: 'ignore' });
  const cleanup = () => {
    try { edge.kill(); } catch {}
    try { server.close(); } catch {}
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
      const p = pend.get(m.id);
      pend.delete(m.id);
      m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result);
    }
  });
  const send = (method, params = {}) => new Promise((res, rej) => {
    const k = ++id;
    pend.set(k, { res, rej });
    ws.send(JSON.stringify({ id: k, method, params }));
  });
  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500));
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
  if (!ready) throw new Error('page not ready: ' + JSON.stringify(await evalJs('String(document.body && document.body.innerText)').catch(() => null)));

  const result = await evalJs('JSON.stringify(window.__result)');
  const r = JSON.parse(result);
  console.log('RESULT', JSON.stringify(r, null, 2));

  const checks = [];
  const rec = (name, ok, detail = '') => {
    checks.push({ name, ok, detail: String(detail) });
    console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : ' -> ' + detail));
  };
  rec('installSelectionClamp', r.installed === true);
  rec('hasClampFlag', r.hasClampFlag === true);
  rec('visibleEnd==2', r.visibleEnd === 2, r.visibleEnd);
  rec('finalEnd clamped to 2', r.fe && r.fe[0] === 2, JSON.stringify(r.fe));
  rec('getSelection no trail', r.sel === '"hi"', r.sel);
  rec('getSelectionPosition end.x==2', r.posEnd === 2, r.posEnd);
  // term.select(0,0,50) 在 40 列下溢出到下一行空行 → 终点应回退到 hi 末尾
  rec('term.select clamped to content', r.pos2End === 2, r.pos2End);
  rec('term.select text no trail', r.sel2 === '"hi"', r.sel2);

  fs.writeFileSync(path.resolve(ROOT, 'terminal-select-verify.json'), JSON.stringify({ result: r, checks }, null, 2));
  const fail = checks.filter((c) => !c.ok).length;
  console.log('---');
  console.log(`total=${checks.length} fail=${fail}`);
  cleanup();
  process.exit(fail ? 1 : 0);
})().catch((e) => {
  console.error('ERROR', e);
  process.exit(1);
});
