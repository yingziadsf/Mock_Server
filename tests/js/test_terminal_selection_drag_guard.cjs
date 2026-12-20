/* 终端选区「拖拽状态泄漏」回归：mouseup 丢失后选区不再跟着鼠标膨胀
 *
 * 机制：xterm SelectionService 的 document mousemove 监听不校验 buttons，
 * 一旦 mouseup 丢失（窗口外松手 / dragstart 接管），后续 mousemove 会把
 * 选区终点一路拉到光标所在行，中间行满宽 → 覆盖多行的大方块。
 * installSelectionDragGuard 在 buttons===0 时主动收尾。
 *
 * 用法：node tests/js/test_terminal_selection_drag_guard.cjs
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
<style>html,body{margin:0;background:#111}.wrap{width:420px;height:340px;background:#fff}#t{width:100%;height:100%}</style>
</head><body>
<div class="wrap"><div id="t"></div></div>
<script src="/xterm.js"></script>
<script type="module">
import { installSelectionClamp, installSelectionDragGuard } from '/terminal-selection.js';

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
  const term = new Terminal({
    cols: 38, rows: 16, fontSize: 16, lineHeight: 1.2, cursorBlink: false,
    theme: { background: '#fff', foreground: '#1a1a2e', selectionBackground: '#2563EB' },
  });
  term.open(host);
  installSelectionClamp(term);
  if (opts.guard) window.__disposeGuard = installSelectionDragGuard(term);
  term.write(LS.join('\\r\\n') + '\\r\\n');
  window.__term = term;
  return true;
};

window.__cell = () => {
  const r = document.querySelector('.xterm-screen').getBoundingClientRect();
  const rowEl = document.querySelector('.xterm-rows > div');
  return { left: r.left, top: r.top, cw: r.width / window.__term.cols, ch: rowEl.getBoundingClientRect().height };
};

window.__state = () => {
  const svc = window.__term._core._selectionService;
  const m = svc._model;
  const fmt = (p) => (p ? [p[0], p[1]] : null);
  const rects = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    return { w: Math.round(r.width), h: Math.round(r.height), y: Math.round(r.y) };
  });
  return {
    fs: fmt(m.finalSelectionStart), fe: fmt(m.finalSelectionEnd),
    dragging: !!svc._dragScrollIntervalTimer,
    blocks: rects.filter((r) => r.h > 0 && r.w > 0).length,
    tallBlocks: rects.filter((r) => r.h > 0 && r.y > 0).length,
    text: window.__term.getSelection(),
    guard: !!window.__term.__mockSelectionDragGuard,
  };
};
window.__ready = true;

// 诊断：记录 document 捕获阶段收到的 buttons 位与 guard 命中
window.__lastButtons = null;
document.addEventListener('mousemove', (e) => { window.__lastButtons = e.buttons; }, true);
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
      // TERM_SEL_JS：可指向其它版本的 terminal-selection.js 做对照（如 git show HEAD:… 导出的旧版）
      '/terminal-selection.js': process.env.TERM_SEL_JS || path.join(ROOT, 'frontend/src/utils/terminal-selection.js'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end('nope'); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));

  const udd = path.join(os.tmpdir(), `termsel-guard-${Date.now()}`);
  const dbg = 9800 + (process.pid % 120);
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
  const state = () => evalJs('JSON.stringify(window.__state())').then(JSON.parse);

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  for (let i = 0; i < 40; i++) {
    try { if (await evalJs('window.__ready === true')) break; } catch {}
    await sleep(250);
  }

  const pt = (cell, c, r) => ({ x: cell.left + (c + 0.5) * cell.cw, y: cell.top + (r + 0.5) * cell.ch });
  const mouse = (type, p, extra = {}) => send('Input.dispatchMouseEvent', { type, x: p.x, y: p.y, ...extra });

  const checks = [];
  const rec = (name, ok, detail = '') => {
    checks.push({ name, ok });
    console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : ' -> ' + JSON.stringify(detail)));
  };

  const results = {};
  for (const guard of [false, true]) {
    await evalJs(`window.__make(${JSON.stringify({ guard })})`);
    await sleep(260);
    const cell = await evalJs('JSON.stringify(window.__cell())').then(JSON.parse);

    // 1) 正常拖拽（row4 → row6 的内容区），松开
    await evalJs('window.__term.clearSelection()');
    await mouse('mousePressed', pt(cell, 2, 4), { button: 'left', buttons: 1, clickCount: 1 });
    await mouse('mouseMoved', pt(cell, 8, 5), { button: 'left', buttons: 1 });
    await sleep(40);
    const during = await state();
    await mouse('mouseMoved', pt(cell, 8, 6), { button: 'left', buttons: 1 });
    await sleep(40);
    await mouse('mouseReleased', pt(cell, 8, 6), { button: 'left', buttons: 0, clickCount: 1 });
    await sleep(80);
    const afterRelease = await state();

    // 2) 模拟 mouseup 丢失：按住拖到下方，然后不派发 mouseReleased，
    //    直接以 buttons=0 移动（真实场景：窗口外松手 / dragstart 接管）
    await evalJs('window.__term.clearSelection()');
    await mouse('mousePressed', pt(cell, 2, 4), { button: 'left', buttons: 1, clickCount: 1 });
    await mouse('mouseMoved', pt(cell, 10, 8), { button: 'left', buttons: 1 });
    await sleep(40);
    const beforeLost = await state();
    // 松手后的第一次移动：用合成 MouseEvent(buttons=0) 模拟「窗口外松手 →
    // 鼠标移回窗口」。CDP 的 buttons 位会被浏览器内部按键状态覆盖，合成事件
    // 才是这条路径的真实形态。
    await evalJs(`document.dispatchEvent(new MouseEvent('mousemove', {
      bubbles: true, cancelable: true, buttons: 0, clientX: ${Math.round(cell.left + 10 * cell.cw)},
      clientY: ${Math.round(cell.top + 8 * cell.ch)} }))`);
    await sleep(60);
    const afterLostMove = await state();
    // 3) 继续在终端上方移动（buttons=0）
    await evalJs(`document.dispatchEvent(new MouseEvent('mousemove', {
      bubbles: true, cancelable: true, buttons: 0, clientX: ${Math.round(cell.left + 4 * cell.cw)},
      clientY: ${Math.round(cell.top + 2 * cell.ch)} }))`);
    await sleep(80);
    const afterWander = await state();

    results[guard ? 'guard' : 'baseline'] = { during, afterRelease, beforeLost, afterLostMove, afterWander,
      diag: JSON.parse(await evalJs('JSON.stringify({ buttons: window.__lastButtons, hits: window.__term.__mockSelectionGuardHits || 0, err: window.__term.__mockSelectionGuardError || null })')) };

    if (!guard) {
      // 症状形态：选区钳位会把「拖到空白行」收回起点行，所以泄漏后行号不一定变，
      // 但列一定跟着鼠标走（[38,4] → [2,4]）。断言「选区仍在变化」才是泄漏的本质。
      rec('baseline: 泄漏后选区仍跟着鼠标变化（复现膨胀）',
        afterWander.fe && beforeLost.fe && JSON.stringify(afterWander.fe) !== JSON.stringify(beforeLost.fe),
        { beforeLost: beforeLost.fe, afterWander: afterWander.fe });
      rec('baseline: 泄漏后仍处于拖拽态', afterWander.dragging === true, afterWander.dragging);
    } else {
      rec('guard: 已安装', afterRelease.guard === true);
      rec('guard: 正常拖拽期间不误杀', during.dragging === true, during);
      rec('guard: 正常松手后结束拖拽', afterRelease.dragging === false, afterRelease.dragging);
      rec('guard: buttons=0 移动立刻收尾', afterLostMove.dragging === false, afterLostMove.dragging);
      rec('guard: 收尾后选区不再变化',
        JSON.stringify(afterWander.fe) === JSON.stringify(afterLostMove.fe),
        { afterLostMove: afterLostMove.fe, afterWander: afterWander.fe });
      rec('guard: 收尾时保留泄漏当下的选区（不跳回起点）',
        JSON.stringify(afterLostMove.fe) === JSON.stringify(beforeLost.fe),
        { beforeLost: beforeLost.fe, afterLostMove: afterLostMove.fe });
    }
  }

  fs.writeFileSync(path.resolve(ROOT, 'terminal-drag-guard-verify.json'),
    JSON.stringify({ results, checks }, null, 2));
  const fail = checks.filter((c) => !c.ok).length;
  console.log('---');
  console.log(`total=${checks.length} fail=${fail}`);
  cleanup();
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
