# 外部專家審查請求：凍結點＋設計規格＋實作修改說明（2026-12-20）

## 0. 讀這份文件的人請先知道

- 本 repo 狀態已**凍結**：`l4-managed-browser-and-matrix` @ `2f940dd`（PR#2 open，CI 全綠，未經 Ed 合併）。
  egressd repo 凍結在 main `fcc29a2`（PR#3 已合併）。凍結期間維護者不再試錯改碼。
- 凍結原因：下列 Q1 已嘗試兩次（選擇器修正、加長 settle＋捲動）仍無法收斂，按 Ed 規則停手，
  改為請直接看 repo 的專家給**審閱後的實作建議**。
- 期望產出：逐 Q 給「可採／不可採＋理由＋具體實作方案（分支或 patch 建議）」。
  請勿直推 main；請開分支或提供 diff，由維護者與 Ed 審後落地。

## 1. 我們在做大事的一句話

把房地產資料擷取系統分層重建（L0~L4），核心信仰：**所有對外請求只能經唯一閘道**
（額度／熔斷／審計），**記錄只標記不刪除**，**失敗不得被吞成缺席**，**抽樣不得被寫成完整**。

## 2. 分層與入口（請照這順序讀 repo）

| 層 | repo | 一句話 | 關鍵檔 |
|---|---|---|---|
| L0 出口閘道 | `hermes-egressd` | loopback sidecar：桶額度／熔斷／審計；瀏覽器流量同冊同桶 | `docs/SPEC.md`、`policy/buckets.yaml`、`egressd_client.py`、`egressd_sidecar/` |
| L1 記錄層 | `hermes-datacore` | append-only；無 delete API（ADR-001）；`gone_at` 標記 | `docs/`、模組匯出清單 |
| L4 房地產域 | 本 repo | 源政策＋parse＋掃描排程 | `docs/SPEC.md`（§13 補條）、`realestate/adapters.py`、`realestate/managed_browser.py`、`realestate/scan.py` |
| 實測 | 本 repo | 11 案例低負載實測矩陣 | `scripts/live_matrix.py`、`docs/live-matrix-20261220.md`（11/11 pass） |

### 不可違反的紅線（任何建議都要先過這關）
1. 唯一出口：http 經 `EgressClient`、渲染經 sidecar 受管瀏覽器；**禁繞道**（直接 launch 裸 playwright＝違規，SPEC §13 紀律 1）。
2. 受管瀏覽器 **fail-closed**：閘道／憑證／chromium 不可用 → 拋 `browser_egress_unavailable`，**絕不降級**直連。
3. L1 **無 delete**；硬刪除＝人工核准流程（ADR-001）。
4. **失敗≠缺席**：源抓不到必須帶 `.source` 如實報錯（`Capped`＝抽樣誠實、`SourceDegraded`＝內容不可解析），嚴禁回空清單冒充「沒有資料」。
5. 政策檔（`policy/buckets.yaml`）禁密鑰／個資；需 token 的站只寫環境變數名稱。
6. 離線 CI 不打真實站；live 測只在本機正式閘道、瀏覽器測只打 `127.0.0.1` fixture。
7. cap 耗盡而源還有更多 → 必拋 `Capped`、本輪標 partial；嚴禁把抽樣寫成完整列舉。

## 3. 本輪已收斂的實作修改（給專家複審用，不需重做）

| # | 漏洞（實測抓到） | 修法 | 位置 |
|---|---|---|---|
| 1 | L0 HTTP 出口無預設 timeout：真站連上不回包→整輪死鎖 25 分＋permit 掛死被 `lease_expired` 誤記 violations | `request()` 預設 `(10.0, 60.0)`；標量只覆蓋讀；元組原樣通過；RPC 側維持 `max(rpc_timeout_s, timeout_s+10)` | egressd `4cbf366`→PR#3 合併 `fcc29a2`＋`tests/test_client_timeout.py` |
| 2 | 一個源接線 TypeError 炸整輪 | `ParserEgress.fetch` 把非源例外包 `AdapterError(name, e)`（補 `.source`）→ scan 源隔離 | `scripts/live_round.py` |
| 3 | chromium 路徑解析在 asyncio loop 內呼叫 playwright Sync API | 路徑移到同步側 `render()`，`executable=` 傳入 | `realestate/managed_browser.py` |
| 4 | 列表頁 0 卡被當成 `Capped`（看似正常抽樣） | 新增 `SourceDegraded`（帶 `.source`∕`code="degraded"`），第一頁 0 卡如實報錯 | `realestate/adapters.py:rows_sinyi_sale` |
| 5 | plvr 政府站對無效路徑回 200（SPA 回落）＝「404 當空」風險實例 | 測例改打真 404 源（toestate）；**系統性解法未定→見 Q2** | `scripts/live_matrix.py:M07` |

## 4. 未收斂問題（要專家看 repo 給實作建議的部分）

### Q1（主問題）信義出售源：Next.js SPA 骨架不水合，headless 拿不到內容
- 現象（全部有取證，`docs/live-matrix-20261220.md` M01／M05）：
  - `https://www.sinyi.com.tw/buy/list/taipei/103-zip` 經**受管瀏覽器**渲染成功
    （title 正確、無擋字牆、流量如實計入 `bsinyi` 桶額度＝治理沒旁路）。
  - 但 DOM 無任何物件卡連結（`/buy/house/` 命中 0）、`__NEXT_DATA__` 只有殼、
    零 list 類 XHR、body 僅 ~1.6KB、settle 10s＋捲動後依然 0 卡。
  - 出租線的 sitemap→詳情頁路徑仍可用（M02 通過）；**只有 list 頁失效**。
- 已試（兩次，凍結）：①換／放寬選擇器 ②加長 settle＋捲動觸發lazy load。皆不收斂。
- 推論：站方對無頭環境不做 hydration（或需要互動／指紋條件），舊 SSR 假設失效。
- 請專家評估並給具體做法，候选方向（不設限）：
  a. 從渲染環境 observable（`__NEXT_DATA__`∕webpack chunk∕fetch monkey-patch 於 `evaluate`）
     反查列表 JSON API 端點與必要 headers，走 HTTP 桶直取（比照 591 data API 正典）；
  b. sidecar 支援注入 init script／stealth 層（動 L0 規格，要評估值不值）；
  c. 接受信義出售源退役，出售雙源降單源（591），文件化除名。
- 制約：不得繞 L0；不得為了過測例把 0 卡改回「正常」；政策紅線照 §2。

### Q2 plvr 軟 200：內容存在性不能靠 HTTP 碼
現況只在測例層換目標。請給系統性設計（例：L4 解析器統一「結構驗證失敗→`SourceDegraded`」
準則，或 port 層 content-type／schema 閘），含適用的源清單與回歸測設計。

### Q3 sidecar 收尾競態殘角（未證明存在）
`ManagedBrowser.close()` 就地結算後、proxy 關閉前，理論上殘留請求仍可領證無人結算。
`bsinyi` 現存 1 筆 violation 已可由死鎖 `lease_expired` 解釋，但競態無法證偽。
請看 `egressd_sidecar/`（close∕`_reap_all`∕`open_granted_keys`）判斷是否需要設計上堵死
（例：關閉先停發證→有期限結算→再關 proxy 的三段狀態機），並給崩潰路徑收尾。

### Q4 法拍純土地線 0 lot
toestate `/land` 路徑存在但 detail 連結正則 0 命中（房屋線格式不同）。
請給取樣方法∕解析重設計（或判定該線無價值直接除名）。

### Q5 放大前的分級閘門
目前全鏈只到抽樣級（591 31 列／信義租 3／法拍 100／實價 5803 done）。
放大到全量前該走什麼階梯（列數∕速率∕熔斷觀察窗），請給可操作的驗收清單。

## 5. 實測證據位置
- 最終輪 11/11：`docs/live-matrix-20261220.md`（本 repo）
- 死鎖根因取證（TCP ESTAB／wchan／audit lease_expired）與修復反証（25 分掛死→58.5s ReadTimeout）：
  egressd PR#3 正文
- CI：realestate PR#2（unit∕integration 3.11∕3.13 綠）；egressd test∕browser E1–E10 綠

## 6. 維護者會怎麼用你們的建議
逐條審閱→可採者開分支實作→照本 repo 紀律補回歸測＋實測矩陣案例→CI 綠→Ed 合併。
「改變規格或限制邊界」的提議也可以直接提，Ed 接受這選項。
