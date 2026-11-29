# Demo 環境自架在個人 Mac，用 Cloudflare Tunnel 對外

整套系統（Kafka、TimescaleDB 與 7–8 個容器，需要 3–4 GB RAM 且 24/7 不休眠）在免費雲端方案上不是會休眠、就是記憶體不足，所以用一份 docker compose 跑在個人 Mac 上，再由 compose 內的 cloudflared 容器把服務經 Cloudflare Tunnel 公開，不需要開放對內的連接埠。代價是可用性取決於這台電腦，所以平台運行時間以第一筆讀值入庫起算，不以容器 uptime 為準。

## Considered Options

- Oracle Cloud Always Free ARM VM：資源足夠，但需要註冊、綁卡，而且常搶不到機器。
- Render、Railway 等 PaaS 免費方案：會休眠，且一個服務只能跑單一容器。
