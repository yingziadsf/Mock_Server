/* 真实 xterm.js 验证：OSC7 钩子回显被过滤后只显示一个提示符；
 * 无选区 Ctrl+C 经 xterm 下发 \x03，有选区走复制分支。
 * 用法：node tests/js/snap-terminal-hook.cjs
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
if (start < 0 || end <= start) throw new Error('createHookEchoFilter 提取失败');
const filterSource = src.slice(start, end);
const fx = JSON.parse(fs.readFileSync(path.join(ROOT, 'tests/hook_echo_fixtures.json'), 'utf8'));
const syntheticBash = '\x1b[?2004hMOCKPROMPT$ ' + fx.hook + '\r\n\x1b[?2004l\x1b]7;file://host/\x07\x1b[?2004hMOCKPROMPT$ ';

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css"><style>html,body{margin:0;height:100%;width:100%}#t{height:100%}</style>
</head><body><div id="t"></div><script src="/xterm.js"></script><script type="module">
import { resolveCtrlCAction } from '/terminal-shortcuts.js';
const filterSource = ${JSON.stringify(filterSource)};
const fx = ${JSON.stringify(fx)};
const syntheticBash = ${JSON.stringify(syntheticBash)};
const factory = new Function(filterSource + '\\nreturn createHookEchoFilter;')();
const enc = s => Uint8Array.from(s, c => c.charCodeAt(0));
const dec = u8 => new TextDecoder().decode(u8);
const out = {};
for (const [name, rawText] of [['synthetic-bash-no-cr', syntheticBash], ...Object.entries(fx.cases).map(([n, b64]) => [n, atob(b64)])]) {
  const host = document.createElement('div'); host.style.height = '120px'; document.body.appendChild(host);
  const term = new Terminal({ cols: 100, rows: 8, allowProposedApi: false });
  const osc7 = [];
  term.parser.registerOscHandler(7, data => { osc7.push(data); return false; });
  term.open(host);
  const raw = enc(rawText);
  const filtered = factory(fx.hook)(raw);
  term.write(filtered);
  await new Promise(r => setTimeout(r, 80));
  const b = term.buffer.active;
  out[name] = {
    rows: Array.from({ length: 8 }, (_, i) => b.getLine(b.baseY + i).translateToString(true)),
    hookLeak: dec(filtered).includes('__mock_osc7(){'),
    osc7,
  };
  term.dispose(); host.remove();
}
// Ctrl+C 真实按键链路：自定义处理器 + xterm onData。
{
  const host = document.createElement('div'); host.style.height = '120px'; document.body.appendChild(host);
  const term = new Terminal({ cols: 40, rows: 6, allowProposedApi: false }); term.open(host);
  const sent = []; const actions = [];
  term.onData(data => sent.push(data));
  term.attachCustomKeyEventHandler(ev => {
    if (ev.type !== 'keydown' || ev.code !== 'KeyC') return true;
    const action = resolveCtrlCAction({ shiftKey: ev.shiftKey, hasSelection: term.hasSelection() });
    actions.push(action);
    if (action === 'copy') { ev.preventDefault(); return false; }
    return true;
  });
  term.write('hello\\r\\n'); await new Promise(r => setTimeout(r, 50)); term.focus();
  const ta = host.querySelector('.xterm-helper-textarea');
  const pressCtrlC = () => {
    const ev = new KeyboardEvent('keydown', { key: 'c', code: 'KeyC', ctrlKey: true, bubbles: true, cancelable: true });
    Object.defineProperty(ev, 'keyCode', { value: 67 });
    ta.dispatchEvent(ev);
  };
  pressCtrlC(); await new Promise(r => setTimeout(r, 30));
  term.select(0, 0, 5); await new Promise(r => setTimeout(r, 30));
  pressCtrlC();
  out.ctrlC = { sent, actions, hasSelection: term.hasSelection() };
  term.dispose(); host.remove();
}
window.__result = out; window.__ready = true;
</script></body></html>`;

(async () => {
  const port = 20000 + (process.pid % 500);
  const dbg = 21000 + (process.pid % 500);
  const udd = path.join(os.tmpdir(), `termhook-${Date.now()}`);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(PAGE); return; }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
      '/terminal-shortcuts.js': path.join(ROOT, 'frontend/src/utils/terminal-shortcuts.js'),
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
    if (m.method === 'Runtime.exceptionThrown') console.error('PAGE_EXCEPTION', JSON.stringify(m.params.exceptionDetails).slice(0, 1200));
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
  const checks = [];
  const rec = (name, ok, detail = '') => { checks.push({ name, ok, detail: String(detail) }); console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : ' -> ' + detail)); };
  const promptNames = ['synthetic-bash-no-cr', 'E1-prompt-ready', 'E2-during-rc', 'Z1-zsh-prompt', 'Z2-zsh-during-rc', 'Z2b-zsh-during-zshrc', 'E6-double-echo'];
  for (const name of promptNames) {
    const r = result[name];
    const promptRows = r.rows.filter((x) => x.includes('PROMPT') || x.includes('root@'));
    rec(name + ' 单提示符', promptRows.length === 1 && r.rows[0] === promptRows[0], JSON.stringify(r.rows));
    rec(name + ' 钩子零泄漏', r.hookLeak === false);
  }
  rec('MOTD 完整保留', result['E3-motd-interleave'].rows.slice(0, 6).join('|') === [1,2,3,4,5,6].map((n) => `=== MOTD line ${n} ===`).join('|'), JSON.stringify(result['E3-motd-interleave'].rows));
  rec('OSC7 仍被解析', result['E1-prompt-ready'].osc7.length >= 1, JSON.stringify(result['E1-prompt-ready'].osc7));
  rec('Ctrl+C 无选区下发中断', result.ctrlC.sent.includes('\x03'), JSON.stringify(result.ctrlC.sent));
  rec('Ctrl+C 有选区走复制', JSON.stringify(result.ctrlC.actions) === JSON.stringify(['interrupt', 'copy']), JSON.stringify(result.ctrlC.actions));
  fs.writeFileSync(path.join(ROOT, 'terminal-hook-verify.json'), JSON.stringify({ checks, result }, null, 2));
  const fail = checks.filter((c) => !c.ok).length;
  console.log(`--- total=${checks.length} fail=${fail}`);
  cleanup(); process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
