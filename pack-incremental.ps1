<#
.SYNOPSIS
    Web 测试桩管理系统 —— 增量升级包打包脚本（仅打包变更文件）

.DESCRIPTION
    只打包「修改过的」后端 .py（按 git 变更检测）+ 前端 dist 全量 + 一键部署/回滚脚本。
    服务器上解压后执行 bash deploy.sh <安装目录> 即可增量部署；
    出问题执行 bash rollback.sh <安装目录> 一键回滚（自动使用最近的 backup_*）。

    包结构：
      Mock_Server_patch-<stamp>/
        manifest.txt        变更文件清单（deploy.sh 依此备份将被覆盖的文件）
        files/              按相对路径放置的新文件（backend/*.py 仅变更文件 + frontend/dist 全量）
        deploy.sh           一键增量部署（备份 -> 覆盖 -> 重启 -> 健康检查）
        rollback.sh         一键回滚（停止 -> 恢复最近备份 -> 重启）

    后端只打包 git 变更文件（修改/新增/未跟踪），不再全量打包：
      - 默认基准：上次打包记录的提交（deploy_out/.pack-baseline），
        首次打包无记录时基准为 HEAD（即仅未提交的变更）；
      - -Since <ref>   指定基准提交/tag，打包该基准到工作区的变更；
      - -AllBackend    恢复旧行为，打包全部后端 .py；
    前提：目标服务器后端已处于基准版本（增量包不再兜底缺失的历史文件）；
    被删除的 .py 不会从服务器自动移除（打包时告警，需要时手工清理）。
    不打包 backend/config.ini（环境专属）。
    start.sh / start.bat 仅在相对基准发生变更时入包（未变更不覆盖服务器上
    的启动脚本，保留服务器侧可能手工调整过的端口等参数）。
    依赖轮子/requirements 无变化时增量包不包含 —— 服务器无需重装依赖；
    本批次新增依赖时用 -NewWhl 指定 whl_packages 下的轮子文件名（支持通配），
    轮子会入包 files/backend/whl_packages/ 并在 deploy.sh 内离线安装。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\pack-incremental.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\pack-incremental.ps1 -NewWhl pycryptodome-*.whl

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\pack-incremental.ps1 -Since v2.9

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\pack-incremental.ps1 -AllBackend
#>
[CmdletBinding()]
param(
    [string]$OutDir = '',
    [string]$PackageName = 'Mock_Server_patch',
    [string[]]$NewWhl = @(),
    [string]$Since = '',
    [switch]$AllBackend
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Root = $PSScriptRoot
if ([string]::IsNullOrEmpty($OutDir)) { $OutDir = Join-Path $Root 'deploy_out' }

# ---- 后端变更文件检测（git 基准..工作区，仅修改/新增；-AllBackend 打包全部）----
$BaselineFile = Join-Path $OutDir '.pack-baseline'
$BaseRef = 'HEAD'
if ($Since) {
    $BaseRef = $Since
} elseif (Test-Path $BaselineFile) {
    $saved = (Get-Content $BaselineFile -Raw).Trim()
    if ($saved) { $BaseRef = $saved }
}
git -C $Root rev-parse --verify --quiet ("$BaseRef" + '^{commit}') | Out-Null
if ($LASTEXITCODE -ne 0) { throw "无效的 git 基准: $BaseRef（可用 -Since <commit|tag> 指定）" }

if ($AllBackend) {
    # 旧行为：后端全部 .py（递归、排除 __pycache__；config.ini 为环境专属不打包）
    $ChangedFiles = @(
        Get-ChildItem -Path (Join-Path $Root 'backend') -Recurse -Filter *.py -File |
            Where-Object { $_.FullName -notmatch '__pycache__' } |
            ForEach-Object { $_.FullName.Substring($Root.Length + 1) -replace '\\', '/' }
    ) | Where-Object { $_ -ne 'backend/config.ini' }
} else {
    $diffNames = @(
        git -C $Root diff --name-only --diff-filter=d $BaseRef -- backend
    ) + @(
        git -C $Root ls-files --others --exclude-standard -- backend
    )
    $ChangedFiles = @(
        $diffNames |
            ForEach-Object { ($_ -replace '\\', '/').Trim() } |
            Where-Object {
                $_ -and $_ -like 'backend/*.py' -and
                $_ -notmatch '__pycache__' -and $_ -ne 'backend/config.ini'
            } |
            Select-Object -Unique | Sort-Object
    )
    $deleted = @(
        git -C $Root diff --name-only --diff-filter=D $BaseRef -- backend |
            ForEach-Object { ($_ -replace '\\', '/').Trim() } |
            Where-Object { $_ -like 'backend/*.py' -and $_ -notmatch '__pycache__' }
    )
    if ($deleted.Count -gt 0) {
        Write-Warning ("后端文件已删除但增量包不会移除服务器旧文件（需手工清理）: " + ($deleted -join ', '))
    }
}

# 本次功能变更（仅用于 manifest 说明与追溯，实际覆盖范围见上）
# 2026-12-07 第七十二批：第三方包仓库导入路径修复——上传的 .py / .whl 包在规则脚本里
#                         import 报「找不到模块」。根因 packages/ 只被 main.py 追加进
#                         主进程 sys.path，而脚本跑的是 script_worker.py 子进程；改为沙箱
#                         模块级 ensure_package_paths()（packages/ + 每个 whl 解压根），
#                         上传/删除联动刷新与清缓存，.py 文件名强制合法标识符（422）。
# 2026-12-07 第七十一批：终端搜索框 VS Code 化——区分大小写(Aa)/全词匹配(ab)/正则(.*)三个
#                        开关，切换即重查；正则非法提示「正则无效」。仅前端。
# 2026-12-07 第七十批修复：搜索 decorations 走 registerDecoration proposed API，Terminal 需
#                          allowProposedApi:true，否则每次查找抛异常（线上搜索全挂）；
#                          另加降级兜底（decorations 失败退普通查找，搜索不中断）。仅前端。
# 2026-12-05 第七十批：终端搜索框显示匹配计数（当前第几个 / 总数 + 全部匹配高亮，仅前端）
# 2026-12-05 第六十九批：文件读写彻底弃用 SFTP（全部改 exec 通道）+ exec 写回（保留权限/属主、
#                        不断软链、临时文件 trap 清理）+ pty_fetch 注入护栏（去 Ctrl+U）
# 2026-12-05 第六十八批：选区卡顿修复（钳位 getter 零分配 + 同帧缓存 + 写回幂等；
#                        拖拽滚动定时器泄漏兜底：mousedown 前清残留拖拽态 + mouseup 清 _dragScrollAmount）
# 2026-12-05 第六十七批：终端输入卡顿（按键下发免线程池 + hover 探测复用 SFTP + 在途去重）、
#                        sudo -i 后命令被清空（重注入不再 Ctrl+U + 输入行非空不注入）、
#                        文件编辑保存不再生成 .bak 备份
# 2026-12-04 第六十六批：高亮矩形盖住文字（选区层压到文字层之下 + 鼠标模式复制后还焦点，仅前端）
# 2026-12-04 第六十五批：列选择（Alt 起手）矩形铺到提示符行/空白行 + 反向拖选钳位失效（仅前端）
# 2026-12-04 第六十四批：sudo -i 双提示符（cwd_hook 帧 clearLine）+ 提示符行选区外扩 + 提权/容器内文件链接乐观可见
# 2026-12-04 第六十三批：脚本执行提速（方案 D：独立 worker 入口不再 import main.py）+ 删死代码 + 注入 _inplacevar_
# 2026-12-04 第六十二批：su - / sudo -i / 进容器后 OSC7 钩子失效 → 检测切换命令并重注入
# 2026-12-04 第六十一批：su/容器后拖出下边缘选区铺满屏幕 + open 遇 EACCES 返回 500
# 2026-12-03 第六十批：终端选区拖到下方空白区形成满宽方块（五十九批补修，仅前端）
# 2026-12-03 第五十九批：终端选区拖拽态泄漏修复 + 偏好按账号入库 + 文件弹窗改 VS Code 布局
# 2026-12-03 第五十八批：终端 shell 通道兜底取文件（切用户 / 进容器后仍能打开文件）
# 2026-12-02 第五十七批：终端首屏双提示符修复 + Ctrl+C 无选区发送 SIGINT（仅前端）
# 2026-12-02 第五十六批：终端选区钳位（拖选不越过行内最后一个可见字符）+ 复制剥行尾空白（仅前端）
# 2026-12-01 第五十五批追加：接口详情移除「接口详情」标题与「接口说明」分区（仅前端）
$BatchChanged = @(
    '【七十二批】backend/services/script_sandbox.py（新增 ensure_package_paths：data/packages 与每个 whl 解压根入 sys.path，模块级调用覆盖 script_worker 子进程；purge_package_modules 删包清模块缓存）+ backend/api/scripts.py（上传后刷新 sys.path、删除后清缓存与失效路径、.py 文件名须合法标识符否则 422）+ tests/（test_custom_package_import.py 6/6、test_custom_package_e2e.py 6/6）'
    '【七十一批】frontend/src/components/terminal/TerminalPane.vue（搜索框 VS Code 化：输入框内嵌 Aa 区分大小写 / ab 全词匹配 / .* 正则三个开关，切换立即按新条件重查；正则非法在计数区提示「正则无效」并拦截查找；开关点击用 mousedown.prevent 保持输入框焦点）+ frontend/dist/（无后端变更）'
    '【七十批修复】frontend/src/components/terminal/TerminalPane.vue（Terminal 构造补 allowProposedApi:true——SearchAddon decorations 的 registerDecoration 是 proposed API，缺失时每次查找抛异常致搜索全挂；findNext/findPrev 加降级：decorations 抛异常退普通查找）+ frontend/dist/（无后端变更）'
    '【七十批】frontend/src/components/terminal/TerminalPane.vue（搜索框新增匹配计数 第几个/总数：订阅 onDidChangeResults + findNext/findPrev 开启 decorations 全匹配高亮；无后端变更）+ frontend/dist/'
    '【六十九批】backend/services/terminal_shell_fs.py（新增：stat/info/lines/tail/read/search/download 命令生成与解析）+ backend/services/terminal_shell_write.py（新增：exec 写回脚本，readlink -f 不断链 + chmod/chown 还原属性 + trap 清理临时文件 + mv -f 原子替换）+ backend/api/terminal_files.py（全部端点改 exec 通道，彻底移除 SFTP；/file/write 改 exec 写回 + sudo -n 重试；/file/stat 通道故障改 502 不再误报不存在）+ backend/services/terminal_cwd_hook.py（injection_block_reason + INJECT_BLOCK_TEXT 通用注入闸门）+ backend/services/terminal_service.py（pty_fetch 注入前过闸门、去掉 Ctrl+U）+ tests/（test_terminal_shell_fs.py 86 项、test_terminal_shell_write.py 24 项、test_terminal_cwd_hook.py 138 项）'
    '【六十八批】frontend/src/utils/terminal-selection.js（getLineVisibleEnd/isColumnJunkRow 复用 scratch cell 零分配；finalSelectionStart/End 钳位 getter 加同帧缓存；writeBack 幂等；installSelectionDragGuard 增加 mousedown 前清残留拖拽态 + mouseup 清 _dragScrollAmount）+ frontend/dist/（选区卡顿修复；无后端变更）'
    '【六十七批】backend/services/terminal_service.py（send_input 常规路径 put_nowait；重注入去掉 Ctrl+U + 等待窗传输入行状态）+ backend/services/terminal_cwd_hook.py（LineAssembler.has_pending + 等待窗 input_pending 闸门）+ backend/api/terminal_files.py（/file/stat 复用常驻 SFTP；/file/write 取消 .bak，posix-rename 优先）+ frontend/src/utils/terminal-file-links.js（同批 token 在途去重）+ frontend/dist/ + tests/（钩子 125 项、写回与复用用例）'
    '【六十六批】frontend/src/components/terminal/TerminalPane.vue（选区层 z-index:0 + 行层 z-index:1 的层叠兜底；鼠标模式选中即复制后 term.focus()）+ frontend/dist/（终端高亮遮挡修复；无后端变更）'
    '【六十五批】frontend/src/utils/terminal-selection.js（列选择上下沿裁边 clampColumnCorner + 反向拖选钳位修复）+ frontend/dist/（终端选区；无后端变更）'
    '【六十四批】backend/services/terminal_service.py（TerminalConnection.shell_switched 标记切换过 shell）+ backend/api/terminal_files.py（/file/stat 返回 shell_fallback；EACCES 归入兜底集合）+ frontend/dist/（cwd_hook 帧 clearLine、选区提示符行收口、文件名乐观链接）'
)

Write-Host ''
Write-Host '========================================' -ForegroundColor Cyan
Write-Host ' 增量升级包打包（第七十二批 第三方包导入路径修复 2026-12-07）' -ForegroundColor Cyan
Write-Host '========================================' -ForegroundColor Cyan
if ($AllBackend) {
    Write-Host ("   后端 .py 全量打包: {0} 个文件" -f $ChangedFiles.Count) -ForegroundColor Gray
} else {
    Write-Host ("   后端变更 .py: {0} 个文件（git 基准: {1}）" -f $ChangedFiles.Count, $BaseRef) -ForegroundColor Gray
    foreach ($f in $ChangedFiles) { Write-Host ("     + {0}" -f $f) -ForegroundColor DarkGray }
    if ($ChangedFiles.Count -eq 0) { Write-Host '     （无后端变更，本包仅前端 dist）' -ForegroundColor DarkGray }
}

# ---- 校验清单文件都存在 ----
$missing = @()
foreach ($f in $ChangedFiles) {
    if (-not (Test-Path (Join-Path $Root $f))) { $missing += $f }
}
if (-not (Test-Path (Join-Path $Root 'frontend\dist\index.html'))) { $missing += 'frontend/dist（未构建？）' }
if ($missing.Count -gt 0) { throw ("缺少文件: " + ($missing -join ', ')) }

# ---- 新增依赖轮子（-NewWhl）：入包并在 deploy.sh 内离线安装 ----
$NewWhlFiles = @()
foreach ($pattern in $NewWhl) {
    $found = @(Get-ChildItem -Path (Join-Path $Root 'backend\whl_packages') -Filter $pattern -File)
    if ($found.Count -eq 0) { throw ("未找到新增轮子: $pattern（应位于 backend/whl_packages/）") }
    $NewWhlFiles += $found
}

# ---- 暂存 ----
$stamp = Get-Date -Format 'yyyyMMdd-HHmm'
$baseName = "$PackageName-$stamp"
$Stage = Join-Path $OutDir ('_stage_inc_' + $stamp)
$Target = Join-Path $Stage $baseName
if (Test-Path $Stage) { [System.IO.Directory]::Delete($Stage, $true) }
[System.IO.Directory]::CreateDirectory($Target) | Out-Null

$filesDir = Join-Path $Target 'files'
[System.IO.Directory]::CreateDirectory($filesDir) | Out-Null

foreach ($f in $ChangedFiles) {
    $src = Join-Path $Root ($f -replace '/', '\')
    $dst = Join-Path $filesDir ($f -replace '/', '\')
    [System.IO.Directory]::CreateDirectory((Split-Path $dst -Parent)) | Out-Null
    Copy-Item $src $dst -Force
}

# start.sh / start.bat 仅在相对基准发生变更时入包（与后端 .py 同一 git 检测：
# 修改/新增/未跟踪才算变更）；未变更时不覆盖服务器上的启动脚本
$launcherDiff = @(
    git -C $Root diff --name-only --diff-filter=d $BaseRef -- start.sh start.bat
) + @(
    git -C $Root ls-files --others --exclude-standard -- start.sh start.bat
)
$LauncherFiles = @(
    $launcherDiff | ForEach-Object { ($_ -replace '\\', '/').Trim() } |
        Where-Object { $_ -eq 'start.sh' -or $_ -eq 'start.bat' } |
        Select-Object -Unique | Sort-Object
)
foreach ($launcher in $LauncherFiles) {
    if (Test-Path (Join-Path $Root $launcher)) {
        Copy-Item (Join-Path $Root $launcher) (Join-Path $filesDir $launcher) -Force
    }
}
if ($LauncherFiles.Count -gt 0) {
    Write-Host ("   启动脚本变更入包: {0}" -f ($LauncherFiles -join ', ')) -ForegroundColor Gray
} else {
    Write-Host '   启动脚本无变更，不入包（保留服务器现有 start.sh/start.bat）' -ForegroundColor DarkGray
}

# 新增依赖轮子入包 files/backend/whl_packages/（deploy.sh 离线安装）
if ($NewWhlFiles.Count -gt 0) {
    $whlDst = Join-Path $filesDir 'backend\whl_packages'
    [System.IO.Directory]::CreateDirectory($whlDst) | Out-Null
    foreach ($w in $NewWhlFiles) { Copy-Item $w.FullName (Join-Path $whlDst $w.Name) -Force }
}

# dist 全量（先清目标）
$distDst = Join-Path $filesDir 'frontend\dist'
if (Test-Path $distDst) { [System.IO.Directory]::Delete($distDst, $true) }
$roboArgs = @((Join-Path $Root 'frontend\dist'), $distDst, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP')
& robocopy @roboArgs | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy 失败（exit=$LASTEXITCODE）" }

# tests/ 目录（P4 测试体系，供服务器端验证）
$testsSrc = Join-Path $Root 'tests'
if (Test-Path $testsSrc) {
    $testsDst = Join-Path $filesDir 'tests'
    if (Test-Path $testsDst) { [System.IO.Directory]::Delete($testsDst, $true) }
    $roboArgs2 = @($testsSrc, $testsDst, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP')
    & robocopy @roboArgs2 | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy tests/ 失败（exit=$LASTEXITCODE）" }
    # 本机解释器缓存与运行时输出不入包（服务器 py3.7 用不上 cpython-313 pyc）
    Get-ChildItem -Path $testsDst -Recurse -Directory -Filter '__pycache__' |
        ForEach-Object { [System.IO.Directory]::Delete($_.FullName, $true) }
    Get-ChildItem -Path $testsDst -File | Where-Object { $_.Name -like '_*.txt' -or $_.Name -like '_*.log' } |
        ForEach-Object { [System.IO.File]::Delete($_.FullName) }
}

# ---- manifest.txt（LF）----
$manifestLines = @()
$manifestLines += "Mock_Server 增量升级包 $baseName"
$manifestLines += "生成时间: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$manifestLines += "部署前提: 服务器已按 Mock_Server_offline-20261016-1703（或更新）完成安装，"
if ($NewWhlFiles.Count -eq 0) {
    $manifestLines += "         Python 依赖轮子已就绪；本包不含依赖，无需重装"
} else {
    $manifestLines += "         本包含新增依赖轮子（files/backend/whl_packages/），deploy.sh 会离线安装"
}
$manifestLines += "内容（P0 安全 + P1 可用性 + P2 正确性 + P3 健壮性 + P4 长期架构，对应 code-review-solutions-2026-10-26.md）:"
$manifestLines += "  1) S1 沙箱 os/shutil/tempfile 代理改为默认拒绝（allowlist）："
$manifestLines += "     封死 os.system/popen/exec*/spawn* 经 __getattr__ 透传执行宿主机命令的逃逸；"
$manifestLines += "     from os import system 直接 ImportError。"
$manifestLines += "  2) S2 新增 io 代理：io.FileIO/open_code 纳入目录守卫（FileIO 用受限工厂防子类化绕过），"
$manifestLines += "     堵住 io.FileIO('/任意路径') 绕过 fs_allowed_dir 的洞。"
$manifestLines += "  3) S3 新增权限码 system:manage：settings 写入、包上传/删除挂权限门槛；"
$manifestLines += "     包列表对 rule:update 也可见；init_db 幂等补种内置管理员角色新权限码。"
$manifestLines += "  4) S6 提权防护：超管账号仅本人可改；禁止改自己的角色/直接权限；"
$manifestLines += "     非超管只能授出自己拥有的权限/角色（含角色配置）；内置管理员角色禁删。"
$manifestLines += "  5) S9 JWT secret 三级来源（env MOCK_JWT_SECRET > data/secret.key 首启随机生成 > 启动失败），"
$manifestLines += "     删除硬编码默认 secret；默认口令账号登录后强制改密（/auth/change-password）。"
$manifestLines += "  6) S5 脚本执行移出事件循环（专用线程池 max_workers=4 + 并发名额 8，满则 503）："
$manifestLines += "     修复脚本执行期间全站假死（此前同步 join 最长 60s 卡住事件循环）。"
$manifestLines += "  7) S7 超时语义修正：文案改「已停止等待结果（脚本可能仍在后台执行）」，"
$manifestLines += "     并发名额超时不释放（逼退持续超时）；/logs/stats 暴露 active_scripts/timeout_total。"
$manifestLines += "  8) S11 body 防护：Content-Length 非法 400、流式累计超 10MB 413；"
$manifestLines += "     头像/包上传改分块读取，不再全量进内存。"
$manifestLines += "  9) S20 登录失败限流：同账号+IP 5 分钟失败 5 次锁 10 分钟（429），防口令爆破。"
$manifestLines += " 10) S12 已确认无法在 py3.7 升级 python-multipart（>=0.0.18 需 3.8+，"
$manifestLines += "     3.7 可用最高 0.0.8）：CVE-2024-53981 靠反代限流兜底，书面化接受。"
$manifestLines += ""
$manifestLines += "P2 正确性修复:"
$manifestLines += " 11) S4-A 沙箱高危能力门：配置文件系统/网络/动态执行/非白名单导入需 rule:update 或"
$manifestLines += "     system:manage 权限；纯静态/沙箱全关保持零门槛（POST /rules 不设全局权限的设计不变）。"
$manifestLines += " 12) S8 下划线属性逃逸封堵：RequestContext.__getitem__ 拒绝 _ 前缀 key；"
$manifestLines += "     write_guard __setattr__/__delattr__ 及 setattr/delattr 均过滤下划线属性。"
$manifestLines += " 13) S13 规则路径唯一索引（ux_mock_rules_path_active 部分唯一索引），"
$manifestLines += "     重复路径 409；存量重复拒绝启动并打印清理指引。"
$manifestLines += " 14) S14 用户/角色同名竞态：IntegrityError → 422（不再裸 500）。"
$manifestLines += " 15) S17 时间过滤解析失败 → 422（不再静默跳过）；py3.7 fromisoformat Z 后缀预处理。"
$manifestLines += " 16) S21 chaos_config 范围校验：delay 0~60000ms、percent 0~100、"
$manifestLines += "     status_code 100~599、error body ≤10KB；执行侧 _clamp 防存量脏数据。"
$manifestLines += ""
$manifestLines += "P3 健壮性修复:"
$manifestLines += " 17) S15 日志队列上限 2000 + put_nowait 丢弃计数（dropped_logs 暴露）；"
$manifestLines += "     停机排空模式（先落库再停，最多等 5s）。"
$manifestLines += " 18) S16 tracemalloc 进程级全局态加锁串行，防并发脚本互踩。"
$manifestLines += " 19) S18 whl 解压顺序反转：先内存解析 METADATA 查重，通过后再落盘；"
$manifestLines += "     zip 炸弹校验（解压总量 ≤200MB、成员数 ≤5000）。"
$manifestLines += " 20) S19 通配规则正则 reload 时预编译，match() 直接用（不再每请求编译）。"
$manifestLines += " 21) S22 请求/响应体脱敏：mask_payload（JSON 递归 + form），"
$manifestLines += "     settings.log_body_mode = masked（默认）/full/off。"
$manifestLines += " 22) S23 _jsonify_body/_detect_string_format 下沉 services/response_format.py（分层解耦）。"
$manifestLines += " 23) S27 time_client 同步失败限频 logging（连续 3 次才 warn）+ settings GET 带 time_service_status。"
$manifestLines += " 24) S28 log_collector print → logger.exception（随 uvicorn 日志配置）。"
$manifestLines += ""
$manifestLines += "P4 长期架构改进:"
$manifestLines += " 25) S25 MAX_LOG_ENTRIES 单源收敛：config 仅作 settings 种子，运行时只读 settings。"
$manifestLines += " 26) S26 头像魔数校验 _sniff_image_magic()（纯 Python，PNG/JPEG/GIF/WEBP/BMP），"
$manifestLines += "     伪造 content-type → 422；不用 imghdr（Python 3.13 已移除）。"
$manifestLines += " 27) S29 操作审计表 audit_logs（id/timestamp/actor/action/target_type/target_id/detail JSON）"
$manifestLines += "     + helper audit()；users/roles/rules/logs/settings/package 17 处写接口插审计；"
$manifestLines += "     保留策略复用 log_retention_days。"
$manifestLines += " 28) S5 彻底版子进程脚本池：multiprocessing spawn + Process.kill() 真终止（根治 S7/S16）；"
$manifestLines += "     RequestContext.to_dict/from_dict 跨进程序列化；spawn 失败自动回退线程池。"
$manifestLines += "     （2026-12-04 方案 D 改回独立 worker 入口：subprocess.Popen 启动"
$manifestLines += "     services/script_worker.py，不再 import main.py，单次 2321ms→468ms。）"
$manifestLines += " 29) 测试体系 tests/：test_auth_matrix(10) / test_limits(7) / test_concurrent_rules(2)"
$manifestLines += "     + run_all.py + conftest.py；全量回归 101/101。"
$manifestLines += " 30) S24 拆分超长 SFC（纯重构不动功能）："
$manifestLines += "     Settings.vue 873→210 + TimeServiceCard(168) + PackageRepo(568)；"
$manifestLines += "     Users.vue 1015→760 + RolePanel(297)；"
$manifestLines += "     RuleEdit.vue 1677→404 + useRuleForm.js(571) + EditorPane(233)"
$manifestLines += "     + SandboxPolicyCard(342) + ChaosConfigCard(218) + TestPanel(89)。"
$manifestLines += ""
$manifestLines += "可用性修复（2026-10-27 QA 反馈）:"
$manifestLines += " 31) 脚本误用 request 对象（如 unquote(request)）不再报裸 KeyError: 0："
$manifestLines += "     RequestContext.__getitem__ 非字符串下标改抛带指引的 TypeError"
$manifestLines += "     （提示 URL 解码/字符串处理用 request.body）；S8 下划线 key 拦截不变。"
$manifestLines += " 32) handle() 返回非 dict（str/int 等）不再静默忽略：执行结果带 warning，"
$manifestLines += "     测试面板黄色警示条提示改为 return {...} 或 response['body']。"
$manifestLines += " 33) 子进程队列死锁修复：脚本 print 大量输出时不再超时。旧写法先 join 进程"
$manifestLines += "     再收队列，结果超过管道缓冲区时 feeder 线程阻塞、父子互相等死。改为"
$manifestLines += "     轮询 get 排水后再 join。200KB print 从超时被杀变为 0.4s 正常完成。"
$manifestLines += " 34) 测试面板全新排版 + Monaco 编辑器日/夜间主题全局适配："
$manifestLines += "     TestPanel 重设计（请求体改 Monaco 编辑器、双栏卡片布局、结果区 Tab 切换、"
$manifestLines += "     各区域限尺寸）；MonacoWrapper 自定义 mock-light/mock-dark 主题与 tokens.css"
$manifestLines += "     一脉相承，日间浅色背景(#FFF)、夜间深色背景(#1B2130)；全系统编辑器统一适配。"
$manifestLines += ""
$manifestLines += "传输加密改造（2026-10-27 安全要求：登录等用户信息传输加密，F12/抓包不出明文）:"
$manifestLines += " 35) 新增 core/transport_crypto.py：RSA-OAEP-SHA256 + AES-256-GCM 信封加密；"
$manifestLines += "     前端每请求随机 AES 密钥（RSA 包裹随请求携带、服务端零会话态），"
$manifestLines += "     token/请求体/响应体各用独立随机 nonce + AAD；解密后回填明文 Authorization，"
$manifestLines += "     路由/鉴权零改动；GET /auth/crypto-key 免认证下发公钥（自举）。"
$manifestLines += " 36) 前端 utils/transport-crypto.js（node-forge）+ request.js 拦截器统一加解密；"
$manifestLines += "     明文 JWT 不再进 Authorization 头（X-Enc-Token 携带密文），"
$manifestLines += "     登录口令/改密/用户信息全程密文；multipart 文件体不加密仅加密 token 头。"
$manifestLines += " 37) 无 X-Enc-Key 的明文调用保持兼容（既有测试/运维脚本不受影响）；"
$manifestLines += "     篡改密文 400、密钥解包失败 400、401/403 错误响应同样加密。"
$manifestLines += " 38) 新增依赖 pycryptodome==3.20.0（cp35-abi3 轮子，py37 兼容）；"
$manifestLines += "     tests/test_transport_encryption.py 25 项断言（响应原始字节不出明文）全绿。"
$manifestLines += ""
$manifestLines += "体验优化（2026-10-28）:"
$manifestLines += " 39) 规则管理搜索框扩展：统一搜索规则 ID（支持 #12 形态模糊匹配）、规则名称、"
$manifestLines += "     匹配路径、HTTP 方法、响应类型（「静态/脚本」中文标签与 static/script 均可命中，"
$manifestLines += "     响应格式一并匹配）。"
$manifestLines += " 40) 新增/修改规则页「响应模式」切换按钮选中态改为整块品牌色填充 + 反白文字"
$manifestLines += "     （不再仅描边高亮）；深色主题自动换浅蓝底 + 深字，按钮间分隔竖线随选中态联动。"
$manifestLines += " 41) 夜间模式输入框/搜索框/下拉框无描边修复：naive 深色主题下 Input /"
$manifestLines += "     InternalSelection 默认 border 为透明，themeOverrides 显式覆盖"
$manifestLines += "     border/hover/focus/disabled 描边，日/夜两主题输入类控件轮廓一致可见。"
$manifestLines += ""
$manifestLines += "布局与交互优化（2026-10-28 第二批）:"
$manifestLines += " 42) 布局常驻化改造：AdminLayout 改为常驻父路由（页面挂嵌套子路由），"
$manifestLines += "     切换菜单只替换内容区（带 fade/slide 过渡、换页自动回顶部），"
$manifestLines += "     侧边栏/顶栏不再整屏重挂载闪一下；页面标题改由路由 meta.title 驱动。"
$manifestLines += " 43) 侧边栏折叠状态持久化 localStorage（mock_server_sidebar_collapsed）："
$manifestLines += "     收起后切换菜单、刷新页面均保持收起状态，不再自动展开。"
$manifestLines += " 44) 折叠按钮图标重设计：三横线（中线短）+ 中线方向箭头，"
$manifestLines += "     展开态箭头在中线左侧指左、收起态在右侧指右，点击切换平滑换位转向；"
$manifestLines += "     悬浮时三条横线从不同方向错峰飞入归位、箭头从右上跟进（总时长约 0.77s < 1.5s）。"
$manifestLines += ""
$manifestLines += "布局与交互优化（2026-10-29 第三批）:"
$manifestLines += " 45) 折叠按钮箭头样式微调：方角折线箭头改为实心小三角（5x6px，缩小），"
$manifestLines += "     展开态三角在中线左侧指左、收起态在右侧指右，滑移+转向过渡与悬浮飞入动画不变。"
$manifestLines += ""
$manifestLines += "界面标识（2026-10-30）:"
$manifestLines += " 46) 新增浏览器标签页图标 favicon：蓝色渐变圆角方块 + 白色花括号 { } 内嵌大写 M，"
$manifestLines += "     取色品牌主色（#3B82F6→#1D4ED8）；提供 favicon.svg（矢量主图标）+"
$manifestLines += "     favicon.ico（16/32/48 三合一）+ favicon-16/32.png + apple-touch-icon.png，"
$manifestLines += "     index.html 加入对应 link 声明，16px 小尺寸下清晰可辨。"
$manifestLines += ""
$manifestLines += "体验修复（2026-10-31）:"
$manifestLines += " 47) 请求监控统计卡片环比基准修复：「上次」改为上一次查看本页面时的统计快照"
$manifestLines += "     （sessionStorage 固化本次会话基准，F5 刷新/菜单重进均不重置；localStorage"
$manifestLines += "     跨会话传递最近展示值给下次查看）；修复首次打开与初始 0 占位值做假比对"
$manifestLines += "     （虚显「较上次 >100%」）、刷新后基准退化为上一次轮询而全部「与上次持平」的问题；"
$manifestLines += "     无任何历史快照时（首次使用）不再显示假比对。"
$manifestLines += " 48) 沙箱「允许导入模块-自定义」下拉框加载图标常转不消失修复："
$manifestLines += "     SandboxPolicyCard 的 inject('ruleForm') 解构漏了 pkgsLoading，模板 :loading"
$manifestLines += "     变未定义引用，naive-ui 内部 Loading show 默认 true 导致后缀加载图标一直旋转；"
$manifestLines += "     补齐解构后加载图标仅在拉取第三方包列表期间显示。"
$manifestLines += ""
$manifestLines += "体验优化（2026-11-02）:"
$manifestLines += " 49) 系统设置第三方包上传查重提示：上传的包已存在且版本相同（含同一文件重传）时"
$manifestLines += "     不再入库/覆盖，返回 skipped 并提示「已有相同的版本，不需要上传」；"
$manifestLines += "     多文件批量上传逐个查重，整批结束汇总一条提示并单独列出其中重复项；"
$manifestLines += "     同名不同版本维持 422 拒绝（提示先删除旧包再上传）。"
$manifestLines += " 50) 沙箱自定义包下拉 :loading 防御性加固为严格布尔（!!pkgsLoading），"
$manifestLines += "     杜绝任何未定义引用触发 naive-ui Loading 默认旋转；本地实测选中模块后"
$manifestLines += "     右侧为静态箭头图标（若线上仍见旋转，请强制刷新页面清除旧 JS 缓存）。"
$manifestLines += " 51) 第三方包上传查重补齐「服务器已安装（系统）包」校验：上传前同时比对"
$manifestLines += "     已上传仓库与服务器已安装包（PEP 503 归一化同名 + 版本精确匹配），"
$manifestLines += "     命中同名同版本返回 skipped/system_installed 并提示「已有相同的版本，"
$manifestLines += "     不需要上传」，前端汇总中标注「服务器已安装」来源；系统包不可删除，"
$manifestLines += "     同名不同版本不拦截（放行入库），上传包无版本号不判相同。"
$manifestLines += ""
$manifestLines += "SCRIPT 规则脚本能力增强（2026-11-04 ~ 2026-11-05）:"
$manifestLines += " 52) 沙箱内建 soap / parse 解析辅助对象（soap_helper.py / parse_helper.py）："
$manifestLines += "     soap.parse/response/fault/envelope 处理 SOAP 报文（去命名空间、同名合 list、"
$manifestLines += "     混合文本 #text、失败返 ok=False 不抛异常）；parse.json/form/xml/soap 统一"
$manifestLines += "     解析入口；规则编辑器「插入模板」按 JSON/SOAP/XML/表单 4 格式插入可改可用的脚本模板。"
$manifestLines += " 53) SCRIPT 响应体生成三分支优先级统一（mock_engine 与 /scripts/test 同源）："
$manifestLines += "     return dict + 响应模板 `${变量} 替换 > response['body'] > return dict 无模板"
$manifestLines += "     直接序列化为 JSON（修复此前该场景输出 null）。"
$manifestLines += " 54) 脚本编辑器实时联想 + 语法检查：pythonCompletions.js 为补全单源（词表=沙箱真实"
$manifestLines += "     白名单）；POST /scripts/check 语法检查（ast.parse 精确行列 + RestrictedPython"
$manifestLines += "     编译拦截），Monaco 编辑器错误红/警告黄波浪线（防抖 600ms，过期响应丢弃）。"
$manifestLines += " 55) 插入模板「从请求报文生成脚本」（scriptGenerator.js + GenScriptDialog.vue）："
$manifestLines += "     粘贴请求头/请求体/查询参数自动识别 JSON/SOAP/XML/表单格式并解析嵌套字段清单，"
$manifestLines += "     勾选后生成逐层安全取值脚本（缺键/空数组返回 None 不报错、请求头大小写双取、"
$manifestLines += "     SOAP 走 soap.parse 两根），生成的返回字典可直接在响应模板 `${变量名} 引用。"
$manifestLines += " 56) 脚本运行报错分层：统一 error/error_type/error_detail 三字段，主信息四段式"
$manifestLines += "     （【分类】概述 + 出错位置 + 中文原因 + 提示）不混 traceback，error_detail"
$manifestLines += "     仅保留用户脚本帧调用栈（折叠展示）；语法/格式/运行时/沙箱策略/超时等分类，"
$manifestLines += "     中文语法错误翻译表；/scripts/test 与 mock_engine 同源透传。"
$manifestLines += " 57) 脚本测试弹窗布局：左侧请求配置改查询参数/请求头/请求体三页签（单编辑器实例"
$manifestLines += "     复用）；结果区编辑器 flex 撑满卡片剩余高度。"
$manifestLines += " 58) 「从请求报文生成脚本」弹窗改版：对齐脚本测试弹窗双栏卡片样式，请求体/"
$manifestLines += "     请求头/查询参数改 segment 页签 + Monaco 编辑器（单实例复用，请求体随识别"
$manifestLines += "     格式高亮），解析到的字段移至右栏（全选/清空 + 来源标签 + 嵌套缩进），"
$manifestLines += "     生成按钮推至右栏底部。"
$manifestLines += ""
$manifestLines += "AI 生成规则脚本功能（2026-11-06）:"
$manifestLines += " 59) 规则编辑器「插入模板 → AI 生成脚本」：粘贴需求描述 + 示例请求报文，"
$manifestLines += "     调用内网大模型（qwen3.6-35b / minimax2.7 等 OpenAI 兼容接口）生成可直接"
$manifestLines += "     运行的 handle(request) 脚本；取材优先级 白名单沙箱 API > Python 标准库 >"
$manifestLines += "     第三方包（不限于白名单）；生成后自动沙箱语法校验，失败回喂错误重试（≤3 轮）；"
$manifestLines += "     支持按反馈多轮细化（「按反馈修改」）；插入前自动语法检查，可提示所需沙箱开关。"
$manifestLines += " 60) 系统设置新增「AI 模型」卡片：多模型配置（名称/接口地址/模型名/API Key"
$manifestLines += "     掩码保存、留空保留原值）、逐条测试连接、默认模型与调用超时；"
$manifestLines += "     后端 ai_service.py 用标准库 urllib 调用（零新增依赖），"
$manifestLines += "     tests/test_ai_generate.py 39 项断言全绿。"
$manifestLines += " 61) AI 开关联动修复：系统设置关闭「启用 AI 生成脚本」后，规则编辑器"
$manifestLines += "     「插入模板」下拉不再显示「AI 生成脚本…」入口（取不到设置默认隐藏）；"
$manifestLines += "     关闭态下 AI 模型配置全部编辑项（模型字段/增删/测试连接/默认模型/超时）"
$manifestLines += "     置灰不可编辑，开关与保存按钮保持可用；关闭态保存跳过模型校验。"
$manifestLines += ""
$manifestLines += "设置页布局治理（2026-11-07 第二十五批 + 第二十六批）:"
$manifestLines += " 62) 全页面卡片间隙统一：.page-view 升级 flex column + gap 16px（此前无样式、"
$manifestLines += "     设置页五张卡片零间距粘连）；Monitor 统计网格 margin-bottom 移除由 gap 接管。"
$manifestLines += " 63) 设置项文字层级修复：S24 拆分的子卡片曾引用未登记令牌 --text-1/--text-3，"
$manifestLines += "     说明文字继承正文色与标题同色；.setting-* 六类提升 global.css 单源"
$manifestLines += "     （标题 14px/600/--text-primary，说明 12px/--text-secondary 7.01:1），"
$manifestLines += "     删除三处重复样式与 #18a058 字面量绿；保存按钮统一独立行右对齐。"
$manifestLines += " 64) 设置项改纵向堆叠（产品要求）：每项「标题 → 输入框 → 描述」自上而下排列，"
$manifestLines += "     控件与标题左缘对齐，行内 8px、行间 20px，描述限宽 640px；"
$manifestLines += "     9 个设置行浅/深两主题 12 项几何断言全过，"
$manifestLines += "     Monitor/Rules/Users/RuleEdit 四页零回归（Edge headless + CDP 实测）。"
$manifestLines += ""
$manifestLines += "请求监控性能优化（2026-11-13）:"
$manifestLines += " 65) 请求监控打开慢治理：GET /logs 列表只返回轻量字段（不再携带请求/响应报文大字段，"
$manifestLines += "     2000 条大报文日志单页 payload 489KB→4KB），报文完整记录走新增 GET /logs/{id}"
$manifestLines += "     详情接口按需拉取（前端点行/卡片时抽屉立即打开，报文区骨架屏加载）；"
$manifestLines += "     request_logs 表补 timestamp/response_status/duration_ms 三索引（存量库启动幂等补建），"
$manifestLines += "     /logs/stats 聚合走覆盖扫描不碰大字段（73ms→27ms）。"
$manifestLines += " 66) 移动端列表页（请求监控/规则/用户）工具栏与下方列表卡片间距修复："
$manifestLines += "     原 margin-bottom:0 紧贴首卡，改为 12px 与卡片间距同一节奏。"
$manifestLines += " 67) 只读查看器页签切换不更新修复：Monaco executeEdits 对 read-only 实例被静默拒绝，"
$manifestLines += "     外部值更新卡在旧内容（测试弹窗结果区三页签 / 请求监控详情六页签，首次切换正常"
$manifestLines += "     之后卡住）；MonacoWrapper 外部回填 executeEdits 被拒时降级模型级"
$manifestLines += "     pushEditOperations（保撤销栈、绕过只读门禁），浏览器实测连续 4 次切页签全对。"
$manifestLines += ""
$manifestLines += "Web 终端（2026-11-18 第四十五批，仿 Xshell · SSH 跳板）:"
$manifestLines += " 68) 后端：新增 terminal:use 权限码 + terminal_sessions/terminal_audit 两表（首启幂等建表）；"
$manifestLines += "     会话凭据 AES-256-GCM 密封存储（sb1: 前缀，密钥派生自 JWT_SECRET），API 永不回传明文、"
$manifestLines += "     更新留空保持原值；WS /mock/mock_server/api/terminal/ws 首帧密封 token + 同源 Origin 校验，"
$manifestLines += "     文本帧 JSON 控制 / 二进制帧裸 UTF-8 终端流；paramiko 手动 Transport + PTY(xterm-256color)"
$manifestLines += "     + 每连接读写线程泵 + 有界队列 + 空闲回收 + 全局/单用户会话上限；TOFU 主机密钥"
$manifestLines += "     （data/terminal_known_hosts，SHA256 指纹首连确认、变更拒连）；连接/断开写审计；"
$manifestLines += "     系统设置 terminal_enabled / terminal_max_sessions(1-20) / terminal_idle_minutes(1-480)。"
$manifestLines += " 69) 前端：侧栏「终端」菜单（terminal:use 可见、移动档隐藏入口）+ xterm 5.3 多标签会话页："
$manifestLines += "     会话搜索/分组折叠/双击连接/右键管理、主机密钥确认弹窗、搜索/字号/复制/粘贴/重连工具栏、"
$manifestLines += "     keep-alive 切菜单不断连、切页签保滚动历史（show:lazy 挂 pane）；系统设置「Web 终端」卡片；"
$manifestLines += "     手机档提示条 + 会话面板浮层抽屉。xterm 四包为构建期依赖，服务器无需安装。"
$manifestLines += " 70) 新增离线轮子 6 个：paramiko 3.4.1 / PyNaCl 1.5.0 / cryptography 41.0.7 / cffi 1.15.1 /"
$manifestLines += "     pycparser 2.21 / websockets 11.0.3（cp37 或 abi3，兼容目标机 Python 3.7.9），"
$manifestLines += "     deploy.sh 自动离线安装；tests/test_terminal.py 27 断言随包（鉴权矩阵/TOFU/回显/审计）。"
$manifestLines += "     验证：终端 27/27 + 全量回归 ALL PASS + 真机 UI 流 30/30（含移动档与暗色）。"
$manifestLines += ""
$manifestLines += "Web 终端增强（2026-11-19 第四十六批，会话分享 + 权限严格化 + 体验改进）:"
$manifestLines += " 71) 终端权限严格化（含 admin）：core/auth.py 新增 NO_AUTO_GRANT={terminal:use}，"
$manifestLines += "     超管有效权限=(全部权限-NO_AUTO_GRANT)∪(实际授予的 NO_AUTO_GRANT)，terminal:use"
$manifestLines += "     不再随超管身份自动获得；init_db 幂等迁移从存量内置管理员角色收回该码。admin 也须"
$manifestLines += "     到用户管理编辑自身、在直接权限勾选「使用 Web 终端」保存后才能用终端；未授权时"
$manifestLines += "     REST 403 / WS forbidden / 侧栏菜单隐藏 / 路由直达拦截提示，/me·REST·WS·前端四处口径一致。"
$manifestLines += " 72) 仅 admin 可授予权限：ensure_grantable_permissions/roles 非超管发起任何非空授权"
$manifestLines += "     （给他人/给自己/建号带权限/绑角色）一律 403；超管放行含给自己授权（update_user 自我"
$manifestLines += "     保护对超管放宽）。前端用户管理对非 admin 隐藏角色/直接权限字段、禁用角色管理，编辑超管"
$manifestLines += "     只显示一条「授予仅 admin 可操作」提示。会话分享：新增 terminal_session_shares 表，owner"
$manifestLines += "     可分享给其他用户（GET /share-candidates 标注有无终端权限 + PUT /sessions/{id}/shares），"
$manifestLines += "     被分享者在「共享给我」分组可见并可连接（凭据由服务端解密、全程不出 API），但不能编辑/"
$manifestLines += "     删除/再分享（越权 404）；取消分享即不可见不可连；删除会话/用户显式清理分享行（SQLite 不强制外键）。"
$manifestLines += " 73) 五项体验改进：① 系统设置关闭 Web 终端菜单即时隐藏+路由拦截（新增 features store 镜像"
$manifestLines += "     terminal_enabled，设置保存即时回写无需刷新）；② 通用快捷键 Ctrl+C（有选中复制/无选中 SIGINT）"
$manifestLines += "     /Ctrl+V（原生粘贴）/Ctrl+F（终端内搜索，拦浏览器查找栏），Ctrl+Shift+C/F 保留别名；"
$manifestLines += "     ③ 新建会话弹窗收窄紧凑化；④ 修复 bar 光标不闪烁（自定义关键帧覆盖）；⑤ 字符集切换"
$manifestLines += "     UTF-8/GBK/GB18030/Big5（服务端增量解码器转码、浏览器恒 UTF-8，WS encoding 帧中途切换+ack）。"
$manifestLines += "     验证：tests/test_terminal.py 27→81 断言全绿（admin 默认拒绝/自授/给他人授、非 admin 授权四类 403、"
$manifestLines += "     分享全流程含被分享者 WS 回环、删用户清理、GBK 中文回环与中途切换）；前端 dist 重建+浏览器实测。"
$manifestLines += ""
$manifestLines += "Web 终端设置面板（2026-11-19 第四十七批，仿 Xshell 会话属性）:"
$manifestLines += " 74) 终端工具栏新增齿轮「终端设置」按钮，弹窗四组设置（本机 localStorage 持久化，保存即对"
$manifestLines += "     已打开终端生效）：① 键盘与鼠标——复制粘贴双模式：鼠标模式（默认）选中即复制 + 右键粘贴 +"
$manifestLines += "     Ctrl+C 退出终端（Ctrl+Shift+C 复制兜底、Ctrl+V 屏蔽）；键盘模式 Ctrl+C 复制选中（无选中发"
$manifestLines += "     SIGINT）+ Ctrl+V 原生粘贴、右键保留浏览器菜单。② 终端——回滚保留行数 0~100000（默认 5000）、"
$manifestLines += "     光标样式（竖线/方块/下划线）、光标闪烁开关。③ 外观——字体（Cascadia Code/Consolas/JetBrains"
$manifestLines += "     Mono/Courier New）与字号 10~24；xterm 选项热更新，换字体自动重新 fit 同步远端 PTY。"
$manifestLines += " 75) 会话保持（防主机空闲断开，仿 Xshell 保持活动状态包）：设置开关 + 心跳间隔 5~300 秒（默认 60）。"
$manifestLines += "     后端 paramiko transport.set_keepalive 按间隔发 SSH 协议层心跳——不进 shell、无屏幕输出、"
$manifestLines += "     不影响运行中程序，防远端 sshd(ClientAliveInterval)/NAT/防火墙空闲掐线。WS 协议：auth 首帧携带"
$manifestLines += "     keepalive 间隔（建连即生效）+ 新增 type:'keepalive' 控制帧中途调整（服务端钳制后回 ack），"
$manifestLines += "     设置保存后全部活跃标签即时同步无需重连。开启时看门狗把心跳计为活动，平台空闲超时"
$manifestLines += "     （terminal_idle_minutes）不再触发；登录 token 有效期仍是硬边界（过期照断，认证安全线）。"
$manifestLines += " 76) 验证：tests/test_terminal.py 81→89 断言全绿（新增 keepalive：auth 带间隔建连、中途 ack 120、"
$manifestLines += "     上限钳制 300、下限钳制 5、关闭回 0、非法值回 0、心跳开关不影响回环 I/O、正常关闭）；"
$manifestLines += "     5001 端口新代码实例全量回归 89/89；前端 dist 重建。本批依赖无变化，无新增轮子。"
$manifestLines += ""
$manifestLines += "前端交互修复与侧栏品牌（2026-11-19 第四十八批）:"
$manifestLines += " 77) 终端粘贴快捷键统一 Ctrl+V：鼠标模式此前屏蔽键盘粘贴（只走右键），现两模式均放行"
$manifestLines += "     浏览器原生 paste（经 xterm textarea 进终端），右键粘贴保留；工具栏/设置面板提示文案同步。"
$manifestLines += " 78) 测试页编辑器自动换行一致性修复：wordWrap 收敛为单写入口 applyWrap（实例级 ref，"
$manifestLines += "     默认关、按钮各编辑器独立），建实例 rAF 后 / 外部回填 setValue·executeEdits 后 /"
$manifestLines += "     wrapOn 切换三处强制重申，杜绝「未点换行按钮、首次打开不换行、关闭重开后又换行」漂移。"
$manifestLines += " 79) 侧栏品牌图标换系统 logo（favicon.svg，import.meta.env.BASE_URL 兼容子路径部署）；"
$manifestLines += "     收起菜单后收起/展开按钮隐藏到 Logo 下（绝对定位叠层、默认透明），"
$manifestLines += "     鼠标悬浮 Logo 时按钮淡入可点、Logo 变淡衬底。纯前端改动，无后端/依赖变化。"
$manifestLines += ""
$manifestLines += "编辑器换行渲染护栏（2026-11-20 第四十九批）:"
$manifestLines += " 80) 根治测试页二次打开自动换行、换行按钮失效：Monaco 的换行完全由 JS 按 wordWrap"
$manifestLines += "     选项拆 .view-line 实现，.view-lines 恒为 nowrap；该渲染不变量一旦被外部样式破坏，"
$manifestLines += "     .view-line 内部出现浏览器级软换行（行号只增 1、续行无行号、词中截断），"
$manifestLines += "     换行按钮对其完全无效。现双层护栏强制不变量：applyWrap 单写入口给 .view-lines"
$manifestLines += "     上内联 white-space:nowrap（压过任何外部/继承样式，建实例同步+下一帧/外部回填/"
$manifestLines += "     按钮切换均重申），另加 scoped :deep(.view-lines) nowrap CSS 首帧兜底；"
$manifestLines += "     换行从此只由各编辑器换行按钮控制。浏览器实测首开/重开不换行、按钮开关正常。"
$manifestLines += ""
$manifestLines += "Web 终端体验修复（2026-11-26 第五十批）:"
$manifestLines += " 81) Ctrl+V 粘贴修复：xterm 键盘层此前拦截 Ctrl+V（向终端发 \x16 并阻止浏览器原生 paste），"
$manifestLines += "     导致键盘模式下 Ctrl+V 粘贴无效；现放行原生粘贴（经 xterm textarea 进终端），"
$manifestLines += "     右键粘贴保留，空态提示与设置面板文案统一为「Ctrl+V / 右键粘贴」。"
$manifestLines += " 82) 终端光标更显眼：竖线光标加宽 + 发光描边，深浅主题下均清晰可辨。"
$manifestLines += " 83) 打开终端自动聚焦命令行 + 强制英文键入：进入终端自动把焦点落到 xterm 命令行位置；"
$manifestLines += "     中文输入法组字期间的按键实时转为英文字符直发终端（组字文本不落入终端），"
$manifestLines += "     组字结束/切换菜单自动恢复，不影响其他输入框正常中文输入。"
    $manifestLines += ""
    $manifestLines += "同端口 TCP 代理（2026-11-26 第五十一批，方案B）:"
    $manifestLines += " 84) 公网端口（MOCK_PORT，缺省 5000）同时充当 HTTP CONNECT / SOCKS5 代理：core/port_mux.py"
    $manifestLines += "     监听按首字节嗅探分流（0x05→SOCKS5、CONNECT→HTTP CONNECT、其余→原样转发本机内部端口 uvicorn），"
    $manifestLines += "     Web/WS 流量零影响；真实 client_ip 经 ASGI 中间件还原（mux 登记 loopback 源端口→真实 peer），"
    $manifestLines += "     请求监控/登录限流/终端审计不受影响。须以 python main.py / start.sh / start.bat 启动"
    $manifestLines += "     （直跑 uvicorn 时代理不启用、只记日志，Web 服务完全正常）。"
    $manifestLines += " 85) 代理认证复用系统登录账号（需 terminal:use 权限，超管不旁路）；失败限流 5 分钟 5 次锁 10 分钟"
    $manifestLines += "     （core/rate_limit.py SlidingWindowLimiter，登录限流同步复用）；全局并发 50、单用户 10，"
    $manifestLines += "     握手/建连 10s、隧道空闲 1 小时。目标白名单 host[:port]（精确/*./CIDR/端口范围，留空=不限），"
    $manifestLines += "     设置页可配，≤50 条、单条 ≤200 字符；审计写 proxy.connect/disconnect/reject。"
    $manifestLines += "     纯标准库 asyncio 实现，Python 3.7.9 兼容，零新增依赖。"
    $manifestLines += " 86) 系统设置「Web 终端」卡片增「启用 TCP 代理」开关 + 「允许的目标」白名单（保存热生效不重启）；"
    $manifestLines += "     README 新增 TCP 代理章节（VS Code Remote-SSH ProxyCommand / DataGrip SSH 隧道与 SOCKS5 配置）。"
    $manifestLines += " 87) 测试对齐权限严格化：S6-③b 原期望非超管可建「权限范围内」角色→200，与第四十六批收紧后的"
    $manifestLines += "     ensure_grantable_permissions（非超管不能授任何权限）不符，改为期望 403（roles.py 注释同步修正）。"
    $manifestLines += " 88) 验证：tests/test_proxy_mux.py 43 项 + 真实服务 CONNECT/SOCKS5 隧道端到端 6/6 全绿；"
    $manifestLines += "     全量回归 20 套件全过（含 p0 修复后）。本批依赖无变化，无新增轮子。"
    $manifestLines += ""
$manifestLines += "Web 终端文件查看/编辑（2026-11-29 第五十三批，Ctrl+点击文件名直开）:"
$manifestLines += " 89) 后端 api/terminal_files.py（新增）：在既有 SSH Transport 上新开 SFTP 客户端（复用认证"
$manifestLines += "     零新增凭据，权限天然等于 SSH 用户自身），端点全 POST：/file/stat 批量探测（hover 链接）、"
$manifestLines += "     /file/open 类型+编码嗅探（魔数→text/image/archive/binary）、/file/read ≤2MB 全文、"
$manifestLines += "     /file/write 写回（mtime 冲突 409 → .bak 备份 → 临时文件+rename 原子替换）、/file/meta"
$manifestLines += "     （wc -l）、/file/lines 行区间（惰性稀疏行索引每 500 行记字节偏移、挂连接对象随断开回收）、"
$manifestLines += "     /file/search（grep -n -a 秒级搜索）、/file/tail（tail+wc 跟随用）、/file/download"
$manifestLines += "     （SFTP 分块流式 octet-stream，传输加密中间件非 JSON 直通）。默认解码=当前会话字符集"
$manifestLines += "     （BOM 无歧义优先 → 严格解码 → 嗅探链回退）；terminal:use 权限 + 连接归属校验 + 审计；"
$manifestLines += "     系统设置 terminal_file_preview_enabled 总开关（关闭后接口 403，前端另有拦截）。"
$manifestLines += " 90) 前端：xterm registerLinkProvider 悬浮异步 stat 验证文件存在才出链接，Ctrl+点击"
$manifestLines += "     （Mac ⌘ 兼容）打开；OSC 7 实时跟踪当前目录（会话建立注入 POSIX 钩子，相对路径按"
$manifestLines += "     跟踪目录解析，xterm 5.3 经 term.parser.registerOscHandler 消费）；FileViewerModal"
$manifestLines += "     弹窗占屏 3/4（75vw×75vh）可拖动/8 向缩放/双击最大化/遮罩 blur(8px) 背景不可操作，"
$manifestLines += "     全局 Esc/Ctrl+S；Monaco 编辑保存带脏状态与 409 冲突确认层；类型分流（图片直接预览、"
$manifestLines += "     压缩包/二进制给下载卡）；多页签；2MB~500MB 大文件虚拟滚动查看器（跳转/末尾/tail "
$manifestLines += "     2 秒轮询跟随/grep 搜索命中面板跳转，行窗口按需拉取内存恒定）；>500MB 拒预览引导下载。"
$manifestLines += " 91) 编辑器字符集切换：弹窗头部下拉默认=当前会话字符集（与终端显示一致），切换即按所选"
$manifestLines += "     编码强制重解码（含 UTF-8 BOM 识别；解码有损自动转只读并提示）；编辑模式有未保存"
$manifestLines += "     修改时拒绝切换，查看模式切换自动重拉。"
$manifestLines += " 92) 系统设置「Web 终端」卡片新增「启用文件预览」开关：features store 镜像即时生效"
$manifestLines += "     （关闭后 Ctrl+点击不出链接/打开提示已关闭，后端接口 403 双保险）。"
$manifestLines += " 93) 验证：tests/test_terminal_files.py 40 项全绿（paramiko 回环 SSH：自实现 SFTP 接口 +"
$manifestLines += "     exec 模拟 wc/tail/grep；覆盖开关 403、强制解码有损/干净、GBK 会话默认字符集、"
$manifestLines += "     UTF-8 会话回退嗅探 gb18030、行索引跨块计数等）；全量回归 ALL PASS；dist 重建 +"
$manifestLines += "     浏览器实测全链路（打开/编辑/Ctrl+S 落盘/.bak、6 万行跳转/搜索、3 页签、开关、"
$manifestLines += "     GBK↔UTF-8 切换）。本批依赖无变化，无新增轮子。"
$manifestLines += ""
$manifestLines += "终端文件功能真机修复（2026-11-30 第五十三批修复）:"
$manifestLines += " 94) CWD 跟踪钩子真机 bash 语法错误修复：原钩子用「2>/dev/null { …; }」包装，bash 的"
$manifestLines += "     { 是保留字、前挂重定向后不再被识别为复合命令起始，组内函数定义报"
$manifestLines += "     「syntax error near unexpected token '('」——整条钩子失败 → OSC7 拿不到当前目录 →"
$manifestLines += "     文件名 hover 链接全部失效（本地回环 echo shell 不解析语法，未能提前暴露；"
$manifestLines += "     已用 docker bash:5 复现原错误并验证修复：bash -n / 执行两次幂等 / PROMPT_COMMAND"
$manifestLines += "     正确挂载 / OSC7 序列 ESC]7;file://host/path BEL 全过）。改为裸串联函数定义 +"
$manifestLines += "     case + if 三条语句，zsh 分支不变；fish/csh/dash 冷门 shell 仍是一行报错（预期内）。"
$manifestLines += " 95) 日志采集 worker 跨事件循环静默死亡修复（py3.7）：asyncio.Queue 在模块导入期构造，"
$manifestLines += "     py3.7 的 Queue 构造时绑定导入时默认 loop；python main.py → uvicorn Server.run →"
$manifestLines += "     asyncio.run 新建 serve loop，worker 的 await queue.get() 抛"
$manifestLines += "     「Task got Future attached to a different loop」——worker 首次空闲等待即静默死亡，"
$manifestLines += "     请求日志停写（队列满只计 dropped），异常直到关停 lifespan stop() 才被挖出。"
$manifestLines += "     修复：start() 在 running loop 上下文检测并重建 queue（py3.10+ Queue 不绑 loop，"
$manifestLines += "     getattr 兜底跳过）。全量回归 21 套件 ALL PASS。本批依赖无变化，无新增轮子。"
$manifestLines += ""
$manifestLines += "终端钩子回显隐藏（2026-11-30 第五十三批修复·二）:"
$manifestLines += " 96) 打开终端时屏幕上可见的那行 OSC7 注入命令不再显示：PTY 的内核回显会把注入"
$manifestLines += "     的钩子命令原样打到屏幕上（服务端无法单行关闭 tty ECHO），且回显前面有"
$manifestLines += "     MOTD/登录横幅/首个提示符——并非会话首个字节。方案：服务端把钩子原文随"
$manifestLines += "     ready 帧（cwd_hook 字段，单源）下发，前端 createHookEchoFilter 在输出写入"
$manifestLines += "     xterm 前做流内滑动搜索，命中即剥离钩子并连行尾至多 2 个 CR/LF 一并吞除"
$manifestLines += "     （PTY ONLCR 把行尾 \\n 回显成 \\r\\n）；非匹配内容立即直通不阻塞正常输出，"
$manifestLines += "     疑似前缀的尾部字节跨块扣留、8 秒超时兜底冲洗、命中后用户手敲同样文本不受"
$manifestLines += "     影响；attach 缓冲洗洗与直推两条路径每字节恰经过一次过滤器，重连重建。"
$manifestLines += "     关键时序修复：注入从 ready 帧之前挪到之后——此前 audit 写库让出事件循环时"
$manifestLines += "     pump 的回显字节抢先入队 WS，回显赶在前端过滤器就绪之前直写上屏（本地回环"
$manifestLines += "     SSH + 浏览器实测复现并验证修复后屏幕干净：仅剩回环 shell 自身的前缀行）。"
$manifestLines += " 97) tests/test_terminal_files.py flaky 修复：「stale mtime -> 409」依赖磁盘 mtime"
$manifestLines += "     变化，回环 SFTP 的 stat mtime 是秒级精度，写回与重放同秒时绕过 409（连跑"
$manifestLines += "     偶发挂、单跑过，纯时间运气）；重放前主动把磁盘文件 mtime 推到未来，连跑/单跑"
$manifestLines += "     均 40/40 稳定。全量回归 21 套件 ALL PASS。本批依赖无变化，无新增轮子。"
$manifestLines += ""
$manifestLines += "PROMPT_COMMAND 换行拼接（2026-11-30 第五十三批修复·三）:"
$manifestLines += " 98) 修复连接远端自带 PROMPT_COMMAND 配置的会话时，每次 cd 出提示符都报"
$manifestLines += "     「-bash: PROMPT_COMMAND: line 13: syntax error near unexpected token ';;'」："
$manifestLines += "     钩子此前用「;」把自身追加到远端 PROMPT_COMMAND 头部，而远端自己的配置常以"
$manifestLines += "     分号结尾（目录跟踪如 export OLD_PWD=$PWD;），拼接产出「;;」——双分号是 case"
$manifestLines += "     专属语法，命令位置非法。改为换行拼接（$'\\n'，bash/zsh 均支持）：对空/尾分号/"
$manifestLines += "     多行/无尾分号任意原值都合法，且完整保留远端原 PROMPT_COMMAND 的多行语义；"
$manifestLines += "     幂等检测放宽为子串匹配。docker bash:5 四场景验证（尾分号/空/多行/OSC7 序列）"
$manifestLines += "     全过：OLD_PWD 等远端原功能正常、无任何 syntax error、重复注入不叠加。"
$manifestLines += "     全量回归 21 套件 ALL PASS。本批依赖无变化，无新增轮子。"
$manifestLines += ""
$manifestLines += "终端钩子回显隐藏重写（2026-11-30 第五十四批）:"
$manifestLines += " 99) 回显过滤器按 PTY 真机实证形态重写（治五十三批修复·二残留泄漏：会话打开"
$manifestLines += "     仍见钩子命令原文）：docker python:3.12-slim + apt bash/zsh/dash + pty.fork"
$manifestLines += "     采集真实回显字节流，实证三形态——①bash 提示符就绪后注入=1 份连续回显；"
$manifestLines += "     ②bash rc 期注入=内核+readline 双份回显（旧过滤器命中首份即 disable，第二份"
$manifestLines += "     整行上屏=用户所见泄漏）；③zsh ZLE 回显碎片化（换行点插 \\r\\x1b[K、边界字符"
$manifestLines += "     重复如 H\\rH、首部 X\\x08 工件），旧版连续匹配对碎片永不命中。重写为"
$manifestLines += "     锚点+SWALLOW 子序列状态机：连续 11 字符锚点定位 → 整段吞除（碎片/重复字符/"
$manifestLines += "     转义工件按子序列推进全吞，完成即弃、4KB 超限冲出）→ 行尾吞 ≤2 CR/LF →"
$manifestLines += "     回搜索剥多副本（上限 4）→ 8s 兜底；X\\x08 前缀向左扩 2 字节识别区域起点；"
$manifestLines += "     SEARCH 仅扣留锚点前缀尾，普通输出零延迟直通。真机夹具 11 条（bash 6+zsh 5+"
$manifestLines += "     dash 1）×整块+4 种分块=133 断言全过；对照探针旧过滤器 4/4 LEAK、新版 0 泄漏，"
$manifestLines += "     MOTD/提示符/报错全保留。本批仅前端（dist 重建），后端零变更、依赖无变化。"
$manifestLines += ""
    $manifestLines += "Web 终端选区钳位（2026-12-02 第五十六批）:"
    $manifestLines += " 100) 鼠标拖选不再越过行内最后一个可见字符：xterm 拖选可选进行尾空白/空 cell，"
    $manifestLines += "     复制结果尾部带空白。utils/terminal-selection.js 包装 SelectionModel 的"
    $manifestLines += "     finalSelectionStart/End（渲染/hasSelection/selectionText 同源），把选区端点"
    $manifestLines += "     收到该行最后一个非空白字符之后；跨行溢出落到全空白行时回退到上一有内容行末尾。"
    $manifestLines += "     列选择（Alt 拖矩形）保持原行为。复制三入口（工具栏/选中即复制/浏览器 copy 事件）"
    $manifestLines += "     再剥每行行尾空白兜底。验证：tests/js/test_terminal_selection.mjs 27/27 +"
    $manifestLines += "     tests/js/snap-terminal-select.cjs 真实 xterm+Edge 8/8（拖选终点钳到 hi 末尾、"
    $manifestLines += "     getSelection 无行尾空白）。本批仅前端（dist 重建），后端零变更、依赖无变化。"
    $manifestLines += ""
    $manifestLines += "Web 终端首屏提示符与 Ctrl+C（2026-12-02 第五十七批）:"
    $manifestLines += " 101) 第一次打开会话不再出现双提示符：钩子回显过滤后清掉旧提示符行，并吞掉"
    $manifestLines += "     zsh 行尾模式恢复序列与 CR/LF；OSC7/CWD 跟踪与 MOTD 真实输出保持原行为。"
    $manifestLines += " 102) Ctrl+C 两模式统一：有选中（或 Ctrl+Shift+C）复制，无选中发送 SIGINT（\x03）；"
    $manifestLines += "     不再关闭会话。关闭请用标签关闭按钮或远端 exit；输入框内保留原生复制。"
    $manifestLines += "     验证：钩子过滤器 136/136 + 真实 xterm/Edge 18/18 + 快捷键单测 7/7。"
    $manifestLines += "     本批仅前端（dist 重建），后端零变更、依赖无变化。"
    $manifestLines += ""
    $manifestLines += "Web 终端 shell 通道兜底取文件（2026-12-03 第五十八批）:"
    $manifestLines += " 103) 切用户（su/sudo）或进容器（docker exec）后 Ctrl+点击文件名不再打不开：根因两层——"
    $manifestLines += "     OSC7 钩子只注入在会话初始 shell，su/docker exec 起的新 shell 没有钩子（CWD 跟丢）；"
    $manifestLines += "     SFTP 身份恒为 SSH 登录用户、命名空间恒为宿主/跳板机（提权后读不到、容器内路径不存在）。"
    $manifestLines += "     降级链路 /file/open：SFTP 404/422/502 → C1 exec 通道（登录用户身份、独立 stdio，"
    $manifestLines += "     路径以跟踪 CWD 补全为绝对路径，可配 sudo）→ C2 PTY 注入（euid 与命名空间跟随当前"
    $manifestLines += "     shell，路径以原始 token 交 shell 自行解析，不依赖 OSC7）→ 仍失败返回原错误。"
    $manifestLines += " 104) 标记协议与流内捕获：注入 printf 私有 OSC 标记（ESC]__MOCKF;<sess>;<seq>;<size>;<readable>BEL）"
    $manifestLines += "     + base64 载荷（head -c 限长、tr -d '\\n'）+ 结束标记；sess 每请求随机防伪造。"
    $manifestLines += "     载荷在 TerminalConnection 的 reader 线程内整段扫除——不进 WS、不上屏、不进审计；"
    $manifestLines += "     跨块扣留标记前缀尾、超 2MB 中止回吐、8/12s 超时兜底。命令用「子 shell + stty -echo +"
    $manifestLines += "     trap 恢复」包裹，Ctrl+C 或异常退出后回显自动还原，不污染用户 shell 与 rc 文件。"
    $manifestLines += " 105) 前端：WS 新增 shell_fetch 控制帧（携带 cmd 原文），复用钩子回显过滤器（maxCopies=2）"
    $manifestLines += "     剥掉命令行回显；降级取得的文件以只读页签打开（内容/字符集查看可用，保存/下载/改编码"
    $manifestLines += "     禁用并给出原因），信息条标注「shell 通道（当前会话/exec，只读）」；SFTP 恢复后"
    $manifestLines += "     重开页签自动回到可编辑态。系统设置「Web 终端」新增「shell 通道兜底」开关"
    $manifestLines += "     （terminal_shell_fetch_enabled，默认开，只读 ≤2MB）。"
    $manifestLines += " 106) 验证：tests/test_shell_fetch_scan.py 33 项（命令模板/1~4096 分块/假标记直通/超限中止/"
    $manifestLines += "     截断/非法 base64）+ tests/test_terminal_files.py 48 项（C1 via=exec、C2 via=pty、"
    $manifestLines += "     载荷不进 WS 二进制流、控制帧带 cmd、可重复打开、不存在仍 404）+ 全量回归 22 套件"
    $manifestLines += "     ALL PASS；dist 重建（128 资源、清理 45 个孤儿哈希）+ 界面实测。依赖无变化，无新增轮子。"
    $manifestLines += ""
    $manifestLines += "Web 终端：选区拉伸修复 / 偏好入库 / 文件弹窗布局（2026-12-03 第五十九批）:"
    $manifestLines += " 107) 选中内容后蓝色选区会向下拉伸盖住多行形成矩形（选中 .sh 文件名复现）：根因是 xterm"
    $manifestLines += "     SelectionService 把 mousemove/mouseup 挂到 document，而 _handleMouseMove 不校验"
    $manifestLines += "     按键状态；mouseup 丢一次（窗口外松手 / dragstart 接管 / 切窗口）监听就永久残留，"
    $manifestLines += "     之后任意鼠标移动都把 selectionEnd 拉到光标所在行，中间行满宽渲染即为一块矩形。"
    $manifestLines += "     修复 installSelectionDragGuard：捕获阶段旁听 mousemove，buttons===0 且内部拖拽态仍在"
    $manifestLines += "     时清 _dragScrollAmount、_removeMouseDownListeners()、refresh(true)，选区停在泄漏当下；"
    $manifestLines += "     dragstart / window blur 同样收尾。行尾钳位（单行/整行/折行续行）行为不变。"
    $manifestLines += " 108) 终端偏好按账号入库：新表 terminal_preferences（user_id 主键，settings/ui/encodings"
    $manifestLines += "     三段 JSON），GET/PUT /terminal/preferences 按组增量合并，后端二道白名单与钳制"
    $manifestLines += "     （心跳 5~300、回滚 0~100000、字号 10~24、字符集 normalize、会话 id 正整数）。"
    $manifestLines += "     localStorage 降为「首屏即时缓存」，服务端为权威；服务端无记录时把本地偏好自动"
    $manifestLines += "     推上去（老用户无感迁移）；登出/被踢清理内存与本地缓存，避免换账号串数据。"
    $manifestLines += "     建表走启动时 create_all，存量库自动补表，无需迁移脚本。"
    $manifestLines += " 109) 文件查看/编辑弹窗改 VS Code 式布局：顶部工具栏（左：保存/重新加载/编辑/下载；"
    $manifestLines += "     右：字符集/关闭）常驻，不再随页签状态增减，不可用时禁用并给原因 tooltip；下方页签栏"
    $manifestLines += "     合并原信息条的路径/大小/修改时间（省掉一整行高度）；拖动改为把手与工具栏空白区可拖，"
    $manifestLines += "     避免整条标题栏可拖导致误拖。"
    $manifestLines += " 110) 验证：test_terminal 89/89、test_terminal_files 49/49、test_terminal_prefs 36/36、"
    $manifestLines += "     选区拖拽守卫 8/8（含基线泄漏复现）、选区既有 27/27、快捷键 7/7、真实 xterm 选区 8/8、"
    $manifestLines += "     终端偏好 UI 11/11（真实浏览器改设置→入库→清 localStorage 重登仍回显）、"
    $manifestLines += "     文件弹窗布局 16/16（深浅两主题）。dist 重建，依赖无变化。"
    $manifestLines += ""
    $manifestLines += "终端选区拖到下方空白区形成满宽方块（2026-12-03 第六十批 · 五十九批补修）:"
    $manifestLines += " 111) 上一批修的「拖拽态泄漏」确实存在，但不是用户这次看到的那块方块。本批用真实页面"
    $manifestLines += "     复现（真实 CSS / 真实 fit / 真实鼠标事件）拿到确切成因：窄终端里 ls -ltr 折行后"
    $manifestLines += "     只占 6 个视觉行，下面整屏空白；用户在某行内容上按下、往下拖（手滑/惯性/想拖到"
    $manifestLines += "     行尾），终点落到空白行，旧 clampFinalPoint 把空白行终点「回退到上一个有内容行」，"
    $manifestLines += "     选区从起点行一路跨过去，xterm 对跨行选区按整行满宽渲染 → 中间每行一条满宽色带，"
    $manifestLines += "     视觉上就是一块盖住好几行的蓝色方块（实测 DOM: w=396 h=140，7 行高）。"
    $manifestLines += " 112) 修复：终点落在完全没有内容的行时，直接收回起点行的可见末尾（空白行没有可选"
    $manifestLines += "     字符，拖过去基本是手滑或拖出界，本意仍是选起点那一行）；终点停在有内容的行上时"
    $manifestLines += "     不受影响，多行选择保持原样。"
    $manifestLines += " 113) 对照实测（同一内容同一动作，只换新旧两份 terminal-selection.js）：修复前"
    $manifestLines += "     fs=[6,2] fe=[20,10] 最大矩形 w=396 h=140、选中文本跨 6 行；修复后 fs=[6,2]"
    $manifestLines += "     fe=[44,2] 最大矩形 h=0 + 起点行 11 字符。图 selection-fix-compare.png。"
    $manifestLines += " 114) 验证：test_terminal_selection 28/28（新增「空白行收回起点行」「终点在有内容行"
    $manifestLines += "     时多行选择保持」两条）、snap-selection-real 8/8（真实页面：行内拖选 / 跨折行选"
    $manifestLines += "     完整文件名 / 松手后移动选区不变 / 拖到视口下方空白行 / 拖出终端底边 / 续行内"
    $manifestLines += "     拖选）、拖拽守卫 8/8、快捷键 7/7、真实 xterm 选区 8/8；后端 test_terminal"
    $manifestLines += "     89/89、test_terminal_files 48/48、test_terminal_prefs 36/36 无回归。"
    $manifestLines += "     本批仅前端（dist 重建），后端零变更、依赖无变化。"
    $manifestLines += ""
    $manifestLines += "su/容器后拖出下边缘选区铺满屏幕 + open 遇 EACCES 返回 500（2026-12-04 第六十一批）:"
    $manifestLines += " 115) 选区往下外扩（第三个形态）：真机环境（docker python:3.12-slim + openssh-server，"
    $manifestLines += "     fileuser → su - → root，44 个 root 独有文件）复现——xterm 的 _dragScroll 在指针"
    $manifestLines += "     离开终端可视区时把终点强行设为「整行宽 + 缓冲区最后一行」。su 之后 ls 输出填满"
    $manifestLines += "     屏幕，要选的两个文件正好贴着下边缘，手抖出界 → 选区从按下行一路铺到底，中间行"
    $manifestLines += "     满宽渲染 = 多行色块；只有最后两个文件会中，因为只有它们贴边。"
    $manifestLines += "     修复：_dragScrollAmount > 0 且缓冲区已到底（viewportY >= baseY）时，终点收回"
    $manifestLines += "     起点行可见末尾，并写回 model.selectionEnd（否则松手后 flag 归零会弹回）；"
    $manifestLines += "     缓冲区还能滚时不干预。实测拖出下边缘 10px：fe 从 [33,62]（3 行高色块）"
    $manifestLines += "     → [52,58]，只选中 dbc_loader.sh。"
    $manifestLines += " 116) shell 通道兜底形同虚设（顺带查出）：stat 能过但 open 被拒（root 独有 600 文件）"
    $manifestLines += "     时 paramiko 抛 PermissionError，接口直接 500；兜底判据只认 404/422/502，"
    $manifestLines += "     于是 shell 通道一次都没被尝试。修复：sftp.open 包 try/except，EACCES/EPERM"
    $manifestLines += "     → 403 permission，兜底集合加 403。修复后同场景 via=pty、只读可看。"
    $manifestLines += " 117) 排除项（用户猜的方向）：取文件本身不污染终端——同一终端里对比「打开文件前/后」"
    $manifestLines += "     的选区 fs/fe/矩形完全一致，屏幕无 base64 残留、无重复提示符。"
    $manifestLines += " 118) 顺带修掉一个静默坑：clampFinalPoint 的 catch { return p } 会吞掉新分支里的"
    $manifestLines += "     ReferenceError，整个钳位无报错失效；已改正并靠单测复核。"
    $manifestLines += " 119) 验证：test_terminal_selection 30/30（新增 2 条 dragScroll 断言）、"
    $manifestLines += "     snap-selection-su-real 真实 su 环境 6/6、拖拽守卫 8/8、快捷键 7/7、"
    $manifestLines += "     真实 xterm 选区 8/8；后端 test_terminal 89/89、files 48/48、prefs 36/36。"
    $manifestLines += "     已知限制：sudo -i / docker exec 起的新 shell 不继承 OSC7 钩子，CWD 会停在旧"
    $manifestLines += "     目录（文件名可能识别不成链接），留待后续批次；su 不带 - 时多半仍可用。"
    $manifestLines += "     【第六十二批已修】见下条。"
    $manifestLines += ""
    $manifestLines += "su - / sudo -i / 进容器后 OSC7 钩子失效（2026-12-04 第六十二批）:"
    $manifestLines += " 120) 现象：su - / sudo -i / docker exec -it … bash 之后，ls 的文件名不再是可点击"
    $manifestLines += "     链接，状态栏 cwd 停在切换前目录（普通 cd 正常）。"
    $manifestLines += " 121) 根因：钩子靠 PROMPT_COMMAND（bash）/ precmd_functions（zsh）在出提示符时吐"
    $manifestLines += "     OSC 7，而 su - 起的是新的 login shell 进程，只读 /etc/profile 与"
    $manifestLines += "     ~/.bash_profile，不继承父 shell 的 PROMPT_COMMAND；容器里更是另一套环境。"
    $manifestLines += "     钩子随旧 shell 消失，前端再收不到 OSC 7。与取文件功能无关（已实测排除）。"
    $manifestLines += " 122) 方案：不往 PTY 塞探测命令。后端新增 terminal_cwd_hook.py 三层判定——"
    $manifestLines += "     LineAssembler 把按键还原成命令行；is_shell_switch_command 识别 su / sudo -i /"
    $manifestLines += "     bash|zsh|sh|dash / docker exec|run|attach / ssh / tmux 等（su -c、bash x.sh、"
    $manifestLines += "     docker ps、sudo -u root bash 均正确区分）；ShellSwitchWatch 要求「输出与输入各"
    $manifestLines += "     静默 0.7s + 非备用屏幕（vim/less 里绝不插字）+ 末段不是密码提示 + 提交后旧钩子"
    $manifestLines += "     未再吐 OSC 7」四条全过才放行，30s 兜底。放行后先发 {type:cwd_hook} 控制帧再写"
    $manifestLines += "     PTY（Ctrl+U + 钩子 + 换行）。宁可漏注入（回到修复前）也绝不误注入密码/编辑器。"
    $manifestLines += " 123) 注入文本可移植：原 CWD_HOOK 的 bash 专属语法 `$'\n' 与 zsh 数组 += 会让 dash 报"
    $manifestLines += "     Bad substitution。新版改用 _mk_nl=`$(printf '\n_') + `$`{_mk_nl%_} 取裸换行、"
    $manifestLines += "     数组语法收进 eval '' 并挂 `$ZSH_VERSION 守卫（不执行就不解析），末句直接调一次"
    $manifestLines += "     钩子让第一帧 OSC 7 立刻发出。真机 bash/dash/zsh -n 全通过，dash 执行零报错，"
    $manifestLines += "     bash 连 source 两次仍只有 1 个钩子引用（幂等）。"
    $manifestLines += " 124) 前端：新增 cwd_hook 控制帧，复用第五十四批回显状态机"
    $manifestLines += "     （maxCopies 2 / deadlineMs 12000 / clearLine:false——注入点在提示符之后，"
    $manifestLines += "     擦行会把用户提示符一起抹掉）。"
    $manifestLines += " 125) 验证：test_terminal_cwd_hook 114/114；真机 test_terminal_su_hook_live 16/16"
    $manifestLines += "     （docker + openssh-server，fileuser → su -：修复前 4 项复现、修复后 6 项生效，"
    $manifestLines += "     含 cwd_hook 帧带原文、回显进字节流、无语法错误、提权身份保留）；"
    $manifestLines += "     test_hook_echo_filter 145/145（含「剥完回显后新 shell 的 OSC 7 仍到达解析器」"
    $manifestLines += "     ——吃掉 OSC 7 等于没修）；后端 test_terminal 89/89、files 48/48、prefs 36/36、"
    $manifestLines += "     前端选区 30/30、拖拽守卫 8/8 无回归。"
    $manifestLines += " 126) 部署：后端 .py 变更需重启服务；前端 dist 全量替换后须 Ctrl+Shift+R 强刷"
    $manifestLines += "     （新 chunk Terminal-q3AyNHTG.js）。无 DB 变更、无新依赖。"
    $manifestLines += " 127) 未覆盖边界（漏注入 = 回到修复前，不影响既有功能）：远端脚本/别名自动起的"
    $manifestLines += "     shell 不会被识别；ssh 到对端后钩子能否生效取决于对端 rc；screen/tmux 内部"
    $manifestLines += "     再切 shell 未做真机验证。"
    $manifestLines += ""
    $manifestLines += "脚本规则单次耗时从 400ms 涨到 1900ms（2026-12-04 第六十三批，方案 D）:"
    $manifestLines += " 128) 现象：脚本规则单次调用耗时约 400ms 涨到 1900ms；渲染次数变多后疑似更慢。"
    $manifestLines += " 129) 根因：与「调用次数累积」无关（串行 40 次耗时持平、句柄/内存/RSS 无漂移）。"
    $manifestLines += "     真因是每次脚本调用都 spawn 一个全新 Python 子进程，而 spawn 会把服务端的"
    $manifestLines += "     __main__ 侧模块重新 import 一遍（script_sandbox 由 main.py 导入），等于把"
    $manifestLines += "     FastAPI + 全部路由 + paramiko 复制进子进程。实测拆解：裸解释器 185ms、"
    $manifestLines += "     import 沙箱模块后 443ms、import 完整 main.py 后 2309ms。线上 1900ms 与此吻合。"
    $manifestLines += " 130) 方案 D：新增 backend/services/script_worker.py 独立 worker 入口（只 import 沙箱，"
    $manifestLines += "     绝不 import main.py）；_execute_script_subprocess 改为 subprocess.Popen +"
    $manifestLines += "     stdin/stdout 单行 JSON 协议（结果行前缀 __MOCK_SCRIPT_RESULT__:，可容忍"
    $manifestLines += "     stdout 杂音），超时仍 proc.kill() 真终止，finally 兜底防孤儿进程。"
    $manifestLines += "     只有 Popen 启动失败才回退线程池——旧实现任何异常都回退，把脚本执行错误"
    $manifestLines += "     误判成「子进程不可用」。每次仍是全新进程，脚本状态不跨请求，隔离语义不变。"
    $manifestLines += " 131) 顺带修两个缺陷：① script_sandbox.py 内 execute_script_async 定义了两次"
    $manifestLines += "     （前者为死代码，后者覆盖），已删除死代码；② 沙箱 globals 未注入"
    $manifestLines += "     _inplacevar_，脚本里 n += 1 会抛 NameError，现自行实现 12 个运算符映射"
    $manifestLines += "     （py3.7 与 py3.13 行为一致）；d['k'] += 1 仍按 RP 策略拒绝，安全边界未放宽。"
    $manifestLines += " 132) 验证（真实服务端到端）：单次脚本 2321ms → 468ms（降 79.8%），静态规则"
    $manifestLines += "     13ms 不变；串行 8 次均在 455~595ms 无上升趋势；死循环 2s 超时准点返回且"
    $manifestLines += "     残留子进程 0；200KB print 0.46s 正常回收完整输出；并发 4/8 的 p50 分别为"
    $manifestLines += "     569/1102ms。回归：死锁 7/7、errors 14/14、inplace 17/17、check ALL OK、"
    $manifestLines += "     sandbox_escape 26/26。"
    $manifestLines += " 133) 部署：新增文件 backend/services/script_worker.py 必须入包（缺它脚本规则会"
    $manifestLines += "     执行失败）；后端 .py 变更需重启服务。无 DB 变更、无新依赖。"
    $manifestLines += " 134) 未解决（需周知）：max_workers 仍为 4，并发 16 时仍有排队（约 1852ms）。"
    $manifestLines += "     单次成本已降到底，尾巴是槽位不足；需要更高并发时把 4 调到 16"
    $manifestLines += "     （16 并发最慢约 600ms，代价是常驻执行进程数上限同步增加）。"
    $manifestLines += ""
    $manifestLines += "Web 终端 sudo -i / 容器三处回归修复（2026-12-04 第六十四批）:"
    $manifestLines += " 135) sudo -i 之后提示符显示两遍（免密码情形最明显）：注入序列是 Ctrl+U + 钩子 + 回车，"
    $manifestLines += "     注入点在新 shell 第一个提示符之后；前端过滤器只吞钩子原文，clearLine 为 false 不擦"
    $manifestLines += "     旧提示符，注入行末尾的回车换行又被 EOL 状态一并吞掉，新提示符就地重绘 → 同一行"
    $manifestLines += "     两个提示符。修复：cwd_hook 控制帧改 clearLine:true（吞完回显补 CR+ESC[K 擦旧"
    $manifestLines += "     提示符行），首屏 ready 帧保持原样（会话第一行没有旧提示符可擦）。"
    $manifestLines += "     真实字节流 xterm 重放对照 4/4：false 一行两个、true 一行一个。"
    $manifestLines += " 136) 选当前目录最后两个文件仍往下外扩：第五十九~六十一批修的「拖拽态泄漏 / 拖到空白行 /"
    $manifestLines += "     拖出底边」都成立，但漏了第三种落点——提示符行。提权或进容器后 ls 输出常正好填满"
    $manifestLines += "     屏幕、提示符留在最后一行，它是非空行，空白行判据管不到，选区从起点行一路跨到"
    $manifestLines += "     提示符行、中间行满宽渲染成色块。修复：clampFinalPoint 新增判据——终点行在起点行"
    $manifestLines += "     下方，且「终点行 == 光标所在行」或「行文本像 shell 提示符」（行尾 `$、#、%、"
    $manifestLines += "     ❯、➜ 或 PS …> 且行内带提示符上下文）时，终点收回起点行可见末尾。仅在普通"
    $manifestLines += "     缓冲区生效（vim/less 备用屏幕不收口）。单测 41/41，真实 xterm 拖拽对照 6/6。"
    $manifestLines += " 137) sudo -i（免密码）/ kubectl exec 进容器后打不开文件：/file/stat 走 SFTP，只认 SSH"
    $manifestLines += "     登录用户；/root 是 0700、容器内路径在宿主不存在 → exists=false → 文件名根本不挂"
    $manifestLines += "     链接。第五十八批的 shell 通道兜底挂在 /file/open 上，救不了「链接不出现」。"
    $manifestLines += "     修复后半：后端 /file/stat 顶层返回 shell_fallback（会话切换过 shell 且"
    $manifestLines += "     terminal_shell_fetch_enabled 开启）；前端对 SFTP 未命中且「像文件名」的候选挂乐观"
    $manifestLines += "     链接（含 / 或 ~ 前缀，或 名字.字母扩展名），Ctrl+点击仍由 /file/open 的"
    $manifestLines += "     C1 exec → C2 PTY 通道在真实 euid/命名空间里验证并读取。只放宽链接可见性，"
    $manifestLines += "     不放宽读取权限，读不到照旧报错；ls -l 的权限串/root/3192/Dec/日期均被规则排除。"
    $manifestLines += " 138) 验证：选区 41/41、字节流渲染 4/4、回显过滤器 145/145、文件名规则 29/29、"
    $manifestLines += "     乐观链接行为 14/14、真机提权取文件 7/7、cwd_hook 114/114、"
    $manifestLines += "     test_terminal_files 50/50、test_terminal 89/89、test_terminal_prefs 36/36。"
    $manifestLines += " 139) 部署：前端 dist 全量替换后须 Ctrl+Shift+R 强刷（新 chunk Terminal-BEO_DgPW.js）；"
    $manifestLines += "     后端两个 .py 变更需重启服务（deploy.sh 已自动处理）。无 DB 变更、无新依赖、"
    $manifestLines += "     无新增轮子。已知限制：乐观链接会让日志正文里的 xxx.log 也带下划线（点了提示"
    $manifestLines += "     文件不存在，不会误读）；隐藏文件暂不挂链接；极简 PS1 只能靠「光标行」判据兜。"
    $manifestLines += ""
    $manifestLines += "Web 终端 列选择矩形外扩 / 反向拖选修复（2026-12-04 第六十五批，仅前端）:"
    $manifestLines += " 140) 框选目录下的文件仍往下外扩（高亮盖住文件行 + 下方两行）：用户走的是列选择——xterm 在"
    $manifestLines += "     Windows 上按住 Alt 起手拖即 COLUMN 模式（矩形），第五十六批的钳位对列选择直接放行，"
    $manifestLines += "     矩形可一路铺到提示符行和下方空白行。另一条：反向拖选（起点在下、终点在上）时钳位拿"
    $manifestLines += "     裸锚点行当起点行比对，判据整体错位、钳位失效（从提示符行起手上拖是 3 行满宽）。"
    $manifestLines += " 141) 修复（utils/terminal-selection.js）：列选择保留矩形语义，只裁掉首尾「没有可选内容」"
    $manifestLines += "     的行（选区列范围内全空白，或光标所在行），先裁底再裁顶、至少留一行；起点行改取"
    $manifestLines += "     视觉起点；反向时不写回锚点（写回会把锚点挪走，继续上拖变多行块）；备用屏幕"
    $manifestLines += "     （vim/less）不裁光标行。"
    $manifestLines += " 142) 验证：选区单测 55/55（新增 14 例）、真实 xterm + CDP 真鼠标 17/17（HEAD 版 10/17）、"
    $manifestLines += "     拖拽守卫 8/8、快捷键 7/7、回显过滤器 145/145。像素对照：Alt 拖到提示符行 3 行→2 行；"
    $manifestLines += "     Alt 拖到空白行 5 行→2 行；提示符行起手反向拖 3 行满宽→1 行。"
    $manifestLines += " 143) 部署：前端 dist 全量替换后须 Ctrl+Shift+R 强刷（新 chunk Terminal-CahUlzSk.js）；"
    $manifestLines += "     本批无后端变更、无 DB 变更、无新依赖、无新增轮子。提示：不需要矩形选择时不要按住"
    $manifestLines += "     Alt 拖选（Alt 起手 = 列选择是 xterm 固有行为，本批未改动该行为）。"
    $manifestLines += ""
    $manifestLines += "Web 终端 高亮矩形盖住文字修复（2026-12-04 第六十六批，仅前端）:"
    $manifestLines += " 144) 框选文件名后高亮矩形内的文字看不见（只剩矩形右边界外的字符，例如 .sh 文件名只剩"
    $manifestLines += "     最后一个 h），只在「复制粘贴模式 = 鼠标」时出现。机制：xterm 的选区层是"
    $manifestLines += "     position:absolute; z-index:1，文字在 .xterm-rows 的静态流里；浅色主题选区底色"
    $manifestLines += "     #DBEAFE 完全不透明，xterm 靠给每个被选单元格挂 .xterm-decoration-top"
    $manifestLines += "     （relative + z-index:2）把文字抬到选区层之上，抬升一旦没生效，矩形内文字被整片"
    $manifestLines += "     涂掉、边界外的字符仍可见。鼠标模式独有的一步是 mouseup 静默复制，http 内网走"
    $manifestLines += "     隐藏 textarea + execCommand 回退，抢走焦点后终端 blur、整屏按 inactive 选区重绘，"
    $manifestLines += "     这一轮重绘就是触发点（本地只能摘类复现机制，未能复现那次 DOM 复用时序）。"
    $manifestLines += " 145) 修复（TerminalPane.vue）：①层叠兜底——.xterm-selection 压到 z-index:0、"
    $manifestLines += "     .xterm-rows 设 position:relative + z-index:1，文字永远在选区之上，高亮靠被选单元格"
    $manifestLines += "     自身背景色照常显示，不再依赖 xterm 的抬升；②鼠标模式选中即复制后 term.focus()，"
    $manifestLines += "     把被 execCommand 抢走的焦点还给终端（原缺陷：选中后继续键入的字符全部丢失）。"
    $manifestLines += " 146) 验证：新增 tests/js/test_terminal_selection_visibility.cjs 11/11（真实 xterm + CDP"
    $manifestLines += "     真鼠标；摘掉 xterm-decoration-top 后文字墨迹 6992 像素里 0 个 → 带兜底 263 个）；"
    $manifestLines += "     NO_GUARD=1 反证 FAIL 证明兜底生效；列选回归 17/17、选区单测 55/55、拖拽守卫 8/8、"
    $manifestLines += "     快捷键 7/7、回显过滤器 145/145。部署：dist 全量替换后 Ctrl+Shift+R 强刷"
    $manifestLines += "     （新入口 Terminal-D2AURuJY.js + Terminal-BNWx_INg.css）；无后端/DB/依赖变更。"
    $manifestLines += ""
    $manifestLines += "Web 终端 输入卡顿 / su·sudo -i 后输入丢失 / 保存留 .bak 修复（2026-12-05 第六十七批）:"
    $manifestLines += " 147) 终端输入卡顿、回车后结果迟迟不返回：按键下发（send_input）每个字符都走一次"
    $manifestLines += "     默认线程池 run_in_executor，而同一线程池也跑 SFTP 等阻塞任务，hover 文件名探测"
    $manifestLines += "     一忙按键就排队；同时 /file/stat 每次请求都新建并关闭一个 SFTP 会话（多轮往返），"
    $manifestLines += "     与 shell 通道共用同一条 SSH transport，进一步拖慢终端 I/O。"
    $manifestLines += " 148) 修复：①send_input 常规路径 put_nowait 直入队，仅在输入队列满时退到线程池"
    $manifestLines += "     （背压不变）；②/file/stat 按连接复用常驻 SFTP 客户端（通道/传输失效自动重建）；"
    $manifestLines += "     ③前端链接探测对同一批 token 在请求在途期间去重（xterm 滚动时会反复重问同一行）。"
    $manifestLines += " 149) su / sudo -i 后提示符闪一下、闪之前敲的命令消失：钩子重注入先发 Ctrl+U 清行，"
    $manifestLines += "     把用户刚敲的命令抹掉。修复：重注入不再发 Ctrl+U；等待窗新增「用户输入行必须为空」"
    $manifestLines += "     闸门（敲了半行、方向键回溯都算非空），改在用户提交后的下一个空提示符处注入。"
    $manifestLines += " 150) 编辑保存后在文件同目录生成 xxx.bak：/file/write 改为临时文件 + rename 原子替换，"
    $manifestLines += "     优先 posix-rename（直接覆盖），服务端不支持时回落「原文件挪临时名→新文件上位→"
    $manifestLines += "     删旧文件」，目录内不再出现 .bak，也不留临时文件；响应去掉 backup 字段。"
    $manifestLines += " 151) 验证：tests/test_terminal_cwd_hook.py 125/125（含新增「输入行非空不注入、提交后"
    $manifestLines += "     再注入」「不再发 Ctrl+U」）；写回序列与 SFTP 复用以回环 SSH 实测通过；"
    $manifestLines += "     tests/test_terminal_files.py 的 .bak 断言改为「无备份、无临时文件残留」。"
    $manifestLines += "     部署：后端 3 个 .py + dist 全量替换，重启服务后强制刷新（Ctrl+Shift+R）；"
    $manifestLines += "     无 DB 变更、无新依赖、无新增轮子。"
    $manifestLines += ""
    $manifestLines += "Web 终端 鼠标选择内容后卡顿修复（2026-12-05 第六十八批）:"
    $manifestLines += " 152) 现象：刚进会话不卡，一旦用鼠标选择内容就开始卡，之后越来越卡，鼠标移出终端"
    $manifestLines += "     区域照样卡；关闭「启用文件预览」无效 → 与文件预览/hover 探测无关。"
    $manifestLines += " 153) 根因一（每帧开销）：选区钳位包装了 SelectionModel 的 finalSelectionStart /"
    $manifestLines += "     finalSelectionEnd，xterm 在有选区时每帧多次读这两个 getter（hasSelection、"
    $manifestLines += "     渲染请求、selectionText/复制），每次读都整行扫 cell，而 getCell(i) 不传 cell"
    $manifestLines += "     时每次都 new 一个 CellData（200 列 ≈ 每次读 350+ 次分配），外加 translateToString"
    $manifestLines += "     与两个正则。"
    $manifestLines += " 154) 根因二（越来越卡、移出终端也卡）：xterm 的 _addMouseDownListeners 直接覆盖"
    $manifestLines += "     _dragScrollIntervalTimer，只要丢过一次 mouseup（窗口外松手、拖拽会话吞掉"
    $manifestLines += "     mouseup），旧定时器永久泄漏；而 _handleMouseUp 只移除监听、不清"
    $manifestLines += "     _dragScrollAmount，残留非零值让泄漏的定时器在有选区时每 50ms 触发一次"
    $manifestLines += "     「滚动 + 重绘」，与鼠标位置无关，泄漏一个多一个。"
    $manifestLines += " 155) 修复：①getLineVisibleEnd / isColumnJunkRow 复用同一个 scratch cell（零分配，"
    $manifestLines += "     语义不变）；②两个 getter 加同帧缓存（键覆盖裸坐标、选择模式、列数、拖拽量、"
    $manifestLines += "     视口与光标位置、两行 line 引用，内容变化由 onWriteParsed/onRender 失效）；"
    $manifestLines += "     ③writeBack 改为幂等（值未变不再改写模型）；④installSelectionDragGuard 增加"
    $manifestLines += "     mousedown 捕获阶段先清上一轮残留拖拽态（防新泄漏）与 mouseup 捕获阶段清"
    $manifestLines += "     _dragScrollAmount（让残留定时器空转）。"
    $manifestLines += " 156) 验证：tests/js/test_terminal_selection.mjs 55/55；真浏览器 CDP 回归"
    $manifestLines += "     test_terminal_selection_drag_guard.cjs 8/8、"
    $manifestLines += "     test_terminal_selection_column.cjs 17/17、"
    $manifestLines += "     test_terminal_selection_visibility.cjs 11/11。"
    $manifestLines += "     部署：仅 dist 全量替换（后端无改动），重启服务后**强制刷新 Ctrl+Shift+R"
    $manifestLines += "     并新开一个会话**（已泄漏的定时器只存在于旧页面里，刷新后才会清掉）；"
    $manifestLines += "     无 DB 变更、无新依赖、无新增轮子。"
    $manifestLines += ""
    $manifestLines += "终端文件读写彻底弃用 SFTP，全部改走 exec 通道（2026-12-05 第六十九批）:"
    $manifestLines += " 157) 背景：审计发现 SFTP 写回会真实改动远程主机状态 —— 「写临时文件 + rename」"
    $manifestLines += "     换 inode，原文件权限位/属主/ACL 全丢（0755 脚本保存后变 0644、root 文件变"
    $manifestLines += "     登录用户）；目标是软链时 rename 会把链接本身换成普通文件（断链）；临时文件"
    $manifestLines += "     只在本请求异常路径清理，进程被杀就永久残留。"
    $manifestLines += " 158) 新增 backend/services/terminal_shell_write.py：/file/write 改为 exec 通道"
    $manifestLines += "     写回 —— readlink -f 解析软链写真实路径（不断链）+ 同目录临时文件"
    $manifestLines += "     （进程号命名 + trap EXIT/INT/TERM 兜底清理）+ stat/chmod/chown 还原原文件"
    $manifestLines += "     mode 与属主（GNU stat 优先、BSD/busybox 回落）+ mv -f 原子替换；载荷"
    $manifestLines += "     base64 走 exec 通道 stdin（写线程 + 读主循环，远端提前退出不会阻塞到"
    $manifestLines += "     超时），不进命令行、不进远端 history。普通身份写入失败且会话已提权时用"
    $manifestLines += "     sudo -n sh -c 再试一次，仍失败明确报 403，不回落 PTY 注入写。"
    $manifestLines += " 159) 新增 backend/services/terminal_shell_fs.py：/file/stat（hover 探测，整批"
    $manifestLines += "     paths[:30] 合成一条命令）、/file/open、/file/read、/file/meta、"
    $manifestLines += "     /file/lines、/file/tail、/file/search、/file/download 全部改 exec 通道；"
    $manifestLines += "     backend/api/terminal_files.py 中 SFTP 相关代码与导入已全部删除。"
    $manifestLines += " 160) /file/stat 不再把通道故障当「文件不存在」：命令整体失败 / 无输出 / 标记"
    $manifestLines += "     缺失一律 502，避免用户误以为文件被删。"
    $manifestLines += " 161) pty_fetch（点击文件链接时的 shell 兜底读取）新增注入闸门"
    $manifestLines += "     injection_block_reason：备用屏幕（vim/less/top）/ 输出刚有活动 / 输入刚有"
    $manifestLines += "     活动 / 密码提示 / 用户输入行非空 五条，任一命中即拒绝注入（一个字节都不"
    $manifestLines += "     发），并去掉 Ctrl+U（不再抹掉用户已敲的半行命令）。"
    $manifestLines += " 162) 行为差异：控制字符路径/查询串改 422（原 404/500）；不可读文件统一 403；"
    $manifestLines += "     shell_switched（su/sudo -i/进容器）会话下 open/read 走 shell 通道为只读"
    $manifestLines += "     （via:shell）；total_lines 基本总是整数；审计 via 默认值 sftp → exec；"
    $manifestLines += "     前端只特判 via==='shell'，可编辑性不受影响。"
    $manifestLines += " 163) 验证：test_terminal_shell_fs.py 86/86、test_terminal_shell_write.py 24/24、"
    $manifestLines += "     test_terminal_cwd_hook.py 138/138；terminal_files.py 中 sftp 字样零命中。"
    $manifestLines += "     未验证：打包机无 POSIX shell，生成的远端脚本未在真实 Linux 上执行过"
    $manifestLines += "     （测试内 [F10] 真实 sh 冒烟被跳过），上线前请在任一 Linux 主机上跑一次"
    $manifestLines += "     python tests/test_terminal_shell_fs.py 补齐。"
    $manifestLines += "     部署：仅后端 .py 变更 + dist 全量，重启服务后强制刷新 Ctrl+Shift+R；"
    $manifestLines += "     无 DB 变更、无新依赖、无新增轮子。"
    $manifestLines += ""
    $manifestLines += "Web 终端 搜索框匹配计数（2026-12-05 第七十批，仅前端）:"
    $manifestLines += " 164) 搜索终端内容时看不到一共匹配多少处、当前在第几处。本批在搜索框与上/下跳转"
    $manifestLines += "     按钮之间新增计数标签：搜索后显示「当前第几个 / 总数」（如 3 / 15），无匹配"
    $manifestLines += "     显示「无结果」，超过高亮上限（1000 处）显示「共 N 处」；修改关键词或关闭搜索"
    $manifestLines += "     即清零，未执行过查找前不显示数字（避免误报无结果）。"
    $manifestLines += " 165) 实现：订阅 xterm-addon-search 的 onDidChangeResults 取 resultIndex /"
    $manifestLines += "     resultCount（该事件需开启 decorations 才触发），findNext / findPrev 带上"
    $manifestLines += "     高亮装饰选项 —— 顺带所有匹配处有了高亮（普通匹配淡黄、当前匹配橙色，浅/深"
    $manifestLines += "     两套字面量 #RRGGBB 色值）；计数标签等宽数字防跳动；组件卸载释放事件订阅。"
    $manifestLines += "     部署：仅 dist 全量替换，重启服务后强制刷新 Ctrl+Shift+R（新入口"
    $manifestLines += "     Terminal-BhS40HXm.js + Terminal-C_npgX6r.css）；无后端/DB/依赖变更。"
    $manifestLines += ""
    $manifestLines += "Web 终端 搜索失效修复（2026-12-07 第七十批修复）:"
    $manifestLines += " 166) 线上反馈：上一包部署后终端搜索完全失效——输入关键词回车无选中、计数不更新。"
    $manifestLines += "     根因（headless Edge 真实复现）：SearchAddon 开 decorations 后内部调用"
    $manifestLines += "     terminal.registerDecoration()，属 xterm proposed API，Terminal 构造未开"
    $manifestLines += "     allowProposedApi 时每次 findNext/findPrevious 直接抛异常，搜索与计数一起挂。"
    $manifestLines += " 167) 修复（TerminalPane.vue）：①Terminal 构造补 allowProposedApi:true（SearchAddon"
    $manifestLines += "     decorations 官方要求）；②兜底降级——decorations 路径一旦抛异常立即退普通查找"
    $manifestLines += "     （最多损失高亮与计数，搜索永不静默失效）。"
    $manifestLines += " 168) 验证：tests/js/test_terminal_search_counter.cjs 16/16（真实 xterm 5.3 +"
    $manifestLines += "     SearchAddon 0.13 + CDP：decorations 查找/计数/前进后退/重开、无 decorations"
    $manifestLines += "     基线、proposedApi 关闭时降级仍能选中）。部署：仅 dist 全量替换，重启服务后"
    $manifestLines += "     强制刷新 Ctrl+Shift+R（新入口 Terminal-BTaqDkEi.js + Terminal-B1BwVWWH.css）；"
    $manifestLines += "     无后端/DB/依赖变更。"
    $manifestLines += ""
    $manifestLines += "Web 终端 搜索框 VS Code 化（2026-12-07 第七十一批，仅前端）:"
    $manifestLines += " 169) 搜索框支持 VS Code 同款三个开关：Aa 区分大小写 / ab 全词匹配 / .* 正则"
    $manifestLines += "     表达式，内嵌输入框右侧，点击高亮激活；任一开关切换立即按新条件从头重查，"
    $manifestLines += "     焦点保持在输入框（Enter/Shift+Enter 不受影响）。"
    $manifestLines += " 170) 正则模式下的容错：非法表达式（如缺括号）在计数区红色提示「正则无效」并"
    $manifestLines += "     拦截本次查找（addon 内部 new RegExp 会直接抛异常）；修改关键词或关闭搜索"
    $manifestLines += "     即清除。验证：test_terminal_search_counter.cjs 22/22（新增大小写/全词/正则/"
    $manifestLines += "     正则×大小写组合 6 项）。部署：仅 dist 全量替换，重启服务后强制刷新"
    $manifestLines += "     Ctrl+Shift+R（新入口 Terminal-DlPJrLVC.js + Terminal-B7dAWdmF.css）；"
    $manifestLines += "     无后端/DB/依赖变更。"
    $manifestLines += ""
    $manifestLines += "第三方包仓库 自定义包导入失败修复（2026-12-07 第七十二批）:"
    $manifestLines += " 171) 现场：第三方包管理里上传自定义 .py，规则脚本选中该包后 import，运行时提示"
    $manifestLines += "     找不到模块（ModuleNotFoundError）。不是权限拦截——沙箱策略已放行，是物理上"
    $manifestLines += "     找不到文件。"
    $manifestLines += " 172) 根因：data/packages/ 只在 main.py 的 lifespan 里追加进 sys.path，只覆盖主"
    $manifestLines += "     进程；而脚本执行自第六十三批起默认在 script_worker.py 子进程（刻意不加载"
    $manifestLines += "     main.py），该进程 sys.path 里没有包仓库目录。策略放行后真实 __import__"
    $manifestLines += "     仍查不到，抛 ModuleNotFoundError。"
    $manifestLines += " 173) 次生问题：.whl 解压形态是 data/packages/<dist>/<包目录>/，比 .py 多一层，"
    $manifestLines += "     只把 packages/ 入 sys.path 对 whl 包无效；另有一类「上传成功但必然 import"
    $manifestLines += "     不到」——.py 单文件导入名就是文件名去后缀，my-utils-1.2.py 之类的名字无法"
    $manifestLines += "     import。"
    $manifestLines += " 174) 修复：script_sandbox.ensure_package_paths()（单源、幂等）把 packages/ 与每个"
    $manifestLines += "     解压直接子目录追加进 sys.path，在沙箱模块级调用一次——worker 子进程 import"
    $manifestLines += "     该模块即生效，子进程与线程池回退两条路径同时覆盖；用 append 不顶标准库、"
    $manifestLines += "     realpath 去重。上传成功后刷新、删除成功后 purge_package_modules 清"
    $manifestLines += "     sys.modules 与失效路径（避免「删了还能 import / 重传仍用旧代码」）。"
    $manifestLines += " 175) 上传校验：.py 文件名必须是合法标识符且非关键字，否则 422 并给出改名示例，"
    $manifestLines += "     不再让用户拿到「上传成功 + 运行时找不到」的矛盾状态。前端无需改动（422"
    $manifestLines += "     detail 由上传汇总直接展示）。"
    $manifestLines += " 176) 验证：新增 tests/test_custom_package_import.py 6/6（同进程 + 子进程真实 import"
    $manifestLines += "     .py 包、whl 解压目录可导入、未选中包两路径仍被策略拒绝）；新增"
    $manifestLines += "     tests/test_custom_package_e2e.py 6/6（HTTP 全链路：登录 → multipart 上传 →"
    $manifestLines += "     /scripts/test 试跑拿到返回值 → 未选中被拒 → 非法名 422 → 删除成功）；回归"
    $manifestLines += "     test_import_modes.py 13/13、test_script_errors 14、test_script_inplace 17、"
    $manifestLines += "     test_sandbox_escape_p0 0 fail。修复前同上用例均 ModuleNotFoundError。"
    $manifestLines += "     部署：仅 2 个后端 .py + tests，重启服务即生效（无需重装/无 DB 变更/无需"
    $manifestLines += "     重传已上传的包）；前端 dist 与上一包一致，强制刷新 Ctrl+Shift+R 即可。"
    $manifestLines += ""
    $manifestLines += "破坏性变更（需周知）:"
$manifestLines += "  - 第四十七批曾将鼠标模式 Ctrl+C 改为退出终端；第五十七批起已统一为终端标准语义："
$manifestLines += "    有选中复制、无选中发送 SIGINT，Ctrl+C 不再关闭会话。鼠标模式仍支持选中即复制、"
$manifestLines += "    右键粘贴与 Ctrl+V 粘贴；键盘模式行为保持不变。"
$manifestLines += "  - 第四十六批起 admin 默认不再拥有 terminal:use：部署后管理员须到用户管理给自己（及需要的"
$manifestLines += "    用户）显式勾选「使用 Web 终端」才能使用终端；这是有意收紧，非故障。"
$manifestLines += "  - JWT secret 不再有硬编码默认值：未设置 MOCK_JWT_SECRET 的环境首启会生成"
$manifestLines += "    data/secret.key；换机部署若不带该文件会使存量登录态失效（需重登）。"
$manifestLines += "  - 部署后 admin 若仍用默认口令，下次登录会强制跳改密页。"
$manifestLines += "  - 存量脚本规则若依赖被禁属性（os.environ/os.system 等）会执行失败，"
$manifestLines += "    这是有意收紧，需逐条检查存量 SCRIPT 规则。"
$manifestLines += ""
$manifestLines += "本次功能变更文件:"
foreach ($f in $BatchChanged) { $manifestLines += "  $f" }
$manifestLines += ""
$manifestLines += "覆盖范围（deploy.sh 依此备份将被覆盖的文件）:"
if ($AllBackend) {
    $manifestLines += "  backend/ 全部 .py（全量覆盖，排除 config.ini 与 __pycache__）"
} else {
    $manifestLines += "  backend/ 变更 .py（git 基准 $BaseRef..工作区，仅修改/新增文件）"
}
if ($LauncherFiles.Count -gt 0) {
    $manifestLines += "  start.sh / start.bat（仅变更项: $($LauncherFiles -join ', ')；启动脚本以 python main.py 方式启动以启用 TCP 代理）"
}
$manifestLines += "  frontend/dist/（全量）"
$manifestLines += "  tests/（P4 测试体系，含 run_all.py 一键回归）"
foreach ($f in $ChangedFiles) { $manifestLines += "  $f" }
$manifestLines += ""
$manifestLines += "升级说明:"
$manifestLines += "  - 部署: unzip -q 解压后 bash deploy.sh /opt/Mock_Server_offline"
$manifestLines += "  - 回退: bash rollback.sh /opt/Mock_Server_offline"
if ($NewWhlFiles.Count -eq 0) {
    $manifestLines += "  - 依赖无变化，无需重装 Python 包；data/ 业务数据不受影响"
} else {
    $manifestLines += "  - 本包含新增依赖轮子，deploy.sh 会自动离线安装；data/ 业务数据不受影响"
}
$manifestLines += "  - 生产建议设置 MOCK_JWT_SECRET 环境变量（见 README）"
$manifestLines += "  - 若经 nginx 反代：需为 /mock/mock_server/api/terminal/ws 增加 Upgrade/Connection 头"
$manifestLines += "    与 3600s 读写超时（配置块见 README「Web 终端」章），否则终端 WS 握手失败"
$manifest = ($manifestLines -join "`n") + "`n"
[System.IO.File]::WriteAllText((Join-Path $Target 'manifest.txt'), $manifest,
    [System.Text.UTF8Encoding]::new($false))

# ---- deploy.sh / rollback.sh（LF，无 BOM）----
$deploySh = @'
#!/usr/bin/env bash
# Mock Server 一键增量部署
# 用法: bash deploy.sh [安装目录]     （默认 /opt/Mock_Server_offline，可用环境变量 APP_DIR 覆盖）
#       SKIP_RESTART=1 bash deploy.sh <目录>   # 只覆盖文件不自动重启
set -e

APP_DIR="${1:-${APP_DIR:-/opt/Mock_Server_offline}}"
PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="${PKG_DIR}/backup_${STAMP}"

log(){ echo "[$(date '+%H:%M:%S')] $*"; }

[ -d "$APP_DIR" ] || { echo "ERROR: 安装目录不存在: $APP_DIR（用法: bash deploy.sh <安装目录>）"; exit 1; }
[ -d "${PKG_DIR}/files" ] || { echo "ERROR: 升级包缺少 files/ 目录"; exit 1; }

log "安装目录: ${APP_DIR}"
mkdir -p "${BACKUP_DIR}"

log "[1/4] 备份将被覆盖的文件 -> $(basename "${BACKUP_DIR}")"
cd "${PKG_DIR}/files"
find . -type f | while read -r rel; do
  rel="${rel#./}"
  # dist 逐文件跳过：整棵 dist 在下面单独备份。
  # （若先逐文件备份，会预建 backup/frontend/dist 目录，令随后 cp -a 把整棵 dist
  #   拷成它的子目录 dist/dist —— 回滚还原错位，旧 index.html 找不到旧 JS）
  case "$rel" in frontend/dist/*) continue ;; esac
  src="${APP_DIR}/${rel}"
  if [ -e "$src" ]; then
    mkdir -p "${BACKUP_DIR}/$(dirname "$rel")"
    cp -a "$src" "${BACKUP_DIR}/${rel}"
  fi
done
# dist 目录整体备份（部署时整目录替换，回滚也整目录还原，含旧 hash 资产）
if [ -d "${APP_DIR}/frontend/dist" ]; then
  rm -rf "${BACKUP_DIR}/frontend/dist"
  mkdir -p "${BACKUP_DIR}/frontend"
  cp -a "${APP_DIR}/frontend/dist" "${BACKUP_DIR}/frontend/dist"
fi
log "      已备份 $(find "${BACKUP_DIR}" -type f | wc -l) 个文件"

log "[2/4] 停止旧服务..."
pkill -f "uvicorn main:app" 2>/dev/null || true
pkill -f "python3? .*main\.py" 2>/dev/null || true
# 等待公网端口真正释放：残留旧进程占住端口会让新进程的同端口 TCP 分流绑定失败
# （表现为 Web 由旧进程照常服务、TCP 代理却连不上——旧进程没有代理代码）
for _ in 1 2 3 4 5; do
  ss -tln 2>/dev/null | awk '{print $4}' | grep -q ":${MOCK_PORT:-5000}$" || break
  sleep 1
done

log "[3/4] 覆盖新文件..."
if [ -d "${APP_DIR}/frontend/dist" ]; then
  rm -rf "${APP_DIR}/frontend/dist"
fi
cp -a "${PKG_DIR}/files/." "${APP_DIR}/"
@@NEW_WHL_STEP@@

log "[4/4] 重启服务..."
if [ "${SKIP_RESTART:-0}" = "1" ]; then
  log "SKIP_RESTART=1，已跳过重启；请手动执行: cd ${APP_DIR} && bash start.sh --run"
  exit 0
fi
cd "${APP_DIR}"
nohup bash start.sh --run > /tmp/mock_server.log 2>&1 &
sleep 3
if curl -sf -o /dev/null "http://127.0.0.1:${MOCK_PORT:-5000}/mock/mock_server/"; then
  log "部署成功: 服务已启动（运行日志 /tmp/mock_server.log）"
else
  log "警告: 健康检查未通过，请查看 /tmp/mock_server.log"
  log "一键回滚: bash ${PKG_DIR}/rollback.sh ${APP_DIR}"
  exit 1
fi
if grep -q "\[port_mux\] 同端口分流已启动" /tmp/mock_server.log; then
  log "同端口 TCP 代理分流已就绪（Web 与代理共用端口 ${MOCK_PORT:-5000}）"
else
  log "提示: 未检测到同端口 TCP 代理分流启动记录，TCP 代理将不可用（详见 /tmp/mock_server.log 的 [port_mux] 日志）"
fi
'@
$rollbackSh = @'
#!/usr/bin/env bash
# Mock Server 一键回滚：恢复最近一次增量部署前的备份
# 用法: bash rollback.sh [安装目录] [备份目录]
#       （安装目录默认 /opt/Mock_Server_offline；备份目录默认取最新的 backup_*）
set -e

APP_DIR="${1:-${APP_DIR:-/opt/Mock_Server_offline}}"
PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKUP_DIR="${2:-}"
if [ -z "$BACKUP_DIR" ]; then
  BACKUP_DIR="$(ls -dt "${PKG_DIR}"/backup_* 2>/dev/null | head -n1 || true)"
fi
[ -n "$BACKUP_DIR" ] && [ -d "$BACKUP_DIR" ] || { echo "ERROR: 未找到备份目录（${PKG_DIR}/backup_*）"; exit 1; }
[ -d "$APP_DIR" ] || { echo "ERROR: 安装目录不存在: $APP_DIR"; exit 1; }

echo "[1/3] 停止服务..."
pkill -f "uvicorn main:app" 2>/dev/null || true
pkill -f "python3? .*main\.py" 2>/dev/null || true
for _ in 1 2 3 4 5; do
  ss -tln 2>/dev/null | awk '{print $4}' | grep -q ":${MOCK_PORT:-5000}$" || break
  sleep 1
done

echo "[2/3] 恢复备份 $(basename "$BACKUP_DIR") -> ${APP_DIR} ..."
# dist 整目录还原（部署时是 rm -rf 整目录替换，回滚必须对称，否则新旧哈希资产混杂）
DIST_SRC="${BACKUP_DIR}/frontend/dist"
if [ -d "${DIST_SRC}/dist" ]; then
  # 旧版备份兼容：修复前 deploy.sh 的 cp -a 目标已存在，把整棵 dist 备份成了 frontend/dist/dist 嵌套
  DIST_SRC="${DIST_SRC}/dist"
fi
if [ -d "${DIST_SRC}" ]; then
  rm -rf "${APP_DIR}/frontend/dist"
  mkdir -p "${APP_DIR}/frontend"
  cp -a "${DIST_SRC}" "${APP_DIR}/frontend/dist"
fi
# 其余备份文件（backend/*.py、tests/ 等）逐个覆盖回去（dist 已处理，跳过）
cd "${BACKUP_DIR}"
find . -type f | while read -r rel; do
  rel="${rel#./}"
  case "$rel" in frontend/dist/*) continue ;; esac
  mkdir -p "${APP_DIR}/$(dirname "$rel")"
  cp -a "${BACKUP_DIR}/${rel}" "${APP_DIR}/${rel}"
done

echo "[3/3] 重启服务..."
if [ "${SKIP_RESTART:-0}" = "1" ]; then
  echo "SKIP_RESTART=1，已跳过重启；请手动执行: cd ${APP_DIR} && bash start.sh --run"
  exit 0
fi
cd "${APP_DIR}"
nohup bash start.sh --run > /tmp/mock_server.log 2>&1 &
sleep 3
if curl -sf -o /dev/null "http://127.0.0.1:${MOCK_PORT:-5000}/mock/mock_server/"; then
  echo "回滚完成: 服务已启动"
else
  echo "警告: 健康检查未通过，请查看 /tmp/mock_server.log"
  exit 1
fi
'@
function Write-LfSh([string]$path, [string]$content) {
    $txt = $content -replace "`r`n", "`n"
    if (-not $txt.EndsWith("`n")) { $txt += "`n" }
    [System.IO.File]::WriteAllText($path, $txt, [System.Text.UTF8Encoding]::new($false))
}

# 新增依赖轮子时 deploy.sh 追加离线安装步骤（无则占位符替换为空）
$whlStep = ''
if ($NewWhlFiles.Count -gt 0) {
    $pkgNames = (($NewWhlFiles | ForEach-Object { ($_.Name -split '-')[0] } | Select-Object -Unique) -join ' ')
    $whlStep = 'log "[3.5/4] 离线安装新增依赖轮子: ' + $pkgNames + '..."' + "`n"
    $whlStep += 'pip install --no-index --find-links "${PKG_DIR}/files/backend/whl_packages" --upgrade ' + $pkgNames + ' || { echo "ERROR: 新增依赖轮子安装失败，请检查 files/backend/whl_packages/"; exit 1; }' + "`n"
}
$deploySh = $deploySh.Replace('@@NEW_WHL_STEP@@', $whlStep)
Write-LfSh (Join-Path $Target 'deploy.sh') $deploySh
Write-LfSh (Join-Path $Target 'rollback.sh') $rollbackSh

# ---- 校验 ----
if (Test-Path (Join-Path $Target 'files\frontend\node_modules')) { throw '混入 node_modules' }
$shBytes = [System.IO.File]::ReadAllBytes((Join-Path $Target 'deploy.sh'))
$hasCrlf = $false
for ($i = 0; $i -lt $shBytes.Length - 1; $i++) {
    if ($shBytes[$i] -eq 13 -and $shBytes[$i + 1] -eq 10) { $hasCrlf = $true; break }
}
if ($hasCrlf) { throw 'deploy.sh 含 CRLF，会被 Linux bash 拒绝' }

# ---- 压缩（只出 zip：服务器侧统一 unzip 落地，不再重复产 tar.gz）----
# 关键坑：PS 5.1 的 Compress-Archive 与 .NET Framework 的
# ZipFile::CreateFromDirectory 都按 Path.DirectorySeparatorChar 写条目名，
# 在 Windows 上就是反斜杠 → Linux unzip 会解出一个名为 "pkg\files\x.sh" 的怪文件。
# 因此手工建条目，条目名一律把 '\' 换成 '/'（zip 规范要求正斜杠）。
$zipPath = Join-Path $OutDir "$baseName.zip"
if (Test-Path $zipPath) { [System.IO.File]::Delete($zipPath) }
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$targetRoot = $Target.TrimEnd('\', '/')
$entryCount = 0
$zipOut = [System.IO.Compression.ZipFile]::Open($zipPath, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($f in (Get-ChildItem -LiteralPath $targetRoot -Recurse -File -Force)) {
        # 条目名 = <包名>/<相对路径>：保留顶层目录，解压后 cd <包名> 才成立；
        # deploy.sh / manifest.txt 里的路径都相对包根（files/...），与此一致。
        $rel = $f.FullName.Substring($targetRoot.Length).TrimStart('\', '/').Replace('\', '/')
        [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zipOut, $f.FullName, "$baseName/$rel", [System.IO.Compression.CompressionLevel]::Optimal)
        $entryCount++
    }
} finally { $zipOut.Dispose() }
# 断言：条目必须是正斜杠分隔且统一带顶层目录，否则 Linux 侧解压直接坏 / cd 失效。
$badEntries = @()
$wrongRoot = @()
$zipRead = [System.IO.Compression.ZipFile]::OpenRead($zipPath)
try {
    foreach ($e in $zipRead.Entries) {
        if ($e.FullName.Contains('\')) { $badEntries += $e.FullName }
        elseif (-not $e.FullName.StartsWith("$baseName/")) { $wrongRoot += $e.FullName }
    }
} finally { $zipRead.Dispose() }
if ($badEntries.Count -gt 0) { throw ("zip 条目含反斜杠分隔符（{0} 条，首条：{1}），Linux 解压会坏" -f $badEntries.Count, $badEntries[0]) }
if ($wrongRoot.Count -gt 0) { throw ("zip 条目缺顶层目录（{0} 条，首条：{1}），解压后 cd {2} 会失败" -f $wrongRoot.Count, $wrongRoot[0], $baseName) }
if ($entryCount -lt 10) { throw ("zip 只写入了 $entryCount 个条目，疑似源目录为空") }

[System.IO.Directory]::Delete($Stage, $true)

# ---- 记录本次打包基准（下次默认只打包此后变更）----
if (-not $AllBackend) {
    $currentHead = (git -C $Root rev-parse HEAD).Trim()
    if ($LASTEXITCODE -eq 0 -and $currentHead) {
        [System.IO.File]::WriteAllText($BaselineFile, $currentHead + "`n",
            [System.Text.UTF8Encoding]::new($false))
    }
}

Write-Host ''
Write-Host ("输出: {0}  ({1:N2} MB)" -f $zipPath, ((Get-Item $zipPath).Length / 1MB)) -ForegroundColor Green
Write-Host ''
Write-Host '服务器部署:' -ForegroundColor Cyan
Write-Host "  unzip -q $baseName.zip && cd $baseName"
Write-Host '  bash deploy.sh /opt/Mock_Server_offline'
Write-Host '  （出问题: bash rollback.sh /opt/Mock_Server_offline）'
Write-Host ''
