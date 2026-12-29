import json
import math
import os
from datetime import date, datetime


CACHE_PATH = "last_good_cache.json"
MAX_PRICE_AGE_DAYS = 4  # un week-end + un jour férié ; au-delà, le cours est signalé comme ancien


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
    zonebourse: dict | None = None,
) -> None:
    payload = _sanitize({
        "updated_str": updated_str,
        "thermometer": thermometer,
        "market_data": market_data,
        "radar_x": radar_x,
        "zonebourse": zonebourse or {},
    })
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _has_valid_market_entry(entry: dict) -> bool:
    if not isinstance(entry, dict) or not entry:
        return False
    val = entry.get("last_price")
    return isinstance(val, (int, float)) and not math.isnan(val) and val > 0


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
    return bool(isinstance(item, dict) and item.get("value_str") not in (None, "", "—", "-"))


def merge_thermometer(current: list[dict], cache: dict) -> tuple[list[dict], int]:
    cached_list = cache.get("thermometer", [])
    if not isinstance(cached_list, list):
        return current, 0

    cur_map = {str(x.get("label", "")): x for x in current if _thermo_valid(x)}
    merged = list(cur_map.values())
    recovered = 0

    for old in cached_list:
        lbl = str(old.get("label", ""))
        if lbl and lbl not in cur_map and _thermo_valid(old):
            fallback = dict(old)
            fallback["_from_cache"] = True
            merged.append(fallback)
            recovered += 1
    return merged, recovered


def merge_radar_x(current: list[dict], cache: dict) -> list[dict]:
    if current:
        return current
    cached_radar = cache.get("radar_x", [])
    return cached_radar if isinstance(cached_radar, list) else []


def _iso_date(raw) -> date | None:
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def last_price_date(entry: dict) -> date | None:
    """Date de la dernière séance connue pour une valeur."""
    try:
        return _iso_date(entry["series_1y"][-1]["d"])
    except (KeyError, IndexError, TypeError):
        return None


def flag_stale_prices(market_data: dict, thermometer: list[dict], today: date) -> list[str]:
    """Date les cours qui n'ont pas pu être actualisés : entry["stale"] = "21/12" (ou "ancien").

    Un cours est ancien s'il sort du cache de secours (Yahoo n'a pas répondu) ou si la dernière séance
    renvoyée par Yahoo a plus de MAX_PRICE_AGE_DAYS jours (valeur suspendue, ticker en panne).
    Renvoie les noms des valeurs concernées.
    """
    def flag(entry: dict, day: date | None) -> bool:
        too_old = day is not None and (today - day).days > MAX_PRICE_AGE_DAYS
        if entry.get("_from_cache") or too_old:
            entry["stale"] = day.strftime("%d/%m") if day else "ancien"
            return True
        entry.pop("stale", None)
        return False

    names = [
        name for name, entry in market_data.items()
        if isinstance(entry, dict) and entry and flag(entry, last_price_date(entry))
    ]
    for item in thermometer:
        flag(item, _iso_date(item.get("date")))
    return names


def stale_text(entry: dict | None) -> str:
    """« Cours du 21/12 » si le cours n'est pas à jour, sinon une chaîne vide."""
    day = entry.get("stale") if isinstance(entry, dict) else None
    if not day:
        return ""
    return "Cours ancien" if day == "ancien" else f"Cours du {day}"
