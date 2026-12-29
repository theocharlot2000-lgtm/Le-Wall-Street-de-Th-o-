"""Onglet « Zonebourse » : leurs titres récents, trouvés par Google Actualités.

On n'affiche que le titre, l'heure et un lien vers l'article : le contenu reste chez Zonebourse.
"""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import feedparser

from config import WATCHLIST

LOCALE = "hl=fr&gl=FR&ceid=FR:fr"
MAX_MINE, MAX_KEY, MAX_LATEST = 12, 8, 15
NAMES_PER_QUERY = 8  # Google raccourcit les recherches trop longues

# Mots trop courants pour reconnaître une entreprise : « Micron Technology » s'écrit souvent « Micron »
GENERIC = {"technology", "technologies", "electronics", "electric", "labs", "group", "groupe", "inc", "corp", "corporation", "holding", "holdings", "sa", "se", "plc"}

# Les rendez-vous et sujets qui touchent tout le marché
KEY_TOPICS = re.compile(
    r"avis d'analystes|point march|séance|ouverture|clôture|mi-séance|à suivre|agenda|revue de presse|"
    r"cac 40|wall street|nasdaq|s&p 500|dow jones|stoxx|\bfed\b|\bbce\b|banque centrale|inflation|taux d|"
    r"pétrole|\bor\b.*(once|record)|dollar|droits de douane|emploi américain|\bpib\b",
    re.IGNORECASE,
)


def _short_name(name: str) -> str:
    words = name.split()
    while len(words) > 1 and words[-1].lower().strip(".,") in GENERIC:
        words.pop()
    return " ".join(words)


def _companies() -> dict[str, re.Pattern]:
    return {
        name: re.compile(rf"(?<!\w){re.escape(_short_name(name))}(?!\w)", re.IGNORECASE)
        for name, cfg in WATCHLIST.items()
        if not str(cfg.get("yf") or "").startswith("^")
    }


def _search(query: str, hours: int) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    days = max(1, -(-hours // 24))
    feed = feedparser.parse(f"https://news.google.com/rss/search?q={quote(f'site:zonebourse.com {query} when:{days}d'.replace('  ', ' '))}&{LOCALE}")
    found = []
    for entry in feed.entries:
        published = getattr(entry, "published_parsed", None)
        link = str(getattr(entry, "link", ""))
        title = re.sub(r"\s+[-–|]\s+(zonebourse|marketscreener)[\w. ]*$", "", str(getattr(entry, "title", "")), flags=re.IGNORECASE).strip()
        if not published or not title or not link.startswith("https://"):
            continue
        when = datetime(*published[:6], tzinfo=timezone.utc)
        if when >= cutoff:
            found.append({"title": title, "link": link, "when": when.isoformat()})
    return found


def _newest(articles: list[dict], seen: set[str], limit: int) -> list[dict]:
    kept = []
    for art in sorted(articles, key=lambda a: a["when"], reverse=True):
        key = re.sub(r"\W+", " ", art["title"].lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        kept.append(art)
        if len(kept) == limit:
            break
    return kept


def fetch_zonebourse() -> dict[str, list[dict]]:
    """Titres rangés : tes entreprises (3 jours), l'essentiel des marchés (24 h), puis les derniers titres."""
    patterns = _companies()
    general = _search("", 24)
    names = [_short_name(n) for n in patterns]
    targeted = []
    for i in range(0, len(names), NAMES_PER_QUERY):
        targeted += _search("(" + " OR ".join(f'"{n}"' for n in names[i:i + NAMES_PER_QUERY]) + ")", 72)

    mine = []
    for art in targeted + general:
        who = [name for name, pattern in patterns.items() if pattern.search(art["title"])]
        if who:
            mine.append({**art, "who": who[:3]})
    seen: set[str] = set()
    result = {
        "mine": _newest(mine, seen, MAX_MINE),
        "key": _newest([a for a in general if KEY_TOPICS.search(a["title"])], seen, MAX_KEY),
        "latest": _newest(general, seen, MAX_LATEST),
    }
    print(f"Zonebourse : {len(general)} titres sur 24 h, {len(targeted)} sur tes entreprises -> " + ", ".join(f"{k} {len(v)}" for k, v in result.items()) + ".")
    return result


def fetch_or_cached(cache: dict) -> dict[str, list[dict]]:
    """Un souci avec Zonebourse ne doit jamais bloquer la mise à jour : on garde les titres d'avant."""
    try:
        news = fetch_zonebourse()
        if any(news.values()):
            return news
    except Exception as e:
        print(f"Zonebourse indisponible ({type(e).__name__} : {e}).")
    old = cache.get("zonebourse")
    return old if isinstance(old, dict) else {"mine": [], "key": [], "latest": []}
