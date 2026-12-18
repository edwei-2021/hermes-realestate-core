"""realestate — 域層（L4 fetch／L5 calibers／L6 tasks），骨架（SPEC 於 P5/P6）。

紀律（REBUILD-PLAN §3.5–3.7）：
- 抓取全部經 L0 被認可客戶端；抓取鏈不开 socket、不碰 SQL。
- 域名詞∕口徑常數只准出現在本 repo；每檔註明出處需求檔＋Ed 定案日期。
- L6 任務＝一份 YAML（組裝 L2/L4/L5 元件），禁直接 import L0/L1 套件
  （CI import lint 擋，P7 前補上 lint）。
- platform_lock.yaml 鎖三個平台 repo 版號；switch.yaml 每任務新/舊軌開關，
  同站永遠單軌（換軌＝開關，絕不雙軌）。
"""
__version__ = "0.1.0"
