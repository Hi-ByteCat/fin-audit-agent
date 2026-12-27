"""读取费用标准（corpus/standards.yaml）。"""
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@lru_cache
def load_standards(path: str | None = None) -> dict:
    p = Path(path) if path else ROOT / "corpus" / "standards.yaml"
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    data["grades"] = {int(k): v for k, v in data["grades"].items()}
    data["hotel_limit"] = {
        int(g): {int(t): int(v) for t, v in row.items()} for g, row in data["hotel_limit"].items()
    }
    for key in ("train_seats", "flight_cabins", "telecom_monthly_limit"):
        data[key] = {int(g): v for g, v in data[key].items()}
    data["city_tier"] = {c: int(t) for t, cities in data["city_tiers"].items() for c in cities}
    return data
