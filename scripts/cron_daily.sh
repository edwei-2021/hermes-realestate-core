#!/bin/bash
# 新軌每日蒐集 cron shim（P7 第二批；Ed 12-22 令直啟，L0 控速）
# cron_daily.py 全部抓取經 egressd 領證（b591/bsinyi/b_auct3p/bgov_open 桶），
# 成功安靜、崩潰/未完整才 stdout（→TG Home）。
set -u
CORE="$HOME/Rebuild202612/hermes-realestate-core"
PY="$HOME/Rebuild202612/hermes-egressd/.venv/bin/python"
SOCK="/run/user/1000/hermes-egressd/egressd.sock"
[ -S "$SOCK" ] || { echo "每日蒐集未跑：egressd daemon 不在（socket 缺失）"; exit 1; }
cd "$CORE" || exit 1
# 12-27：參數穿透（手動補腿用，如 --tasks tnnsale,tnnrent）
timeout 6h "$PY" scripts/cron_daily.py --db /mnt/d/h-data/datacore "$@"
exit $?
