"""Web 终端 SSH 代理服务（paramiko）。

架构：浏览器 xterm.js ⇄ WebSocket ⇄ 本服务 ⇄ paramiko Transport ⇄ 远程 sshd。
后端即 SSH 代理（类似 Jumpserver / webssh），与脚本沙箱完全独立——
终端是真实 shell 通道，安全边界由 terminal:use 权限码 + 会话限额 + 审计承担。

每会话资源模型（py37 兼容，无 asyncio.to_thread）：
  - reader 线程：chan.recv 阻塞读 → run_coroutine_threadsafe 入 asyncio 队列
    （队列有界，满时 reader 阻塞 = 天然背压，SSH 窗口随之收紧）；
  - writer 线程：有界 queue.Queue 取输入 → chan.sendall（同样背压）；
  - pump 协程：asyncio 队列 → ws.send_bytes；
  - watchdog 协程：15s 一轮，检查空闲超时 / token 有效期 / 通道存活。

主机密钥：TOFU + data/terminal_known_hosts 持久化。首连把 SHA256 指纹
推给前端确认；指纹与已记录不符 → 拒绝连接（防中间人）。

Python 3.7 兼容：Optional/Dict 显式 import，无 PEP 604 / 3.8+ API。
"""
import asyncio
import base64
import codecs
import hashlib
import io
import json
import logging
import queue as _queue
import socket
import threading
import time
import uuid
from typing import Dict, Optional

try:
    import paramiko
    PARAMIKO_AVAILABLE = True
except ImportError:  # 依赖未安装时服务仍可启动，终端通道给出友好错误
    paramiko = None
    PARAMIKO_AVAILABLE = False

from core import config
from core.auth import decode_token
from core.database import SessionLocal
from core.secret_box import decrypt_secret
from models import TerminalAudit
from services import time_client
from services import terminal_cwd_hook as cwd_hook
from services import terminal_shell_fetch as shell_fetch
from services.settings_store import load_settings

logger = logging.getLogger("terminal")

# ── CWD 跟踪钩子（OSC 7）─────────────────────────────────────────
# 会话建立时（此刻是全新 shell，注入安全）向 SSH 通道注入一行 POSIX shell
# 代码：给 bash 的 PROMPT_COMMAND / zsh 的 precmd_functions 挂上 __mock_osc7，
# 每次出提示符时输出 OSC 7 序列（ESC]7;file://host/路径 BEL）。序列不是可见
# 文本（xterm.js 侧 registerOscHandler 消费），屏幕上只留下这一行命令本身。
# 前端凭它实时跟踪「当前目录」——Ctrl+点击终端里的文件名时，相对路径按
# 该目录解析；fish/csh/dash 等冷门 shell 不识别此语法（最多一行报错，不
# 影响使用），此时回退家目录 / 提示用户使用绝对路径。
#
# 注意：绝不能用「2>/dev/null { …; }」把重定向放在花括号组之前——bash 的
# { 是保留字，只有紧跟在命令起始位置才生效，前面挂重定向后 { 被当成普通
# 命令名，组内函数定义的 ( 就成了语法错误（真机 bash 5 实测：
# syntax error near unexpected token `('），整条钩子失败 → OSC7 拿不到
# cwd → 文件 hover 链接全部失效。直接裸串联三条语句（bash -n + 执行 +
# bash -i 交互出提示符均已验证），重定向抑制本就救不了解析期报错。
#
# 同理，往 PROMPT_COMMAND 里追加自身时**必须用换行（$'\n'）拼接、不能用
# 「;」**：远端自己的 PROMPT_COMMAND 常以分号结尾（如目录跟踪配置
# 「export OLD_PWD=$PWD;」），「;」拼接会产出「…$PWD;;」——双分号是 case
# 专属语法，命令位置非法，bash 每次出提示符执行 PROMPT_COMMAND 都报
# syntax error near unexpected token `;;'（真机实测）。换行分隔对任意
# 原值（空/尾分号/多行/无尾分号）都合法；幂等检测相应放宽为子串匹配。
CWD_HOOK = (
    "__mock_osc7(){ printf '\\033]7;file://%s%s\\a' "
    "\"${HOSTNAME:-localhost}\" \"$PWD\"; }; "
    "case \";$PROMPT_COMMAND;\" in *\"__mock_osc7\"*) :;; *) "
    "PROMPT_COMMAND=\"__mock_osc7\"$'\\n'"
    "\"${PROMPT_COMMAND:+$'\\n'$PROMPT_COMMAND}\";; esac; "
    "if [ -n \"$ZSH_VERSION\" ]; then case \" ${precmd_functions[*]} \" in "
    "*\" __mock_osc7 \"*) :;; *) precmd_functions+=(__mock_osc7);; esac; fi; "
    "__mock_osc7"
)


def _inject_cwd_hook(chan) -> None:
    """向全新 shell 注入 OSC 7 钩子（尽力而为，失败静默——纯增强能力）。"""
    try:
        chan.sendall((CWD_HOOK + "\n").encode("ascii"))
    except Exception:
        logger.debug("[terminal] CWD 钩子注入失败（忽略）", exc_info=True)


# ── 钩子重注入文本（su / sudo -i / docker exec 之后用）────────────
# 场景：新 shell 不继承 PROMPT_COMMAND，会话开头的钩子随之消失 → 前端 cwd
# 停在旧目录。检测到切换命令后由 _reinject_cwd_hook 再注入一次。
#
# 与 CWD_HOOK 的两处差别，都是「重注入可能落进非 bash 的 shell」逼出来的：
#  1. bash 的 `$'\n'` 是解析期语法，dash/ash 直接报 Bad substitution。
#     改用 `_mk_nl=$(printf '\n_')` + `${_mk_nl%_}` 取得裸换行（纯 POSIX，
#     末尾的 `_` 防止命令替换吃掉换行），语义与原来完全一致。
#  2. `precmd_functions+=(__mock_osc7)` 是 zsh 数组语法，dash 解析即报错。
#     收进 `eval '...'` 并在 `[ -n "$ZSH_VERSION" ]` 守卫下执行——不执行就不会
#     解析，dash/ash 里整条注入零报错。
# 末句 `__mock_osc7` 让第一帧 OSC7 立刻发出：即使目标 shell 不支持任何钩子
# （dash/ash/fish），前端也能拿到一次进入后的正确 cwd。
CWD_HOOK_REINJECT = (
    "__mock_osc7(){ printf '\\033]7;file://%s%s\\a' "
    "\"${HOSTNAME:-localhost}\" \"$PWD\"; }; "
    "_mk_nl=$(printf '\\n_'); "
    "case \";$PROMPT_COMMAND;\" in *\"__mock_osc7\"*) :;; *) "
    "PROMPT_COMMAND=\"__mock_osc7${_mk_nl%_}$PROMPT_COMMAND\";; esac; "
    "[ -n \"$ZSH_VERSION\" ] && eval 'case \" ${precmd_functions[*]} \" in "
    "*\" __mock_osc7 \"*) :;; *) precmd_functions+=(__mock_osc7);; esac'; "
    "unset _mk_nl; __mock_osc7"
)


# 全局并发上限（单用户上限走 settings.terminal_max_sessions）
GLOBAL_MAX = 20
CONNECT_TIMEOUT = 10        # TCP + SSH 握手超时（秒）
AUTH_TIMEOUT = 15           # SSH 认证超时（秒）
HOSTKEY_WAIT = 120          # 等待前端指纹确认（秒）
WATCHDOG_INTERVAL = 15      # 看门狗巡检间隔（秒）
OUT_QUEUE_MAX = 512         # 输出队列上限（16KB/块 ≈ 8MB 封顶）
IN_QUEUE_MAX = 1024         # 输入队列上限
KNOWN_HOSTS_FILE = config.DATA_DIR / "terminal_known_hosts"

_hostkeys_lock = threading.Lock()
_hostkeys = None  # type: Optional[object]

# ── 字符集（终端编码）─────────────────────────────────────────────
# 浏览器侧恒为 UTF-8；远端 shell 输出可能是 GBK/Big5 等 legacy 编码。
# 转码全部在事件循环线程完成（pump / send_input / set_encoding 同线程），
# 增量解码器处理跨块的多字节字符，errors=replace 保证坏字节不炸通道。
SUPPORTED_ENCODINGS = (
    "utf-8", "gbk", "gb18030", "big5",
    "shift_jis", "euc-jp", "euc-kr", "iso-8859-1",
)
_ENCODING_ALIASES = {
    "utf8": "utf-8",
    "gb2312": "gb18030",   # GB18030 是 GB2312/GBK 超集，按超集解更安全
    "shift-jis": "shift_jis",
    "sjis": "shift_jis",
    "latin1": "iso-8859-1",
    "latin-1": "iso-8859-1",
}


def normalize_encoding(value) -> str:
    """任意输入 → 受支持的编码名；非法/缺省一律回退 UTF-8。"""
    enc = str(value or "").strip().lower()
    enc = _ENCODING_ALIASES.get(enc, enc)
    return enc if enc in SUPPORTED_ENCODINGS else "utf-8"


# ── 会话保持（SSH keepalive）─────────────────────────────────────
# 仿 Xshell「发送保持活动状态包」：paramiko Transport 周期性发 SSH 协议层
# keepalive 全局请求，仅维持 TCP/SSH 链路活性——不进 shell、无屏幕输出，
# 防止远端 sshd（ClientAliveInterval）/ NAT / 防火墙因空闲掐断连接。
KEEPALIVE_MIN = 5
KEEPALIVE_MAX = 300


def clamp_keepalive(value) -> int:
    """任意输入 → 生效的心跳间隔秒；<=0 / 非法 = 0（关闭）。"""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return 0
    if v <= 0:
        return 0
    return max(KEEPALIVE_MIN, min(KEEPALIVE_MAX, v))


class TerminalError(Exception):
    """面向用户的终端错误（detail 直接进 WS error 帧 / 前端提示）。"""

    def __init__(self, detail: str, code: str = "error"):
        super().__init__(detail)
        self.detail = detail
        self.code = code


def _load_hostkeys():
    global _hostkeys
    if _hostkeys is None:
        _hostkeys = paramiko.HostKeys(str(KNOWN_HOSTS_FILE)) \
            if KNOWN_HOSTS_FILE.exists() else paramiko.HostKeys()
    return _hostkeys


def _host_entry_name(host: str, port: int) -> str:
    # paramiko/openssh 约定：非 22 端口用 [host]:port 形式记录
    return host if port == 22 else "[%s]:%d" % (host, port)


def _fingerprint_sha256(key) -> str:
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def _check_hostkey(host: str, port: int, key) -> str:
    """返回 'trusted' / 'unknown' / 'mismatch'。"""
    hk = _load_hostkeys()
    entry = hk.lookup(_host_entry_name(host, port)) or hk.lookup(host)
    if not entry:
        return "unknown"
    recorded = entry.get(key.get_name())
    if recorded is None:
        # 同主机记录了别的密钥类型（如服务端换算法）：按新指纹走 TOFU
        return "unknown"
    return "trusted" if recorded.asbytes() == key.asbytes() else "mismatch"


def _trust_hostkey(host: str, port: int, key) -> None:
    with _hostkeys_lock:
        hk = _load_hostkeys()
        hk.add(_host_entry_name(host, port), key.get_name(), key)
        try:
            hk.save(str(KNOWN_HOSTS_FILE))
        except Exception:
            logger.exception("[terminal] known_hosts 保存失败")


def _open_transport(host: str, port: int):
    """阻塞：TCP 连接 + SSH 协议握手，返回 (transport, 服务端主机密钥)。"""
    try:
        sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
    except socket.gaierror:
        raise TerminalError("无法解析主机名：%s" % host, "connect")
    except (socket.timeout, OSError) as e:
        raise TerminalError("无法连接 %s:%d（%s）" % (host, port, e), "connect")
    try:
        t = paramiko.Transport(sock)
        t.start_client(timeout=CONNECT_TIMEOUT)
        key = t.get_remote_server_key()
        return t, key
    except TerminalError:
        raise
    except Exception as e:
        try:
            sock.close()
        except Exception:
            pass
        raise TerminalError("SSH 握手失败：%s" % e, "connect")


def _load_private_key(secret: str, passphrase: Optional[str]):
    """PEM 私钥全文 → paramiko PKey（依次尝试 RSA / Ed25519 / ECDSA / DSS）。"""
    last_err = None
    key_classes = [paramiko.RSAKey, paramiko.Ed25519Key,
                   paramiko.ECDSAKey, paramiko.DSSKey]
    for cls in key_classes:
        try:
            return cls.from_private_key(io.StringIO(secret),
                                        password=passphrase or None)
        except paramiko.SSHException as e:
            last_err = e
        except Exception as e:
            last_err = e
    raise TerminalError(
        "私钥解析失败：%s（如私钥带口令，请在会话中填写私钥口令）" % last_err, "auth")


def _authenticate(t, username: str, auth_type: str,
                  secret: str, passphrase: Optional[str]) -> None:
    """阻塞：SSH 认证。失败统一转友好文案。"""
    t.auth_timeout = AUTH_TIMEOUT
    try:
        if auth_type == "key":
            pkey = _load_private_key(secret, passphrase)
            t.auth_publickey(username, pkey)
        else:
            t.auth_password(username, secret)
    except paramiko.BadAuthenticationType:
        raise TerminalError("服务端不接受该认证方式（请改用密码或密钥）", "auth")
    except paramiko.AuthenticationException:
        raise TerminalError("认证失败：用户名、密码或私钥不正确", "auth")
    except paramiko.SSHException as e:
        raise TerminalError("SSH 认证异常：%s" % e, "auth")
    if not t.is_authenticated():
        raise TerminalError("认证失败：用户名、密码或私钥不正确", "auth")


def _open_shell(t, cols: int, rows: int):
    """阻塞：打开会话通道 + 申请 PTY + 启动 shell。"""
    chan = t.open_session(timeout=CONNECT_TIMEOUT)
    chan.get_pty(term="xterm-256color", width=cols, height=rows)
    chan.invoke_shell()
    chan.settimeout(0.5)  # reader 线程轮询退出标记用
    return chan


class TerminalConnection:
    """一条活跃的 浏览器↔SSH 桥接。所有状态变更都在事件循环线程发生，
    仅 reader/writer 两个线程通过队列与循环交互。"""

    def __init__(self, ws, username: str, user_id: int, session_row,
                 token: str, cols: int, rows: int, client_ip: Optional[str],
                 encoding: str = "utf-8"):
        self.conn_id = uuid.uuid4().hex
        self.ws = ws
        self.username = username
        self.user_id = user_id
        self.session_id = session_row.id
        self.session_name = session_row.name
        self.host = session_row.host
        self.port = session_row.port
        self.ssh_username = session_row.username
        self.token = token
        self.client_ip = client_ip
        self.loop = asyncio.get_event_loop()
        self.transport = None
        self.chan = None
        self.cols = cols
        self.rows = rows
        # 字符集：远端字节流 ⇄ 浏览器 UTF-8 的转码状态（仅事件循环线程访问）
        self.encoding = normalize_encoding(encoding)
        self._out_decoder = codecs.getincrementaldecoder(self.encoding)(errors="replace")
        self._in_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        # 会话保持：SSH 心跳间隔秒（0=关），由 auth 帧 / keepalive 控制帧设置
        self.keepalive_interval = 0
        self.closed = False
        self.close_reason = None
        self.started_mono = time.monotonic()
        self.last_io = time.monotonic()
        self._out_queue = asyncio.Queue(maxsize=OUT_QUEUE_MAX)
        self._in_queue = _queue.Queue(maxsize=IN_QUEUE_MAX)
        # shell 通道取文件（方案 C）：reader 线程按标记剥载荷；同会话串行取
        self._fetch_lock = threading.Lock()
        self._fetch_scan = None
        self._fetch_future = None
        self._fetch_seq = 0
        self._pty_fetch_lock = asyncio.Lock()
        # OSC7 钩子失效检测（su / sudo -i / docker exec 后重注入）：
        # 探针在 reader 线程喂输出，命令识别在事件循环线程喂按键，
        # 等待窗由 _hook_watch_loop 每 100ms 评估一次。
        self._probe = cwd_hook.OutputProbe()
        self._line_asm = cwd_hook.LineAssembler()
        self._shell_watch = None
        self._hook_task = None
        # 是否发生过「进入另一个 shell 命名空间」（su/sudo -i/docker exec …）。
        # 只进不出——exit 回来也保持 True：文件链接探测据此把 SFTP 看不到的
        # 候选降级为「乐观链接」，点击时再由 /file/open 的 shell 通道验证。
        self.shell_switched = False
        self._last_output = time.monotonic()
        self._last_input = time.monotonic()
        self._reader = None
        self._writer = None
        self._pump_task = None
        self._watchdog_task = None

    # ── 建立（由 service.open_connection 编排调用）──────────────────
    def start_pumps(self):
        self._reader = threading.Thread(
            target=self._read_loop, name="term-read-%s" % self.conn_id[:8], daemon=True)
        self._writer = threading.Thread(
            target=self._write_loop, name="term-write-%s" % self.conn_id[:8], daemon=True)
        self._reader.start()
        self._writer.start()
        self._pump_task = self.loop.create_task(self._pump())
        self._watchdog_task = self.loop.create_task(self._watchdog())

    def _read_loop(self):
        """reader 线程：SSH 输出 → asyncio 队列（满时阻塞 = 背压）。"""
        while not self.closed:
            try:
                data = self.chan.recv(16384)
            except socket.timeout:
                continue
            except Exception:
                break
            if not data:  # EOF：远端 shell 退出
                break
            # OSC7 钩子探针：只读统计（OSC7 计数 / 备用屏幕 / 尾部落库），
            # 必须在 _scan_fetch 之前喂——取文件载荷已被标记包裹，不影响计数。
            self._probe.feed(data)
            self._last_output = time.monotonic()
            # shell 通道取文件：标记区间的载荷在这里剥除（不进 WS、不上屏）
            data = self._scan_fetch(data)
            if not data:
                continue
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    self._out_queue.put(data), self.loop)
                fut.result(timeout=10)
            except Exception:
                break
        # 通知 pump 收尾（可能队列已满，put 用超时兜底）
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self._out_queue.put(None), self.loop)
            fut.result(timeout=10)
        except Exception:
            pass
        if not self.closed:
            self.loop.call_soon_threadsafe(
                lambda: self.loop.create_task(self.close("远端 shell 已退出")))

    def _scan_fetch(self, data):
        """shell 通道取文件：把标记区间的载荷从输出流里剥出来。

        reader 线程调用；未取文件时零开销直通。捕获完成通过
        call_soon_threadsafe 唤醒等待中的 asyncio Future（HTTP 处理器）。
        """
        if self._fetch_scan is None:
            return data
        with self._fetch_lock:
            scan = self._fetch_scan
            if scan is None:
                return data
            out, result = scan.feed(data)
            if result is not None:
                self._fetch_scan = None
                fut = self._fetch_future
                self._fetch_future = None
                if fut is not None:
                    try:
                        self.loop.call_soon_threadsafe(
                            self._resolve_fetch, fut, result)
                    except Exception:  # noqa: BLE001
                        pass
            return out

    @staticmethod
    def _resolve_fetch(fut, result):
        if not fut.done():
            fut.set_result(result)

    def _write_loop(self):
        """writer 线程：输入队列 → SSH 通道。"""
        while not self.closed:
            try:
                data = self._in_queue.get(timeout=0.5)
            except _queue.Empty:
                continue
            if data is None:
                break
            try:
                self.chan.sendall(data)
            except Exception:
                break
        if not self.closed:
            self.loop.call_soon_threadsafe(
                lambda: self.loop.create_task(self.close("SSH 通道写入失败")))

    async def _pump(self):
        """输出泵：asyncio 队列 → WebSocket 二进制帧（恒 UTF-8）。
        非 UTF-8 会话在此把远端字节流增量解码后重编码，
        跨块多字节字符由 incremental decoder 缓存半个字符等待下一块。"""
        try:
            while True:
                data = await self._out_queue.get()
                if data is None:
                    break
                if isinstance(data, dict):
                    # 控制帧（如 shell_fetch：注入命令原文，前端据此剥回显）
                    # 与二进制输出共用同一队列 → WS 上顺序严格一致
                    await self.ws.send_json(data)
                    continue
                if self.encoding != "utf-8":
                    text = self._out_decoder.decode(data)
                    if not text:
                        continue  # 本块全是半个多字节字符，等下一块
                    data = text.encode("utf-8")
                await self.ws.send_bytes(data)
        except Exception:
            pass  # WS 已断：close 由主循环 finally 兜底

    async def _watchdog(self):
        """空闲超时 / token 有效期 / 通道存活巡检。"""
        try:
            while not self.closed:
                await asyncio.sleep(WATCHDOG_INTERVAL)
                if self.closed:
                    break
                # 会话保持开启时：心跳视为活动，平台空闲超时不再触发
                # （用户显式选择「一直保持连接」）；token 有效期仍是硬边界。
                if self.keepalive_interval > 0:
                    self.touch()
                cfg = load_settings()
                idle_limit = int(cfg.get("terminal_idle_minutes", 30)) * 60
                if time.monotonic() - self.last_io > idle_limit:
                    await self.close("空闲超过 %d 分钟，连接已自动断开"
                                     % int(cfg.get("terminal_idle_minutes", 30)),
                                     code="idle")
                    break
                try:
                    decode_token(self.token)
                except Exception:
                    await self.close("登录已过期，终端连接已断开", code="auth_expired")
                    break
                if self.chan is None or self.chan.closed or \
                        not self.transport.is_active():
                    await self.close("SSH 连接已断开", code="disconnected")
                    break
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("[terminal] watchdog 异常")

    # ── 交互 ────────────────────────────────────────────────────────
    def touch(self):
        self.last_io = time.monotonic()

    async def send_input(self, data: bytes):
        self.touch()
        self._last_input = time.monotonic()
        # 按键流识别「切换 shell」命令（su / sudo -i / docker exec … bash）：
        # 必须在转码前用原始 UTF-8 按键喂，命令名只含 ASCII，转码不影响。
        self._track_shell_switch(data)
        # 浏览器输入恒为 UTF-8；非 UTF-8 会话转码后再进远端通道
        # （控制序列均为 ASCII，转码无损；不可映射字符 replace 兜底）
        if self.encoding != "utf-8":
            text = self._in_decoder.decode(data)
            if not text:
                return
            data = text.encode(self.encoding, errors="replace")
        # 常规路径直接入队：每个按键一次，若走线程池既多一次往返，又会和
        # SFTP 等阻塞任务抢同一个默认线程池（繁忙时按键排在后面 → 输入卡顿）。
        # 仅在队列满（远端窗口打满）时退到线程池阻塞等待，保持背压不卡事件循环。
        try:
            self._in_queue.put_nowait(data)
        except _queue.Full:
            await self.loop.run_in_executor(None, self._in_queue.put, data)

    # ── OSC7 钩子失效检测与重注入 ───────────────────────────────────
    def _track_shell_switch(self, data: bytes):
        """把按键还原成命令行；命中切换命令就开一个等待窗。"""
        for line in self._line_asm.feed(data):
            if cwd_hook.is_shell_switch_command(line):
                self.shell_switched = True
                self._shell_watch = cwd_hook.ShellSwitchWatch(
                    time.monotonic(), self._probe.osc7_count)
                self._ensure_hook_watch_loop()
                logger.info("[terminal] %s 检测到切换 shell 命令：%s",
                            self.conn_id[:8], line.strip()[:120])

    def _ensure_hook_watch_loop(self):
        if self._hook_task is None or self._hook_task.done():
            self._hook_task = self.loop.create_task(self._hook_watch_loop())

    async def _hook_watch_loop(self):
        """等待窗巡检：100ms 一次，放行即重注入并退出。"""
        watch = self._shell_watch
        try:
            while not self.closed and watch is not None:
                await asyncio.sleep(0.1)
                if self._shell_watch is not watch:  # 被更新的等待窗顶替
                    break
                action, reason = watch.evaluate(
                    time.monotonic(), self._probe,
                    self._last_output, self._last_input,
                    self._line_asm.has_pending())
                if action == "inject":
                    watch.injected = True
                    await self._reinject_cwd_hook()
                    logger.info(
                        "[terminal] %s shell 已切换（%s），重注入 OSC7 钩子",
                        self.conn_id[:8], reason)
                    break
                if action == "stop":
                    logger.info("[terminal] %s 钩子重注入放弃：%s",
                                self.conn_id[:8], reason)
                    break
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("[terminal] 钩子重注入巡检异常")
        finally:
            if self._shell_watch is watch:
                self._shell_watch = None

    async def _reinject_cwd_hook(self):
        """向当前 shell 再注入一次钩子。

        控制帧先于字节入队（与 shell_fetch 同一顺序保证）：前端收到帧后
        才武装回显过滤器，注入行的回显不会上屏。

        注入点由 ShellSwitchWatch 保证「用户输入行为空」才放行，因此这里
        **不能**再发 Ctrl+U（\\x15）清行——那会把用户刚敲的命令直接抹掉
        （「sudo -i 后提示符闪一下、闪之前敲的命令消失」）。
        """
        try:
            await self._out_queue.put(
                {"type": "cwd_hook", "cmd": CWD_HOOK_REINJECT})
            await self._raw_send((CWD_HOOK_REINJECT + "\n").encode("ascii"))
        except Exception:
            logger.debug("[terminal] 钩子重注入失败（忽略）", exc_info=True)

    async def _raw_send(self, data: bytes):
        """绕过命令行识别直写通道（内部注入专用）。"""
        await self.loop.run_in_executor(None, self._in_queue.put, data)

    async def pty_fetch(self, token, timeout=12.0):
        """方案 C2：向当前交互 shell 注入取文件命令，从输出流捕获载荷。

        能力等价于用户自己敲 `base64 < 文件`：euid 与文件系统命名空间都跟随
        当前 shell（su 提权 / docker exec 进容器后依然成立）。只读，不写回。
        注入行先发控制帧（带命令原文）再发字节：同一 WS 通道保证前端先武装
        回显过滤器，用户看不到注入命令与 base64 载荷。

        注入前必须过注入闸门：用户此刻若在 vim/less/top、密码提示、或命令行
        上还有半行没提交的命令，注入文本会被打进那个程序（vim 里就是往文档
        里插字符，用户一保存就改了远程文件）。闸门不通过直接拒绝，不注入。
        """
        if self.closed or self.chan is None or self.chan.closed:
            raise TerminalError("终端连接已断开，请重新连接后再试")
        reason = cwd_hook.injection_block_reason(
            self._probe, time.monotonic(), self._last_output, self._last_input,
            self._line_asm.has_pending())
        if reason:
            raise TerminalError(
                "%s，无法通过当前 shell 读取文件，请回到 shell 提示符后再试"
                % cwd_hook.INJECT_BLOCK_TEXT.get(reason, reason), "shell_busy")
        async with self._pty_fetch_lock:
            self._fetch_seq += 1
            seq = self._fetch_seq
            sess = shell_fetch.new_sess()
            scan = shell_fetch.FetchScanner(sess, seq)
            fut = self.loop.create_future()
            with self._fetch_lock:
                self._fetch_scan = scan
                self._fetch_future = fut
            cmd = shell_fetch.build_fetch_command(token, sess, seq)
            try:
                await self._out_queue.put(
                    {"type": "shell_fetch", "seq": seq, "cmd": cmd})
                # 不发 Ctrl+U：闸门已保证用户输入行为空，再清行只会抹掉
                # 用户刚敲的内容（钩子重注入踩过同一个坑）。
                await self.send_input((cmd + "\n").encode("utf-8"))
                try:
                    return await asyncio.wait_for(fut, timeout)
                except asyncio.TimeoutError:
                    raise TerminalError(
                        "shell 通道读取超时（当前可能处于交互程序中，"
                        "请回到 shell 提示符后再试）", "shell_timeout")
            finally:
                with self._fetch_lock:
                    self._fetch_scan = None
                    self._fetch_future = None

    def set_encoding(self, value) -> str:
        """会话中途切换字符集（前端工具栏下拉）。返回生效的编码名。
        重置输出增量解码器：旧编码的半字符缓存不应带进新编码。
        输入侧 UTF-8 解码器与目标编码无关，保持状态不动。"""
        enc = normalize_encoding(value)
        if enc != self.encoding:
            self.encoding = enc
            self._out_decoder = codecs.getincrementaldecoder(enc)(errors="replace")
            logger.info("[terminal] %s 字符集切换为 %s", self.conn_id[:8], enc)
        return self.encoding

    def set_keepalive(self, interval) -> int:
        """会话中途调整 SSH 心跳（前端设置面板）。返回生效间隔（0=关）。
        paramiko Transport 自带定时器按间隔发包，这里只设参数；
        重复设置同值无副作用。transport 未就绪时仅记录，建立时补设。"""
        self.keepalive_interval = clamp_keepalive(interval)
        if self.transport is not None:
            try:
                self.transport.set_keepalive(self.keepalive_interval)
            except Exception:
                pass  # transport 已关：主循环会感知并收尾
        return self.keepalive_interval

    def resize(self, cols: int, rows: int):
        self.cols, self.rows = cols, rows
        self.touch()
        if self.chan is not None and not self.chan.closed:
            try:
                self.chan.resize_pty(width=cols, height=rows)
            except Exception:
                pass  # 通道已关：主循环会感知并收尾

    def update_token(self, token: str):
        """前端活动心跳续期后同步新 token（旧 token 会先于新 token 过期）。"""
        self.token = token

    # ── 收尾 ────────────────────────────────────────────────────────
    async def close(self, reason: str = "连接已关闭", code: str = "closed"):
        if self.closed:
            return
        self.closed = True
        self.close_reason = reason
        # 挂起的 shell 取文件请求立即失败（否则等待方要空等到超时）
        with self._fetch_lock:
            fut = self._fetch_future
            self._fetch_future = None
            self._fetch_scan = None
        if fut is not None and not fut.done():
            fut.set_exception(TerminalError("终端连接已断开"))
        # 尽力通知前端（WS 可能已断）
        try:
            await self.ws.send_json({"type": "exit", "code": code, "detail": reason})
        except Exception:
            pass
        # 停线程：chan.close 让 recv/sendall 立即返回；队列塞哨兵
        try:
            if self.chan is not None:
                self.chan.close()
        except Exception:
            pass
        try:
            if self.transport is not None:
                self.transport.close()
        except Exception:
            pass
        try:
            self._in_queue.put_nowait(None)
        except Exception:
            pass
        for task in (self._pump_task, self._watchdog_task, self._hook_task):
            if task is not None:
                task.cancel()
        # reader 可能卡在 _out_queue.put（泵已停）：塞 None 解除阻塞前先清队列
        try:
            while not self._out_queue.empty():
                self._out_queue.get_nowait()
        except Exception:
            pass
        terminal_service._unregister(self)
        await self._audit_disconnect(reason)

    async def _audit_disconnect(self, reason: str):
        duration = int(time.monotonic() - self.started_mono)
        try:
            async with SessionLocal() as db:
                db.add(TerminalAudit(
                    username=self.username,
                    session_name=self.session_name,
                    host=self.host,
                    port=self.port,
                    event="disconnect",
                    client_ip=self.client_ip,
                    reason=reason[:200],
                    duration_seconds=duration,
                ))
                await db.commit()
        except Exception:
            logger.exception("[terminal] 断开审计写入失败")


class TerminalService:
    """连接注册表 + 建立编排 + 限额。单例 terminal_service。"""

    def __init__(self):
        self._conns = {}  # type: Dict[str, TerminalConnection]

    def _unregister(self, conn: TerminalConnection):
        self._conns.pop(conn.conn_id, None)

    def get_conn(self, conn_id: str, user_id: int):
        """按 conn_id 取活跃连接并校验归属（仅建立连接的用户本人可用其
        SFTP 通道读写文件）。连接不存在 / 已断开 / 非本人 → None。"""
        conn = self._conns.get(conn_id or "")
        if conn is None or conn.closed or conn.user_id != user_id:
            return None
        if conn.transport is None or not conn.transport.is_active():
            return None
        return conn

    def active_count(self, user_id: Optional[int] = None) -> int:
        if user_id is None:
            return len(self._conns)
        return sum(1 for c in self._conns.values() if c.user_id == user_id)

    def _check_limits(self, user_id: int):
        cfg = load_settings()
        if not cfg.get("terminal_enabled", True):
            raise TerminalError("Web 终端已被管理员停用", "disabled")
        if len(self._conns) >= GLOBAL_MAX:
            raise TerminalError("系统终端并发已达上限（%d），请稍后再试" % GLOBAL_MAX, "busy")
        per_user = int(cfg.get("terminal_max_sessions", 5))
        if self.active_count(user_id) >= per_user:
            raise TerminalError("你的终端并发已达上限（%d），请先关闭其他标签" % per_user, "busy")

    async def open_connection(self, ws, user, session_row, token: str,
                              cols: int, rows: int,
                              client_ip: Optional[str],
                              encoding: str = "utf-8",
                              keepalive: int = 0) -> TerminalConnection:
        """编排：限额 → 解密 → TCP/握手 → 主机密钥 TOFU → 认证 → shell → 泵。
        任一步失败抛 TerminalError（调用方转 error 帧）。"""
        if not PARAMIKO_AVAILABLE:
            raise TerminalError("服务端未安装终端组件（paramiko），请联系管理员", "unavailable")
        self._check_limits(user.id)
        try:
            secret = decrypt_secret(session_row.secret_encrypted)
            passphrase = (decrypt_secret(session_row.passphrase_encrypted)
                          if session_row.passphrase_encrypted else None)
        except ValueError as e:
            raise TerminalError(str(e), "credential")

        loop = asyncio.get_event_loop()
        transport, remote_key = await loop.run_in_executor(
            None, _open_transport, session_row.host, session_row.port)
        try:
            # 主机密钥策略
            status = _check_hostkey(session_row.host, session_row.port, remote_key)
            fp = _fingerprint_sha256(remote_key)
            if status == "mismatch":
                raise TerminalError(
                    "主机密钥指纹与历史记录不符，可能存在中间人攻击，已拒绝连接。"
                    "如确认服务端重装过系统，请联系管理员清理 known_hosts 记录。",
                    "hostkey_mismatch")
            if status == "unknown":
                await ws.send_json({
                    "type": "hostkey", "host": session_row.host,
                    "port": session_row.port, "key_type": remote_key.get_name(),
                    "fingerprint": fp,
                })
                trusted = await self._wait_hostkey_confirm(ws)
                if not trusted:
                    raise TerminalError("已取消：未信任该主机密钥", "hostkey_cancelled")
                await loop.run_in_executor(
                    None, _trust_hostkey, session_row.host, session_row.port, remote_key)
            # 认证 + shell
            await loop.run_in_executor(
                None, _authenticate, transport, session_row.username,
                session_row.auth_type, secret, passphrase)
            chan = await loop.run_in_executor(None, _open_shell, transport, cols, rows)
        except BaseException:
            try:
                transport.close()
            except Exception:
                pass
            raise

        conn = TerminalConnection(ws, user.username, user.id, session_row,
                                  token, cols, rows, client_ip, encoding=encoding)
        conn.transport = transport
        conn.chan = chan
        conn.set_keepalive(keepalive)
        self._conns[conn.conn_id] = conn
        conn.start_pumps()
        await self._audit_connect(conn)
        await ws.send_json({
            "type": "ready", "conn_id": conn.conn_id,
            "host": conn.host, "port": conn.port,
            "username": conn.ssh_username, "cols": cols, "rows": rows,
            "encoding": conn.encoding,
            # OSC7 钩子原文：PTY 的内核回显会把注入的命令行原样打到屏幕上
            # （服务端无法单行关闭 tty ECHO），前端据此在会话开头的输出流里
            # 精确匹配并剥离这份回显，让钩子对用户完全不可见。
            "cwd_hook": CWD_HOOK,
        })
        # 注入必须发生在 ready 帧之后：前端凭 ready 帧的 cwd_hook 构建回显
        # 过滤器，若注入抢在前面（audit 写库让出事件循环时 pump 的回显字节
        # 会抢先入队 WS），回显就会赶在过滤器就绪之前直写终端上屏。
        _inject_cwd_hook(chan)
        return conn

    async def _wait_hostkey_confirm(self, ws) -> bool:
        deadline = time.monotonic() + HOSTKEY_WAIT
        while time.monotonic() < deadline:
            try:
                raw = await asyncio.wait_for(ws.receive_text(), timeout=5)
            except asyncio.TimeoutError:
                continue
            except Exception:
                raise TerminalError("连接已中断", "disconnected")
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if isinstance(msg, dict) and msg.get("type") == "hostkey_confirm":
                return bool(msg.get("trust"))
        raise TerminalError("等待主机密钥确认超时", "hostkey_timeout")

    async def _audit_connect(self, conn: TerminalConnection):
        try:
            async with SessionLocal() as db:
                db.add(TerminalAudit(
                    username=conn.username,
                    session_name=conn.session_name,
                    host=conn.host,
                    port=conn.port,
                    event="connect",
                    client_ip=conn.client_ip,
                ))
                await db.commit()
        except Exception:
            logger.exception("[terminal] 连接审计写入失败")

    async def close_by_session(self, session_id: int, reason: str):
        for conn in list(self._conns.values()):
            if conn.session_id == session_id:
                await conn.close(reason)

    async def close_all(self, reason: str = "服务停止"):
        for conn in list(self._conns.values()):
            await conn.close(reason)


terminal_service = TerminalService()