# -*- coding: utf-8 -*-
"""Web 终端 · exec 通道只读文件操作（探测 / 元信息 / 行区间 / tail / 搜索 / 下载）。

为什么不用 SFTP：SFTP 子系统并非处处可用（sshd 未开 sftp、容器内 shell、
加固环境只放行 exec），而且它只认 SSH 登录用户。exec 通道复用既有 Transport，
工具链（stat / base64 / head / sed / tail / grep / wc / tr）在任何 POSIX 主机
上都有，身份与权限边界天然等于该 SSH 用户——能 cat 的才能看。

对远程主机的影响：只读。不装 agent、不改 rc 文件、不建临时文件、不动文件
内容与属性；单次开销 = 几个瞬时进程（cd/stat/base64/head/sed/tail/grep/wc/tr）。
路径与查询串一律 shlex.quote；`~` 由脚本自己用 $HOME 展开（不交给 shell 展开，
否则必须放弃引用 → 注入风险）；相对路径用 `cd <cwd> && ...` 拿到 $PWD 再拼
（cwd 失效时相对路径判为不可解析，绝不回落家目录误报「文件存在」）。

协议（stdout 前缀标记，stderr 已合并，标记前允许有噪声行）：
  MOCKSTAT <idx> <exists> <type> <readable> <size> <mtime> <path>
  MOCKINFO <exists> <type> <readable> <size> <mtime> <path>
  MOCKHEAD <base64>               前 N 字节（类型/编码嗅探）
  MOCKWC <total_lines>            总行数（末行无换行符也算一行）
  MOCKLINES <base64>              行区间载荷（sed -n 'a,bp;bq'，读到 b 行即停）
  MOCKTAIL <base64>               末尾 N 行载荷（tail -n）
  MOCKDATA <base64>               整文件载荷（head -c 截到 base64 上限）
  MOCKHITS … MOCKHITSEND <rc>     grep -n 命中区（每行必以「行号:」开头，
                                  不可能与标记行混淆）
  MOCKERR <code>                  no_cwd / not_readable / exec
type ∈ f（普通文件）/ d（目录）/ o（其它）/ -（不存在）。
退出码：0 成功；2 路径无法解析；9 不存在或不可读；其它 = 工具缺失/命令失败。

Python 3.7 兼容：无 PEP 604 / 3.8+ API。
"""
import base64
import binascii
import re
import shlex

MARK_STAT = "MOCKSTAT"
MARK_INFO = "MOCKINFO"
MARK_HEAD = "MOCKHEAD"
MARK_WC = "MOCKWC"
MARK_LINES = "MOCKLINES"
MARK_TAIL = "MOCKTAIL"
MARK_DATA = "MOCKDATA"
MARK_HITS = "MOCKHITS"
MARK_HITS_END = "MOCKHITSEND"
MARK_ERR = "MOCKERR"

EXIT_OK = 0
EXIT_NO_CWD = 2
EXIT_NOT_READABLE = 9

TYPE_FILE = "f"
TYPE_DIR = "d"
TYPE_OTHER = "o"
TYPE_NONE = "-"

_PAYLOAD_MARKS = (("head", MARK_HEAD), ("lines", MARK_LINES),
                  ("tail", MARK_TAIL), ("data", MARK_DATA))

_B64_RE = re.compile(rb"[A-Za-z0-9+/]+={0,2}\Z")


# ── 脚本片段 ─────────────────────────────────────────────────────
def _q(value):
    return shlex.quote(value or "")


def _expand(token):
    """p=<token>；`~` / `~/x` 用 $HOME 展开（引号内，不触发 shell 的波浪展开）。"""
    return ("p=" + _q(token) + "; "
            'case "$p" in "~") p="$HOME";; "~/"*) p="$HOME/${p#~/}";; esac; ')


def _prologue(cwd):
    """cd 到前端跟踪的 CWD 并记下 $PWD；cd 失败则 base 置空。"""
    if not cwd:
        return 'base=""; '
    return 'base=""; cd ' + _q(cwd) + ' 2>/dev/null && base="$PWD"; '


def _absolutize():
    """相对路径按 $base 拼接成绝对路径；base 为空 → p 置空（后续判不存在）。"""
    return ('case "$p" in /*) :;; *) if [ -n "$base" ]; then p="$base/$p"; '
            'else p=""; fi;; esac; ')


def _probe(token, mark, idx=None):
    """探测一个路径：输出存在性 / 类型 / 可读性 / 大小 / mtime / 实际路径。"""
    pre = mark + " " + ("" if idx is None else str(int(idx)) + " ")
    return " ".join([
        _expand(token),
        _absolutize(),
        'if [ -z "$p" ] || [ ! -e "$p" ]; then',
        "printf '" + pre + "0 " + TYPE_NONE + " 0 0 0 %s\\n' \"$p\";",
        "else",
        "if [ -d \"$p\" ]; then t=" + TYPE_DIR + "; elif [ -f \"$p\" ]; then t="
        + TYPE_FILE + "; else t=" + TYPE_OTHER + "; fi;",
        'if [ -r "$p" ]; then rd=1; else rd=0; fi;',
        'm=$(stat -c %s:%Y "$p" 2>/dev/null || stat -f %z:%m "$p" '
        '2>/dev/null || echo 0:0);',
        "printf '" + pre + "1 %s %s %s %s %s\\n' \"$t\" \"$rd\" "
        "\"${m%%:*}\" \"${m##*:}\" \"$p\";",
        "fi;",
    ])


def _readable_file():
    return 'if [ "$t" = ' + TYPE_FILE + ' ] && [ "$rd" = 1 ]; then'


def _head(sniff):
    """前 sniff 字节（base64 单行）——类型/编码嗅探用。"""
    if not sniff or int(sniff) <= 0:
        return ""
    return " ".join([
        _readable_file(),
        "printf '" + MARK_HEAD + " ';",
        "head -c " + str(int(sniff)) + ' "$p" 2>/dev/null | base64 '
        "| tr -d '\\n';",
        "printf '\\n';",
        "fi;",
    ])


def _wc():
    """总行数：wc -l 统计换行，末行无换行符时 +1（与行区间口径一致）。
    不可读时不输出标记（调用方按「总行数未知」处理，不误报 0 行）。"""
    return " ".join([
        _readable_file(),
        "n=$(wc -l < \"$p\" 2>/dev/null | tr -d ' ');",
        "case \"$n\" in ''|*[!0-9]*) n=0;; esac;",
        "if [ -s \"$p\" ] && [ \"$(tail -c 1 \"$p\" 2>/dev/null | wc -l "
        "| tr -d ' ')\" = 0 ]; then n=$((n + 1)); fi;",
        "printf '" + MARK_WC + " %s\\n' \"$n\";",
        "fi;",
    ])


def _payload(mark, producer, max_bytes, encoded=False):
    """把 producer 的输出截到 max_bytes（原始字节）后 base64 成单行标记。

    encoded=True 时 producer 自己已经输出 base64（只需按 base64 字符上限截断
    并去掉换行），避免二次编码。
    """
    if encoded:
        limit = (int(max_bytes) // 3 + 1) * 4
        # 先去换行再截断：head -c 会把换行算进字节数，顺序反了会少截一截
        pipe = " | tr -d '\\n' | head -c " + str(limit) + ";"
    else:
        pipe = (" | head -c " + str(int(max_bytes))
                + " | base64 | tr -d '\\n';")
    return " ".join([
        _readable_file(),
        "printf '" + mark + " ';",
        producer + " 2>/dev/null" + pipe,
        "printf '\\n';",
        "fi;",
    ])


def _lines(start, count, max_bytes):
    a = max(1, int(start))
    b = a + max(1, int(count)) - 1
    return _payload(MARK_LINES,
                    "sed -n '" + str(a) + "," + str(b) + "p;" + str(b)
                    + "q' \"$p\"", max_bytes)


def _tail(lines, max_bytes):
    return _payload(MARK_TAIL, "tail -n " + str(max(1, int(lines))) + ' "$p"',
                    max_bytes)


def _data(max_bytes):
    return _payload(MARK_DATA, 'base64 < "$p"', max_bytes, encoded=True)


def _hits(query, regex, ignore_case, max_hits):
    flags = "-n -a -m %d " % max(1, int(max_hits))
    flags += "-E " if regex else "-F "
    if ignore_case:
        flags += "-i "
    return " ".join([
        _readable_file(),
        "printf '" + MARK_HITS + "\\n';",
        "grep " + flags + "-- " + _q(query) + ' "$p" 2>/dev/null;',
        "rc=$?;",
        "printf '" + MARK_HITS_END + " %s\\n' \"$rc\";",
        "fi;",
    ])


def _join(*parts):
    return " ".join(p for p in parts if p)


# ── 命令生成 ─────────────────────────────────────────────────────
def build_stat_command(tokens, cwd=""):
    """批量探测（hover 链接验证）：一条命令逐路径输出一行 MOCKSTAT。

    tokens 为终端里点选的原始 token（调用方已过 validate_token）；返回的
    命令一次往返解决整批，idx 与 tokens 下标一一对应。
    """
    parts = [_prologue(cwd)]
    for idx, token in enumerate(tokens or []):
        parts.append(_probe(token, MARK_STAT, idx))
    return _join(*parts)


def build_info_command(token, cwd="", sniff=0, with_wc=False):
    """单路径元信息（存在性/类型/大小/mtime/实际路径）+ 可选 head + 可选总行数。"""
    return _join(_prologue(cwd), _probe(token, MARK_INFO),
                 _head(sniff), _wc() if with_wc else "")


def build_lines_command(token, cwd="", start=1, count=200, max_bytes=4194304,
                        sniff=0, with_wc=True):
    """行区间 [start, start+count-1]（行号从 1 开始）：sed 取区间后 base64。"""
    return _join(_prologue(cwd), _probe(token, MARK_INFO), _head(sniff),
                 _lines(start, count, max_bytes), _wc() if with_wc else "")


def build_tail_command(token, cwd="", lines=500, max_bytes=2097152, sniff=0,
                       with_wc=True):
    """末尾 N 行（tail -n）+ 总行数。"""
    return _join(_prologue(cwd), _probe(token, MARK_INFO), _head(sniff),
                 _tail(lines, max_bytes), _wc() if with_wc else "")


def build_read_command(token, cwd="", max_bytes=2097152):
    """整文件内容（base64 单行，head -c 截到 base64 上限）。"""
    return _join(_prologue(cwd), _probe(token, MARK_INFO), _data(max_bytes))


def build_search_command(token, cwd="", query="", regex=False,
                         ignore_case=False, max_hits=201, sniff=0):
    """grep -n 搜索：命中区夹在 MOCKHITS / MOCKHITSEND <rc> 之间。

    无命中时 grep 退出码为 1（不是失败），由结束标记带回，调用方据此区分
    「没有匹配」与「命令没跑起来」。
    """
    return _join(_prologue(cwd), _probe(token, MARK_INFO), _head(sniff),
                 _hits(query, regex, ignore_case, max_hits))


def build_download_command(token, cwd=""):
    """整文件 base64 流（不截断，调用方边收边解）。"""
    return _join(_prologue(cwd), _expand(token), _absolutize(),
                 'if [ -z "$p" ] || [ ! -f "$p" ] || [ ! -r "$p" ]; then '
                 "printf '" + MARK_ERR + " not_readable\\n'; exit "
                 + str(EXIT_NOT_READABLE) + "; fi;",
                 'base64 < "$p"')


# ── 输出解析 ─────────────────────────────────────────────────────
def decode_b64(raw):
    """base64 文本（可含换行/空白）→ 原始字节；非法载荷抛 ValueError。

    空白先剥掉再严格校验字母表：b64decode 默认会把非法字符静默丢掉，
    那会把「远端没装 base64 / 输出被污染」伪装成空载荷。
    """
    compact = b"".join((raw or b"").split())
    if not compact:
        return b""
    if not _B64_RE.match(compact):
        raise ValueError("远端返回的载荷不是合法 base64")
    pad = (-len(compact)) % 4
    try:
        return base64.b64decode(compact + b"=" * pad)
    except (binascii.Error, ValueError):
        raise ValueError("远端返回的载荷不是合法 base64")


def _num(text, default=0):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return default


def _iter_lines(out):
    """逐行产出 (文本, 原始字节)；文本按 utf-8 宽容解码（路径含中文），
    原始字节留给 grep 命中区（二进制安全）。"""
    for raw in (out or b"").split(b"\n"):
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        yield raw.decode("utf-8", "replace"), raw


def _fields(text, mark, count):
    """标记后的 count 个字段（末字段保留剩余全部内容，可含空格）。"""
    rest = text[len(mark):]
    if rest.startswith(" "):
        rest = rest[1:]
    parts = rest.split(" ", count - 1)
    while len(parts) < count:
        parts.append("")
    return parts


def _info_from(text, mark, offset=0):
    """MOCKINFO / MOCKSTAT 行 → dict（offset=1 时首字段是 idx）。"""
    f = _fields(text, mark, 6 + offset)
    return {
        "idx": _num(f[0], -1) if offset else None,
        "exists": f[offset] == "1",
        "type": (f[offset + 1] or TYPE_NONE),
        "readable": f[offset + 2] == "1",
        "size": _num(f[offset + 3]),
        "mtime": _num(f[offset + 4]),
        "path": f[offset + 5],
    }


def _blank():
    return {
        "ok": False, "code": "exec", "detail": "",
        "exists": False, "type": TYPE_NONE, "readable": False,
        "size": 0, "mtime": 0, "path": "",
        "head": None, "total_lines": None,
        "lines": None, "tail": None, "data": None,
        "hits": None, "hits_rc": None, "hits_truncated": False,
    }


def parse_fs_output(out):
    """解析单路径命令输出。

    成功：{"ok": True, "exists", "type", "readable", "size", "mtime", "path",
          "head"/"lines"/"tail"/"data"（未请求为 None）, "total_lines",
          "hits"（原始字节）, "hits_rc", "hits_truncated"}
    失败：{"ok": False, "code": ..., "detail": ...}（没有任何 MOCKINFO 标记
          = 命令没跑起来；调用方必须报错，不能当「文件不存在」处理）
    """
    res = _blank()
    hits_lines = []
    hits_open = False
    hits_closed = False
    info_seen = False
    try:
        for text, raw in _iter_lines(out):
            if hits_open and not hits_closed:
                if text.startswith(MARK_HITS_END):
                    hits_closed = True
                    res["hits_rc"] = _num(text[len(MARK_HITS_END):], -1)
                elif raw:
                    # grep -n 每行必以「行号:」开头，空行只可能是输出末尾的换行
                    hits_lines.append(raw)
                continue
            if text.startswith(MARK_ERR):
                code = text[len(MARK_ERR):].strip() or "exec"
                res["code"] = code
                res["detail"] = code
                return res
            if text.startswith(MARK_INFO):
                res.update(_info_from(text, MARK_INFO))
                info_seen = True
                continue
            if text.startswith(MARK_HITS):
                hits_open = True
                continue
            if text.startswith(MARK_WC):
                total = _num(text[len(MARK_WC):], -1)
                res["total_lines"] = total if total >= 0 else None
                continue
            for key, mark in _PAYLOAD_MARKS:
                if text.startswith(mark):
                    res[key] = decode_b64(raw[len(mark):])
                    break
    except ValueError as e:
        res["code"] = "payload"
        res["detail"] = str(e)
        return res
    if hits_open:
        res["hits"] = b"\n".join(hits_lines)
        res["hits_truncated"] = not hits_closed
    if not info_seen:
        res["detail"] = "远端未返回 MOCKINFO 标记（命令未执行或工具缺失）"
        return res
    res["ok"] = True
    return res


def parse_stat_output(out, indices=None):
    """解析批量探测输出 → {"ok": True, "items": {idx: {...}}}。

    indices 为本次请求实际探测的下标；任何一项缺标记都判失败（ok=False），
    调用方据此抛 502——绝不把「通道/命令失败」当成「文件不存在」。
    """
    items = {}
    err = None
    for text, _raw in _iter_lines(out):
        if text.startswith(MARK_ERR):
            err = text[len(MARK_ERR):].strip() or "exec"
            break
        if text.startswith(MARK_STAT):
            info = _info_from(text, MARK_STAT, offset=1)
            if info["idx"] >= 0:
                items[info["idx"]] = info
    if err:
        return {"ok": False, "code": err, "detail": err, "items": items}
    if not items:
        return {"ok": False, "code": "exec",
                "detail": "远端未返回 MOCKSTAT 标记（命令未执行或工具缺失）",
                "items": items}
    if indices is not None:
        missing = [i for i in indices if i not in items]
        if missing:
            return {"ok": False, "code": "exec",
                    "detail": "探测标记缺失（%d 项）" % len(missing),
                    "items": items}
    return {"ok": True, "code": "", "detail": "", "items": items}
