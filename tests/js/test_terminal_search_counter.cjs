/* 真实 xterm 搜索计数（第七十批）回归：decorations 开关下 findNext/findPrevious + onDidChangeResults
 *
 * 现场（用户反馈）：部署后终端搜索「没法计数也没法搜索」，输入关键词后 Enter 无任何选中。
 * 怀疑点：findNext/findPrevious 传入 decorations 选项后 addon 内部抛异常（该事件需 decorations
 * 才会触发， counter 依赖它）。本脚本用真实 xterm 5.3 + SearchAddon 0.13（与线上同版本）
 * 在 headless Edge 里还原 TerminalPane 的完整调用序列并断言：
 *   1) findNext(decorations) 不抛异常且选中匹配
 *   2) onDidChangeResults 给出 resultCount / resultIndex
 *   3) Enter 连按（findNext incremental）索引前进、findPrevious 后退
 *   4) clearDecorations（关搜索条）后重新查找仍可用
 *
 * 用法：node tests/js/test_terminal_search_counter.cjs
 */
const http = require('http');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const EDGE = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const ROOT = path.resolve(__dirname, '../..');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let pass = 0;
let fail = 0;
const rec = (name, ok, detail = '') => {
  if (ok) { pass += 1; console.log('PASS ' + name); } else { fail += 1; console.log('FAIL ' + name + (detail ? ' -> ' + detail : '')); }
};

/* 浅色主题的装饰色（与 TerminalPane.vue SEARCH_DECORATIONS.light 一致，#RRGGBB 字面量） */
const DECOR = {
  matchBackground: '#FFF1B8', matchBorder: '#E8C547', matchOverviewRuler: '#E8C547',
  activeMatchBackground: '#FFB020', activeMatchBorder: '#E08900', activeMatchColorOverviewRuler: '#E08900',
};

const DATA = [
  'total 16',
  '-rw-rw-r-- 1 tbcs tbcs 238 Oct 10 08:42 dbc_loader.bat',
  '-rw-rw-r-- 1 tbcs tbcs 235 Oct 10 08:42 dbc_admin.bat',
  '-rwxr-xr-x 1 tbcs tbcs 241 Oct 29 08:00 dbc_admin.sh',
  '-rwxr-xr-x 1 tbcs tbcs 288 Oct 29 08:00 dbc_health.sh',
  '[root@host bin]# ',
].join('\r\n');

const PAGE = `<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="/xterm.css">
<style>html,body{margin:0;background:#fff}</style>
</head><body><div style="width:1600px;height:760px"><div id="t"></div></div>
<script src="/xterm.js"></script>
<script src="/addon.js"></script>
<script>
/* UMD 全局是命名空间对象：SearchAddon.SearchAddon 才是类 */
const SearchAddonCtor = (typeof SearchAddon !== 'undefined' && SearchAddon.SearchAddon) ? SearchAddon.SearchAddon : SearchAddon;
window.__results = [];
window.__make = (proposedApi) => {
  const host = document.getElementById('t');
  if (window.__term) { try { window.__addon.dispose(); } catch (e) {} try { window.__term.dispose(); } catch (e) {} }
  host.innerHTML = '';
  const term = new Terminal({ cols: 120, rows: 20, fontSize: 14, allowProposedApi: proposedApi !== false });
  const addon = new SearchAddonCtor();
  window.__results = [];
  addon.onDidChangeResults((r) => window.__results.push(r));
  term.loadAddon(addon);
  term.open(host);
  window.__term = term; window.__addon = addon;
  return new Promise((res) => term.write(${JSON.stringify(DATA)}, () => res(true)));
};
/* 还原 TerminalPane.findNext / findPrev 的真实参数（extra 为 VS Code 式开关） */
window.__findNext = (kw, decor, extra) => {
  try {
    const opts = Object.assign(decor ? { incremental: true, decorations: ${JSON.stringify(DECOR)} } : { incremental: true }, extra || {});
    const hit = window.__addon.findNext(kw, opts);
    return { ok: true, hit, sel: window.__term.getSelection() };
  } catch (e) { return { ok: false, err: String(e && e.stack || e) }; }
};
window.__findPrev = (kw, decor) => {
  try {
    const opts = decor ? { decorations: ${JSON.stringify(DECOR)} } : {};
    const hit = window.__addon.findPrevious(kw, opts);
    return { ok: true, hit, sel: window.__term.getSelection() };
  } catch (e) { return { ok: false, err: String(e && e.stack || e) }; }
};
window.__clear = () => { try { window.__addon.clearDecorations(); return { ok: true }; } catch (e) { return { ok: false, err: String(e) }; } };
window.__decorCount = () => document.querySelectorAll('.xterm-decoration-container .xterm-decoration').length;
/* 与 TerminalPane.findWithDecorations 同构的降级逻辑：decorations 抛异常 → 退普通查找 */
window.__findSafe = (kw) => {
  const tryFind = (opts) => {
    try { return { ok: true, hit: window.__addon.findNext(kw, opts), sel: window.__term.getSelection() }; }
    catch (e) { return { ok: false, err: String(e && e.message || e) }; }
  };
  const first = tryFind({ incremental: true, decorations: ${JSON.stringify(DECOR)} });
  if (first.ok) return { degraded: false, ...first };
  try { window.__addon.clearDecorations(); } catch (e) {}
  const second = tryFind({ incremental: true });
  return { degraded: true, firstErr: first.err, ...second };
};
window.__ready = true;
</script></body></html>`;

(async () => {
  const port = 9700 + (process.pid % 200);
  const dbg = port + 200;
  const udd = path.join(os.tmpdir(), `termsearch-${Date.now()}`);
  const server = http.createServer((req, res) => {
    const u = req.url.split('?')[0];
    if (u === '/') { res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' }); res.end(PAGE); return; }
    const map = {
      '/xterm.js': path.join(ROOT, 'frontend/node_modules/xterm/lib/xterm.js'),
      '/xterm.css': path.join(ROOT, 'frontend/node_modules/xterm/css/xterm.css'),
      '/addon.js': path.join(ROOT, 'frontend/node_modules/xterm-addon-search/lib/xterm-addon-search.js'),
    };
    const f = map[u];
    if (!f || !fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': u.endsWith('.css') ? 'text/css' : 'text/javascript' });
    res.end(fs.readFileSync(f));
  });
  await new Promise((r) => server.listen(port, '127.0.0.1', r));
  const edge = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-first-run',
    `--remote-debugging-port=${dbg}`, `--user-data-dir=${udd}`, '--window-size=1900,1000', 'about:blank'], { stdio: 'ignore' });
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
  let pageExc = '';
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString());
    if (m.method === 'Runtime.exceptionThrown' && !pageExc) {
      pageExc = JSON.stringify(m.params.exceptionDetails).slice(0, 800);
    }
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

  await evalJs('window.__make(true)');
  await sleep(200);

  /* ── 场景一：带 decorations（线上新路径）── */
  const r1 = await evalJs('window.__findNext("dbc_admin", true)');
  rec('decor: findNext 不抛异常', r1.ok, r1.err || '');
  rec('decor: findNext 选中首个匹配', r1.ok && r1.sel === 'dbc_admin', JSON.stringify({ hit: r1.hit, sel: r1.sel }));
  await sleep(150);
  const res1 = await evalJs('window.__results');
  const last1 = res1[res1.length - 1] || {};
  rec('decor: onDidChangeResults 已触发', res1.length > 0, JSON.stringify(res1));
  rec('decor: resultCount >= 2（dbc_admin.bat/.sh 两处）', last1.resultCount >= 2, JSON.stringify(last1));
  rec('decor: resultIndex = 0', last1.resultIndex === 0, JSON.stringify(last1));
  const decN = await evalJs('window.__decorCount()');
  rec('decor: 高亮装饰已挂载（>=2 个 .xterm-decoration）', decN >= 2, `count=${decN}`);

  /* Enter 连按 → 索引前进 */
  const r2 = await evalJs('window.__findNext("dbc_admin", true)');
  rec('decor: 第二次 findNext 正常', r2.ok && r2.sel === 'dbc_admin', JSON.stringify(r2));
  await sleep(120);
  const last2 = (await evalJs('window.__results')).slice(-1)[0] || {};
  rec('decor: resultIndex 前进到 1', last2.resultIndex === 1, JSON.stringify(last2));

  /* Shift+Enter → findPrevious 后退 */
  const r3 = await evalJs('window.__findPrev("dbc_admin", true)');
  rec('decor: findPrevious 正常', r3.ok && r3.sel === 'dbc_admin', JSON.stringify(r3));
  await sleep(120);
  const last3 = (await evalJs('window.__results')).slice(-1)[0] || {};
  rec('decor: resultIndex 退回 0', last3.resultIndex === 0, JSON.stringify(last3));

  /* 关搜索条（clearDecorations）后重新查找仍可用 */
  const rc = await evalJs('window.__clear()');
  const r4 = await evalJs('window.__findNext("dbc_health", true)');
  rec('decor: clearDecorations 后重新查找正常', rc.ok && r4.ok && r4.sel === 'dbc_health', JSON.stringify({ rc, r4 }));

  /* ── 场景二：不带 decorations（旧行为基线，确保没有被动破坏）── */
  const n1 = await evalJs('window.__findNext("dbc_admin", false)');
  rec('plain: findNext 不抛异常', n1.ok, n1.err || '');
  rec('plain: findNext 选中首个匹配', n1.ok && n1.sel === 'dbc_admin', JSON.stringify({ hit: n1.hit, sel: n1.sel }));

  /* ── 场景二点五：VS Code 式开关 caseSensitive / wholeWord / regex ── */
  const evalClear = async () => { try { await evalJs('window.__clear()'); } catch {} };
  /* 区分大小写：数据里只有大写 Oct，无小写 oct */
  await evalJs('window.__findNext("dbc_health", true)'); await sleep(100); await evalClear(); await sleep(60);
  const c1 = await evalJs('window.__findNext("oct", true, { caseSensitive: false })'); await sleep(100);
  rec('开关: 关闭大小写敏感 → "oct" 命中 "Oct"', c1.ok && c1.hit === true && c1.sel === 'Oct', JSON.stringify({ hit: c1.hit, sel: c1.sel }));
  await evalClear(); await sleep(60);
  const c2 = await evalJs('window.__findNext("oct", true, { caseSensitive: true })');
  rec('开关: 开启大小写敏感 → "oct" 无命中', c2.ok && c2.hit === false, JSON.stringify({ hit: c2.hit, sel: c2.sel, err: c2.err || '' }));
  await evalClear(); await sleep(60);
  /* 全词匹配：bc 是 dbc_admin 的子串，整词限定后不应命中 */
  const w1 = await evalJs('window.__findNext("bc", true, { wholeWord: false })'); await sleep(100);
  rec('开关: 关闭全词匹配 → "bc" 命中子串', w1.ok && w1.hit === true && /^bc$/.test(w1.sel || ''), JSON.stringify({ hit: w1.hit, sel: w1.sel }));
  await evalClear(); await sleep(60);
  const w2 = await evalJs('window.__findNext("bc", true, { wholeWord: true })');
  rec('开关: 开启全词匹配 → "bc" 无命中', w2.ok && w2.hit === false, JSON.stringify({ hit: w2.hit, sel: w2.sel, err: w2.err || '' }));
  await evalClear(); await sleep(60);
  /* 正则：dbc_\\w+\\.sh 应命中 dbc_loader.bat 之后的 .sh 文件名 */
  const rx1 = await evalJs('window.__findNext("dbc_\\\\w+\\\\.sh", true, { regex: true })'); await sleep(100);
  rec('开关: 正则 dbc_\\w+\\.sh 命中', rx1.ok && rx1.hit === true && /^dbc_\w+\.sh$/.test(rx1.sel || ''), JSON.stringify({ hit: rx1.hit, sel: rx1.sel, err: rx1.err || '' }));
  await evalClear(); await sleep(60);
  /* 正则大小写开关联动：regex + caseSensitive */
  const rx2 = await evalJs('window.__findNext("DBC_\\\\w+", true, { regex: true, caseSensitive: true })');
  rec('开关: 正则+大小写敏感 → 大写 DBC_ 无命中', rx2.ok && rx2.hit === false, JSON.stringify({ hit: rx2.hit, err: rx2.err || '' }));

  /* ── 场景三：allowProposedApi=false（线上故障现场）+ 组件降级逻辑 ──
     decorations 路径必抛；降级后普通查找仍要选中匹配（搜索不中断） */
  await evalJs('window.__make(false)');
  await sleep(200);
  const s1 = await evalJs('window.__findSafe("dbc_admin")');
  rec('降级: decorations 路径确实抛异常（复现线上故障）', s1.degraded === true, JSON.stringify(s1));
  rec('降级: 退普通查找后仍选中匹配', s1.ok && s1.sel === 'dbc_admin', JSON.stringify({ hit: s1.hit, sel: s1.sel }));

  rec('页面无未捕获异常', pageExc === '', pageExc);

  console.log(`\\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('FATAL', e); process.exit(2); });
