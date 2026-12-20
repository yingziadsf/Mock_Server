#!/usr/bin/env bash
# 回滚脚本沙箱演练：MODE = buggy | fixed | legacy
#   buggy  —— 用原始脚本复现「回滚后 JS 404」
#   fixed  —— 用修复脚本验证 deploy→rollback 完整还原
#   legacy —— 修复版 rollback 对旧版嵌套备份（dist/dist）的恢复能力
set -e
MODE="${1:-fixed}"
BASE="$(cd "$(dirname "$0")" && pwd)"
SB="$BASE/sandbox"

rm -rf "$SB"
mkdir -p "$SB/app/frontend/dist/assets/monaco" "$SB/app/backend"
mkdir -p "$SB/pkg/files/frontend/dist/assets/monaco" "$SB/pkg/files/backend"

# ── 旧版现场（部署前）──
printf 'OLD-INDEX refs assets/old-aaaa.js\n' > "$SB/app/frontend/dist/index.html"
printf 'OLD-JS\n'          > "$SB/app/frontend/dist/assets/old-aaaa.js"
printf 'OLD-CSS\n'         > "$SB/app/frontend/dist/assets/old-bbbb.css"
printf 'MONACO-WORKER\n'   > "$SB/app/frontend/dist/assets/monaco/worker.js"
printf 'FAVICON\n'         > "$SB/app/frontend/dist/favicon.png"
printf 'OLD-BACKEND\n'     > "$SB/app/backend/main.py"
printf '#!/bin/bash\necho started\n' > "$SB/app/start.sh"

# ── 升级包内容（files/）──
printf 'NEW-INDEX refs assets/new-cccc.js\n' > "$SB/pkg/files/frontend/dist/index.html"
printf 'NEW-JS\n'          > "$SB/pkg/files/frontend/dist/assets/new-cccc.js"
printf 'NEW-CSS\n'         > "$SB/pkg/files/frontend/dist/assets/new-dddd.css"
printf 'MONACO-WORKER\n'   > "$SB/pkg/files/frontend/dist/assets/monaco/worker.js"
printf 'FAVICON\n'         > "$SB/pkg/files/frontend/dist/favicon.png"
printf 'NEW-BACKEND\n'     > "$SB/pkg/files/backend/main.py"

fail=0
ok()  { echo "  PASS $1"; }
bad() { echo "  FAIL $1"; fail=1; }

if [ "$MODE" = "buggy" ]; then
  cp "$BASE/deploy.sh"       "$SB/pkg/deploy.sh"
  cp "$BASE/rollback.sh"     "$SB/pkg/rollback.sh"
else
  cp "$BASE/fixed-deploy.sh"   "$SB/pkg/deploy.sh"
  cp "$BASE/fixed-rollback.sh" "$SB/pkg/rollback.sh"
fi

if [ "$MODE" = "legacy" ]; then
  echo "== legacy: 旧版嵌套备份 + 部署后现场 -> fixed rollback =="
  BK="$SB/pkg/backup_20260101-000000"
  mkdir -p "$BK/frontend/dist" "$BK/backend"
  cp "$SB/app/frontend/dist/index.html" "$BK/frontend/dist/index.html"
  cp "$SB/app/frontend/dist/favicon.png" "$BK/frontend/dist/favicon.png"
  cp -a "$SB/app/frontend/dist" "$BK/frontend/dist/dist"    # <- 旧 bug 的嵌套备份形状
  cp "$SB/app/backend/main.py" "$BK/backend/main.py"
  # 现场 = 部署后（新 dist 已覆盖，模拟旧 rollback 已把现场弄坏之前的部署态）
  rm -rf "$SB/app/frontend/dist"
  cp -a "$SB/pkg/files/frontend/dist" "$SB/app/frontend/dist"
  SKIP_RESTART=1 bash "$SB/pkg/rollback.sh" "$SB/app" "$BK" > "$SB/rollback.log" 2>&1 || { echo "rollback exited $?"; cat "$SB/rollback.log"; }
else
  echo "== $MODE: deploy -> rollback =="
  SKIP_RESTART=1 bash "$SB/pkg/deploy.sh" "$SB/app" > "$SB/deploy.log" 2>&1
  [ -f "$SB/app/frontend/dist/assets/new-cccc.js" ] && ok "部署后新 JS 就位" || bad "部署后新 JS 缺失"
  [ -f "$SB/app/frontend/dist/assets/old-aaaa.js" ] && bad "部署后旧 JS 残留" || ok "部署后旧 JS 已清"
  if [ "$MODE" = "fixed" ]; then
    BK="$(ls -dt "$SB/pkg"/backup_* | head -n1)"
    if [ -f "$BK/frontend/dist/assets/old-aaaa.js" ] && [ ! -e "$BK/frontend/dist/dist" ]; then
      ok "备份布局正确（整棵 dist 平铺，无 dist/dist 嵌套）"
    else
      bad "备份布局异常"
    fi
  fi
  SKIP_RESTART=1 bash "$SB/pkg/rollback.sh" "$SB/app" > "$SB/rollback.log" 2>&1
fi

echo "-- 回滚后现场核查 --"
if [ "$MODE" = "buggy" ]; then
  grep -q OLD-INDEX "$SB/app/frontend/dist/index.html" 2>/dev/null && ok "旧 index.html 已还原（引用旧哈希 JS）" || bad "旧 index.html 未还原"
  [ -f "$SB/app/frontend/dist/assets/old-aaaa.js" ] && bad "旧 JS 竟在 dist/assets/（bug 未复现）" || ok "旧 JS 不在 dist/assets/ —— 浏览器 404 复现"
  [ -f "$SB/app/frontend/dist/dist/assets/old-aaaa.js" ] && ok "旧 JS 被困在 dist/dist/ 嵌套层 —— 根因复现" || bad "未见 dist/dist 嵌套"
  [ -f "$SB/app/frontend/dist/assets/new-cccc.js" ] && ok "新 JS 残留混杂（rollback 不删文件）" || bad "新 JS 未残留"
else
  for f in index.html favicon.png assets/old-aaaa.js assets/old-bbbb.css assets/monaco/worker.js; do
    [ -f "$SB/app/frontend/dist/$f" ] && ok "还原 $f" || bad "缺 $f"
  done
  grep -q OLD-INDEX "$SB/app/frontend/dist/index.html" 2>/dev/null && ok "index.html=旧版" || bad "index.html 非旧版"
  [ -f "$SB/app/frontend/dist/assets/new-cccc.js" ] && bad "新 JS 残留" || ok "无新 JS 残留"
  [ -e "$SB/app/frontend/dist/dist" ] && bad "dist/dist 嵌套残留" || ok "无 dist/dist 嵌套"
  grep -q OLD-BACKEND "$SB/app/backend/main.py" 2>/dev/null && ok "backend/main.py 已还原" || bad "backend/main.py 未还原"
fi

echo "-- 现场文件树（app/） --"
(cd "$SB/app" && find . -type f | sort)
if [ $fail -eq 0 ]; then echo "DRILL($MODE) = PASS"; else echo "DRILL($MODE) = FAIL"; fi
exit $fail
