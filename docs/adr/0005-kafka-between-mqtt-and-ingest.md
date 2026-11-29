# MQTT 與 ingest 之間放 Kafka，即使流量很低

demo 流量只有約 16 msg/s，直接讓 ingest 訂閱 MQTT 就夠用。仍然放 Kafka 的原因是要的不是吞吐量，而是三個性質：以案場 ID 為 key 的 partition 保證同一案場依序、由同一個實例處理（ADR 0001 依賴這點）；ingest 停機或部署期間訊息留在 topic 裡，回來後從 commit 的位置繼續；新增 consumer group（ingest-shadow、api-tap）可以讀同一批資料而不影響正式流量。mqtt-bridge 只做原樣轉送、單一實例，靠 MQTT 持久 session 撐過自己的重啟。

## Considered Options

- ingest 直接用 MQTT shared subscription：可以水平擴展，但無法依案場固定分流，也無法重播。
