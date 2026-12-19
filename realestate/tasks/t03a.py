"""t03a 低單價圈選任務（口徑全在 reg/calibers/t03a.yaml，本檔零數字）。"""
from __future__ import annotations

from realestate import calc, calibers


def select(rows: list) -> list:
    cal = calibers.load("t03a")["lowball"]
    return calc.lowball_select(rows, cal)
