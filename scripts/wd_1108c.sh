#!/usr/bin/env bash
# 部署佔位（覆核 12-19 P1-6）：本 repo 只掛註冊表骨架，真實腳本在部署側。
# 本檔存在的意義＝讓 Registry.validate() 的 dead_script 閘通過；
# 實際執行一律轉交部署正典目錄的同名腳本。
set -euo pipefail
exec "${WD_SCRIPT_DIR:-$HOME/.hermes/profiles/watchdog/scripts}/wd_1108c.sh" "$@"
