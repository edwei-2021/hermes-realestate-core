# L4 共用功能模組清單（SHARED-MODULES v0.2，2026-12-19）
v0.2（依外部核心覆核 C6）：不再宣稱「全部純」。common 僅收 **確定性轉換**（geo∕calc∕norm∕identity∕watch.step）；
設定載入（calibers∕registry）、來源適配器、編排（pipeline）、持久∕路由適配為 **effectful 整合層**，經既有端口做 I/O。
判準：≥2 個任務用到＋純邏輯（無 I/O）→進 `realestate.common.*`；含 I/O 者住整合層，呼叫底層端口（抓取=L0 核准客體、存取=L1、排程/投遞=L2/L3）。
每模組都有驗收測試＝契約（紅＝L4 未實作）。

| # | 模組 | 內容 | 緣起任務 | 驗收測 |
| --- | --- | --- | --- | --- |
| 1 | geo | haversine、bbox 預篩必等於全算、半徑圈選、多邊形含括、verify_center 三源定錨閘(>100m 停) | T03B∕T03C∕T1127A∕T05A∕T1122A | test_t03b_geonear∕test_t1127a_radius |
| 2 | calc | segment_median（母體=同區段同類全形）、lowball_select（≤中位×ratio、面積含端點）、車位排除 AND 規則、面積∕價帶過濾 | T03A∕T03B∕T03C∕T05A∕T1127A | test_t03a_lowball∕test_t03c_land |
| 3 | calibers | load∕schema 驗證∕audit_module（任務模組禁內嵌口徑數字）；版本∕正典檔指針 | 全部 | test_cross_cutting∕test_t05a∕test_t1127a |
| 4 | registry | 任務∕看門狗∕來源註冊表：load∕validate（死路徑∕非法 cron∕目標不存在=拒）；正典目錄鎖定 | TWATCH∕T1114D∕T1122A∕TAUC∕全部 cron 腿 | test_twatch_group∕test_cross_cutting |
| 5 | norm | 雙源詞彙正規化：建物型態（591∕信義用詞對應）、樓層∕坪數∕價格單位（坪∕㎡∕遼）、地址正規化、狀態正規化（在售∕下架∕已售∕拍定∕承受） | T03 雙源∕全部報告 | 需補測（見下「缺口」) |
| 6 | id | 永久識別號格式驗證∕正規化：591 完整掛牌代碼∕實價案號∕法拍ID∕掛牌ID；禁流水號 | 全部報告∕池主鍵 | test_t05a_entries_use_permanent_591_ids |
| 7 | gate | 池沿用閘 may_reuse（舊池預篩嚴於新任務→拒）∕新鮮度閘（pool_registry STALE→拒） | 全部掃描∕報告 | test_cross_cutting_pool_reuse_gate |
| 8 | pipeline | 任務骨架：stage 化（掃→池→算→報→投）、冪等 upsert、partial∕error 語意（失敗來源≠0 筆）、游標落盤∕resume、崩潰必收尾送達 | TAUC∕THDB∕T03∕全部 | test_thdb_pipeline∕test_tauc_daily∕test_cross_cutting |
| 9 | render | 報告渲染：永久識別號欄、來源∕查證日附錄、line_break 正規化、禁流水號 regex | 全部報告 | test_t05a（部分） |
| 10 | routing | 投遞路由表解析：system→TG Home、task→註冊表目標、未列→RouteError | 全部交付 | test_cross_cutting_system_alerts_route_home_only |
| 11 | watch | 通用物件狀態機：基線靜默∕僅變更∕同狀態去重∕終態確認閘（先問 Ed）∕下架≠賣出∕撤回可配置 | T1122A∕TWATCH∕T1114D | test_t1122a∕test_twatch∕test_t1114d |

## 不進共用模組的（邊界宣告）
- 目的地准入∕速率桶∕配額∕熔斷＝L0；來源遍歷∕解析∕有界重試及診斷證據的保存＝上層來源適配器／任務實例，且每次對外請求仍須走 L0 核准客體。池∕revision∕帳本＝L1；排程∕受理閘∕事件去重投遞＝L2/L3。共用模組不得內建房地產診斷檔格式或來源私有欄位。
- 逐案人工複核（3A∕3C）＝人工步驟，框架只開「覆核佇列」介面，不自動化判斷。
- geocode 外部查詢＝走 L0 bucket；結果回寫 L1 欄位（含來源∕驗證狀態）。

## 缺口（本輪盤點新增，須補驗收測）
1. **norm 無測試**：雙源詞彙對應表（591↔信義 建物型態∕狀態）是 T03 雙源正確性的根，下一版補 test_norm。
2. render 目前只測識別號，缺「line_break∕附錄」斷言。
3. gate 新鮮度閘只測沿用、未測 STALE 拒絕路徑。
