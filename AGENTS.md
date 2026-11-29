# AGENTS.md

給在這個 repo 工作的 coding agent。

## 先讀

- `GLOSSARY.md`：用詞以它為準。說「Alarm」，不說告警、報警、alert；說「讀值」「標準點位」「案場設定」。
- `docs/adr/`：做違反某份 ADR 的改動前，先提出來，不要直接改。

## 規則

- 案場之間的差異只能放在 `sites/*.yaml`。不要在程式裡寫 `if site == ...` 或依模板分支（ADR 0004）。
- 標準點位目錄（`points.py`）是資料契約：改名或改單位會影響所有案場與歷史資料。
- `alarms.py`、`quality.py`、`normalize.py` 保持純邏輯、無 I/O，新行為先在 `tests/test_core.py` 補測試。
- `schema.sql` 每次部署都會重跑，所以必須可重複執行；已啟用壓縮的 hypertable 不能再 `CREATE INDEX`。
- 對外公開的服務（api、Caddy）不掛 Docker socket、不暴露 Mosquitto / Kafka / DB 連接埠。

## 驗證

```bash
uv run pytest -q
cd frontend && npm run build
tools/smoke.sh
```
