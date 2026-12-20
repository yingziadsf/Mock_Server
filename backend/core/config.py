"""配置管理：支持环境变量覆盖的默认配置"""
import configparser
import os
import secrets as _secrets
from pathlib import Path

# 项目根目录（backend 的上一级）
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# 配置文件：backend/config.ini（独立于环境变量，用于配置时间服务地址等）
CONFIG_INI = Path(__file__).resolve().parent.parent / "config.ini"

# 前端构建产物目录
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"

# 服务配置
HOST = os.getenv("MOCK_HOST", "0.0.0.0")
PORT = int(os.getenv("MOCK_PORT", "5000"))

# 数据库
DATABASE_URL = f"sqlite+aiosqlite:///{DATA_DIR / 'mock.db'}"

# JWT 配置
# Secret 三级来源：env MOCK_JWT_SECRET > data/secret.key（首启用随机生成）
# > 启动失败。删除硬编码默认值 —— 默认 secret 等于任何人可伪造 token。
# 注意：secret 变更会使存量 token 全部失效（用户需重登一次）。
SECRET_KEY_FILE = DATA_DIR / "secret.key"


def _load_jwt_secret() -> str:
    env = os.getenv("MOCK_JWT_SECRET", "").strip()
    if env:
        return env
    try:
        if SECRET_KEY_FILE.exists():
            val = SECRET_KEY_FILE.read_text(encoding="utf-8").strip()
            if val:
                return val
        val = _secrets.token_urlsafe(48)
        SECRET_KEY_FILE.write_text(val, encoding="utf-8")
        try:
            # 尽量收紧文件权限（POSIX 600；Windows icacls 限当前用户），
            # 失败不影响启动 —— secret 本身已是随机串
            os.chmod(str(SECRET_KEY_FILE), 0o600)
            if os.name == "nt":
                import subprocess
                subprocess.run(
                    ["icacls", str(SECRET_KEY_FILE), "/inheritance:r",
                     "/grant:r", "%USERNAME%:F"],
                    capture_output=True, timeout=10)
        except Exception:
            pass
        return val
    except Exception as e:
        raise RuntimeError(
            "无法初始化 JWT secret：未设置环境变量 MOCK_JWT_SECRET，"
            "且 {} 不可写（{}）。请设置 MOCK_JWT_SECRET 或修复目录权限。".format(
                SECRET_KEY_FILE, e))


JWT_SECRET = _load_jwt_secret()
JWT_ALGORITHM = "HS256"
# 会话绝对上限：自登录时刻起算，到点必须重新登录（不受续期影响）
JWT_EXPIRE_HOURS = int(os.getenv("MOCK_JWT_EXPIRE_HOURS", "24"))
# 空闲超时：最后一次「用户操作」之后多久踢下线。
# Token 的 exp = min(签发时刻 + 空闲超时, 会话起始 + 绝对上限)，
# 只有前端活动心跳（POST /auth/refresh）会推进它，普通业务请求不续期，
# 因此 exp 本身就是「最后一次操作 + 空闲超时」的准确记录。
JWT_IDLE_MINUTES = int(os.getenv("MOCK_JWT_IDLE_MINUTES", "1440"))

# 默认管理员（可通过环境变量覆盖）
DEFAULT_ADMIN_USERNAME = os.getenv("MOCK_ADMIN_USER", "admin")
DEFAULT_ADMIN_PASSWORD = os.getenv("MOCK_ADMIN_PASS", "admin123")

# 请求体大小限制（10MB）
MAX_BODY_SIZE = 10 * 1024 * 1024

# 日志保留条数（超出自动清理最旧日志）
# 请求日志最大条数（仅 settings_store 首次迁移种子值）。
# 运行时唯一源是 settings["max_log_entries"]，勿在业务代码读本常量（S25 单源收敛）。
MAX_LOG_ENTRIES = int(os.getenv("MOCK_MAX_LOGS", "10000"))

# 日志脱敏 Header 字段
SENSITIVE_HEADERS = {"authorization", "cookie", "x-token"}


# ──────────────────────────────────────────────────────────────────
# 独立时间服务（config.ini [time_service] 节；优先级：默认值 < 配置文件 < 环境变量）
# 说明：所有「获取当前系统时间」的入口统一走 backend/services/time_client.py，
#       它周期调用该服务同步权威时间；服务不可用时回退到本机本地时间。
# ──────────────────────────────────────────────────────────────────
def _ini_value(key, default=""):
    """从 backend/config.ini 的 [time_service] 节读取配置；文件缺失/异常时返回默认值。"""
    if not CONFIG_INI.exists():
        return default
    try:
        parser = configparser.ConfigParser()
        parser.read(CONFIG_INI, encoding="utf-8")
        return parser.get("time_service", key, fallback=default).strip()
    except Exception:
        return default


# 时间服务地址（留空 = 不启用时间同步，所有时间走本机本地时间）
TIME_SERVICE_URL = os.getenv("MOCK_TIME_SERVICE_URL", "") or _ini_value("url", "")
# 单次调用超时（秒）
TIME_SERVICE_TIMEOUT = float(
    os.getenv("MOCK_TIME_SERVICE_TIMEOUT", "") or _ini_value("timeout", "3") or "3"
)
# 后台同步权威时间到本机的间隔（秒）
TIME_SERVICE_SYNC_INTERVAL = int(
    os.getenv("MOCK_TIME_SERVICE_SYNC_INTERVAL", "") or _ini_value("sync_interval", "60") or "60"
)
# 是否启用时间服务同步
TIME_SERVICE_ENABLED = bool(TIME_SERVICE_URL)
