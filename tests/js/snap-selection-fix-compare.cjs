/* 选区「往下延伸成方块」修复前后对照图（真实 xterm 5.3 + CDP 鼠标拖选）
 *
 * 同一个终端内容、同一个动作（从 ls 输出行内按下，往下拖到下方空白区），
 * 分别加载修复前 / 修复后的 terminal-selection.js，各截一张图拼在一起：
 *   修复前：终点回退到「上一个有内容行」，中间每行满宽 → 一整块蓝方块
 *   修复后：终点收回起点行末尾 → 只有一行内一小段
 *
 * 依赖：旧版逻辑在运行时用 `git show <ref>:frontend/src/utils/terminal-selection.js`
 *       取出（默认 ref=815372c5，可用环境变量 SEL_OLD_REF 覆盖），工作区不留副本。
 * 输出：selection-fix-compare.png + selection-fix-compare.json
 *
 * 用法：node tests/js/snap-selection-fix-compare.cjs
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const LS = [
  '[root@94-xh6ls bin]# ls -ltr',
  'total 128',
  '-rw-r--r-- 1 root root 2048 Dec  3 08:42 dbc_loader.bat',
  '-rw-r--r-- 1 root root 3192 Dec  3 08:42 dbc_admin.bat',
  '-rwxr-xr-x 1 root root  512 Dec  3 08:00 dbc_admin.sh',
  '-rw-r--r-- 1 root root  128 Dec  3 08:00 env.sh',
  '[root@94-xh6ls bin]# ',
].join('\r\n') + '\r\n';

const PAGE = `<!doctype html>
<html><head>
<meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css">
<style>
  body{margin:0;background:#0f1420;font:12px/1.4 "Segoe UI",system-ui,sans-serif;color:#e6edf7}
  .row{display:flex;gap:14px;padding:14px}
  .col{flex:1;min-width:0}
  .cap{display:flex;align-items:center;gap:8px;margin:0 0 8px;font-weight:600}
  .badge{padding:1px 7px;border-radius:999px;font-size:11px;font-weight:700}
  .bad{background:#7f1d1d;color:#fecaca}
  .good{background:#14532d;color:#bbf7d0}
  .hint{color:#8b9ab1;font-weight:400;font-size:11px}
  .box{height:330px;width:460px;padding:6px;background:#fff;border-radius:6px;overflow:hidden}
  #ta,#tb{width:100%;height:100%}
</style>
</head><body>
<div class="row">
  <div class="col">
    <p class="cap"><span class="badge bad">修复前</span>拖到下方空白区 <span class="hint">→ 中间行整行满宽，一块蓝方块</span></p>
    <div class="box"><div id="ta"></div></div>
  </div>
  <div class="col">
    <p class="cap"><span class="badge good">修复后</span>同样动作 <span class="hint">→ 收回起点行，只高亮那一小段</span></p>
    <div class="box"><div id="tb"></div></div>
  </div>
</div>
<script src="/xterm.js"></script>
<script type="module">
import { installSelectionClamp as clampOld } from '/selection-old.js';
import { installSelectionClamp as clampNew } from '/selection-new.js';

const LS = ${JSON.stringify(LS)};

window.__make = () => {
  const mk = (hostId, clamp) => {
    const host = document.getElementById(hostId);
    const term = new Terminal({
      cols: 44, rows: 16, fontSize: 15, lineHeight: 1.2, cursorBlink: false,
      theme: { background: '#ffffff', foreground: '#1a1a2e', selectionBackground: '#3b82f6' },
    });
    term.open(host);
    clamp(term);
    term.write(LS);
    return term;
  };
  window.__ta = mk('ta', clampOld);
  window.__tb = mk('tb', clampNew);
  return true;
};

window.__cell = (which) => {
  const term = which === 'a' ? window.__ta : window.__tb;
  const host = term.element.closest('.box');
  const rowsEl = host.querySelector('.xterm-rows');
  const r0 = rowsEl.getBoundingClientRect();
  const ch = rowsEl.querySelector('div').getBoundingClientRect().height;
  return { left: r0.left, top: r0.top, cw: r0.width / term.cols, ch, cols: term.cols, rows: term.rows };
};

window.__selInfo = (which) => {
  const term = which === 'a' ? window.__ta : window.__tb;
  const host = term.element.closest('.box');
  const svc = term._core._selectionService;
  const model = svc._model;
  const rowsRect = host.querySelector('.xterm-rows').getBoundingClientRect();
  const ch = rowsRect.height / term.rows;
  const divs = [...host.querySelectorAll('.xterm-selection div')].map(d => {
    const r = d.getBoundingClientRect();
    return { x: +(r.x - rowsRect.x).toFixed(0), y: +(r.y - rowsRect.y).toFixed(0), w: +r.width.toFixed(0), h: +r.height.toFixed(0) };
  });
  const tallest = divs.reduce((m, d) => Math.max(m, d.h), 0);
  return {
    fs: model.finalSelectionStart, fe: model.finalSelectionEnd,
    text: term.getSelection(), divs, tallestRows: +(tallest / ch).toFixed(2),
  };
};
window.__ready = true;
</script>
</body></html>`;

(async () => {
  /* 旧版逻辑从 git 取（不在工作区留副本）：基准提交可换，默认取引入本修复
     之前的那一版 —— 环境变量 SEL_OLD_REF 可指定 tag/commit。 */
  const oldRef = process.env.SEL_OLD_REF || '815372c5';
  const oldSrc = (() => {
    const { execFileSync } = require('child_process');
    try {
      return execFileSync('git', ['show', `${oldRef}:frontend/src/utils/terminal-selection.js`],
        { cwd: ROOT, maxBuffer: 8 * 1024 * 1024 });
    } catch (e) {
      throw new Error(`取旧版失败（ref=${oldRef}）：${e.message}`);
    }
  })();
  const oldPath = path.join(os.tmpdir(), `sel-old-${process.pid}.js`);
  fs.writeFileSync(oldPath, oldSrc);

  const port = 9550 + (process.pid % 100);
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
      '/selection-old.js': oldPath,
      '/selection-new.js': path.join(ROOT, 'frontend/src/utils/terminal-selection.js'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end('nope'); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));

  const udd = path.join(os.tmpdir(), `selfix-${Date.now()}`);
  const dbg = 9800 + (process.pid % 100);
  const edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run',
    '--force-device-scale-factor=1', `--remote-debugging-port=${dbg}`,
    `--user-data-dir=${udd}`, '--window-size=1040,480', 'about:blank'], { stdio: 'ignore' });
  const cleanup = () => {
    try { edge.kill(); } catch {}
    try { server.close(); } catch {}
    try { fs.rmSync(udd, { recursive: true, force: true }); } catch {}
  };
  process.on('exit', cleanup);

  const getJson = (u) => new Promise((res, rej) => http.get(u, (r) => {
    let b = ''; r.on('data', (c) => (b += c));
    r.on('end', () => { try { res(JSON.parse(b)); } catch (e) { rej(e); } });
  }).on('error', rej));
  let wsUrl;
  const t0 = Date.now();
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
  let id = 0; const pend = new Map();
  await new Promise((r) => ws.addEventListener('open', r));
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString());
    if (m.id && pend.has(m.id)) {
      const p = pend.get(m.id); pend.delete(m.id);
      m.error ? p.rej(new Error(JSON.stringify(m.error))) : p.res(m.result);
    }
  });
  const send = (method, params = {}) => new Promise((res, rej) => {
    const k = ++id;
    const timer = setTimeout(() => { pend.delete(k); rej(new Error('cdp timeout ' + method)); }, 15000);
    pend.set(k, { res: (v) => { clearTimeout(timer); res(v); }, rej: (e) => { clearTimeout(timer); rej(e); } });
    ws.send(JSON.stringify({ id: k, method, params }));
  });
  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval: ' + JSON.stringify(r.exceptionDetails).slice(0, 500));
    return r.result.value;
  };

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride', { width: 1000, height: 460, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: `http://127.0.0.1:${port}/` });
  for (let i = 0; i < 40; i++) {
    try { if (await evalJs('window.__ready === true')) break; } catch {}
    await sleep(250);
  }
  await evalJs('window.__make()');
  await sleep(600);

  const dragTo = async (which, c1, r1, c2, r2) => {
    const cell = JSON.parse(await evalJs(`JSON.stringify(window.__cell('${which}'))`));
    const p1 = { x: cell.left + (c1 + 0.5) * cell.cw, y: cell.top + (r1 + 0.5) * cell.ch };
    const p2 = { x: cell.left + (c2 + 0.5) * cell.cw, y: cell.top + (r2 + 0.5) * cell.ch };
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: p1.x, y: p1.y, button: 'left', buttons: 1, clickCount: 1 });
    for (let i = 1; i <= 12; i++) {
      await send('Input.dispatchMouseEvent', {
        type: 'mouseMoved',
        x: p1.x + ((p2.x - p1.x) * i) / 12,
        y: p1.y + ((p2.y - p1.y) * i) / 12,
        button: 'left', buttons: 1,
      });
      await sleep(12);
    }
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: p2.x, y: p2.y, button: 'left', buttons: 0, clickCount: 1 });
    await sleep(150);
    return JSON.parse(await evalJs(`JSON.stringify(window.__selInfo('${which}'))`));
  };

  // 两个终端同样动作：在 dbc_loader 行（row2）第 6 列按下，拖到下方空白区（row14）
  const a = await dragTo('a', 6, 2, 10, 14);
  const b = await dragTo('b', 6, 2, 10, 14);

  const shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.resolve(ROOT, 'selection-fix-compare.png'), Buffer.from(shot.data, 'base64'));
  fs.writeFileSync(path.resolve(ROOT, 'selection-fix-compare.json'),
    JSON.stringify({ before: a, after: b }, null, 2));

  const fmt = (s) => `fs=${JSON.stringify(s.fs)} fe=${JSON.stringify(s.fe)} tallestRows=${s.tallestRows}`;
  console.log('修复前:', fmt(a));
  console.log('   text=', JSON.stringify(a.text).slice(0, 80));
  a.divs.forEach((d) => console.log(`   div x=${d.x} y=${d.y} w=${d.w} h=${d.h}`));
  console.log('修复后:', fmt(b));
  console.log('   text=', JSON.stringify(b.text).slice(0, 80));
  b.divs.forEach((d) => console.log(`   div x=${d.x} y=${d.y} w=${d.w} h=${d.h}`));

  const ok = a.tallestRows > 1.5 && b.tallestRows <= 1.5;
  console.log(ok ? '\nPASS 对照成立：修复前有满宽大块，修复后消失' : '\nFAIL 对照未成立');
  cleanup();
  process.exit(ok ? 0 : 1);
})().catch((e) => { console.error('ERROR', e && e.message || e); process.exit(1); });
