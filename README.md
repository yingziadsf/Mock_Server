# Web 测试桩管理系统（v2.4）离线部署说明

依据《Web测试桩管理系统设计文档v2.4.md》实现的，**运行时完全离网、无需外外部网络**。
所有静态资源（JS/CSS/字体/Monaco 编辑器内核/动画库/登录背景图）均已本地化。

## 目录结构

```
Mock_Server/
├── backend/                 # FastAPI 后端
│   ├── main.py              # 应用入口（端口 5000，/mock 根路径）
│   ├── api/                 # 认证/规则/日志/脚本测试路由
│   ├── core/                # 配置/JWT/安全/数据库
│   ├── models/              # SQLAlchemy 模型（users/mock_rules/request_logs）
│   ├── services/            # Mock 引擎/混沌注入器/脚本沙箱/日志采集器
│   ├── requirements.txt     # Python 依赖声明
│   └── whl_packages/        # [离线] Linux x86_64 + Python 3.10 的 .whl 包
├── frontend/
│   ├── src/                 # Vue 3 源码
│   └── dist/                # [构建产物] 全部本地化，无 CDN 引用
│       └── assets/monaco/   # Monaco Editor Worker（本地）
├── data/                    # SQLite 数据库（运行时自动生成）
├── start.sh                 # Linux 离线启动脚本
├── start.bat                # Windows 本地启动脚本
└── verify_api.ps1           # API 全链路验证脚本（可选）
```

## 运行环境要求

| 环境 | 要求 |
| :--- | :--- |
| Linux 服务器 | Python 3.10（x86_64），无需 Node.js |
| Windows 本机 | Python 3.10+（用于本地验证） |

## 离线部署包构成（打包清单）

一键打包：

```powershell
powershell -ExecutionPolicy Bypass -File .\pack-offline.ps1
# 默认先清空 frontend/dist 重新构建，再产出 deploy_out/Mock_Server_offline-<时间戳>.zip 与 .tar.gz
# 追加 -IncludeDb 可带上现有 data/（保留已有规则与账号）
# 追加 -SkipBuild 则沿用现有 dist（脚本会检查 dist 是否落后于 src 并告警）
```

### 必须打包

| 路径 | 说明 | 体积 |
| :--- | :--- | ---: |
| `backend/` | 后端全部 `.py`（含各包 `__init__.py`），入口 `main.py` | 8.1 MB |
| `backend/requirements.txt` | 依赖声明，供离线 pip 安装 | 366 B |
| `backend/whl_packages/` | **28 个** Linux x86_64 / cp310+cp37 混合轮子（22 基础 + 6 终端依赖），离网安装的唯一来源 | 16.3 MB |
| `frontend/dist/` | 前端构建产物：`index.html` + `assets/`（含本地化 Monaco worker、codicon 字体、登录背景图） | 6.3 MB |
| `start.sh` | Linux 启动脚本（必须保持 LF 行尾） | 678 B |
| `README.md` | 部署说明与配置项 | 3.4 KB |

解压后约 **17.2 MB**，压缩包约 **12.1 MB**。

### 可选（按需）

| 路径 | 什么时候带 |
| :--- | :--- |
| `data/mock.db` + `data/avatars/` | 想让服务器沿用本机已有的 Mock 规则 / 用户 / 角色 / 头像（`-IncludeDb`）。不带则服务器首次启动自动建库并播种 `admin/admin123` |
| `verify_api.ps1` | 仅 Windows 端验证用，Linux 不需要 |

### 不要打包

| 路径 | 原因 |
| :--- | :--- |
| `frontend/node_modules/` | 仅构建期需要，体积 400 MB+ |
| `frontend/src/`、`package.json`、`vite.config.js`、`frontend/index.html` | 仅构建期需要，服务器只消费 `dist/` |
| `backend/__pycache__/`、`*.pyc` | 解释器缓存，按本机 Python 版本固化，跨环境无意义 |
| `.git/` | 版本库，不必上服务器 |
| `snap-*.cjs`、`snap-*.png` | 本机 CDP 截图脚本与截图 |
| `design-review/`、`login-restore/`、`.tmp-edge-*`、`.edge-tmp-*` | 本机过程产物 |
| `Web测试桩管理系统设计文档v2.4.md` | 设计文档，不参与运行（如需随包交付另说） |

### 关键约束

- **目标机必须是 Python 3.10 / x86_64**。`greenlet`、`pydantic_core`、`sqlalchemy` 是 `cp310` 轮子（`bcrypt` 为 `cp36-abi3`、`pycryptodome` 为 `cp35-abi3`，均兼容 3.10），装到 3.11 及以上版本会直接报 `No matching distribution found`。目标机版本不同时，需在联网的同平台机器上重新 `pip download` 换 `whl_packages/`（交叉下载命令见设计文档 §8.5）。
- 服务器**不需要 Node.js**，前端在打包时已构建完毕。
- `start.sh` 必须保持 **LF** 行尾，CRLF 会让 Linux 报 `/bin/bash^M: bad interpreter`（打包脚本会自动转换并提示）。
- `pack-offline.ps1` 必须保存为 **UTF-8 with BOM**：Windows PowerShell 5.1 在无 BOM 时按系统 ANSI（中文环境即 GBK）解码脚本，中文会整片乱码并报解析错误。
- 生产环境**必须**用 systemd 常驻（unit 模板见设计文档 §8.3），并通过环境变量 `MOCK_JWT_SECRET` 设置 JWT 签名密钥（不设置时服务会在 `data/secret.key` 自动生成随机密钥，但换机部署时密钥会变、存量登录态失效）。

## Linux 离线部署步骤

1. 将整个 `Mock_Server` 目录拷贝到服务器（scp / rsync / U 盘），例如 `/opt/web-mock-server`。
2. 执行：

```bash
bash start.sh          # 首次运行：离线安装依赖并启动
# 或依赖已安装后：
bash start.sh --run
```

3. 访问 `http://<server_ip>:5000/mock/mock_server/`，使用 `admin / admin123` 登录（**登录后强制修改密码**）。

离线安装验证（不联网）：

```bash
python3 -m pip install --no-index --find-links=./backend/whl_packages -r backend/requirements.txt
```

## Windows 本机运行

```cmd
start.bat            # 首次运行安装依赖并启动
start.bat --run      # 直接启动
```

## 配置项（环境变量/配置文件，可选）

配置优先级：默认值 < `backend/config.ini` 配置文件 < 环境变量。

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| MOCK_HOST | 0.0.0.0 | 监听地址 |
| MOCK_PORT | 5000 | 监听端口 |
| MOCK_JWT_SECRET | （自动生成 `data/secret.key`） | JWT 签名密钥。**生产环境必须设置**；未设置时首启自动生成随机密钥并写入 `data/secret.key`（换机会使存量 token 失效） |
| MOCK_JWT_EXPIRE_HOURS | 24 | Token 有效期（小时） |
| MOCK_ADMIN_USER / MOCK_ADMIN_PASS | admin / admin123 | 首次启动创建的默认管理员 |
| MOCK_MAX_LOGS | 10000 | 请求日志最大保留条数 |
| TIME_SERVICE_URL（等价 `config.ini` `url`） | 空 | 独立时间服务地址，配置后系统时间统一以它为准 |

### 独立时间服务（可选，统一系统时间）

系统内所有「获取当前系统时间」的逻辑（登录/JWT、规则更新时间、用户创建时间、
请求日志时间戳、头像文件名等）统一走 `backend/services/time_client.py`，它周期调用
独立时间服务同步权威时间并修正本机时钟漂移；**该服务不可用时自动回退到本机时间**，
不影响系统运行。

- 独立时间服务位于 `time_service/time_server.py`（Flask 实现，依赖见 `time_service/requirements.txt`），
  部署到另一台 Linux 服务器：
  ```bash
  pip install -r time_service/requirements.txt   # 安装 Flask
  python3 time_server.py                          # 默认端口 9001
  ```
  健康检查：`curl http://<ip>:9001/now`。
- 使用前用补丁包内 `backend/config.ini` 配置服务地址，例如：
  ```ini
  [time_service]
  url = http://192.168.1.100:9001
  ```
  留空则不启用，全部使用本机本地时间。

## 路径规划

| 路径 | 用途 | 认证 |
| :--- | :--- | :--- |
| `/mock/mock_server/` | 管理后台（SPA 页面） | 页面公开 |
| `/mock/mock_server/api/*` | 管理 API | 需 Bearer Token（登录除外） |
| `/mock/mock_api/{path}` | Mock 测试桩接口 | 不需要 |

## Web 终端（SSH 跳板，第四十五批）

侧边栏「终端」菜单：浏览器 → 本服务器 → SSH 到远程主机（仿 Xshell 的 Web 版）。
浏览器不直连目标主机，SSH 凭据经 AES-GCM 加密保存在服务端，任何接口不回传明文。

- **权限**：需要 `terminal:use`（使用 Web 终端）权限码，内置管理员角色默认拥有；
  在「用户管理 → 角色/权限」中给其他角色勾选后，对应用户才能看到终端菜单。
- **系统设置**：「Web 终端」卡片可配置总开关（`terminal_enabled`）、单用户并发
  会话上限（`terminal_max_sessions`，1~20，默认 5）、空闲断开分钟数
  （`terminal_idle_minutes`，1~480，默认 30）。
- **主机密钥**：TOFU 策略——首次连接弹窗确认 SHA256 指纹，信任后记入
  `data/terminal_known_hosts`；之后指纹变更直接拒绝连接（防中间人）。
  目标机重装系统后需管理员删除该文件中对应行再重连。
- **审计**：连接/断开事件写入 `terminal_audit` 表（用户、会话名、主机、来源 IP、
  原因、时长）；会话管理 CRUD 走统一操作审计。
- **新增离线依赖**：`paramiko 3.4.1`、`cryptography 41.0.7`、`PyNaCl 1.5.0`、
  `cffi 1.15.1`、`pycparser 2.21`、`websockets 11.0.3`（轮子已入 `whl_packages/`，
  `bcrypt 4.0.1` 复用现有轮子）。uvicorn 的 WebSocket 协议实现由 `websockets` 提供。

### 反向代理必须放行 WebSocket

终端走 `WebSocket /mock/mock_server/api/terminal/ws`。若前面挂了 Nginx 等反向代理，
**必须**为该路径配置 Upgrade 头透传，否则连接会 400/502：

```nginx
location /mock/mock_server/api/terminal/ws {
    proxy_pass http://127.0.0.1:5000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_read_timeout 3600s;   # 大于终端空闲断开时间，避免代理先掐线
    proxy_send_timeout 3600s;
}
```

其余路径维持原有 HTTP 代理配置即可。直连 5000 端口（无反代）无需任何额外配置。
WS 鉴权在端点内完成：同源 Origin 校验 + 首帧信封加密 token（与 HTTP 传输加密同款
RSA-OAEP + AES-GCM），token 过期由前端活动心跳续期后经 `auth_refresh` 帧同步。

### TCP 代理（同端口分流，DataGrip / VS Code 走 SSH / 数据库直连）

系统端口可同时充当 **HTTP CONNECT / SOCKS5 代理**：代理协议与 Web 服务共用同一
端口（`MOCK_PORT`，缺省 5000），按首字节自动分流，Web/WS 流量零影响。适用于
「本机无法 SSH 直连目标主机、但能访问本系统 HTTP 服务」的网络环境。

- **启用**：系统设置 → Web 终端 → 「启用 TCP 代理」开关，保存即热生效（不重启，
  对新连接立即生效、存量隧道不中断）。
- **认证**：代理客户端的用户名/密码 = **系统登录账号**（需「使用 Web 终端」权限，
  超管不旁路）；失败限流 5 分钟 5 次锁 10 分钟，另有每 IP 失败总量上限。
- **目标白名单**：设置项「允许的目标」，**留空 = 不限制**。条目语法 `host[:port]`：
  - host：精确主机名/IP、`*.example.com`（子域，不匹配裸域）、CIDR（如
    `10.0.0.0/8`）、`*`；IPv6 用 `[::1]:22` 写法
  - port：省略 = 任意、`22`、`22,3306`、`3000-4000`、`*`，可混排 `22,3306,3000-4000`
  - 条目间 OR（任一命中即放行）；≤50 条、单条 ≤200 字符；域名按客户端请求字面值
    匹配，不做 DNS 解析
- **审计**：`proxy.connect` / `proxy.disconnect`（时长、双向字节数）/ `proxy.reject`
  （原因）写入操作审计，可在审计页面查看。
- **限额**：全局并发 50、单用户并发 10；握手 10s、目标建连 10s、隧道空闲 1 小时。

**客户端配置**（代理地址 = `http://服务器IP:端口`，与 Web 服务同端口）：

- VS Code Remote-SSH（`%USERPROFILE%\.ssh\config`，需自备 connect.exe 或 ncat）：

  ```
  Host target-host
      HostName <目标IP>
      User <ssh用户>
      ProxyCommand connect.exe -H <服务器IP>:5000 -P <系统用户名>:<系统密码> %h %p
      # 或：ProxyCommand ncat --proxy <服务器IP>:5000 --proxy-type http --proxy-auth <系统用户名>:<系统密码> %h %p
  ```

- DataGrip：
  - SSH 隧道型（推荐）：数据源 → SSH/SSL → 勾选 Use SSH tunnel；代理在
    Settings → Appearance & Behavior → System Settings → HTTP Proxy →
    Manual proxy configuration 填服务器与端口，勾选 Authentication 填系统账号。
  - 数据库直连走 SOCKS5：Help → Edit Custom VM Options 加
    `-DsocksProxyHost=<服务器IP> -DsocksProxyPort=5000 -DsocksProxyUser=<系统用户名> -DsocksProxyPassword=<系统密码>`，重启 IDE。

**限制**：

- 代理是纯 TCP 中转，SSH 握手端到端加密发生在客户端与目标之间；但明文协议
  （如 MySQL）在代理段内无额外加密，建议配合白名单收紧目标。
- 若前面挂 Nginx 等 7 层反代，CONNECT 方法会被拦截，代理客户端须**直连
  `服务器:5000`**，或改用 nginx `stream`（4 层 TCP）透传该端口（不影响嗅探分流）。
- 代理需用 `python main.py` / `start.sh` / `start.bat` 启动；直接
  `python -m uvicorn main:app` 时代理不启用（只记日志），Web 服务完全正常。
- 内部实现：公网端口由 `backend/core/port_mux.py` 嗅探分流，Web 流量原样转发到
  本机内部端口（`MOCK_INTERNAL_PORT`，缺省随机）；真实 client_ip 经 ASGI 中间件
  还原，请求监控 / 登录限流 / 终端审计不受影响。

## 离线验证清单

- 浏览器开发者工具 Network 面板：所有 JS/CSS/Worker 请求均来自 `localhost:5000`，无 `cdn.jsdelivr.net` / `unpkg.com` 等外部请求。
- 断网后所有页面、动画、Monaco 编辑器功能正常。
- 后端依赖验证：`python3 -c "import fastapi, uvicorn, sqlalchemy, aiosqlite, jwt, passlib, pydantic, RestrictedPython, Crypto; print('OK')"`。
- 传输加密验证：浏览器 F12 Network 面板登录一次，`/auth/login` 请求体应为 `{"payload": ...}` 密文（看不到用户名/口令），响应体同样只有 `payload` 密文，请求头无明文 `Authorization`。
