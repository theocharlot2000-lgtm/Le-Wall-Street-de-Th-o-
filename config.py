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

RADAR_VOICES = [
    {
        "who": "Elon Musk",
        "q": '("Elon Musk") (X OR tweet OR post OR Tesla OR SpaceX OR xAI OR Trump OR tariff OR economy OR China OR market)',
        "locale": "hl=en-US&gl=US&ceid=US:en",
    },
    {
        "who": "Donald Trump",
        "q": '("Donald Trump" OR Trump) ("Truth Social" OR X OR post OR tariff OR Fed OR China OR Europe OR NATO OR oil OR market)',
        "locale": "hl=en-US&gl=US&ceid=US:en",
    },
    {
        "who": "Tech & IA (Huang / Altman / Zuckerberg)",
        "q": '("Jensen Huang" OR "Sam Altman" OR "Mark Zuckerberg") (AI OR chip OR semiconductor OR NVIDIA OR OpenAI OR X OR warns OR says)',
        "locale": "hl=en-US&gl=US&ceid=US:en",
    },
    {
        "who": "Banques centrales & Europe",
        "q": '("Christine Lagarde" OR "Jerome Powell" OR "Emmanuel Macron") (taux OR inflation OR économie OR défense OR "droits de douane" OR déclaration)',
        "locale": "hl=fr&gl=FR&ceid=FR:fr",
    },
]


def load_watchlist(path: str = "watchlist.json") -> dict[str, dict]:
    with open(path, "r", encoding="utf-8") as f:
        items = json.load(f)
    return {item["name"]: item for item in items}


WATCHLIST = load_watchlist()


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
