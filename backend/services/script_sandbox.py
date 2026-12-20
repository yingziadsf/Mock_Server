"""脚本沙箱执行器：基于 RestrictedPython，支持每条规则独立的安全策略。

脚本格式规范（标准 Python）：
脚本必须定义入口函数，系统在执行后调用该函数：
    def handle(request):            # 仅读取请求、返回变量 dict
        ...
        return {"key": value}
或
    def handle(request, response):  # 需要自定义状态码/响应头/响应体时
        response["status_code"] = 200
        response["body"] = {...}
        return {"key": value}       # 可选，用于响应模板变量替换
未定义 handle 入口函数的脚本将报错。

脚本中可以直接使用 print(...)：输出会被逐行捕获，随接口调用日志入库，
可在「请求监控 → 请求详情 → 脚本 print 输出」中查看。

沙箱策略项（sandbox_config）：
- allow_import: 是否允许 import（开启后按 import_mode 三种模式控制允许范围）
- import_mode: 导入模式（allow_import 开启后生效）
    * whitelist —— 白名单模式：仅允许内置安全白名单模块（json/math/random/datetime 等）
    * stdlib    —— 标准库模式：允许常用安全标准库（subprocess/ctypes/importlib 等
                   系统交互与动态加载类模块始终禁止）
    * custom    —— 自定义模式：白名单模块 + 常用安全标准库 + 用户选中的第三方包
                   （见 custom_packages，含上传包与系统已安装包 sys::）
- custom_packages: 自定义模式下选中的上传包文件名列表（包仓库 data/packages/，
                   上传入口见 api/scripts.py）
- allow_filesystem: 是否允许文件系统操作（open / os / shutil 等）
- fs_allowed_dir: 文件系统操作根目录（allow_filesystem=True 时必填）。
    配置后脚本中的文件读写仅允许在该目录内进行，越界访问抛 PermissionError
    （覆盖 builtins open、io.open、pathlib 的 IO 方法、os/shutil/tempfile 的
    路径型函数；详见下方「文件系统目录限制」注释）
- allow_network: 是否允许网络请求（urllib / socket / http 等）
- allow_blacklist_functions: 是否允许黑名单函数（eval / exec / compile 等）
- allow_memory_monitor: 是否监控脚本内存使用（tracemalloc 采样）
- allow_thread_isolation: 是否在独立线程中执行（守护线程 + 超时 join）
- timeout: 执行超时秒数
"""
import ast
import asyncio
import functools
import io
import json
import logging
import operator
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional, Set

import RestrictedPython
from RestrictedPython.Eval import default_guarded_getiter
from RestrictedPython.Guards import safer_getattr

logger = logging.getLogger("script_sandbox")

from core.config import DATA_DIR
from services import parse_helper, soap_helper

# ──────────────────────────────────────────────────────────────────
# 自定义第三方包仓库
#
# 上传的 .whl 在上传时解压到 data/packages/<包名>/，.py 单文件直接存放。
# 目录常驻执行进程 sys.path（见下方 ensure_package_paths：模块级生效，
# 子进程 worker 同样覆盖），因此物理上可导入；
# 导入权限由 _guarded_import 按规则的 custom_packages 白名单控制，
# 未被规则选中的包无法通过沙箱导入。
# ──────────────────────────────────────────────────────────────────
PACKAGE_DIR = DATA_DIR / "packages"
PACKAGE_META_FILE = PACKAGE_DIR / "packages.json"

# data/packages 必须常驻本进程 sys.path —— custom 模式的 .py / .whl 包靠它才能 import。
# main.py 的 lifespan 只覆盖主进程；而脚本的真实执行默认走 script_worker.py 子进程
# （方案 D），子进程刻意不加载 main.py，因此那条 lifespan 追加到不了 worker。
# 缺这段会出现「包已上传、规则已选中、run 仍报 No module named 'xxx'」。
# 注意 .whl 解压形态是 packages/<dist-name>/<包目录>，多一层，所以解压根也要入
# sys.path，只加 packages 本身对 whl 包无效。
def ensure_package_paths() -> None:
    """把包仓库根目录与每个 whl 解压根加入 sys.path（幂等，可用重复调用）。

    - packages/ 本身：上传的 .py 单文件直接在这里；
    - packages/<dist>/：.whl 解压根（见 api/scripts.py 上传逻辑）。
    用 append（非 insert(0)）避免同名文件顶掉标准库；realpath 比较防大小写 /
    相对路径造成的重复条目（Windows）。"""
    cands = [PACKAGE_DIR]
    try:
        for entry in PACKAGE_DIR.iterdir():
            if entry.is_dir() and entry.name not in ("__pycache__",):
                cands.append(entry)
    except OSError:
        pass
    known = set()
    for p in sys.path:
        try:
            known.add(os.path.realpath(p or os.getcwd()))
        except OSError:
            continue
    for d in cands:
        real = os.path.realpath(str(d))
        if real not in known:
            sys.path.append(str(d))
            known.add(real)


ensure_package_paths()


def purge_package_modules(modules: Optional[List[str]] = None,
                          dist_dir=None) -> None:
    """删除包后清理本进程的导入缓存与残留 sys.path 条目。

    只对同进程路径（子进程不可用时的线程池回退）有意义：子进程每次新起进程，
    天然从磁盘重读。不清理的话，删包 / 重传同名包后同进程仍会用旧模块，
    表现为「包已经删了还能 import」「改了代码没生效」。"""
    names = {str(m).split(".")[0] for m in (modules or []) if m}
    for name in list(sys.modules.keys()):
        if name.split(".")[0] in names:
            sys.modules.pop(name, None)
    if dist_dir is not None:
        real = os.path.realpath(str(dist_dir))
        if not os.path.isdir(real):
            sys.path[:] = [p for p in sys.path
                           if os.path.realpath(p or os.getcwd()) != real]

# 白名单模式：始终允许的安全标准库模块
SAFE_MODULES = {
    "json", "math", "random", "datetime", "re", "time", "uuid",
    "hashlib", "collections", "itertools", "functools", "statistics", "decimal",
}

# 白名单分类展示（GET /scripts/sandbox-info 的数据源，驱动前端问号提示）
SAFE_MODULES_CATEGORIES = [
    {"category": "数据与序列化", "modules": ["json", "collections", "decimal", "statistics"]},
    {"category": "数学与随机", "modules": ["math", "random"]},
    {"category": "日期与时间", "modules": ["datetime", "time"]},
    {"category": "文本与摘要", "modules": ["re", "hashlib"]},
    {"category": "函数与迭代工具", "modules": ["functools", "itertools"]},
    {"category": "唯一标识", "modules": ["uuid"]},
]

# 标准库模式：允许的常用安全标准库（与 SAFE_MODULES 取并集生效）。
# 刻意排除系统交互 / 动态加载 / 序列化逃逸类模块：
#   subprocess、ctypes、importlib、sys、builtins、pickle、shelve、sqlite3、
#   threading、multiprocessing、logging、code、pdb、site、runpy 等；
# 这些模块在任何导入模式下都禁止。文件系统与网络模块（os/shutil/io 与
# urllib/socket/http 等）仍分别受 allow_filesystem / allow_network 控制。
STDLIB_MODULES = {
    "abc", "array", "base64", "binascii", "bisect", "bz2", "calendar",
    "cmath", "codecs", "configparser", "contextlib", "copy", "dataclasses",
    "difflib", "email", "enum", "fractions", "gettext", "gzip", "heapq",
    "hmac", "html", "inspect", "keyword", "locale", "lzma", "numbers",
    "operator", "pprint", "quopri", "reprlib", "secrets", "string", "struct",
    "textwrap", "traceback", "types", "typing", "unicodedata",
    "weakref", "xml", "zlib",
}

# 文件系统相关模块（需 allow_filesystem；配置 fs_allowed_dir 后受目录限制保护）
FS_MODULES = {"os", "shutil", "pathlib", "io", "csv", "tempfile"}
# 网络相关模块（需 allow_network + allow_import）
NET_MODULES = {"urllib", "socket", "http", "http.client", "ftplib", "smtplib"}

BLACKLIST_FUNCTIONS = ["eval", "exec", "compile", "globals", "locals", "input"]

IMPORT_MODES = ("whitelist", "stdlib", "custom")

DEFAULT_SANDBOX_CONFIG = {
    "allow_import": False,
    "import_mode": "whitelist",
    "custom_packages": [],
    "allow_filesystem": False,
    "fs_allowed_dir": "",
    "allow_network": False,
    "allow_blacklist_functions": False,
    "allow_memory_monitor": True,
    "allow_thread_isolation": True,
    "timeout": 5,
}

# 内存监控上限（tracemalloc 追踪到的分配峰值，100MB）
MEMORY_LIMIT_BYTES = 100 * 1024 * 1024

# S16: tracemalloc 是进程级全局态，并发脚本同时 start/stop 会互踩。
# allow_memory_monitor=True 的执行持锁串行（并发脚本排队）。
_tracemalloc_lock = threading.Lock()


def merge_sandbox_config(config: Optional[dict]) -> dict:
    merged = dict(DEFAULT_SANDBOX_CONFIG)
    if isinstance(config, dict):
        for k, v in config.items():
            if k in merged:
                merged[k] = v
    # timeout 范围限制 1~60
    try:
        merged["timeout"] = max(1, min(60, int(merged["timeout"])))
    except (TypeError, ValueError):
        merged["timeout"] = 5
    # 新字段兜底：导入模式合法值 / 包名列表 / 目录字符串
    if merged["import_mode"] not in IMPORT_MODES:
        merged["import_mode"] = "whitelist"
    if not isinstance(merged["custom_packages"], list):
        merged["custom_packages"] = []
    else:
        merged["custom_packages"] = [str(p) for p in merged["custom_packages"] if isinstance(p, str)]
    if not isinstance(merged["fs_allowed_dir"], str):
        merged["fs_allowed_dir"] = ""
    return merged


# ════════════════════════════════════════════════════════════════
# 自定义第三方包仓库 meta
# ════════════════════════════════════════════════════════════════

def load_package_meta() -> dict:
    """读取 data/packages/packages.json；文件缺失或损坏时返回空 dict。"""
    try:
        if PACKAGE_META_FILE.exists():
            data = json.loads(PACKAGE_META_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def save_package_meta(meta: dict) -> None:
    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    PACKAGE_META_FILE.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _system_top_modules(dist_name: str) -> Set[str]:
    """解析当前 Python 环境已安装发行版（sys:: 包）的顶层导入名。

    发行名（PyYAML / python-dateutil）与导入名（yaml / dateutil）普遍不一致，
    解析优先级：top_level.txt > 分发文件清单顶层名 > 发行名归一化
    （中划线转下划线）。importlib.metadata 为 3.8+ 标准库，3.7 回退
    pkg_resources；两者都不可用/解析失败时退化为发行名归一化。"""
    mods = set()  # type: Set[str]
    top_text = None  # type: Optional[str]
    files = None  # type: Optional[List[str]]
    variants = [dist_name, dist_name.replace("-", "_"), dist_name.replace("_", "-")]
    try:
        from importlib.metadata import distribution as _dist
        d = None
        for v in variants:
            try:
                d = _dist(v)
                break
            except Exception:
                continue
        if d is not None:
            try:
                top_text = d.read_text("top_level.txt")
            except Exception:
                top_text = None
            try:
                files = [str(f) for f in (d.files or [])]
            except Exception:
                files = None
    except Exception:
        pass
    if top_text is None and files is None:
        try:
            import pkg_resources
            d = pkg_resources.get_distribution(dist_name)
            try:
                if d.has_metadata("top_level.txt"):
                    top_text = d.get_metadata("top_level.txt")
            except Exception:
                top_text = None
        except Exception:
            pass
    if top_text:
        for ln in top_text.splitlines():
            ln = ln.strip()
            if ln:
                mods.add(ln.split(".")[0])
        if mods:
            return mods
    if files:
        for f in files:
            seg = f.replace("\\", "/").split("/")[0]
            if not seg or seg.endswith((".dist-info", ".egg-info")):
                continue
            if seg.endswith(".py"):
                seg = seg[:-3]
            if seg and seg != "__pycache__" and not seg.startswith("_"):
                mods.add(seg)
    if not mods:
        mods.add(dist_name.replace("-", "_"))
    return mods


def custom_modules_for(filenames: Optional[List[str]]) -> Set[str]:
    """把规则选中的包文件名解析为可导入的顶层模块名集合。

    上传包取 packages.json 的 modules（上传时从 top_level.txt/包内容推断）；
    系统已安装包（sys:: 前缀）不在包仓库 meta 中，须从运行环境的分发
    元数据解析顶层导入名——否则「选择的包名与导入名不一致」（如选
    python-dateutil 而 import dateutil）会被误拦。"""
    modules = set()
    meta = load_package_meta()
    for name in filenames or []:
        if not isinstance(name, str):
            continue
        if name.startswith("sys::"):
            modules |= _system_top_modules(name[5:])
            continue
        info = meta.get(name)
        if isinstance(info, dict):
            for m in info.get("modules") or []:
                modules.add(str(m).split(".")[0])
    return modules


# ════════════════════════════════════════════════════════════════
# 文件系统目录限制
#
# Python 3.7 没有 sys.addaudithook（3.8+ 才有），无法在解释器层拦截
# 全部文件事件，因此目录限制采用多层拦截，仅在「沙箱脚本执行期间」
# 通过 thread-local 标志激活，不影响主服务自身的文件操作：
#
#   1) builtins open：_build_globals 注入受限版本（脚本直接调 open()）；
#   2) io.open 模块属性补丁：pathlib（3.12+）等模块内部经由 io.open 的
#      读写会被拦住；
#   3) pathlib._NormalAccessor 补丁（3.7~3.11 的 pathlib 在模块加载时把
#      io.open/os.stat 等绑定为类属性，补丁需打在类上）；
#   4) os / shutil / tempfile / io 以代理模块注入 _guarded_import：代理
#      默认拒绝（allowlist），路径型函数（remove/rename/mkdir/...）逐一
#      校验，tempfile 强制落盘目录，io 的 FileIO/open/open_code 纳入守卫。
#
# importlib 加载模块使用 C 层 _io.FileIO，不经过以上任何一层，
# 因此脚本 import 自定义包不会被目录限制误拦。
# ════════════════════════════════════════════════════════════════

_fs_tls = threading.local()
_orig_io_open = io.open
_io_open_patched = False
_pathlib_patched = False


def _path_within(path, allowed_real: str) -> bool:
    try:
        real = os.path.realpath(str(path))
    except Exception:
        real = str(path)
    return real == allowed_real or real.startswith(allowed_real + os.sep)


def _fs_denied(path) -> PermissionError:
    return PermissionError(
        "沙箱策略限制：文件操作仅允许在配置目录 {} 内，拒绝访问 {}".format(
            getattr(_fs_tls, "fs_display", ""), path))


def _make_fs_guarded(real_func):
    """包装一个文件系统函数：沙箱线程激活期间校验全部路径参数。"""
    @functools.wraps(real_func)
    def wrapper(*args, **kwargs):
        allowed = getattr(_fs_tls, "fs_allowed_real", None)
        if allowed is not None:
            paths = [p for p in args
                     if isinstance(p, (str, bytes, os.PathLike))]
            if not paths:
                paths = [kwargs.get("path") or os.getcwd()]
            for p in paths:
                if not _path_within(p, allowed):
                    raise _fs_denied(p)
        return real_func(*args, **kwargs)
    return wrapper


def _make_open_guarded(real_open):
    """open 专用守卫：只校验首个参数（file/path），避免把 mode 字符串
    （'r'/'w' 等）误判为路径。用于 builtins open 与 io.open。"""
    @functools.wraps(real_open)
    def wrapper(file, mode="r", *args, **kwargs):
        allowed = getattr(_fs_tls, "fs_allowed_real", None)
        if allowed is not None and not _path_within(file, allowed):
            raise _fs_denied(file)
        return real_open(file, mode, *args, **kwargs)
    return wrapper


def _ensure_io_open_patch():
    """把 io.open 模块属性替换为受限版本（进程内只打一次，不可撤销；
    未激活线程直接透传原函数，开销仅一次 attribute 读取）。"""
    global _io_open_patched
    if not _io_open_patched:
        io.open = _make_open_guarded(_orig_io_open)
        _io_open_patched = True


def _ensure_pathlib_patch():
    """3.7~3.11 的 pathlib 在模块加载时把 io.open / os.* 绑定为
    _NormalAccessor 类属性，必须打在类上才能生效；3.12+ 重构后
    pathlib 内部改为即时查找 io.open，_ensure_io_open_patch 已覆盖。"""
    global _pathlib_patched
    if _pathlib_patched:
        return
    acc = getattr(pathlib, "_NormalAccessor", None)
    if acc is not None:
        for name in ("stat", "lstat", "unlink", "mkdir", "rmdir",
                     "rename", "replace", "chmod", "listdir", "scandir",
                     "symlink", "readlink", "truncate", "utime"):
            real = getattr(acc, name, None)
            if real is not None:
                setattr(acc, name, _make_fs_guarded(real))
        # open 走 io.open 模块查找（3.12+）或类属性绑定（3.7~3.11），
        # 类属性绑定时需用只查首参的守卫，避免把 mode 当路径。
        acc_open = getattr(acc, "open", None)
        if acc_open is not None:
            setattr(acc, "open", _make_open_guarded(acc_open))
    _pathlib_patched = True


def _activate_fs_limit(allowed_dir: str):
    _fs_tls.fs_allowed_real = os.path.realpath(allowed_dir)
    _fs_tls.fs_display = allowed_dir
    _ensure_io_open_patch()
    _ensure_pathlib_patch()


def _deactivate_fs_limit():
    _fs_tls.fs_allowed_real = None
    _fs_tls.fs_display = ""


class SandboxPolicyError(PermissionError):
    """沙箱策略拒绝访问。

    刻意不继承 AttributeError：RestrictedPython 的 safer_getattr 调
    getattr(obj, name, default=None)，会把 AttributeError 吞成默认值
    None（os.system 变成 None 再被调用才报 TypeError）。非
    AttributeError 异常可穿透 getattr 的默认值机制，让拒绝原因直达脚本。
    """


class _ModuleProxy(object):
    """模块代理：overrides 中的属性返回受限版本，其余仅放行 safe_attrs
    白名单（默认拒绝，不再透传真实模块 —— 防止 os.system/popen 等
    未包装函数经 __getattr__ 逃逸）。代理自身禁止写入。"""

    def __init__(self, module, overrides, safe_attrs=()):
        object.__setattr__(self, "_module", module)
        object.__setattr__(self, "_overrides", overrides)
        object.__setattr__(self, "_safe_attrs", frozenset(safe_attrs))

    def allows(self, name):
        """name 是否在放行集合内（overrides 或 safe_attrs）。"""
        overrides = object.__getattribute__(self, "_overrides")
        return (name in overrides or
                name in object.__getattribute__(self, "_safe_attrs"))

    def __getattr__(self, name):
        overrides = object.__getattribute__(self, "_overrides")
        if name in overrides:
            return overrides[name]
        if name in object.__getattribute__(self, "_safe_attrs"):
            return getattr(object.__getattribute__(self, "_module"), name)
        raise SandboxPolicyError("沙箱策略禁止访问模块属性: %s" % name)

    def __setattr__(self, name, value):
        raise SandboxPolicyError("沙箱策略禁止修改模块属性: %s" % name)


class FsGuard(object):
    """目录受限的 os / shutil / tempfile 代理模块工厂。

    路径校验统一读 thread-local 标志（沙箱执行期间激活），与
    io.open / pathlib 补丁使用同一套目录口径。
    """

    # os 中只校验一个路径参数的函数（第二个参数通常是 mode/flags 等非路径）
    _OS_ONE = ("chdir", "chmod", "chown", "listdir", "lstat", "makedirs",
               "mkdir", "readlink", "remove", "removedirs", "rmdir",
               "scandir", "stat", "truncate", "unlink", "utime", "walk")
    # os 中校验前两个路径参数的函数
    _OS_TWO = ("link", "rename", "replace", "symlink")
    # os 中放行的纯常量 / 字符串工具（无 IO 无执行能力）；os.system/
    # popen/exec*/spawn*/environ/fdopen 等一律不入白名单，默认拒绝。
    # os.path 经 safe_attrs 放行真实子模块（纯字符串运算）。
    _OS_SAFE_ATTRS = frozenset({
        "path", "sep", "altsep", "pathsep", "linesep", "devnull", "name",
        "curdir", "pardir", "F_OK", "R_OK", "W_OK", "X_OK",
        "O_RDONLY", "O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND",
        "SEEK_SET", "SEEK_CUR", "SEEK_END",
    })

    def __init__(self, allowed_dir: str):
        self.allowed_real = os.path.realpath(allowed_dir)

    # -- os 代理 --------------------------------------------------
    @staticmethod
    def _guard_os_call(real, path_count):
        @functools.wraps(real)
        def wrapper(*args, **kwargs):
            allowed = getattr(_fs_tls, "fs_allowed_real", None)
            if allowed is not None:
                paths = [p for p in args[:path_count]
                         if isinstance(p, (str, bytes, os.PathLike))]
                if not paths:
                    paths = [kwargs.get("path") or os.getcwd()]
                for p in paths:
                    if not _path_within(p, allowed):
                        raise _fs_denied(p)
            return real(*args, **kwargs)
        return wrapper

    @property
    def os_proxy(self):
        overrides = {}
        for fn in self._OS_ONE:
            if hasattr(os, fn):
                overrides[fn] = self._guard_os_call(getattr(os, fn), 1)
        for fn in self._OS_TWO:
            if hasattr(os, fn):
                overrides[fn] = self._guard_os_call(getattr(os, fn), 2)
        if hasattr(os, "open"):
            overrides["open"] = self._guard_os_call(os.open, 1)
        return _ModuleProxy(os, overrides, safe_attrs=self._OS_SAFE_ATTRS)

    # -- shutil 代理（默认拒绝，仅放行已包装的路径型函数）----------
    _SHUTIL_ONE = ("rmtree", "disk_usage", "make_archive", "unpack_archive")
    _SHUTIL_TWO = ("copy", "copy2", "copyfile", "copystat", "copytree",
                   "move", "chown")

    @property
    def shutil_proxy(self):
        overrides = {}
        for fn in self._SHUTIL_ONE:
            if hasattr(shutil, fn):
                overrides[fn] = self._guard_os_call(getattr(shutil, fn), 1)
        for fn in self._SHUTIL_TWO:
            if hasattr(shutil, fn):
                overrides[fn] = self._guard_os_call(getattr(shutil, fn), 2)
        return _ModuleProxy(shutil, overrides)

    # -- tempfile 代理：临时文件强制落在允许目录内（默认拒绝）------
    @property
    def tempfile_proxy(self):
        overrides = {}

        def _dir_forced(fn):
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                kwargs.setdefault("dir", self.allowed_real)
                return fn(*args, **kwargs)
            return wrapper

        for fn in ("mkdtemp", "mkstemp", "NamedTemporaryFile",
                   "TemporaryDirectory", "TemporaryFile",
                   "SpooledTemporaryFile"):
            real = getattr(tempfile, fn, None)
            if real is not None:
                overrides[fn] = _dir_forced(real)
        # gettempdir 返回的是路径而非句柄，直接指向允许目录
        overrides["gettempdir"] = lambda: self.allowed_real
        if hasattr(tempfile, "gettempdirb"):
            overrides["gettempdirb"] = lambda: os.fsencode(self.allowed_real)
        return _ModuleProxy(tempfile, overrides)

    # -- io 代理：文件类 API 全部纳入目录守卫（默认拒绝）----------
    _IO_SAFE_ATTRS = frozenset({
        "BytesIO", "StringIO", "TextIOWrapper", "BufferedReader",
        "BufferedWriter", "IncrementalNewlineDecoder", "DEFAULT_BUFFER_SIZE",
        "SEEK_SET", "SEEK_CUR", "SEEK_END",
    })

    @property
    def io_proxy(self):
        overrides = {}
        overrides["open"] = _make_open_guarded(_orig_io_open)
        open_code = getattr(io, "open_code", None)
        if open_code is not None:
            overrides["open_code"] = _make_open_guarded(open_code)
        # FileIO 用受限工厂函数而非类：防止 class F(io.FileIO) 子类化绕过。
        # 副作用是 isinstance(x, io.FileIO) 失效，脚本场景可接受。
        _real_fileio = io.FileIO

        def _fileio_factory(file, mode="r", *args, **kwargs):
            allowed = getattr(_fs_tls, "fs_allowed_real", None)
            if allowed is not None and not _path_within(file, allowed):
                raise _fs_denied(file)
            return _real_fileio(file, mode, *args, **kwargs)

        overrides["FileIO"] = _fileio_factory
        return _ModuleProxy(io, overrides, safe_attrs=self._IO_SAFE_ATTRS)


# ════════════════════════════════════════════════════════════════
# 沙箱执行
# ════════════════════════════════════════════════════════════════

def _friendly_write_guard():
    """属性赋值放行版 write guard（替代 RestrictedPython 默认 full_write_guard）。

    默认实现只放行 dict/list 与声明 _guarded_writes 的对象，其余对象做
    属性赋值（obj.attr = x）会抛 TypeError: attribute-less object
    (assign or del)，导致脚本无法对自定义类实例 / 第三方对象（如
    urllib 响应）赋属性 —— 真机部署后已实际踩到（v2.6 反馈）。

    放开理由：本沙箱模型下脚本可触达的对象均为脚本自身创建或系统注入
    （request/response 上下文），属性写不构成逃逸面；沙箱核心防线
    （导入 guard / 编译限制 / 内置白名单）不受影响。
    行为对齐：dict/list/_guarded_writes 放行基线不变；定义了
    __guarded_setattr__ / __guarded_delattr__ 的对象仍优先走受控路径。
    """
    safetypes = {dict, list}

    class Wrapper(object):
        def __init__(self, ob):
            # 绕过 __setattr__ 注入，避免递归
            self.__dict__['ob'] = ob

        def __setitem__(self, key, value):
            ob = self.__dict__['ob']
            try:
                f = getattr(ob, '__guarded_setitem__')
            except AttributeError:
                ob[key] = value  # 原生语义；不支持时由 Python 自然报 TypeError
                return
            f(key, value)

        def __delitem__(self, key):
            ob = self.__dict__['ob']
            try:
                f = getattr(ob, '__guarded_delitem__')
            except AttributeError:
                del ob[key]
                return
            f(key)

        def __setattr__(self, name, value):
            # S8：拒绝对下划线属性写入（__class__ / __getattribute__ / __dict__ 等），
            # 防止 obj.__class__ = Evil 做类型混淆逃逸；与 safer_getattr 读侧口径一致。
            if not isinstance(name, str) or name.startswith("_"):
                raise SandboxPolicyError(
                    "沙箱策略禁止写入属性: %r" % (name,))
            ob = self.__dict__['ob']
            try:
                f = getattr(ob, '__guarded_setattr__')
            except AttributeError:
                setattr(ob, name, value)
                return
            f(name, value)

        def __delattr__(self, name):
            if not isinstance(name, str) or name.startswith("_"):
                raise SandboxPolicyError(
                    "沙箱策略禁止删除属性: %r" % (name,))
            ob = self.__dict__['ob']
            try:
                f = getattr(ob, '__guarded_delattr__')
            except AttributeError:
                delattr(ob, name)
                return
            f(name)

    def guard(ob):
        # 简单类型 / 自管理写安全的对象不包 wrapper（与默认实现一致）
        if type(ob) in safetypes or hasattr(ob, '_guarded_writes'):
            return ob
        return Wrapper(ob)

    return guard


_FRIENDLY_WRITE_GUARD = _friendly_write_guard()


# 增强赋值（+= -= *= 等）编译钩子。
# RestrictedPython 把 `n += 1` 编译成 `n = _inplacevar_("+=", n, 1)`，
# 名字必须在 globals 里，否则运行时 NameError: name '_inplacevar_' is not defined。
# RP 6.x 的 Guards 自带同名函数，但 7.x/8.x 已移除、改由使用方提供；这里自己实现
# 一版，py3.7(RP 6.2) 与 py3.13(RP 8.5) 行为一致。运算符表与 CPython 语义对齐：
# list 的 += 走 iadd（原地扩展），不可变类型返回新对象。
_INPLACE_OPS = {
    "+=": operator.iadd,
    "-=": operator.isub,
    "*=": operator.imul,
    "/=": operator.itruediv,
    "//=": operator.ifloordiv,
    "%=": operator.imod,
    "**=": operator.ipow,
    "<<=": operator.ilshift,
    ">>=": operator.irshift,
    "&=": operator.iand,
    "|=": operator.ior,
    "^=": operator.ixor,
}


def _inplacevar_(op, x, y):
    try:
        return _INPLACE_OPS[op](x, y)
    except KeyError:
        raise TypeError("不支持的增强赋值运算符：%s" % op)


def _build_globals(cfg: dict, request_ctx: dict, response_ctx: dict, print_buffer: list):
    builtins = {}
    builtins.update(RestrictedPython.safe_builtins)
    builtins.update(RestrictedPython.utility_builtins)

    if cfg["allow_blacklist_functions"]:
        for name in BLACKLIST_FUNCTIONS:
            builtins[name] = eval(name)  # noqa: S307 - 用户显式开启

    fs_dir = ""
    if cfg["allow_filesystem"]:
        fs_dir = (cfg.get("fs_allowed_dir") or "").strip()
        # 未配置目录时退化为旧版行为（不限目录）；新保存的规则由
        # API 层强制要求填写目录，这里只是存量规则兼容。
        builtins["open"] = _make_open_guarded(_orig_io_open) if fs_dir else open
    fs_guard = FsGuard(fs_dir) if fs_dir else None

    if cfg["allow_import"]:
        import_mode = cfg.get("import_mode") or "whitelist"
        custom_modules = custom_modules_for(cfg.get("custom_packages")) \
            if import_mode == "custom" else set()

        def _guarded_import(name, *args, **kwargs):
            root = name.split(".")[0]

            if root in FS_MODULES:
                if not cfg["allow_filesystem"]:
                    raise ImportError(
                        "沙箱策略禁止导入模块: %s（文件系统模块需先开启「允许文件系统操作」）" % name)
                # 注意：_io 不在 FS_MODULES / 任何白名单中，始终禁止导入
                # （importlib 走 C 层 _io.FileIO，不经此路径，不受影响）。
                if fs_guard is not None and root in ("os", "shutil", "tempfile", "io"):
                    # __import__(name, globals, locals, fromlist, level)
                    # → def _guarded_import(name, *args)：fromlist 在 args[2]
                    # （此前误取 args[3]=level，fromlist 预检从未生效）。
                    fromlist = kwargs.get("fromlist")
                    if fromlist is None and len(args) >= 3:
                        cand = args[2]
                        if isinstance(cand, (tuple, list)):
                            fromlist = cand
                    if name == "os.path" and fromlist:
                        return __import__(name, *args, **kwargs)
                    if root == "os":
                        proxy = fs_guard.os_proxy
                    elif root == "shutil":
                        proxy = fs_guard.shutil_proxy
                    elif root == "io":
                        proxy = fs_guard.io_proxy
                    else:
                        proxy = fs_guard.tempfile_proxy
                    # from X import y 预检：被拒属性直接 ImportError，
                    # 与计划验收口径一致（否则 IMPORT_FROM 会把策略异常
                    # 原样抛出而非 ImportError）。
                    if fromlist:
                        for attr in fromlist:
                            if attr == "*":
                                continue
                            if not proxy.allows(attr):
                                raise ImportError(
                                    "沙箱策略禁止导入: from %s import %s"
                                    "（禁止访问模块属性）" % (name, attr))
                    return proxy
                return __import__(name, *args, **kwargs)
            if root in NET_MODULES:
                if not cfg["allow_network"]:
                    raise ImportError(
                        "沙箱策略禁止导入模块: %s（网络模块需先开启「允许网络请求」）" % name)
                return __import__(name, *args, **kwargs)

            if import_mode == "whitelist":
                if root not in SAFE_MODULES:
                    raise ImportError(
                        "沙箱策略禁止导入模块: %s（当前为白名单模式，仅允许白名单模块；"
                        "如需标准库或第三方包请切换导入模式）" % name)
            elif import_mode == "stdlib":
                if root not in STDLIB_MODULES and root not in SAFE_MODULES:
                    raise ImportError(
                        "沙箱策略禁止导入模块: %s（当前为标准库模式，仅允许常用安全标准库，"
                        "subprocess/ctypes 等系统交互模块始终禁止；"
                        "第三方包请用自定义模式上传）" % name)
            elif import_mode == "custom":
                if (root not in SAFE_MODULES and root not in STDLIB_MODULES
                        and root not in custom_modules):
                    raise ImportError(
                        "沙箱策略禁止导入模块: %s（当前为自定义模式，仅允许白名单模块、"
                        "常用安全标准库与已上传并选中的第三方包）" % name)
            return __import__(name, *args, **kwargs)

        builtins["__import__"] = _guarded_import
    else:
        def _blocked_import(name, *args, **kwargs):
            raise ImportError(f"沙箱策略禁止导入模块: {name}（可在沙箱策略中开启「允许导入模块」）")

        builtins["__import__"] = _blocked_import

    def _safe_print(*args, **kwargs):
        sep = kwargs.get("sep", " ")
        print_buffer.append(sep.join(str(a) for a in args))

    builtins["print"] = _safe_print

    # safe_builtins 的 setattr/delattr 用默认 full_write_guard 包装，
    # 脚本显式调用时同样会拋 attribute-less；替换为 friendly 版统一行为。
    # S8：这里同样过滤下划线属性（双保险，Wrapper 内也会拦）。
    def _friendly_setattr(ob, name, value):
        if not isinstance(name, str) or name.startswith("_"):
            raise SandboxPolicyError("沙箱策略禁止写入属性: %r" % (name,))
        setattr(_FRIENDLY_WRITE_GUARD(ob), name, value)

    def _friendly_delattr(ob, name):
        if not isinstance(name, str) or name.startswith("_"):
            raise SandboxPolicyError("沙箱策略禁止删除属性: %r" % (name,))
        delattr(_FRIENDLY_WRITE_GUARD(ob), name)

    builtins["setattr"] = _friendly_setattr
    builtins["delattr"] = _friendly_delattr

    # safe_builtins 不含 object，脚本写 class X(object)（Py2 风格惯性）
    # 会 NameError；object 是安全基类，注入无风险。
    builtins["object"] = object

    # safe_builtins 也不含 hasattr；注入受限版：经 safer_getattr 探测，
    # 下划线属性 / str.format 等拦截语义与属性读完全一致。
    _attr_sentinel = object()

    def _safe_hasattr(ob, name):
        try:
            return safer_getattr(ob, name, _attr_sentinel) is not _attr_sentinel
        except SandboxPolicyError:
            # 沙箱策略拒绝的属性视为「不存在」，保持 hasattr 语义
            return False

    builtins["hasattr"] = _safe_hasattr

    # RestrictedPython 将 print(x) 编译为收集器调用序列：
    #   _p = _print_(); _p.write(...); _p._call_print()
    # _print_ 须为返回收集器实例的类；_call_print 触发时把已 write 的内容
    # 回灌到 print_buffer，从而把脚本 print 输出接入日志链路。
    class _BufferedPrintCollector(object):
        def __init__(self, _getattr_=None):
            self.txt = []
            self._getattr_ = _getattr_

        def write(self, text):
            self.txt.append(str(text))

        def _call_print(self, *objects, **kwargs):
            # RestrictedPython 5.x：print(a, b, sep=' ') 编译为
            #   _p._call_print(a, b, sep=' ')
            # 参数直接传 objects，按 sep join 后回灌 print_buffer。
            sep = kwargs.get("sep", " ")
            print_buffer.append(sep.join(str(o) for o in objects))
            self.txt = []

    glb = {
        "__builtins__": builtins,
        # 受限 globals 必备项（官方推荐集）：类定义执行时需要
        # __name__（模块名）与 __metaclass__（见 transformer visit_ClassDef）
        "__name__": "mock_script",
        "__metaclass__": type,
        "_print_": _BufferedPrintCollector,
        "_getiter_": default_guarded_getiter,
        "_getitem_": lambda obj, key: obj[key],
        "_write_": _FRIENDLY_WRITE_GUARD,
        "_getattr_": safer_getattr,
        # RestrictedPython 增强赋值编译产物，见上方 _inplacevar_
        "_inplacevar_": _inplacevar_,
        "request": request_ctx,
        "response": response_ctx,
        # SOAP/XML 解析辅助（宿主实现，不经 __import__，默认沙箱策略即用）
        "soap": soap_helper.SOAP_HELPER,
        # 通用格式解析辅助（JSON/表单/通用 XML/SOAP）
        "parse": parse_helper.PARSE_HELPER,
    }
    return glb


# 入口函数定义检查（check_script_syntax 警告级校验用）
_ENTRY_FN_RE = re.compile(r"^\s*def\s+handle\s*\(", re.MULTILINE)
# RestrictedPython 编译错误串的行号前缀（"Line N: ..."，见其 compile.py 模板）
_ERR_LINE_RE = re.compile(r"Line (\d+)")


# ════════════════════════════════════════════════════════════════
# 错误分类与友好报错
#
# 报错统一格式：【分类标签】概述 / 出错位置 / 原因 / 提示，
# 一眼能看出是「谁」的问题；原始异常与调用栈只放 error_detail
# （技术详情），不再混进主报错信息。
#
# result["error_type"] 取值：
#   script_syntax  脚本语法错误（脚本代码写错）
#   script_format  脚本格式错误（缺入口函数 handle）
#   script_runtime 脚本运行错误（脚本代码执行时出错）
#   sandbox_policy 沙箱策略拦截（被安全策略限制，非脚本逻辑错误）
#   timeout        脚本执行超时
#   memory         脚本内存超限
#   busy           系统繁忙（并发已满）
#   system         系统内部错误（非脚本问题）
# ════════════════════════════════════════════════════════════════

ERROR_TYPE_SYNTAX = "script_syntax"
ERROR_TYPE_FORMAT = "script_format"
ERROR_TYPE_RUNTIME = "script_runtime"
ERROR_TYPE_SANDBOX = "sandbox_policy"
ERROR_TYPE_TIMEOUT = "timeout"
ERROR_TYPE_MEMORY = "memory"
ERROR_TYPE_BUSY = "busy"
ERROR_TYPE_SYSTEM = "system"

_ERROR_LABELS = {
    ERROR_TYPE_SYNTAX: "脚本语法错误",
    ERROR_TYPE_FORMAT: "脚本格式错误",
    ERROR_TYPE_RUNTIME: "脚本运行错误",
    ERROR_TYPE_SANDBOX: "沙箱策略拦截",
    ERROR_TYPE_TIMEOUT: "脚本执行超时",
    ERROR_TYPE_MEMORY: "脚本内存超限",
    ERROR_TYPE_BUSY: "系统繁忙",
    ERROR_TYPE_SYSTEM: "系统内部错误",
}

# 常见 Python 语法错误原文 → 中文解释（先精确匹配，再按前缀匹配）
_SYNTAX_MSG_CN = {
    "invalid syntax": "语法无效（括号/引号/冒号可能写错、多写或漏写）",
    "expected ':'": "缺少冒号（def / if / for 等语句末尾要加冒号）",
    "unexpected eof while parsing": "代码意外结束（括号或引号没有闭合）",
    "eol while scanning string literal": "字符串没有写完（引号未闭合）",
    "expected an indented block": "缺少缩进（冒号的下一行需要缩进的代码块）",
    "unindent does not match any outer indentation level":
        "缩进不一致（空格/Tab 混用或没有对齐）",
    "invalid character in identifier": "标识符中有非法字符（可能误用了中文标点）",
    "missing parentheses in call to 'print'": "print 需要加括号：print(...)",
}

# 常见运行期异常 → 中文解释
_EXC_CN = {
    "KeyError": "访问了不存在的键/字段",
    "NameError": "使用了未定义的变量或名称",
    "UnboundLocalError": "变量在赋值前就被使用",
    "IndexError": "下标/索引超出了范围",
    "TypeError": "类型不匹配（例如把字符串和数字相加、把对象当字符串用）",
    "ValueError": "值不合法",
    "AttributeError": "属性或方法不存在/不可访问",
    "ZeroDivisionError": "除数为 0",
    "StopIteration": "迭代对象中没有更多元素",
    "NotImplementedError": "该功能未实现",
    "RecursionError": "递归层数太深（函数可能无限递归）",
    "FileNotFoundError": "文件不存在",
    "PermissionError": "没有操作权限",
    "ImportError": "模块导入失败或被拒绝",
    "ModuleNotFoundError": "找不到要导入的模块",
    "RuntimeError": "运行时错误",
}


def _make_error(error_type, message, detail=None):
    """生成统一报错字段：error（主信息）/ error_type（分类）/ error_detail（技术详情）。"""
    return {
        "error": "【%s】%s" % (_ERROR_LABELS[error_type], message),
        "error_type": error_type,
        "error_detail": detail,
    }


def _set_error(result, error_type, message, detail=None):
    """把统一报错字段写入执行结果字典（原地更新并返回）。"""
    result.update(_make_error(error_type, message, detail))
    return result


_SCRIPT_FILENAME = "<mock_script>"


def _script_line_text(script, lineno):
    src_lines = (script or "").splitlines()
    if lineno and 0 < lineno <= len(src_lines):
        return src_lines[lineno - 1].strip()
    return ""


def _location_line(script, lineno):
    src = _script_line_text(script, lineno)
    return "出错位置：脚本第 %s 行%s" % (lineno, ("：" + src) if src else "")


def _user_traceback(exc, exc_tb, script=None):
    """技术详情：只保留用户脚本帧的调用栈，不混入 script_sandbox.py 内部栈帧。"""
    lines = ["%s: %s" % (type(exc).__name__, exc)]
    frames = [f for f in traceback.extract_tb(exc_tb)
              if f.filename == _SCRIPT_FILENAME]
    if frames:
        lines.append("脚本调用栈：")
        for f in frames:
            lines.append("  第 %s 行，%s()" % (f.lineno, f.name))
            src = f.line or _script_line_text(script, f.lineno)
            if src:
                lines.append("    %s" % src.strip())
    return "\n".join(lines)


def _runtime_error_lineno(exc_tb):
    lineno = None
    for frame in traceback.extract_tb(exc_tb):
        if frame.filename == _SCRIPT_FILENAME:
            lineno = frame.lineno
    return lineno


def _is_policy_error(exc):
    """沙箱守卫抛出的异常：SandboxPolicyError，或消息以「沙箱策略」开头的
    ImportError / PermissionError（见 _guarded_import / _fs_denied）。"""
    return isinstance(exc, SandboxPolicyError) or "沙箱策略" in str(exc)


def _syntax_error_message(script, e):
    raw = e.msg if isinstance(getattr(e, "msg", None), str) else str(e)
    raw_key = (raw or "").strip().lower()
    reason = _SYNTAX_MSG_CN.get(raw_key)
    if reason is None:
        for prefix, cn in _SYNTAX_MSG_CN.items():
            if raw_key.startswith(prefix):
                reason = cn
                break
    if reason is None:
        reason = raw or "无法解析"
    parts = ["脚本代码写法有误，无法编译执行。",
             _location_line(script, e.lineno or 1),
             "原因：%s" % reason,
             "提示：请在规则编辑器中修改脚本，编辑器会实时标出错误位置。"]
    return "\n".join(parts)


def _compile_policy_message(texts):
    lineno = None
    for t in texts:
        hit = _ERR_LINE_RE.search(t)
        if hit:
            lineno = int(hit.group(1))
            break
    parts = ["脚本使用了沙箱安全策略不允许的写法，无法编译执行。"]
    if lineno:
        parts.append("出错位置：脚本第 %s 行" % lineno)
    parts.append("原因：使用了沙箱限制的语法或操作（原始说明见「技术详情」）")
    parts.append("提示：请调整脚本写法；如确需该能力，请在规则的「沙箱策略」中开启对应权限。")
    return "\n".join(parts)


def _sandbox_error_message(script, exc, exc_tb):
    lineno = _runtime_error_lineno(exc_tb)
    parts = ["脚本操作被沙箱安全策略拦截（不是脚本逻辑错误）。"]
    if lineno:
        parts.append(_location_line(script, lineno))
    parts.append("原因：%s" % exc)  # 守卫消息本身已是中文说明
    parts.append("提示：请检查是否使用了被限制的能力；如确需使用，"
                 "请在规则的「沙箱策略」中开启对应权限。")
    return "\n".join(parts)


def _runtime_error_message(script, exc, exc_tb):
    exc_name = type(exc).__name__
    raw = str(exc)
    base = _EXC_CN.get(exc_name)
    if base and raw:
        reason = "%s：%s（%s）" % (base, raw, exc_name)
    elif base:
        reason = "%s（%s）" % (base, exc_name)
    else:
        reason = "%s: %s" % (exc_name, raw) if raw else exc_name
    lineno = _runtime_error_lineno(exc_tb)
    parts = ["脚本在执行过程中出错，请检查脚本逻辑。"]
    if lineno:
        parts.append(_location_line(script, lineno))
    parts.append("原因：%s" % reason)
    parts.append("提示：请检查出错行的变量名、取值与类型是否正确；"
                 "完整调用栈见「技术详情」。")
    return "\n".join(parts)


def check_script_syntax(script: str) -> dict:
    """脚本静态语法检查：只编译不执行，供编辑器实时波浪线标记用。

    检查口径与 _run_sync 真实执行完全一致（先 Python 语法、后 RestrictedPython
    沙箱编译），另做入口函数 handle 检查（警告级，不拦截）。
    返回 {"errors": [...], "warnings": [...]}，每项含 line / column / message。"""
    errors = []  # type: List[dict]
    warnings = []  # type: List[dict]
    if not (script or "").strip():
        return {"errors": errors, "warnings": warnings}

    # ① Python 语法检查：SyntaxError 自带精确行/列
    try:
        ast.parse(script, "<mock_script>", "exec")
    except SyntaxError as e:
        errors.append({"line": e.lineno or 1, "column": e.offset or 1,
                       "message": "语法错误: %s" % (e.msg or "无法解析")})
        return {"errors": errors, "warnings": warnings}

    # ② 沙箱编译检查：语法合法但被 RestrictedPython 策略拦截（如访问下划线属性）
    try:
        RestrictedPython.compile_restricted(script, "<mock_script>", "exec")
    except SyntaxError as e:
        # compile_restricted 把错误串元组整体塞进 SyntaxError(msg)，逐条拆出；
        # 串内自带 "Line N:" 行号前缀，尽力还原到出错行
        msgs = e.args[0] if (e.args and isinstance(e.args[0], tuple)) \
            else (e.msg or str(e),)
        for m in msgs:
            text = str(m)
            hit = _ERR_LINE_RE.search(text)
            errors.append({"line": int(hit.group(1)) if hit else 1,
                           "column": 1,
                           "message": "脚本编译被沙箱拦截: %s" % text})
    except Exception as e:  # 其他编译期安全错误
        errors.append({"line": 1, "column": 1,
                       "message": "脚本编译被沙箱拦截: %s" % e})
    if errors:
        return {"errors": errors, "warnings": warnings}

    # ③ 入口函数检查（警告级：缺 handle 只提示，保存不拦截）
    if not _ENTRY_FN_RE.search(script):
        warnings.append({
            "line": 1, "column": 1,
            "message": "未定义入口函数 handle(request)：脚本执行时将报错"
                       "（标准格式：def handle(request): ... return {...}）",
        })
    return {"errors": errors, "warnings": warnings}


def _run_sync(script: str, cfg: dict, request_ctx, response_ctx: dict) -> dict:
    result = {
        "success": False,
        "script_output": None,
        "response": response_ctx,
        "print_output": [],
        "error": None,
        "error_type": None,
        "error_detail": None,
        "warning": None,
        "execution_time_ms": 0.0,
        "memory_peak_bytes": None,
    }
    print_buffer = result["print_output"]
    start = time.perf_counter()
    try:
        # ① Python 语法检查：SyntaxError 自带精确行/列（与 check_script_syntax 同口径）
        ast.parse(script, _SCRIPT_FILENAME, "exec")
    except SyntaxError as e:
        _set_error(result, ERROR_TYPE_SYNTAX, _syntax_error_message(script, e),
                   detail="%s: %s" % (type(e).__name__, e.msg or e))
        result["execution_time_ms"] = (time.perf_counter() - start) * 1000
        return result
    try:
        # ② 标准格式：直接编译用户脚本（顶层 def 合法，行号与编辑器一致）
        code = RestrictedPython.compile_restricted(script, _SCRIPT_FILENAME, "exec")
    except SyntaxError as e:
        # compile_restricted 把策略错误串元组整体塞进 SyntaxError(msg)，逐条拆出
        msgs = e.args[0] if (e.args and isinstance(e.args[0], tuple)) \
            else (e.msg or str(e),)
        texts = [str(m) for m in msgs]
        _set_error(result, ERROR_TYPE_SANDBOX, _compile_policy_message(texts),
                   detail="\n".join(texts))
        result["execution_time_ms"] = (time.perf_counter() - start) * 1000
        return result
    except Exception as e:  # 其他编译期安全错误
        _set_error(result, ERROR_TYPE_SANDBOX,
                   "脚本编译被沙箱安全策略拦截。\n原因：%s\n"
                   "提示：请调整脚本写法；如确需该能力，"
                   "请在规则的「沙箱策略」中开启对应权限。" % e,
                   detail="%s: %s" % (type(e).__name__, e))
        result["execution_time_ms"] = (time.perf_counter() - start) * 1000
        return result

    glb = _build_globals(cfg, request_ctx, response_ctx, print_buffer)
    # 文件系统目录限制：仅在本线程的脚本执行期间激活
    fs_dir = ""
    if cfg["allow_filesystem"]:
        fs_dir = (cfg.get("fs_allowed_dir") or "").strip()
    if fs_dir:
        _activate_fs_limit(fs_dir)

    monitor = bool(cfg["allow_memory_monitor"])
    # S16: tracemalloc 全局态互踩 → 持锁串行（不监控的脚本不受影响）
    _mm_lock = _tracemalloc_lock if monitor else None
    if _mm_lock:
        _mm_lock.acquire()
    if monitor:
        tracemalloc.start()
    try:
        exec(code, glb)  # noqa: S102 - 受控沙箱执行
        fn = glb.get("handle")
        if not callable(fn):
            _set_error(result, ERROR_TYPE_FORMAT,
                       "脚本缺少入口函数 handle(request)，系统不知道从哪里开始执行。\n"
                       "提示：请按标准格式编写：def handle(request): ... return {...}")
            result["execution_time_ms"] = round((time.perf_counter() - start) * 1000, 2)
            return result
        import inspect

        try:
            params = inspect.signature(fn).parameters
            nargs = len([p for p in params.values()
                         if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)])
        except (ValueError, TypeError):
            nargs = 1
        if nargs >= 2:
            ret = fn(request_ctx, response_ctx)
        else:
            ret = fn(request_ctx)
        if isinstance(ret, dict):
            result["script_output"] = ret
        elif ret is not None:
            # 契约：return 值只有 dict 才作为变量输出。返回 str/int 等会被
            # 静默忽略（响应模板无变量可替换），此处给出显式提示防误用。
            result["warning"] = (
                "handle() 返回了 %s 而不是 dict，不会作为变量输出（响应模板"
                " ${变量} 将无法替换）。请改为 return {...} 返回变量字典，"
                "或用 def handle(request, response) 设置 response[\"body\"]"
                % type(ret).__name__)
        result["success"] = True
    except Exception as e:
        exc_tb = sys.exc_info()[2]
        detail = _user_traceback(e, exc_tb, script)
        if _is_policy_error(e):
            _set_error(result, ERROR_TYPE_SANDBOX,
                       _sandbox_error_message(script, e, exc_tb), detail)
        else:
            _set_error(result, ERROR_TYPE_RUNTIME,
                       _runtime_error_message(script, e, exc_tb), detail)
    finally:
        if fs_dir:
            _deactivate_fs_limit()
        if monitor and tracemalloc.is_tracing():
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            result["memory_peak_bytes"] = peak
            if peak > MEMORY_LIMIT_BYTES:
                result["success"] = False
                _set_error(result, ERROR_TYPE_MEMORY,
                           "脚本运行内存超过上限（峰值 %.1fMB > 上限 %.0fMB），已被终止。\n"
                           "提示：请减少一次性处理的数据量（例如分批处理大报文）。"
                           % (peak / 1024 / 1024, MEMORY_LIMIT_BYTES / 1024 / 1024))
        if _mm_lock:
            _mm_lock.release()
        result["execution_time_ms"] = round((time.perf_counter() - start) * 1000, 2)
    result["response"] = response_ctx
    return result


# ════════════════════════════════════════════════════════════════
# 脚本执行调度（S5 事件循环保护 / S7 超时背压）
#
# S5：execute_script 同步最长阻塞 60s，此前在 async 路径直接调用会卡住
# 整个事件循环（全站假死）。现统一经模块级线程池执行。
# S7：超时返回不释放并发名额（名额直到线程真结束才释放），持续超时会
# 把可用并发压到 0，逼退攻击者而不是无限摊线程。
# ════════════════════════════════════════════════════════════════

_script_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mock-script")
SCRIPT_MAX_CONCURRENCY = 8
_script_slots = threading.BoundedSemaphore(SCRIPT_MAX_CONCURRENCY)
_stats_lock = threading.Lock()
_active_scripts = 0
_timeout_total = 0


def _inc_active():
    global _active_scripts
    with _stats_lock:
        _active_scripts += 1


def _dec_active():
    global _active_scripts
    with _stats_lock:
        _active_scripts = max(0, _active_scripts - 1)


def _inc_timeout():
    global _timeout_total
    with _stats_lock:
        _timeout_total += 1


def script_stats() -> dict:
    """监控指标：进行中的脚本数 / 历史超时次数 / 并发上限。"""
    with _stats_lock:
        return {
            "active_scripts": _active_scripts,
            "timeout_total": _timeout_total,
            "script_max_concurrency": SCRIPT_MAX_CONCURRENCY,
        }


def _busy_result(timeout: int) -> dict:
    return _set_error({
        "success": False,
        "script_output": None,
        "response": {"status_code": 503, "headers": {}, "body": None},
        "print_output": [],
        "warning": None,
        "execution_time_ms": 0,
        "memory_peak_bytes": None,
        "abandoned": False,
        "busy": True,
    }, ERROR_TYPE_BUSY,
        "同时执行的脚本数量已达上限（%d 个），本次未能执行。\n提示：请稍后重试。"
        % SCRIPT_MAX_CONCURRENCY)


def execute_script(script: str, sandbox_config: Optional[dict], request_ctx: dict) -> dict:
    """在沙箱中执行用户脚本，返回执行结果字典。

    并发名额在本函数获取；同步路径结束时释放，线程隔离路径由 worker
    线程真正结束时释放（超时返回不释放 —— 见 S7）。
    """
    if not _script_slots.acquire(blocking=False):
        return _busy_result(5)
    _inc_active()
    slot_released = False

    def release_slot():
        nonlocal slot_released
        if not slot_released:
            slot_released = True
            _script_slots.release()
            _dec_active()

    cfg = merge_sandbox_config(sandbox_config)
    response_ctx = {"status_code": 200, "headers": {}, "body": None}

    if cfg["allow_thread_isolation"]:
        result_holder = {}

        def worker():
            try:
                result_holder["result"] = _run_sync(script, cfg, request_ctx, response_ctx)
            finally:
                # 线程真正结束才释放名额（含超时被放弃的线程）
                release_slot()

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        t.join(cfg["timeout"])
        if t.is_alive():
            _inc_timeout()
            return _set_error({
                "success": False,
                "script_output": None,
                "response": response_ctx,
                "print_output": [],
                "warning": None,
                "execution_time_ms": cfg["timeout"] * 1000,
                "memory_peak_bytes": None,
                "abandoned": True,
                "busy": False,
            }, ERROR_TYPE_TIMEOUT,
                "脚本执行超过 %s 秒未完成，已停止等待结果（脚本可能仍在后台执行）。\n"
                "提示：请检查脚本是否有死循环或耗时操作，或在规则中调大脚本超时时间。"
                % cfg["timeout"])
        return result_holder.get("result", _set_error({
            "success": False, "script_output": None, "response": response_ctx,
            "print_output": [], "execution_time_ms": 0,
            "memory_peak_bytes": None, "abandoned": False, "busy": False,
            "warning": None,
        }, ERROR_TYPE_SYSTEM,
            "脚本执行出现未知异常。\n提示：请稍后重试；如持续出现请联系管理员。"))
    try:
        return _run_sync(script, cfg, request_ctx, response_ctx)
    finally:
        release_slot()


class RequestContext:
    """注入沙箱的 request 上下文对象，同时支持属性访问与下标访问。"""

    def __init__(self, method: str, path: str, query_params: dict, headers: dict,
                 body: str, client_ip: str):
        self.method = method
        self.path = path
        self.query_params = query_params
        self.headers = headers
        self.body = body
        self.client_ip = client_ip

    def json(self):
        try:
            return json.loads(self.body) if self.body else {}
        except (json.JSONDecodeError, ValueError):
            return {}

    def __getitem__(self, key):
        # S8：拒绝下划线 key（__class__/__getattribute__/__init__ 等），
        # 与 safer_getattr 的 _getattr_ 口径一致，防下标通道绕过属性守卫。
        if not isinstance(key, str):
            # 非字符串下标：多为把 request 整体传进字符串函数（如
            # unquote(request)），标准库经 'x' in obj 旧式序列协议探测
            # __getitem__(0)。抛带操作指引的 TypeError，替代此前
            # 无从下手的「KeyError: 0」。
            raise TypeError(
                "request 是请求上下文对象，不是字符串或序列，不支持下标 %r。"
                "URL 解码/字符串处理请传 request.body；取字段用 request.body、"
                "request['body'] 或 request.json()" % (key,))
        if key.startswith("_"):
            raise KeyError(key)
        return getattr(self, key)

    # S5: 子进程模型需要跨进程序列化
    def to_dict(self) -> dict:
        return {
            "method": self.method, "path": self.path,
            "query_params": self.query_params, "headers": self.headers,
            "body": self.body, "client_ip": self.client_ip,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "RequestContext":
        return cls(d["method"], d["path"], d.get("query_params") or {},
                   d.get("headers") or {}, d.get("body") or "",
                   d.get("client_ip") or "")


def build_request_context(method: str, path: str, query_params: dict, headers: dict,
                          body: str, client_ip: str) -> RequestContext:
    return RequestContext(method, path, query_params, headers, body, client_ip)


# ════════════════════════════════════════════════════════════════
# S5 彻底版：独立进程执行（方案 D）
#
# 与线程池方案的本质区别：超时后 kill() 真终止（Windows TerminateProcess /
# Unix SIGKILL），不再有「线程还在后台跑」的残留。同时根治：
#   - S7：超时即释放名额（进程被杀，资源立刻回收）
#   - S16：每个子进程独立 tracemalloc，不需要全局锁
#
# 为什么不用 multiprocessing.Process（2026-12-04 实测改造）：
#   spawn 会把「启动脚本」当作 __mp_main__ 重新 import。服务以
#   `python main.py` 启动时，每条脚本规则的每次调用都会在子进程里重载
#   FastAPI + 全部路由 + paramiko 等 Web 依赖 —— 真实服务实测单次 2321ms，
#   而脚本本身只占 1ms。改为启动 script_worker.py 这个极简独立入口后，
#   子进程只加载沙箱自身依赖，单次 429ms（降 81%）。
#   对外接口与语义完全不变：超时仍真 kill，结果结构一致。
# ════════════════════════════════════════════════════════════════

# worker 输出标记：结果写成单行「MAGIC + json」，父进程按行定位。
# 用标记而不是裸 json，是为了容忍脚本/依赖意外往 stdout 写的杂音。
_WORKER_MAGIC = "__MOCK_SCRIPT_RESULT__:"
_WORKER_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "script_worker.py")
_subprocess_available = True

# Windows：不弹控制台窗口（服务常以后台/无桌面方式运行）
_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def _parse_worker_output(raw):
    """从 worker stdout 中取最后一行 MAGIC 前缀的 JSON；无则返回 None。"""
    if not raw:
        return None
    magic = _WORKER_MAGIC.encode("ascii")
    for line in reversed(raw.splitlines()):
        if line.startswith(magic):
            try:
                return json.loads(line[len(magic):].decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                return None
    return None


def _execute_script_subprocess(script: str, sandbox_config: Optional[dict],
                               request_ctx) -> dict:
    """独立 worker 进程执行：超时 kill() 真终止。

    进程启动成本是这条链路的固定开销（~0.43s），因此 worker 入口刻意做成
    最小依赖；任何让它重新 import Web 应用的改动都会直接放大每条脚本规则的延迟。
    """
    global _subprocess_available
    if not _script_slots.acquire(blocking=False):
        return _busy_result(5)
    _inc_active()

    released = False

    def release():
        nonlocal released
        if not released:
            released = True
            _script_slots.release()
            _dec_active()

    cfg = merge_sandbox_config(sandbox_config)
    timeout = cfg["timeout"]

    req_dict = (request_ctx.to_dict()
                if isinstance(request_ctx, RequestContext) else dict(request_ctx))
    payload = json.dumps(
        {"script": script, "cfg": cfg, "req": req_dict},
        ensure_ascii=True, default=str).encode("ascii")

    proc = None
    try:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"   # 管道按 UTF-8 解码，不受系统代码页影响
        env["PYTHONWARNINGS"] = "ignore"    # 语法告警走 stderr，省掉格式化开销
        try:
            proc = subprocess.Popen(
                [sys.executable, _WORKER_PATH],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=os.path.dirname(_WORKER_PATH),
                env=env,
                creationflags=_CREATE_NO_WINDOW,
            )
        except (OSError, ValueError) as e:
            # 解释器/worker 文件不可用：回退线程池，保持系统可用
            _subprocess_available = False
            logger.warning("[script_sandbox] 子进程启动失败，回退线程池: %s", e)
            release()
            return execute_script(script, sandbox_config, request_ctx)

        try:
            # communicate 内部用线程读 stdout，大结果（print_output / 响应体）
            # 不会像旧 multiprocessing.Queue 那样卡住 feeder 造成父子死锁。
            raw, _ = proc.communicate(input=payload, timeout=timeout)
        except subprocess.TimeoutExpired:
            _inc_timeout()
            try:
                proc.kill()  # S5: 真终止（Windows TerminateProcess / Unix SIGKILL）
            except Exception:
                pass
            try:
                proc.communicate(timeout=5)  # 回收句柄，避免僵尸
            except Exception:
                pass
            release()
            return _set_error({
                "success": False, "script_output": None,
                "response": {"status_code": 500, "headers": {}, "body": None},
                "print_output": [], "warning": None,
                "execution_time_ms": timeout * 1000,
                "memory_peak_bytes": None,
                "abandoned": False,
                "busy": False,
            }, ERROR_TYPE_TIMEOUT,
                "脚本执行超过 %s 秒未完成，进程已被强制终止。\n"
                "提示：请检查脚本是否有死循环或耗时操作，或在规则中调大脚本超时时间。"
                % timeout)

        result = _parse_worker_output(raw)
        if result is not None:
            result.setdefault("abandoned", False)
            result.setdefault("busy", False)
            release()
            return result

        # 进程退出但没有可解析结果：崩溃 / 被外部杀死 / 输出被截断
        release()
        detail = "worker exit code=%s, stdout=%d bytes" % (
            proc.returncode, len(raw or b""))
        logger.warning("[script_sandbox] %s", detail)
        return _set_error({
            "success": False, "script_output": None,
            "response": {"status_code": 500, "headers": {}, "body": None},
            "print_output": [], "warning": None,
            "execution_time_ms": 0, "memory_peak_bytes": None,
            "abandoned": False, "busy": False,
        }, ERROR_TYPE_SYSTEM,
            "脚本执行进程异常退出，未能取得执行结果。\n"
            "提示：请稍后重试；如持续出现请联系管理员。",
            detail=detail)

    finally:
        # 兜底：任何分支留下仍存活的 worker 都杀掉，避免孤儿进程占用资源
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass
        release()


async def execute_script_async(script: str, sandbox_config: Optional[dict],
                               request_ctx: dict) -> dict:
    """S5 彻底版：子进程池执行，超时 kill() 真终止。

    不可用时（spawn 失败等）自动回退线程池（S5 立即版）。
    """
    if _subprocess_available:
        # 子进程执行是同步阻塞的（proc.join），放到线程池避免卡事件循环
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            _script_executor, _execute_script_subprocess,
            script, sandbox_config, request_ctx)
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        _script_executor, execute_script, script, sandbox_config, request_ctx)
