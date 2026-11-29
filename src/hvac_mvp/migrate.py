from importlib.resources import files

from . import common
from .config import all_sites

log = common.setup("migrate")


def main() -> None:
    all_sites()  # 案場設定有錯就在這裡失敗，其他服務不會啟動
    conn = common.connect_db(autocommit=True)
    conn.execute(files("hvac_mvp").joinpath("schema.sql").read_text(encoding="utf-8"))
    log.info("schema up to date; %d site configs valid", len(all_sites()))
