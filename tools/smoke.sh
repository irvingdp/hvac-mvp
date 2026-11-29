#!/usr/bin/env bash
# 整條 pipeline 的 smoke test：起 compose（不含 cloudflared），確認讀值入庫、api 有回應、故障注入會觸發 Alarm。
set -euo pipefail
cd "$(dirname "$0")/.."
tools/init-env.sh
export FAULT_INJECTION=on  # smoke 要用手動注入驗證 Alarm；本機跑完後 api 會保持開啟，記得 docker compose up -d api-a api-b 關回去
SERVICES="mosquitto kafka timescaledb migrate simulator mqtt-bridge ingest-a ingest-b ingest-c shadow-a shadow-b scheduler api-a api-b prometheus caddy"
psql() { docker compose exec -T timescaledb psql -U hvac -tAc "$1"; }
wait_for() { # $1 描述, $2 秒數, 其餘為指令
  local what=$1 secs=$2; shift 2
  for _ in $(seq "$secs"); do if "$@" >/dev/null 2>&1; then echo "ok: $what"; return 0; fi; sleep 1; done
  echo "FAIL: $what"; docker compose logs --tail 30; return 1
}

docker compose up -d --build $SERVICES
wait_for "讀值寫入 TimescaleDB" 180 bash -c "[ \"\$(docker compose exec -T timescaledb psql -U hvac -tAc 'select count(*) from readings')\" -gt 500 ]"
wait_for "api snapshot ready（經由 Caddy）" 60 bash -c "curl -sf localhost:8080/api/snapshot | grep -Eq '\"ready\": ?true'"
wait_for "三個 ingest 都分到 partition" 60 bash -c "curl -sf localhost:8080/api/snapshot | python3 -c 'import json,sys; g=json.load(sys.stdin)[\"kafka\"][\"groups\"][\"ingest\"]; sys.exit(0 if sum(1 for m in g[\"members\"] if m[\"partitions\"])==3 else 1)'"
curl -sf -XPOST localhost:8080/api/faults -H 'content-type: application/json' -d '{"type":"overheat","site":"taipei-hotel"}'
echo
wait_for "過熱注入觸發 Threshold Alarm" 120 bash -c "[ \"\$(docker compose exec -T timescaledb psql -U hvac -tAc \"select count(*) from alarms where site='taipei-hotel' and kind='threshold_high'\")\" -ge 1 ]"
echo "readings=$(psql 'select count(*) from readings') rejected=$(psql 'select count(*) from rejected_payloads') alarms=$(psql 'select count(*) from alarms')"
