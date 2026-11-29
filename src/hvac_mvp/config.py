"""案場設定：所有案場差異都在這裡，以資料表達（見 ADR 0004）。"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

Unit = Literal["degC", "degF", "degC_x10", "kW", "W", "bool", "int01", "onoff"]


class PointMapping(BaseModel):
    source: str
    unit: Unit = "bool"


class AlarmThreshold(BaseModel):
    point: str
    high: float | None = None
    low: float | None = None
    deadband: float = 0.0
    only_when_running: bool = True
    startup_grace_minutes: float = 10


class Device(BaseModel):
    mac: str


class SiteConfig(BaseModel):
    site: str
    name: str
    template: str
    device_id_field: str
    comm_loss_seconds: int = 60
    devices: list[Device]
    points: dict[str, PointMapping]
    alarm_thresholds: list[AlarmThreshold] = Field(default_factory=list)

    @model_validator(mode="after")
    def _thresholds_reference_known_points(self) -> SiteConfig:
        for t in self.alarm_thresholds:
            if t.point not in self.points:
                raise ValueError(f"{self.site}: alarm threshold 指向未對應的點位 {t.point}")
        return self

    @property
    def macs(self) -> set[str]:
        return {d.mac for d in self.devices}


def sites_dir() -> Path:
    return Path(os.environ.get("SITES_DIR", Path(__file__).resolve().parents[2] / "sites"))


def load_sites(directory: Path | None = None) -> dict[str, SiteConfig]:
    directory = directory or sites_dir()
    sites: dict[str, SiteConfig] = {}
    for path in sorted(directory.glob("*.yaml")):
        cfg = SiteConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        if cfg.site != path.stem:
            raise ValueError(f"{path.name}: site 欄位 {cfg.site} 必須與檔名相同")
        sites[cfg.site] = cfg
    if not sites:
        raise RuntimeError(f"{directory} 沒有任何案場設定")
    return sites


@lru_cache
def all_sites() -> dict[str, SiteConfig]:
    return load_sites()


def site_yaml(site: str) -> str:
    return (sites_dir() / f"{site}.yaml").read_text(encoding="utf-8")
