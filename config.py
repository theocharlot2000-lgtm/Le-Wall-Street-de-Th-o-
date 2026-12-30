import html
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

GMAIL_USER = os.environ["GMAIL_USER"]
BREVO_API_KEY = os.environ["BREVO_API_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
# Attente maximale d'une réponse de Gemini, en millisecondes. Sans limite, un appel bloqué retarde tout l'e-mail.
GEMINI_TIMEOUT_MS = 120_000
PORTFOLIO_RAW = os.environ.get("PORTFOLIO_JSON", "").strip()
# "false" quand la mise à jour est lancée par le bouton « Enregistrer » de la liste : terminal seul, sans e-mail.
SEND_EMAILS = os.environ.get("ENVOYER_EMAIL", "").strip().lower() != "false"

GH_REPO = os.environ.get("GITHUB_REPOSITORY", "")
if "/" in GH_REPO:
    _owner, _repo = GH_REPO.split("/", 1)
    TERMINAL_URL = f"https://{_owner}.github.io/{_repo}/"
else:
    TERMINAL_URL = ""

MACRO_BENCHMARKS = [
    {"label": "VIX", "yf": "^VIX", "unit": "", "decimals": 2, "invert_color": True},
    {"label": "US 10Y", "yf": "^TNX", "unit": "%", "decimals": 2, "invert_color": True},
    {"label": "EUR/USD", "yf": "EURUSD=X", "unit": "", "decimals": 4, "invert_color": False},
    {"label": "Or", "yf": "GC=F", "unit": " $", "decimals": 0, "invert_color": False},
    {"label": "Brent", "yf": "BZ=F", "unit": " $", "decimals": 2, "invert_color": False},
    {"label": "SOX Semi", "yf": "^SOX", "unit": "", "decimals": 0, "invert_color": False},
]

CURRENCY_SYMBOLS = {
    "EUR": " €",
    "USD": " $",
    "GBP": " £",
    "CHF": " CHF",
    "HKD": " HKD",
    "KRW": " KRW",
    "JPY": " ¥",
}

RADAR_LOCALES = {
    "en": ("hl=en-US&gl=US&ceid=US:en", "says OR warns OR post OR X OR market OR stocks OR economy OR Fed OR tariff OR AI"),
    "fr": ("hl=fr&gl=FR&ceid=FR:fr", "déclare OR annonce OR bourse OR marchés OR économie OR taux OR entreprise"),
}


def load_radar(path: str = "radar.json") -> dict[str, list[tuple[str, str]]]:
    """Personnes suivies par le Radar Influence (modifiables depuis le terminal) -> recherches Google News.

    « topics » est facultatif : sans lui, des mots généraux sur l'économie et la Bourse sont utilisés.
    """
    voices = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            people = json.load(f)
        for person in people:
            name = re.sub(r'["()\s]+', " ", str(person.get("name") or "")).strip()
            if not name:
                continue
            langs = [person["lang"]] if person.get("lang") in RADAR_LOCALES else list(RADAR_LOCALES)
            voices[name] = [
                (f'"{name}" ({person.get("topics") or RADAR_LOCALES[lang][1]})', RADAR_LOCALES[lang][0]) for lang in langs
            ]
    except (OSError, ValueError, AttributeError, TypeError) as e:
        print(f"Liste du Radar Influence illisible ({type(e).__name__}).")
    return voices


RADAR_VOICES = load_radar()


def load_watchlist(path: str = "watchlist.json") -> dict[str, dict]:
    with open(path, "r", encoding="utf-8") as f:
        items = json.load(f)
    return {item["name"]: item for item in items}


WATCHLIST = load_watchlist()
# "email": false dans watchlist.json : la valeur est sur le terminal, mais ni dans l'e-mail du matin ni dans le bilan.
EMAIL_WATCHLIST = {name: cfg for name, cfg in WATCHLIST.items() if cfg.get("email") is not False}


def get_paris_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Paris"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=1)))


def safe_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except Exception:
        return None


def close_on_or_before(points: list[tuple[date, float]], day: date) -> float | None:
    """Dernière clôture connue à cette date (points triés du plus ancien au plus récent)."""
    price = None
    for d, p in points:
        if d > day:
            break
        price = p
    return price


def format_price(val: float, decimals: int = 2) -> str:
    return f"{val:,.{decimals}f}".replace(",", " ").replace(".", ",")


def clean_snippet(raw_html: str, max_len: int = 240) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]
