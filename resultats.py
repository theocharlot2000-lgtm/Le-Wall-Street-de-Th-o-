"""Fiches résultats (données publiques) : ce que le marché attend avant une publication, le verdict après."""

import html
import math
from datetime import date, datetime, timedelta

import yfinance as yf

from config import format_price, safe_float
from email_kit import NOTE, TEXT, block

FOLLOW_DAYS = 4        # une publication reste affichée quelques jours, le temps que le cours réagisse
CLOSE_HOUR = 16        # annonce à partir de cette heure (heure de la Bourse) : le cours réagit le lendemain
FLAT_SURPRISE = 1.0    # à moins de 1 % d'écart, on dit « conforme »


# --- Données ---------------------------------------------------------------------------

def update_watch(market_data: dict, prev_cache: dict, today: date) -> None:
    """Note la date de publication de chaque valeur concernée, et la garde quelques jours après."""
    previous = prev_cache.get("market_data") or {}
    for name, st in market_data.items():
        if not st:
            continue
        day = st.get("earnings_date") or (previous.get(name) or {}).get("earnings_watch")
        try:
            keep = day and -FOLLOW_DAYS <= (date.fromisoformat(day) - today).days <= 7
        except (TypeError, ValueError):
            keep = False
        st["earnings_watch"] = day if keep else None


def reaction_pct(closes: list[tuple[date, float]], when: datetime) -> float | None:
    """Variation du cours provoquée par l'annonce. `when` est à l'heure de la Bourse ; minuit = heure inconnue."""
    day = when.date()
    unknown = when.hour == 0
    after_close = when.hour >= CLOSE_HOUR
    before = [p for d, p in closes if (d <= day if after_close else d < day)]
    after = [p for d, p in closes if (d > day if after_close or unknown else d >= day)]
    if not before or not after:
        return None
    return round((after[0] / before[-1] - 1) * 100, 1)


def parse_history(rows: list[tuple], closes: list[tuple[date, float]], tz=None) -> list[dict]:
    """rows : (date et heure, attendu, publié, surprise %), telles que données par Yahoo. Plus récent d'abord."""
    out, seen = [], set()
    for when, expected, actual, surprise in rows:
        expected, actual, surprise = safe_float(expected), safe_float(actual), safe_float(surprise)
        if actual is None or when.date() in seen:
            continue
        seen.add(when.date())
        if surprise is None and expected:
            surprise = (actual - expected) / abs(expected) * 100
        local = when.astimezone(tz) if tz and when.tzinfo and when.hour else when
        out.append({
            "date": when.date().isoformat(),
            "expected": expected,
            "actual": actual,
            "surprise": round(surprise, 1) if surprise is not None else None,
            "reaction": reaction_pct(closes, local),
        })
    out.sort(key=lambda r: r["date"], reverse=True)
    return out


def build_sheet(day: str, calendar: dict, history: list[dict], today: date) -> dict | None:
    recent = history[0] if history and 0 <= (today - date.fromisoformat(history[0]["date"])).days <= FOLLOW_DAYS else None
    if recent:
        return {"state": "after", **recent, "past": history[1:5]}
    if date.fromisoformat(day) < today:
        return None  # date passée, mais Yahoo n'a pas encore les chiffres
    return {
        "state": "before",
        "date": day,
        "estimate": bool(calendar.get("Is Earnings Date Estimate")),
        "eps": safe_float(calendar.get("Earnings Average")),
        "revenue": safe_float(calendar.get("Revenue Average")),
        "past": history[:4],
    }


def fetch_sheet(ticker: str, day: str, today: date) -> dict | None:
    t = yf.Ticker(ticker)
    try:
        calendar = t.calendar or {}
    except Exception:
        calendar = {}
    history = []
    try:
        df = t.get_earnings_dates(limit=12)
        if df is not None and len(df):
            hist = t.history(period="2y", interval="1d")["Close"].dropna()
            closes = [(d.date(), float(p)) for d, p in hist.items() if math.isfinite(float(p))]
            rows = [(ts.to_pydatetime(), r.get("EPS Estimate"), r.get("Reported EPS"), r.get("Surprise(%)")) for ts, r in df.iterrows()]
            history = parse_history(rows, closes, getattr(hist.index, "tz", None))
    except Exception as e:
        print(f"Historique des résultats indisponible pour {ticker} : {type(e).__name__}")
    return build_sheet(day, calendar if isinstance(calendar, dict) else {}, history, today)


def attach_sheets(market_data: dict, today: date) -> int:
    count = 0
    for st in market_data.values():
        if not st:
            continue
        st["earnings_sheet"] = None
        if st.get("earnings_watch"):
            try:
                st["earnings_sheet"] = fetch_sheet(st["ticker"], st["earnings_watch"], today)
            except Exception as e:
                print(f"Fiche résultats indisponible pour {st['ticker']} : {type(e).__name__}")
            count += bool(st["earnings_sheet"])
    return count


# --- Textes ----------------------------------------------------------------------------

def _big(val: float) -> str:
    for size, unit in ((1e9, "Md"), (1e6, "M")):
        if abs(val) >= size:
            return f"{format_price(val / size, 1)} {unit}"
    return format_price(val, 0)


def _day(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d/%m")


def _past_text(past: list[dict]) -> str:
    known = [p for p in past if p["surprise"] is not None]
    parts = []
    if known:
        beats = sum(p["surprise"] >= FLAT_SURPRISE for p in known)
        parts.append(f"mieux que prévu {beats} fois sur {len(known)}")
    moves = [p["reaction"] for p in past if p["reaction"] is not None]
    if moves:
        parts.append("réaction du cours : " + ", ".join(f"{m:+.1f}%" for m in moves))
    return " ; ".join(parts)


def sheet_lines(sheet: dict, stock: dict) -> tuple[str, list[str]]:
    """(titre, phrases) en texte simple, pour l'e-mail et la carte du terminal."""
    unit = stock.get("financial_currency") or ""
    past = _past_text(sheet["past"])
    lines = []
    if sheet["state"] == "before":
        title = f"Résultats le {_day(sheet['date'])}" + (" (date estimée)" if sheet["estimate"] else "")
        expected = []
        if sheet["eps"] is not None:
            expected.append(f"bénéfice par action de {format_price(sheet['eps'])}")
        if sheet["revenue"]:
            expected.append(f"chiffre d'affaires de {_big(sheet['revenue'])} {unit}".strip())
        lines.append("Le marché attend : " + " et ".join(expected) + "." if expected else "Yahoo ne donne pas de prévision.")
        if past:
            lines.append(f"Avant ({len(sheet['past'])} publication{'s' if len(sheet['past']) > 1 else ''}) : {past}.")
        return title, lines

    s = sheet["surprise"]
    verdict = "publiés" if s is None else "conformes aux attentes" if abs(s) < FLAT_SURPRISE else "meilleurs que prévu" if s > 0 else "moins bons que prévu"
    title = f"Résultats du {_day(sheet['date'])} : {verdict}"
    text = f"Bénéfice par action : {format_price(sheet['actual'])}"
    if sheet["expected"] is not None:
        text += f", contre {format_price(sheet['expected'])} attendu"
    if s is not None:
        text += f" ({s:+.0f}%)"
    lines.append(text + ".")
    if sheet["reaction"] is not None:
        lines.append(f"Réaction du cours : {sheet['reaction']:+.1f}%.")
    else:
        lines.append("Le cours n'a pas encore réagi.")
    if past:
        lines.append(f"Avant ({len(sheet['past'])} publication{'s' if len(sheet['past']) > 1 else ''}) : {past}.")
    return title, lines


def _color(sheet: dict) -> str:
    if sheet["state"] == "before" or sheet["surprise"] is None or abs(sheet["surprise"]) < FLAT_SURPRISE:
        return "#e9d5ff"
    return "#4ade80" if sheet["surprise"] > 0 else "#f87171"


def build_results_block(market_data: dict) -> str:
    rows = [(name, st) for name, st in market_data.items() if st and st.get("earnings_sheet")]
    if not rows:
        return ""
    rows.sort(key=lambda r: (r[1]["earnings_sheet"]["state"] != "after", r[1]["earnings_sheet"]["date"]))
    body = ""
    for name, st in rows:
        title, lines = sheet_lines(st["earnings_sheet"], st)
        body += (
            f'<div style="padding: 8px 0; border-top: 1px solid #1e293b;">'
            f'<strong style="font-size: 14px; color: #f8fafc;">{html.escape(name)}</strong> '
            f'<span style="font-size: 12.5px; font-weight: 700; color: {_color(st["earnings_sheet"])};">{html.escape(title)}</span>'
            f'<div style="{TEXT}">{html.escape(" ".join(lines))}</div></div>'
        )
    body += f'<div style="{NOTE}">De bons résultats ne font pas toujours monter le cours : le marché regarde surtout les prévisions de l\'entreprise.</div>'
    return block("📊 Fiches résultats", body, "#a855f7")


def card_html(stock: dict | None) -> str:
    sheet = (stock or {}).get("earnings_sheet")
    if not sheet:
        return ""
    title, lines = sheet_lines(sheet, stock)
    return f'<div class="earn-sheet"><b style="color: {_color(sheet)};">📊 {html.escape(title)}</b><br>{html.escape(" ".join(lines))}</div>'
