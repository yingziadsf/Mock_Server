"""脚本测试与沙箱辅助 API：脚本试跑、导入白名单信息、自定义第三方包仓库管理。

自定义包仓库（data/packages/）：
  - .whl 上传时解压为目录（支持含 C 扩展的包，前提是轮子与服务器
    Python 版本/平台匹配），.py 单文件直接存放；
  - packages/ 与每个 .whl 解压根 packages/<dist>/ 常驻 sys.path（由
    script_sandbox.ensure_package_paths 在模块级追加，子进程 worker 同样生效），
    导入权限由沙箱 guard 按各规则的 sandbox_config.custom_packages 白名单控制；
  - meta（packages.json）记录每个包的顶层模块名，供 guard 反查。
"""
import io
import json
import keyword
import re
import shutil
import zipfile
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.auth import get_current_user, require_permission
from core.config import DATA_DIR
from core.database import get_db
from models import MockRule, User
from services import time_client
from services.audit import audit
from services.mock_engine import MockEngine
from services.script_sandbox import (
    IMPORT_MODES, PACKAGE_DIR, SAFE_MODULES, SAFE_MODULES_CATEGORIES,
    STDLIB_MODULES, build_request_context, check_script_syntax,
    custom_modules_for, ensure_package_paths, execute_script_async,
    load_package_meta, purge_package_modules, save_package_meta,
)

router = APIRouter()

# 上传包约束：文件名仅允许字母/数字/点/下划线/中划线（杜绝路径穿越），
# 仅收 .whl 与 .py，单包上限 50MB
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# .py 单文件包的模块名约束（必须可直接 import）
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MAX_PACKAGE_SIZE = 50 * 1024 * 1024


class ScriptTestRequest(BaseModel):
    rule_id: Optional[int] = None
    method: Optional[str] = None
    path: Optional[str] = None
    query_params: Optional[dict] = None
    headers: Optional[dict] = None
    body: Optional[str] = None
    script_content: Optional[str] = None
    sandbox_config: Optional[dict] = None
    script_timeout: Optional[int] = None
    response_variables: Optional[list] = None
    response_template: Optional[str] = None


@router.post("/test")
async def test_script(req: ScriptTestRequest, db: AsyncSession = Depends(get_db),
                      user: User = Depends(require_permission(["rule:update", "system:manage"]))):
    method = req.method or "POST"
    path = req.path or "/api/test"
    query_params = req.query_params or {}
    headers = req.headers or {}
    body = req.body
    script = req.script_content
    sandbox_cfg = req.sandbox_config
    timeout = req.script_timeout
    variables = req.response_variables
    template = req.response_template

    if req.rule_id is not None:
        rule = await db.get(MockRule, req.rule_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="规则不存在")
        # 优先使用规则中已配置的 method/path
        method = rule.method if rule.method != "ALL" else (req.method or "POST")
        path = rule.path
        script = rule.script_content or script
        sandbox_cfg = json.loads(rule.sandbox_config) if rule.sandbox_config else sandbox_cfg
        timeout = rule.script_timeout or timeout
        variables = json.loads(rule.response_variables) if rule.response_variables else variables
        template = rule.response_template or template

    if script is None:
        return {"success": False, "error": "【参数缺失】未提供脚本内容，请先编写脚本后再测试。",
                "error_type": "input", "error_detail": None,
                "script_output": None, "print_output": [], "response_body": None,
                "execution_time_ms": 0}

    if body is None or body.strip() == "":
        return {"success": False,
                "error": "【参数缺失】未提供请求体（body），请在测试区域填写请求数据后再试。",
                "error_type": "input", "error_detail": None,
                "script_output": None, "print_output": [], "response_body": None,
                "execution_time_ms": 0}

    request_ctx = build_request_context(method, path, query_params, headers, body, "127.0.0.1")
    if timeout:
        sandbox_cfg = {**(sandbox_cfg or {}), "timeout": timeout}
    # S5：试跑同样移出事件循环，避免脚本卡死整个管理端
    result = await execute_script_async(script, sandbox_cfg, request_ctx)

    if not result["success"]:
        return {"success": False, "error": result["error"],
                "error_type": result.get("error_type"),
                "error_detail": result.get("error_detail"),
                "script_output": result["script_output"],
                "print_output": result.get("print_output") or [],
                "warning": result.get("warning"),
                "response_body": None,
                "execution_time_ms": result["execution_time_ms"]}

    # 响应体生成（优先级与 mock_engine 一致）：
    # ① 配了响应模板 → ${变量} 替换；② return {...} 且未设 response["body"] →
    # dict 直接 JSON；③ 否则取 response["body"]
    response_body = None
    resp_body = result["response"].get("body")
    if result["script_output"] is not None and template:
        response_body = MockEngine._substitute_template(template, variables or [],
                                                        result["script_output"])
    elif result["script_output"] is not None and resp_body is None:
        response_body = json.dumps(result["script_output"], ensure_ascii=False)
    elif resp_body is not None:
        response_body = resp_body if isinstance(resp_body, str) \
            else json.dumps(resp_body, ensure_ascii=False)

    return {
        "success": True,
        "script_output": result["script_output"],
        "print_output": result.get("print_output") or [],
        "warning": result.get("warning"),
        "response_body": response_body,
        "execution_time_ms": result["execution_time_ms"],
        "error": None,
        "error_type": None,
        "error_detail": None,
    }


class ScriptCheckRequest(BaseModel):
    script_content: str = ""


@router.post("/check")
async def check_script(req: ScriptCheckRequest,
                       user: User = Depends(require_permission(["rule:update", "system:manage"]))):
    """脚本实时语法检查（编辑器输入时的波浪线标记）：只编译不执行。

    检查口径与 /test 真实执行一致（Python 语法 + RestrictedPython 沙箱编译），
    另含入口函数 handle 缺失警告。返回 {"errors": [...], "warnings": [...]}。"""
    return check_script_syntax(req.script_content)


# ── 沙箱策略信息（白名单分类等，前端问号提示数据源） ──────────────

@router.get("/sandbox-info")
async def sandbox_info(user: User = Depends(get_current_user)):
    return {
        "import_modes": list(IMPORT_MODES),
        "whitelist_categories": SAFE_MODULES_CATEGORIES,
        "whitelist_modules": sorted(SAFE_MODULES),
        "stdlib_modules": sorted(STDLIB_MODULES | SAFE_MODULES),
    }


# ── 自定义第三方包仓库 ────────────────────────────────────────────

def _norm_name(name: str) -> str:
    """PEP 503 包名归一化：连续的 - / _ / . 折叠为 - 并转小写，用于依赖匹配。"""
    return re.sub(r"[-_.]+", "-", (name or "").strip()).lower()


# 版本号格式校验（PEP 440 子集：1 / 1.2 / 1.2.3 / 1.0a1 / 2.0rc1 / 1.0.post1）
_VERSION_RE = re.compile(r"^\d+(\.\d+)*((a|b|rc)\d+|\.post\d+|\.dev\d+)?$", re.IGNORECASE)


def _filename_parts(filename: str):
    """按 wheel / 单文件命名惯例拆文件名，返回（候选包名, 候选版本）。

    whl 命名：{name}-{version}(-{build})-{python}-{abi}-{platform}.whl
    py 命名无标准，仅识别 {name}-{version}.py 形态。
    注意：.whl 后缀 4 字符、.py 后缀 3 字符，裁剪长度必须分别计算，
    否则 .py 会被多砍掉末位字符（utils_helper.py -> utils_helpe）。"""
    lower = filename.lower()
    if lower.endswith(".whl"):
        stem = filename[:-4]
    elif lower.endswith(".py"):
        stem = filename[:-3]
    else:
        stem = filename
    parts = stem.split("-")
    name_part = parts[0] if parts else stem
    version_part = parts[1] if len(parts) >= 2 else ""
    return name_part, version_part


def _read_wheel_metadata(extract_dir: Path) -> dict:
    """从解压后的 wheel 目录读取 dist-info 元数据（Name / Version / Requires-Dist）。

    目录不存在或无元数据文件时返回空值（name/version 为 None，requires 为空列表）。"""
    out = {"name": None, "version": None, "requires": []}
    if not extract_dir.is_dir():
        return out
    for child in extract_dir.iterdir():
        if not (child.is_dir() and child.name.endswith((".dist-info", ".egg-info"))):
            continue
        meta_path = child / "METADATA"
        if not meta_path.exists():
            meta_path = child / "PKG-INFO"
        if not meta_path.exists():
            continue
        try:
            for line in meta_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line or ":" not in line:
                    continue
                key, _, val = line.partition(":")
                key = key.strip().lower()
                val = val.strip()
                if not val:
                    continue
                if key == "name" and not out["name"]:
                    out["name"] = val
                elif key == "version" and not out["version"]:
                    out["version"] = val
                elif key == "requires-dist":
                    out["requires"].append(val)
        except OSError:
            pass
        break
    return out


def _read_wheel_metadata_from_zip(zf: "zipfile.ZipFile") -> dict:
    """S18: 从 zip 内存直接读取 dist-info/METADATA（不落盘）。"""
    out = {"name": None, "version": None, "requires": []}
    for member in zf.namelist():
        if not (member.endswith("METADATA") or member.endswith("PKG-INFO")):
            continue
        if ".dist-info" not in member and ".egg-info" not in member:
            continue
        try:
            raw = zf.read(member).decode("utf-8", errors="replace")
        except Exception:
            continue
        for line in raw.splitlines():
            if not line or ":" not in line:
                continue
            key, _, val = line.partition(":")
            key = key.strip().lower()
            val = val.strip()
            if not val:
                continue
            if key == "name" and not out["name"]:
                out["name"] = val
            elif key == "version" and not out["version"]:
                out["version"] = val
            elif key == "requires-dist":
                out["requires"].append(val)
        break
    return out


def _check_package_duplicate(meta: dict, filename: str, pkg_name: str, pkg_version: str):
    """S18: 查重（含同名冲突）—— 在落盘之前调用。

    同名且同版本（含同一文件重传）→ 返回 True，调用方应跳过上传并提示
    「已有相同的版本，不需要上传」；同名不同版本 → 422 拒绝（不允许重复
    上传）；无同名包 → 返回 None。"""
    for existing, info in meta.items():
        if not isinstance(info, dict):
            continue
        existing_name = info.get("name") or \
            _resolve_names({existing: info}).get(existing, "")
        if not (existing_name and pkg_name and existing_name.lower() == pkg_name.lower()):
            continue
        existing_version = (info.get("version") or "").strip().lower()
        if existing_version == (pkg_version or "").strip().lower():
            return True
        raise HTTPException(
            status_code=422,
            detail="已存在同名包「%s」（版本 %s，文件 %s），不允许重复上传；"
                   "如需更换版本请先删除旧包" % (pkg_name, existing_version or "未知", existing))
    return None


def _installed_same_version(pkg_name: str, pkg_version: str) -> bool:
    """服务器已安装（系统）包中是否存在同名同版本 —— 上传查重的另一半。

    系统包不可删除，故仅用于「已有相同版本不需要上传」的跳过提示；
    同名不同版本不拦截（系统包无法删旧换新，拦截会死锁用户）。
    上传包无版本号时无法认定「版本相同」，不跳过。"""
    if not pkg_name or not (pkg_version or "").strip():
        return False
    target = _norm_name(pkg_name)
    ver = pkg_version.strip().lower()
    for item in _list_installed_packages():
        if _norm_name(item.get("name") or "") == target and \
                (item.get("version") or "").strip().lower() == ver:
            return True
    return False


def _skip_upload_payload(meta: dict, filename: str, pkg_name: str, pkg_version: str):
    """上传前置查重：已上传仓库 + 服务器已安装包。
    命中同名同版本 → 返回跳过载荷（调用方直接 return）；
    仓库内同名不同版本 → 422 拒绝；无重复 → 返回 None 继续上传。"""
    if _check_package_duplicate(meta, filename, pkg_name, pkg_version):
        return {"skipped": True, "reason": "same_version",
                "filename": filename, "name": pkg_name, "version": pkg_version}
    if _installed_same_version(pkg_name, pkg_version):
        return {"skipped": True, "reason": "system_installed",
                "filename": filename, "name": pkg_name, "version": pkg_version}
    return None


def _parse_requires(requires: List[str]) -> List[dict]:
    """Requires-Dist 行 → 依赖描述（name / spec / marker）。

    形态示例：
      requests (>=2.0)          → name=requests, spec=>=2.0
      urllib3<3,>=1.21.1        → name=urllib3, spec=<3,>=1.21.1
      foo[extra]; python_version<"3.8" → marker=python_version<"3.8"
    """
    deps = []
    for raw in requires or []:
        item = raw.strip()
        marker = ""
        if ";" in item:
            item, _, marker = item.partition(";")
            marker = marker.strip()
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)$", item.strip())
        if not m:
            continue
        name, spec = m.group(1), m.group(2).strip()
        if spec.startswith("(") and spec.endswith(")"):
            spec = spec[1:-1].strip()
        deps.append({"name": name, "spec": spec, "marker": marker})
    return deps


def _backfill_record_info(filename: str, info: dict) -> dict:
    """旧格式记录（v2.6 上传的包只有 modules/size）补全 name/version/dependencies。

    数据源优先取包内 dist-info/METADATA（.whl），取不到时 name 回退文件名主段；
    .py 单文件无元数据，version/dependencies 保持为空（前端会说明原因）。
    返回新 dict，不修改传入对象。"""
    info = info if isinstance(info, dict) else {}
    out = dict(info)
    if not filename.lower().endswith(".whl"):
        if not out.get("name"):
            out["name"] = _filename_parts(filename)[0]
        return out
    wm = _read_wheel_metadata(PACKAGE_DIR / filename[:-4])
    if not out.get("name"):
        out["name"] = wm["name"] or _filename_parts(filename)[0]
    if not out.get("version"):
        out["version"] = wm["version"] or ""
        # METADATA 也缺版本时才用文件名版本（PEP 440 校验后）
        if not out["version"]:
            fv = _filename_parts(filename)[1]
            if _VERSION_RE.match(fv or ""):
                out["version"] = fv
    if not isinstance(out.get("dependencies"), list):
        out["dependencies"] = _parse_requires(wm["requires"]) if wm["requires"] else []
    return out


def _resolve_names(meta: dict) -> dict:
    """文件名 → 展示包名。旧 meta 无 name 字段时从解压目录元数据 / 文件名回填。"""
    resolved = {}
    for fn, info in meta.items():
        if not isinstance(info, dict):
            continue
        if info.get("name"):
            resolved[fn] = info["name"]
        elif fn.lower().endswith(".whl"):
            wm = _read_wheel_metadata(PACKAGE_DIR / fn[:-4])
            resolved[fn] = wm["name"] or _filename_parts(fn)[0]
        else:
            resolved[fn] = _filename_parts(fn)[0]
    return resolved


def _package_record(filename: str, info: dict, uploaded_norm_names: set) -> dict:
    """组装列表/上传响应中的单条包记录，含依赖在场状态。

    可选依赖（Requires-Dist 带 extra 类 marker，如 `; extra == "dev"`）不参与
    必须性校验：不计入 missing、不影响 dep_status，仅在依赖列表中展示并标识。
    其余依赖（无条件或环境条件 marker）均为必须依赖，参与校验。

    dep_status：none=无必须依赖 / ok=必须依赖已全部上传 / missing=有必须依赖未上传。"""
    info = info if isinstance(info, dict) else {}
    deps = info.get("dependencies")
    if not isinstance(deps, list):
        deps = []
    dep_items = []
    missing = []
    for d in deps:
        if not isinstance(d, dict):
            continue
        marker = d.get("marker") or ""
        # extra 类 marker = 可选依赖（extras），不强制安装
        optional = "extra" in marker.lower()
        present = _norm_name(d.get("name")) in uploaded_norm_names
        if not present and not optional:
            missing.append(d.get("name"))
        dep_items.append({
            "name": d.get("name"),
            "spec": d.get("spec", ""),
            "marker": marker,
            "optional": optional,
            "present": present,
        })
    required_items = [d for d in dep_items if not d["optional"]]
    if not required_items:
        status = "none"
    elif not missing:
        status = "ok"
    else:
        status = "missing"
    return {
        "filename": filename,
        "name": info.get("name") or _filename_parts(filename)[0],
        "version": info.get("version") or "",
        "modules": info.get("modules") or [],
        "size": info.get("size"),
        "uploaded_at": info.get("uploaded_at"),
        "dependencies": dep_items,
        "dep_status": status,
        "missing": missing,
    }


def _whl_top_modules(filename: str, extract_dir: Path) -> List[str]:
    """从解压后的 whl 目录推断顶层模块名。
    优先级：*.dist-info/top_level.txt > 目录顶层非 meta 目录/单文件 > 文件名首段。"""
    # 1) top_level.txt（wheel 元数据，最准确）
    for child in extract_dir.iterdir():
        if child.is_dir() and child.name.endswith((".dist-info", ".egg-info")):
            top_level = child / "top_level.txt"
            if top_level.exists():
                mods = [ln.strip() for ln in
                        top_level.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if mods:
                    return mods
    # 2) 解压根下的顶层包目录 / 单文件模块
    mods = []
    for child in extract_dir.iterdir():
        name = child.name
        if name.endswith((".dist-info", ".egg-info")):
            continue
        if child.is_dir() and not name.startswith("_"):
            mods.append(name)
        elif child.is_file() and name.endswith(".py") and name != "__init__.py":
            mods.append(name[:-3])
    if mods:
        return mods
    # 3) 回退：whl 文件名首段（dist name 归一化为 import 名）
    return [filename.split("-")[0].replace("-", "_")]


@router.post("/upload-package")
async def upload_package(file: UploadFile = File(...),
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(require_permission("system:manage"))):
    """上传自定义第三方包（.whl 解压入库 / .py 单文件入库）。

    包名与版本从包文件元数据提取（METADATA Name / Version），
    不直接信任文件名；文件名中的版本仅在格式合法时作为缺失元数据的回退。
    依赖列表来自 METADATA Requires-Dist，用于系统设置页的依赖检查展示。"""
    filename = file.filename or ""
    if not SAFE_FILENAME_RE.match(filename):
        raise HTTPException(status_code=422,
                            detail="文件名只能包含字母、数字、点、下划线和中划线")
    lower = filename.lower()
    if lower.endswith(".whl"):
        kind = "whl"
    elif lower.endswith(".py"):
        kind = "py"
    else:
        raise HTTPException(status_code=422, detail="仅支持 .whl 或 .py 文件")

    if kind == "py":
        # .py 单文件直接落在 packages/ 下，导入名就是文件名去后缀。名字必须
        # 是合法标识符，否则会出现「上传成功、规则已选中，import 永远找不到」
        # （如 my-utils-1.2.py → modules 是 my-utils-1.2，Python 无法 import）。
        stem = filename[:-3]
        if not _IDENT_RE.match(stem) or keyword.iskeyword(stem):
            raise HTTPException(
                status_code=422,
                detail=".py 包文件名必须是可直接 import 的模块名"
                       "（字母/下划线开头，只含字母数字下划线）：%s 无法 import，"
                       "请改名为例如 my_utils.py" % filename)

    # S11：分块累计读取，超限即中止（不再 file.read() 全量进内存）
    chunks = []
    size = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_PACKAGE_SIZE:
            raise HTTPException(status_code=422, detail="包文件不能超过 50MB")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=422, detail="上传的文件为空")

    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    meta = load_package_meta()

    if kind == "whl":
        stem = filename[:-4]
        target = PACKAGE_DIR / stem
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                # 防 zip slip：成员路径不允许绝对路径或上跳
                for member in zf.namelist():
                    parts = member.replace("\\", "/").split("/")
                    if member.startswith(("/", "\\")) or ".." in parts:
                        raise HTTPException(status_code=422,
                                            detail="压缩包内含不安全路径: " + member)
                # S18: zip 炸弹校验 —— 解压总量 / 成员数上限
                total_uncompressed = sum(i.file_size for i in zf.infolist())
                if total_uncompressed > 200 * 1024 * 1024:
                    raise HTTPException(status_code=422,
                                        detail="压缩包解压后超过 200MB，疑似 zip 炸弹")
                if len(zf.infolist()) > 5000:
                    raise HTTPException(status_code=422,
                                        detail="压缩包成员数超过 5000，疑似 zip 炸弹")
                # S18: 先在内存解析 METADATA → 查重 → 再落盘
                wheel_meta = _read_wheel_metadata_from_zip(zf)
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=422, detail="wheel 解压失败: %s" % e)

        file_name_part, file_version = _filename_parts(filename)
        pkg_name = wheel_meta["name"] or file_name_part
        pkg_version = wheel_meta["version"] or ""
        if not pkg_version and _VERSION_RE.match(file_version or ""):
            pkg_version = file_version
        deps = _parse_requires(wheel_meta["requires"])

        # S18: 查重通过后再解压落盘；同名同版本（含同文件重传、服务器已安装）跳过不上传
        skip = _skip_upload_payload(meta, filename, pkg_name, pkg_version)
        if skip:
            return skip

        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                if target.exists():
                    shutil.rmtree(str(target))
                zf.extractall(str(target))
        except Exception as e:
            raise HTTPException(status_code=422, detail="wheel 解压失败: %s" % e)
        modules = _whl_top_modules(filename, target)
    else:
        file_name_part, file_version = _filename_parts(filename)
        pkg_name = file_name_part
        pkg_version = file_version if _VERSION_RE.match(file_version or "") else ""
        deps = []
        # S18: 查重通过后再落盘；同名同版本（含同文件重传、服务器已安装）跳过不上传
        skip = _skip_upload_payload(meta, filename, pkg_name, pkg_version)
        if skip:
            return skip
        (PACKAGE_DIR / filename).write_bytes(data)
        modules = [filename[:-3]]

    meta[filename] = {
        "modules": modules,
        "size": len(data),
        "uploaded_at": time_client.get_now().isoformat(sep=" ", timespec="seconds"),
        "name": pkg_name,
        "version": pkg_version,
        "dependencies": deps,
    }
    save_package_meta(meta)
    # 新上传的 .whl 会多出一个解压根（packages/<dist>/）：立刻刷新本进程
    # sys.path，否则同进程执行路径（子进程不可用时的回退）仍 import 不到；
    # 子进程路径启动时自行扫描，无需处理。
    ensure_package_paths()

    uploaded_norm_names = {_norm_name(v.get("name")) for v in meta.values()
                           if isinstance(v, dict) and v.get("name")}
    record = _package_record(filename, meta[filename], uploaded_norm_names)
    await audit(db, user.username, "package.upload", "package", filename,
                {"name": record["name"], "version": record["version"],
                 "size": len(data), "kind": kind})
    await db.commit()
    return {"filename": record["filename"], "modules": record["modules"],
            "name": record["name"], "version": record["version"],
            "dependencies": record["dependencies"], "dep_status": record["dep_status"],
            "missing": record["missing"]}


def _list_installed_packages() -> List[dict]:
    """列出当前 Python 环境已安装的第三方包（含版本与 Requires-Dist）。

    优先使用 importlib.metadata（3.8+），回退 pkg_resources（兼容 3.7）。
    返回列表每项含 name / version / requires（原始 Requires-Dist 字符串列表）。
    跳过名称为空或为标准库的分发（标准库无元数据分发，本就不会出现）。"""
    items = []
    try:
        from importlib.metadata import distributions
        for dist in distributions():
            name = dist.metadata.get("Name")
            if not name:
                continue
            items.append({
                "name": name,
                "version": dist.version or "",
                "requires": list(dist.requires or []),
            })
    except ImportError:
        import pkg_resources
        for dist in pkg_resources.working_set:
            name = dist.project_name
            if not name:
                continue
            items.append({
                "name": name,
                "version": dist.version or "",
                "requires": [str(r) for r in dist.requires()],
            })
    return items


def _system_package_record(dist: dict, all_norm_names: set) -> dict:
    """组装系统已安装包的列表记录，字段结构与上传包保持一致。

    filename 以 sys:: 前缀构造，既唯一又不可能命中上传包的 SAFE_FILENAME_RE，
    后端删除接口会直接 404，前端也会将删除按钮置灰。
    dep_status 与上传包使用同一套判定：依赖是否存在于「上传 + 系统」并集中。"""
    deps = _parse_requires(dist.get("requires") or [])
    dep_items = []
    missing = []
    for d in deps:
        marker = d.get("marker") or ""
        optional = "extra" in marker.lower()
        present = _norm_name(d.get("name")) in all_norm_names
        if not present and not optional:
            missing.append(d.get("name"))
        dep_items.append({
            "name": d.get("name"),
            "spec": d.get("spec", ""),
            "marker": marker,
            "optional": optional,
            "present": present,
        })
    required_items = [d for d in dep_items if not d["optional"]]
    if not required_items:
        status = "none"
    elif not missing:
        status = "ok"
    else:
        status = "missing"
    sys_name = dist.get("name") or ""
    return {
        "filename": "sys::" + _norm_name(sys_name),
        "name": sys_name,
        "version": dist.get("version") or "",
        "modules": [],
        "size": None,
        "uploaded_at": None,
        "dependencies": dep_items,
        "dep_status": status,
        "missing": missing,
        "source": "system",
    }


@router.get("/packages")
async def list_packages(user: User = Depends(require_permission(["system:manage", "rule:update"]))):
    meta = load_package_meta()
    resolved = _resolve_names(meta)
    uploaded_norm_names = {_norm_name(n) for n in resolved.values()}
    items = []
    changed = False
    for name in sorted(meta.keys()):
        info = meta[name] if isinstance(meta[name], dict) else {}
        # 旧格式记录（缺 name/version/dependencies）实时补全；有补全时回写 meta，
        # 一次性迁移后列表不再需要重复读盘解压目录
        filled = _backfill_record_info(name, info)
        if filled != info:
            meta[name] = filled
            changed = True
        record = _package_record(name, filled, uploaded_norm_names)
        record["source"] = "uploaded"
        items.append(record)
    if changed:
        save_package_meta(meta)

    # 系统已安装包：与上传包合并展示，依赖在场判定使用「上传 + 系统」并集
    installed = _list_installed_packages()
    sys_norm_names = {_norm_name(d.get("name")) for d in installed if d.get("name")}
    all_norm_names = uploaded_norm_names | sys_norm_names
    for dist in sorted(installed, key=lambda d: (d.get("name") or "").lower()):
        items.append(_system_package_record(dist, all_norm_names))

    return {"items": items, "total": len(items)}


@router.delete("/package/{filename}")
async def delete_package(filename: str,
                         db: AsyncSession = Depends(get_db),
                         user: User = Depends(require_permission("system:manage"))):
    if not SAFE_FILENAME_RE.match(filename):
        raise HTTPException(status_code=422, detail="非法文件名")
    meta = load_package_meta()
    if filename not in meta:
        raise HTTPException(status_code=404, detail="包不存在")
    info = meta.pop(filename)

    if filename.lower().endswith(".whl"):
        target = PACKAGE_DIR / filename[:-4]
        is_dir = target.is_dir()
    else:
        target = PACKAGE_DIR / filename
        is_dir = False
    try:
        if is_dir:
            shutil.rmtree(str(target))
        elif target.is_file():
            target.unlink()
    except OSError as e:
        meta[filename] = info
        save_package_meta(meta)
        raise HTTPException(status_code=500, detail="删除包文件失败: %s" % e)

    save_package_meta(meta)
    # 清掉本进程的模块缓存与已失效的解压根 sys.path 条目：否则同进程路径
    # 在删包后仍能 import 到旧模块、重传同名包也读到旧代码。
    purge_package_modules(
        info.get("modules") if isinstance(info, dict) else None,
        target if is_dir else None)
    await audit(db, user.username, "package.delete", "package", filename,
                {"name": info.get("name") if isinstance(info, dict) else None})
    await db.commit()
    return {"message": "包 %s 已删除" % filename}
