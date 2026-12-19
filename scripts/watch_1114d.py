#!/usr/bin/env python3
"""部署佔位（覆核 12-19 P1-6）：真實腳本在部署側 ~/.hermes/scripts/。"""
import os, runpy, sys
target = os.path.join(os.environ.get("HERMES_SCRIPT_DIR",
                      os.path.expanduser("~/.hermes/scripts")), "watch_1114d.py")
sys.argv[0] = target
runpy.run_path(target, run_name="__main__")
