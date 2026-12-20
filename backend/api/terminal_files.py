"""Web 终端 · 远程文件查看/编辑 API（exec 通道）。

架构：终端文件都在「SSH 远程主机」上，本模块在既有 SSH Transport 上开独立
exec 通道（open_session + exec_command），用 POSIX sh 命令完成探测/读/写/
下载——不建额外的文件传输会话、不碰用户正在用的 PTY，输入输出与终端完全
隔离。权限边界天然等于该 SSH 用户的权限——能 cat 看的才能打开，能用重定向
写的才能保存；叠加 terminal:use 权限 + 连接归属校验 + 审计。

命令生成与输出解析都在 services/terminal_shell_fs.py（纯函数、可单测），
本模块只做编排与 HTTP 映射。

端点（全部 POST + JSON 信封加密；下载回 octet-stream 走传输加密中间件
的「非 JSON 响应直通」路径，axios blob 直接收到原始字节）：
  POST /file/stat      批量探测候选文件名（终端 hover 链接用，不审计）
  POST /file/open      解析 + 嗅探单个文件（类型/编码/大小 → 前端路由展示模式）
  POST /file/read      读小文件全文（≤ 2MB，进 Monaco 编辑）
  POST /file/write     写回（mtime 冲突检测 + 临时文件 + mv 原子替换，不留备份）
  POST /file/meta      大文件元信息（大小/编码/总行数 wc -l）
  POST /file/lines     按行区间读取（sed -n 'a,bp'，虚拟滚动查看器）
  POST /file/search    远程 grep -n 搜索（秒回）
  POST /file/tail      读末尾 N 行（exec tail，跳末尾/跟随用）
  POST /file/download  流式下载（base64 流边收边解 → octet-stream 直通浏览器）

大文件分层：≤2MB Monaco 可编辑；2MB~500MB 行区间虚拟查看器（只读）；
>500MB 拒绝预览（前端引导下载 / 终端 less）。

会话已提权（su / sudo -i / docker、kubectl exec 进容器）时，登录用户身份看不到
当前 shell 的世界：读文件回落方案 C 的 shell 通道（C1 exec → C2 PTY 注入），
只读、不写回。

Python 3.7 兼容：无 PEP 604 / 3.8+ API；pydantic 1.x（.dict()）。
"""
import asyncio
import base64
import binascii
import codecs
import logging
import posixpath
import threading
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import require_permission
from core.database import get_db
from models import User
from services.audit import audit
from services.settings_store import load_settings
from services import terminal_shell_fetch as shell_fetch
from services import terminal_shell_fs as shell_fs
from services import terminal_shell_write as shell_write
from services.terminal_service import terminal_service

logger = logging.getLogger("terminal")

router = APIRouter()

# ── 阈值 ─────────────────────────────────────────────────────────
EDIT_MAX_BYTES = 2 * 1024 * 1024        # Monaco 可编辑上限
VIEW_MAX_BYTES = 500 * 1024 * 1024      # 行区间查看器上限（超出引导下载）
SNIFF_LEN = 8192                        # 类型/编码嗅探读取字节数
DOWNLOAD_MAX_BYTES = 10 * 1024 ** 3     # 下载上限（流式，防异常巨型文件）
LINES_CHUNK = 262144                    # exec 通道收流块 256KB
EXEC_MAX_BYTES = 2 * 1024 * 1024        # exec 通道文本输出上限（tail）
SEARCH_MAX_BYTES = 1024 * 1024          # grep 输出上限
SEARCH_MAX_HITS = 201                   # 取 201 判断截断，只回 200
LINE_DISPLAY_MAX = 2000                 # 单行展示截断（查看器）
LINES_REGION_MAX = 4 * 1024 * 1024      # 单次行区间原始字节上限（防超长行爆内存）
STAT_MAX_BYTES = 256 * 1024             # 批量探测输出上限（30 条）
SHELL_FETCH_MAX = shell_fetch.MAX_FETCH_BYTES  # shell 通道取文件上限（只读）

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp",
              ".ico", ".tif", ".tiff"}
ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".tbz", ".xz",
                ".txz", ".7z", ".rar", ".jar", ".war", ".ear", ".zst",
                ".lz4", ".iso", ".deb", ".rpm", ".cab"}

_ARCHIVE_MAGICS = (
    (b"PK\x03\x04", "application/zip"),
    (b"PK\x05\x06", "application/zip"),
    (b"\x1f\x8b", "application/gzip"),
    (b"BZh", "application/x-bzip2"),
    (b"\xfd7zXZ\x00", "application/x-xz"),
    (b"7z\xbc\xaf\x27\x1c", "application/x-7z-compressed"),
    (b"Rar!", "application/x-rar-compressed"),
    (b"\x28\xb5\x2f\xfd", "application/zstd"),
)


class TermFileError(Exception):
    def __init__(self, detail, status=400, code="error"):
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.code = code


def _http_err(status, detail, code="error"):
    """HTTPException（detail 保持纯字符串——前端拦截器直接读 detail 展示；
    code 仅内部语义标注，前端按 status 分流：409 冲突 / 413 超大）。"""
    return HTTPException(status_code=status, detail=detail)


# ── 连接归属 + 执行器 ─────────────────────────────────────────────
def _get_conn(conn_id, user):
    # 总开关（系统设置）：关闭后所有文件接口拒绝——链接探测与打开入口
    # 前端另有拦截，这里是最终防线
    if not load_settings().get("terminal_file_preview_enabled", True):
        raise _http_err(403, "文件预览功能已在系统设置中关闭", "disabled")
    conn = terminal_service.get_conn(conn_id or "", user.id)
    if conn is None:
        raise _http_err(404, "终端连接不存在或已断开，请重新连接后再试",
                        "no_conn")
    return conn


async def _run(fn, *args):
    return await asyncio.get_event_loop().run_in_executor(None, fn, *args)


# ── 路径解析（远端脚本自己展开 ~ 与相对路径）──────────────────────
def _clean_token(path):
    return (path or "").strip().strip('"').strip("'")


def _check_token(raw, cwd):
    """校验终端里点选的原始 token 与前端跟踪的 CWD。

    返回 (token, cwd)：token 交给远端脚本（`~` 用 $HOME 展开、相对路径按
    `cd <cwd>` 后的 $PWD 拼接），实际绝对路径由脚本回吐。
    路径为空 / 含控制字符 / 相对路径但没有 CWD → TermFileError（保持原有
    400 no_cwd 与 422 bad_path 口径）。
    """
    token = _clean_token(raw)
    if not token:
        raise TermFileError("路径为空")
    err = shell_fetch.validate_token(token)
    if err:
        raise TermFileError(err, status=422, code="bad_path")
    base = _clean_token(cwd)
    if base:
        err = shell_fetch.validate_token(base)
        if err:
            raise TermFileError("当前目录包含控制字符，无法解析相对路径",
                                status=422, code="bad_path")
    if not token.startswith("/") and not token.startswith("~") and not base:
        raise TermFileError(
            "无法确定文件所在目录（尚未获取到当前目录），请使用绝对路径",
            code="no_cwd")
    return token, base


def _token_or_http(raw, cwd):
    try:
        return _check_token(raw, cwd)
    except TermFileError as e:
        raise _http_err(e.status or 422, e.detail,
                        getattr(e, "code", "error") or "error")


def _norm(path):
    """远端回吐的实际路径 → 展示用绝对路径（词法归一，与终端里看到的一致）。"""
    return posixpath.normpath(path) if path else path


# ── 类型 / 编码嗅探 ───────────────────────────────────────────────
def _split_ext(path):
    base = posixpath.basename(path)
    dot = base.rfind(".")
    return base[dot:].lower() if dot > 0 else ""


def _classify(head, path):
    """前 8KB 魔数嗅探 → (kind, mime)。kind ∈ text/image/archive/binary。"""
    ext = _split_ext(path)
    if head.startswith(b"\x89PNG"):
        return "image", "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image", "image/gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image", "image/webp"
    if head.startswith(b"\x00\x00\x01\x00") and ext == ".ico":
        return "image", "image/x-icon"
    if head.startswith(b"BM") and ext == ".bmp" and b"\x00" in head:
        return "image", "image/bmp"
    for magic, mime in _ARCHIVE_MAGICS:
        if head.startswith(magic):
            return "archive", mime
    if head[257:262] == b"ustar":
        return "archive", "application/x-tar"
    if head.startswith(b"%PDF"):
        return "binary", "application/pdf"
    if head.startswith(b"\x7fELF"):
        return "binary", "application/x-elf"
    if head.startswith(b"MZ"):
        return "binary", "application/x-executable"
    if ext in ARCHIVE_EXTS:
        return "archive", None
    if b"\x00" in head:
        if ext in IMAGE_EXTS:
            return "image", None
        return "binary", None
    if ext in IMAGE_EXTS:
        return "image", None
    return "text", None


def _detect_encoding(head, fallback):
    """BOM → UTF-8 严格试解 → 会话字符集 → gb18030 → latin-1（必成）。
    返回 (编码名, 是否带 UTF-8 BOM)。"""
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8", True
    try:
        head.decode("utf-8")
        return "utf-8", False
    except UnicodeDecodeError:
        pass
    seen = []
    for enc in (fallback, "gb18030", "big5", "latin-1"):
        if not enc or enc == "utf-8" or enc in seen:
            continue
        seen.append(enc)
        try:
            head.decode(enc)
            return enc, False
        except (UnicodeDecodeError, LookupError):
            continue
    return "latin-1", False


def _decode_bytes(data, encoding):
    try:
        return data.decode(encoding), False
    except (UnicodeDecodeError, LookupError):
        return data.decode(encoding, errors="replace"), True


def _default_encoding(head, session_enc):
    """打开文件的默认解码字符集 = 当前会话字符集（与终端显示一致）：
    BOM 是无歧义标记优先；会话字符集能严格解码即用之；
    否则回退嗅探链（utf-8 → gb18030 → …）。用户可在弹窗里手动切换。"""
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8", True
    enc = (session_enc or "").strip().lower() or "utf-8"
    try:
        head.decode(enc)
        return enc, False
    except (UnicodeDecodeError, LookupError):
        pass
    return _detect_encoding(head, session_enc)


def _decode_forced(data, enc):
    """按用户指定字符集强制解码（跳过嗅探）。
    返回 (text, lossy, has_bom)；BOM 仅 utf-8 系剥离并回报。"""
    enc = (enc or "utf-8").strip().lower()
    has_bom = enc in ("utf-8", "utf-8-sig") and data.startswith(codecs.BOM_UTF8)
    body = data[3:] if has_bom else data
    try:
        return body.decode(enc), False, has_bom
    except (UnicodeDecodeError, LookupError):
        return body.decode(enc, errors="replace"), True, has_bom


# ── exec 通道（探测 / 读 / tail / grep 等远程快速命令）─────────────
def _exec_output(conn, command, max_bytes=EXEC_MAX_BYTES, timeout=15,
                 with_status=False):
    """开独立 exec 通道跑命令并收输出（stderr 合并）。失败抛 TermFileError。

    with_status=True 时返回 (output, exit_status|None)，供 shell 通道判断
    「不可读/工具缺失」与「读到空文件」的区别。
    """
    try:
        chan = conn.transport.open_session(timeout=10)
        chan.settimeout(timeout)
        chan.set_combine_stderr(True)
        chan.exec_command(command)
    except Exception as e:  # noqa: BLE001
        raise TermFileError("远程命令通道建立失败：%s" % e, code="exec")
    buf = bytearray()
    status = None
    try:
        while True:
            if chan.recv_ready():
                buf += chan.recv(65536)
                if len(buf) >= max_bytes:
                    break
                continue
            if chan.exit_status_ready():
                while chan.recv_ready():
                    buf += chan.recv(65536)
                try:
                    status = chan.recv_exit_status()
                except Exception:  # noqa: BLE001
                    status = None
                break
            if not chan.active:
                break
            time.sleep(0.02)  # 无数据且未退出：让出 CPU，避免忙等
    except Exception as e:  # noqa: BLE001
        raise TermFileError("远程命令执行失败：%s" % e, code="exec")
    finally:
        try:
            chan.close()
        except Exception:  # noqa: BLE001
            pass
    out = bytes(buf[:max_bytes])
    if with_status:
        return out, status
    return out


def _b64_cap(raw_bytes):
    """原始字节上限 → exec 通道输出上限（base64 膨胀 4/3 + 标记与噪声余量）。"""
    return (int(raw_bytes) // 3 + 1) * 4 + 64 * 1024


async def _exec(conn, command, max_bytes=EXEC_MAX_BYTES, timeout=15,
                with_status=False):
    """跑一条 exec 命令；通道/执行失败一律 502（绝不当作「文件不存在」）。"""
    try:
        return await _run(_exec_output, conn, command, max_bytes, timeout,
                          with_status)
    except TermFileError as e:
        raise _http_err(502, e.detail, e.code or "exec")


def _fail(res):
    """远端命令没跑起来 / 输出异常 → 502。"""
    raise _http_err(502, "远程命令执行失败：%s"
                    % (res.get("detail") or res.get("code") or "未知错误"),
                    "exec")


async def _probe(conn, token, base, sniff=0, with_wc=False, timeout=20):
    """单路径元信息探测（存在性/类型/可读性/大小/mtime/实际路径）。"""
    cmd = shell_fs.build_info_command(token, base, sniff=sniff,
                                      with_wc=with_wc)
    out = await _exec(conn, cmd, _b64_cap(sniff) + 8192, timeout)
    res = shell_fs.parse_fs_output(out)
    if not res.get("ok"):
        _fail(res)
    return res


def _exec_write(conn, command, payload, timeout=60):
    """开独立 exec 通道执行写回脚本，payload（base64）走 stdin。

    与 _exec_output 的区别只有两点：需要把载荷写进远端 stdin（分块发送，
    避免一次性大包），以及写完要 shutdown_write 让远端 `base64 -d` 收尾。
    返回 (output, exit_status|None)。
    """
    try:
        chan = conn.transport.open_session(timeout=10)
        chan.settimeout(timeout)
        chan.set_combine_stderr(True)
        chan.exec_command(command)
    except Exception as e:  # noqa: BLE001
        raise TermFileError("远程命令通道建立失败：%s" % e, code="exec")
    buf = bytearray()
    status = None
    # 载荷走独立写线程：远端脚本可能**提前退出**（如 mtime 冲突、路径不可写，
    # 根本没读 stdin），此时主线程继续 send 会一直阻塞到 timeout（60s）。
    # 读循环一旦发现远端已退出就关闭通道，写线程的 send 随即抛错退出。
    def _pump_stdin():
        try:
            view = memoryview(payload or b"")
            off = 0
            while off < len(view):
                sent = chan.send(view[off:off + 65536])
                if not sent:
                    break
                off += sent
            chan.shutdown_write()
        except Exception as e:  # noqa: BLE001
            logger.debug("[terminal] 写回载荷发送中断：%s", e)

    writer = threading.Thread(target=_pump_stdin, daemon=True)
    writer.start()
    try:
        while True:
            if chan.recv_ready():
                buf += chan.recv(65536)
                if len(buf) >= EXEC_MAX_BYTES:
                    break
                continue
            if chan.exit_status_ready():
                while chan.recv_ready():
                    buf += chan.recv(65536)
                try:
                    status = chan.recv_exit_status()
                except Exception:  # noqa: BLE001
                    status = None
                break
            if not chan.active:
                break
            time.sleep(0.02)  # 无数据且未退出：让出 CPU，避免忙等
    except Exception as e:  # noqa: BLE001
        raise TermFileError("远程命令执行失败：%s" % e, code="exec")
    finally:
        try:
            chan.close()
        except Exception:  # noqa: BLE001
            pass
        writer.join(timeout=1.0)
    return bytes(buf[:EXEC_MAX_BYTES]), status


def _exec_stream(conn, command, timeout=300):
    """下载专用：开 exec 通道收 base64 流，边收边解成原始字节块（内存恒定）。

    stderr 不合并（否则报错文本会被当载荷解码成垃圾字节）；远端脚本自己
    打印的 MOCKERR 会在首块被识别并中止。
    """
    mark = shell_fs.MARK_ERR.encode("ascii")
    try:
        chan = conn.transport.open_session(timeout=10)
        chan.settimeout(timeout)
        chan.set_combine_stderr(False)
        chan.exec_command(command)
    except Exception as e:  # noqa: BLE001
        raise TermFileError("远程命令通道建立失败：%s" % e, code="exec")
    pending = b""
    checked = False
    try:
        while True:
            if chan.recv_ready():
                data = chan.recv(LINES_CHUNK)
                if not data:
                    break
                if not checked:
                    head = pending + data
                    if len(head) >= len(mark):
                        if head.lstrip().startswith(mark):
                            raise TermFileError(
                                "远程下载命令失败：%s"
                                % head.decode("utf-8", "replace")
                                .strip()[:120], code="exec")
                        checked = True
                pending += data
                compact = b"".join(pending.split())
                n = (len(compact) // 4) * 4
                if n:
                    chunk, pending = compact[:n], compact[n:]
                    yield base64.b64decode(chunk)
                continue
            while chan.recv_stderr_ready():
                chan.recv_stderr(65536)
            if chan.exit_status_ready():
                while chan.recv_ready():
                    pending += chan.recv(LINES_CHUNK)
                break
            if not chan.active:
                break
            time.sleep(0.02)
    except TermFileError:
        raise
    except Exception as e:  # noqa: BLE001
        raise TermFileError("远程命令执行失败：%s" % e, code="exec")
    finally:
        try:
            chan.close()
        except Exception:  # noqa: BLE001
            pass
    rest = b"".join(pending.split())
    if rest:
        yield base64.b64decode(rest + b"=" * ((-len(rest)) % 4))


# ── shell 通道取文件（方案 C：su 提权 / 容器内文件兜底）──────────────
def _shell_fetch_enabled():
    return bool(load_settings().get("terminal_shell_fetch_enabled", True))


def _shell_fallback_active(conn):
    """当前会话是否可能处在「另一个文件命名空间」——su / sudo -i / docker、
    kubectl exec 进入的 shell。

    exec 通道以 SSH 登录用户身份运行：提权后的 root 独有目录、容器内的文件
    在登录用户侧一律探测不到，链接探测于是全部落空，用户看到的是「文件名
    不可点」。这里告诉前端：本会话的未命中候选按「乐观链接」渲染，点击时由
    /file/open 的 shell 通道（C1 exec → C2 PTY）在**当前 shell 的身份与命名
    空间**里验证并读取。
    只影响链接的可见性，不放宽任何读取权限：真的读不到时 /file/open 报错。
    """
    return bool(getattr(conn, "shell_switched", False)) and _shell_fetch_enabled()


def _decode_shell_b64(raw, declared_size=None):
    """base64 文本 → 原始字节。返回 (data, truncated)；非法载荷抛 ValueError。"""
    compact = b"".join(bytes(raw or b"").split())
    pad = (-len(compact)) % 4
    try:
        data = base64.b64decode(compact + b"=" * pad)
    except (binascii.Error, ValueError):
        raise ValueError("shell 通道返回的载荷不是合法 base64")
    truncated = False
    if declared_size is not None and declared_size >= 0 and \
            len(data) < declared_size:
        truncated = True
    if len(data) > SHELL_FETCH_MAX:
        data = data[:SHELL_FETCH_MAX]
        truncated = True
    return data, truncated


def _shell_meta(conn, token, data, channel):
    """shell 通道元信息：只读/不可编辑，内容随 open 一并下发（不再二次请求）。"""
    head = data[:SNIFF_LEN]
    kind, mime = _classify(head, token)
    encoding, has_bom = "utf-8", False
    content, lossy = "", False
    if kind == "text":
        encoding, has_bom = _default_encoding(head, conn.encoding)
        body = data[3:] if has_bom else data
        content, lossy = _decode_bytes(body, encoding)
    return {
        "path": token, "name": posixpath.basename(token.rstrip("/")) or token,
        "size": len(data), "mtime": 0,
        "kind": kind, "mime": mime,
        "encoding": encoding, "session_encoding": conn.encoding or "utf-8",
        "has_bom": has_bom, "editable": False, "too_large": False,
        "readonly": True, "via": "shell", "shell_channel": channel,
        "content": content, "lossy": lossy,
    }


async def _pty_payload(conn, token):
    """C2：把原始 token 交给当前交互 shell 自己解析（euid + 挂载命名空间都
    跟随当前 shell）。只读，绝不写回。"""
    try:
        res = await conn.pty_fetch(token)
    except Exception as e:  # noqa: BLE001
        raise _http_err(502, "shell 通道读取失败：%s" % getattr(e, "detail", e),
                        "shell")
    if not res.get("readable"):
        raise _http_err(404, "文件不存在，或当前会话无权读取（shell 通道）",
                        "not_found")
    declared = res.get("size", -1)
    if declared is not None and declared > SHELL_FETCH_MAX:
        raise _http_err(413, "文件超过 2 MB，shell 通道暂不支持在线预览（可下载）",
                        "too_large")
    try:
        data, truncated = _decode_shell_b64(res.get("b64") or b"", declared)
    except ValueError as e:
        raise _http_err(502, str(e), "shell_payload")
    if truncated:
        raise _http_err(413, "文件超过 2 MB（或读取不完整），shell 通道暂不支持在线预览",
                        "too_large")
    if not data and declared and declared > 0:
        raise _http_err(502, "远端返回空载荷（可能缺少 base64 命令）", "shell_payload")
    return data


async def _shell_open(conn, req):
    """exec 通道打不开时的降级链路：C1 exec（登录用户）→ C2 PTY（当前 shell）。

    C1 的输出与用户输入完全隔离（无回显、无并发打字干扰），但身份是登录
    用户；C2 把原始 token 交给当前 shell 自己解析，euid 与命名空间都跟随
    当前 shell（su / docker exec 后仍然成立）——只读，绝不写回。
    """
    token = _clean_token(req.path)
    err = shell_fetch.validate_token(token)
    if err:
        raise _http_err(422, err, "bad_path")
    cwd = _clean_token(req.cwd)
    # C1：exec 通道
    try:
        cmd = shell_fetch.build_exec_command(token, cwd)
        out, rc = await _run(_exec_output, conn, cmd, SHELL_FETCH_MAX, 20, True)
        if rc == 0 or (rc is None and out):
            data, truncated = _decode_shell_b64(out)
            if not truncated and len(data) < SHELL_FETCH_MAX:
                return _shell_meta(conn, token, data, "exec")
    except Exception:  # noqa: BLE001
        pass  # 通道故障 / 不可读 / 载荷异常 → 继续 C2
    # C2：PTY 注入（当前 shell 的 euid + 挂载命名空间）
    return _shell_meta(conn, token, await _pty_payload(conn, token), "pty")


# ── 总行数缓存（挂在连接对象上：省掉每次行区间请求的整文件 wc -l）────
def _total_cache(conn):
    cache = getattr(conn, "_fs_totals", None)
    if cache is None:
        cache = {}
        conn._fs_totals = cache
    return cache


def _cached_total(conn, path):
    return _total_cache(conn).get(path)


def _store_total(conn, path, size, mtime, total):
    if total is None:
        return
    cache = _total_cache(conn)
    if len(cache) > 64:
        cache.clear()
    cache[path] = (size, mtime, total)


def _drop_total(conn, path):
    _total_cache(conn).pop(path, None)


def _resolve_total(conn, path, res, cached):
    """行区间/tail 的总行数：命令里带了 wc 就用新的；没带则用缓存，
    缓存与当前 size/mtime 不符（文件被改写）即作废，本次按未知处理。"""
    total = res.get("total_lines")
    if total is not None:
        _store_total(conn, path, res["size"], res["mtime"], total)
        return total
    if cached and cached[0] == res["size"] and cached[1] == res["mtime"]:
        return cached[2]
    _drop_total(conn, path)
    return None


# ══════════════════════════════════════════════════════════════════
# 请求模型（pydantic 1.x）
# ══════════════════════════════════════════════════════════════════
class StatReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    paths: list = Field(default_factory=list)


class OpenReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    path: str = ""


class ReadReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    path: str = ""
    # 指定解码字符集（弹窗字符集切换用）；None = 按默认策略（会话字符集优先）
    encoding: Optional[str] = None


class WriteReq(BaseModel):
    conn_id: str = ""
    path: str = ""
    content: str = ""
    encoding: str = "utf-8"
    has_bom: bool = False
    expect_mtime: Optional[int] = None


class MetaReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    path: str = ""


class LinesReq(BaseModel):
    conn_id: str = ""
    path: str = ""
    start_line: int = Field(1, ge=1)
    count: int = Field(200, ge=1, le=2000)
    encoding: Optional[str] = None  # 解码字符集覆盖（弹窗字符集切换用）


class SearchReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    path: str = ""
    query: str = ""
    regex: bool = False
    ignore_case: bool = False
    encoding: Optional[str] = None


class TailReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    path: str = ""
    lines: int = Field(500, ge=1, le=10000)
    encoding: Optional[str] = None


class DownloadReq(BaseModel):
    conn_id: str = ""
    cwd: str = ""
    path: str = ""


# ══════════════════════════════════════════════════════════════════
# 端点
# ══════════════════════════════════════════════════════════════════
@router.post("/file/stat")
async def stat_files(req: StatReq,
                     user: User = Depends(require_permission("terminal:use"))):
    """批量探测候选文件名（终端 hover 链接验证）。高频调用：不审计。

    整批合成**一条** exec 命令，逐路径回一行 MOCKSTAT；命令整体失败（通道
    异常 / 无输出 / 标记缺失）抛 502——绝不能把通道故障当成「文件不存在」，
    否则用户会以为文件被删了。
    """
    conn = _get_conn(req.conn_id, user)
    paths = [str(p) for p in (req.paths or [])][:30]
    cwd = _clean_token(req.cwd)
    cwd_ok = bool(cwd) and not shell_fetch.validate_token(cwd)
    items = {}
    probed = []
    for i, raw in enumerate(paths):
        token = _clean_token(raw)
        if not token or shell_fetch.validate_token(token):
            items[i] = {"raw": raw, "exists": False}
            continue
        if not token.startswith("/") and not token.startswith("~") and not cwd_ok:
            items[i] = {"raw": raw, "exists": False}
            continue
        probed.append((i, raw, token))
    if probed:
        cmd = shell_fs.build_stat_command([t for _i, _r, t in probed],
                                          cwd if cwd_ok else "")
        out = await _exec(conn, cmd, STAT_MAX_BYTES, 10)
        res = shell_fs.parse_stat_output(out, [i for i, _r, _t in probed])
        if not res.get("ok"):
            _fail(res)
        for i, raw, _token in probed:
            info = res["items"][i]
            path = _norm(info["path"])
            if info["exists"]:
                items[i] = {"raw": raw, "path": path, "exists": True,
                            "is_dir": info["type"] == shell_fs.TYPE_DIR,
                            "size": info["size"], "mtime": info["mtime"]}
            elif path:
                items[i] = {"raw": raw, "path": path, "exists": False}
            else:
                items[i] = {"raw": raw, "exists": False}
    return {"items": [items[i] for i in range(len(paths))],
            "shell_fallback": _shell_fallback_active(conn)}


async def _open_via_exec(conn, token, base):
    """exec 通道打开：一次命令拿到 stat + 前 8KB，嗅探类型/编码。"""
    res = await _probe(conn, token, base, sniff=SNIFF_LEN)
    if not res["exists"]:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if res["type"] == shell_fs.TYPE_DIR:
        raise _http_err(400, "这是一个目录，请在终端中 cd 进入查看", "is_dir")
    if res["type"] != shell_fs.TYPE_FILE:
        raise _http_err(400, "不是普通文件，无法在线预览", "not_file")
    if not res["readable"]:
        # stat 能过、读被拒 = 文件属于别的账号（su 提权后的 root 文件）。
        # 必须转成可兜底的 HTTP 错误，直接 500 会让 shell 通道兜底永远走不到
        # （用户侧表现为「打开失败」）。
        raise _http_err(403, "当前身份无权读取该文件（可能需提权）",
                        "permission")
    p = _norm(res["path"])
    head = res["head"] or b""
    kind, mime = _classify(head, p)
    encoding, has_bom = "utf-8", False
    if kind == "text":
        # 默认解码字符集 = 当前会话字符集（_default_encoding）
        encoding, has_bom = _default_encoding(head, conn.encoding)
    size = res["size"]
    return {
        "path": p,
        "name": posixpath.basename(p),
        "size": size,
        "mtime": res["mtime"],
        "kind": kind,
        "mime": mime,
        "encoding": encoding,
        "session_encoding": conn.encoding or "utf-8",
        "has_bom": has_bom,
        "editable": kind == "text" and size <= EDIT_MAX_BYTES,
        "too_large": size > VIEW_MAX_BYTES,
    }


@router.post("/file/open")
async def open_file(req: OpenReq,
                    user: User = Depends(require_permission("terminal:use")),
                    db: AsyncSession = Depends(get_db)):
    """解析 + 嗅探单个文件，返回展示路由所需的全部元信息。"""
    conn = _get_conn(req.conn_id, user)
    token, base = _token_or_http(req.path, req.cwd)
    if _shell_fetch_enabled() and getattr(conn, "shell_switched", False):
        # 会话已提权（su / sudo -i / 进容器）：登录用户身份看不到当前 shell
        # 的世界，直接走 shell 通道（C1 exec → C2 PTY），只读。
        meta = await _shell_open(conn, req)
    else:
        try:
            meta = await _open_via_exec(conn, token, base)
        except HTTPException as e:
            # exec 打不开（提权文件 / 容器内文件 / 通道故障）→ shell 通道兜底
            # （方案 C，只读）。目录/超大/未开启预览等不兜底。
            if e.status_code not in (403, 404, 422, 502) \
                    or not _shell_fetch_enabled():
                raise
            meta = await _shell_open(conn, req)
    await audit(db, user.username, "terminal.file.open", "terminal_file",
                None, {"conn": conn.conn_id[:8], "host": conn.host,
                       "path": meta["path"], "size": meta["size"],
                       "via": meta.get("via", "exec")})
    await db.commit()
    return meta


@router.post("/file/read")
async def read_file(req: ReadReq,
                    user: User = Depends(require_permission("terminal:use"))):
    """读小文件全文（≤2MB）供 Monaco 编辑。超限回 413（前端转查看器）。"""
    conn = _get_conn(req.conn_id, user)
    token, base = _token_or_http(req.path, req.cwd)
    if _shell_fetch_enabled() and getattr(conn, "shell_switched", False):
        # 提权会话：登录用户身份读不到，直接交给当前 shell（C2 PTY，只读）
        data = await _pty_payload(conn, token)
        p, size, mtime = token, len(data), 0
    else:
        info = await _probe(conn, token, base)
        if not info["exists"]:
            raise _http_err(404, "文件不存在或无权访问", "not_found")
        if info["type"] == shell_fs.TYPE_DIR:
            raise _http_err(400, "这是一个目录，请在终端中 cd 进入查看",
                            "is_dir")
        if info["type"] != shell_fs.TYPE_FILE:
            raise _http_err(404, "文件不存在或无权访问", "not_found")
        if info["size"] > EDIT_MAX_BYTES:
            raise _http_err(413, "文件超过 2 MB，已切换为大文件查看模式",
                            "too_large")
        if not info["readable"]:
            raise _http_err(403, "当前身份无权读取该文件（可能需提权）",
                            "permission")
        cmd = shell_fs.build_read_command(token, base, EDIT_MAX_BYTES)
        out = await _exec(conn, cmd, _b64_cap(EDIT_MAX_BYTES) + 8192, 30)
        res = shell_fs.parse_fs_output(out)
        if not res.get("ok"):
            _fail(res)
        if res["data"] is None:
            raise _http_err(502, "远端未返回文件内容（可能缺少 base64 命令）",
                            "exec")
        data = res["data"]
        if not data and info["size"] > 0:
            raise _http_err(502, "远端返回空载荷（可能缺少 base64 命令）",
                            "exec")
        if len(data) < info["size"]:
            raise _http_err(413, "文件超过 2 MB，已切换为大文件查看模式",
                            "too_large")
        p, size, mtime = _norm(res["path"]), info["size"], info["mtime"]

    if req.encoding:
        # 用户指定字符集：强制重解码（切换字符集场景）
        encoding = (req.encoding or "utf-8").strip().lower()
        text, lossy, has_bom = _decode_forced(data, encoding)
    else:
        encoding, has_bom = _default_encoding(data[:SNIFF_LEN], conn.encoding)
        body = data[3:] if has_bom else data
        text, lossy = _decode_bytes(body, encoding)
    return {
        "path": p, "content": text, "encoding": encoding,
        "has_bom": has_bom, "lossy": lossy,
        "size": size, "mtime": mtime,
    }


@router.post("/file/write")
async def write_file(req: WriteReq,
                     user: User = Depends(require_permission("terminal:use")),
                     db: AsyncSession = Depends(get_db)):
    """写回远端文件：走 exec 通道（不碰用户 PTY）。

    远端一条命令完成：readlink -f 解析软链 → 写同目录临时文件（trap 兜底
    清理）→ 用 stat/chmod/chown 还原原文件 mode 与属主 → mv -f 原子替换。
    载荷 base64 走 exec 通道 stdin，不进命令行、不进远端 history。
    """
    conn = _get_conn(req.conn_id, user)
    if len(req.content.encode("utf-8", "ignore")) > EDIT_MAX_BYTES * 2:
        raise _http_err(413, "内容过大，拒绝写入", "too_large")

    raw = _clean_token(req.path)
    err = shell_fetch.validate_token(raw)
    if err:
        raise _http_err(422, err, "bad_path")
    if not raw.startswith("/") and not raw.startswith("~"):
        raise _http_err(
            422, "无法确定文件所在目录（尚未获取到当前目录），请使用绝对路径",
            "no_cwd")
    encoding = req.encoding or "utf-8"
    try:
        data = req.content.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        raise _http_err(
            422, "内容含「%s」编码无法表示的字符，不能按原编码保存" % encoding,
            "encode")
    if req.has_bom:
        data = codecs.BOM_UTF8 + data
    payload = base64.b64encode(data)

    async def _attempt(sudo):
        cmd = shell_write.build_write_command(raw, req.expect_mtime, sudo=sudo)
        out, status = await _run(_exec_write, conn, cmd, payload, 60)
        return shell_write.parse_write_output(out, status)

    res = await _attempt(False)
    # 权限不足（目录/文件不可写）且会话已提权（su / sudo -i）时，用 sudo -n
    # 再试一次；仍失败就明确报错，**不回落 PTY 注入写**（那会把命令打进用户
    # 正在用的 shell，破坏性不可控）。
    if not res.get("ok") and res.get("code") in ("write_failed", "replace_failed") \
            and getattr(conn, "shell_switched", False):
        res2 = await _attempt(True)
        if res2.get("ok"):
            res = res2
        else:
            raise _http_err(
                403, "当前身份无权写入该文件（%s）；已尝试 sudo -n 仍失败，"
                     "请在终端里用 sudo 编辑或调整权限后重试" % res.get("detail"),
                "write")
    if not res.get("ok"):
        code = res.get("code")
        if code == "conflict":
            if res.get("detail") == "missing":
                raise _http_err(
                    409, "文件已在服务器上被删除，保存前请先重新加载", "conflict")
            raise _http_err(
                409, "文件已在服务器上被修改（他人或其它进程写入），"
                     "可选择覆盖或先重新加载", "conflict")
        if code == "no_cwd":
            raise _http_err(422, "请使用绝对路径或 ~ 开头的路径", "no_cwd")
        if code in ("write_failed", "replace_failed"):
            raise _http_err(
                403 if "denied" in (res.get("detail") or "").lower() else 502,
                "写入失败（%s）：目标目录不可写、磁盘已满或缺少 base64 命令"
                % code, "write")
        raise _http_err(502, "远程写回失败：%s" % (res.get("detail") or "未知错误"),
                        "write")

    result = {"ok": True, "size": res.get("size") or 0,
              "mtime": res.get("mtime") or 0}
    await audit(db, user.username, "terminal.file.save", "terminal_file",
                None, {"conn": conn.conn_id[:8], "host": conn.host,
                       "path": req.path, "size": result.get("size")})
    await db.commit()
    return result


@router.post("/file/meta")
async def file_meta(req: MetaReq,
                    user: User = Depends(require_permission("terminal:use"))):
    """大文件元信息：大小/编码 + wc -l 总行数（一条 exec 命令，秒回）。"""
    conn = _get_conn(req.conn_id, user)
    token, base = _token_or_http(req.path, req.cwd)
    res = await _probe(conn, token, base, sniff=SNIFF_LEN, with_wc=True,
                       timeout=30)
    if not res["exists"] or res["type"] != shell_fs.TYPE_FILE:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if not res["readable"]:
        raise _http_err(403, "当前身份无权读取该文件（可能需提权）", "permission")
    encoding, _bom = _default_encoding(res["head"] or b"", conn.encoding)
    return {
        "path": _norm(res["path"]), "size": res["size"],
        "mtime": res["mtime"],
        "encoding": encoding, "total_lines": res["total_lines"],
    }


@router.post("/file/lines")
async def file_lines(req: LinesReq,
                     user: User = Depends(require_permission("terminal:use"))):
    """按行区间读取（虚拟滚动查看器）：sed -n 'a,bp;bq' + wc -l 总行数。"""
    conn = _get_conn(req.conn_id, user)
    token, base = _token_or_http(req.path, "")
    cached = _cached_total(conn, token)
    cmd = shell_fs.build_lines_command(token, base, req.start_line, req.count,
                                       LINES_REGION_MAX, sniff=SNIFF_LEN,
                                       with_wc=cached is None)
    out = await _exec(conn, cmd, _b64_cap(LINES_REGION_MAX + SNIFF_LEN) + 8192,
                      60)
    res = shell_fs.parse_fs_output(out)
    if not res.get("ok"):
        _fail(res)
    if not res["exists"] or res["type"] != shell_fs.TYPE_FILE:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if res["size"] > VIEW_MAX_BYTES:
        raise _http_err(413, "文件超过 500 MB，不支持在线预览", "too_large")
    if not res["readable"]:
        raise _http_err(403, "当前身份无权读取该文件（可能需提权）", "permission")
    if res["lines"] is None:
        raise _http_err(502, "远端未返回行区间内容（可能缺少 sed/base64）",
                        "exec")
    total = _resolve_total(conn, token, res, cached)
    enc = req.encoding or _default_encoding(res["head"] or b"", conn.encoding)[0]
    raw = res["lines"]
    if raw.endswith(b"\n"):
        raw = raw[:-1]  # 末行自带的换行符不算空行
    parts = raw.split(b"\n") if raw else []
    out_lines = []
    for i, chunk in enumerate(parts):
        if chunk.endswith(b"\r"):
            chunk = chunk[:-1]
        text, _lossy = _decode_bytes(chunk, enc)
        out_lines.append({"n": req.start_line + i, "t": text[:LINE_DISPLAY_MAX]})
    eof = len(parts) < req.count or (
        total is not None and req.start_line + len(parts) - 1 >= total)
    return {"lines": out_lines, "start_line": req.start_line, "eof": eof,
            "total_lines": total, "encoding": enc, "size": res["size"]}


@router.post("/file/search")
async def file_search(req: SearchReq,
                      user: User = Depends(require_permission("terminal:use"))):
    """远程 grep -n 搜索（不下载内容）。默认固定串，可选 ERE 正则。"""
    conn = _get_conn(req.conn_id, user)
    query = (req.query or "")
    if not query.strip():
        raise _http_err(422, "搜索内容为空", "bad_query")
    token, base = _token_or_http(req.path, req.cwd)
    cmd = shell_fs.build_search_command(token, base, query, req.regex,
                                        req.ignore_case, SEARCH_MAX_HITS,
                                        sniff=SNIFF_LEN)
    out = await _exec(conn, cmd,
                      SEARCH_MAX_BYTES + _b64_cap(SNIFF_LEN) + 8192, 60)
    res = shell_fs.parse_fs_output(out)
    if not res.get("ok"):
        _fail(res)
    if not res["exists"] or res["type"] != shell_fs.TYPE_FILE:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if not res["readable"]:
        raise _http_err(403, "当前身份无权读取该文件（可能需提权）", "permission")
    if res["hits"] is None:
        raise _http_err(502, "远端未返回搜索标记（可能缺少 grep 命令）", "exec")
    # grep 无命中时退出码为 1（不是失败）；其它退出码 = 命令没跑起来
    rc = res["hits_rc"]
    if rc is not None and rc not in (0, 1):
        raise _http_err(502, "远程搜索命令失败（退出码 %s）" % rc, "exec")
    truncated = res["hits_truncated"]
    if truncated and not res["hits"]:
        raise _http_err(502, "远程搜索输出被截断且未收到结束标记", "exec")
    encoding = req.encoding or _default_encoding(res["head"] or b"",
                                                 conn.encoding)[0]
    hits = []
    for raw_line in res["hits"].split(b"\n"):
        if not raw_line:
            continue
        sep = raw_line.find(b":")
        if sep <= 0:
            continue
        try:
            lineno = int(raw_line[:sep])
        except ValueError:
            continue
        text, _lossy = _decode_bytes(raw_line[sep + 1:], encoding)
        hits.append({"line": lineno, "text": text[:500]})
    if len(hits) >= SEARCH_MAX_HITS:
        hits = hits[:SEARCH_MAX_HITS - 1]
        truncated = True
    return {"hits": hits, "truncated": truncated,
            "path": _norm(res["path"]), "encoding": encoding}


@router.post("/file/tail")
async def file_tail(req: TailReq,
                    user: User = Depends(require_permission("terminal:use"))):
    """读末尾 N 行（exec tail，瞬间返回）+ wc -l 总行数，跳末尾/跟随用。"""
    conn = _get_conn(req.conn_id, user)
    token, base = _token_or_http(req.path, req.cwd)
    cached = _cached_total(conn, token)
    cmd = shell_fs.build_tail_command(token, base, req.lines, EXEC_MAX_BYTES,
                                      sniff=SNIFF_LEN, with_wc=cached is None)
    out = await _exec(conn, cmd, _b64_cap(EXEC_MAX_BYTES + SNIFF_LEN) + 8192,
                      30)
    res = shell_fs.parse_fs_output(out)
    if not res.get("ok"):
        _fail(res)
    if not res["exists"] or res["type"] != shell_fs.TYPE_FILE:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if not res["readable"]:
        raise _http_err(403, "当前身份无权读取该文件（可能需提权）", "permission")
    if res["tail"] is None:
        raise _http_err(502, "远端未返回末尾内容（可能缺少 tail/base64）",
                        "exec")
    total = _resolve_total(conn, token, res, cached)
    encoding = req.encoding or _default_encoding(res["head"] or b"",
                                                 conn.encoding)[0]
    text, _lossy = _decode_bytes(res["tail"], encoding)
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # tail 输出末尾换行
    start = max(1, total - len(lines) + 1) if total is not None else None
    return {
        "path": _norm(res["path"]),
        "lines": [{"n": (start + i) if start else None,
                   "t": ln[:LINE_DISPLAY_MAX]}
                  for i, ln in enumerate(lines)],
        "total_lines": total, "start_line": start,
        "encoding": encoding,
    }


@router.post("/file/download")
async def download_file(req: DownloadReq,
                        user: User = Depends(require_permission("terminal:use")),
                        db: AsyncSession = Depends(get_db)):
    """流式下载（exec 通道 base64 流边收边解 → octet-stream 直通传输加密中间件）。"""
    conn = _get_conn(req.conn_id, user)
    token, base = _token_or_http(req.path, req.cwd)
    info = await _probe(conn, token, base, timeout=20)
    if not info["exists"]:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if info["type"] == shell_fs.TYPE_DIR:
        raise _http_err(400, "目录不支持下载", "is_dir")
    if info["type"] != shell_fs.TYPE_FILE:
        raise _http_err(404, "文件不存在或无权访问", "not_found")
    if info["size"] > DOWNLOAD_MAX_BYTES:
        raise _http_err(413, "文件超过下载上限（10 GB）", "too_large")
    if not info["readable"]:
        raise _http_err(403, "当前身份无权下载该文件（可能需提权）", "permission")
    path = _norm(info["path"])
    size = info["size"]
    cmd = shell_fs.build_download_command(token, base)

    def gen():
        for chunk in _exec_stream(conn, cmd):
            yield chunk

    name = posixpath.basename(path).encode("utf-8", "replace")
    headers = {
        "Content-Type": "application/octet-stream",
        "X-Download-Name": name.decode("latin-1", "replace"),
    }
    if size:
        headers["X-Download-Size"] = str(size)
    await audit(db, user.username, "terminal.file.download", "terminal_file",
                None, {"conn": conn.conn_id[:8], "host": conn.host,
                       "path": path, "size": size})
    await db.commit()
    return StreamingResponse(gen(), headers=headers)
