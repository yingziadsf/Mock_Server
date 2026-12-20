/* ══════════════════════════════════════════════════════════════════
   Web 终端 · 文件名链接探测（Ctrl+点击打开）+ OSC 7 当前目录解析

   链接探测：xterm.js registerLinkProvider —— 鼠标悬停到某行时提取
   「文件名样」候选 token，批量交给后端 SFTP stat 验证存在性，真实
   存在的文件加下划线；Ctrl/⌘+左键打开（普通点击不动作，不干扰终端）。

   OSC 7：后端在会话建立时向 shell 注入提示符钩子，每次出提示符输出
   ESC]7;file://host/路径 —— 这里解析出「当前目录」供相对路径解析用。
   ══════════════════════════════════════════════════════════════════ */
import { terminalApi } from '@/api';

/* OSC 7 载荷 → 绝对路径。兼容 file://host/path 与纯路径两种形态；
   decodeURIComponent 失败（文件名含裸 % 等）回退原文。 */
export function parseOsc7(data) {
  const s = String(data || '').replace(/\u0007|\u001b\\/g, '');
  let m = /^file:\/\/[^/]*(\/.*)$/i.exec(s);
  if (!m && s.startsWith('/')) m = [null, s];
  if (!m) return null;
  let p = m[1];
  try {
    p = decodeURIComponent(p);
  } catch { /* 裸 % 等非法转义：按原文用 */ }
  return p || null;
}

/* 从一行终端文本提取候选文件名 token：
   - 按空白切分；剥包裹引号与 ls -F 指示符 / 尾部标点；
   - grep 输出的 path:123 额外产出去行号变体；
   - 跳过 URL（WebLinksAddon 已负责）与明显非路径的 token。 */
export function extractCandidates(text, max = 24) {
  const out = [];
  const seen = new Set();
  const push = (tok, start, len) => {
    if (!tok || tok.length < 1 || seen.has(tok) || out.length >= max) return;
    if (/^[A-Za-z][A-Za-z0-9+.-]*:\/\//.test(tok)) return; // http(s):// 等
    if (!/[A-Za-z0-9_/.~\-\u4e00-\u9fa5]/.test(tok)) return; // 无实质字符
    seen.add(tok);
    out.push({ token: tok, start, end: start + len });
  };
  const re = /\S+/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    let tok = m[0];
    let start = m.index;
    if ((tok.startsWith('"') && tok.endsWith('"') && tok.length > 1)
      || (tok.startsWith("'") && tok.endsWith("'") && tok.length > 1)) {
      tok = tok.slice(1, -1);
      start += 1;
    }
    // 尾部标点 / ls -F 指示符反复剥离（file.txt., "a*"）
    while (tok.length > 1 && '.,;:)]}>»'.includes(tok[tok.length - 1])) {
      tok = tok.slice(0, -1);
    }
    while (tok.length > 1 && '*/=@'.includes(tok[tok.length - 1])) {
      tok = tok.slice(0, -1);
    }
    if (!tok) continue;
    push(tok, start, tok.length);
    // grep -n 风格 path:123 / path:123: 掐掉行号再试一个候选
    const gm = /^(.+):(\d+)$/.exec(tok);
    if (gm && gm[1] && gm[1].includes('/')) {
      push(gm[1], start, gm[1].length);
    }
  }
  return out;
}

const CACHE_TTL = 30000;

/**
 * 「看起来像文件名」——SFTP 探测不到时是否值得挂乐观链接。
 *
 * 提权（sudo -i / su -）或进入容器后，SFTP 只认 SSH 登录用户，当前 shell
 * 能看到的文件在 SFTP 侧全都不存在，链接探测会一个都不返回。此时后端给出
 * shell_fallback 标记，前端对**像文件**的候选挂链接，点击时由 /file/open
 * 的 shell 通道在真实身份/命名空间里验证。
 *
 * 这里必须比 extractCandidates 更严格：`ls -l` 输出里的 `root`、`1`、
 * `Dec`、`3192`、`2026-12-04` 都不能变成链接。
 *   - 含 `/` 或 `~` 前缀 → 路径；
 *   - 否則要求「名字.扩展名」，扩展名含字母（纯数字扩展名是日期/版本，排除）。
 */
export function looksLikeFileName(token) {
  const t = String(token || '').trim();
  if (!t || t.length > 260) return false;
  if (t.indexOf('/') >= 0 || t.startsWith('~')) return true;
  // 隐藏文件暂不支持：`.sh` 这类「扩展名碎片」在 ls 输出里也会出现，
  // 无法与 `.bashrc` / `.env` 区分，误挂链接的代价大于收益。
  return /^[^.\s][^\s]*\.[A-Za-z][A-Za-z0-9]{0,7}$/.test(t);
}

/**
 * 注册文件名链接探测器。opts:
 *   isEnabled() → 连接可用（connected 且有 connId）
 *   getCwd()    → 当前跟踪目录（可为 ''）
 *   connId()    → 终端连接 id
 *   onOpen({path, cwd}) → Ctrl+点击回调
 */
export function registerFileLinks(term, opts) {
  let latest = 0; // 悬停行切换竞态：只认最后一次
  const cache = new Map(); // cwd\0token → {ts, exists, is_dir}
  // 正在请求中的 cwd\0token：xterm 在输出滚动时会反复重问同一行，
  // 重复发请求会成倍占用后端与 SSH 通道（同一条 transport 上跑 SFTP），
  // 表现就是终端输入输出变卡——同一批 token 在途期间只发一次。
  const inflight = new Set();

  async function lookup(tokens, cwd) {
    const now = Date.now();
    const keyOf = (t) => cwd + '\u0000' + t;
    const need = tokens.filter((t) => {
      if (inflight.has(keyOf(t))) return false;
      const hit = cache.get(keyOf(t));
      return !hit || now - hit.ts > CACHE_TTL;
    });
    let shellFallback = false;
    if (need.length) {
      need.forEach((t) => inflight.add(keyOf(t)));
      let items = [];
      try {
        const res = await terminalApi.statFiles({
          conn_id: opts.connId(), cwd, paths: need,
        });
        items = res.items || [];
        // 会话已切到别的文件命名空间（su/sudo -i/kubectl exec）：
        // SFTP 的「不存在」不再等于「不可点」，交给乐观链接 + 点击时验证
        shellFallback = !!res.shell_fallback;
      } catch { /* 断连等：全部按不存在处理 */ } finally {
        need.forEach((t) => inflight.delete(keyOf(t)));
      }
      const byRaw = new Map(items.map((it) => [it.raw, it]));
      need.forEach((t) => {
        const it = byRaw.get(t) || { exists: false };
        cache.set(keyOf(t), { ts: now, ...it, fb: shellFallback });
      });
      if (cache.size > 800) cache.clear(); // 防涨
    }
    return tokens.map((t) => cache.get(keyOf(t)) || { exists: false });
  }

  term.registerLinkProvider({
    provideLinks(lineNumber, callback) {
      const seq = ++latest;
      if (!opts.isEnabled()) { callback(undefined); return; }
      const line = term.buffer.active.getLine(lineNumber - 1);
      if (!line) { callback(undefined); return; }
      const text = line.translateToString(true);
      if (!text || text.length > 2000) { callback(undefined); return; }
      const cands = extractCandidates(text);
      if (!cands.length) { callback(undefined); return; }
      const cwd = opts.getCwd() || '';
      lookup(cands.map((c) => c.token), cwd).then((results) => {
        if (seq !== latest) return; // 已被更新的悬停行取代
        const links = [];
        results.forEach((r, i) => {
          const c = cands[i];
          const verified = !!(r && r.exists && !r.is_dir);
          // 提权 / 容器会话：SFTP 看不见但当前 shell 能看到的文件
          const optimistic = !verified && !!(r && r.fb)
            && looksLikeFileName(c.token);
          if (!verified && !optimistic) return;
          links.push({
            text: c.token,
            range: {
              // xterm 1-based 列：end 为Exclusive（WebLinksAddon 同口径 = 末列+1）
              start: { x: c.start + 1, y: lineNumber },
              end: { x: c.end + 1, y: lineNumber },
            },
            // 乐观链接用虚线，和「SFTP 已验证」的实线下划线区分
            decorations: optimistic
              ? { underline: true, pointerCursor: true }
              : undefined,
            activate(ev) {
              // 仅 Ctrl/⌘+左键打开；普通点击不动作
              if (!(ev && (ev.ctrlKey || ev.metaKey))) return;
              opts.onOpen({ path: c.token, cwd, unverified: optimistic });
            },
          });
        });
        callback(links.length ? links : undefined);
      });
    },
  });
}
