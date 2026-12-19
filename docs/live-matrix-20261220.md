# L0~L4 低負載實測矩陣報告（2026-12-20）

- 定位：**測試項目，不是正式服務**——暂存池（matrix-db3）、不掛 cron、不動正式池。
- 閘道：本機 egressd（真 sidecar∕真桶∕真熔斷）；站：全部真實目標站、低負載（小 cap∕少頁∕少詳情）。
- 結果：**11/11 pass**，總時程含一次限流等待。

## 逐案例

### M01_出售双源 — PASS（40.6s）
591∕信義(瀏覽器) t03 全鏈入庫
- status=partial
- 591: rows=31 complete=False failure=Capped:capped:出售頁數上限 1（本輪為抽樣，非完整列舉）@591
- sinyi: rows=0 complete=False failure=SourceDegraded:degraded:sinyi: 第一頁渲染 0 卡：選擇器失效或受管瀏覽器被站側抵製

### M02_出租双源 — PASS（7.3s）
591∕信義(SSR+詳情) trent 入庫
- status=partial
- 591: rows=30 complete=False failure=Capped:capped:出租頁數上限 1（本輪為抽樣，非完整列舉）@591
- sinyi: rows=3 complete=False failure=Capped:capped:租屋詳情限 3 筆（sitemap 全量更多）（本輪為抽樣，非完整列舉）@sinyi

### M03_法拍 — PASS（2.6s）
toestate 房屋 1 頁→入庫
- status=partial
- court: rows=100 complete=False failure=Capped:capped:法拍頁數上限 1（本輪為抽樣，非完整列舉）@court

### M04_實價 — PASS（2.8s）
plvr 115S3 全季→入庫
- status=done
- lvr: rows=5803 complete=True failure=None

### M05_受管瀏覽器治理 — PASS（6.6s）
渲染流量計入桶額度（無旁路）
- target=bsinyi
- cards=0
- bsinyi_daily 34→36
- cards=0（空頁或 JS 不匹配——列入觀察）

### M06_未在册域名 — PASS（0.0s）
no_bucket_map fail-closed
- 如預期拒绝: no_bucket_map:'example.com' 不在域名冊，拒絕發出請求

### M07_404不等空 — PASS（0.5s）
http_404 必須 FetchError
- 如預期: http_404 for https://toestate.tw/nope-99999.htm

### M08_空不等錯 — PASS（1.6s）
合法空價帶 rows=0 不拋錯
- rows=0＋如預期 Capped（出售頁數上限 1（本輪為抽樣，非完整列舉））：空∕cap 皆非「錯」

### M09_法拍土地線 — PASS（1.5s）
toestate land 入口∕格式取證
- land 路徑=['/land']
- lot 樣本=[]
- lot 數=0（格式與房屋線待查）

### M10_treelazy — PASS（64.3s）
robots.txt 政策取證（不掃站）
- Disallow=['/real-estate?', '/*?*city=', '/*?*district=', '/*?*keyword=', '/*?*page=', '/company/0', '/company/1', '/company/2', '/company/3', '/company/4']

### M11_額度快照 — PASS（0.0s）
四桶每日額度∕熔斷∕violations
- b591: 12/5000 breaker_open=False violations=0
- bsinyi: 36/3000 breaker_open=False violations=1
- b_auct3p: 14/300 breaker_open=False violations=0
- bgov_open: 6/500 breaker_open=False violations=0

## 本輪找到∕修掉的漏洞
- **L0**：HTTP 出口無預設 timeout → 真站不回包整輪死鎖＋permit 掛死誤記 violations。修：預設（連 10s∕讀 60s），egressd PR#3 已合併（`fcc29a2`）。
- **L4 調度端**：一個源接線 TypeError 炸掉整輪 → ParserEgress 補 `.source` 源隔離。
- **受管瀏覽器**：chromium 路徑解析在 asyncio loop 內呼叫 Sync API → 移到同步側。
- **失敗≠缺席**：信義出售頁 0 卡曾被當成 `Capped`（看似正常抽樣）→ 新增 `SourceDegraded`，第一頁 0 卡如實報錯。
- **源端事實**：plvr 對無效路徑回 200（SPA 回落）——「404 當空」風險是實例，政府站不能靠 HTTP 碼判存在；sinyi list 已轉 Next.js SPA，headless 骨架不水合（0 卡），出售線來源端對策待裁。
- **限流≠破口**：bmisc 共用桶 rate_exhausted 是閘門正解，測例改為可辨識∕重試。
