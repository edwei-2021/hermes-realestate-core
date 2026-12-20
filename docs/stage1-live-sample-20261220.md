# Q5 Stage 1 有界源抽樣 — 2026-12-20

依專家覆核包（`docs/EXPERT-REVIEW-20261220.md`）分級閘門第 1 級執行。
工具：`scripts/stage1_sample.py`（每任務獨立暫存池、`gone_rounds=1`、1 頁／≤3 詳情、
走本機 egressd 受管出口，無旁路）。
原始報告：`docs/stage1-20261220.json`；round `stage1-*`，scratch 池不入正式庫。

## 逐源誠實判定

| 任務/源 | rows | complete | 判定 | 判讀 |
| --- | --- | --- | --- | --- |
| t03 / 591 出售 | 31 | False | `Capped`（頁數上限 1） | 抽樣如實 partial，非完整列舉 |
| t03 / 信義出售 | 0 | False | `SourceDegraded`（第一頁渲染 0 卡） | 零卡**未**被標 complete——B1/Q1 守衛在真站成立 |
| trent / 591 出租 | 30 | False | `Capped` | 同上 |
| trent / 信義出租 | 3 | False | `Capped`（詳情限 3，sitemap 全量更多） | sitemap 解析＋詳情鏈路活著 |
| tauc / 法拍 toestate | 100 | False | `Capped`（頁數上限 1） | 表格＋鏈路解析正常 |
| tlvr / plvr 115S3 | 5803 | **True** | done | 唯一合法 complete：整季 ZIP 有明確完結語義 |

`run_scan` 全部 `done`/`partial`，無 `ILLEGAL` 狀態；零筆源一律帶失敗記號，
「零卡＝完成」路徑在線上被閘死（腳本內建斷言，違反即整輪 FAIL）。

## 閘道快照（前／後）

四桶（b591、bsinyi、b_auct3p、bgov_open）**新增 violations ＝ 0**、熔斷全閉、
每日額度消耗在限內（數值見 JSON `budget_before/after`）。本輪含**一次受管瀏覽器
會話**（信義出售渲染，經 sidecar 代理同計 bsinyi 桶、無旁路）。
執行結束後 daemon 端結算快照：四桶 `concurrency.in_use=0`、`outstanding=[]`
（permit 全數歸還）、熔斷全閉。`bsinyi` 桶 `violations=1` 為**既存基線**
（執行前後同值，新增＝0，依「零新增、非絕對零」守則）。

## 結論與下一步

- Stage 1 通過：每個源如實報 done/partial/degraded，無假 complete，無新增違規。
- 可進 Stage 2（≤3 頁／≤8 詳情、單源逐個、≤半速）；**前提**是 t03/591、trent 的
  `Capped`→seeded 舊列在降級輪存活驗證（Stage 2 驗收條件內含），建議連 seed 行一起做。
- 信義出售維持 degraded、土地維持 probe——不動（Q1/Q4 各自另有有界探測程序）。
- 本腳本屬取證工具，不進排程、嚴禁進 CI（真站流量）。
