import json
import urllib.request
from urllib.parse import quote

from google import genai
from google.genai import types

from config import GEMINI_API_KEY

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

EXCHANGE_TO_TV = {
    "NMS": "NASDAQ",
    "NGM": "NASDAQ",
    "NCM": "NASDAQ",
    "NAS": "NASDAQ",
    "NYQ": "NYSE",
    "ASE": "AMEX",
    "PCX": "AMEX",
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
    ".DE": "XETR",
    ".SW": "SIX",
    ".L": "LSE",
    ".MI": "MIL",
    ".MC": "BME",
    ".TO": "TSX",
    ".HK": "HKEX",
    ".T": "TSE",
    ".KS": "KRX",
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
            return f"{tv_ex}:{sym[:-len(suf)]}"
    tv_ex = EXCHANGE_TO_TV.get(exchange.upper(), "")
    if tv_ex and "." not in sym and not sym.startswith("^"):
        return f"{tv_ex}:{sym}"
    return sym


def _search_yahoo(query: str, prefer_crypto: bool = False) -> tuple[str, str]:
    url = f"https://query2.finance.yahoo.com/v1/finance/search?q={quote(query)}&quotesCount=6&newsCount=0"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        quotes = data.get("quotes") or []
        if prefer_crypto:
            for q in quotes:
                if q.get("quoteType") == "CRYPTOCURRENCY" and q.get("symbol"):
                    s = q["symbol"]
                    return s, _yf_to_tv(s, q.get("exchange", ""), "CRYPTOCURRENCY")
        for q in quotes:
            if q.get("quoteType") in ("EQUITY", "ETF", "CRYPTOCURRENCY", "INDEX", "FUTURE") and q.get("symbol"):
                s = q["symbol"]
                return s, _yf_to_tv(s, q.get("exchange", ""), q.get("quoteType", ""))
    except Exception as e:
        print(f"[Resolver] Recherche Yahoo échouée pour {query} : {e}")
    return "", ""


def _resolve_with_gemini(name: str, sector: str) -> tuple[str, str]:
    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
        prompt = f"""
        Trouve les symboles exacts Yahoo Finance et TradingView pour cet actif financier :
        Nom : "{name}" | Secteur indiqué : "{sector}"
        Renvoie UNIQUEMENT un objet JSON valide :
        {{"yf": "symbole Yahoo Finance (ex: NVDA, MC.PA, BTC-USD, CW8.PA)", "tv": "symbole TradingView (ex: NASDAQ:NVDA, EURONEXT:MC, BINANCE:BTCUSDT)"}}
        Si introuvable, renvoie des chaînes vides.
        """
        resp = client.models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0,
                max_output_tokens=256,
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
        return str(parsed.get("yf", "")).strip(), str(parsed.get("tv", "")).strip()
    except Exception as e:
        print(f"[Resolver] Fallback Gemini échoué pour {name} : {e}")
        return "", ""


def resolve_and_save_watchlist(watchlist: dict[str, dict], path: str = "watchlist.json") -> bool:
    changed = False
    for name, cfg in watchlist.items():
        yf_sym = str(cfg.get("yf", "") or "").strip()
        tv_sym = str(cfg.get("tv", "") or "").strip()
        if yf_sym and tv_sym:
            continue

        sector = str(cfg.get("sector", "") or "")
        is_crypto = "crypto" in sector.lower()
        key = name.strip().lower()

        if key in CRYPTO_PRESETS:
            found_yf, found_tv = CRYPTO_PRESETS[key]
        else:
            found_yf, found_tv = _search_yahoo(yf_sym or name, prefer_crypto=is_crypto)
            if not found_yf or not found_tv:
                g_yf, g_tv = _resolve_with_gemini(name, sector)
                found_yf = found_yf or g_yf
                found_tv = found_tv or g_tv

        item_changed = False
        if not yf_sym and found_yf:
            cfg["yf"] = found_yf
            item_changed = True
        if not tv_sym and found_tv:
            cfg["tv"] = found_tv
            item_changed = True

        if item_changed:
            changed = True
            print(f"[Resolver] {name} -> yf={cfg.get('yf', '')} | tv={cfg.get('tv', '')}")

    if changed:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(list(watchlist.values()), f, ensure_ascii=False, indent=2)
        print(f"[Resolver] {path} mis à jour avec les tickers auto-détectés.")
    return changed
