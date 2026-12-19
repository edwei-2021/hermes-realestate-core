# 來源驗證台規格（SOURCE-TESTPLAN v0.2，2026-12-19）
v0.2（依外部覆核修訂）：九探針正名；通過準則收斂；失敗歸屬表取代「任何失敗＝下層缺陷」；crosswalk∕游標歸屬 L4；池拓撲依 ARCH-SPEC v1.1 §1。
定位：**測試用項目**。用真實異質來源當探針，驗證 L0∕L1∕L2∕L3 共用機制在宣告條件下的整合正確性。全 shadow：不投遞∕不出報告∕不寫業務口徑。

## 入台準則（合規先行）
- robots∕ToS 全站 Disallow 者不入台（法拍快報∕鑫創∕591法拍子站∕樂居→排除，除非 Ed 逐源裁決）
- WAF 牆站（樂屋）＝渲染型探針，走受管瀏覽器路徑∕最低費率；灰色者不入台
- 一律試撈級費率（L0 source profile 強制）：每日 1 次∕0.2 rps∕≤200 頁/日

## 三組九探針（v0.2 正名：v0.1 誤寫「八」）
### A 售
| 源 | 路徑 | 主打驗證 |
| --- | --- | --- |
| A1 永慶 buy.yungching | 列表→詳情（靜態） | 適配器全流程；池 `src_yungqing_sale`；ld+json 解析 |
| A2 永義 buy.yungyi-house | 列表→詳情（靜態） | 同類源第二實例（適配器可複製性）；池 `src_yungyi_sale` |
| A3 樂屋 rakuya | 詳情（WAF 牆） | 受管瀏覽器路徑∕拒絕含 `retry_after_s`∕**末頁失敗注入** |
### B 租
| 源 | 路徑 | 主打驗證 |
| --- | --- | --- |
| B1 永慶租售 rental 頁 | 列表 | 同域多 product 線∕bucket 隔離；池 `src_yungqing_rent` |
| B2 PTT 租屋板 | 看板清單 | 非結構化來源正規化壓力∕既有實作轉標竿 |
### C 法拍
| 源 | 路徑 | 主打驗證 |
| --- | --- | --- |
| C1 ToEstate /foreclosures | 列表→詳情（靜態） | 每日大量 diff∕拍定狀態流 |
| C2 樹懶 treelazy /real-estate/<市> | 純路徑列表 | TGOS 座標欄進 geo 契約；禁帶參數 URL 紀律 |
| C3 TOP topestate /properties | 列表 | 稀貴欄位（停拍原因）；部分覆蓋源 coexist |
| C4 司法院開放資料 22892∕22893 | JSON API | 官方骨幹；**拍定僅留 3 個月→歷史累計池正當性** |

**池拓撲（ARCH-SPEC v1.1 §1）**：每探針（源×dataset×覆蓋範圍）各一**物理池**；跨源視圖＝L4 邏輯聯集＋crosswalk；未完成全遍歷之輪 `complete=False`∕零 absence 推進。

## 機制×探針覆蓋矩陣
- L0：per-source permit∕費率（A3 牆∕C1 大頁）∕429∕拒絕含 `retry_after_s`∕breaker；全局額度∕L2 slot 的**合法**交互（延遲可接受、狀態不得互污染）
- L1：`to_envelope` 界線（對真 pin）∕各源池 substantive revision（掃描戳不進實質 payload）∕full_round 語意三場景∕freshness 獨立
- L2/L3：九腿併發受理∕讓路（真 `Yielded`）∕同任務不並行∕崩潰收尾∕投遞去重∕Receipt
- L4（自證，不歸因下層）：解析∕正規化∕crosswalk 品質∕回填游標
- 邊界宣告驗證：台內不寫業務口徑；過濾只到「欄位齊否∕主鍵穩否∕diff 對否」

## 通過準則 v0.2
- **P1（7 日）**：逐源完整率∕假 removal=0∕**substantive** revision 無重複（掃描戳變化不計）；源可用性∕L4 解析失敗∕下層故障**分開計數**
- **P2（故障注入）**：≥2 源注入中斷∕末頁失敗∕429∕permit 拒絕∕parse 錯∕恢復；判準＝**無跨源狀態污染∕無假 gone**（其他源延遲可接受）；注入案例≠窮盡，結論只及案例
- **P3（crosswalk 品質）**：30 件人工核∕計偽陽性∕偽陰性∕棄權∕價格∕狀態衝突——**L4 品質閘**，失敗修 L4 比對器，不得預設歸因下層
- **P4（歷史回放）**：以**固定 fixture 歷史**∕預期查詢釘死；證 L1 儲存取回＋L4 事件模型；來源實際消失不算證明未擷取歷史
- **P5（併發∕收尾）**：九腿併發，注入排隊∕暫停∕L0 狀態變化∕投遞錯誤；核真實 `Yielded.reason`∕Receipt；回填游標 L4 自管
**全綠的意義**：已驗證整合路徑在宣告條件下通過＝可作 L4 業務 SPEC 前提；不是一般性「下層足夠」證明。

## 失敗歸屬表
| 失敗面 | 歸屬 |
| --- | --- |
| 源存取∕政策∕封鎖 | 源∕合規（回 NEW-SOURCE-GATE） |
| permit∕配額∕breaker 異常 | L0 |
| 遍歷∕解析∕正規化∕crosswalk | L4 |
| envelope∕full_round∕帳本 | L1 |
| 受理∕讓路∕收尾 | L2 |
| 路由∕投遞∕收執 | L3 |
| fixture∕環境 | 測試台 |

## 產物
- 每探針腳本（fetch→parse→pool→diff，經真 L0∕L1∕L3 端口）
- 日報（只進 TG Home）：逐源抓取∕失敗∕complete 率∕假 removal∕substantive revision∕歸屬分類
- **X3 品質帳本契約（Ed 12-19 准採納，`realestate/source_quality.py`）**：`ScanObservation` 鍵＝(source, dataset, scan_id)，整數 Unix 秒；complete 定義＝`coverage_final ∧ expected==fetched ∧ fetch_error is None ∧ parse_errors==0 ∧ valid==seen`（partial∕空 final 快照永不計入）；同 scan_id 重放→拒收（不得灌率）；`QualityLedger` 回 `QualitySummary`（FRESH∕STALE∕UNKNOWN＋診斷碼）；**唯讀**：不得標記 gone、不得授權 full_round。我方擴充：observation 帶 `scope_id`（缺→UNKNOWN，供三源定錨追溯）
- 結案報告：矩陣＋歸屬統計＋P1–P5 判定
