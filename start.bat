@echo off
REM Web 测试桩管理系统 - Windows 本地启动脚本
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] 未检测到 python，请先安装 Python 3.10+
  pause
  exit /b 1
)

if "%1"=="--run" goto run

echo [1/2] 安装 Python 依赖（优先使用本地 whl 包，缺失时联网补齐）...
python -m pip install --find-links=backend\whl_packages -r backend\requirements.txt
if errorlevel 1 (
  echo [WARN] 本地安装失败，尝试联网安装...
  python -m pip install -r backend\requirements.txt
)

:run
echo [2/2] 启动服务（端口 5000）...
REM 端口/地址由 MOCK_PORT / MOCK_HOST 控制（缺省 0.0.0.0:5000）；
REM 经 python main.py 启动会同时启用同端口 TCP 代理分流（HTTP CONNECT / SOCKS5，
REM 见 README「TCP 代理」章节），直跑 uvicorn 时仅代理不启用、Web 不受影响。
cd backend
python main.py
pause
