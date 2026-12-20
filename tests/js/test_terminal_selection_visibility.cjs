/* 真实 xterm 选区「文字被高亮挡住」复现：鼠标模式（选中即复制）路径
 *
 * 现场：框选目录文件名后，高亮矩形内的文字看不见（只剩 .sh 文件名最后一个 h），
 *       只有「复制粘贴模式 = 鼠标」时出现。
 * 鼠标模式比键盘模式多出来的只有一件事：mouseup 时静默写剪贴板
 *   （navigator.clipboard 不可用 → 隐藏 textarea + execCommand('copy') 回退）。
 *
 * 本脚本用真实 xterm 5.3 + CDP 真鼠标事件还原这条链路，并逐像素检查
 * 「选区矩形内是否还有文字像素（前景色 #1a1a2e）」。
 *
 * 用法：node tests/js/test_terminal_selection_visibility.cjs
 *   NO_GUARD=1     不带「选区层压到文字层之下」的兜底规则（反证：文字会被底色盖住）
 *   REAL_CSS=1     改用 frontend/dist 里的真实样式表
 *   SHOT=1         另存截图到 %TEMP%/selvis/
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const zlib = require('zlib');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const SHOT = !!process.env.SHOT;
const OUT = path.join(os.tmpdir(), 'selvis');
if (SHOT) fs.mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let pass = 0;
let fail = 0;
const rec = (name, ok, detail = '') => {
  if (ok) { pass += 1; console.log('PASS ' + name); } else { fail += 1; console.log('FAIL ' + name + (detail ? ' -> ' + detail : '')); }
};

/* ── PNG 解码（8bit RGB/RGBA，非隔行）── */
function decodePng(file) {
  const b = fs.readFileSync(file);
  let p = 8; let w = 0; let h = 0; let ct = 0; const idat = [];
  while (p < b.length) {
    const len = b.readUInt32BE(p); const type = b.toString('ascii', p + 4, p + 8);
    const d = b.subarray(p + 8, p + 8 + len);
    if (type === 'IHDR') { w = d.readUInt32BE(0); h = d.readUInt32BE(4); ct = d[9]; } else if (type === 'IDAT') idat.push(d);
    p += 12 + len;
  }
  const bpp = ct === 6 ? 4 : 3;
  const raw = zlib.inflateSync(Buffer.concat(idat));
  const stride = w * bpp; const out = Buffer.alloc(h * stride);
  for (let y = 0; y < h; y += 1) {
    const f = raw[y * (stride + 1)]; const s = y * (stride + 1) + 1; const o = y * stride;
    for (let x = 0; x < stride; x += 1) {
      const a = x >= bpp ? out[o + x - bpp] : 0; const up = y > 0 ? out[o - stride + x] : 0;
      const c = x >= bpp && y > 0 ? out[o - stride + x - bpp] : 0; let v = raw[s + x];
      if (f === 1) v += a; else if (f === 2) v += up; else if (f === 3) v += (a + up) >> 1;
      else if (f === 4) { const pa = Math.abs(up - c); const pb = Math.abs(a - c); const pc = Math.abs(a + up - 2 * c); v += pa <= pb && pa <= pc ? a : pb <= pc ? up : c; }
      out[o + x] = v & 255;
    }
  }
  return { w, h, bpp, data: out };
}
/* 统计区域内「深色像素」（文字墨迹）与「高亮底色像素」数量 */
function scan(file) {
  const img = decodePng(file);
  let dark = 0; let sel = 0; let total = 0;
  for (let y = 0; y < img.h; y += 1) {
    for (let x = 0; x < img.w; x += 1) {
      const o = (y * img.w + x) * img.bpp;
      const r = img.data[o]; const g = img.data[o + 1]; const bl = img.data[o + 2];
      total += 1;
      if (r < 120 && g < 120 && bl < 120) dark += 1;                                              // #1a1a2e 文字
      else if (Math.abs(r - 219) <= 14 && Math.abs(g - 234) <= 14 && Math.abs(bl - 254) <= 14) sel += 1; // #DBEAFE 高亮底
    }
  }
  return { dark, sel, total, w: img.w, h: img.h };
}

const HOST = 'jcrmcachetools-crm205-6ccbdc67f4-wrjpg';
const P_BIN = `[root@${HOST} bin]# `;
const G = '\x1b[0;32m';
const R = '\x1b[0m';
const DATA = [
  'total 16',
  '-rw-rw-r-- 1 tbcs tbcs 238 Oct 10 08:42 dbc_loader.bat',
  '-rw-rw-r-- 1 tbcs tbcs 235 Oct 10 08:42 dbc_admin.bat',
  `-rwxr-xr-x 1 tbcs tbcs 241 Oct 29 08:00 ${G}dbc_admin.sh${R}`,
  `-rwxr-xr-x 1 tbcs tbcs 288 Oct 29 08:00 ${G}dbc_health.sh${R}`,
  P_BIN,
].join('\r\n');

const REAL_CSS = !!process.env.REAL_CSS;
const GUARD = !process.env.NO_GUARD; // 默认带上兜底规则（= 线上 CSS）；NO_GUARD=1 做反证
const CSS_TAGS = REAL_CSS
  ? '<link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/term.css">'
  : '<link rel="stylesheet" href="/xterm.css">';
/* 第六十六批的结构性兜底（与 TerminalPane.vue 里同一条规则）：
   选区层压到文字层之下，文字不再依赖 xterm 的 xterm-decoration-top 抬升 */
const GUARD_CSS = GUARD
  ? '<style>.xterm-selection{z-index:0 !important}.xterm-rows{position:relative;z-index:1}</style>'
  : '';

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
${CSS_TAGS}
${GUARD_CSS}
<style>html,body{margin:0;background:#fff}</style>
</head><body><div class="term-body" style="width:1600px;height:760px">
<div id="t" class="term-host" data-v-2c1b8e82></div></div>
<script src="/xterm.js"></script><script type="module">
import { installSelectionClamp, installSelectionDragGuard } from '/terminal-selection.js';

/* 与 TerminalPane.vue 完全一致的剪贴板回退（鼠标模式 mouseup 走这条） */
function writeClipboardFallback(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none;';
  document.body.appendChild(ta);
  ta.select();
  ta.setSelectionRange(0, ta.value.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  document.body.removeChild(ta);
  return ok;
}

window.__make = (opts) => {
  const host = document.getElementById('t');
  if (window.__term) { try { window.__term.dispose(); } catch (e) {} }
  host.innerHTML = '';
  const term = new Terminal({ cols: opts.cols, rows: opts.rows, fontSize: 14, cursorBlink: false,
    cursorStyle: 'bar', cursorWidth: 2,
    theme: { background: '#FFFFFF', foreground: '#1A1A2E', cursor: '#2563EB', selectionBackground: '#DBEAFE',
      green: '#237804', blue: '#2563EB' } });
  term.open(host);
  window.__clamp = installSelectionClamp(term);
  installSelectionDragGuard(term);
  term.registerLinkProvider({ provideLinks(y, cb) {
    const line = term.buffer.active.getLine(y - 1);
    const text = line ? line.translateToString(true) : '';
    const links = []; const re = /[A-Za-z0-9_-]+\\.[A-Za-z0-9]+/g; let m;
    while ((m = re.exec(text)) !== null) {
      links.push({ text: m[0], range: { start: { x: m.index + 1, y }, end: { x: m.index + m[0].length + 1, y } }, activate() {} });
    }
    cb(links.length ? links : undefined);
  } });
  // 鼠标模式：mouseup 选中即复制（与 TerminalPane.onTermMouseup 同构）
  host.addEventListener('mouseup', () => {
    if (!opts.mouseMode || !term.hasSelection()) return;
    const sel = term.getSelection();
    if (sel) {
      window.__lastCopy = writeClipboardFallback(sel);
      // 第六十六批：execCommand 回退会把焦点留在 body，选中后把焦点还给终端
      term.focus();
    }
  });
  window.__term = term;
  return new Promise((res) => term.write(opts.data, () => {
    term.focus();
    res({ cols: term.cols, rows: term.rows, clamp: window.__clamp === true });
  }));
};
window.__cell = () => {
  const term = window.__term;
  const r = document.querySelector('.xterm-screen').getBoundingClientRect();
  const rr = document.querySelector('.xterm-rows > div').getBoundingClientRect();
  return { left: r.left, top: r.top, cw: r.width / term.cols, ch: rr.height };
};
window.__rows = () => {
  const b = window.__term.buffer.active;
  const out = [];
  for (let y = 0; y < b.length; y += 1) out.push(b.getLine(y).translateToString(true));
  return out;
};
/* 选中覆盖的 DOM 事实：覆盖层矩形、被选中的 span 是否带 xterm-decoration-top、其背景/前景/层叠 */
window.__probe = () => {
  const term = window.__term;
  const c = window.__cell();
  const divs = [...document.querySelectorAll('.xterm-selection div')].map((d) => {
    const r = d.getBoundingClientRect();
    const cs = getComputedStyle(d);
    return { row: Math.round((r.top - c.top) / c.ch), rows: Math.round(r.height / c.ch),
      c0: +((r.left - c.left) / c.cw).toFixed(2), c1: +((r.right - c.left) / c.cw).toFixed(2),
      bg: cs.backgroundColor, z: cs.zIndex };
  });
  const rows = [...document.querySelectorAll('.xterm-rows > div')];
  const selSpanStats = { total: 0, top: 0, notTop: 0, samples: [] };
  rows.forEach((rowEl, vr) => {
    [...rowEl.children].forEach((sp) => {
      const cs = getComputedStyle(sp);
      const bg = cs.backgroundColor;
      const isSelBg = bg !== 'rgba(0, 0, 0, 0)' && bg !== 'rgb(255, 255, 255)';
      if (!isSelBg) return;
      selSpanStats.total += 1;
      const hasTop = sp.classList.contains('xterm-decoration-top');
      if (hasTop) selSpanStats.top += 1; else selSpanStats.notTop += 1;
      if (selSpanStats.samples.length < 3) selSpanStats.samples.push({ row: vr, bg, color: cs.color, z: cs.zIndex, pos: cs.position, top: hasTop, text: sp.textContent });
    });
  });
  return { divs, selSpanStats, focus: document.hasFocus(),
    activeEl: document.activeElement ? document.activeElement.tagName : null,
    xtermFocusClass: document.querySelector('.xterm').classList.contains('focus'),
    sel: term.getSelection() };
};
window.__dropLift = () => {
  let n = 0;
  document.querySelectorAll('.xterm-decoration-top').forEach((sp) => { sp.classList.remove('xterm-decoration-top'); n += 1; });
  return n;
};
/* 某视口行在选区层里被覆盖的矩形（页面坐标），用于精确取样 */
window.__selRect = (vr) => {
  const c = window.__cell();
  for (const d of document.querySelectorAll('.xterm-selection div')) {
    const r = d.getBoundingClientRect();
    const top = Math.round((r.top - c.top) / c.ch);
    const rows = Math.round(r.height / c.ch);
    if (vr >= top && vr < top + rows) return { x: r.left, y: c.top + vr * c.ch, width: r.width, height: c.ch };
  }
  return null;
};
window.__ready = true;
</script></body></html>`;

(async () => {
  const port = 9500 + (process.pid % 200);
  const dbg = 9500 + (process.pid % 200) + 200;
  const udd = path.join(os.tmpdir(), `selvis-${Date.now()}`);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(PAGE); return; }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
      '/app.css': path.join(ROOT, 'frontend/dist/assets/index-He8iWs0V.css'),
      '/term.css': path.join(ROOT, 'frontend/dist/assets/Terminal-BxmVYeML.css'),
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
    buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1, ...extra,
  });

  async function drag(c, from, to, steps = 8) {
    await mouse('mousePressed', c.px(from[0]), c.py(from[1]));
    await sleep(40);
    for (let k = 1; k <= steps; k += 1) {
      await mouse('mouseMoved', c.px(from[0]) + ((c.px(to[0]) - c.px(from[0])) * k) / steps,
        c.py(from[1]) + ((c.py(to[1]) - c.py(from[1])) * k) / steps, { buttons: 1 });
      await sleep(15);
    }
    await sleep(120);
    await mouse('mouseReleased', c.px(to[0]), c.py(to[1]));
    await sleep(220);
  }

  async function capture(c, name, clip) {
    const s = await send('Page.captureScreenshot', { format: 'png', clip: { ...clip, scale: 1 } });
    const f = path.join(OUT, `${name}.png`);
    fs.writeFileSync(f, Buffer.from(s.data, 'base64'));
    return f;
  }

  async function scenario(mouseMode) {
    const tag = mouseMode ? 'mouse' : 'plain';
    const meta = await evalJs(`window.__make(${JSON.stringify({ cols: 200, rows: 20, data: DATA, mouseMode })})`);
    await sleep(300);
    const cell = await evalJs('window.__cell()');
    const rows = await evalJs('window.__rows()');
    const yA = rows.findIndex((t) => t.includes('dbc_admin.sh'));
    const yB = rows.findIndex((t) => t.includes('dbc_health.sh'));
    const c = { tag, meta, cell, yA, yB,
      px: (col) => cell.left + (col + 0.5) * cell.cw,
      py: (r) => cell.top + (r + 0.5) * cell.ch };
    rec(`${tag}: 屏幕内容就位（两个 .sh 文件行已定位）`, meta.clamp && yA >= 0 && yB >= 0, JSON.stringify({ yA, yB }));

    // 从第一个文件名左侧按下，拖到第二行行中偏右（普通拖选，不按 Alt）
    await drag(c, [30, yA], [52, yB]);

    // 取样区域 = 选区层在「第二个文件行」上实际覆盖的矩形（精确到格），
    // 之前用整两行截图会把矩形外的文字也算进来，看不出「文字被底色盖住」
    const rect = await evalJs(`window.__selRect(${yB})`);
    const rectA = await evalJs(`window.__selRect(${yA})`);
    rec(`${tag}: 选区层覆盖到第二个文件行（取样矩形有效）`, !!rect && rect.width > 100, JSON.stringify(rect));

    const before = await capture(c, `${tag}-0-before`, rect);
    const sBefore = scan(before);

    const after = await capture(c, `${tag}-1-selected`, rect);
    const sAfter = scan(after);
    const probe = await evalJs('window.__probe()');
    const copyOk = await evalJs('window.__lastCopy === undefined ? null : window.__lastCopy');

    // 鼠标模式：mouseup 已触发静默复制（可能夺走焦点）；键盘模式保持原样
    await sleep(200);
    const settled = await capture(c, `${tag}-2-settled`, rect);
    const sSettled = scan(settled);
    const probe2 = await evalJs('window.__probe()');

    // 关键一步：模拟「xterm 的文字抬升没生效」（把 xterm-decoration-top 类全摘掉）
    // —— 不透明选区底色会不会盖住文字，就取决于结构上有没有兜底
    const dropped = await evalJs('window.__dropLift()');
    await sleep(150);
    const noLift = await capture(c, `${tag}-3-nolift`, rect);
    const sNoLift = scan(noLift);

    return { tag, yA, yB, rect, rectA, sBefore, sAfter, sSettled, sNoLift, dropped, probe, probe2, copyOk, after, settled, noLift };
  }

  const plain = await scenario(false);
  const mouseR = await scenario(true);

  console.log(JSON.stringify({
    guard: GUARD,
    plain: { before: plain.sBefore, after: plain.sAfter, settled: plain.sSettled, noLift: plain.sNoLift, dropped: plain.dropped,
      divs: plain.probe.divs, spans: plain.probe.selSpanStats,
      focus: plain.probe.focus, xtermFocusClass: plain.probe.xtermFocusClass, activeEl: plain.probe.activeEl },
    mouse: { before: mouseR.sBefore, after: mouseR.sAfter, settled: mouseR.sSettled, noLift: mouseR.sNoLift, dropped: mouseR.dropped,
      divs: mouseR.probe.divs, spans: mouseR.probe.selSpanStats,
      focus: mouseR.probe.focus, xtermFocusClass: mouseR.probe.xtermFocusClass, activeEl: mouseR.probe.activeEl,
      focusAfterCopy: mouseR.probe2.activeEl, xtermFocusAfterCopy: mouseR.probe2.xtermFocusClass,
      copyOk: mouseR.copyOk },
  }, null, 1));

  // 断言：选中后矩形内仍应有文字像素
  rec('键盘/普通模式：选中后矩形内可见文字像素', plain.sAfter.dark > 200, JSON.stringify(plain.sAfter));
  rec('鼠标模式：选中（选中即复制）后矩形内可见文字像素', mouseR.sAfter.dark > 200, JSON.stringify(mouseR.sAfter));
  rec('鼠标模式：选中即复制执行成功', mouseR.copyOk === true, String(mouseR.copyOk));
  rec('鼠标模式：复制后焦点回到终端（后续键入不丢）',
    mouseR.probe2.activeEl === 'TEXTAREA' && mouseR.probe2.xtermFocusClass === true,
    JSON.stringify({ activeEl: mouseR.probe2.activeEl, cls: mouseR.probe2.xtermFocusClass }));
  rec('鼠标模式：被选单元格全部带 xterm-decoration-top（文字抬到高亮之上）',
    mouseR.probe.selSpanStats.notTop === 0 && mouseR.probe.selSpanStats.top > 0, JSON.stringify(mouseR.probe.selSpanStats));
  // 结构性兜底：抬升被摘掉后（等价于「xterm 的提升没生效」），文字仍应在高亮之上
  rec('摘掉 xterm-decoration-top 后：文字仍可见（依赖选区层压在文字层之下）',
    plain.sNoLift.dark > 200 && mouseR.sNoLift.dark > 200,
    JSON.stringify({ plain: plain.sNoLift, mouse: mouseR.sNoLift, dropped: mouseR.dropped }));
  // 兜底不能把高亮弄丢：选区底色仍要占满取样区域
  rec('摘掉 xterm-decoration-top 后：高亮底色仍在（选区没被兜底规则藏掉）',
    mouseR.sNoLift.sel > mouseR.sNoLift.total * 0.5,
    JSON.stringify({ noLift: mouseR.sNoLift }));

  console.log('---');
  console.log(`total=${pass + fail} pass=${pass} fail=${fail}`);
  cleanup(); process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('ERROR', e); process.exit(1); });
