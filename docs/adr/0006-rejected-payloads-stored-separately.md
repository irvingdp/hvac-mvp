# 拒收的資料整份另存，不進讀值表

`readings` 只存 good 與 suspect，`rejected_payloads` 存被拒收的整份原始上報加上原因。被拒收的資料常常對應不到標準點位（缺設備 ID、未知設備、時間戳在未來），塞進 `readings` 會有大量空欄位，而且每個分析查詢都得記得過濾。分開存之後，分析查詢不用防禦性過濾，追查問題時也拿得到「設備當時到底送了什麼」。

## Consequences

- 單一點位缺值或超出範圍時，同一份上報裡其他正常點位照常寫入 `readings`；`rejected_payloads` 記錄是哪個點位、什麼原因。
- 兩張表的 retention 都是 14 天；累計數字另存在 `platform_counters`，不受 retention 影響。
