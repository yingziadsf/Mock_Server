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
pkill -f "uvicorn main:app" 2>/dev/null && sleep 1 || true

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
if curl -sf -o /dev/null "http://127.0.0.1:5000/mock/mock_server/"; then
  echo "回滚完成: 服务已启动"
else
  echo "警告: 健康检查未通过，请查看 /tmp/mock_server.log"
  exit 1
fi
