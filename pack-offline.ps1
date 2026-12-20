<#
.SYNOPSIS
    Web 测试桩管理系统 —— 离网 Linux 部署包打包脚本

.DESCRIPTION
    在联网的 Windows 开发机上执行，产出可直接 scp 到 Linux 服务器的离网部署包。
    Linux 服务器只需要 Python 3.10（x86_64），不需要 Node.js —— 前端在打包时构建好。
    依赖轮子已按 cp310 交叉下载，见 backend/whl_packages/。

    打包内容（白名单，非黑名单）：
        backend/          全部 .py + requirements.txt + whl_packages/（排除 __pycache__ / *.pyc）
        frontend/dist/    前端构建产物（唯一需要的前端目录，src/ 与 node_modules/ 不带）
        data/             仅 -IncludeDb 时带上（mock.db + avatars/）
        start.sh          Linux 启动脚本（LF 行尾）
        README.md         部署说明

    明确排除：node_modules / frontend/src / .git / __pycache__ / snap-*.cjs / *.png 截图 /
              design-review / login-restore / *._tmp* / verify_api.ps1（PowerShell，Linux 用不上）

.PARAMETER SkipBuild
    跳过前端构建，直接使用现有 frontend/dist。默认会先清空 dist 再 full build，
    避免打出一个落后于源码的包。

.PARAMETER IncludeDb
    连同 data/mock.db 与 data/avatars/ 一起打包。
    用途：服务器上想保留当前已有的 Mock 规则 / 用户 / 角色配置。
    不带此参数时服务器首次启动会自动建库 + 播种 admin/admin123。

.PARAMETER OutDir
    输出目录，默认 <项目根>/deploy_out。

.PARAMETER PackageName
    包内顶层目录名与产物文件名前缀，默认 Mock_Server_offline。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\pack-offline.ps1
    # 重新构建前端 + 打离网包（推荐）

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\pack-offline.ps1 -SkipBuild -IncludeDb
    # 沿用现有 dist，并带上现有数据库
#>
# ---------------------------------------------------------------------------
# 本文件必须保存为「UTF-8 with BOM」。
# Windows PowerShell 5.1 在脚本无 BOM 时按系统 ANSI 代码页解码（中文环境为 GBK），
# 中文注释与字符串会整片乱码，并报出「意外的标记 }」之类的解析错误——不是语法问题。
# 用记事本 / VS Code 改完请确认编码仍为 UTF-8 BOM。
# ---------------------------------------------------------------------------
[CmdletBinding()]
param(
    [switch]$SkipBuild,
    [switch]$IncludeDb,
    [string]$OutDir = '',
    [string]$PackageName = 'Mock_Server_offline'
)

$ErrorActionPreference = 'Stop'
# Compress-Archive 的进度条会往 stdout 刷几千行，静默掉
$ProgressPreference = 'SilentlyContinue'

$Root = $PSScriptRoot
if ([string]::IsNullOrEmpty($OutDir)) { $OutDir = Join-Path $Root 'deploy_out' }

# 本机受管 Node 运行时（构建用，见项目约定：优先受管版本）
$NodeDir = 'C:\Users\yingz\.workbuddy\binaries\node\versions\22.22.2-3'
$Npm = Join-Path $NodeDir 'npm.cmd'

function Remove-Dir([string]$Path) {
    if (Test-Path $Path) { [System.IO.Directory]::Delete($Path, $true) }
}

function Invoke-Robocopy([string]$Src, [string]$Dst, [string[]]$ExtraArgs) {
    # robocopy 退出码 < 8 视为成功（0=无变化 1=已复制 2=有额外文件 等）
    $roboArgs = @($Src, $Dst, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP') + $ExtraArgs
    & robocopy @roboArgs | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "robocopy 失败（exit=$LASTEXITCODE）: $Src -> $Dst" }
}

Write-Host ''
Write-Host '========================================' -ForegroundColor Cyan
Write-Host ' Web 测试桩管理系统 - 离网部署包打包' -ForegroundColor Cyan
Write-Host '========================================' -ForegroundColor Cyan

# ---------------------------------------------------------------- 1/5 构建前端
$DistDir = Join-Path $Root 'frontend\dist'
if (-not $SkipBuild) {
    Write-Host ''
    Write-Host '[1/5] 构建前端 ...' -ForegroundColor Yellow

    if (-not (Test-Path (Join-Path $Root 'frontend\node_modules'))) {
        throw 'frontend/node_modules 不存在，请先在 frontend/ 执行 npm install'
    }
    if (-not (Test-Path $Npm)) { $Npm = 'npm' }
    $env:Path = "$NodeDir;$env:Path"

    # vite build 的 emptyOutDir 会清空 dist，预删除可规避 Windows 文件守卫拦截
    Remove-Dir $DistDir

    Push-Location (Join-Path $Root 'frontend')
    try { & $Npm run build } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) { throw "前端构建失败（exit=$LASTEXITCODE）" }
    Write-Host '      前端构建完成' -ForegroundColor Green
} else {
    Write-Host ''
    Write-Host '[1/5] 跳过前端构建（-SkipBuild），沿用现有 dist' -ForegroundColor DarkYellow

    # 源码比 dist 新 = 包里会带旧产物，明确警告而不是静默放过
    $srcNewest = (Get-ChildItem (Join-Path $Root 'frontend\src') -Recurse -File |
                  Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
    $distNewest = (Get-ChildItem $DistDir -Recurse -File |
                   Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
    if ($srcNewest -gt $distNewest) {
        Write-Host '      [警告] frontend/src 比 dist 新，产物可能是旧的！' -ForegroundColor Red
        Write-Host ("             src 最新: {0:yyyy-MM-dd HH:mm:ss}" -f $srcNewest) -ForegroundColor Red
        Write-Host ("             dist 最新: {0:yyyy-MM-dd HH:mm:ss}" -f $distNewest) -ForegroundColor Red
    }
}

# ---------------------------------------------------------------- 2/5 暂存目录
Write-Host ''
Write-Host '[2/5] 拷贝文件到暂存目录 ...' -ForegroundColor Yellow

$Stage = Join-Path $OutDir '_stage'
Remove-Dir $Stage
$Target = Join-Path $Stage $PackageName
[System.IO.Directory]::CreateDirectory($Target) | Out-Null

# backend：排除解释器缓存
Invoke-Robocopy (Join-Path $Root 'backend') (Join-Path $Target 'backend') @('/XD', '__pycache__', '/XF', '*.pyc', '_ping.txt')

# frontend：只要 dist，不要 src / node_modules / package.json
Invoke-Robocopy $DistDir (Join-Path $Target 'frontend\dist') @()

# data：默认不带（服务器自动建库并播种 admin）
if ($IncludeDb) {
    Invoke-Robocopy (Join-Path $Root 'data') (Join-Path $Target 'data') @()
    Write-Host '      已包含 data/（mock.db + avatars）' -ForegroundColor DarkYellow
}

# 启动脚本与说明（start.sh 保持 LF，含 CRLF 会被 Linux 的 bash 拒绝执行）
foreach ($f in @('start.sh', 'README.md')) {
    $src = Join-Path $Root $f
    if (Test-Path $src) { Copy-Item $src (Join-Path $Target $f) -Force }
}

# ---------------------------------------------------------------- 3/5 校验
Write-Host ''
Write-Host '[3/5] 校验包内必需文件 ...' -ForegroundColor Yellow

$must = @(
    'backend\main.py',
    'backend\requirements.txt',
    'backend\core\config.py',
    'backend\api\auth.py',
    'backend\services\mock_engine.py',
    'backend\whl_packages',
    'frontend\dist\index.html',
    'frontend\dist\assets',
    'start.sh',
    'README.md'
)
$missing = @()
foreach ($m in $must) {
    if (-not (Test-Path (Join-Path $Target $m))) { $missing += $m }
}
if ($missing.Count -gt 0) { throw ("包内缺少必需项: " + ($missing -join ', ')) }

# 混入 node_modules 会让包从 15MB 涨到 400MB+，必须卡死
if (Test-Path (Join-Path $Target 'frontend\node_modules')) { throw '包内混入了 frontend/node_modules，请检查 robocopy 排除规则' }
if (Test-Path (Join-Path $Target 'frontend\src'))        { throw '包内混入了 frontend/src，运行时不需要' }

$whlCount = (Get-ChildItem (Join-Path $Target 'backend\whl_packages') -File).Count
Write-Host ("      whl 依赖包: {0} 个" -f $whlCount) -ForegroundColor Green

# 依赖轮子必须兼容 Python 3.10（x86_64）：cp311+ 轮子装到 3.10 会直接 No matching distribution found
# 校验规则：纯 Python 轮（py3 / py2.py3）与 abi3 轮放行；含 cpython tag 的必须 ≤ cp310
$badWhl = @()
Get-ChildItem (Join-Path $Target 'backend\whl_packages') -Filter *.whl | ForEach-Object {
    $n = $_.Name
    if ($n -match '-cp(\d{2,3})[m-]' -or $n -match '-cp(\d{2,3})-') {
        $tag = [int]$Matches[1]
        if ($tag -gt 310) { $badWhl += $n }
    }
}
if ($badWhl.Count -gt 0) {
    throw ("whl_packages 内含不兼容 Python 3.10 的轮子，请替换为 cp310 版本: " + ($badWhl -join ', '))
}
Write-Host '      whl 兼容性: 全部适配 Python 3.10' -ForegroundColor Green

# start.sh 行尾校验：CRLF 会让 Linux 报 /bin/bash^M: bad interpreter
$sb = [System.IO.File]::ReadAllBytes((Join-Path $Target 'start.sh'))
$hasCrlf = $false
for ($i = 0; $i -lt $sb.Length - 1; $i++) {
    if ($sb[$i] -eq 13 -and $sb[$i + 1] -eq 10) { $hasCrlf = $true; break }
}
if ($hasCrlf) {
    Write-Host '      [修复] start.sh 为 CRLF，已转换为 LF' -ForegroundColor DarkYellow
    $txt = [System.IO.File]::ReadAllText((Join-Path $Target 'start.sh'))
    $txt = $txt -replace "`r`n", "`n"
    [System.IO.File]::WriteAllText((Join-Path $Target 'start.sh'), $txt, [System.Text.UTF8Encoding]::new($false))
}

# ---------------------------------------------------------------- 4/5 打包
Write-Host ''
Write-Host '[4/5] 生成压缩包 ...' -ForegroundColor Yellow

$stamp = Get-Date -Format 'yyyyMMdd-HHmm'
$baseName = "$PackageName-$stamp"
$zipPath = Join-Path $OutDir "$baseName.zip"
$tgzPath = Join-Path $OutDir "$baseName.tar.gz"

if (Test-Path $zipPath) { [System.IO.File]::Delete($zipPath) }
Compress-Archive -Path $Target -DestinationPath $zipPath -CompressionLevel Optimal

# tar.gz 更适合 Linux：保留权限位与 LF，且可以配合 scp + tar xzf 直接落地
$tarExe = Join-Path $env:SystemRoot 'System32\tar.exe'
$tgzMade = $false
if (Test-Path $tarExe) {
    if (Test-Path $tgzPath) { [System.IO.File]::Delete($tgzPath) }
    Push-Location $Stage
    try { & $tarExe -czf $tgzPath $PackageName } finally { Pop-Location }
    if ($LASTEXITCODE -eq 0) { $tgzMade = $true }
}

# ---------------------------------------------------------------- 5/5 报告
Write-Host ''
Write-Host '[5/5] 完成' -ForegroundColor Green
Write-Host ''
Write-Host ("输出目录: {0}" -f $OutDir) -ForegroundColor Cyan
Write-Host ("  {0,-34} {1,8:N2} MB" -f (Split-Path $zipPath -Leaf), ((Get-Item $zipPath).Length / 1MB))
if ($tgzMade) {
    Write-Host ("  {0,-34} {1,8:N2} MB" -f (Split-Path $tgzPath -Leaf), ((Get-Item $tgzPath).Length / 1MB))
}

# 包内实际体积构成（不含 .git / node_modules / src）
Write-Host ''
Write-Host '包内体积构成:' -ForegroundColor Cyan
foreach ($d in @('backend\whl_packages', 'backend', 'frontend\dist', 'data')) {
    $p = Join-Path $Target $d
    if (Test-Path $p) {
        $size = (Get-ChildItem $p -Recurse -File | Measure-Object Length -Sum).Sum
        Write-Host ("  {0,-34} {1,8:N2} MB" -f $d, ($size / 1MB))
    }
}
$total = (Get-ChildItem $Target -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("  {0,-34} {1,8:N2} MB" -f '解压后总计', ($total / 1MB))

Write-Host ''
Write-Host '下一步（Linux 服务器）:' -ForegroundColor Cyan
Write-Host '  scp ' -NoNewline
Write-Host "$baseName.tar.gz user@server:/opt/" -NoNewline -ForegroundColor White
Write-Host ''
Write-Host "  ssh user@server 'cd /opt && tar xzf $baseName.tar.gz && cd $PackageName && bash start.sh'"
Write-Host ''
Write-Host '  默认账号 admin / admin123，访问 http://<server_ip>:5000/mock/mock_server/' -ForegroundColor DarkGray
Write-Host '  生产环境请设置 MOCK_JWT_SECRET 与 MOCK_ADMIN_PASS（见 README.md 配置项）' -ForegroundColor DarkGray
Write-Host ''
