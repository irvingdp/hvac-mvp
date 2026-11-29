# hvac-mvp：一份程式碼，服務所有案場

多案場空調設備資料平台的 MVP。50 個案場的設備各自用不同的欄位名稱、不同的單位上報資料；平台依每個案場的設定，把它們轉成同一組標準點位，判定每筆讀值的品質，並依案場自己的閾值觸發 Alarm。

**差異是資料，不是程式。** 新增一個案場是新增一份 `sites/<site>.yaml`，不是新增一個 `if`。

- 簡報：<https://irvingdp.github.io/hvac-mvp/>
- 名詞定義：[GLOSSARY.md](GLOSSARY.md)
- 設計決策：[docs/adr/](docs/adr/)（0001–0007）

## 架構

```
 simulator ──MQTT──▶ Mosquitto ──▶ mqtt-bridge ──▶ Kafka topic raw（6 partitions，key = 案場 ID）
 (50 案場,                         單一實例,          │
  158 台設備)                       原樣轉送            ├─▶ consumer group「ingest」        ingest-a/b/c ──批次 COPY──▶ TimescaleDB
                                                       ├─▶ consumer group「ingest-shadow」 shadow-a/b（候選版規則，只比對）     │
                                                       └─▶ consumer group「api-tap-*」     api-a/b（即時原始上報）               │
                                                                                                                                │
                                         scheduler（通訊中斷，每 10 秒）◀──────────────────────────────────────────────────────┤
                                                                                                                                ▼
                                 瀏覽器 ◀── cloudflared ◀── Caddy（前端 + /api 負載平衡）◀── api-a/b ◀── 查詢 ───────────────────┘
                                                                                       ▲
                                                                     Prometheus（抓每個服務的 /metrics）
```

| 容器 | image | 職責 |
|---|---|---|
| simulator | hvac-mvp | 依案場設定反向產生各案場格式的原始上報；故障注入（自動劇本與手動）；約 0.5% 髒資料 |
| mqtt-bridge | hvac-mvp | MQTT → Kafka，原樣轉送，key = 案場 ID |
| ingest-a/b/c | hvac-mvp | 解析、單位換算、品質判定、Threshold Alarm、批次寫入 |
| shadow-a/b | hvac-mvp | 用候選版品質規則處理同一批資料，只統計差異 |
| scheduler | hvac-mvp | 通訊中斷判斷 |
| api-a/b | hvac-mvp | REST + SSE 即時推送、手動故障注入（預設關閉） |
| migrate | hvac-mvp | 驗證所有案場設定、建立/更新 schema（跑完就結束） |
| Mosquitto、Kafka、TimescaleDB、Prometheus、Caddy、cloudflared | 官方 | |

自家服務全部是**同一個 `hvac-mvp` image**，用不同的 command 啟動（`hvac-mvp ingest`、`hvac-mvp api`…）。

### 幾個值得一看的地方

- **同一案場由同一個實例依序處理**：topic `raw` 以案場 ID 為 key。Threshold Alarm 的狀態（deadband、開機寬限）就留在擁有該 partition 的 ingest 裡，rebalance 時以 DB 為準接手。→ [ADR 0001](docs/adr/0001-alarm-state-follows-partition.md)
- **沒有一筆被默默丟掉**：good / suspect 進 `readings`，拒收的整份原始上報進 `rejected_payloads`。→ [ADR 0006](docs/adr/0006-rejected-payloads-stored-separately.md)
- **at-least-once + 去重**：同一個 transaction 寫完才 commit offset，重播由唯一索引擋掉。→ [ADR 0007](docs/adr/0007-at-least-once-with-dedupe.md)
- **平台停了不等於設備斷線**：超過一半的設備同時沒上報時，scheduler 判斷是平台這端的問題，不會一口氣觸發上百個通訊中斷。
- **觀測不掛 Docker socket**：dashboard 上的流量與 uptime 全部來自各服務自己暴露的 Prometheus 指標，對外公開的 api 不碰主機權限。

## 現場 demo 腳本

1. **總覽頁**：平台運行時間（從第一筆讀值起算，重新部署不歸零）、即時架構圖、partition 分配。
2. **點「新竹晶圓廠」**：左邊是 YAML（°F、W），中間是它的原始上報，右邊是換算後的標準點位。再點「台北飯店」（°C、kW）比較：存進去長得一樣。
3. **模擬故障**：simulator 約每 5 分鐘自動讓一台設備出狀況，「模擬故障」區塊即時顯示離 Alarm 還差多少（出水溫度 → high、幾秒沒上報 → 60 秒）。
   要現場注入：手動注入 API 在公開網址上預設關閉，先在 `.env` 設 `FAULT_INJECTION=on` 並 `docker compose up -d api-a api-b`，再從本機送出：
   ```bash
   curl -XPOST localhost:8080/api/faults -H 'content-type: application/json' -d '{"type":"overheat"}'    # 約 20 秒觸發 Threshold Alarm
   curl -XPOST localhost:8080/api/faults -H 'content-type: application/json' -d '{"type":"comm_loss"}'   # 約 60 秒觸發通訊中斷
   ```
   開著的期間任何人都能從公開網址注入，demo 完記得把 `.env` 改回並再 `docker compose up -d api-a api-b`。
4. **Rebalance**：`docker compose stop ingest-b`，約 15–20 秒後 P2、P3 分給其他實例，Alarm 狀態從 DB 接手；`docker compose start ingest-b` 再分回來。

## 在本機跑

需要 Docker（約 3–4 GB RAM）。

```bash
tools/init-env.sh                     # 第一次：產生 .env（隨機資料庫密碼，已在 .gitignore）
docker compose up -d --build
open http://localhost:8080            # 只綁 127.0.0.1
docker compose logs cloudflared | grep trycloudflare   # quick tunnel 的公開網址
```

開發：

```bash
uv sync && uv run pytest              # 核心邏輯單元測試
tools/smoke.sh                        # 整條 pipeline：讀值入庫、api、故障注入觸發 Alarm
cd frontend && npm install && npm run dev   # /api 代理到 localhost:8080
```

修改案場設定後 `docker compose restart`（`sites/` 是掛進容器的）。重新產生 50 個案場：`uv run python tools/gen_sites.py`。

## 部署（這台 Mac 24/7 跑）

→ [ADR 0002](docs/adr/0002-self-hosted-on-mac-via-cloudflare-tunnel.md)

1. 系統設定 → 能源：接電源時不進入睡眠（螢幕可關）。或 `sudo pmset -c sleep 0`。
2. Docker Desktop → Settings → General：開啟「Start Docker Desktop when you sign in」。所有容器都是 `restart: unless-stopped`。
3. 更新：`git pull && docker compose up -d --build`。

### 換成固定網址（named tunnel）

quick tunnel 的網址在 cloudflared 容器重啟時會變，而且不支援 SSE（前端會退回輪詢）。改用自己放在 Cloudflare 的網域（目前是 <https://hvac.irvingdp.io>）：

```bash
cf() { docker run --rm --user "$(id -u):$(id -g)" -e HOME=/cf -w /cf/.cloudflared \
  -v "$PWD/.cloudflared:/cf/.cloudflared" cloudflare/cloudflared:2024.12.2 "$@"; }
mkdir -p .cloudflared                       # 已在 .gitignore / .dockerignore
cf tunnel login                             # 瀏覽器授權，選你的網域
cf tunnel create hvac-mvp                   # 產生 .cloudflared/<tunnel-id>.json
cf tunnel route dns hvac-mvp hvac.example.com
```

建立 `.cloudflared/config.yml`：

```yaml
tunnel: <tunnel-id>
credentials-file: /etc/cloudflared/<tunnel-id>.json
ingress:
  - hostname: hvac.example.com
    service: http://caddy:80
  - service: http_status:404
```

在 `.env` 加上：

```
CLOUDFLARED_COMMAND=tunnel --no-autoupdate --metrics 0.0.0.0:2000 --config /etc/cloudflared/config.yml run
```

最後 `docker compose up -d cloudflared`。

## 目錄

```
sites/              50 份案場設定（差異都在這裡）
src/hvac_mvp/       所有自家服務（同一個 package、同一個 image）
  config.py         案場設定 schema
  points.py         標準點位目錄與單位換算
  normalize.py      原始上報 → 標準點位值、拒收判定
  quality.py        suspect 判定（跳點、卡死）；正式版與候選版規則
  alarms.py         Threshold Alarm（純邏輯）
  pipeline.py       一則上報 → 讀值、拒收、Alarm 事件
  ingest.py / shadow.py / scheduler.py / bridge.py / simulator.py / api.py
  schema.sql        TimescaleDB schema（hypertable、壓縮、retention、continuous aggregate）
frontend/           dashboard（Vite + React + TS，SSE）
infra/              Mosquitto、Caddy、Prometheus 設定
docs/slides/        簡報（GitHub Pages）
docs/adr/           設計決策
tools/              案場產生器、smoke test
```
