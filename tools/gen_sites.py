"""產生 sites/*.yaml（50 個案場）。產生後的 YAML 會 commit 進 repo，之後可手動修改。

    uv run python tools/gen_sites.py
"""

from __future__ import annotations

import random
from pathlib import Path

import yaml

TEMPLATES = {
    "hotel": {
        "label": "飯店",
        "device_id_field": "DEVICE_ID",
        "points": {
            "chw_supply_temp": {"source": "CHWST", "unit": "degC"},
            "power_kw": {"source": "KW", "unit": "kW"},
            "run_status": {"source": "RUN", "unit": "bool"},
        },
        "th": (10.0, 4.0, 0.5),
    },
    "fab": {
        "label": "晶圓廠",
        "device_id_field": "MAC",
        "points": {
            "chw_supply_temp": {"source": "SupplyTemp", "unit": "degF"},
            "power_kw": {"source": "Power", "unit": "W"},
            "run_status": {"source": "Running", "unit": "bool"},
        },
        "th": (9.0, 5.0, 0.3),
    },
    "mall": {
        "label": "購物中心",
        "device_id_field": "gw_mac",
        "points": {
            "chw_supply_temp": {"source": "T_CHW_OUT", "unit": "degC_x10"},
            "power_kw": {"source": "P_TOTAL", "unit": "kW"},
            "run_status": {"source": "ST", "unit": "int01"},
        },
        "th": (11.0, 4.0, 0.5),
    },
    "office": {
        "label": "辦公大樓",
        "device_id_field": "devId",
        "points": {
            "chw_supply_temp": {"source": "chwSupplyF", "unit": "degF"},
            "power_kw": {"source": "powerW", "unit": "W"},
            "run_status": {"source": "status", "unit": "onoff"},
        },
        "th": (10.5, 4.5, 0.4),
    },
}

CITIES = [
    ("taipei", "台北"), ("hsinchu", "新竹"), ("taichung", "台中"), ("kaohsiung", "高雄"),
    ("tainan", "台南"), ("taoyuan", "桃園"), ("newtaipei", "新北"), ("keelung", "基隆"),
    ("yilan", "宜蘭"), ("chiayi", "嘉義"), ("changhua", "彰化"), ("miaoli", "苗栗"),
    ("pingtung", "屏東"), ("hualien", "花蓮"),
]


def main() -> None:
    rng = random.Random(42)
    out = Path(__file__).resolve().parents[1] / "sites"
    out.mkdir(exist_ok=True)
    for old in out.glob("*.yaml"):
        old.unlink()

    plan: list[tuple[str, str, str]] = [("taipei-hotel", "台北飯店", "hotel"), ("hsinchu-fab", "新竹晶圓廠", "fab")]
    used = {p[0] for p in plan}
    kinds = list(TEMPLATES)
    i = 0
    while len(plan) < 50:
        city, city_zh = CITIES[i % len(CITIES)]
        kind = kinds[(i // len(CITIES) + i) % len(kinds)]
        i += 1
        n = 1
        while f"{city}-{kind}{'' if n == 1 else n}" in used:
            n += 1
        slug = f"{city}-{kind}{'' if n == 1 else n}"
        used.add(slug)
        plan.append((slug, f"{city_zh}{TEMPLATES[kind]['label']}{'' if n == 1 else n}", kind))

    mac_seq = 0x0012CF300000
    for idx, (slug, name, kind) in enumerate(plan):
        t = TEMPLATES[kind]
        if slug == "taipei-hotel":
            macs = ["0012CF111111", "0012CF111112", "0012CF111113"]
        elif slug == "hsinchu-fab":
            macs = ["0012CF222222", "0012CF222223", "0012CF222224", "0012CF222225"]
        else:
            macs = []
            for _ in range(rng.randint(2, 5)):
                mac_seq += 1
                macs.append(f"{mac_seq:012X}")
        high, low, deadband = t["th"]
        doc = {
            "site": slug,
            "name": name,
            "template": kind,
            "device_id_field": t["device_id_field"],
            "comm_loss_seconds": 60,
            "devices": [{"mac": m} for m in macs],
            "points": t["points"],
            "alarm_thresholds": [
                {
                    "point": "chw_supply_temp",
                    "high": high,
                    "low": low,
                    "deadband": deadband,
                    "only_when_running": True,
                    "startup_grace_minutes": 10,
                }
            ],
        }
        header = f"# {name}（{t['label']}模板）· topic sites/{slug}/readings\n"
        (out / f"{slug}.yaml").write_text(
            header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
    print(f"wrote {len(plan)} sites to {out}")


if __name__ == "__main__":
    main()
