-- 可重複執行（migrate 服務每次啟動都會跑）
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- 讀值長表格：每個標準點位一列，各有自己的品質（slide 07）。只存 good / suspect。
CREATE TABLE IF NOT EXISTS readings (
    ts             timestamptz      NOT NULL,
    site           text             NOT NULL,
    mac            text             NOT NULL,
    point          text             NOT NULL,
    value          double precision NOT NULL,
    quality        text             NOT NULL CHECK (quality IN ('good', 'suspect')),
    quality_reason text,
    source_raw     text
);
SELECT create_hypertable('readings', by_range('ts', INTERVAL '1 day'), if_not_exists => TRUE);

-- 已啟用壓縮的 hypertable 不能再跑 CREATE INDEX（即使 IF NOT EXISTS），所以只在第一次執行
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM timescaledb_information.compression_settings WHERE hypertable_name = 'readings') THEN
        CREATE UNIQUE INDEX IF NOT EXISTS readings_dedupe ON readings (mac, point, ts);
        CREATE INDEX IF NOT EXISTS readings_site_ts ON readings (site, ts DESC);
        ALTER TABLE readings SET (timescaledb.compress, timescaledb.compress_segmentby = 'mac, point',
                                  timescaledb.compress_orderby = 'ts');
    END IF;
END $$;
SELECT add_compression_policy('readings', INTERVAL '2 days', if_not_exists => TRUE);
SELECT add_retention_policy('readings', INTERVAL '14 days', if_not_exists => TRUE);

-- 1 分鐘聚合，保留 1 年
CREATE MATERIALIZED VIEW IF NOT EXISTS readings_1m
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 minute', ts) AS bucket, site, mac, point,
       avg(value) AS avg, min(value) AS min, max(value) AS max, count(*) AS n
FROM readings WHERE quality = 'good'
GROUP BY bucket, site, mac, point
WITH NO DATA;
SELECT add_continuous_aggregate_policy('readings_1m', start_offset => INTERVAL '1 hour',
       end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '1 minute', if_not_exists => TRUE);
SELECT add_retention_policy('readings_1m', INTERVAL '365 days', if_not_exists => TRUE);

-- 拒收：整份原始上報留紀錄，不進分析（ADR 0006）
CREATE TABLE IF NOT EXISTS rejected_payloads (
    received_at timestamptz NOT NULL,
    site        text        NOT NULL,
    mac         text,
    point       text,
    reason      text        NOT NULL,
    detail      text,
    payload     text        NOT NULL
);
SELECT create_hypertable('rejected_payloads', by_range('received_at', INTERVAL '1 day'), if_not_exists => TRUE);
SELECT add_retention_policy('rejected_payloads', INTERVAL '14 days', if_not_exists => TRUE);

-- Alarm：active → cleared，永久保留
CREATE TABLE IF NOT EXISTS alarms (
    id            bigserial PRIMARY KEY,
    site          text        NOT NULL,
    mac           text        NOT NULL,
    point         text        NOT NULL,
    kind          text        NOT NULL CHECK (kind IN ('threshold_high', 'threshold_low', 'comm_loss')),
    started_at    timestamptz NOT NULL,
    cleared_at    timestamptz,
    trigger_value double precision,
    threshold     double precision,
    clear_reason  text
);
CREATE UNIQUE INDEX IF NOT EXISTS alarms_one_active ON alarms (mac, point, kind) WHERE cleared_at IS NULL;
CREATE INDEX IF NOT EXISTS alarms_started ON alarms (started_at DESC);

-- 通訊中斷判斷用：設備最後一次被收到上報的時間（收到時間，不是設備時鐘）
CREATE TABLE IF NOT EXISTS device_last_seen (
    mac       text PRIMARY KEY,
    site      text        NOT NULL,
    last_seen timestamptz NOT NULL
);

-- 平台運行時間與累計數字：不受 retention 影響
CREATE TABLE IF NOT EXISTS platform_meta (
    key   text PRIMARY KEY,
    value timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS platform_counters (
    name  text PRIMARY KEY,
    value bigint NOT NULL DEFAULT 0
);
INSERT INTO platform_counters (name) VALUES ('readings'), ('rejected'), ('suspect')
ON CONFLICT DO NOTHING;

-- 手動故障注入的冷卻判斷（多個 api 實例共用）
CREATE TABLE IF NOT EXISTS fault_requests (
    id           bigserial PRIMARY KEY,
    requested_at timestamptz NOT NULL DEFAULT now(),
    fault_type   text        NOT NULL,
    site         text,
    duration_s   int         NOT NULL
);

-- Shadow 比對的差異樣本（只留最近的）
CREATE TABLE IF NOT EXISTS shadow_diffs (
    ts               timestamptz NOT NULL,
    site             text        NOT NULL,
    mac              text        NOT NULL,
    point            text        NOT NULL,
    value            double precision,
    prod_quality     text,
    candidate_quality text,
    candidate_reason text
);
SELECT create_hypertable('shadow_diffs', by_range('ts', INTERVAL '1 day'), if_not_exists => TRUE);
SELECT add_retention_policy('shadow_diffs', INTERVAL '3 days', if_not_exists => TRUE);
