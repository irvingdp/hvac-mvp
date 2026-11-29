# hvac-mvp

多案場空調設備資料平台：把各案場格式不同的設備上報資料，依案場設定轉成同一組標準點位，判定品質並觸發 Alarm。

## 案場與設備

**案場（Site）**：
一個裝有空調設備、獨立上報資料的物理場所，例如一間飯店或一座晶圓廠。
_Avoid_: 場域、客戶、專案

**案場設定（Site Config）**：
描述一個案場所有差異的資料：設備清單、原始欄位到標準點位的對應、單位、Alarm 閾值。
_Avoid_: 設定檔、profile

**設備（Device）**：
案場中一台以 MAC 識別、會上報讀值的空調設備。
_Avoid_: 機台、裝置、sensor

## 資料

**原始上報（Raw Payload）**：
設備送出、尚未依案場設定解析的訊息，欄位名稱與單位因案場而異。
_Avoid_: 原始資料、message

**標準點位（Point）**：
跨案場統一的量測項目名稱與單位，例如 `chw_supply_temp`（°C）、`power_kw`（kW）、`run_status`。
_Avoid_: tag、欄位、channel

**讀值（Reading）**：
某設備在某時間、某標準點位上的一個數值，附帶品質判定。
_Avoid_: 數據點、sample、record

**品質（Quality）**：
對一筆讀值可信度的判定：`good`、`suspect`（保留並標記原因，如跳點、卡死）、`rejected`（不進分析但留紀錄，如缺值、時間戳在未來、超出物理範圍）。
_Avoid_: 狀態、validity

## Alarm

**Alarm**：
一段「某設備某條件異常」的持續狀態，生命週期為 `active → cleared`，沒有確認（ack）步驟。
_Avoid_: 告警、報警、警報、alert、事件

**Threshold Alarm**：
標準點位的讀值超出案場設定的 high/low 而觸發，回到 deadband 內才恢復的 Alarm。
_Avoid_: 閾值告警、超限

**通訊中斷（Comm Loss）**：
一種 Alarm：設備超過一段時間沒有任何上報而觸發，收到上報後恢復。
_Avoid_: 斷線、offline、離線

**故障注入（Fault Injection）**：
在模擬設備上刻意製造異常上報（過熱、跳點、卡死、停止上報），讓 Alarm 經由真實流程觸發。
_Avoid_: 假 Alarm、mock alarm

**控制指令（Control Command）**：
由平台下發到真實設備、改變其運轉的指令，例如調整設定點，須受案場安全邊界限制；與只作用在模擬設備的故障注入不同。
_Avoid_: 命令、下控

**Shadow 比對（Shadow Comparison）**：
用下一版解析邏輯處理與正式版相同的原始上報，只統計結果差異、不寫入讀值，用來在上線前以真實流量驗證新版本。
_Avoid_: 影子測試、canary

## 運行

**平台運行時間（Platform Uptime）**：
從第一筆讀值入庫起算的累計時間，重新部署不歸零；有別於單一容器自身的 uptime。
_Avoid_: 上線時間
