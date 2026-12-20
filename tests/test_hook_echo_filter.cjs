#!/usr/bin/env node
/* ══════════════════════════════════════════════════════════════════
   OSC7 钩子回显过滤器单测（createHookEchoFilter）
   夹具 = 真机 PTY 回显字节流（tests/hook_echo_fixtures.json，
   probe_pty_echo*.py 采集 bash E1/E2/E3、zsh Z1、dash D1 等真实形态）。
   断言：所有真实形态下钩子原文零泄漏、真实输出（MOTD/提示符/报错）保留、
   跨块/逐字节喂入结果与整块一致。
   运行：node tests/test_hook_echo_filter.cjs  （exit 0 = ALL PASS）
   ══════════════════════════════════════════════════════════════════ */
const fs = require('fs');
const path = require('path');

// 从源码提取 createHookEchoFilter（与运行时同源，避免模块解析差异）
const src = fs.readFileSync(
  path.join(__dirname, '..', 'frontend', 'src', 'utils', 'terminal-connection.js'), 'utf8');
const start = src.indexOf('function createHookEchoFilter');
const end = src.indexOf('export class TerminalConnection');
if (start < 0 || end < 0 || end <= start) {
  console.error('FATAL: createHookEchoFilter 提取失败');
  process.exit(1);
}
const factory = new Function(src.slice(start, end) + '\nreturn createHookEchoFilter;')();

const fx = JSON.parse(fs.readFileSync(path.join(__dirname, 'hook_echo_fixtures.json'), 'utf8'));
const HOOK = fx.hook;
const dec = (u8) => new TextDecoder().decode(u8);
const enc = (s) => new Uint8Array(Buffer.from(s, 'latin1'));

let pass = 0;
let fail = 0;
function check(name, cond, detail) {
  if (cond) {
    pass += 1;
    console.log('ok   ' + name);
  } else {
    fail += 1;
    console.log('FAIL ' + name + (detail ? '  | ' + detail : ''));
  }
}

function runFilter(inputU8, chunks) {
  // chunks: null=整块；number=固定块大小；'byte'=逐字节
  const f = factory(HOOK);
  const outParts = [];
  if (chunks === null) {
    outParts.push(f(inputU8));
  } else if (chunks === 'byte') {
    for (let k = 0; k < inputU8.length; k += 1) outParts.push(f(inputU8.subarray(k, k + 1)));
  } else {
    for (let k = 0; k < inputU8.length; k += chunks) {
      outParts.push(f(inputU8.subarray(k, Math.min(k + chunks, inputU8.length))));
    }
  }
  let n = 0;
  for (const p of outParts) n += p.length;
  const out = new Uint8Array(n);
  let o = 0;
  for (const p of outParts) { out.set(p, o); o += p.length; }
  return out;
}

const HOOK_MARK = '__mock_osc7(){ printf';
const hasHook = (u8) => dec(u8).includes(HOOK_MARK);
const hasStr = (u8, s) => dec(u8).includes(s);

/* ── 1. 真实形态夹具：整块喂入 ─────────────────────────────────── */
const NEEDLES = {
  'E1-prompt-ready': ['MOCKPROMPT$ '],
  'E2-during-rc': ['root@dc00bfb4c4bf:/# '],
  'E3-motd-interleave': ['=== MOTD line 1 ===', '=== MOTD line 6 ===', 'root@dc00bfb4c4bf:/# '],
  'E4-cols200': ['MOCKPROMPT$ '],
  'E5-stty-sandwich': ['stty -echo', 'MOCKPROMPT$ '],
  'E6-double-echo': ['root@dc00bfb4c4bf:/# '],
  'Z1-zsh-prompt': ['MOCKPROMPT$ '],
  'Z2-zsh-during-rc': ['MOCKPROMPT$ '],
  'Z2b-zsh-during-zshrc': ['MOCKPROMPT$ '],
  'Z3-zsh-stty': ['stty -echo'],
  'D1-dash': ['dash: 1: Syntax error', 'MOCKPROMPT$ '],
};
// 这些场景夹具本身不含钩子回显（E5 三明治生效）→ 过滤器应原样直通
const NO_ECHO_CASES = new Set(['E5-stty-sandwich']);

for (const [name, raw] of Object.entries(fx.cases)) {
  const input = new Uint8Array(Buffer.from(raw, 'base64'));
  const expectHook = !NO_ECHO_CASES.has(name);
  if (expectHook) {
    check('夹具自检 ' + name + ' 含钩子回显', hasHook(input));
  }
  const out = runFilter(input, null);
  check(name + ' 整块 → 钩子零泄漏', !hasHook(out),
    '泄漏片段: ' + dec(out).slice(Math.max(0, dec(out).indexOf('__mock_osc7') - 20), dec(out).indexOf('__mock_osc7') + 60));
  for (const needle of (NEEDLES[name] || [])) {
    check(name + ' 整块 → 保留「' + needle.trim().slice(0, 24) + '」', hasStr(out, needle));
  }
  if (NO_ECHO_CASES.has(name)) {
    check(name + ' 整块 → 无回显场景原样直通', out.length === input.length);
  }
}

/* ── 2. 跨块一致性：固定块 7/64/173 + 逐字节 ──────────────────── */
for (const [name, raw] of Object.entries(fx.cases)) {
  const input = new Uint8Array(Buffer.from(raw, 'base64'));
  const whole = runFilter(input, null);
  for (const chunks of [7, 64, 173, 'byte']) {
    const out = runFilter(input, chunks);
    const same = out.length === whole.length && out.every((b, k) => b === whole[k]);
    check(name + ' 分块(' + chunks + ') 与整块一致', same,
      'len ' + out.length + ' vs ' + whole.length);
    check(name + ' 分块(' + chunks + ') 钩子零泄漏', !hasHook(out));
  }
}

/* ── 3. 合成场景 ───────────────────────────────────────────────── */
// 3a. 无回显纯输出：原样直通、零扣留尾巴（提示符不缺字符）
{
  const f = factory(HOOK);
  const s = 'Welcome banner\r\nuser@host:~$ ';
  const out = f(enc(s));
  check('无回显纯输出原样直通', dec(out) === s, JSON.stringify(dec(out)));
}
// 3b. 双份回显中间夹提示符（bash E2 形态的最小化合成）→ 两份全剥、提示符保留
{
  const f = factory(HOOK);
  const line = HOOK + '\r\n';
  const prompt = 'root@h:~# ';
  const out = dec(f(enc(line + prompt + line + 'done\r\n')));
  check('合成双份回显全剥', !out.includes(HOOK_MARK), out.slice(0, 120));
  check('合成双份回显→提示符保留', out.includes(prompt));
  check('合成双份回显→后续输出保留', out.includes('done'));
}
// 3c. zsh 形态碎片（X\x08 前缀 + \r\x1b[K 换行点 + 边界字符重复）→ 全剥
{
  const f = factory(HOOK);
  // 从 Z1 夹具中抠出真实碎片回显段（含 \r\x1b[K / H\rH / "\r"）
  const z1 = dec(new Uint8Array(Buffer.from(fx.cases['Z1-zsh-prompt'], 'base64')));
  const segStart = z1.indexOf('_\x08__mock_osc7');
  const segEnd = z1.indexOf('__mock_osc7\x1b[?2004l');
  const seg = z1.slice(segStart, segEnd + '__mock_osc7'.length);
  const out = dec(f(enc('PROMPT$ ' + seg + '\x1b[?2004l\r\r\nNEXT\r\n')));
  check('合成 zsh 碎片回显全剥', !out.includes(HOOK_MARK), out.slice(0, 120));
  check('合成 zsh 碎片→前缀提示符保留', out.includes('PROMPT$ '));
  check('合成 zsh 碎片→后续输出保留', out.includes('NEXT'));
}
// 3d. 超时兜底：无回显时 8s 后不扣留（deadline 用伪造时间无法快进——
//     退化验证：全新过滤器喂普通输出立即直通即可，兜底路径由 3a 覆盖语义）
{
  const f = factory(HOOK);
  const out = f(enc('abc'));
  check('普通短输出零扣留', dec(out) === 'abc');
}
// 3e. 双提示符修复：吞回显行尾后清掉旧提示符行，新提示符落在同一行。
{
  const f = factory(HOOK);
  const out = dec(f(enc('MOCKPROMPT$ ' + HOOK + '\r\nMOCKPROMPT$ ')));
  check('bash 回显后清旧提示符行', out === 'MOCKPROMPT$ \r\x1b[KMOCKPROMPT$ ', JSON.stringify(out));
}
// 3f. zsh 行尾形态：bracketed-paste 恢复序列 + \r\r\n 一并吞掉。
{
  const f = factory(HOOK);
  const out = dec(f(enc('PROMPT$ ' + HOOK + '\x1b[?2004l\r\r\nNEXT\r\n')));
  check('zsh 回显后仅保留新提示符', out === 'PROMPT$ \r\x1b[KNEXT\r\n', JSON.stringify(out));
}
// 3g. 恢复序列假阳性前缀必须原样回吐，不能误吞真实输出。
{
  const f = factory(HOOK);
  const out = dec(f(enc('PROMPT$ ' + HOOK + '\x1b[?2004X\r\nNEXT')));
  check('恢复序列假前缀原样回吐', out === 'PROMPT$ \r\x1b[K\x1b[?2004X\r\nNEXT', JSON.stringify(out));
}

/* ── 4. OSC7 钩子重注入（su / sudo -i / docker exec 之后）─────────
   注入点在提示符之后、光标停在行尾，前端传 clearLine:false（字节被吞后
   光标本来就没动，不该再擦掉用户眼前的提示符行）。回显形态与 E1 同源
   （bash 提示符就绪后注入 = 1 份连续），只是命令文本换成了 POSIX 安全版。 */
{
  const ALT = fx.hook_reinject || '';
  check('夹具含重注入钩子文本', ALT.length > 100 && ALT.startsWith('__mock_osc7'));
  const e1 = dec(new Uint8Array(Buffer.from(fx.cases['E1-prompt-ready'], 'base64')));
  const s = e1.indexOf('__mock_osc7(){ printf');
  const e = e1.indexOf('\r', s);
  check('E1 夹具可定位旧钩子回显行', s >= 0 && e > s);
  if (s >= 0 && e > s) {
    const replaced = e1.slice(0, s) + ALT + e1.slice(e);
    const input = enc(replaced);
    check('重注入夹具含新钩子回显', dec(input).includes(ALT.slice(0, 60)));

    const f = factory(ALT, { maxCopies: 2, deadlineMs: 12000, clearLine: false });
    let out = '';
    for (let k = 0; k < input.length; k += 37) {
      out += dec(f(input.subarray(k, Math.min(k + 37, input.length))));
    }
    check('重注入回显零泄漏（分块 37）', !out.includes('__mock_osc7(){ printf'),
      JSON.stringify(out.slice(0, 140)));
    check('重注入不擦旧提示符行（clearLine:false）', !out.includes('\r\x1b[K'),
      JSON.stringify(out.slice(0, 100)));
    check('重注入保留原有提示符', out.includes('MOCKPROMPT$ '), JSON.stringify(out.slice(0, 100)));
    // 关键：剥的是「注入行的回显」，不能把新 shell 随后吐的 OSC7 一起吃掉
    // （吃掉了文件名依旧不会变成链接，等于没修）
    check('重注入后新 shell 的 OSC7 仍到达解析器', out.includes('\x1b]7;'),
      JSON.stringify(out.slice(-160)));

    // 幂等重注入：同一个过滤器遇到两份回显（bash rc 期双份）也要吞完
    const two = ALT + '\r\n' + 'PROMPT2$ ' + ALT + '\r\nNEXT\r\n';
    const g = factory(ALT, { maxCopies: 2, deadlineMs: 12000, clearLine: false });
    const out2 = dec(g(enc(two)));
    check('重注入双份回显全剥', !out2.includes('__mock_osc7(){ printf'), out2.slice(0, 120));
    check('重注入双份回显→后续输出保留', out2.includes('NEXT'), out2.slice(0, 120));
  }
}

console.log('\n== ' + pass + ' passed, ' + fail + ' failed ==');
process.exit(fail ? 1 : 0);
