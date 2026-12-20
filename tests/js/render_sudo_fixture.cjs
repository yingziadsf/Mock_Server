#!/usr/bin/env node
/* 渲染真实 sudo -i（免密码）字节流：验证重注入行被剥后屏幕上提示符的份数。
 * 用法：node tests/js/render_sudo_fixture.cjs
 * 夹具：tests/probe_sudo_nopass.py 生成 tests/js/fixtures/sudo_nopass.json
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const src = fs.readFileSync(path.join(ROOT, 'frontend/src/utils/terminal-connection.js'), 'utf8');
const start = src.indexOf('function createHookEchoFilter');
const end = src.indexOf('export class TerminalConnection');
const filterSource = src.slice(start, end);
const fx = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures/sudo_nopass.json'), 'utf8'));

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css"><style>html,body{margin:0}#t{width:800px}</style>
</head><body><div id="t"></div><script src="/xterm.js"></script><script>
const filterSource = ${JSON.stringify(filterSource)};
const fx = ${JSON.stringify(fx)};
const factory = new Function(filterSource + '\\nreturn createHookEchoFilter;')();
const b64ToU8 = (b64) => Uint8Array.from(atob(b64), c => c.charCodeAt(0));
const out = {};
async function render(name, clearLine) {
  const host = document.createElement('div'); host.style.height = '480px'; document.body.appendChild(host);
  const term = new Terminal({ cols: 100, rows: 30, allowProposedApi: false });
  const osc7 = [];
  term.parser.registerOscHandler(7, d => { osc7.push(d); return false; });
  term.open(host);
  const fh = factory(fx.hook);
  const fr = factory(fx.reinject, { maxCopies: 2, deadlineMs: 12000, clearLine });
  term.write(fh(b64ToU8(fx.head)));
  await new Promise(r => setTimeout(r, 60));
  term.write(fr(b64ToU8(fx.after_sudo)));
  await new Promise(r => setTimeout(r, 120));
  const b = term.buffer.active;
  const rows = [];
  for (let i = 0; i < 30; i += 1) {
    const ln = b.getLine(b.baseY + i);
    rows.push(ln ? ln.translateToString(true) : '');
  }
  let last = rows.length - 1;
  while (last >= 0 && rows[last] === '') last -= 1;
  const used = rows.slice(Math.max(0, last - 8), last + 1);
  out[name] = {
    used,
    promptRows: (used.join('\\n').match(/root@/g) || []).length,
    hookLeak: used.some(x => x.includes('__mock_osc7')),
    osc7,
  };
  term.dispose(); host.remove();
}
(async () => {
  await render('clearLine_false', false);
  await render('clearLine_true', true);
  window.__result = out; window.__ready = true;
})();
</script></body></html>`;

(async () => {
  const port = 20500 + (process.pid % 400);
  const dbg = 21500 + (process.pid % 400);
  const udd = path.join(os.tmpdir(), `sudofx-${Date.now()}`);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(PAGE); return; }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));
  const edge = spawn(EDGE, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--force-device-scale-factor=1',
    `--remote-debugging-port=${dbg}`, `--user-data-dir=${udd}`, 'about:blank',
  ], { stdio: 'ignore' });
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
  if (!wsUrl) throw new Error('edge devtools not up');
  const ws = new WebSocket(wsUrl); let id = 0; const pend = new Map();
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method === 'Runtime.exceptionThrown') console.error('PAGE_EXCEPTION', JSON.stringify(m.params.exceptionDetails).slice(0, 800));
    if (m.id && pend.has(m.id)) { const p = pend.get(m.id); pend.delete(m.id); m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result); }
  });
  const send = (method, params = {}) => new Promise((res, rej) => { const k = ++id; pend.set(k, { res, rej }); ws.send(JSON.stringify({ id: k, method, params })); });
  const evalJs = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500));
    return r.result.value;
  };
  await send('Page.enable'); await send('Runtime.enable');
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  let ready = false;
  for (let i = 0; i < 60; i += 1) { try { ready = await evalJs('window.__ready === true'); } catch {} if (ready) break; await sleep(200); }
  if (!ready) throw new Error('page not ready');
  const result = await evalJs('window.__result');
  fs.writeFileSync(path.join(ROOT, 'sudo-render-verify.json'), JSON.stringify(result, null, 2));
  let fail = 0;
  const rec = (name, ok, detail = '') => {
    console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : ' -> ' + detail));
    if (!ok) fail += 1;
  };
  for (const k of Object.keys(result)) {
    console.log(`\n== ${k}  promptRows=${result[k].promptRows} hookLeak=${result[k].hookLeak}`);
    result[k].used.forEach((r, i) => console.log(`  ${String(i).padStart(2)}| ${r}`));
  }
  // 回归判据：重注入后屏幕只剩一个提示符（不擦行会挤成两个）
  rec('clearLine=true 只剩一个提示符',
    result.clearLine_true.promptRows === 1, result.clearLine_true.used.join(' | '));
  rec('clearLine=true 钩子零泄漏', result.clearLine_true.hookLeak === false);
  rec('clearLine=false 复现双提示符（对照）',
    result.clearLine_false.promptRows === 2, result.clearLine_false.used.join(' | '));
  rec('OSC7 仍被解析（吞回显不吃 OSC7）',
    result.clearLine_true.osc7.some((p) => p.endsWith('/root')),
    JSON.stringify(result.clearLine_true.osc7));
  console.log(`\n--- total=4 fail=${fail}`);
  cleanup(); process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
