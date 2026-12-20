#!/usr/bin/env node
/* 对照探针：旧版过滤器（53 批·连续匹配+命中即停）跑真实 E2/Z1 夹具，证明泄漏；
   新版同夹具零泄漏（test_hook_echo_filter.cjs 已 133/133）。 */
const fs = require('fs');
const path = require('path');

// ── 旧版逻辑（照抄 53 批 createHookEchoFilter，仅作对照）──────────
function createHookEchoFilterOld(hookText) {
  const hook = new TextEncoder().encode(String(hookText || ''));
  if (!hookText || hook.length < 4) return null;
  const deadline = Date.now() + 8000;
  const EMPTY = new Uint8Array(0);
  let buf = EMPTY;
  let tailLeft = -1;
  let disabled = false;
  const concat = (a, b) => {
    const out = new Uint8Array(a.length + b.length);
    out.set(a); out.set(b, a.length); return out;
  };
  const tailIsHookPrefix = (offset) => {
    const len = Math.min(buf.length - offset, hook.length);
    for (let k = 0; k < len; k += 1) { if (buf[offset + k] !== hook[k]) return false; }
    return true;
  };
  return function feed(bytes) {
    if (disabled) return bytes;
    if (Date.now() > deadline) { disabled = true; return buf.length ? concat(buf, bytes) : bytes; }
    buf = concat(buf, bytes);
    if (tailLeft >= 0) {
      let i = 0;
      while (i < buf.length && tailLeft > 0 && (buf[i] === 13 || buf[i] === 10)) { i += 1; tailLeft -= 1; }
      const rest = buf.subarray(i); buf = EMPTY; disabled = true; return rest;
    }
    let idx = -1;
    for (let s = 0; s + hook.length <= buf.length; s += 1) {
      if (buf[s] === hook[0] && tailIsHookPrefix(s)) { idx = s; break; }
    }
    if (idx < 0) {
      let keep = Math.min(buf.length, hook.length - 1);
      while (keep > 0 && !tailIsHookPrefix(buf.length - keep)) keep -= 1;
      const out = keep > 0 ? buf.subarray(0, buf.length - keep) : buf;
      buf = keep > 0 ? new Uint8Array(buf.subarray(buf.length - keep)) : EMPTY;
      return out;
    }
    const before = buf.subarray(0, idx);
    let e = idx + hook.length; let eaten = 0;
    while (e < buf.length && eaten < 2 && (buf[e] === 13 || buf[e] === 10)) { e += 1; eaten += 1; }
    const rest = buf.subarray(e); const bufLen = buf.length; buf = EMPTY;
    if (eaten >= 2 || e < bufLen) { disabled = true; return concat(before, rest); }
    tailLeft = 2 - eaten; return before;
  };
}

const fx = JSON.parse(fs.readFileSync(path.join(__dirname, 'hook_echo_fixtures.json'), 'utf8'));
const dec = (u8) => new TextDecoder().decode(u8);
for (const name of ['E2-during-rc', 'E6-double-echo', 'Z1-zsh-prompt', 'Z3-zsh-stty']) {
  const input = new Uint8Array(Buffer.from(fx.cases[name], 'base64'));
  const f = createHookEchoFilterOld(fx.hook);
  const out = dec(f(input));
  const leaked = out.includes('__mock_osc7(){ printf');
  console.log((leaked ? '旧版 LEAK ' : '旧版 ok   ') + name +
    (leaked ? '  残留: ' + JSON.stringify(out.slice(out.indexOf('__mock_osc7'), out.indexOf('__mock_osc7') + 50)) : ''));
}
