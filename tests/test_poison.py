"""一則畸形上報只能拒收自己，不能讓 ingest 崩潰或讓整批寫不進 DB。"""

import json
from datetime import datetime, timezone

import pytest

from hvac_mvp import pipeline as pl
from hvac_mvp.config import load_sites
from hvac_mvp.pipeline import Pipeline

NOW = datetime(2026, 11, 28, 2, 0, 30, tzinfo=timezone.utc)
SITES = load_sites()
OK = {"ts": "2026-11-28T02:00:00Z", "DEVICE_ID": "0012CF111111",
      "values": {"CHWST": 7.1, "KW": 312.5, "RUN": True}}


def process(raw, site="taipei-hotel"):
    return Pipeline(SITES).process(site, raw if isinstance(raw, bytes) else json.dumps(raw).encode(), NOW)


def assert_storable(out):
    for r in out.rejected:
        for s in (r.site, r.mac, r.point, r.reason, r.detail, r.payload):
            if s is not None:
                assert "\x00" not in s
                s.encode("utf-8")


def test_huge_integer_rejects_only_that_point():
    out = process({**OK, "values": {**OK["values"], "CHWST": 10 ** 400}})
    assert [(r.reason, r.point) for r in out.rejected] == [("bad_value", "chw_supply_temp")]
    assert {r.point for r in out.readings} == {"power_kw", "run_status"}


@pytest.mark.parametrize("raw,reason", [
    ({**OK, "DEVICE_ID": "\x00"}, "unknown_device"),
    ({**OK, "DEVICE_ID": "\ud800"}, "unknown_device"),
    ({**OK, "ts": "\x00"}, "bad_timestamp"),
    ({**OK, "ts": "\ud800"}, "bad_timestamp"),
    (b"\x00\xff", "bad_json"),
    (b"[" * 200_000, "bad_json"),
])
def test_rejected_rows_are_storable(raw, reason):
    out = process(raw)
    assert [r.reason for r in out.rejected] == [reason]
    assert_storable(out)


def test_unknown_site_name_is_storable():
    out = process(OK, site="x\x00\ud800")
    assert out.rejected[0].reason == "unknown_site"
    assert_storable(out)


def test_unexpected_parse_error_rejects_payload(monkeypatch):
    def boom(*_):
        raise ZeroDivisionError
    monkeypatch.setattr(pl, "parse", boom)
    out = process(OK)
    assert [(r.reason, r.detail) for r in out.rejected] == [("parse_error", "ZeroDivisionError")]
    assert not out.readings and out.seen_mac is None


def test_db_error_while_loading_state_is_not_swallowed():
    """DB 斷線不是壞資料：要往外丟，讓 offset 不前進、之後重播。"""
    def db_down(_):
        raise ConnectionError
    with pytest.raises(ConnectionError):
        Pipeline(SITES, load_active_alarms=db_down).process("taipei-hotel", json.dumps(OK).encode(), NOW)
