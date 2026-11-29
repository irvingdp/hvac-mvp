# Threshold Alarm 的判斷跟著 Kafka partition 走，狀態以 DB 為準

topic `raw` 以案場 ID 為 key，所以同一案場的讀值只會由 consumer group `ingest` 裡擁有該 partition 的那個實例依序處理，Threshold Alarm（含 deadband、開機寬限）就在那個實例內判斷，不需要分散式鎖。實例重啟或 rebalance 時，被收回的 partition 先寫完並 commit 手上的批次、丟掉那些案場的記憶體狀態；新擁有者第一次收到某案場的訊息時，從 `alarms` 表載入該案場的 active Alarm 再繼續判斷。通訊中斷不屬於任何一筆讀值，改由 scheduler 定期比對設備最後上報時間來判斷。

## Considered Options

- Alarm 判斷獨立成一個服務並共享狀態（例如放 Redis）：多一個元件，還要處理並發寫入，在這個規模下沒有好處。
- Alarm 狀態只放記憶體：rebalance 後 deadband 狀態會遺失，造成重複觸發或漏掉恢復。
