#!/usr/bin/env bash
# Web 测试桩管理系统 - Linux 离线启动脚本
# 运行环境：Python 3.10+（离线轮子为 cp310，见 backend/whl_packages/）
# 用法: bash start.sh [端口]          （首次运行自动从本地 whl 安装依赖）
#       bash start.sh --run [端口]    （依赖已安装，直接启动）
# 端口为纯数字（如 5002），等价于 MOCK_PORT 环境变量（两者同给时以参数为准）；
# 监听地址用 MOCK_HOST 控制（缺省 0.0.0.0）。
set -e
cd "$(dirname "$0")"

# 参数解析：--run 开关与端口（纯数字）顺序不限，端口可出现在任意位置
_RUN=0
_PORT_ARG=""
for a in "$@"; do
  case "$a" in
    --run) _RUN=1 ;;
    *[!0-9]*|"") echo "用法: bash start.sh [--run] [端口]（端口须为数字，或用 MOCK_PORT 环境变量）"; exit 1 ;;
    *) _PORT_ARG="$a" ;;
  esac
done
if [ -n "$_PORT_ARG" ]; then
  export MOCK_PORT="$_PORT_ARG"
fi

PY=python3
if ! command -v $PY >/dev/null 2>&1; then PY=python; fi

if [ "$_RUN" != "1" ]; then
  echo "[1/2] 从本地 whl 包离线安装 Python 依赖..."
  $PY -m pip install --no-index --find-links=./backend/whl_packages -r backend/requirements.txt
else
  echo "[1/2] 跳过依赖安装（--run）"
fi

echo "[2/2] 启动服务（端口 ${MOCK_PORT:-5000}）..."
# 端口/地址由 MOCK_PORT / MOCK_HOST 控制（缺省 0.0.0.0:5000）；
# 经 python main.py 启动会同时启用同端口 TCP 代理分流（HTTP CONNECT / SOCKS5），
# 直跑 uvicorn 时仅代理不启用、Web 不受影响。
cd backend
exec $PY main.py
