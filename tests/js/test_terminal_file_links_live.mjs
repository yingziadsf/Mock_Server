/* terminal-file-links · 乐观链接行为单测（node 直跑）
 *
 * 场景：会话切换过 shell（sudo -i / kubectl exec）→ /file/stat 返回
 * shell_fallback=true → SFTP 看不见的候选若「像文件名」应变成可点链接；
 * 不像文件名的（权限串 / 数字 / 日期 / 用户名）不能。
 * 用法：node tests/js/test_terminal_file_links_live.mjs
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, '../../frontend/src/utils/terminal-file-links.js');
const tmpMod = path.join(HERE, '.tmp-terminal-file-links.mjs');
const tmpStub = path.join(HERE, '.tmp-api-stub.mjs');

const src = fs.readFileSync(SRC, 'utf8');
if (!src.includes("from '@/api'")) throw new Error('未找到 @/api import');
fs.writeFileSync(tmpMod, src.replace("from '@/api'", "from './.tmp-api-stub.mjs'"));
fs.writeFileSync(tmpStub, `export const state = { fallback: true, calls: 0 };
export const terminalApi = {
  async statFiles({ paths }) {
    state.calls += 1;
    return { items: paths.map((raw) => ({ raw, exists: false })), shell_fallback: state.fallback };
  },
};
`);

const { registerFileLinks, looksLikeFileName } = await import('./.tmp-terminal-file-links.mjs?' + Date.now());
const stub = await import('./.tmp-api-stub.mjs');

let pass = 0;
let fail = 0;
const rec = (name, ok, detail = '') => {
  if (ok) { pass += 1; console.log('PASS ' + name); }
  else { fail += 1; console.log('FAIL ' + name + (detail ? ' -> ' + detail : '')); }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function makeTerm(lineText) {
  let provider = null;
  const opened = [];
  return {
    opened,
    get provider() { return provider; },
    registerLinkProvider(p) { provider = p; },
    buffer: { active: { getLine: () => ({ translateToString: (trim) => (trim ? lineText.trimEnd() : lineText) }) } },
    get opts() {
      return {
        isEnabled: () => true,
        getCwd: () => '/root',
        connId: () => 'conn1',
        onOpen: (sel) => opened.push(sel),
      };
    },
  };
}

async function linksFor(lineText, fallback) {
  stub.state.fallback = fallback;
  const term = makeTerm(lineText);
  registerFileLinks(term, term.opts);
  let got;
  term.provider.provideLinks(1, (l) => { got = l; });
  await sleep(60);
  return { links: got || [], term };
}

const LS_LINE = '-rw-r--r-- 1 root root 3192 Dec  3 12:16 svc_mod_13.sh';

{
  const { links } = await linksFor(LS_LINE, true);
  rec('fallback: 只把文件名挂成链接',
    links.length === 1 && links[0].text === 'svc_mod_13.sh',
    JSON.stringify(links.map((l) => l.text)));
  rec('fallback: 链接 range 落在该 token 上',
    links.length === 1
      && LS_LINE.slice(links[0].range.start.x - 1, links[0].range.end.x - 1) === 'svc_mod_13.sh',
    JSON.stringify(links[0] && links[0].range));
  rec('fallback: 权限串/数字/日期不挂链接',
    links.every((l) => !['-rw-r--r--', '1', 'root', '3192', 'Dec', '3', '12:16'].includes(l.text)));
}

{
  const { links, term } = await linksFor(LS_LINE, false);
  rec('no fallback: 未验证候选不挂链接', links.length === 0, JSON.stringify(links.map((l) => l.text)));
  rec('no fallback: /file/stat 被调用', stub.state.calls > 0);
  rec('no fallback: 普通点击不打开', term.opened.length === 0);
}

{
  // Ctrl+点击走 onOpen，并带 unverified 标记
  const { links, term } = await linksFor(LS_LINE, true);
  links[0].activate({ ctrlKey: true });
  rec('Ctrl+点击触发 onOpen', term.opened.length === 1, JSON.stringify(term.opened));
  rec('onOpen 标记 unverified', term.opened[0] && term.opened[0].unverified === true,
    JSON.stringify(term.opened[0]));
  links[0].activate({ ctrlKey: false });
  rec('普通点击不动作', term.opened.length === 1);
}

{
  // 容器内的相对路径 / 绝对路径：即使没有扩展名也应可点
  const line = 'total 8  /opt/app/conf  app-config';
  const { links } = await linksFor(line, true);
  rec('路径候选挂链接', links.some((l) => l.text === '/opt/app/conf'),
    JSON.stringify(links.map((l) => l.text)));
  rec('无扩展名的裸词不挂链接', !links.some((l) => l.text === 'app-config'));
}

{
  // 错误路径：stat 抛错（断连）→ 不挂链接、不崩
  stub.state.fallback = true;
  const term = makeTerm(LS_LINE);
  registerFileLinks(term, term.opts);
  const orig = stub.terminalApi.statFiles;
  stub.terminalApi.statFiles = async () => { throw new Error('boom'); };
  let got;
  term.provider.provideLinks(1, (l) => { got = l; });
  await sleep(50);
  stub.terminalApi.statFiles = orig;
  rec('stat 失败时安全降级', got === undefined, JSON.stringify(got));
}

rec('looksLikeFileName 仍导出', looksLikeFileName('a.sh') === true);
rec('looksLikeFileName 拒绝日期', looksLikeFileName('2026-12-04') === false);

fs.rmSync(tmpMod, { force: true });
fs.rmSync(tmpStub, { force: true });

console.log('---');
console.log(`total=${pass + fail} pass=${pass} fail=${fail}`);
process.exit(fail ? 1 : 0);
