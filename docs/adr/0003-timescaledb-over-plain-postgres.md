# 讀值存在 TimescaleDB，而不是純 PostgreSQL

讀值是只增不改的時序資料，約每天 150 萬列，需要依時間分區、原始資料保留 14 天後刪除、1 分鐘聚合保留 1 年，並且要壓縮。TimescaleDB 是 PostgreSQL extension，用 hypertable、retention policy、continuous aggregate 與原生壓縮處理以上需求，SQL 與 driver（psycopg 3）都跟 PostgreSQL 相同。純 PostgreSQL 要靠 pg_partman 加自己寫的 rollup 與清除排程，且沒有壓縮。
