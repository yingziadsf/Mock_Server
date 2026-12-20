# -*- coding: utf-8 -*-
"""Web 终端 · shell 通道取文件（方案 C）。

SFTP 打不开的场景（su/sudo 提权后的文件、docker exec 进容器后的文件、
SFTP 子系统本身故障）下，让「当前 shell」替用户读文件——shell 的 euid 与
挂载命名空间就是用户此刻看到的世界，这是唯一能跨这两个边界的路径。

两条子通道（调用方按序尝试）：
  C1 exec 通道：transport.open_session().exec_command，独立 stdin/stdout，
     与用户正在输入的 PTY 完全隔离；身份仍是 SSH 登录用户，只解决
     「SFTP 协议故障」与「部署配置了 NOPASSWD sudo」的场景。
  C2 PTY 注入：向当前交互 shell 注入一行带标记的取文件命令，身份 =
     当前 shell 的 euid、命名空间 = 当前 shell 所在容器——破界的正主。
     路径以原始 token 交给 shell 自己解析（相对路径/~ 都按它当下的 CWD），
     因此完全不依赖前端 OSC7 的 CWD 跟踪。

协议（OSC 私有序列，xterm 不渲染；reader 线程按会话+序号精确剥除）：
  起始  ESC ] __MOCKF ; <sess> ; <seq> ; <size> ; <readable> BEL
  载荷  base64（去换行，≤ 上限）
  结束  ESC ] __MOCKFE ; <sess> ; <seq> BEL

对远程主机的影响（文档 §44 明示）：
  - 零驻留：不装 agent、不改 rc 文件、只读不写（不建临时文件）；
  - 单次开销 = base64/tr/stty 几个瞬时进程；
  - 注入命令行会进远端 shell history（有意保留——远端侧审计痕迹）；
  - stty -echo 用「子 shell + EXIT/INT/TERM trap」包裹：执行期关回显
    （用户敲键不混进 base64），Ctrl+C 中断也必定恢复终端回显状态。

Python 3.7 兼容：无 PEP 604 / 3.8+ API。
"""
import base64
import binascii
import shlex
import uuid

# shell 通道单次取文件上限（原始字节；与 SFTP 可编辑上限一致）
MAX_FETCH_BYTES = 2 * 1024 * 1024
# base64 编码后上限（4 的倍数，略留余量；head -c 截断点落在组边界附近）
BASE64_LIMIT = (MAX_FETCH_BYTES // 3 + 1) * 4
# 捕获缓冲上限：异常输入（标记不闭合）保护，超出即中止并回吐
MAX_REGION_BYTES = BASE64_LIMIT + 64 * 1024

MARK_BEGIN = b"\x1b]__MOCKF;"
MARK_END = b"\x1b]__MOCKFE;"
BEL = b"\x07"


def new_sess():
    """每次取文件一个随机会话标记：远端输出里伪造标记不会命中。"""
    return uuid.uuid4().hex[:8]


def validate_token(token):
    """校验终端里点选的原始路径 token；返回错误文案或 None。"""
    if not token:
        return "路径为空"
    if len(token) > 4096:
        return "路径过长（超过 4096 字符）"
    for ch in token:
        code = ord(ch)
        if code < 32 or code == 127:
            return "路径包含控制字符，无法通过 shell 通道读取"
    return None


def build_fetch_command(token, sess, seq, max_bytes=MAX_FETCH_BYTES):
    """C2 注入命令（单行 POSIX shell）。

    子 shell 隔离 trap/stty 副作用；printf 用 \\033（POSIX，不用 bash 专属 \\e）；
    base64 | head -c | tr -d '\\n' 兼容 GNU/BSD/busybox。
    """
    limit = (max_bytes // 3 + 1) * 4
    path = shlex.quote(token)
    head = ("(save=$(stty -g 2>/dev/null); stty -echo 2>/dev/null; "
            "trap 'stty \"$save\" 2>/dev/null' EXIT INT TERM; ")
    start = ("printf '\\033]__MOCKF;" + sess + ";" + str(seq) + ";%s;%s\\a' "
             "\"$(wc -c < " + path + " 2>/dev/null || echo -1)\" "
             "\"$([ -f " + path + " ] && [ -r " + path + " ] && echo 1 || echo 0)\"; ")
    body = ("base64 < " + path + " 2>/dev/null | head -c " + str(limit) +
            " | tr -d '\\n'; ")
    end = "printf '\\033]__MOCKFE;" + sess + ";" + str(seq) + "\\a')"
    return head + start + body + end


def build_exec_command(token, cwd="", max_bytes=MAX_FETCH_BYTES):
    """C1 exec 通道命令：先 cd 到前端跟踪的 CWD（可能过期，失败即回落 C2），
    再按登录用户身份读取；退出码 9 = 不存在或不可读。"""
    limit = (max_bytes // 3 + 1) * 4
    path = shlex.quote(token)
    parts = []
    if cwd:
        parts.append("cd " + shlex.quote(cwd) + " 2>/dev/null;")
    parts.append("if [ ! -f " + path + " ] || [ ! -r " + path +
                 " ]; then exit 9; fi;")
    parts.append("base64 < " + path + " 2>/dev/null | head -c " + str(limit) +
                 " | tr -d '\\n'")
    return " ".join(parts)


def _tail_prefix_len(data, marker):
    """data 尾部与 marker 前缀的最大匹配长度（跨块标记扣留用）。"""
    max_len = min(len(marker) - 1, len(data))
    for length in range(max_len, 0, -1):
        if data[-length:] == marker[:length]:
            return length
    return 0


def _parse_meta(meta):
    """解析起始标记的元信息 'size;readable'（非法值按未知处理）。"""
    size, readable = -1, 0
    try:
        parts = meta.split(b";")
        size = int(parts[0])
        readable = int(parts[1]) if len(parts) > 1 else 0
    except (ValueError, IndexError):
        pass
    return size, readable


class FetchScanner(object):
    """单次取文件的流内标记扫描器（reader 线程专用；调用方持锁）。

    feed(data) -> (直通字节, result|None)：
      - 起始标记前的普通输出原样直通（只扣留可能跨块的标记前缀尾）；
      - 标记之间的 base64 载荷剥除（不进 WS、不上屏）；
      - 结束标记到达即产出 result；超缓冲上限中止并回吐已吞字节
        （宁可脏一屏，不吞用户输出、不挂住调用方）。
    """

    def __init__(self, sess, seq):
        self.sess = sess
        self.seq = seq
        sess_b = sess.encode("ascii")
        seq_b = str(seq).encode("ascii")
        self.begin = MARK_BEGIN + sess_b + b";" + seq_b + b";"
        self.end = MARK_END + sess_b + b";" + seq_b + BEL
        self.capturing = False
        self.buf = bytearray()
        self.tail = b""
        self.size = -1
        self.readable = 0

    def _result(self, aborted=False):
        return {
            "b64": bytes(self.buf),
            "size": self.size,
            "readable": self.readable,
            "aborted": aborted,
        }

    def feed(self, data):
        out = bytearray()
        rest = self.tail + data if self.tail else data
        self.tail = b""
        if not self.capturing:
            idx = rest.find(self.begin)
            if idx < 0:
                hold = _tail_prefix_len(rest, self.begin)
                if hold:
                    out += rest[:len(rest) - hold]
                    self.tail = rest[len(rest) - hold:]
                else:
                    out += rest
                return bytes(out), None
            out += rest[:idx]
            after = rest[idx + len(self.begin):]
            bel = after.find(BEL)
            if bel < 0:
                # 起始标记跨块：整段扣留（含已收到的 meta），等下一块
                self.tail = rest[idx:]
                return bytes(out), None
            self.size, self.readable = _parse_meta(after[:bel])
            self.buf = bytearray()
            self.capturing = True
            rest = after[bel + 1:]
            if not rest:
                return bytes(out), None
        idx = rest.find(self.end)
        if idx < 0:
            hold = _tail_prefix_len(rest, self.end)
            if hold:
                self.buf += rest[:len(rest) - hold]
                self.tail = rest[len(rest) - hold:]
            else:
                self.buf += rest
            if len(self.buf) > MAX_REGION_BYTES:
                # 标记不闭合（注入落进了交互程序等）：回吐 + 中止
                out += self.buf
                self.buf = bytearray()
                self.capturing = False
                self.tail = b""
                return bytes(out), self._result(aborted=True)
            return bytes(out), None
        self.buf += rest[:idx]
        out += rest[idx + len(self.end):]
        self.capturing = False
        return bytes(out), self._result()


def decode_payload(result, max_bytes=MAX_FETCH_BYTES):
    """base64 载荷 → 原始字节。返回 (data, truncated)。

    head 截断可能切在 4 字节组中间：补 '=' 容错解码；长度不足声明大小
    即标记 truncated（调用方据此提示「文件过大/不完整」）。
    """
    raw = bytes(result.get("b64") or b"")
    compact = b"".join(raw.split())
    pad = (-len(compact)) % 4
    try:
        data = base64.b64decode(compact + b"=" * pad)
    except (binascii.Error, ValueError):
        raise ValueError("远端返回的载荷不是合法 base64")
    truncated = bool(result.get("aborted"))
    size = result.get("size", -1)
    if size is not None and size >= 0 and len(data) < size:
        truncated = True
    if len(data) > max_bytes:
        data = data[:max_bytes]
        truncated = True
    return data, truncated
