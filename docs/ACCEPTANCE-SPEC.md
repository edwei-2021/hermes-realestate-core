# L4 hermes-realestate-core 驗收介面契約（ACCEPTANCE-SPEC v0.2）
本包是**驗收契約**：測試先紅、L4 實作後轉綠＝驗收合格。介面簽名以下為準。
v0.2（依外部核心覆核 C1–C10）：池拓撲∕complete 語意∕envelope∕yielded 以 ARCH-SPEC v1.2 為準；本檔不重複。

## 套件 `realestate`
- `realestate.calibers.load(task_id) -> dict`：口徑由 reg/calibers/<task>.yaml 載入；找不到拋 KeyError。任何任務模組**不得內嵌**口徑數字（用 `calibers.audit_module()` 掃）。
- `realestate.registry.load(path) -> Registry`；`Registry.validate()`：script/cron/投遞目標不存在→拋 `RegistryError`（死路徑零容忍，比對 L2 死路徑測試法；測試必斷言**錯誤碼**，非泛 FileNotFound）。
- `realestate.scan.run_scan(task_id, *, egress, pool, clock) -> ScanResult(status, counts, notes)`
  - status ∈ `done|partial|error|yielded`；egress 拋 `FetchError` 的來源→該來源計入 partial、**嚴禁**把失敗來源的 0 筆寫成 diff removal（R2）；每源產 `SourceScanResult(complete, coverage, failure)`（ARCH-SPEC v1.2 §1）。
  - 同一**已提交輪**以同 `scan_round_id` 重放→pool 零新 revision；新觀測 substantive 未變→零新 revision（掃描戳不進 hashed payload）。
  - 雙源任務（caliber `dual_source: true`）只成功一個來源→status=partial 且 notes 含缺源名。
- `realestate.reports.lowball_select(rows, cal) -> list`：純函式（實作住 calc、reports 再匯出同名；規格∕測**同名同檔**，C9）。`price_per_ping <= median*ratio` 含等號；面積 `area_min<=x<=area_max` 含端點；華廈含車位排除=車位坪數占比>parking_ratio **且** 車位價>parking_price_max（AND）；公寓僅店面（`use=="店面"`）。
- `realestate.geo.near(rows, center, radius_m) -> list`：先 bbox 後精算，**結果必等於**純 haversine 全算（防級聯漏件，R6 教訓）。`verify_center(a,b,*,max_diff_m=100)` 單一簽名（作廢 `tol_m`，C9）。
- `realestate.watch.Watchdog(spec, *, delivery, human)`：純 `step(spec,state,new)->(state,events)` ＋ **狀態契約**（C8）：`{target: {prior_norm_state, pending_confirm, last_event_id, schema_version}}` 由整合層落盤；**首次觀測**一般態=基線靜默、已終態=發確認 Alert（T1122A∕T1114D 兩規格在此**故意不同**，caliber `first_obs_terminal_confirm` 區分）；投遞失敗→記錄 failure/unknown，絕不記成功。
- `realestate.delivery.Delivery(table).send(kind, task_id, text) -> Receipt`：薄 L3 適配；`kind=="system"`→TG Home；任務→註冊表目標；未列→`RouteError`；失敗原樣回報（C6）。
- `realestate.pipeline.run_task(task_id, *, scheduler, egress, pool, delivery, clock) -> RunResult(status, counts, notes, yielded, results)`
  - status ∈ `done|partial|error|yielded`；`yielded`＝受理端真實 `Yielded.reason`（用真 Scheduler∕Gate，禁布林 paused 旗標，C6）。
  - 中途拋錯→status=error、游標已落盤（可 resume）、delivery 已收尾告警（狀態機完整，含崩潰路徑）。

## 底層邊界與真依賴測試法則
限流/permit/breaker=L0；池∕revision∕full_round=L1；受理∕讓路=L2；路由∕投遞=L3。
**fake 僅用於純 L4 行為**；凡涉 **池拓撲∕envelope∕full_round∕冪等∕freshness（C1∕C2∕C4∕C7）之測，必打真 L1 pin**（`test_absence_scope_real_l1.py`）；受理∕投遞關鍵路徑至少一小片真 L2/L3 整合切片。

## 可選上層診斷（另依 `SPEC-REQ-upper-diagnostics` 修訂版實作）
診斷由 L4 任務實例手動啟動，資料只經既有 L0 受管出口；沒有診斷請求時，治理與渲染命令序列不增加。L0 只轉交通用事件，不存頁面內容；L4 收集器有明確事件／位元組上限，overflow 或事件啟用失敗須標記證據不完整。預設輸出經遮罩；個案如需原始 HTML、origin headers 或 origin cookies，須使用獨立受限的上層證據儲存及明示的擷取能力。禁止將 L0 代理憑證寫入任何上層產物。這不變更 L1 schema，亦不把診斷流量當作完整來源快照。
