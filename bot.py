import html
import json
import os
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo
import feedparser
import yfinance as yf
from google import genai
from google.genai import types

GMAIL_USER = os.environ["GMAIL_USER"]
BREVO_API_KEY = os.environ["BREVO_API_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
PORTFOLIO_RAW = os.environ.get("PORTFOLIO_JSON", "").strip()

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


def format_price(val: float, decimals: int = 2) -> str:
    return f"{val:,.{decimals}f}".replace(",", " ").replace(".", ",")


def clean_snippet(raw_html: str, max_len: int = 240) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def _parse_rss_feed(url: str, cutoff: datetime, limit: int) -> list[dict]:
    feed = feedparser.parse(url)
    results = []
    for entry in feed.entries[:limit]:
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            pub_date = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
            if pub_date >= cutoff:
                source_name = ""
                if hasattr(entry, "source") and isinstance(entry.source, dict):
                    source_name = entry.source.get("title", "")
                results.append({
                    "title": entry.title,
                    "source": source_name,
                    "snippet": clean_snippet(getattr(entry, "summary", "")),
                    "link": entry.link,
                })
    return results


def fetch_recent_news(company: str, cfg: dict, hours: int = 24) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    custom_query = cfg.get("query", "")
    lang = cfg.get("lang", "fr").lower()

    if custom_query:
        url = f"https://news.google.com/rss/search?q={quote(custom_query)}&hl=fr&gl=FR&ceid=FR:fr"
        return _parse_rss_feed(url, cutoff, limit=8)

    feeds_to_fetch = []
    if lang in ("fr", "both"):
        q_fr = quote(f'"{company}" (bourse OR action OR investissement OR résultats OR contrat OR analyse)')
        feeds_to_fetch.append((f"https://news.google.com/rss/search?q={q_fr}&hl=fr&gl=FR&ceid=FR:fr", 5 if lang == "both" else 8))
    if lang in ("en", "both"):
        q_en = quote(f'"{company}" (stock OR shares OR earnings OR contract OR guidance OR analyst)')
        feeds_to_fetch.append((f"https://news.google.com/rss/search?q={q_en}&hl=en-US&gl=US&ceid=US:en", 5 if lang == "both" else 8))

    seen = set()
    articles = []
    for url, lim in feeds_to_fetch:
        for art in _parse_rss_feed(url, cutoff, limit=lim):
            key = art["title"].strip().lower()
            if key not in seen:
                seen.add(key)
                articles.append(art)
    return articles[:8]


def _collect_topic_feeds(queries: list[tuple[str, str]], hours: int, max_items: int) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    seen_titles = set()
    articles = []
    for raw_q, locale_params in queries:
        url = f"https://news.google.com/rss/search?q={quote(raw_q)}&{locale_params}"
        for art in _parse_rss_feed(url, cutoff, limit=10):
            title_key = art["title"].strip().lower()
            if title_key not in seen_titles:
                seen_titles.add(title_key)
                articles.append(art)
    return articles[:max_items]


def fetch_macro_news(hours: int = 24) -> dict[str, list[dict]]:
    finance_queries = [
        ('(Fed OR BCE OR "banque centrale" OR inflation OR taux OR PIB OR budget) (bourse OR marchés OR finance OR économie)', "hl=fr&gl=FR&ceid=FR:fr"),
        ('("Wall Street" OR "CAC 40" OR "semi-conducteurs" OR OPA OR rachat OR fusion) (bourse OR résultats OR milliards)', "hl=fr&gl=FR&ceid=FR:fr"),
    ]
    geopolitics_queries = [
        ('(géopolitique OR diplomatie OR sanctions OR "droits de douane" OR OTAN OR Taïwan OR "Moyen-Orient" OR Ukraine) (Chine OR "États-Unis" OR Europe OR Russie OR défense)', "hl=fr&gl=FR&ceid=FR:fr"),
        ('(geopolitics OR sanctions OR tariffs OR defense OR Taiwan OR NATO) (China OR US OR Europe OR energy OR trade)', "hl=en-US&gl=US&ceid=US:en"),
    ]
    science_queries = [
        ('("avancée scientifique" OR découverte OR recherche OR "fusion nucléaire" OR quantique OR biotechnologie OR neurosciences OR spatial) (science OR laboratoire OR étude OR chercheurs)', "hl=fr&gl=FR&ceid=FR:fr"),
        ('(breakthrough OR "scientific discovery" OR "nuclear fusion" OR "quantum computing" OR biotech OR neuroscience OR "AI research") (scientists OR researchers OR study)', "hl=en-US&gl=US&ceid=US:en"),
    ]

    return {
        "finance_macro": _collect_topic_feeds(finance_queries, hours=hours, max_items=16),
        "geopolitics": _collect_topic_feeds(geopolitics_queries, hours=max(hours, 36), max_items=12),
        "science_research": _collect_topic_feeds(science_queries, hours=max(hours, 48), max_items=12),
    }


def fetch_macro_thermometer() -> list[dict]:
    results = []
    for b in MACRO_BENCHMARKS:
        try:
            hist = yf.Ticker(b["yf"]).history(period="5d", interval="1d")
            closes = hist["Close"].dropna()
            if len(closes) < 2:
                continue
            last_v = float(closes.iloc[-1])
            prev_v = float(closes.iloc[-2])
            pct = ((last_v - prev_v) / prev_v) * 100
            results.append({
                "label": b["label"],
                "value_str": format_price(last_v, b["decimals"]) + b["unit"],
                "pct": round(pct, 2),
                "invert_color": b["invert_color"],
            })
        except Exception as e:
            print(f"Thermomètre macro ({b['label']}) indisponible : {e}")
    return results


def extract_next_earnings(ticker_obj, today: date, days_ahead: int = 7) -> str | None:
    try:
        cal = ticker_obj.calendar
        if not cal:
            return None
        raw_dates = []
        if isinstance(cal, dict):
            val = cal.get("Earnings Date")
            if isinstance(val, (list, tuple)):
                raw_dates = list(val)
            elif val is not None:
                raw_dates = [val]
        elif hasattr(cal, "loc") and "Earnings Date" in cal.index:
            raw_dates = list(cal.loc["Earnings Date"].values)

        window_end = today + timedelta(days=days_ahead)
        for d in raw_dates:
            if hasattr(d, "date"):
                d = d.date()
            if isinstance(d, date) and today <= d <= window_end:
                return d.strftime("%d/%m")
    except Exception:
        pass
    return None


def fetch_stock_data(ticker: str, today: date) -> dict | None:
    if not ticker:
        return None
    try:
        t = yf.Ticker(ticker)
        hist = t.history(period="1y", interval="1d")
        closes = hist["Close"].dropna()
        if len(closes) < 2:
            return None

        closes_1m = closes.tail(22)
        dates = [d.strftime("%d/%m") for d in closes_1m.index]
        prices = [round(float(p), 2) for p in closes_1m.values]

        last_price = prices[-1]
        prev_price = prices[-2]
        first_1m = prices[0]
        ref_3m_idx = -63 if len(closes) >= 63 else 0
        first_3m = round(float(closes.iloc[ref_3m_idx]), 2)
        week_ref = round(float(closes.iloc[-6]), 2) if len(closes) >= 6 else prev_price

        day_pct = ((last_price - prev_price) / prev_price) * 100
        week_pct = ((last_price - week_ref) / week_ref) * 100
        month_pct = ((last_price - first_1m) / first_1m) * 100
        three_month_pct = ((last_price - first_3m) / first_3m) * 100

        month_low = min(prices)
        month_high = max(prices)
        high_52w = round(float(closes.max()), 2)
        drawdown_52w = round(((last_price - high_52w) / high_52w) * 100, 2)

        # RSI 14 jours (lissage de Wilder)
        rsi14 = None
        if len(closes) >= 15:
            delta = closes.diff()
            gain = delta.clip(lower=0)
            loss = -delta.clip(upper=0)
            avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
            avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
            last_loss = float(avg_loss.iloc[-1])
            last_gain = float(avg_gain.iloc[-1])
            rsi14 = 100.0 if last_loss == 0 else round(100.0 - (100.0 / (1.0 + last_gain / last_loss)), 1)

        # Moyennes mobiles MM50 / MM200 & détection croisement
        mm50 = round(float(closes.tail(50).mean()), 2) if len(closes) >= 50 else None
        mm200 = round(float(closes.tail(200).mean()), 2) if len(closes) >= 200 else None
        vs_mm50 = round(((last_price - mm50) / mm50) * 100, 2) if mm50 else None
        vs_mm200 = round(((last_price - mm200) / mm200) * 100, 2) if mm200 else None

        ma_signal = None
        if mm50 and mm200:
            if len(closes) >= 205:
                prev_mm50 = float(closes.iloc[-55:-5].mean())
                prev_mm200 = float(closes.iloc[-205:-5].mean())
                if mm50 > mm200 and prev_mm50 <= prev_mm200:
                    ma_signal = "Golden Cross"
                elif mm50 < mm200 and prev_mm50 >= prev_mm200:
                    ma_signal = "Death Cross"
            if not ma_signal:
                ma_signal = "MM50 > MM200" if mm50 > mm200 else "MM50 < MM200"

        # Volume relatif (jour / moyenne 20 séances)
        rel_vol = None
        if "Volume" in hist:
            vols = hist["Volume"].dropna()
            if len(vols) >= 21:
                avg_v = float(vols.iloc[-21:-1].mean())
                last_v = float(vols.iloc[-1])
                if avg_v > 0 and last_v > 0:
                    rel_vol = round(last_v / avg_v, 2)

        currency = ""
        if not ticker.startswith("^"):
            try:
                cur_code = t.fast_info.get("currency", "")
                currency = {
                    "EUR": " €",
                    "USD": " $",
                    "GBP": " £",
                    "CHF": " CHF",
                    "HKD": " HKD",
                    "KRW": " KRW",
                }.get(cur_code, f" {cur_code}" if cur_code else "")
            except Exception:
                currency = " €" if ticker.endswith((".PA", ".AS")) else " $"

        earnings_soon = None if ticker.startswith("^") else extract_next_earnings(t, today, days_ahead=7)

        return {
            "ticker": ticker,
            "dates": dates,
            "prices": prices,
            "last_price": last_price,
            "day_pct": day_pct,
            "week_pct": week_pct,
            "month_pct": month_pct,
            "three_month_pct": three_month_pct,
            "month_low": month_low,
            "month_high": month_high,
            "high_52w": high_52w,
            "drawdown_52w": drawdown_52w,
            "rsi14": rsi14,
            "mm50": mm50,
            "mm200": mm200,
            "vs_mm50": vs_mm50,
            "vs_mm200": vs_mm200,
            "ma_signal": ma_signal,
            "rel_vol": rel_vol,
            "earnings_soon": earnings_soon,
            "currency": currency,
        }
    except Exception as e:
        print(f"Impossible de récupérer le cours pour {ticker} : {e}")
        return None


def build_chart_url(stock: dict) -> str:
    is_up = stock["month_pct"] >= 0
    line_color = "#22c55e" if is_up else "#ef4444"
    fill_color = "rgba(34, 197, 94, 0.18)" if is_up else "rgba(239, 68, 68, 0.18)"

    chart_config = {
        "type": "line",
        "data": {
            "labels": stock["dates"],
            "datasets": [
                {
                    "data": stock["prices"],
                    "borderColor": line_color,
                    "backgroundColor": fill_color,
                    "borderWidth": 2,
                    "pointRadius": 0,
                    "fill": True,
                    "tension": 0.25,
                }
            ],
        },
        "options": {
            "plugins": {"legend": {"display": False}},
            "scales": {
                "x": {
                    "grid": {"display": False},
                    "border": {"color": "rgba(250, 204, 21, 0.35)"},
                    "ticks": {"maxTicksLimit": 4, "font": {"size": 9}, "color": "#94a3b8"},
                },
                "y": {
                    "grid": {"color": "rgba(250, 204, 21, 0.14)"},
                    "border": {"color": "rgba(250, 204, 21, 0.35)"},
                    "ticks": {"maxTicksLimit": 5, "font": {"size": 9}, "color": "#cbd5e1"},
                },
            },
        },
    }
    encoded = quote(json.dumps(chart_config, separators=(",", ":")))
    return f"https://quickchart.io/chart?v=4&w=260&h=150&bkg=%2307111f&f=png&c={encoded}"


def call_gemini_json(client: genai.Client, prompt: str, label: str):
    response = None
    last_err = None
    for attempt in range(1, 5):
        try:
            print(f"[{label}] Essai {attempt}/4 avec gemini-3.1-flash-lite...")
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=8192,
                ),
            )
            break
        except Exception as e:
            last_err = e
            print(f"[{label}] Échec tentative {attempt} : {e}")
            if attempt < 4:
                wait = attempt * 15
                print(f"[{label}] Nouvelle tentative dans {wait} secondes...")
                time.sleep(wait)
    if response is None:
        raise last_err

    text = response.text.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.endswith("```"):
        text = text[:-3]
    return json.loads(text.strip())


def summarize_macro(
    client: genai.Client,
    macro_news: dict[str, list[dict]],
    market_data: dict,
    thermometer: list[dict],
) -> dict:
    spx = market_data.get("S&P 500")
    spx_info = (
        f"S&P 500 : {spx['last_price']} ({spx['day_pct']:+.2f}% 24h, {spx['month_pct']:+.2f}% 1M)"
        if spx else ""
    )
    thermo_info = ", ".join(f"{m['label']}: {m['value_str']} ({m['pct']:+.2f}%)" for m in thermometer)

    prompt = f"""
    Tu es un stratégiste de marché et veilleur technologique senior qui rédige un briefing matinal riche et précis EN FRANÇAIS pour un investisseur exigeant.
    À partir des repères cross-asset et des 3 flux d'actualités ci-dessous (finance/macro, géopolitique, science/recherche), produis :
    1) "market_overview" : une synthèse globale de l'ambiance des marchés en 3 à 4 phrases fournies (mode Risk-On ou Risk-Off selon VIX/taux US 10Y/SOX, tendances Europe/US, risques géopolitiques ou politiques du jour).
    2) "macro_highlights" : EXACTEMENT 8 cartes majeures à retenir absolument, afin de remplir une grille de 2 lignes x 4 colonnes sans espace vide.

    Répartition OBLIGATOIRE des 8 cartes (dans cet ordre) :
    - 5 cartes issues du flux "finance_macro" dans les catégories : "Banques centrales", "Politique", "Marchés", "Entreprises".
    - 3 cartes dédiées aux thèmes stratégiques et scientifiques :
      * 1 ou 2 cartes "Géopolitique" (issues du flux "geopolitics" : tensions internationales, sanctions, diplomatie, défense, commerce mondial et impact stratégique/économique).
      * 1 ou 2 cartes "Science & Recherche" (issues du flux "science_research" : avancées scientifiques majeures, découvertes, fusion, quantique, biotech, IA, spatial et implications futures).
      (Total des cartes Géopolitique + Science & Recherche = exactement 3, donc 5 + 3 = 8 cartes au total.)

    Renvoie UNIQUEMENT un objet JSON valide respectant strictement cette structure :
    {{
      "market_overview": "Paragraphe dense et fluide de 3 à 4 phrases.",
      "macro_highlights": [
        {{
          "category": "Banques centrales" | "Politique" | "Marchés" | "Entreprises" | "Géopolitique" | "Science & Recherche",
          "title": "Titre clair et informatif (max 14 mots)",
          "impact": "Analyse détaillée en 2 à 3 phrases : ce qui s'est passé (avec chiffres ou faits précis présents dans les sources) ET les conséquences concrètes pour les marchés, la géopolitique ou les secteurs d'avenir.",
          "url": "URL exacte de l'article"
        }}
      ]
    }}

    Règles strictes :
    - Traduis et synthétise TOUT en français naturel, même si les sources géopolitiques ou scientifiques sont en anglais.
    - Renvoie bien exactement 8 éléments dans "macro_highlights", sans doublon.
    - N'invente aucun fait ni aucune URL absente des articles fournis.

    Repères Cross-Asset : {spx_info} | {thermo_info}
    Articles bruts : {json.dumps(macro_news, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, "Macro & Veille")
    return {
        "market_overview": parsed.get("market_overview", ""),
        "macro_highlights": parsed.get("macro_highlights", [])[:8],
    }


def summarize_watchlist_batch(
    client: genai.Client,
    batch_companies: list[str],
    raw_data: dict,
    market_data: dict,
    batch_idx: int,
) -> list[dict]:
    compact_batch = {}
    for company in batch_companies:
        st = market_data.get(company)
        cfg = WATCHLIST.get(company, {})
        compact_batch[company] = {
            "sector": cfg.get("sector", ""),
            "targets": {"buy_below": cfg.get("buy_below"), "sell_above": cfg.get("sell_above")},
            "news": raw_data.get(company, []),
            "quant": {
                "price": f"{st['last_price']}{st['currency']}",
                "change_24h_pct": round(st["day_pct"], 2),
                "change_5d_pct": round(st["week_pct"], 2),
                "change_1m_pct": round(st["month_pct"], 2),
                "change_3m_pct": round(st["three_month_pct"], 2),
                "rsi_14": st["rsi14"],
                "vs_mm50_pct": st["vs_mm50"],
                "vs_mm200_pct": st["vs_mm200"],
                "ma_structure": st["ma_signal"],
                "drawdown_from_52w_high_pct": st["drawdown_52w"],
                "relative_volume_20d": st["rel_vol"],
                "earnings_within_7d": st["earnings_soon"],
            } if st else None,
        }

    prompt = f"""
    Tu es un analyste quantitatif et fondamental senior. Rédige EN FRANÇAIS une analyse détaillée et rigoureuse pour chaque valeur
    en croisant ses actualités des dernières 24h et ses indicateurs quantitatifs (RSI 14j, écart MM50/MM200, drawdown 52 semaines, volume relatif, résultats imminents).

    Renvoie UNIQUEMENT un tableau JSON valide respectant strictement cette structure :
    [
      {{
        "company": "Nom exact de l'entreprise ou indicateur",
        "sentiment": "haussier" | "baissier" | "neutre" | "ras",
        "action": "acheter" | "vendre" | "attendre",
        "action_reason": "Analyse argumentée de 2 à 3 phrases (40 à 60 mots) qui s'appuie explicitement sur les indicateurs techniques (RSI, MM50/MM200, drawdown 52S ou pic de volume), les catalyseurs des actus, et le risque éventuel de résultats imminents.",
        "points": [
          {{
            "text": "Point développé en 2 phrases complètes : d'abord le fait précis (chiffres, contrat, recommandation, événement), puis son impact concret sur le titre ou le secteur.",
            "url": "URL exacte de l'article"
          }}
        ]
      }}
    ]

    Règles strictes :
    - Traduis et synthétise TOUT en français naturel, même si les sources sont en anglais.
    - Inclus toutes les entrées de la liste, dans le même ordre et avec exactement le même nom.
    - Sélectionne entre 2 et 4 points clés par valeur lorsqu'il y a de l'actualité (ignore les doublons et le bruit).
    - N'invente aucun chiffre absent des données fournies.
    - Pour "action" ("acheter", "vendre" ou "attendre") : sois discipliné. Évite "acheter" si le RSI est en surachat (>72) sans catalyseur majeur ou juste avant des résultats incertains ; privilégie "attendre" si les signaux sont contradictoires ou pour un taux souverain (OAT).
    - Si aucune actu marquante sur les dernières 24h, mets "sentiment": "ras", "points": [], mais rédige tout de même un "action_reason" technique complet basé sur RSI / MM50 / MM200 / drawdown.

    Données brutes : {json.dumps(compact_batch, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, f"Watchlist lot {batch_idx}")
    if isinstance(parsed, dict) and "watchlist" in parsed:
        return parsed["watchlist"]
    return parsed


def summarize_all(
    raw_data: dict,
    market_data: dict,
    macro_news: dict[str, list[dict]],
    thermometer: list[dict],
) -> dict:
    client = genai.Client(api_key=GEMINI_API_KEY)

    macro_result = summarize_macro(client, macro_news, market_data, thermometer)
    time.sleep(3)

    companies = list(raw_data.keys())
    batch_size = 9
    watchlist_results = []
    for idx in range(0, len(companies), batch_size):
        batch = companies[idx:idx + batch_size]
        batch_num = (idx // batch_size) + 1
        watchlist_results.extend(
            summarize_watchlist_batch(client, batch, raw_data, market_data, batch_num)
        )
        if idx + batch_size < len(companies):
            time.sleep(3)

    return {
        "market_overview": macro_result["market_overview"],
        "macro_highlights": macro_result["macro_highlights"],
        "watchlist": watchlist_results,
    }


def record_ai_signals(items: list[dict], market_data: dict, iso_date: str, path: str = "signals_history.json"):
    history = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                history = json.load(f)
        except Exception:
            history = []

    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    history = [h for h in history if h.get("date") != iso_date]

    added = 0
    for item in items:
        action = item.get("action", "").lower().strip()
        if action not in ("acheter", "vendre"):
            continue
        raw_company = item.get("company", "")
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        if not stock:
            continue
        history.append({
            "date": iso_date,
            "company": raw_company,
            "ticker": stock["ticker"],
            "action": action,
            "price": stock["last_price"],
            "currency": stock["currency"],
        })
        added += 1

    history = history[-500:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    print(f"Track Record : {added} signal(s) Acheter/Vendre archivé(s) dans {path}.")


def build_private_portfolio_email_block(market_data: dict) -> str:
    if not PORTFOLIO_RAW:
        return ""
    try:
        portfolio = json.loads(PORTFOLIO_RAW)
        if not isinstance(portfolio, dict) or not portfolio:
            return ""
    except Exception as e:
        print(f"Secret PORTFOLIO_JSON invalide (bloc ignoré) : {e}")
        return ""

    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    rows = ""
    for name, pos in portfolio.items():
        try:
            qty = float(pos.get("qty", 0))
            pru = float(pos.get("pru", 0))
            if qty <= 0 or pru <= 0:
                continue
        except Exception:
            continue

        stock = market_data.get(name) or market_lookup.get(name.strip().lower())
        if not stock:
            continue

        curr = stock["last_price"]
        cur_sym = stock["currency"]
        invested = qty * pru
        value = qty * curr
        pnl = value - invested
        pnl_pct = ((curr - pru) / pru) * 100
        color = "#4ade80" if pnl >= 0 else "#f87171"
        sign = "+" if pnl >= 0 else ""

        rows += f"""
        <tr>
          <td style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 13px; color: #f8fafc; font-weight: 600;">{html.escape(name)}</td>
          <td align="right" style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 12px; color: #cbd5e1; font-family: ui-monospace, monospace;">{qty:g}</td>
          <td align="right" style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 12px; color: #94a3b8; font-family: ui-monospace, monospace;">{format_price(pru)}{cur_sym}</td>
          <td align="right" style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 12px; color: #facc15; font-family: ui-monospace, monospace;">{format_price(curr)}{cur_sym}</td>
          <td align="right" style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 12.5px; font-weight: 800; color: {color}; font-family: ui-monospace, monospace;">
            {sign}{format_price(pnl)}{cur_sym} ({sign}{pnl_pct:.1f}%)
          </td>
        </tr>
        """

    if not rows:
        return ""

    return f"""
    <tr>
      <td>
        <div style="background-color: #0c1626; border: 1.5px solid #10b981; border-left: 5px solid #10b981; border-radius: 10px; padding: 16px 18px; margin-bottom: 16px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #34d399; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 10px;">
            🔒 Mon Portefeuille Privé (PRU &amp; Plus-values latentes — E-mail uniquement)
          </div>
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <th align="left" style="padding: 5px 6px; font-size: 10.5px; color: #94a3b8; text-transform: uppercase;">Ligne</th>
              <th align="right" style="padding: 5px 6px; font-size: 10.5px; color: #94a3b8; text-transform: uppercase;">Qté</th>
              <th align="right" style="padding: 5px 6px; font-size: 10.5px; color: #94a3b8; text-transform: uppercase;">PRU</th>
              <th align="right" style="padding: 5px 6px; font-size: 10.5px; color: #94a3b8; text-transform: uppercase;">Cours</th>
              <th align="right" style="padding: 5px 6px; font-size: 10.5px; color: #94a3b8; text-transform: uppercase;">+/- Value</th>
            </tr>
            {rows}
          </table>
        </div>
      </td>
    </tr>
    """


def resolve_cat_email_style(cat_raw: str) -> tuple[str, str, str]:
    key = cat_raw.strip().lower()
    if "géopolit" in key or "geopolit" in key:
        return ("#450a0a", "#fca5a5", "#dc2626")
    if "science" in key or "recherche" in key:
        return ("#083344", "#67e8f9", "#06b6d4")
    if "politique" in key:
        return ("#3b0764", "#e9d5ff", "#9333ea")
    if "banque" in key:
        return ("#172554", "#93c5fd", "#2563eb")
    if "entreprise" in key:
        return ("#052e16", "#86efac", "#16a34a")
    return ("#422006", "#fde047", "#ca8a04")


def resolve_cat_css_class(cat_raw: str) -> str:
    key = cat_raw.strip().lower()
    if "géopolit" in key or "geopolit" in key:
        return "cat-geo"
    if "science" in key or "recherche" in key:
        return "cat-sci"
    if "politique" in key:
        return "cat-pol"
    if "banque" in key:
        return "cat-cb"
    if "entreprise" in key:
        return "cat-corp"
    return "cat-mkt"


def build_newsletter_html(
    items: list[dict],
    market_overview: str,
    macro_highlights: list[dict],
    thermometer: list[dict],
    market_data: dict,
    date_str: str,
) -> str:
    badges = {
        "haussier": ("▲ Haussier", "#052e16", "#4ade80", "#166534"),
        "baissier": ("▼ Baissier", "#450a0a", "#f87171", "#991b1b"),
        "neutre": ("● Neutre", "#261f04", "#facc15", "#a16207"),
        "ras": ("— RAS", "#1e293b", "#94a3b8", "#334155"),
    }
    action_badges = {
        "acheter": ("⚡ Acheter", "#064e3b", "#34d399", "#10b981"),
        "vendre": ("✕ Vendre", "#7f1d1d", "#fca5a5", "#ef4444"),
        "attendre": ("⏳ Attendre", "#422006", "#fde047", "#ca8a04"),
    }
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    cfg_lookup = {k.strip().lower(): v for k, v in WATCHLIST.items()}

    terminal_cta = ""
    if TERMINAL_URL:
        safe_url = html.escape(TERMINAL_URL, quote=True)
        terminal_cta = f"""
        <div style="margin-top: 16px;">
          <a href="{safe_url}" style="display: inline-block; background-color: #facc15; color: #071221; text-decoration: none; font-weight: 800; font-size: 13px; padding: 10px 16px; border-radius: 8px; letter-spacing: 0.2px;">
            🖥️ Ouvrir le Terminal interactif (TradingView &amp; Heatmap) →
          </a>
        </div>
        """

    thermo_html = ""
    if thermometer:
        cells = ""
        for m in thermometer:
            is_pos = m["pct"] >= 0
            sign = "+" if is_pos else ""
            if m["invert_color"]:
                c = "#f87171" if is_pos else "#4ade80"
            else:
                c = "#4ade80" if is_pos else "#f87171"
            cells += f"""
            <td align="center" style="padding: 8px 4px; border-right: 1px solid #1e293b;">
              <div style="font-size: 10px; font-weight: 700; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.6px;">{html.escape(m['label'])}</div>
              <div style="font-size: 12.5px; font-weight: 800; color: #f8fafc; font-family: ui-monospace, monospace; margin-top: 2px;">{html.escape(m['value_str'])}</div>
              <div style="font-size: 11px; font-weight: 700; color: {c}; font-family: ui-monospace, monospace;">{sign}{m['pct']:.2f}%</div>
            </td>
            """
        thermo_html = f"""
        <tr>
          <td>
            <div style="background-color: #091526; border: 1px solid #a16207; border-radius: 10px; overflow: hidden; margin-bottom: 14px;">
              <table width="100%" cellpadding="0" cellspacing="0">
                <tr>{cells}</tr>
              </table>
            </div>
          </td>
        </tr>
        """

    portfolio_html = build_private_portfolio_email_block(market_data)

    macro_section_html = ""
    if market_overview or macro_highlights:
        overview_html = ""
        if market_overview:
            overview_html = f"""
            <div style="background-color: #07111f; border-left: 3px solid #facc15; border-radius: 6px; padding: 11px 13px; margin-bottom: 12px; font-size: 13.5px; line-height: 1.6; color: #e2e8f0;">
              <strong style="color: #facc15; display: block; margin-bottom: 4px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.8px;">Ambiance générale des marchés</strong>
              {html.escape(market_overview)}
            </div>
            """

        macro_rows = ""
        for idx, m in enumerate(macro_highlights):
            cat_raw = m.get("category", "Marchés").strip()
            c_bg, c_txt, c_brd = resolve_cat_email_style(cat_raw)
            m_title = html.escape(m.get("title", ""))
            m_impact = html.escape(m.get("impact", ""))
            m_url = html.escape(m.get("url", "#"), quote=True)
            border_top = "border-top: 1px solid #1e293b;" if idx > 0 else ""
            macro_rows += f"""
            <tr>
              <td style="padding: 11px 0; {border_top}">
                <div style="margin-bottom: 5px;">
                  <span style="display: inline-block; background-color: {c_bg}; color: {c_txt}; border: 1px solid {c_brd}; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; letter-spacing: 0.6px; margin-right: 6px; vertical-align: middle;">
                    {html.escape(cat_raw)}
                  </span>
                  <strong style="font-size: 14.5px; color: #f8fafc; vertical-align: middle;">{m_title}</strong>
                </div>
                <div style="font-size: 13.5px; line-height: 1.55; color: #cbd5e1;">
                  {m_impact}
                  <a href="{m_url}" style="display: inline-block; margin-left: 6px; color: #facc15; text-decoration: none; font-weight: 600; font-size: 12.5px;">Lire →</a>
                </div>
              </td>
            </tr>
            """
        macro_section_html = f"""
        <tr>
          <td>
            <div style="background-color: #09172b; border: 1.5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 16px;">
              <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.6px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid #a16207;">
                ⚡ À retenir — Macro, Politique, Géopolitique &amp; Science
              </div>
              {overview_html}
              <table width="100%" cellpadding="0" cellspacing="0">
                {macro_rows}
              </table>
            </div>
          </td>
        </tr>
        """

    cards_html = ""
    for item in items:
        raw_company = item.get("company", "")
        company = html.escape(raw_company)
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_bg, badge_color, badge_border = badges.get(sentiment, badges["neutre"])

        action = item.get("action", "attendre").lower()
        act_label, act_bg, act_color, act_border = action_badges.get(action, action_badges["attendre"])
        action_reason = html.escape(item.get("action_reason", "").strip())

        points = item.get("points", [])
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        cfg = WATCHLIST.get(raw_company) or cfg_lookup.get(raw_company.strip().lower(), {})
        tv_symbol = cfg.get("tv", "")

        earnings_badge = ""
        if stock and stock.get("earnings_soon"):
            earnings_badge = f"""
            <span style="display: inline-block; background-color: #3b0764; color: #e9d5ff; border: 1px solid #a855f7; font-size: 10.5px; font-weight: 700; padding: 2px 7px; border-radius: 5px; margin-left: 6px; vertical-align: middle;">
              📅 Résultats {html.escape(stock['earnings_soon'])}
            </span>
            """

        price_line = ""
        quant_strip = ""
        if stock:
            day_sign = "+" if stock["day_pct"] >= 0 else ""
            day_color = "#4ade80" if stock["day_pct"] >= 0 else "#f87171"
            tm_sign = "+" if stock["three_month_pct"] >= 0 else ""
            tm_color = "#4ade80" if stock["three_month_pct"] >= 0 else "#f87171"
            price_line = f"""
            <div style="margin-top: 4px; font-size: 12.5px; color: #94a3b8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
              <strong style="color: #facc15;">{format_price(stock['last_price'])}{stock['currency']}</strong>
              <span style="color: {day_color}; font-weight: 700; margin-left: 6px;">{day_sign}{stock['day_pct']:.2f}% (24h)</span>
              <span style="color: #475569; margin: 0 4px;">|</span>
              <span style="color: {tm_color}; font-weight: 700;">{tm_sign}{stock['three_month_pct']:.2f}% (3M)</span>
            </div>
            """

            q_parts = []
            if stock["rsi14"] is not None:
                rsi_c = "#4ade80" if stock["rsi14"] < 35 else ("#f87171" if stock["rsi14"] > 70 else "#e2e8f0")
                q_parts.append(f'RSI14: <strong style="color:{rsi_c};">{stock["rsi14"]}</strong>')
            if stock["vs_mm50"] is not None:
                c50 = "#4ade80" if stock["vs_mm50"] >= 0 else "#f87171"
                q_parts.append(f'MM50: <strong style="color:{c50};">{stock["vs_mm50"]:+.1f}%</strong>')
            if stock["vs_mm200"] is not None:
                c200 = "#4ade80" if stock["vs_mm200"] >= 0 else "#f87171"
                q_parts.append(f'MM200: <strong style="color:{c200};">{stock["vs_mm200"]:+.1f}%</strong>')
            q_parts.append(f'52S: <strong style="color:#cbd5e1;">{stock["drawdown_52w"]:.1f}%</strong>')
            if stock["rel_vol"] is not None:
                vc = "#facc15" if stock["rel_vol"] >= 1.5 else "#cbd5e1"
                q_parts.append(f'Vol: <strong style="color:{vc};">{stock["rel_vol"]}x</strong>')
            if stock["ma_signal"] in ("Golden Cross", "Death Cross"):
                mc = "#4ade80" if stock["ma_signal"] == "Golden Cross" else "#f87171"
                q_parts.append(f'<strong style="color:{mc};">★ {stock["ma_signal"]}</strong>')

            quant_strip = f"""
            <div style="margin-bottom: 9px; padding: 6px 10px; background-color: #07111f; border: 1px solid #1e293b; border-radius: 6px; font-size: 11px; color: #94a3b8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
              {" &nbsp;•&nbsp; ".join(q_parts)}
            </div>
            """
        elif TERMINAL_URL and tv_symbol:
            deep_link = html.escape(f"{TERMINAL_URL}?symbol={quote(tv_symbol)}", quote=True)
            price_line = f"""
            <div style="margin-top: 4px; font-size: 12.5px;">
              <a href="{deep_link}" style="color: #facc15; text-decoration: none; font-weight: 600;">
                📊 Voir la courbe en direct sur le Terminal →
              </a>
            </div>
            """

        reason_block = ""
        if action_reason:
            reason_block = f"""
            <div style="margin-bottom: 11px; padding: 9px 12px; background-color: #07111f; border-left: 3px solid {act_border}; border-radius: 6px; font-size: 13px; line-height: 1.55; color: #cbd5e1;">
              <strong style="color: {act_color};">Analyse IA ({act_label}) :</strong> {action_reason}
            </div>
            """

        if points:
            points_html = ""
            for p in points:
                p_text = html.escape(p.get("text", ""))
                p_url = html.escape(p.get("url", "#"), quote=True)
                points_html += f"""
                <tr>
                  <td style="padding: 8px 0; border-top: 1px solid #1e293b; font-size: 13.5px; line-height: 1.55; color: #e2e8f0;">
                    <span style="color: #facc15; font-weight: bold; margin-right: 6px;">▸</span>{p_text}
                    <a href="{p_url}" style="display: inline-block; margin-left: 6px; color: #facc15; text-decoration: none; font-weight: 600; font-size: 12.5px;">Source →</a>
                  </td>
                </tr>
                """
            news_block = f'<table width="100%" cellpadding="0" cellspacing="0">{points_html}</table>'
        else:
            news_block = '<p style="margin: 6px 0 0 0; font-size: 13px; color: #64748b; font-style: italic;">Aucune actualité majeure détectée sur les dernières 24h.</p>'

        chart_col = ""
        if stock:
            chart_url = html.escape(build_chart_url(stock), quote=True)
            m_sign = "+" if stock["month_pct"] >= 0 else ""
            m_color = "#4ade80" if stock["month_pct"] >= 0 else "#f87171"
            w_sign = "+" if stock["week_pct"] >= 0 else ""
            w_color = "#4ade80" if stock["week_pct"] >= 0 else "#f87171"
            img_tag = f'<img src="{chart_url}" width="220" height="127" alt="Graphique {company}" style="display: block; max-width: 100%; height: auto; border: 0;" />'
            if TERMINAL_URL and tv_symbol:
                deep_link = html.escape(f"{TERMINAL_URL}?symbol={quote(tv_symbol)}", quote=True)
                img_tag = f'<a href="{deep_link}" style="text-decoration: none;">{img_tag}</a>'
            chart_col = f"""
            <td width="235" valign="top" align="right" style="padding-left: 14px;">
              <div style="border: 1px solid #a16207; border-radius: 8px; padding: 6px; background-color: #07111f; text-align: center;">
                {img_tag}
                <div style="font-size: 11px; color: #94a3b8; margin-top: 5px; border-top: 1px solid #1e293b; padding-top: 4px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                  5J : <strong style="color: {w_color};">{w_sign}{stock['week_pct']:.2f}%</strong> &nbsp;|&nbsp;
                  1M : <strong style="color: {m_color};">{m_sign}{stock['month_pct']:.2f}%</strong>
                </div>
              </div>
            </td>
            """

        cards_html += f"""
        <div style="background-color: #0c1626; border: 1px solid #facc15; border-left: 5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 14px;">
          <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 8px;">
            <tr>
              <td valign="top">
                <div style="font-size: 17px; font-weight: 700; color: #f8fafc; letter-spacing: -0.2px;">
                  {company}{earnings_badge}
                </div>
                {price_line}
              </td>
              <td align="right" valign="top" style="white-space: nowrap;">
                <span style="display: inline-block; background-color: {badge_bg}; color: {badge_color}; border: 1px solid {badge_border}; font-size: 11.5px; font-weight: 700; padding: 4px 9px; border-radius: 999px; margin-right: 4px;">
                  {badge_label}
                </span>
                <span style="display: inline-block; background-color: {act_bg}; color: {act_color}; border: 1px solid {act_border}; font-size: 11.5px; font-weight: 800; padding: 4px 10px; border-radius: 6px; text-transform: uppercase; letter-spacing: 0.4px;">
                  {act_label}
                </span>
              </td>
            </tr>
          </table>
          {quant_strip}
          {reason_block}
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td valign="top">{news_block}</td>
              {chart_col}
            </tr>
          </table>
        </div>
        """

    return f"""
    <!DOCTYPE html>
    <html lang="fr">
      <body style="margin: 0; padding: 0; background-color: #071221; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #071221; background-image: linear-gradient(rgba(250, 204, 21, 0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(250, 204, 21, 0.06) 1px, transparent 1px); background-size: 36px 36px; padding: 28px 12px;">
          <tr>
            <td align="center">
              <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 700px;">
                <tr>
                  <td style="background-color: #0b192c; background-image: linear-gradient(135deg, #0f2440 0%, #091526 62%, #0c221b 100%); border: 1.5px solid #facc15; border-top: 5px solid #facc15; border-radius: 12px; padding: 24px 24px 22px 24px; color: #ffffff;">
                    <div style="font-size: 10.5px; font-weight: 700; letter-spacing: 2px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 8px;">
                      NYSE • NASDAQ • EURONEXT &nbsp;|&nbsp; {date_str}
                    </div>
                    <div style="font-size: 25px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff;">
                      📈 Le Wall Street de Théo
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 6px;">
                      Briefing Pro salle des marchés — Cross-Asset, géopolitique, science et analyses IA ({len(items)} valeurs)
                    </div>
                    {terminal_cta}
                  </td>
                </tr>
                <tr><td style="height: 14px;"></td></tr>
                {thermo_html}
                {portfolio_html}
                {macro_section_html}
                <tr><td>{cards_html}</td></tr>
                <tr>
                  <td align="center" style="padding: 16px 8px 4px 8px; font-size: 11.5px; color: #64748b; line-height: 1.5;">
                    Envoyé automatiquement par ton bot GitHub Actions • Sources : Google News &amp; Yahoo Finance<br />
                    Signaux IA purement indicatifs — ne constituent pas un conseil en investissement.
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """


def build_terminal_html(
    items: list[dict],
    market_overview: str,
    macro_highlights: list[dict],
    thermometer: list[dict],
    market_data: dict,
    updated_str: str,
) -> str:
    badges = {
        "haussier": ("▲ Haussier", "badge-up"),
        "baissier": ("▼ Baissier", "badge-down"),
        "neutre": ("● Neutre", "badge-neutral"),
        "ras": ("— RAS", "badge-ras"),
    }
    action_badges = {
        "acheter": ("⚡ Acheter", "act-buy"),
        "vendre": ("✕ Vendre", "act-sell"),
        "attendre": ("⏳ Attendre", "act-hold"),
    }
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    cfg_lookup = {k.strip().lower(): v for k, v in WATCHLIST.items()}

    ticker_symbols = []
    assets_list = []
    sectors_seen = []
    for name, cfg in WATCHLIST.items():
        sec = cfg.get("sector", "Autres")
        if sec not in sectors_seen:
            sectors_seen.append(sec)
        tv_sym = cfg.get("tv", "")
        if tv_sym:
            ticker_symbols.append({"proName": tv_sym, "title": name})
            stock = market_data.get(name)
            assets_list.append({
                "name": name,
                "tv": tv_sym,
                "price": format_price(stock["last_price"]) + stock["currency"] if stock else "",
                "dayPct": round(stock["day_pct"], 2) if stock else None,
            })

    ticker_config = json.dumps({
        "symbols": ticker_symbols,
        "showSymbolLogo": True,
        "isTransparent": True,
        "displayMode": "adaptive",
        "colorTheme": "dark",
        "locale": "fr",
    }, ensure_ascii=False).replace("</", "<\\/")

    assets_json = json.dumps(assets_list, ensure_ascii=False).replace("</", "<\\/")

    thermo_bar_html = ""
    if thermometer:
        t_items = ""
        for m in thermometer:
            is_pos = m["pct"] >= 0
            sign = "+" if is_pos else ""
            cls = ("neg" if is_pos else "pos") if m["invert_color"] else ("pos" if is_pos else "neg")
            t_items += f"""
            <div class="thermo-card">
              <span class="thermo-lbl">{html.escape(m['label'])}</span>
              <span class="thermo-val">{html.escape(m['value_str'])}</span>
              <span class="thermo-pct {cls}">{sign}{m['pct']:.2f}%</span>
            </div>
            """
        thermo_bar_html = f'<section class="thermo-bar">{t_items}</section>'

    macro_box_html = ""
    if market_overview or macro_highlights:
        overview_block = ""
        if market_overview:
            overview_block = f"""
            <div class="macro-overview">
              <span class="overview-label">Ambiance générale des marchés</span>
              <p>{html.escape(market_overview)}</p>
            </div>
            """

        macro_cards = ""
        for m in macro_highlights:
            cat_raw = m.get("category", "Marchés").strip()
            cat_cls = resolve_cat_css_class(cat_raw)
            m_title = html.escape(m.get("title", ""))
            m_impact = html.escape(m.get("impact", ""))
            m_url = html.escape(m.get("url", "#"), quote=True)
            macro_cards += f"""
            <div class="macro-item">
              <div class="macro-item-head">
                <span class="cat-tag {cat_cls}">{html.escape(cat_raw)}</span>
                <h4>{m_title}</h4>
              </div>
              <p>{m_impact} <a href="{m_url}" target="_blank" rel="noopener">Source →</a></p>
            </div>
            """
        macro_box_html = f"""
        <section class="macro-box">
          <div class="macro-bar">
            <span>⚡ À retenir — Macro, Politique, Géopolitique &amp; Science</span>
            <span class="macro-sub">Veille globale • 24–48h</span>
          </div>
          {overview_block}
          <div class="macro-grid">{macro_cards}</div>
        </section>
        """

    sector_btns = '<button class="flt-btn active" data-sector="all">Tous secteurs</button>' + "".join(
        f'<button class="flt-btn" data-sector="{html.escape(s, quote=True)}">{html.escape(s)}</button>'
        for s in sectors_seen
    )

    cards_html = ""
    for idx, item in enumerate(items):
        raw_company = item.get("company", "")
        company = html.escape(raw_company)
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_cls = badges.get(sentiment, badges["neutre"])

        action = item.get("action", "attendre").lower()
        act_label, act_cls = action_badges.get(action, action_badges["attendre"])
        action_reason = html.escape(item.get("action_reason", "").strip())

        points = item.get("points", [])
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        cfg = WATCHLIST.get(raw_company) or cfg_lookup.get(raw_company.strip().lower(), {})
        tv_sym = cfg.get("tv", "")
        sector = cfg.get("sector", "Autres")

        earnings_tag = ""
        if stock and stock.get("earnings_soon"):
            earnings_tag = f'<span class="earn-tag">📅 Résultats {html.escape(stock["earnings_soon"])}</span>'

        price_html = ""
        quant_html = ""
        day_pct_attr = "0"
        rsi_attr = "50"
        if stock:
            day_pct_attr = f"{stock['day_pct']:.4f}"
            rsi_attr = f"{stock['rsi14']}" if stock["rsi14"] is not None else "50"
            d_sign = "+" if stock["day_pct"] >= 0 else ""
            d_cls = "pos" if stock["day_pct"] >= 0 else "neg"
            m_sign = "+" if stock["month_pct"] >= 0 else ""
            m_cls = "pos" if stock["month_pct"] >= 0 else "neg"
            tm_sign = "+" if stock["three_month_pct"] >= 0 else ""
            tm_cls = "pos" if stock["three_month_pct"] >= 0 else "neg"
            price_html = (
                f'<div class="card-price">'
                f'<span class="price-val">{format_price(stock["last_price"])}{stock["currency"]}</span>'
                f'<span class="{d_cls}">{d_sign}{stock["day_pct"]:.2f}% (24h)</span>'
                f'<span class="sep">•</span>'
                f'<span class="{m_cls}">{m_sign}{stock["month_pct"]:.2f}% (1M)</span>'
                f'<span class="sep">•</span>'
                f'<span class="{tm_cls}">{tm_sign}{stock["three_month_pct"]:.2f}% (3M)</span>'
                f'</div>'
            )

            q_chips = []
            if stock["rsi14"] is not None:
                rc = "pos" if stock["rsi14"] < 35 else ("neg" if stock["rsi14"] > 70 else "")
                q_chips.append(f'<span class="q-chip">RSI14 <b class="{rc}">{stock["rsi14"]}</b></span>')
            if stock["vs_mm50"] is not None:
                c50 = "pos" if stock["vs_mm50"] >= 0 else "neg"
                q_chips.append(f'<span class="q-chip">MM50 <b class="{c50}">{stock["vs_mm50"]:+.1f}%</b></span>')
            if stock["vs_mm200"] is not None:
                c200 = "pos" if stock["vs_mm200"] >= 0 else "neg"
                q_chips.append(f'<span class="q-chip">MM200 <b class="{c200}">{stock["vs_mm200"]:+.1f}%</b></span>')
            q_chips.append(f'<span class="q-chip">52S <b>{stock["drawdown_52w"]:.1f}%</b></span>')
            if stock["rel_vol"] is not None:
                vc = "warn" if stock["rel_vol"] >= 1.5 else ""
                q_chips.append(f'<span class="q-chip">Vol <b class="{vc}">{stock["rel_vol"]}x</b></span>')
            if stock["ma_signal"] in ("Golden Cross", "Death Cross"):
                mc = "pos" if stock["ma_signal"] == "Golden Cross" else "neg"
                q_chips.append(f'<span class="q-chip"><b class="{mc}">★ {stock["ma_signal"]}</b></span>')

            buy_b = cfg.get("buy_below")
            sell_a = cfg.get("sell_above")
            if buy_b is not None:
                q_chips.append(f'<span class="q-chip">🎯 Achat ≤ <b>{buy_b}</b></span>')
            if sell_a is not None:
                q_chips.append(f'<span class="q-chip">🎯 Vente ≥ <b>{sell_a}</b></span>')

            quant_html = f'<div class="quant-row">{"".join(q_chips)}</div>'

        reason_html = ""
        if action_reason:
            reason_html = f'<div class="action-note {act_cls}-border"><strong>Analyse IA ({act_label}) :</strong> {action_reason}</div>'

        if points:
            li_html = "".join(
                f'<li><span class="arrow">▸</span>{html.escape(p.get("text", ""))} '
                f'<a href="{html.escape(p.get("url", "#"), quote=True)}" target="_blank" rel="noopener">Source →</a></li>'
                for p in points
            )
            news_html = f'<ul class="news-list">{li_html}</ul>'
        else:
            news_html = '<p class="ras-text">Aucune actualité majeure détectée sur les dernières 24h.</p>'

        btn_html = ""
        if tv_sym:
            safe_tv = html.escape(tv_sym, quote=True)
            safe_name = html.escape(raw_company, quote=True)
            btn_html = f'<button class="load-chart-btn" data-tv="{safe_tv}" data-name="{safe_name}">📊 Charger sur TradingView</button>'

        cards_html += f"""
        <article class="card"
                 data-index="{idx}"
                 data-name="{html.escape(raw_company.lower(), quote=True)}"
                 data-sector="{html.escape(sector, quote=True)}"
                 data-action="{html.escape(action, quote=True)}"
                 data-daypct="{day_pct_attr}"
                 data-rsi="{rsi_attr}">
          <div>
            <div class="card-head">
              <div>
                <div class="card-title-row">
                  <h3>{company}</h3>
                  {earnings_tag}
                </div>
                <div class="card-sector">{html.escape(sector)}</div>
                {price_html}
              </div>
              <div class="badges-wrap">
                <span class="badge {badge_cls}">{badge_label}</span>
                <span class="action-pill {act_cls}">{act_label}</span>
              </div>
            </div>
            {quant_html}
            {reason_html}
            {news_html}
          </div>
          <div class="card-foot">{btn_html}</div>
        </article>
        """

    template = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Le Terminal de Théo — Wall Street Pro</title>
  <style>
    :root {
      --bg: #071221;
      --card: #0c1626;
      --panel: #07111f;
      --yellow: #facc15;
      --yellow-dim: #a16207;
      --text: #f8fafc;
      --muted: #94a3b8;
      --border: #1e293b;
      --green: #4ade80;
      --red: #f87171;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      color: var(--text);
      background-color: var(--bg);
      background-image:
        linear-gradient(rgba(250, 204, 21, 0.05) 1px, transparent 1px),
        linear-gradient(90deg, rgba(250, 204, 21, 0.05) 1px, transparent 1px);
      background-size: 36px 36px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
      min-height: 100vh;
    }
    .ticker-bar { background: #050d18; border-bottom: 1.5px solid var(--yellow); min-height: 46px; }
    .container { max-width: 1400px; margin: 0 auto; padding: 18px 18px 44px; }
    .hero {
      background: linear-gradient(135deg, #0f2440 0%, #091526 62%, #0c221b 100%);
      border: 1.5px solid var(--yellow);
      border-top: 5px solid var(--yellow);
      border-radius: 12px;
      padding: 18px 24px;
      margin-bottom: 14px;
    }
    .hero-tag {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 11px; font-weight: 700; letter-spacing: 2px;
      text-transform: uppercase; color: var(--yellow); margin-bottom: 5px;
    }
    .hero h1 { margin: 0; font-size: 25px; font-weight: 800; letter-spacing: -0.4px; }
    .hero-sub { margin: 4px 0 0; font-size: 13px; color: var(--muted); }

    .thermo-bar {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
      gap: 10px;
      margin-bottom: 16px;
    }
    .thermo-card {
      background: var(--card);
      border: 1px solid var(--yellow-dim);
      border-radius: 9px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }
    .thermo-lbl { font-size: 10.5px; font-weight: 800; color: var(--muted); text-transform: uppercase; letter-spacing: 0.8px; }
    .thermo-val { font-family: ui-monospace, monospace; font-size: 15px; font-weight: 800; color: var(--text); }
    .thermo-pct { font-family: ui-monospace, monospace; font-size: 12px; font-weight: 700; }

    .macro-box {
      background: linear-gradient(180deg, #0a192e 0%, #081322 100%);
      border: 1.5px solid var(--yellow);
      border-left: 5px solid var(--yellow);
      border-radius: 12px;
      margin-bottom: 20px;
      overflow: hidden;
    }
    .macro-bar {
      background: rgba(250, 204, 21, 0.08);
      border-bottom: 1px solid var(--yellow-dim);
      padding: 10px 16px;
      display: flex; justify-content: space-between; align-items: center; gap: 10px;
      font-family: ui-monospace, monospace; font-size: 12px; font-weight: 800;
      letter-spacing: 1px; text-transform: uppercase; color: var(--yellow);
    }
    .macro-sub { color: var(--muted); font-size: 11px; font-weight: 600; }
    .macro-overview {
      margin: 14px 16px 2px; padding: 12px 14px;
      background: var(--panel); border-left: 3px solid var(--yellow); border-radius: 6px;
    }
    .overview-label {
      display: block; font-family: ui-monospace, monospace; font-size: 11px; font-weight: 800;
      text-transform: uppercase; letter-spacing: 0.9px; color: var(--yellow); margin-bottom: 5px;
    }
    .macro-overview p { margin: 0; font-size: 13.5px; line-height: 1.6; color: #e2e8f0; }
    .macro-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; padding: 14px 16px 16px; }
    @media (max-width: 1120px) { .macro-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
    @media (max-width: 640px) { .macro-grid { grid-template-columns: 1fr; } }
    .macro-item { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 13px 15px; display: flex; flex-direction: column; }
    .macro-item-head { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; margin-bottom: 7px; }
    .macro-item h4 { margin: 0; font-size: 14.5px; font-weight: 700; color: var(--text); line-height: 1.35; }
    .macro-item p { margin: 0; font-size: 13px; line-height: 1.55; color: #cbd5e1; }
    .macro-item a { color: var(--yellow); text-decoration: none; font-weight: 600; white-space: nowrap; margin-left: 4px; }
    .macro-item a:hover { text-decoration: underline; }
    .cat-tag { font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; letter-spacing: 0.6px; }
    .cat-pol { background: #3b0764; color: #e9d5ff; border: 1px solid #9333ea; }
    .cat-cb { background: #172554; color: #93c5fd; border: 1px solid #2563eb; }
    .cat-corp { background: #052e16; color: #86efac; border: 1px solid #16a34a; }
    .cat-mkt { background: #422006; color: #fde047; border: 1px solid #ca8a04; }
    .cat-geo { background: #450a0a; color: #fca5a5; border: 1px solid #dc2626; }
    .cat-sci { background: #083344; color: #67e8f9; border: 1px solid #06b6d4; }

    /* Onglets TradingView */
    .tv-tabs { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
    .tv-tab {
      background: var(--card); color: var(--muted);
      border: 1px solid var(--border); border-radius: 8px;
      padding: 10px 16px; font-size: 13px; font-weight: 800; cursor: pointer;
      transition: all 0.15s ease;
    }
    .tv-tab:hover { border-color: var(--yellow); color: var(--text); }
    .tv-tab.active { background: var(--yellow); color: #071221; border-color: var(--yellow); }
    .tab-pane { display: none; margin-bottom: 26px; }
    .tab-pane.active { display: block; }

    .switcher { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
    .pill {
      background: var(--card); color: var(--text); border: 1px solid var(--yellow-dim);
      border-radius: 8px; padding: 7px 13px; font-size: 12.5px; font-weight: 700;
      cursor: pointer; display: inline-flex; align-items: center; gap: 7px; transition: all 0.15s ease;
    }
    .pill:hover { border-color: var(--yellow); transform: translateY(-1px); }
    .pill.active { background: var(--yellow); color: #071221; border-color: var(--yellow); }
    .pill.active .pct-pos, .pill.active .pct-neg { color: #071221; }
    .pill .pct-pos { color: var(--green); font-family: ui-monospace, monospace; font-size: 11.5px; }
    .pill .pct-neg { color: var(--red); font-family: ui-monospace, monospace; font-size: 11.5px; }

    .cockpit { display: grid; grid-template-columns: minmax(0, 2.3fr) minmax(300px, 1fr); gap: 16px; }
    @media (max-width: 980px) { .cockpit { grid-template-columns: 1fr; } }
    .panel { background: var(--panel); border: 1px solid var(--yellow); border-radius: 12px; overflow: hidden; display: flex; flex-direction: column; }
    .panel-bar {
      background: #0c1626; border-bottom: 1px solid var(--border); padding: 10px 14px;
      display: flex; justify-content: space-between; align-items: center;
      font-size: 12px; font-weight: 700; letter-spacing: 0.8px; text-transform: uppercase;
      color: var(--yellow); font-family: ui-monospace, monospace;
    }
    .panel-bar span.sym { color: var(--muted); font-weight: 600; }
    .widget-box { height: 540px; width: 100%; }
    .widget-tall { height: 600px; width: 100%; }
    @media (max-width: 980px) { .widget-box, .widget-tall { height: 460px; } }

    /* Barre filtres & tri */
    .toolbar {
      background: var(--card); border: 1px solid var(--yellow-dim);
      border-radius: 10px; padding: 14px 16px; margin-bottom: 16px;
      display: flex; flex-direction: column; gap: 10px;
    }
    .toolbar-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between; }
    .flt-group { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .flt-btn {
      background: var(--panel); color: var(--muted); border: 1px solid var(--border);
      border-radius: 6px; padding: 6px 11px; font-size: 12px; font-weight: 700;
      cursor: pointer; transition: all 0.15s ease;
    }
    .flt-btn:hover { border-color: var(--yellow); color: var(--text); }
    .flt-btn.active { background: var(--yellow); color: #071221; border-color: var(--yellow); }
    .search-input, .sort-select {
      background: var(--panel); color: var(--text); border: 1px solid var(--yellow-dim);
      border-radius: 6px; padding: 7px 11px; font-size: 12.5px; outline: none;
    }
    .search-input { min-width: 210px; }
    .search-input:focus, .sort-select:focus { border-color: var(--yellow); }
    .count-lbl { font-family: ui-monospace, monospace; font-size: 11.5px; color: var(--muted); }

    .section-title {
      font-family: ui-monospace, monospace; font-size: 12px; font-weight: 700;
      letter-spacing: 1.8px; text-transform: uppercase; color: var(--yellow);
      margin: 0 0 12px 2px;
    }
    .cards-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(400px, 1fr)); gap: 14px; }
    @media (max-width: 500px) { .cards-grid { grid-template-columns: 1fr; } }
    .card {
      background: var(--card); border: 1px solid var(--yellow); border-left: 5px solid var(--yellow);
      border-radius: 10px; padding: 18px 20px; display: flex; flex-direction: column; justify-content: space-between;
    }
    .card.hidden { display: none; }
    .card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 8px; }
    .card-title-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
    .card h3 { margin: 0; font-size: 18px; font-weight: 700; }
    .card-sector { font-size: 11px; color: #64748b; margin-top: 2px; font-weight: 600; }
    .earn-tag {
      background: #3b0764; color: #e9d5ff; border: 1px solid #a855f7;
      font-size: 10.5px; font-weight: 700; padding: 2px 7px; border-radius: 5px; white-space: nowrap;
    }
    .card-price {
      margin-top: 4px; font-size: 12px; font-family: ui-monospace, monospace;
      color: var(--muted); display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
    }
    .price-val { color: var(--yellow); font-weight: 700; }
    .pos { color: var(--green); font-weight: 700; }
    .neg { color: var(--red); font-weight: 700; }
    .warn { color: var(--yellow); font-weight: 700; }
    .sep { color: #475569; }

    .quant-row {
      display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px;
    }
    .q-chip {
      background: var(--panel); border: 1px solid var(--border); border-radius: 5px;
      padding: 3px 7px; font-size: 11px; color: var(--muted);
      font-family: ui-monospace, monospace;
    }
    .q-chip b { color: var(--text); }
    .q-chip b.pos { color: var(--green); }
    .q-chip b.neg { color: var(--red); }
    .q-chip b.warn { color: var(--yellow); }

    .badges-wrap { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px; flex-shrink: 0; }
    .badge { font-size: 11px; font-weight: 700; padding: 4px 9px; border-radius: 999px; white-space: nowrap; }
    .badge-up { background: #052e16; color: #4ade80; border: 1px solid #166534; }
    .badge-down { background: #450a0a; color: #f87171; border: 1px solid #991b1b; }
    .badge-neutral { background: #261f04; color: #facc15; border: 1px solid #a16207; }
    .badge-ras { background: #1e293b; color: #94a3b8; border: 1px solid #334155; }

    .action-pill { font-size: 11px; font-weight: 800; padding: 4px 10px; border-radius: 6px; text-transform: uppercase; letter-spacing: 0.4px; white-space: nowrap; }
    .act-buy { background: #064e3b; color: #34d399; border: 1px solid #10b981; }
    .act-sell { background: #7f1d1d; color: #fca5a5; border: 1px solid #ef4444; }
    .act-hold { background: #422006; color: #fde047; border: 1px solid #ca8a04; }

    .action-note { background: var(--panel); border-radius: 6px; padding: 9px 12px; font-size: 13px; color: #cbd5e1; margin-bottom: 11px; line-height: 1.55; }
    .act-buy-border { border-left: 3px solid #10b981; }
    .act-buy-border strong { color: #34d399; }
    .act-sell-border { border-left: 3px solid #ef4444; }
    .act-sell-border strong { color: #fca5a5; }
    .act-hold-border { border-left: 3px solid #ca8a04; }
    .act-hold-border strong { color: #fde047; }

    .news-list { list-style: none; padding: 0; margin: 0; }
    .news-list li { padding: 9px 0; border-top: 1px solid var(--border); font-size: 13.5px; line-height: 1.55; color: #e2e8f0; }
    .news-list .arrow { color: var(--yellow); font-weight: 700; margin-right: 6px; }
    .news-list a { color: var(--yellow); text-decoration: none; font-weight: 600; font-size: 12.5px; margin-left: 4px; white-space: nowrap; }
    .news-list a:hover { text-decoration: underline; }
    .ras-text { margin: 8px 0; font-size: 13px; color: #64748b; font-style: italic; }
    .card-foot { margin-top: 12px; padding-top: 10px; border-top: 1px solid var(--border); display: flex; justify-content: flex-end; }
    .load-chart-btn {
      background: rgba(250, 204, 21, 0.1); color: var(--yellow); border: 1px solid var(--yellow-dim);
      border-radius: 6px; padding: 6px 12px; font-size: 12px; font-weight: 700; cursor: pointer; transition: all 0.15s ease;
    }
    .load-chart-btn:hover { background: var(--yellow); color: #071221; border-color: var(--yellow); }
    footer { text-align: center; margin-top: 28px; font-size: 12px; color: #64748b; line-height: 1.6; }
  </style>
</head>
<body>
  <div class="ticker-bar">
    <div class="tradingview-widget-container">
      <div class="tradingview-widget-container__widget"></div>
      <script type="text/javascript" src="https://s3.tradingview.com/external-embedding/embed-widget-ticker-tape.js" async>__TICKER_CONFIG__</script>
    </div>
  </div>

  <main class="container">
    <header class="hero">
      <div class="hero-tag">NYSE • NASDAQ • EURONEXT &nbsp;|&nbsp; SALLE DES MARCHÉS PRO</div>
      <h1>📈 Le Terminal de Théo</h1>
      <p class="hero-sub">Cross-Asset, géopolitique, science, indicateurs quantitatifs (RSI / MM50 / MM200) &amp; briefing IA — Mis à jour le __UPDATED__</p>
    </header>

    __THERMO_BAR__
    __MACRO_BOX__

    <div class="tv-tabs">
      <button class="tv-tab active" data-tab="pane-cockpit">📈 Cockpit Actions</button>
      <button class="tv-tab" data-tab="pane-heatmap">🗺️ Heatmap S&amp;P 500</button>
      <button class="tv-tab" data-tab="pane-calendar">📅 Calendrier Économique</button>
    </div>

    <div id="pane-cockpit" class="tab-pane active">
      <div id="switcher" class="switcher"></div>
      <section class="cockpit" id="cockpit">
        <div class="panel">
          <div class="panel-bar">
            <span>Graphique interactif</span>
            <span class="sym" id="active-chart-label">—</span>
          </div>
          <div id="tv-chart" class="widget-box"></div>
        </div>
        <div class="panel">
          <div class="panel-bar">
            <span>Analyse technique</span>
            <span class="sym" id="active-ta-label">—</span>
          </div>
          <div id="tv-ta" class="widget-box"></div>
        </div>
      </section>
    </div>

    <div id="pane-heatmap" class="tab-pane">
      <div class="panel">
        <div class="panel-bar">
          <span>Heatmap S&amp;P 500 (Secteurs &amp; Capitalisations)</span>
          <span class="sym">TradingView Live</span>
        </div>
        <div id="tv-heatmap" class="widget-tall"></div>
      </div>
    </div>

    <div id="pane-calendar" class="tab-pane">
      <div class="panel">
        <div class="panel-bar">
          <span>Calendrier Économique Mondial (Fed, BCE, CPI, Emploi)</span>
          <span class="sym">TradingView Live</span>
        </div>
        <div id="tv-calendar" class="widget-tall"></div>
      </div>
    </div>

    <h2 class="section-title">Briefing IA &amp; Indicateurs Quantitatifs</h2>
    <div class="toolbar">
      <div class="toolbar-row">
        <div class="flt-group" id="action-filters">
          <button class="flt-btn active" data-action="all">Tous signaux</button>
          <button class="flt-btn" data-action="acheter">⚡ Acheter</button>
          <button class="flt-btn" data-action="attendre">⏳ Attendre</button>
          <button class="flt-btn" data-action="vendre">✕ Vendre</button>
        </div>
        <div class="flt-group">
          <input type="text" id="search-input" class="search-input" placeholder="🔍 Filtrer une entreprise..." />
          <select id="sort-select" class="sort-select">
            <option value="default">Tri : Ordre Watchlist</option>
            <option value="day-desc">Tri : Plus forte hausse 24h</option>
            <option value="day-asc">Tri : Plus forte baisse 24h</option>
            <option value="rsi-asc">Tri : RSI le plus bas (survente)</option>
            <option value="rsi-desc">Tri : RSI le plus haut (surachat)</option>
          </select>
          <span class="count-lbl" id="count-lbl"></span>
        </div>
      </div>
      <div class="toolbar-row">
        <div class="flt-group" id="sector-filters">__SECTOR_BTNS__</div>
      </div>
    </div>

    <section class="cards-grid" id="cards-grid">
      __CARDS_HTML__
    </section>

    <footer>
      Généré automatiquement par GitHub Actions • TradingView, Google News, Yahoo Finance &amp; Gemini<br />
      Les signaux « Acheter / Attendre / Vendre » sont générés par IA à titre indicatif et ne constituent pas un conseil financier.
    </footer>
  </main>

  <script>
    const ASSETS = __ASSETS_JSON__;
    let heatmapMounted = false;
    let calendarMounted = false;

    function mountWidget(containerId, scriptUrl, config) {
      const host = document.getElementById(containerId);
      host.innerHTML = "";
      const wrapper = document.createElement("div");
      wrapper.className = "tradingview-widget-container";
      wrapper.style.height = "100%";
      wrapper.style.width = "100%";

      const slot = document.createElement("div");
      slot.className = "tradingview-widget-container__widget";
      slot.style.height = "100%";
      slot.style.width = "100%";
      wrapper.appendChild(slot);

      const script = document.createElement("script");
      script.type = "text/javascript";
      script.src = scriptUrl;
      script.async = true;
      script.textContent = JSON.stringify(config);
      wrapper.appendChild(script);
      host.appendChild(wrapper);
    }

    function activateTab(tabId) {
      document.querySelectorAll(".tv-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
      document.querySelectorAll(".tab-pane").forEach((p) => p.classList.toggle("active", p.id === tabId));

      if (tabId === "pane-heatmap" && !heatmapMounted) {
        heatmapMounted = true;
        mountWidget(
          "tv-heatmap",
          "https://s3.tradingview.com/external-embedding/embed-widget-stock-heatmap.js",
          {
            exchanges: [],
            dataSource: "SPX500",
            grouping: "sector",
            blockSize: "market_cap_basic",
            blockColor: "change",
            locale: "fr",
            symbolUrl: "",
            colorTheme: "dark",
            hasTopBar: true,
            isDataSetEnabled: false,
            isZoomEnabled: true,
            hasSymbolTooltip: true,
            isMonoSize: false,
            width: "100%",
            height: "100%"
          }
        );
      }

      if (tabId === "pane-calendar" && !calendarMounted) {
        calendarMounted = true;
        mountWidget(
          "tv-calendar",
          "https://s3.tradingview.com/external-embedding/embed-widget-events.js",
          {
            colorTheme: "dark",
            isTransparent: true,
            width: "100%",
            height: "100%",
            locale: "fr",
            importanceFilter: "0,1",
            countryFilter: "us,eu,fr,de,cn,jp"
          }
        );
      }
    }

    document.querySelectorAll(".tv-tab").forEach((btn) => {
      btn.addEventListener("click", () => activateTab(btn.dataset.tab));
    });

    function selectSymbol(tvSymbol, label) {
      activateTab("pane-cockpit");
      document.getElementById("active-chart-label").textContent = label + " (" + tvSymbol + ")";
      document.getElementById("active-ta-label").textContent = tvSymbol;

      document.querySelectorAll(".pill").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.tv === tvSymbol);
      });

      mountWidget(
        "tv-chart",
        "https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js",
        {
          autosize: true,
          symbol: tvSymbol,
          interval: "D",
          timezone: "Europe/Paris",
          theme: "dark",
          style: "1",
          locale: "fr",
          backgroundColor: "rgba(7, 17, 31, 1)",
          gridColor: "rgba(250, 204, 21, 0.08)",
          allow_symbol_change: true,
          calendar: false,
          hide_top_toolbar: false,
          hide_side_toolbar: false,
          support_host: "https://www.tradingview.com"
        }
      );

      mountWidget(
        "tv-ta",
        "https://s3.tradingview.com/external-embedding/embed-widget-technical-analysis.js",
        {
          interval: "1D",
          width: "100%",
          isTransparent: true,
          height: "100%",
          symbol: tvSymbol,
          showIntervalTabs: true,
          displayMode: "single",
          locale: "fr",
          colorTheme: "dark"
        }
      );
    }

    const switcher = document.getElementById("switcher");
    ASSETS.forEach((asset) => {
      const btn = document.createElement("button");
      btn.className = "pill";
      btn.dataset.tv = asset.tv;
      let pctHtml = "";
      if (asset.dayPct !== null) {
        const sign = asset.dayPct >= 0 ? "+" : "";
        const cls = asset.dayPct >= 0 ? "pct-pos" : "pct-neg";
        pctHtml = `<span class="${cls}">${sign}${asset.dayPct.toFixed(2)}%</span>`;
      }
      btn.innerHTML = `<span>${asset.name}</span>${pctHtml}`;
      btn.addEventListener("click", () => selectSymbol(asset.tv, asset.name));
      switcher.appendChild(btn);
    });

    document.querySelectorAll(".load-chart-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectSymbol(btn.dataset.tv, btn.dataset.name);
        document.getElementById("pane-cockpit").scrollIntoView({ behavior: "smooth" });
      });
    });

    if (ASSETS.length > 0) {
      const params = new URLSearchParams(window.location.search);
      const requested = params.get("symbol");
      const matched = ASSETS.find((a) => a.tv.toLowerCase() === (requested || "").toLowerCase());
      const initial = matched || ASSETS[0];
      selectSymbol(initial.tv, initial.name);
    }

    // Filtres, recherche et tri instantanés
    let activeAction = "all";
    let activeSector = "all";
    const grid = document.getElementById("cards-grid");
    const searchInput = document.getElementById("search-input");
    const sortSelect = document.getElementById("sort-select");
    const countLbl = document.getElementById("count-lbl");

    function applyFiltersAndSort() {
      const q = searchInput.value.trim().toLowerCase();
      const cards = Array.from(grid.querySelectorAll(".card"));
      const mode = sortSelect.value;

      cards.sort((a, b) => {
        if (mode === "day-desc") return parseFloat(b.dataset.daypct) - parseFloat(a.dataset.daypct);
        if (mode === "day-asc") return parseFloat(a.dataset.daypct) - parseFloat(b.dataset.daypct);
        if (mode === "rsi-asc") return parseFloat(a.dataset.rsi) - parseFloat(b.dataset.rsi);
        if (mode === "rsi-desc") return parseFloat(b.dataset.rsi) - parseFloat(a.dataset.rsi);
        return parseInt(a.dataset.index, 10) - parseInt(b.dataset.index, 10);
      });

      let visible = 0;
      cards.forEach((card) => {
        const matchAction = activeAction === "all" || card.dataset.action === activeAction;
        const matchSector = activeSector === "all" || card.dataset.sector === activeSector;
        const matchQuery = !q || card.dataset.name.includes(q);
        const show = matchAction && matchSector && matchQuery;
        card.classList.toggle("hidden", !show);
        if (show) visible++;
        grid.appendChild(card);
      });
      countLbl.textContent = `${visible} / ${cards.length} valeurs`;
    }

    document.querySelectorAll("#action-filters .flt-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeAction = btn.dataset.action;
        document.querySelectorAll("#action-filters .flt-btn").forEach((b) => b.classList.toggle("active", b === btn));
        applyFiltersAndSort();
      });
    });

    document.querySelectorAll("#sector-filters .flt-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSector = btn.dataset.sector;
        document.querySelectorAll("#sector-filters .flt-btn").forEach((b) => b.classList.toggle("active", b === btn));
        applyFiltersAndSort();
      });
    });

    searchInput.addEventListener("input", applyFiltersAndSort);
    sortSelect.addEventListener("change", applyFiltersAndSort);
    applyFiltersAndSort();
  </script>
</body>
</html>
"""

    return (
        template
        .replace("__TICKER_CONFIG__", ticker_config)
        .replace("__UPDATED__", html.escape(updated_str))
        .replace("__THERMO_BAR__", thermo_bar_html)
        .replace("__MACRO_BOX__", macro_box_html)
        .replace("__SECTOR_BTNS__", sector_btns)
        .replace("__CARDS_HTML__", cards_html)
        .replace("__ASSETS_JSON__", assets_json)
    )


def send_email(html_content: str, date_str: str):
    payload = json.dumps({
        "sender": {"name": "Le Wall Street de Théo", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER}],
        "subject": f"📈 Le Wall Street de Théo — {date_str}",
        "htmlContent": html_content,
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=payload,
        headers={
            "accept": "application/json",
            "api-key": BREVO_API_KEY,
            "content-type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req) as resp:
        print("Statut envoi Brevo :", resp.status)


if __name__ == "__main__":
    now = get_paris_now()
    date_str = now.strftime("%d/%m/%Y")
    iso_date = now.strftime("%Y-%m-%d")
    updated_str = now.strftime("%d/%m/%Y à %Hh%M")

    print("Récupération du thermomètre macro, des actualités (macro/géopo/science) et des données quantitatives...")
    thermometer = fetch_macro_thermometer()
    macro_news = fetch_macro_news()
    news_by_company = {
        company: fetch_recent_news(company, cfg)
        for company, cfg in WATCHLIST.items()
    }
    market_data = {
        company: fetch_stock_data(cfg.get("yf", ""), now.date())
        for company, cfg in WATCHLIST.items()
    }

    print("Synthèse quantitative, macro, géopolitique et scientifique par l'IA...")
    ai_result = summarize_all(news_by_company, market_data, macro_news, thermometer)
    market_overview = ai_result["market_overview"]
    macro_highlights = ai_result["macro_highlights"]
    structured_news = ai_result["watchlist"]

    print("Archivage des signaux IA pour le Track Record...")
    record_ai_signals(structured_news, market_data, iso_date)

    print("Génération du Terminal Web Pro (sans données privées)...")
    os.makedirs("site", exist_ok=True)
    terminal_html = build_terminal_html(
        structured_news, market_overview, macro_highlights, thermometer, market_data, updated_str
    )
    with open("site/index.html", "w", encoding="utf-8") as f:
        f.write(terminal_html)

    print("Génération et envoi de l'e-mail privé...")
    newsletter_html = build_newsletter_html(
        structured_news, market_overview, macro_highlights, thermometer, market_data, date_str
    )
    send_email(newsletter_html, date_str)
    print("Terminé avec succès !")
