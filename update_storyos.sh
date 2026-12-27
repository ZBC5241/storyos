#!/bin/bash
# ============================================================
# update_storyos.sh —— storyos 双店看板定时更新入口（launchd 调用）
# 建：2026-09-24（18号，晨哥拍板：一天20档，晚间高频）
#
# 链路：复用 shop/data.json（李家村·店长号管线）+ shophyc/data.json（华阳城·经理号管线）
#       → inject_data.py 注入 index.html → 有变化才 git push（SSH-443）
# 特性：零拉数、零浏览器、零用友登录（不与任何链路抢账号/端口，单次约 3-5 秒）
#
# 排期（com.storyos.dashboard.update，2026-10-03 晨哥要求压滞后，改为高频）：
#   10:00-23:55 每 5 分钟一档（168 档/天）。无变化自动跳过（注入仅 3-5 秒），
#   互斥锁防重叠。数据新鲜度跟随上游：李家村=fetch_round A4 产出，华阳城=B 段产出；
#   数据从"用友拉出"到"上线"的总滞后 ≈ 拉数耗时(9-13min) + 最多 5 分钟推送等待。
# ============================================================
set -u
S="/Users/mac/.local/share/TeleAgent/TeleAgent的工作空间/storyos"
LOG="$S/logs/update.log"
NOTIFY="/Users/mac/.local/share/TeleAgent/TeleAgent的工作空间/shop/notify_fail.py"
PY="/Users/mac/.local/share/TeleAgent/runtimes/python/bin/python3"
export HOME=/Users/mac
export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
mkdir -p "$(dirname "$LOG")"
[ -f "$LOG" ] && [ "$(stat -f%z "$LOG" 2>/dev/null || echo 0)" -gt 2097152 ] && : > "$LOG"

# ---- 互斥锁（mkdir 原子锁，仿华阳城）----
LOCK_DIR="/tmp/storyos_update.lock.d"
if [ -d "$LOCK_DIR" ]; then
  if [ -n "$(find "$LOCK_DIR" -maxdepth 0 -mmin +15 2>/dev/null)" ]; then
    echo "⚠️  陈旧锁(>15min)强制释放"
    rm -rf "$LOCK_DIR"
  else
    echo "🔒 上一轮仍在运行，本次跳过" >> "$LOG"
    exit 0
  fi
fi
mkdir "$LOCK_DIR" 2>/dev/null || exit 0
trap 'rm -rf "$LOCK_DIR" 2>/dev/null' EXIT

{
  echo ""
  echo "============================================================"
  echo "  storyos 双店看板更新 · $(date '+%F %T')"
  echo "============================================================"
  cd "$S"

  echo "▶ 1. 注入双店数据"
  "$PY" inject_data.py
  RC=$?
  if [ "$RC" -ne 0 ]; then
    echo "❌ 注入失败 RC=$RC"
    exit "$RC"
  fi

  echo "▶ 1.5 数据新鲜度看门狗（>30min 未更新即非零退出触发告警）【18号 2026-10-23】"
  for f in "$S/server/data/ljc.json" "$S/server/data/hyc.json"; do
    if [ ! -f "$f" ]; then
      echo "❌ 缺少 $f"
      exit 3
    fi
    AGE=$(( $(date +%s) - $(stat -f%m "$f") ))
    if [ "$AGE" -gt 1800 ]; then
      echo "❌ $f 已 $((AGE/60)) 分钟未更新"
      exit 3
    fi
  done
  echo "✅ 双店售票厅数据新鲜"

  echo "▶ 1.8 内容回退闸门（防经理号导出偶发回退冲空当日达成）【18号 2026-12-27】"
  if ! "$PY" "$S/check_no_regress.py" "$S"; then
    echo "[ALERT] 检出数据回退，回滚注入文件并中止推送（保留线上正确版）"
    git checkout HEAD -- index.html data.json server/data/ljc.json 2>/dev/null
    exit 3
  fi

  echo "▶ 2. 检查变化并推送"
  # 【18号 2026-11-12】index.html(内嵌) + data.json(前端轮询) 任一变化都要推，避免漏推
  if git diff --quiet index.html data.json; then
    echo "⏭ 数据无变化，跳过 push"
    exit 0
  fi
  git add index.html data.json
  git commit -m "auto(storyos): 定时更新双店数据 $(date '+%Y-%m-%d %H:%M')" >/dev/null 2>&1
  echo "[push] git push origin main（90s 防挂起超时）"
  git push origin main > /tmp/storyos_push.log 2>&1 &
  pushpid=$!
  ( sleep 90 && kill -9 "$pushpid" 2>/dev/null ) >/dev/null 2>&1 & w=$!
  wait "$pushpid"; PUSH_RC=$?
  kill "$w" 2>/dev/null
  tail -2 /tmp/storyos_push.log
  echo "push RC=$PUSH_RC"
  exit "$PUSH_RC"
} >> "$LOG" 2>&1
RC=$?
if [ "$RC" -ne 0 ]; then
  # 【18号 2026-10-23】告警去重：30 分钟内只外发一次，防每5分钟一轮的告警风暴
  ALERT_STAMP=/tmp/storyos_alert.last
  NOW=$(date +%s); LAST=0
  [ -f "$ALERT_STAMP" ] && LAST=$(stat -f%m "$ALERT_STAMP" 2>/dev/null || echo 0)
  if [ $((NOW - LAST)) -gt 1800 ]; then
    /usr/bin/python3 "$NOTIFY" --stage "storyos看板" --exit-code "$RC" --log "$LOG" --tail 10 >> "$LOG" 2>&1
    touch "$ALERT_STAMP"
    echo "[告警] 已外发（RC=$RC）" >> "$LOG"
  else
    echo "[告警] 30分钟内已告警过，本次只记日志（RC=$RC）" >> "$LOG"
  fi
fi
exit "$RC"
