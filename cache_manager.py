import json
import math
import os
from datetime import date, datetime


CACHE_PATH = "last_good_cache.json"


def _sanitize(obj):
    if isinstance(obj, dict):
        return {str(k): _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    return obj


def load_cache(path: str = CACHE_PATH) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"Cache illisible ({e}), démarrage à neuf.")
        return {}


def save_cache(
    thermometer: list[dict],
    market_data: dict,
    radar_x: list[dict],
    updated_str: str,
    path: str = CACHE_PATH,
) -> None:
    payload = _sanitize({
        "updated_str": updated_str,
        "thermometer": thermometer,
        "market_data": market_data,
        "radar_x": radar_x,
    })
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _has_valid_market_entry(entry: dict) -> bool:
    if not isinstance(entry, dict) or not entry:
        return False
    for k in ("price", "last_price", "current_price", "close", "last"):
        v = entry.get(k)
        if isinstance(v, (int, float)) and not math.isnan(v) and v > 0:
            return True
    nums = [v for v in entry.values() if isinstance(v, (int, float)) and not math.isnan(v)]
    return len(nums) >= 2


def merge_market_data(current: dict, cache: dict) -> tuple[dict, int]:
    cached_md = cache.get("market_data", {})
    if not isinstance(cached_md, dict):
        return current, 0

    merged = {}
    recovered = 0
    for company, entry in current.items():
        if _has_valid_market_entry(entry):
            merged[company] = entry
        elif company in cached_md and _has_valid_market_entry(cached_md[company]):
            fallback = dict(cached_md[company])
            fallback["_from_cache"] = True
            merged[company] = fallback
            recovered += 1
        else:
            merged[company] = entry
    return merged, recovered


def _thermo_valid(item: dict) -> bool:
    for k in ("value", "price", "val", "display"):
        v = item.get(k)
        if v not in (None, "", "—", "-", "N/A"):
            return True
    return False


def merge_thermometer(current: list[dict], cache: dict) -> tuple[list[dict], int]:
    cached_list = cache.get("thermometer", [])
    if not isinstance(cached_list, list):
        return current, 0

    cached_map = {
        str(x.get("label") or x.get("name") or x.get("symbol") or ""): x
        for x in cached_list
        if isinstance(x, dict)
    }
    merged = []
    recovered = 0
    for item in current:
        key = str(item.get("label") or item.get("name") or item.get("symbol") or "")
        if _thermo_valid(item):
            merged.append(item)
        elif key in cached_map and _thermo_valid(cached_map[key]):
            fallback = dict(cached_map[key])
            fallback["_from_cache"] = True
            merged.append(fallback)
            recovered += 1
        else:
            merged.append(item)
    return merged, recovered


def merge_radar_x(current: list[dict], cache: dict) -> list[dict]:
    if current:
        return current
    cached_radar = cache.get("radar_x", [])
    return cached_radar if isinstance(cached_radar, list) else []
