/* ══════════════════════════════════════════════════════════════════
   Web 终端 · WebSocket 连接封装（与 backend/api/terminal.py 协议对齐）

   帧约定：文本帧 = JSON 控制消息；二进制帧 = 原始终端 I/O（UTF-8）。
   token 走 sealWsToken 信封加密（与 HTTP X-Enc-Token 同款），不出明文。

   生命周期：connect → (hostkey 确认) → ready → 双向泵 → exit/error。
   输出在 attach(term) 之前先缓冲（store 先建连接、组件后挂载的时序），
   缓冲封顶 2000 块，超出丢最旧——终端输出可丢历史不可撑爆内存。
   ══════════════════════════════════════════════════════════════════ */
import { sealWsToken } from '@/utils/transport-crypto';
import { getToken } from '@/utils/session';

const WS_PATH = '/mock/mock_server/api/terminal/ws';
const PING_INTERVAL_MS = 30000;
const OUTPUT_BUFFER_MAX = 2000;

/* 会话字符集下拉选项（与后端 SUPPORTED_ENCODINGS 对齐）。
   浏览器侧恒 UTF-8，转码在服务端完成；这里只是声明远端字节流的编码。 */
export const TERMINAL_ENCODINGS = [
  { value: 'utf-8', label: 'UTF-8' },
  { value: 'gbk', label: 'GBK' },
  { value: 'gb18030', label: 'GB18030' },
  { value: 'big5', label: 'Big5' },
  { value: 'shift_jis', label: 'Shift_JIS' },
  { value: 'euc-jp', label: 'EUC-JP' },
  { value: 'euc-kr', label: 'EUC-KR' },
  { value: 'iso-8859-1', label: 'ISO-8859-1' },
];
const ENCODING_VALUES = new Set(TERMINAL_ENCODINGS.map((e) => e.value));

export function normalizeEncoding(value) {
  const v = String(value || '').trim().toLowerCase();
  if (v === 'gb2312') return 'gb18030';
  return ENCODING_VALUES.has(v) ? v : 'utf-8';
}

function wsUrl() {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}${WS_PATH}`;
}

/* ── OSC7 钩子回显过滤器（54 批按 PTY 实证形态重写）────────────────
   会话建立时服务端向 shell 注入一行 OSC7 钩子命令（CWD 跟踪用），shell 会把
   这行「键入内容」显示出来（内核回显 / readline / zsh ZLE 各不相同）。服务端
   把钩子原文随 ready 帧（cwd_hook 字段）下发，这里在输出写入 xterm 之前剥除
   这份显示——用户完全看不到注入痕迹。

   回显形态已用真机 PTY 实证（docker bash/zsh/dash + pty.fork，
   tests/probe_pty_echo*.py 可复现）：
   - bash 提示符就绪后注入：1 份**连续**回显（readline 显示）；
   - bash rc 加载期注入：**双份**——内核回显 + readline 重绘（首提示符后），
     每份连续，中间隔着提示符/输出（旧版过滤器命中首份即停用 → 第二份上屏，
     这就是「打开会话看到钩子原文」的真因）；
   - zsh ZLE：1 份**碎片化**回显——换行点插 `\r\x1b[K`、边界字符重复
     （如 `H\rH`、`"\r"`）、首部 `X\x08`（首字符+BS）；渲染后屏幕上是干净
     的钩子文本，但字节流非连续（连续匹配必失效）；
   - 每份回显自身是原子突发（MOTD 不会插进单份中间），但可被 TCP 切成任意块。

   策略：锚点（连续 __mock_osc7，三种形态下均连续）定位区域起点
   （`X\x08` 前缀向左扩 2 字节）→ SWALLOW 整段吞除、按**子序列**推进钩子
   位置（碎片工件/重复字符全吞，渲染残留零泄漏）→ 本体匹配完成后清掉旧提示符行
   （`\r\x1b[K`）→ 行尾吞可选 bracketed-paste 恢复序列 + ≤3 CR/LF →
   回到搜索剥下一份（多副本上限 4）→ 8s 兜底冲洗放弃。
   非匹配内容零延迟直通（SEARCH 只扣留「锚点前缀尾」——普通输出不会命中）。
   勿回退「连续匹配+命中即停」：bash 双份与 zsh 碎片都会漏。

   opts.maxCopies：最多剥几份回显（钩子注入可能双份 = 4；shell 取文件命令
   在提示符就绪后注入只回显一份，传 2 即可）；opts.deadlineMs 同理。
   opts.clearLine：回显吞完是否补 `\r\x1b[K` 擦掉注入前的旧提示符行。
   会话开头与 shell 取文件都是「行首注入」（先 Ctrl+U 清行），需要擦；
   钩子重注入同样要擦（第六十四批实测）：注入点虽在提示符之后，但剥掉回显后
   旧提示符仍占着那一行，shell 随后提交回车、执行钩子、在**下一行**打印新
   提示符 → 屏幕上两个提示符。擦掉旧行让新提示符就地重绘，只剩一个。 */
function createHookEchoFilter(hookText, opts) {
  const hook = new TextEncoder().encode(String(hookText || ''));
  if (!hookText || hook.length < 4) return null;
  const ANCHOR_LEN = Math.min(11, hook.length);
  const ART_BS = 0x08;
  const MAX_REGION = 4096;   // 单份回显累计上限（假阳性中止冲洗用）
  const MAX_COPIES = (opts && opts.maxCopies) || 4;      // 多副本剥除上限
  const CLEAR_ON_DONE = !(opts && opts.clearLine === false);
  const deadline = Date.now() + ((opts && opts.deadlineMs) || 8000);
  const EMPTY = new Uint8Array(0);
  const CLEAR_LINE = new Uint8Array([13, 27, 91, 75]); // \r\x1b[K：擦掉注入前的旧提示符
  // 回显行尾可能夹带的终端模式恢复序列；只在钩子回显之后吞，真实输出原样直通。
  const EOL_SEQUENCES = [
    [27, 91, 63, 49, 108],       // \x1b[?1l：zsh 关闭应用光标
    [27, 62],                     // \x1b>：恢复数字键盘模式
    [27, 91, 63, 50, 48, 48, 52, 108], // \x1b[?2004l：关闭 bracketed paste
  ];

  // 起点模式：A=锚点（连续）；B=hook[0]+BS+锚点（zsh ZLE 首部工件）
  const patternA = hook.subarray(0, ANCHOR_LEN);
  const patternB = new Uint8Array(2 + ANCHOR_LEN);
  patternB[0] = hook[0];
  patternB[1] = ART_BS;
  patternB.set(patternA, 2);

  let mode = 0;          // 0=SEARCH 1=SWALLOW 2=EOL
  let i = 0;             // SWALLOW：钩子子序列已推进位置
  let region = [];       // SWALLOW：区域分片（完成即弃 / 中止冲洗）
  let regionLen = 0;
  let copies = 0;
  let eolLeft = 3;
  let eolCandidates = []; // EOL：跨块匹配模式恢复序列的候选
  let eolEscPending = []; // EOL：假阳性时原样回吐已吞的序列前缀
  let pending = EMPTY;   // SEARCH：疑似区域起点前缀的扣留尾
  let disabled = false;

  const concat = (parts) => {
    let n = 0;
    for (let k = 0; k < parts.length; k += 1) n += parts[k].length;
    const out = new Uint8Array(n);
    let o = 0;
    for (let k = 0; k < parts.length; k += 1) {
      out.set(parts[k], o);
      o += parts[k].length;
    }
    return out;
  };
  // b 尾部 L 字节是否等于 pat 前 L 字节
  const tailMatches = (b, pat, L) => {
    for (let j = 0; j < L; j += 1) {
      if (b[b.length - L + j] !== pat[j]) return false;
    }
    return true;
  };
  // SEARCH 扣留长度：b 尾部与模式 A/B 前缀的最大匹配长度（+0 即可，含 X\x08）
  const tailHoldLen = (b) => {
    let best = 0;
    const maxA = Math.min(patternA.length, b.length);
    for (let L = maxA; L >= 1; L -= 1) {
      if (tailMatches(b, patternA, L)) { best = L; break; }
    }
    const maxB = Math.min(patternB.length, b.length);
    for (let L = maxB; L >= 2; L -= 1) {
      if (L > best && tailMatches(b, patternB, L)) { best = L; break; }
    }
    return best;
  };
  // 完整锚点在 b 中的起点；无则 -1
  const findAnchor = (b) => {
    for (let s = 0; s + ANCHOR_LEN <= b.length; s += 1) {
      if (b[s] !== hook[0]) continue;
      if (tailMatches(b.subarray(s, s + ANCHOR_LEN), patternA, ANCHOR_LEN)) return s;
    }
    return -1;
  };

  const feed = function feed(bytes) {
    if (disabled) return bytes;
    if (Date.now() > deadline) {
      // 超时兜底：冲洗扣留/半程区域后放弃（后续输出原样直通）
      disabled = true;
      const parts = [];
      if (pending.length) parts.push(pending);
      for (let k = 0; k < region.length; k += 1) parts.push(region[k]);
      if (eolEscPending.length) parts.push(new Uint8Array(eolEscPending));
      parts.push(bytes);
      pending = EMPTY;
      region = [];
      regionLen = 0;
      eolEscPending = [];
      eolCandidates = [];
      return concat(parts);
    }
    const data = pending.length ? concat([pending, bytes]) : bytes;
    pending = EMPTY;
    const outs = [];
    let pos = 0;

    while (pos < data.length) {
      if (mode === 0) {
        // SEARCH：找锚点；未命中直通（只扣留起点前缀尾）
        const rest = data.subarray(pos);
        const p = findAnchor(rest);
        if (p < 0) {
          const hold = tailHoldLen(rest);
          const cut = rest.length - hold;
          if (cut > 0) outs.push(rest.subarray(0, cut));
          if (hold > 0) pending = new Uint8Array(rest.subarray(cut));
          pos = data.length;
          break;
        }
        // 命中：区域起点（X\x08 前缀向左扩 2 字节，整段含工件吞除）
        let rs = p;
        if (p >= 2 && rest[p - 2] === hook[0] && rest[p - 1] === ART_BS) rs = p - 2;
        if (rs > 0) outs.push(rest.subarray(0, rs));
        pos += rs;
        mode = 1;
        i = 0;
        region = [];
        regionLen = 0;
        continue;
      }
      if (mode === 1) {
        // SWALLOW：整段吞除，钩子按子序列推进（碎片/重复工件不打断）
        while (pos < data.length) {
          region.push(data.subarray(pos, pos + 1));
          regionLen += 1;
          if (data[pos] === hook[i]) i += 1;
          pos += 1;
          if (i >= hook.length) break;
        }
        if (i < hook.length) {
          if (regionLen > MAX_REGION) {
            // 锚点假阳性中止：冲洗已吞字节（正常回显 <1KB，走不到这里）
            outs.push(concat(region));
            region = [];
            regionLen = 0;
            i = 0;
            mode = 0;
          }
          break; // 本段耗尽，等下一块续吞
        }
        // 本体匹配完成：整份回显（含碎片工件）弃掉；旧提示符行也要清掉，
        // 否则 bash 重绘缺少 \r 时两条提示符会拼在同一行，zsh 则会留下空提示符行。
        if (CLEAR_ON_DONE) outs.push(CLEAR_LINE);
        region = [];
        regionLen = 0;
        i = 0;
        copies += 1;
        if (copies >= MAX_COPIES) {
          disabled = true;
          if (pos < data.length) outs.push(data.subarray(pos));
          break;
        }
        mode = 2;
        eolLeft = 3;
        eolCandidates = EOL_SEQUENCES.slice();
        eolEscPending = [];
        continue;
      }
      // EOL：zsh 在回显行尾先输出光标/键盘/bracketed-paste 恢复序列，再输出
      // \r\r\n；bash 直接输出 \r\n。恢复序列与行尾一起吞掉，后续提示符重绘
      // 落在清空行。序列按字节跨块匹配；假阳性前缀原样回吐，绝不误吞真实输出。
      if (!eolCandidates.length) eolCandidates = EOL_SEQUENCES.slice();
      const nextCandidates = eolCandidates.filter((seq) => seq[eolEscPending.length] === data[pos]);
      if (nextCandidates.length) {
        eolCandidates = nextCandidates;
        eolEscPending.push(data[pos]);
        pos += 1;
        if (eolEscPending.length === eolCandidates[0].length) {
          eolCandidates = [];
          eolEscPending = [];
        }
        continue;
      }
      if (eolEscPending.length) {
        outs.push(new Uint8Array(eolEscPending));
        eolEscPending = [];
      }
      eolCandidates = [];
      const b = data[pos];
      if (eolLeft > 0 && (b === 13 || b === 10)) {
        pos += 1;
        eolLeft -= 1;
        if (eolLeft === 0) {
          mode = 0;
          eolCandidates = [];
          eolEscPending = [];
        }
        continue;
      }
      mode = 0;
      eolCandidates = [];
      eolEscPending = [];
      continue;
    }
    return outs.length ? concat(outs) : EMPTY;
  };
  feed.isDone = () => disabled;
  return feed;
}

export class TerminalConnection {
  /**
   * @param {object} opts
   * @param {number} opts.sessionId  保存的会话 id
   * @param {number} opts.cols/rows  初始窗口尺寸
   * @param {number} opts.keepAliveInterval  SSH 心跳间隔秒（0=关）
   * @param {function} opts.onStatus (status, detail) 状态机回调
   * @param {function} opts.onHostKey(msg)  首连指纹确认请求
   * @param {function} opts.onReady(msg)
   * @param {function} opts.onExit(msg)   服务端 exit 帧 / 意外断开
   * @param {function} opts.onError(msg)  服务端 error 帧
   * @param {function} opts.onLatency(ms)
   */
  constructor(opts) {
    this.sessionId = opts.sessionId;
    this.cols = opts.cols || 80;
    this.rows = opts.rows || 24;
    this.encoding = normalizeEncoding(opts.encoding);
    this.keepAliveInterval = Number(opts.keepAliveInterval) || 0;
    this.onStatus = opts.onStatus || (() => {});
    this.onHostKey = opts.onHostKey || (() => {});
    this.onReady = opts.onReady || (() => {});
    this.onExit = opts.onExit || (() => {});
    this.onError = opts.onError || (() => {});
    this.onLatency = opts.onLatency || (() => {});
    this.onEncoding = opts.onEncoding || (() => {});
    this.status = 'connecting';
    this.ws = null;
    this._sink = null;
    this._buffer = [];
    this._hookFilter = null;
    // 按需武装的注入回显过滤器（shell 取文件 / OSC7 钩子重注入）：
    // 可能同时存在多个（取文件途中又发生一次 shell 切换），做成队列逐段消费。
    this._echoFilters = [];
    this._pingTimer = null;
    this._intentionalClose = false;
    this._encoder = new TextEncoder();
  }

  /** 输出过滤器链：钩子回显（会话开头） + 按需武装的注入回显 */
  _filterOutput(bytes) {
    if (this._hookFilter) bytes = this._hookFilter(bytes);
    if (this._echoFilters.length) {
      const keep = [];
      for (let i = 0; i < this._echoFilters.length; i += 1) {
        const f = this._echoFilters[i];
        bytes = f(bytes);
        if (!(f.isDone && f.isDone())) keep.push(f);
      }
      this._echoFilters = keep;
    }
    return bytes;
  }

  /** 武装一份注入回显过滤器（钩子原文为空时不动——非 bash 语法没有回显可剥） */
  _armEchoFilter(text, opts) {
    const filter = createHookEchoFilter(text, opts);
    if (filter) this._echoFilters.push(filter);
  }

  /** xterm 挂载后接入输出；之前的输出先缓冲（冲洗时过钩子回显过滤器） */
  attach(sink) {
    this._sink = sink;
    const buffered = this._buffer;
    this._buffer = [];
    buffered.forEach((chunk) => {
      const out = this._filterOutput(chunk);
      if (out.length) sink(out);
    });
  }

  _emitOutput(bytes) {
    if (this._sink) {
      const out = this._filterOutput(bytes);
      if (out.length) this._sink(out);
    } else {
      this._buffer.push(bytes);
      if (this._buffer.length > OUTPUT_BUFFER_MAX) this._buffer.shift();
    }
  }

  _setStatus(status, detail) {
    this.status = status;
    this.onStatus(status, detail);
  }

  async connect() {
    this._intentionalClose = false;
    this._setStatus('connecting');
    let sealed;
    try {
      sealed = await sealWsToken(getToken());
    } catch (e) {
      this._setStatus('error', '传输加密公钥获取失败，请刷新页面重试');
      this.onError({ code: 'crypto', detail: '传输加密公钥获取失败' });
      return;
    }
    let ws;
    try {
      ws = new WebSocket(wsUrl());
    } catch (e) {
      this._setStatus('error', '无法创建 WebSocket 连接');
      return;
    }
    this.ws = ws;
    ws.binaryType = 'arraybuffer';

    ws.onopen = () => {
      ws.send(JSON.stringify({
        type: 'auth', ...sealed,
        session_id: this.sessionId, cols: this.cols, rows: this.rows,
        encoding: this.encoding,
        keepalive: this.keepAliveInterval,
      }));
    };
    ws.onmessage = (ev) => {
      if (typeof ev.data !== 'string') {
        this._emitOutput(new Uint8Array(ev.data));
        return;
      }
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      switch (msg.type) {
        case 'hostkey':
          this._setStatus('hostkey');
          this.onHostKey(msg);
          break;
        case 'ready':
          this.cols = msg.cols || this.cols;
          this.rows = msg.rows || this.rows;
          if (msg.encoding) {
            this.encoding = normalizeEncoding(msg.encoding);
            this.onEncoding(this.encoding);
          }
          // OSC7 钩子回显过滤器（服务端随 ready 帧下发钩子原文）
          this._hookFilter = createHookEchoFilter(msg.cwd_hook || '');
          this._setStatus('connected');
          this.onReady(msg);
          this._startPing();
          break;
        case 'encoding':
          // 服务端确认生效的字符集（非法值会被回退 UTF-8）
          this.encoding = normalizeEncoding(msg.encoding);
          this.onEncoding(this.encoding);
          break;
        case 'keepalive':
          // 服务端确认生效的心跳间隔（非法值会被钳制 / 归零）
          this.keepAliveInterval = Number(msg.interval) || 0;
          break;
        case 'pong':
          if (msg.t) this.onLatency(Date.now() - msg.t);
          break;
        case 'shell_fetch':
          // shell 通道取文件：服务端即将把注入命令写入 PTY，命令行的回显
          // 与钩子同源形态（bash 连续 / zsh ZLE 碎片），复用同一状态机剥除。
          this._armEchoFilter(msg.cmd || '', {
            maxCopies: 2, deadlineMs: 10000,
          });
          break;
        case 'cwd_hook':
          // OSC7 钩子重注入（su / sudo -i / docker exec 之后）：新 shell 不继承
          // PROMPT_COMMAND，服务端检测到切换并补注入一行钩子。回显形态与首屏
          // 完全一致，逐份剥除。
          //
          // clearLine 必须为 true：注入点在新 shell 的**第一个提示符之后**，
          // 剥掉回显后旧提示符仍占着那一行，服务端随后提交回车、执行钩子，
          // shell 会在下一行打印新提示符 → 屏幕上是两行一模一样的提示符
          // （「sudo -i 后提示符出现两遍」）。回显吞完补 `\r\x1b[K` 擦掉
          // 旧提示符行，新提示符就地重绘，视觉上只剩一个。
          // 真机字节流（docker sshd + bash 5，免密码 sudo -i）已验证：
          // 不擦 → 一行内两个提示符；擦 → 一个。
          this._armEchoFilter(msg.cmd || '', {
            maxCopies: 2, deadlineMs: 12000, clearLine: true,
          });
          break;
        case 'exit':
          this._setStatus('disconnected', msg.detail);
          this.onExit(msg);
          this._stopPing();
          break;
        case 'error':
          this._setStatus('error', msg.detail);
          this.onError(msg);
          this._stopPing();
          break;
        default:
          break;
      }
    };
    ws.onclose = () => {
      this._stopPing();
      if (this._intentionalClose) return;
      if (this.status === 'connected' || this.status === 'connecting' || this.status === 'hostkey') {
        this._setStatus('disconnected', '连接已断开');
        this.onExit({ code: 'closed', detail: '连接已断开' });
      }
    };
    ws.onerror = () => { /* onclose 紧随其后，统一在 onclose 收尾 */ };
  }

  _startPing() {
    this._stopPing();
    this._pingTimer = setInterval(() => {
      if (this.status === 'connected' && this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: 'ping', t: Date.now() }));
      }
    }, PING_INTERVAL_MS);
  }

  _stopPing() {
    if (this._pingTimer) { clearInterval(this._pingTimer); this._pingTimer = null; }
  }

  confirmHostKey(trust) {
    this._sendJson({ type: 'hostkey_confirm', trust: !!trust });
  }

  sendInput(str) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN && str) {
      this.ws.send(this._encoder.encode(str));
    }
  }

  resize(cols, rows) {
    this.cols = cols;
    this.rows = rows;
    this._sendJson({ type: 'resize', cols, rows });
  }

  /** 会话中途切换字符集；服务端回 encoding ack 帧后生效 */
  setEncoding(encoding) {
    this.encoding = normalizeEncoding(encoding);
    this._sendJson({ type: 'encoding', encoding: this.encoding });
  }

  /** 会话中途调整 SSH 心跳间隔（秒，0=关）；服务端回 keepalive ack 帧 */
  setKeepalive(interval) {
    this.keepAliveInterval = Number(interval) || 0;
    this._sendJson({ type: 'keepalive', interval: this.keepAliveInterval });
  }

  /** 活动心跳续期后同步新 token（旧 token 会先于新 token 过期） */
  async refreshToken() {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    try {
      const sealed = await sealWsToken(getToken());
      this._sendJson({ type: 'auth_refresh', ...sealed });
    } catch { /* 下次心跳再试 */ }
  }

  _sendJson(obj) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(obj));
    }
  }

  close() {
    this._intentionalClose = true;
    this._stopPing();
    this._sink = null;
    this._buffer = [];
    this._echoFilters = [];
    if (this.ws) {
      try { this.ws.close(); } catch { /* 已关 */ }
      this.ws = null;
    }
    this.status = 'closed';
  }
}