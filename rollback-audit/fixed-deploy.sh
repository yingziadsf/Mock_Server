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
pkill -f "uvicorn main:app" 2>/dev/null && sleep 1 || true

log "[3/4] 覆盖新文件..."
if [ -d "${APP_DIR}/frontend/dist" ]; then
  rm -rf "${APP_DIR}/frontend/dist"
fi
cp -a "${PKG_DIR}/files/." "${APP_DIR}/"


log "[4/4] 重启服务..."
if [ "${SKIP_RESTART:-0}" = "1" ]; then
  log "SKIP_RESTART=1，已跳过重启；请手动执行: cd ${APP_DIR} && bash start.sh --run"
  exit 0
fi
cd "${APP_DIR}"
nohup bash start.sh --run > /tmp/mock_server.log 2>&1 &
sleep 3
if curl -sf -o /dev/null "http://127.0.0.1:5000/mock/mock_server/"; then
  log "部署成功: 服务已启动（运行日志 /tmp/mock_server.log）"
else
  log "警告: 健康检查未通过，请查看 /tmp/mock_server.log"
  log "一键回滚: bash ${PKG_DIR}/rollback.sh ${APP_DIR}"
  exit 1
fi
