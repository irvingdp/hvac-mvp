"""原始上報 → 標準點位的值。只做解析與「拒收」判定；suspect 判定在 quality.py。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .config import SiteConfig
from .points import POINTS, UNIT_LABEL, ConversionError, to_canonical

FUTURE_TOLERANCE = timedelta(seconds=60)


@dataclass(frozen=True)
class Value:
    point: str
    value: float
    source_field: str
    source_raw: str  # 例如 "CHWST = 7.1 °C"


@dataclass(frozen=True)
class Rejection:
    reason: str
    point: str | None = None
    detail: str = ""


@dataclass
class ParseResult:
    mac: str | None = None
    ts: datetime | None = None
    values: list[Value] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)

    @property
    def payload_rejected(self) -> bool:
        """整份上報被拒收（沒有可信的設備或時間）。"""
        return any(r.point is None for r in self.rejections)


def _parse_ts(raw: object) -> datetime:
    if not isinstance(raw, str):
        raise ValueError("ts 不是字串")
    ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError("ts 沒有時區")
    try:
        return ts.astimezone(timezone.utc)
    except OverflowError as e:  # 例如 0001-01-01T00:00:00+14:00，換成 UTC 就超出範圍
        raise ValueError("ts 超出範圍") from e


def parse(site: SiteConfig, raw: bytes | str, now: datetime) -> ParseResult:
    result = ParseResult()
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            raise ValueError
    except (ValueError, RecursionError):  # RecursionError：巢狀過深
        result.rejections.append(Rejection("bad_json"))
        return result

    mac = doc.get(site.device_id_field)
    if not isinstance(mac, str) or not mac:
        result.rejections.append(Rejection("missing_device_id", detail=site.device_id_field))
        return result
    if mac not in site.macs:
        result.rejections.append(Rejection("unknown_device", detail=mac))
        return result
    result.mac = mac

    try:
        ts = _parse_ts(doc.get("ts"))
    except ValueError:
        result.rejections.append(Rejection("bad_timestamp", detail=str(doc.get("ts"))))
        return result
    if ts > now + FUTURE_TOLERANCE:
        result.rejections.append(Rejection("future_timestamp", detail=ts.isoformat()))
        return result
    result.ts = ts

    values = doc.get("values")
    if not isinstance(values, dict):
        values = {}
    for point, mapping in site.points.items():
        raw_value = values.get(mapping.source)
        if raw_value is None:
            result.rejections.append(Rejection("missing_value", point, mapping.source))
            continue
        try:
            v = to_canonical(raw_value, mapping.unit)
        except ConversionError as e:
            result.rejections.append(Rejection("bad_value", point, str(e)))
            continue
        spec = POINTS[point]
        source_raw = f"{mapping.source} = {json.dumps(raw_value)} {UNIT_LABEL[mapping.unit]}".strip()
        if not spec.physical_min <= v <= spec.physical_max:
            result.rejections.append(Rejection("out_of_range", point, source_raw))
            continue
        result.values.append(Value(point, v, mapping.source, source_raw))
    return result
