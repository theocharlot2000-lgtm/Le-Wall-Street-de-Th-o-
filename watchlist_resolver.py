"""Complète les valeurs ajoutées par leur nom seul : symbole Yahoo, symbole TradingView et secteur.

Le résultat est écrit dans watchlist.json : la recherche n'a lieu qu'une fois par valeur.
"""

import json
import re
import urllib.request
from urllib.parse import quote as url_quote

from google import genai
from google.genai import types

from config import GEMINI_API_KEY, GEMINI_TIMEOUT_MS

CRYPTO_PRESETS = {
    "bitcoin": ("BTC-USD", "BINANCE:BTCUSDT"),
    "btc": ("BTC-USD", "BINANCE:BTCUSDT"),
    "ethereum": ("ETH-USD", "BINANCE:ETHUSDT"),
    "eth": ("ETH-USD", "BINANCE:ETHUSDT"),
    "solana": ("SOL-USD", "BINANCE:SOLUSDT"),
    "sol": ("SOL-USD", "BINANCE:SOLUSDT"),
    "xrp": ("XRP-USD", "BINANCE:XRPUSDT"),
    "ripple": ("XRP-USD", "BINANCE:XRPUSDT"),
    "bnb": ("BNB-USD", "BINANCE:BNBUSDT"),
    "cardano": ("ADA-USD", "BINANCE:ADAUSDT"),
    "ada": ("ADA-USD", "BINANCE:ADAUSDT"),
    "dogecoin": ("DOGE-USD", "BINANCE:DOGEUSDT"),
    "doge": ("DOGE-USD", "BINANCE:DOGEUSDT"),
    "chainlink": ("LINK-USD", "BINANCE:LINKUSDT"),
    "link": ("LINK-USD", "BINANCE:LINKUSDT"),
    "avalanche": ("AVAX-USD", "BINANCE:AVAXUSDT"),
    "avax": ("AVAX-USD", "BINANCE:AVAXUSDT"),
    "sui": ("SUI20947-USD", "BINANCE:SUIUSDT"),
    "toncoin": ("TON11419-USD", "BINANCE:TONUSDT"),
}

# --- Symboles TradingView ----------------------------------------------------------

EXCHANGE_TO_TV = {
    "NMS": "NASDAQ",
    "NGM": "NASDAQ",
    "NCM": "NASDAQ",
    "NAS": "NASDAQ",
    "NYQ": "NYSE",
    "ASE": "AMEX",
    "PCX": "AMEX",
    "PNK": "OTC",
    "OQB": "OTC",
    "OQX": "OTC",
    "PAR": "EURONEXT",
    "AMS": "EURONEXT",
    "BRU": "EURONEXT",
    "GER": "XETR",
    "FRA": "XETR",
    "EBS": "SIX",
    "LSE": "LSE",
    "MIL": "MIL",
    "MCE": "BME",
    "TOR": "TSX",
    "HKG": "HKEX",
    "TYO": "TSE",
    "KSC": "KRX",
}

SUFFIX_TO_TV = {
    ".PA": "EURONEXT",
    ".AS": "EURONEXT",
    ".BR": "EURONEXT",
    ".LS": "EURONEXT",
    ".DE": "XETR",
    ".SW": "SIX",
    ".L": "LSE",
    ".MI": "MIL",
    ".MC": "BME",
    ".ST": "OMXSTO",
    ".CO": "OMXCOP",
    ".HE": "OMXHEX",
    ".OL": "OSL",
    ".TO": "TSX",
    ".V": "TSXV",
    ".HK": "HKEX",
    ".T": "TSE",
    ".KS": "KRX",
    ".KQ": "KRX",
    ".TW": "TWSE",
    ".AX": "ASX",
}


def _yf_to_tv(yf_sym: str, exchange: str = "", quote_type: str = "") -> str:
    if not yf_sym:
        return ""
    sym = yf_sym.strip().upper()
    if quote_type == "CRYPTOCURRENCY" or sym.endswith("-USD"):
        base = sym.split("-")[0]
        return f"BINANCE:{base}USDT"
    for suf, tv_ex in SUFFIX_TO_TV.items():
        if sym.endswith(suf):
            base = sym[:-len(suf)]
            if suf == ".HK":
                base = base.lstrip("0") or base          # 0700.HK -> HKEX:700
            elif suf == ".L":
                base = base.replace("-", ".") + ("." if len(base) == 2 else "")  # BA.L -> LSE:BA.
            return f"{tv_ex}:{base.replace('-', '_')}"   # SAAB-B.ST -> OMXSTO:SAAB_B
    tv_ex = EXCHANGE_TO_TV.get(exchange.upper(), "")
    if tv_ex and "." not in sym and not sym.startswith("^"):
        return f"{tv_ex}:{sym.replace('-', '.')}"        # BRK-B -> NYSE:BRK.B
    return sym


# --- Secteurs ----------------------------------------------------------------------

# Catégorie proposée -> bouts de mots qui la reconnaissent parmi les secteurs déjà utilisés dans la liste
# (« Défense & Aéro » et « Aérospatial & Défense » doivent rester un seul et même filtre).
CATEGORIES = {
    "Semi-conducteurs & IA": ("semi-cond", "semicond"),
    "Aérospatial & Défense": ("défense", "defense", "aéro"),
    "Tech & Auto": ("auto",),
    "Tech & Cloud": ("cloud", "logiciel"),
    "Médias & Télécoms": ("média", "télécom"),
    "Industrie & Énergie": ("industri", "énergie"),
    "Finance": ("financ", "banque"),
    "Santé": ("santé", "pharma"),
    "Luxe & Conso": ("luxe", "conso"),
    "Immobilier": ("immobilier",),
    "Crypto": ("crypto",),
    "ETF": ("etf",),
    "Indices & Macro": ("indice", "macro"),
}
DEFAULT_CATEGORY = "Autres"

TYPE_TO_CATEGORY = {"CRYPTOCURRENCY": "Crypto", "ETF": "ETF", "INDEX": "Indices & Macro", "FUTURE": "Indices & Macro"}
INDUSTRY_TO_CATEGORY = (  # début du nom de l'industrie chez Yahoo
    ("semiconductor", "Semi-conducteurs & IA"),
    ("aerospace", "Aérospatial & Défense"),
    ("auto ", "Tech & Auto"),
    ("internet content", "Tech & Cloud"),
    ("solar", "Industrie & Énergie"),
)
SECTOR_TO_CATEGORY = {
    "technology": "Tech & Cloud",
    "communication services": "Médias & Télécoms",
    "industrials": "Industrie & Énergie",
    "energy": "Industrie & Énergie",
    "utilities": "Industrie & Énergie",
    "basic materials": "Industrie & Énergie",
    "financial services": "Finance",
    "healthcare": "Santé",
    "consumer cyclical": "Luxe & Conso",
    "consumer defensive": "Luxe & Conso",
    "real estate": "Immobilier",
}


def _category(found: dict) -> str:
    """Catégorie d'un résultat Yahoo, ou "" si Yahoo n'en dit pas assez."""
    kind = str(found.get("quoteType") or "")
    if kind in TYPE_TO_CATEGORY:
        return TYPE_TO_CATEGORY[kind]
    industry = str(found.get("industry") or "").strip().lower()
    for start, category in INDUSTRY_TO_CATEGORY:
        if industry.startswith(start):
            return category
    return SECTOR_TO_CATEGORY.get(str(found.get("sector") or "").strip().lower(), "")


def _sector_label(category: str, used: list[str]) -> str:
    """Reprend le secteur déjà utilisé dans la liste s'il correspond, sinon le nom de la catégorie."""
    if category in used:
        return category
    for sector in used:
        if any(word in sector.lower() for word in CATEGORIES.get(category, ())):
            return sector
    return category


# --- Recherche du symbole ------------------------------------------------------------

USABLE_TYPES = ("EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "FUTURE")
OTC_EXCHANGES = ("PNK", "OQB", "OQX", "OTC", "OEM", "OID")   # copies américaines de gré à gré, peu échangées
EURONEXT_SUFFIXES = (".PA", ".AS", ".BR")
_US_COMPANY = re.compile(r"\b(inc|corp|corporation|company|co|llc|lp)\b")
_LEGAL_FORM = re.compile(r" (s a|sa|se|n v|nv|ag|plc|inc|corp|corporation|company|co|ltd|limited|s p a|spa|oyj|asa|ab)\b.*")


def _search_yahoo(query: str) -> list[dict]:
    url = f"https://query2.finance.yahoo.com/v1/finance/search?q={url_quote(query)}&quotesCount=10&newsCount=0"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return [q for q in data.get("quotes") or [] if q.get("symbol") and q.get("quoteType") in USABLE_TYPES]
    except Exception as e:
        print(f"[Resolver] Recherche Yahoo échouée pour {query} : {e}")
        return []


def _plain(text: str) -> str:
    return re.sub(r"[^\w]+", " ", str(text or "").lower()).strip()


def _company_name(found: dict) -> str:
    return _plain(found.get("longname") or found.get("shortname"))


def _best_quote(quotes: list[dict], name: str, symbol: str = "", prefer_crypto: bool = False) -> dict:
    """Le résultat à retenir : en général le premier, sauf si la même entreprise a une meilleure place de cotation.

    - symbole déjà connu : exactement celui-là ;
    - entreprise européenne cotée sur Euronext : cette cotation, en euros (TotalEnergies -> TTE.PA, pas TTE à New York) ;
    - copie américaine de gré à gré (OTC) : la cotation principale à la place (BYDDY -> 1211.HK) ;
    - matière première en tête : l'entreprise qui porte exactement ce nom passe devant (Orange, pas le jus d'orange).
    """
    if symbol:
        return next((q for q in quotes if q["symbol"].upper() == symbol.upper()), {})
    if prefer_crypto:
        crypto = next((q for q in quotes if q["quoteType"] == "CRYPTOCURRENCY"), None)
        if crypto:
            return crypto
    if not quotes:
        return {}

    first = quotes[0]
    equities = [q for q in quotes if q["quoteType"] == "EQUITY"]
    if first["quoteType"] == "FUTURE":
        first = next((q for q in equities if _LEGAL_FORM.sub("", _company_name(q)) == _plain(name)), first)
    company = _company_name(first)
    if first["quoteType"] != "EQUITY" or not company:
        return first
    listings = [q for q in equities if _company_name(q) == company]
    if not _US_COMPANY.search(company):
        for q in listings:
            if q["symbol"].upper().endswith(EURONEXT_SUFFIXES):
                return q
    if first.get("exchange") in OTC_EXCHANGES:
        return next((q for q in listings if q.get("exchange") not in OTC_EXCHANGES), first)
    return first


def _ask_gemini(name: str, symbol: str, categories: list[str]) -> dict[str, str]:
    """Secours quand Yahoo ne trouve pas le symbole, ou ne donne pas le secteur."""
    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
        prompt = f"""
        Identifie cet actif financier : "{name}"{f' (symbole Yahoo Finance : {symbol})' if symbol else ''}
        Renvoie UNIQUEMENT un objet JSON valide :
        {{"yf": "symbole Yahoo Finance (ex: NVDA, MC.PA, BTC-USD, CW8.PA)", "tv": "symbole TradingView (ex: NASDAQ:NVDA, EURONEXT:MC, BINANCE:BTCUSDT)", "sector": "une seule catégorie, recopiée exactement depuis cette liste : {' | '.join(categories)}"}}
        Pour une entreprise européenne, donne sa cotation principale en Europe.
        Si tu ne trouves pas une information, mets une chaîne vide.
        """
        resp = client.models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0,
                max_output_tokens=256,
                http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_MS),
            ),
        )
        text = (resp.text or "").strip()
        if text.startswith("```json"):
            text = text[7:]
        elif text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]
        parsed = json.loads(text.strip())
        sector = str(parsed.get("sector") or "").strip()
        return {
            "yf": str(parsed.get("yf") or "").strip(),
            "tv": str(parsed.get("tv") or "").strip(),
            "sector": sector if sector in categories else "",
        }
    except Exception as e:
        print(f"[Resolver] Fallback Gemini échoué pour {name} : {e}")
        return {"yf": "", "tv": "", "sector": ""}


# --- Mise à jour de la liste ----------------------------------------------------------

def _complete(name: str, cfg: dict, used_sectors: list[str]) -> bool:
    """Remplit les champs vides de cette valeur. Ce que tu as saisi toi-même n'est jamais remplacé."""
    yf_sym = str(cfg.get("yf") or "").strip()
    tv_sym = str(cfg.get("tv") or "").strip()
    sector = str(cfg.get("sector") or "").strip()
    if yf_sym and tv_sym and sector:
        return False

    preset = CRYPTO_PRESETS.get(name.strip().lower())
    if preset and yf_sym.upper() in ("", preset[0]):
        found_yf, found_tv = preset
        category = "Crypto"
    else:
        found = _best_quote(_search_yahoo(yf_sym or name), name, yf_sym, prefer_crypto="crypto" in sector.lower())
        found_yf = str(found.get("symbol") or "")
        found_tv = _yf_to_tv(found_yf or yf_sym, found.get("exchange") or "", found.get("quoteType") or "")
        category = _category(found)
        unsure_tv = not tv_sym and ":" not in found_tv   # place de cotation inconnue
        if not (yf_sym or found_yf) or unsure_tv or not (sector or category):
            choices = used_sectors + [c for c in CATEGORIES if _sector_label(c, used_sectors) == c and c not in used_sectors]
            guess = _ask_gemini(name, yf_sym or found_yf, choices)
            found_yf = found_yf or guess["yf"]
            if unsure_tv:
                found_tv = guess["tv"] or _yf_to_tv(yf_sym or found_yf)
            category = category or guess["sector"]

    before = dict(cfg)
    if not yf_sym and found_yf:
        cfg["yf"] = found_yf
    if not tv_sym and found_tv:
        cfg["tv"] = found_tv
    if not sector and (yf_sym or found_yf):   # symbole introuvable : on réessaiera au prochain passage
        cfg["sector"] = _sector_label(category, used_sectors) if category else DEFAULT_CATEGORY
    return cfg != before


def resolve_and_save_watchlist(watchlist: dict[str, dict], path: str = "watchlist.json") -> bool:
    used_sectors = []
    for cfg in watchlist.values():
        sector = str(cfg.get("sector") or "").strip()
        if sector and sector not in used_sectors:
            used_sectors.append(sector)

    changed = False
    for name, cfg in watchlist.items():
        if _complete(name, cfg, used_sectors):
            changed = True
            print(f"[Resolver] {name} -> yf={cfg.get('yf', '')} | tv={cfg.get('tv', '')} | secteur={cfg.get('sector', '')}")
            if cfg.get("sector") and cfg["sector"] not in used_sectors:
                used_sectors.append(cfg["sector"])

    if changed:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(watchlist.values()), f, ensure_ascii=False, indent=2)
            f.write("\n")
        print(f"[Resolver] {path} mis à jour.")
    return changed
