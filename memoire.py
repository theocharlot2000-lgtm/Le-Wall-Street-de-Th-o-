"""Mémoire du terminal : une photo de chaque matin, pour voir ce qui a changé et relire les jours passés.

Une photo ne contient que ce qui est déjà public sur le terminal : jamais rien du portefeuille.
"""
import html
import json
import os
import re
import shutil
from datetime import date

HISTORY_DIR = "historique"
MAX_DAYS = 400
RSI_HIGH, RSI_LOW = 70, 30
BIG_MOVE_PCT = 5.0

ACTIONS = {"acheter": "Acheter", "attendre": "Attendre", "vendre": "Vendre"}
SIGNAL_ICONS = {"Acheter": "buy", "Attendre": "hold", "Vendre": "sell"}  # logos dessinés dans template.html
WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


# --- Photo du jour ------------------------------------------------------------------

def _round(val, digits: int = 2):
    return round(val, digits) if isinstance(val, (int, float)) else None


def build_snapshot(items: list[dict], market_data: dict, regime: dict, overview: str, macro: list[dict],
                   iso_date: str, updated_str: str) -> dict:
    rows = []
    for item in items:
        stock = market_data.get(item["company"]) or {}
        action = str(item.get("action", "")).lower().strip()
        rows.append({
            "name": item["company"],
            # pas d'analyse ce jour-là : on ne fait pas passer le « attendre » de secours pour un vrai signal
            "action": action if action in ACTIONS and not item.get("ai_failed") else None,
            "reason": str(item.get("action_reason") or "").strip(),
            "why": str(item.get("change_reason") or "").strip(),  # pourquoi le signal a changé
            "points": [str(p.get("text") or "").strip() for p in item.get("points") or [] if p.get("text")],
            "price": _round(stock.get("last_price")),
            "cur": stock.get("currency", ""),
            "day": _round(stock.get("day_pct")),
            "rsi": stock.get("rsi14"),
            "vs50": stock.get("vs_mm50"),
            "vs200": stock.get("vs_mm200"),
            "cross": stock.get("ma_signal") if stock.get("ma_signal") in ("Golden Cross", "Death Cross") else None,
            "stale": bool(stock.get("stale")),
        })
    return {
        "date": iso_date,
        "updated": updated_str,
        "regime": {"score": regime["score"], "label": regime["label"]} if regime else None,
        "overview": overview or "",
        "macro": [{k: str(m.get(k) or "") for k in ("category", "title", "impact")} for m in macro or []],
        "items": rows,
    }


def _path(iso_date: str, folder: str) -> str:
    return os.path.join(folder, f"{iso_date}.json")


def list_days(folder: str = HISTORY_DIR) -> list[str]:
    """Jours enregistrés, du plus ancien au plus récent."""
    days = []
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        try:
            days.append(date.fromisoformat(name.removesuffix(".json")).isoformat())
        except ValueError:
            continue
    return sorted(days)


def save_snapshot(snap: dict, replace: bool, folder: str = HISTORY_DIR) -> None:
    """La photo du jour est celle du matin : une simple mise à jour de la page ne la remplace pas."""
    path = _path(snap["date"], folder)
    if os.path.exists(path) and not replace:
        return
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, separators=(",", ":"))
    for old in list_days(folder)[:-MAX_DAYS]:
        os.remove(_path(old, folder))


def load_previous(iso_date: str, folder: str = HISTORY_DIR, same_day: bool = False) -> dict | None:
    """Dernière photo d'un jour précédent (ou du jour même, avec same_day)."""
    for day in reversed([d for d in list_days(folder) if d < iso_date or (same_day and d == iso_date)]):
        try:
            with open(_path(day, folder), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            print(f"Historique du {day} illisible ({type(e).__name__}).")
    return None


def last_signals(iso_date: str, folder: str = HISTORY_DIR) -> dict[str, dict]:
    """Dernier signal connu de chaque valeur, que l'IA doit garder sauf raison nouvelle."""
    snap = load_previous(iso_date, folder, same_day=True)
    return {
        row["name"].strip().lower(): {
            "date": snap["date"], "action": row["action"], "reason": row["reason"],
            "why": row.get("why", "") if snap["date"] == iso_date else "",
        }
        for row in snap["items"] if row["action"]
    } if snap else {}


def publish(site_dir: str = "site", folder: str = HISTORY_DIR) -> None:
    """Copie l'historique à côté de la page, qui ne charge un jour que si on le demande."""
    target = os.path.join(site_dir, HISTORY_DIR)
    os.makedirs(target, exist_ok=True)
    days = list_days(folder)
    for day in days:
        shutil.copyfile(_path(day, folder), _path(day, target))
    with open(os.path.join(target, "index.json"), "w", encoding="utf-8") as f:
        json.dump(days, f)


# --- Ce qui a changé ----------------------------------------------------------------

def _de(word: str) -> str:
    return f"d'{word}" if word[0].lower() in "aeiouéèêœ" else f"de {word}"


def _crossed(before, now, label: str) -> str:
    if before is None or now is None or (before >= 0) == (now >= 0):
        return ""
    return f"passe au-dessus de sa {label}" if now >= 0 else f"passe sous sa {label}"


def _company_changes(old: dict, new: dict) -> tuple[int, list[str]]:
    """Importance (0 = le plus important) et phrases pour une valeur."""
    found = []
    if old.get("action") and new.get("action") and old["action"] != new["action"]:
        why = f" ({new['why'].rstrip('.')})" if new.get("why") else ""
        found.append((0, f"le signal passe de {ACTIONS[old['action']]} à {ACTIONS[new['action']]}{why}"))
    if new.get("stale") or new.get("price") is None or old.get("price") is None:
        pass  # cours pas à jour : aucune comparaison de chiffres
    elif new["price"] != old["price"]:
        if abs(new.get("day") or 0) >= BIG_MOVE_PCT:
            move = f"{new['day']:+.1f}".replace(".", ",")
            found.append((1, f"{move} % à la dernière séance"))
        if new.get("cross") and new["cross"] != old.get("cross"):
            found.append((1, f"nouveau {new['cross']}"))
        for key, label, rank in (("vs200", "MM200", 2), ("vs50", "MM50", 3)):
            text = _crossed(old.get(key), new.get(key), label)
            if text:
                found.append((rank, text))
        before, now = old.get("rsi"), new.get("rsi")
        if before is not None and now is not None:
            if before <= RSI_HIGH < now:
                found.append((3, f"entre en surachat (RSI {now:.0f})"))
            elif before >= RSI_LOW > now:
                found.append((3, f"entre en survente (RSI {now:.0f})"))
    return min((r for r, _ in found), default=9), [t for _, t in found]


def compare(old: dict, new: dict) -> list[dict]:
    """Changements entre deux photos, du plus important au moins important."""
    changes = []
    a, b = old.get("regime"), new.get("regime")
    if a and b and a["label"] != b["label"]:
        changes.append((0, {"name": "Régime de marché", "text": f"passe {_de(a['label'])} à {b['label']} ({a['score']} → {b['score']} sur 100)"}))
    before = {row["name"].strip().lower(): row for row in old["items"]}
    now = {row["name"].strip().lower() for row in new["items"]}
    for row in new["items"]:
        prev = before.get(row["name"].strip().lower())
        if prev is None:
            changes.append((4, {"name": row["name"], "text": "ajoutée à ta liste"}))
            continue
        rank, texts = _company_changes(prev, row)
        if texts:
            changes.append((rank, {"name": row["name"], "text": ", ".join(texts)}))
    for key, row in before.items():
        if key not in now:
            changes.append((5, {"name": row["name"], "text": "retirée de ta liste"}))
    changes.sort(key=lambda c: c[0])
    return [c for _, c in changes]


def _since(old_iso: str, today_iso: str) -> str:
    old, today = date.fromisoformat(old_iso), date.fromisoformat(today_iso)
    if (today - old).days == 1:
        return "hier"
    return f"{WEEKDAYS[old.weekday()]} {old.strftime('%d/%m')}"


def _with_icons(text: str) -> str:
    """Ajoute le logo du signal devant « Acheter », « Attendre » et « Vendre » dans « le signal passe de X à Y »."""
    def pill(word: str) -> str:
        kind = SIGNAL_ICONS[word]
        return f'<span class="sig-{kind}"><svg class="ico sig" aria-hidden="true"><use href="#ico-{kind}" /></svg>{word}</span>'
    words = "|".join(SIGNAL_ICONS)
    return re.sub(rf"^le signal passe de ({words}) à ({words})", lambda m: f"le signal passe de {pill(m[1])} à {pill(m[2])}", text)


def changes_html(old: dict | None, new: dict) -> str:
    if not old:
        return ""
    changes = compare(old, new)
    since = _since(old["date"], new["date"])
    title = f'<svg class="ico" aria-hidden="true"><use href="#ico-change" /></svg>Ce qui a changé depuis {since}'
    if not changes:
        return f'<section class="chg-box chg-line">{title} : <span>rien de notable</span></section>'
    rows = "".join(f'<li><b>{html.escape(c["name"])}</b> : {_with_icons(html.escape(c["text"]))}</li>' for c in changes)
    return f'<details class="chg-box"><summary class="chg-line">{title} <span>({len(changes)})</span></summary><ul class="chg-list">{rows}</ul></details>'
