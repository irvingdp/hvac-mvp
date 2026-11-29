# 寫入語意是 at-least-once，靠去重得到「效果上只寫一次」

ingest 每 1 秒或每 500 筆，把讀值、拒收、Alarm 事件、設備最後上報時間在同一個 DB transaction 寫完，成功後才 commit Kafka offset。崩潰在兩者之間會造成重播，重複的讀值由唯一索引 `(mac, point, ts)` 擋掉（先 COPY 進暫存表，再 `INSERT … ON CONFLICT DO NOTHING`），重複的 Alarm 由「每個 (設備, 點位, 種類) 最多一筆 active」的部分唯一索引擋掉。

## Considered Options

- Kafka transaction（exactly-once）：只在 Kafka 到 Kafka 之間成立，寫進外部資料庫仍然需要自己去重。
- 先 commit offset 再寫 DB：崩潰時會遺失資料，違反「沒有一筆被默默丟掉」。
