# 同一個 hvac-mvp image：simulator / mqtt-bridge / ingest / ingest-shadow / scheduler / api
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 \
    SITES_DIR=/app/sites PATH="/app/.venv/bin:$PATH"
WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY sites ./sites
RUN uv sync --frozen --no-dev

# 不以 root 執行：程式只讀 /app 與掛進來的 sites/，不寫檔
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER app

ENTRYPOINT ["hvac-mvp"]
