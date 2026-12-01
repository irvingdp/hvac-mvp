"""標準點位目錄與單位換算。這是程式的一部分（所有案場共用），不是案場設定。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PointSpec:
    name: str
    label: str
    unit: str  # 標準單位
    physical_min: float
    physical_max: float
    max_rate_per_min: float | None  # 超過視為跳點
    stuck_check: bool  # 是否檢查卡死


POINTS: dict[str, PointSpec] = {
    "chw_supply_temp": PointSpec("chw_supply_temp", "冰水出水溫度", "°C", 0.0, 30.0, 6.0, True),
    "power_kw": PointSpec("power_kw", "耗電", "kW", 0.0, 5000.0, 600.0, True),
    "run_status": PointSpec("run_status", "運轉狀態", "", 0.0, 1.0, None, False),
}


class ConversionError(ValueError):
    pass


def to_canonical(raw: object, unit: str) -> float:
    """把原始值依案場設定的單位換算成標準單位。"""
    if unit in ("bool", "int01", "onoff"):
        if unit == "bool" and isinstance(raw, bool):
            return 1.0 if raw else 0.0
        if unit == "int01" and raw in (0, 1) and not isinstance(raw, bool):
            return float(raw)
        if unit == "onoff" and raw in ("ON", "OFF"):
            return 1.0 if raw == "ON" else 0.0
        raise ConversionError(f"{raw!r} 不是合法的 {unit}")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ConversionError(f"{raw!r} 不是數值")
    try:
        x = float(raw)
    except OverflowError as e:
        raise ConversionError("數值過大") from e
    match unit:
        case "degC" | "kW":
            return x
        case "degF":
            return (x - 32.0) * 5.0 / 9.0
        case "degC_x10":
            return x / 10.0
        case "W":
            return x / 1000.0
    raise ConversionError(f"未知單位 {unit}")


def from_canonical(value: float, unit: str) -> object:
    """反向換算，供 simulator 依案場設定產生原始上報。"""
    match unit:
        case "bool":
            return value >= 0.5
        case "int01":
            return 1 if value >= 0.5 else 0
        case "onoff":
            return "ON" if value >= 0.5 else "OFF"
        case "degC" | "kW":
            return round(value, 2)
        case "degF":
            return round(value * 9.0 / 5.0 + 32.0, 2)
        case "degC_x10":
            return int(round(value * 10))
        case "W":
            return int(round(value * 1000))
    raise ConversionError(f"未知單位 {unit}")


UNIT_LABEL = {
    "degC": "°C",
    "degF": "°F",
    "degC_x10": "0.1°C",
    "kW": "kW",
    "W": "W",
    "bool": "",
    "int01": "",
    "onoff": "",
}
