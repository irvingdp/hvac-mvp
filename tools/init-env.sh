#!/usr/bin/env bash
# 產生 .env：資料庫密碼不進 repo。已經有 POSTGRES_PASSWORD 就不動。
set -euo pipefail
cd "$(dirname "$0")/.."
touch .env
if ! grep -q '^POSTGRES_PASSWORD=' .env; then
  echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" >> .env
  chmod 600 .env
  echo "已在 .env 產生 POSTGRES_PASSWORD"
fi
