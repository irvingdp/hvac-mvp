import json
from datetime import datetime, timedelta, timezone

import pytest

from hvac_mvp.alarms import HIGH, CommLossHold, ThresholdEvaluator
from hvac_mvp.config import load_sites
from hvac_mvp.normalize import parse
from hvac_mvp.points import from_canonical, to_canonical
from hvac_mvp.quality import QualityRules, QualityTracker

NOW = datetime(2026, 11, 28, 2, 0, 30, tzinfo=timezone.utc)
SITES = load_sites()
HOTEL, FAB = SITES["taipei-hotel"], SITES["hsinchu-fab"]


def payload(**kw) -> bytes:
    return json.dumps(kw).encode()


# ---- slide 05–07：兩種寫法，存進去長得一樣 ----------------------------------

def test_hotel_and_fab_normalize_to_same_values():
    hotel = parse(HOTEL, payload(ts="2026-11-28T02:00:00Z", DEVICE_ID="0012CF111111",
                                 values={"CHWST": 7.1, "KW": 312.5, "RUN": True}), NOW)
    fab = parse(FAB, payload(ts="2026-11-28T02:00:01Z", MAC="0012CF222222",
                             values={"SupplyTemp": 44.8, "Power": 312500, "Running": True}), NOW)
    as_dict = lambda r: {v.point: round(v.value, 1) for v in r.values}
    assert as_dict(hotel) == as_dict(fab) == {"chw_supply_temp": 7.1, "power_kw": 312.5, "run_status": 1.0}
    assert not hotel.rejections and not fab.rejections
    assert hotel.values[0].source_raw == "CHWST = 7.1 °C"


@pytest.mark.parametrize("unit", ["degC", "degF", "degC_x10", "kW", "W", "bool", "int01", "onoff"])
def test_units_round_trip(unit):
    value = 1.0 if unit in ("bool", "int01", "onoff") else 7.1
    assert to_canonical(from_canonical(value, unit), unit) == pytest.approx(value, abs=0.01)


# ---- slide 08：拒收 -------------------------------------------------------------

def test_missing_value_rejects_only_that_point():
    r = parse(HOTEL, payload(ts="2026-11-28T02:00:00Z", DEVICE_ID="0012CF111111",
                             values={"KW": 312.5, "RUN": True}), NOW)
    assert [(x.reason, x.point) for x in r.rejections] == [("missing_value", "chw_supply_temp")]
    assert {v.point for v in r.values} == {"power_kw", "run_status"}


def test_future_timestamp_rejects_payload():
    r = parse(HOTEL, payload(ts="2026-11-28T04:00:00Z", DEVICE_ID="0012CF111111",
                             values={"CHWST": 7.1, "KW": 1, "RUN": True}), NOW)
    assert r.payload_rejected and r.rejections[0].reason == "future_timestamp"


def test_fahrenheit_sent_as_celsius_is_out_of_range():
    r = parse(HOTEL, payload(ts="2026-11-28T02:00:00Z", DEVICE_ID="0012CF111111",
                             values={"CHWST": 44.8, "KW": 312.5, "RUN": True}), NOW)
    assert [(x.reason, x.point) for x in r.rejections] == [("out_of_range", "chw_supply_temp")]


@pytest.mark.parametrize("raw,reason", [
    (b"not json", "bad_json"),
    (payload(ts="2026-11-28T02:00:00Z", values={}), "missing_device_id"),
    (payload(ts="2026-11-28T02:00:00Z", DEVICE_ID="FFFFFFFFFFFF", values={}), "unknown_device"),
    (b"[" * 200_000, "bad_json"),
    (payload(ts="0001-01-01T00:00:00+14:00", DEVICE_ID="0012CF111111", values={}), "bad_timestamp"),
    (payload(ts="9999-12-31T23:59:59-14:00", DEVICE_ID="0012CF111111", values={}), "bad_timestamp"),
])
def test_payload_level_rejections(raw, reason):
    r = parse(HOTEL, raw, NOW)
    assert r.payload_rejected and r.rejections[0].reason == reason


# ---- slide 08：suspect ----------------------------------------------------------

def series(tracker, values, start=NOW, step=10, mac="M", point="chw_supply_temp"):
    return [tracker.assess(mac, point, start + timedelta(seconds=i * step), v) for i, v in enumerate(values)]


def test_spike_is_suspect_and_next_normal_value_is_good():
    q = series(QualityTracker(), [7.1, 7.2, 11.3, 7.2])
    assert q == [("good", None), ("good", None), ("suspect", "spike"), ("good", None)]


def test_sustained_step_is_accepted_as_new_level():
    q = series(QualityTracker(), [7.1, 12.0, 12.0, 12.1, 12.0])
    assert [x[0] for x in q] == ["good", "suspect", "suspect", "good", "good"]


def test_stuck_after_15_minutes_unchanged():
    q = series(QualityTracker(), [7.1] * 92)  # 91 × 10 秒 > 15 分鐘
    assert q[89] == ("good", None) and q[90] == ("suspect", "stuck")


def test_candidate_rules_are_stricter():
    vals = [7.0, 7.8]  # 4.8 °C/min：正式版 good，候選版（4 °C/min）suspect
    assert series(QualityTracker(), vals)[1][0] == "good"
    assert series(QualityTracker(QualityRules(rate_overrides={"chw_supply_temp": 4.0})), vals)[1][0] == "suspect"


def test_run_status_is_not_checked_for_stuck():
    q = series(QualityTracker(), [1.0] * 100, point="run_status")
    assert all(x == ("good", None) for x in q)


# ---- slide 09：Alarm 閾值 ---------------------------------------------------------

def run(ev, temps, running=True, start=NOW, mac="0012CF111111"):
    out = []
    for i, t in enumerate(temps):
        vals = {"run_status": 1.0 if running else 0.0}
        if t is not None:
            vals["chw_supply_temp"] = t
        out += [(e.action, e.kind) for e in ev.evaluate(mac, start + timedelta(seconds=10 * i), vals)]
    return out


def test_high_alarm_raises_and_clears_after_deadband():
    ev = ThresholdEvaluator(HOTEL)  # high 10, deadband 0.5
    assert run(ev, [9.0, 10.2, 10.4, 9.7]) == [("raise", HIGH)]
    assert run(ev, [9.4], start=NOW + timedelta(minutes=1)) == [("clear", HIGH)]


def test_no_alarm_when_stopped_and_active_alarm_clears_on_stop():
    ev = ThresholdEvaluator(HOTEL)
    assert run(ev, [15.0], running=False) == []
    ev2 = ThresholdEvaluator(HOTEL)
    run(ev2, [11.0])
    assert run(ev2, [11.0], running=False, start=NOW + timedelta(minutes=1)) == [("clear", HIGH)]


def test_startup_grace_suppresses_alarm_for_10_minutes():
    ev = ThresholdEvaluator(HOTEL)
    run(ev, [15.0], running=False)
    start = NOW + timedelta(seconds=10)
    assert run(ev, [12.0] * 60, start=start) == []  # 開機後 10 分鐘內
    assert run(ev, [12.0], start=start + timedelta(minutes=10)) == [("raise", HIGH)]


def test_unknown_start_time_after_rebalance_has_no_grace():
    ev = ThresholdEvaluator(HOTEL)
    assert run(ev, [12.0]) == [("raise", HIGH)]


def test_restored_alarm_is_not_raised_again():
    ev = ThresholdEvaluator(HOTEL)
    ev.restore({("0012CF111111", "chw_supply_temp", HIGH)})
    assert run(ev, [11.0, 9.0]) == [("clear", HIGH)]


def test_per_site_thresholds_differ():
    assert run(ThresholdEvaluator(HOTEL), [9.5]) == []
    assert run(ThresholdEvaluator(FAB), [9.5], mac="0012CF222222") == [("raise", HIGH)]


# ---- 通訊中斷：平台剛恢復時暫停觸發 ---------------------------------------------------
def _tick(hold, start, end, outage=False):
    """像 scheduler 一樣每 10 秒檢查一次，回傳最後一次能不能觸發。"""
    t, ok = start, None
    while t <= end:
        ok = hold.may_raise(t, platform_outage=outage)
        t += 10
    return ok


def test_comm_loss_held_after_scheduler_start():
    hold = CommLossHold(hold_s=60, gap_s=30, now=1000)
    assert not _tick(hold, 1010, 1050)
    assert _tick(hold, 1060, 1060)


def test_comm_loss_held_after_clock_jump():
    """筆電睡眠：兩次檢查之間隔了很久，醒來後先暫停觸發。"""
    hold = CommLossHold(hold_s=60, gap_s=30, now=0)
    assert _tick(hold, 10, 100)
    assert not hold.may_raise(3700, platform_outage=False)  # 睡了一小時
    assert not _tick(hold, 3710, 3750)
    assert _tick(hold, 3760, 3760)


def test_comm_loss_held_after_platform_outage_ends():
    hold = CommLossHold(hold_s=60, gap_s=30, now=0)
    assert _tick(hold, 10, 100)
    assert not _tick(hold, 110, 200, outage=True)
    assert not _tick(hold, 210, 260)  # 沒上報的已降到一半以下，仍在暫停期
    assert _tick(hold, 270, 270)
