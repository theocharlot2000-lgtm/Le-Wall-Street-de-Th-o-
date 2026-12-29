import math
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import feedparser
import yfinance as yf

from config import (
    CURRENCY_SYMBOLS,
    MACRO_BENCHMARKS,
    RADAR_VOICES,
    WATCHLIST,
    clean_snippet,
    format_price,
    safe_float,
)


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
    is_crypto = "crypto" in str(cfg.get("sector", "")).lower() or str(cfg.get("yf", "")).upper().endswith("-USD")
    fr_kw = "(crypto OR cours OR blockchain OR ETF OR analyse OR marché)" if is_crypto else "(bourse OR action OR investissement OR résultats OR contrat OR analyse)"
    en_kw = "(crypto OR price OR ETF OR blockchain OR market OR regulation)" if is_crypto else "(stock OR shares OR earnings OR contract OR guidance OR analyst)"

    feeds_to_fetch = []
    if lang in ("fr", "both"):
        q_fr = quote(f'"{company}" {fr_kw}')
        feeds_to_fetch.append((
            f"https://news.google.com/rss/search?q={q_fr}&hl=fr&gl=FR&ceid=FR:fr",
            5 if lang == "both" else 8,
        ))
    if lang in ("en", "both"):
        q_en = quote(f'"{company}" {en_kw}')
        feeds_to_fetch.append((
            f"https://news.google.com/rss/search?q={q_en}&hl=en-US&gl=US&ceid=US:en",
            5 if lang == "both" else 8,
        ))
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


def fetch_radar_x_news(hours: int = 36) -> dict[str, list[dict]]:
    per_person = max(3, min(6, 48 // max(1, len(RADAR_VOICES))))  # beaucoup de monde : moins d'articles chacun
    return {
        who: _collect_topic_feeds(queries, hours=hours, max_items=per_person)
        for who, queries in RADAR_VOICES.items()
    }


def fetch_macro_thermometer() -> list[dict]:
    results = []
    for b in MACRO_BENCHMARKS:
        try:
            hist = yf.Ticker(b["yf"]).history(period="1mo", interval="1d")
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
                "date": closes.index[-1].strftime("%Y-%m-%d"),
                "series": [round(float(v), 4) for v in closes],  # un mois, pour le petit graphique
                "days": [d.strftime("%Y-%m-%d") for d in closes.index],
            })
        except Exception as e:
            print(f"Thermomètre macro ({b['label']}) indisponible : {e}")
    return results


EVENTS_DAYS_AHEAD = 120  # onglet « Rendez-vous »


def extract_next_earnings(ticker_obj, today: date, days_ahead: int = 7) -> date | None:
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
                return d
    except Exception:
        pass
    return None


def extract_recent_insiders(ticker_obj, today: date, days: int = 60) -> str | None:
    try:
        df = ticker_obj.insider_transactions
        if df is None or getattr(df, "empty", True):
            return None
        cutoff = today - timedelta(days=days)
        buys = 0
        sales = 0
        for _, row in df.head(25).iterrows():
            raw_date = row.get("Start Date")
            if raw_date is not None:
                if hasattr(raw_date, "date"):
                    tx_date = raw_date.date()
                elif isinstance(raw_date, str):
                    try:
                        tx_date = date.fromisoformat(raw_date[:10])
                    except Exception:
                        tx_date = None
                else:
                    tx_date = None
                if tx_date and tx_date < cutoff:
                    continue

            desc = f"{row.get('Transaction', '')} {row.get('Text', '')}".lower()
            if "purchase" in desc or "buy" in desc:
                buys += 1
            elif "sale" in desc or "sell" in desc:
                sales += 1

        if buys == 0 and sales == 0:
            return None
        parts = []
        if buys:
            parts.append(f"{buys} achat{'s' if buys > 1 else ''}")
        if sales:
            parts.append(f"{sales} vente{'s' if sales > 1 else ''}")
        return f"{' / '.join(parts)} ({days}j)"
    except Exception:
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
        series_1y = [
            {"d": d.strftime("%Y-%m-%d"), "p": round(float(p), 2)}
            for d, p in zip(closes.index, closes.values)
            if math.isfinite(float(p))
        ]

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

        # RSI 14 jours (Wilder)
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

        # Moyennes mobiles MM50 / MM200 & croisement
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

        info = {}
        is_index = ticker.startswith("^")
        if not is_index:
            try:
                info = t.info or {}
            except Exception:
                info = {}

        currency = ""
        currency_code = ""
        if not is_index:
            cur_code = info.get("currency", "")
            if cur_code:
                currency = CURRENCY_SYMBOLS.get(cur_code, f" {cur_code}")
                currency_code = cur_code
            else:
                currency = " €" if ticker.endswith((".PA", ".AS")) else " $"
                currency_code = "EUR" if ticker.endswith((".PA", ".AS")) else "USD"

        forward_pe = safe_float(info.get("forwardPE"))
        if forward_pe is not None:
            forward_pe = round(forward_pe, 1) if 0 < forward_pe < 500 else None

        op_margin = safe_float(info.get("operatingMargins"))
        if op_margin is not None:
            op_margin = round(op_margin * 100, 1)

        rev_growth = safe_float(info.get("revenueGrowth"))
        if rev_growth is not None:
            rev_growth = round(rev_growth * 100, 1)

        target_mean = safe_float(info.get("targetMeanPrice"))
        analyst_upside = None
        if target_mean is not None and target_mean > 0 and last_price > 0:
            upside = ((target_mean - last_price) / last_price) * 100
            if -80 <= upside <= 250:
                analyst_upside = round(upside, 1)
                target_mean = round(target_mean, 2)
            else:
                target_mean = None

        beta = safe_float(info.get("beta"))
        if beta is not None:
            beta = round(beta, 2) if -5 <= beta <= 10 else None

        short_pct = safe_float(info.get("shortPercentOfFloat"))
        if short_pct is not None:
            if 0 < short_pct <= 1.0:
                short_pct = round(short_pct * 100, 1)
            elif 1.0 < short_pct < 100.0:
                short_pct = round(short_pct, 1)
            else:
                short_pct = None

        earnings_day = None if is_index else extract_next_earnings(t, today, days_ahead=7)
        events = []
        if not is_index:
            try:
                events = extract_upcoming_events(t.calendar, today, today + timedelta(days=EVENTS_DAYS_AHEAD))
            except Exception as e:
                print(f"Calendrier indisponible pour {ticker} ({type(e).__name__}).")
        insiders_60d = None if is_index else extract_recent_insiders(t, today, days=60)

        return {
            "ticker": ticker,
            "dates": dates,
            "prices": prices,
            "series_1y": series_1y,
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
            "forward_pe": forward_pe,
            "op_margin": op_margin,
            "rev_growth": rev_growth,
            "target_mean": target_mean,
            "analyst_upside": analyst_upside,
            "beta": beta,
            "short_pct": short_pct,
            "insiders_60d": insiders_60d,
            "alpha_1m": None,
            "alpha_3m": None,
            "earnings_soon": earnings_day.strftime("%d/%m") if earnings_day else None,
            "earnings_date": earnings_day.isoformat() if earnings_day else None,
            "events": [
                {**ev, "date": ev["date"].isoformat(), "range": [d.isoformat() for d in ev["range"]] if ev["range"] else None}
                for ev in events
            ],
            "financial_currency": info.get("financialCurrency") or currency_code,
            "yahoo_sector": info.get("sector") or "",
            "country": info.get("country") or "",
            "yahoo_industry": info.get("industry") or "",
            "currency": currency,
            "currency_code": currency_code,
        }
    except Exception as e:
        print(f"Impossible de récupérer le cours pour {ticker} : {e}")
        return None


def enrich_relative_strength(market_data: dict) -> None:
    spx = market_data.get("S&P 500")
    if not spx:
        return
    for name, st in market_data.items():
        if not st or name == "S&P 500":
            continue
        st["alpha_1m"] = round(st["month_pct"] - spx["month_pct"], 2)
        st["alpha_3m"] = round(st["three_month_pct"] - spx["three_month_pct"], 2)


def compute_sector_pulse(market_data: dict) -> list[dict]:
    buckets: dict[str, list[dict]] = {}
    for name, cfg in WATCHLIST.items():
        st = market_data.get(name)
        if not st:
            continue
        sec = cfg.get("sector", "Autres")
        buckets.setdefault(sec, []).append(st)

    pulse = []
    for sec, stocks in buckets.items():
        avg_day = sum(s["day_pct"] for s in stocks) / len(stocks)
        avg_1m = sum(s["month_pct"] for s in stocks) / len(stocks)
        pulse.append({
            "sector": sec,
            "count": len(stocks),
            "day_pct": round(avg_day, 2),
            "month_pct": round(avg_1m, 2),
        })
    pulse.sort(key=lambda x: x["day_pct"], reverse=True)
    return pulse


def fetch_close_series(ticker: str) -> list[tuple[date, float]]:
    """Clôtures sur 1 an, pour suivre les signaux d'une valeur sortie de la watchlist (et le S&P 500)."""
    try:
        closes = yf.Ticker(ticker).history(period="1y", interval="1d")["Close"].dropna()
        return [(d.date(), float(p)) for d, p in closes.items() if math.isfinite(float(p))]
    except Exception as e:
        print(f"Historique indisponible pour {ticker} : {e}")
        return []


def fetch_fx_to_eur(codes: set[str]) -> dict[str, float]:
    """Combien d'unités de chaque devise vaut 1 € (ex : USD -> 1,08). EUR vaut toujours 1."""
    rates = {"EUR": 1.0}
    for code in sorted(c for c in codes if c and c != "EUR"):
        pts = fetch_close_series(f"EUR{code}=X")
        if pts:
            rates[code] = pts[-1][1]
        else:
            print(f"Taux de change EUR/{code} indisponible : lignes en {code} exclues du total.")
    return rates


def _as_date(raw) -> date | None:
    if isinstance(raw, datetime):
        return raw.date()
    return raw if isinstance(raw, date) else None


def extract_upcoming_events(calendar: dict | None, start: date, end: date) -> list[dict]:
    """Résultats et dividendes entre deux dates, à partir du calendrier Yahoo d'une valeur.

    Pour les résultats, Yahoo donne une date ou une fourchette (deux dates), parfois estimée.
    """
    if not isinstance(calendar, dict):
        return []
    events = []

    raw = calendar.get("Earnings Date")
    raw = raw if isinstance(raw, (list, tuple)) else [raw]
    days = sorted(d for d in map(_as_date, raw) if d)
    if days and days[0] <= end and days[-1] >= start:
        events.append({
            "kind": "earnings",
            "date": max(days[0], start),
            "range": (days[0], days[-1]) if days[0] != days[-1] else None,
            "estimate": bool(calendar.get("Is Earnings Date Estimate")),
        })

    for key, kind in (("Ex-Dividend Date", "ex_dividend"), ("Dividend Date", "dividend")):
        day = _as_date(calendar.get(key))
        if day and start <= day <= end:
            events.append({"kind": kind, "date": day, "range": None, "estimate": False})
    return events


def fetch_weekly_quote(ticker: str, start: date, end: date) -> dict | None:
    """Pour le bilan du dimanche : clôtures sur 1 an, devise, résultats et dividendes à venir."""
    try:
        t = yf.Ticker(ticker)
        hist = t.history(period="1y", interval="1d")
        closes = hist["Close"].dropna()
        paid = hist["Dividends"].dropna() if "Dividends" in hist else {}
        points = [(d.date(), float(p)) for d, p in closes.items() if math.isfinite(float(p)) and p > 0]
    except Exception as e:
        print(f"Cours hebdo indisponibles pour {ticker} : {e}")
        return None
    if len(points) < 2:
        return None

    code, asset_type, calendar = "", "INDEX", {}
    if not ticker.startswith("^"):
        try:
            meta = t.history_metadata or {}
        except Exception:
            meta = {}
        code = meta.get("currency") or ("EUR" if ticker.endswith((".PA", ".AS")) else "USD")
        asset_type = meta.get("instrumentType") or "EQUITY"
        try:
            calendar = t.calendar or {}
        except Exception as e:
            print(f"Calendrier indisponible pour {ticker} : {type(e).__name__}")

    return {
        "ticker": ticker,
        "points": points,
        "currency": CURRENCY_SYMBOLS.get(code, f" {code}") if code else "",
        "currency_code": code,
        "events": extract_upcoming_events(calendar, start, end),
        # pour les dividendes du portefeuille : ce qui a été versé par action, et les prochaines dates connues
        "dividends": [(d.date(), float(v)) for d, v in paid.items() if math.isfinite(float(v)) and v > 0],
        "dividend_dates": {
            "ex": _as_date(calendar.get("Ex-Dividend Date")),
            "pay": _as_date(calendar.get("Dividend Date")),
        } if isinstance(calendar, dict) else {},
        # Yahoo n'a pas de calendrier pour certaines actions : on le dit au lieu de laisser croire à une semaine vide
        "no_calendar": asset_type == "EQUITY" and not calendar,
    }
