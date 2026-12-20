# -*- coding: utf-8 -*-
"""Web 终端 · OSC7 目录钩子的失效检测与「该不该重注入」判定。

背景：钩子在会话建立时注入，靠 `PROMPT_COMMAND`（bash）/ `precmd_functions`
（zsh）在每次出提示符时吐 OSC 7。`su -` / `sudo -i` / `docker exec … bash`
启动的是**另一个 shell 进程**——login shell 只读 /etc/profile 与
~/.bash_profile，不继承父 shell 的 PROMPT_COMMAND，钩子随旧 shell 一起消失，
前端 cwd 停在上一个目录，终端里的文件名不再变成可点击链接。

本模块只负责「判断该不该重注入」，注入动作由 TerminalConnection 执行。
判据分三层，全部来自字节流与按键流，不额外往 PTY 里塞探测命令：

  1. LineAssembler   把用户按键还原成「提交的命令行」，识别切换 shell 的命令；
  2. OutputProbe     盯输出流维护两个事实——
                       · 是否进了备用屏幕（vim/less/top 都切 ?1049h）；
                       · 提交之后旧钩子有没有再吐 OSC 7（有 = 切换没成功，
                         密码错/命令错，会话仍在原 shell）；
  3. ShellSwitchWatch 按「已提交过输入（密码也算）+ 输出与输入都静默 +
                      非备用屏幕 + 末段不是密码提示 + 用户输入行为空」放行。

保守原则：宁可漏注入（用户回到旧 shell，链接暂时失效，行为与修复前一致），
也绝不往密码提示或交互程序里塞命令——那会污染用户输入，是破坏性的。
同理，注入文本必须是**任何 sh 家族都能解析**的单行（见 service.CWD_HOOK_REINJECT），
目标 shell 是 dash/ash 时也只会静默无效，不会打出语法错误。

Python 3.7 兼容：无 PEP 604 / 3.8+ API。
"""
import re
import shlex
from typing import List, Optional, Tuple

__all__ = [
    "LineAssembler", "OutputProbe", "ShellSwitchWatch",
    "is_shell_switch_command", "looks_like_password_prompt", "strip_ansi",
]


# ── 命令识别 ──────────────────────────────────────────────────────
# 会启动「另一个交互 shell」的命令名（用小写 basename 比较）。
_SHELL_COMMANDS = frozenset((
    "su", "login", "bash", "zsh", "sh", "dash", "ash", "ksh", "mksh",
    "fish", "csh", "tcsh", "docker", "podman", "kubectl", "nsenter",
    "chroot", "ssh", "tmux", "screen", "lxc", "incus",
))
# sh 家族：后面不带脚本参数才算「进交互 shell」（`bash build.sh` 不算）
_SH_FAMILY = frozenset((
    "bash", "zsh", "sh", "dash", "ash", "ksh", "mksh", "fish", "csh", "tcsh",
))
# 容器/命名空间类命令：只有 exec/run/attach 才是换 shell（`docker ps` 不是）
_CONTAINER_CMDS = frozenset(("docker", "podman", "kubectl", "lxc", "incus"))
_CONTAINER_VERBS = frozenset(("exec", "run", "attach", "shell"))
# 前缀包装器：`sudo -u root bash` / `env FOO=1 bash` / `nohup bash`
_WRAPPERS = frozenset((
    "sudo", "doas", "env", "nohup", "command", "exec", "time", "nice",
    "setsid", "eatmydata",
))
# 这些选项自带一个值，跳命令名时要连值一起跳过
_OPT_WITH_VALUE = frozenset((
    "-u", "-g", "-c", "-h", "-p", "-U", "-r", "-t", "-C", "-D", "-R",
    "--user", "--group", "--chdir", "--host", "--prompt", "--close-from",
    "--role", "--type", "--other-user",
))
# `sudo -i` / `sudo -s` / `doas -s`：不带命令名，本身就是一个登录 shell
_LOGIN_SHELL_FLAGS = frozenset(("-i", "--login"))
_SHELL_FLAG = frozenset(("-s", "--shell"))
# `su -c '<cmd>'` / `su --command …`：借身份执行一条命令，会话仍在本 shell
_SU_EXEC_FLAGS = frozenset(("-c", "--command", "--session-command"))
# 命令分隔符（不切引号内的；引号内出现这些字符的切换命令极少见，
# 漏判只会少一次重注入，不会误注入）
_SEGMENT_SPLIT = re.compile(r"[;&|\n]+")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _tokens(segment):
    """片段 → token 列表；引号未闭合等非法输入退化为空白切分。"""
    text = segment.strip()
    if not text:
        return []
    try:
        return shlex.split(text, posix=True)
    except ValueError:
        return text.split()


def _command_of(tokens):
    """跳过 wrapper / 变量赋值 / 选项，返回 (命令名, 其后的 token, 是否 sudo 登录态)。

    第三个返回值解决 `sudo -i`：它后面没有命令名，但确实会起一个登录 shell。
    `sudo -s ls` 这类「起 shell 但只执行一条命令」不算——那时命令名非空。
    """
    i = 0
    n = len(tokens)
    login_shell = False
    while i < n:
        tok = tokens[i]
        if _ASSIGNMENT.match(tok):
            i += 1
            continue
        name = tok.rsplit("/", 1)[-1].lower()
        if name in _WRAPPERS:
            is_sudo = name in ("sudo", "doas")
            i += 1
            # 跳过 wrapper 自身的选项（含带值选项的值）
            while i < n and tokens[i].startswith("-"):
                opt = tokens[i].lower()
                if is_sudo and (opt in _LOGIN_SHELL_FLAGS or opt in _SHELL_FLAG):
                    login_shell = True
                i += 1
                if opt in _OPT_WITH_VALUE and i < n:
                    i += 1
            continue
        return name, tokens[i + 1:], login_shell
    return "", [], login_shell


def is_shell_switch_command(line):
    """这行命令会不会把用户带进另一个交互 shell？"""
    text = (line or "").strip()
    if not text or len(text) > 4096:
        return False
    for segment in _SEGMENT_SPLIT.split(text):
        name, rest, login_shell = _command_of(_tokens(segment))
        if not name:
            if login_shell:  # sudo -i / sudo -s
                return True
            continue
        if name == "su":
            if any(t in _SU_EXEC_FLAGS for t in rest):
                continue
            return True
        if name in _SH_FAMILY:
            # 带非选项参数 = 跑脚本，不是交互 shell
            if any(not t.startswith("-") for t in rest):
                continue
            return True
        if name in _CONTAINER_CMDS:
            if any(t in _CONTAINER_VERBS for t in rest):
                return True
            continue
        if name in _SHELL_COMMANDS:
            return True
    return False


# ── 密码提示识别（注入前最后一道闸）──────────────────────────────
# 末段是「Password:」类提示时绝不能注入：注入的字节会被当成密码提交。
_PASSWORD_RE = re.compile(
    r"(?i)(?:password|passphrase|passcode|passwort|mot de passe"
    r"|パスワード|密码|口令)(?:\s+for\s+\S+)?\s*[:：]\s*$"
)
_ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"      # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    r"|\x1b[@-Z\\-_]"                  # 双字节 ESC 序列
)


def strip_ansi(text):
    """去掉终端转义序列，只留可见字符（只用于末尾文本的启发式判断）。"""
    return _ANSI_RE.sub("", text or "")


def looks_like_password_prompt(text):
    """末段可见文本是否以密码提示结尾。"""
    tail = strip_ansi(text or "")[-200:]
    return bool(_PASSWORD_RE.search(tail))


# ── 按键流 → 命令行 ──────────────────────────────────────────────
class LineAssembler(object):
    """把 PTY 按键流还原成「用户提交的命令行」。

    只需支撑切换命令的识别，不必与 readline 完全一致：
    处理退格/Ctrl+U/Ctrl+C/Ctrl+W 与转义序列（方向键等），其余控制字符丢弃。
    """

    MAX_LINE = 4096

    def __init__(self):
        self._buf = bytearray()
        self._state = 0  # 0=正常 1=ESC 2=CSI/SS3 3=OSC
        # 自上次提交（回车 / Ctrl+C / Ctrl+U 清行）以来是否有过任何会改动
        # readline 当前行的输入。方向键等转义序列不产生可见字符（历史回溯、
        # 光标移动），但会改动行内容，必须一并算作「行非空」。
        self._dirty = False

    def has_pending(self):
        """当前输入行是否可能还有未提交的内容（钩子注入前必须为空）。"""
        return bool(self._buf) or self._dirty

    def feed(self, data):
        """喂入原始按键字节，返回本次提交的完整命令行列表。"""
        out = []  # type: List[str]
        if not data:
            return out
        for byte in bytearray(data):
            if self._state == 3:  # OSC：BEL 或 ST 结束
                if byte in (0x07, 0x1b):
                    self._state = 0
                continue
            if self._state == 2:  # CSI / SS3：0x40~0x7E 结束
                if 0x40 <= byte <= 0x7E:
                    self._state = 0
                continue
            if self._state == 1:  # 刚见 ESC
                if byte == 0x5B or byte == 0x4F:  # '[' / 'O'
                    self._state = 2
                elif byte == 0x5D:  # ']'
                    self._state = 3
                else:
                    self._state = 0
                continue
            if byte == 0x1B:
                self._state = 1
                self._dirty = True
                continue
            if byte in (0x0D, 0x0A):
                if self._buf:
                    out.append(self._buf.decode("utf-8", "replace"))
                else:
                    out.append("")
                del self._buf[:]
                self._dirty = False
                continue
            if byte in (0x7F, 0x08):  # 退格
                if self._buf:
                    del self._buf[-1:]
                self._dirty = True
                continue
            if byte == 0x15:  # Ctrl+U
                del self._buf[:]
                self._dirty = False
                continue
            if byte == 0x03:  # Ctrl+C
                del self._buf[:]
                self._dirty = False
                continue
            if byte == 0x17:  # Ctrl+W：删一个词
                while self._buf and self._buf[-1:] == b" ":
                    del self._buf[-1:]
                while self._buf and self._buf[-1:] != b" ":
                    del self._buf[-1:]
                self._dirty = True
                continue
            if byte < 0x20:  # 其它控制字符不参与命令行文本
                continue
            if len(self._buf) < self.MAX_LINE:
                self._buf.append(byte)
            self._dirty = True
        return out

    def reset(self):
        del self._buf[:]
        self._state = 0
        self._dirty = False


# ── 输出流事实提取 ───────────────────────────────────────────────
# 备用屏幕切换序列（vim/less/top/man 都走 ?1049，老程序走 ?47 / ?1047）
_ALT_RE = re.compile(rb"\x1b\[\?(?:1049|1047|47)([hl])")
_OSC7_MARK = b"\x1b]7;"


class OutputProbe(object):
    """输出流只读探针（reader 线程调用，仅做累加/赋值，天然线程安全）。

    维护三件事：OSC7 累计次数、是否处于备用屏幕、最近 512 字节原始尾部。
    跨块切割用 16 字节 carry 兜住——OSC7 前缀与备用屏幕序列都远短于此。
    """

    CARRY = 16
    TAIL = 512

    def __init__(self):
        self.osc7_count = 0
        self.alt_screen = False
        self._carry = b""
        self._tail = b""
        self._abs = 0          # 已消费的原始字节总数（carry 之外）
        self._counted_end = 0  # 已统计过的 OSC7 序列的绝对终点（防 carry 重复计数）

    def feed(self, data):
        if not data:
            return
        buf = self._carry + data
        base = len(self._carry)
        buf_start = self._abs - base      # buf[0] 对应的绝对偏移
        # OSC7：起点落在 carry 里也算，但绝对位置已被统计过的不再重复计数
        pos = 0
        while True:
            idx = buf.find(_OSC7_MARK, pos)
            if idx < 0:
                break
            abs_pos = buf_start + idx
            if abs_pos >= self._counted_end:
                self.osc7_count += 1
                self._counted_end = abs_pos + len(_OSC7_MARK)
            pos = idx + len(_OSC7_MARK)
        # 备用屏幕：终点越过 carry 边界即算（同一序列不会被计两次，
        # 因为重复应用同一序列的赋值是幂等的）
        for m in _ALT_RE.finditer(buf):
            if m.end() > base:
                self.alt_screen = (m.group(1) == b"h")
        self._abs += len(data)
        self._carry = buf[-self.CARRY:]
        tail = self._tail + data
        self._tail = tail[-self.TAIL:]

    @property
    def visible_tail(self):
        return strip_ansi(self._tail.decode("utf-8", "replace"))


# ── 等待窗判定 ───────────────────────────────────────────────────
# 注入闸门的原因 → 给用户看的一句话（pty_fetch / 钩子重注入共用）
INJECT_BLOCK_TEXT = {
    "alt_screen": "当前处于全屏程序（vim/less/top 等）",
    "output_active": "远端正在输出内容",
    "input_active": "你刚刚输入过内容",
    "password_prompt": "当前正在等待输入密码",
    "input_pending": "命令行上还有未提交的内容",
}


def injection_block_reason(probe, now, last_output, last_input, input_pending,
                           min_silence=0.4):
    """现在能不能往当前交互 shell 注入一行命令？返回原因码或 None。

    钩子重注入走 ShellSwitchWatch（还要判断旧 shell 是否还活着）；
    pty_fetch（点击文件链接时的 shell 兜底读取）只需要这五条通用闸门：
      · 备用屏幕（vim/less/top）：注入文本会被打进用户正在编辑的文档；
      · 输出/输入刚有活动：shell 未必停在提示符上；
      · 末段是密码提示：注入会变成密码输入；
      · 用户输入行非空：注入会搅乱/清掉用户敲了一半的命令。
    """
    if probe is None:
        return None
    if probe.alt_screen:
        return "alt_screen"
    if now - last_output < min_silence:
        return "output_active"
    if now - last_input < min_silence:
        return "input_active"
    if looks_like_password_prompt(probe.visible_tail):
        return "password_prompt"
    if input_pending:
        return "input_pending"
    return None


class ShellSwitchWatch(object):
    """一次「切换命令已提交，等新 shell 就绪」的等待窗。

    时间全部由调用方传入（便于单测注入假时钟）。evaluate() 返回
    (action, reason)：action ∈ {"inject", "wait", "stop"}。

    切换命令本身已算「提交」，不需要额外的 submitted 状态：`su` 的
    `Password:` 提示会在 MIN_SILENCE 内到达并持续命中 password_prompt 闸，
    而无需密码的 `docker exec … bash` 静默够时长即放行。
    """

    # 输出/输入静默多久才算「shell 在等输入」
    MIN_SILENCE = 0.7
    # 提交后多久内看到的 OSC7 不算「旧 shell 还活着」（TCP 到达抖动）
    OSC7_GRACE = 0.5
    # 整个等待窗上限（su 密码输错几次也不该无限等）
    MAX_WAIT = 30.0

    def __init__(self, started, osc7_baseline):
        self.started = started
        self.osc7_baseline = osc7_baseline
        self.injected = False

    def evaluate(self, now, probe, last_output, last_input, input_pending=False):
        if self.injected:
            return "stop", "injected"
        if now - self.started > self.MAX_WAIT:
            return "stop", "timeout"
        # 旧钩子又吐 OSC7 = 还在原来那个 shell 里（密码错 / 命令错 / 被 Ctrl+C）
        if now - self.started > self.OSC7_GRACE \
                and probe.osc7_count > self.osc7_baseline:
            return "stop", "old_shell_alive"
        # 交互程序（vim/less/top）里注入 = 往用户文档里插字符，绝对禁止
        if probe.alt_screen:
            return "wait", "alt_screen"
        if now - last_output < self.MIN_SILENCE:
            return "wait", "output_active"
        if now - last_input < self.MIN_SILENCE:
            return "wait", "input_active"
        if looks_like_password_prompt(probe.visible_tail):
            return "wait", "password_prompt"
        # 用户已经敲了半行命令：注入会把这行搅乱（早前版本用 Ctrl+U 直接清掉
        # 用户输入）→ 等用户提交/清行后，在下一个空提示符处再注入。
        if input_pending:
            return "wait", "input_pending"
        return "inject", "ok"
