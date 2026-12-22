"""Portefeuille privé : lu depuis le secret PORTFOLIO_JSON, affiché uniquement dans l'e-mail.

Format du secret (le PRU est dans la devise de cotation de la valeur) :
{
  "NVIDIA": {"qty": 3, "pru": 150},
  "Amundi MSCI World": {"qty": 10, "pru": 480, "yf": "CW8.PA", "sector": "ETF"}
}
- Une ligne dont le nom est dans la watchlist utilise ses cours et son secteur.
- Une ligne hors watchlist a besoin de "yf" (ticker Yahoo) ; "sector" est facultatif.
- Journal, tout est facultatif : "date" (achat), "pourquoi", "vendre_si" (textes), "stop" et "objectif" (cours).
- L'onglet « Mon portefeuille » du terminal fabrique ce texte tout seul.

Confidentialité : le dépôt est public, donc les journaux GitHub Actions aussi. Aucun nom, ticker ou montant
du portefeuille ne doit être affiché avec print() : on ne journalise que des nombres de lignes, et les
téléchargements liés au portefeuille passent par private_logs().
"""

import contextlib
import json
import logging
import math
import os
from datetime import date, timedelta

from config import CURRENCY_SYMBOLS, close_on_or_before

PORTFOLIO_BENCHMARKS = [("S&P 500", "^GSPC"), ("CAC 40", "^FCHI")]

_SYMBOL_TO_CODE = {sym: code for code, sym in CURRENCY_SYMBOLS.items()}


@contextlib.contextmanager
def private_logs():
    """Coupe print() et les messages de yfinance pendant un traitement qui nommerait une ligne détenue."""
    previous = logging.root.manager.disable
    with open(os.devnull, "w", encoding="utf-8") as sink:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            logging.disable(logging.CRITICAL)
            try:
                yield
            finally:
                logging.disable(previous)


def _number(raw) -> float:
    """Accepte 120.5, "120,5" et "1 200". Vide ou absent = 0."""
    if isinstance(raw, str):
        raw = raw.replace("\u202f", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    val = float(raw or 0)
    if not math.isfinite(val):
        raise ValueError
    return val


def _parse_note(pos: dict) -> dict:
    note = {key: str(pos.get(key) or "").strip()[:400] for key in ("date", "pourquoi", "vendre_si")}
    for key in ("stop", "objectif"):
        try:
            note[key] = max(_number(pos.get(key)), 0.0)
        except (TypeError, ValueError):
            note[key] = 0.0
    return note


def parse_portfolio(raw: str) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError as e:
        print(f"Secret PORTFOLIO_JSON invalide (bloc ignoré) : {e}")
        return []
    if not isinstance(data, dict):
        print("Secret PORTFOLIO_JSON invalide : un objet {\"Nom\": {\"qty\": ..., \"pru\": ...}} est attendu.")
        return []

    positions = []
    unreadable = 0
    for name, pos in data.items():
        if not isinstance(pos, dict):
            continue
        try:
            qty = _number(pos.get("qty"))
            pru = _number(pos.get("pru"))
        except (TypeError, ValueError):
            unreadable += 1
            continue
        if qty <= 0 or pru <= 0:
            continue
        positions.append({
            "name": str(name),
            "qty": qty,
            "pru": pru,
            "yf": str(pos.get("yf", "") or "").strip(),
            "sector": str(pos.get("sector", "") or "").strip(),
            "note": _parse_note(pos),
        })
    if unreadable:
        print(f"Portefeuille : {unreadable} ligne(s) ignorée(s), qty ou pru illisible.")
    return positions


def currency_code(stock: dict) -> str:
    code = stock.get("currency_code")
    if code:
        return code
    sym = stock.get("currency", "")
    if sym in _SYMBOL_TO_CODE:
        return _SYMBOL_TO_CODE[sym]
    return sym.strip() or "USD"


def _to_eur(amount: float, code: str, fx: dict[str, float]) -> float | None:
    if code == "GBp":  # Londres cote souvent en pence
        rate = fx.get("GBP")
        return amount / 100 / rate if rate else None
    rate = fx.get(code)
    return amount / rate if rate else None


def resolve_positions(positions: list[dict], market_data: dict, extra_data: dict, watchlist: dict) -> tuple[list[dict], list[str]]:
    """Associe chaque ligne à ses cours. Renvoie (lignes trouvées, noms sans cours)."""
    md_lookup = {k.strip().lower(): (k, v) for k, v in market_data.items()}
    wl_lookup = {k.strip().lower(): v for k, v in watchlist.items()}
    resolved, missing = [], []
    for pos in positions:
        key = pos["name"].strip().lower()
        _, stock = md_lookup.get(key, (None, None))
        if not stock and pos["yf"]:
            stock = extra_data.get(pos["yf"])
        if not stock or not stock.get("last_price"):
            missing.append(pos["name"])
            continue
        sector = pos["sector"] or wl_lookup.get(key, {}).get("sector") or "Autres"
        resolved.append({**pos, "stock": stock, "sector": sector})
    return resolved, missing


def compute_portfolio(
    positions: list[dict],
    market_data: dict,
    extra_data: dict,
    watchlist: dict,
    fx: dict[str, float],
    benchmarks: dict[str, dict],
) -> dict | None:
    resolved, missing = resolve_positions(positions, market_data, extra_data, watchlist)
    lines = []
    for pos in resolved:
        st = pos["stock"]
        code = currency_code(st)
        price = st["last_price"]
        value = pos["qty"] * price
        cost = pos["qty"] * pos["pru"]
        value_eur = _to_eur(value, code, fx)
        cost_eur = _to_eur(cost, code, fx)
        if value_eur is None or cost_eur is None:
            missing.append(f"{pos['name']} (taux {code} indisponible)")
            continue
        day_pct = st.get("day_pct") or 0.0
        lines.append({
            "name": pos["name"],
            "sector": pos["sector"],
            "qty": pos["qty"],
            "pru": pos["pru"],
            "price": price,
            "currency": st.get("currency", ""),
            "code": code,
            "note": pos["note"],
            "value_eur": value_eur,
            "cost_eur": cost_eur,
            "pnl_eur": value_eur - cost_eur,
            "pnl_pct": (price / pos["pru"] - 1) * 100,
            "day_pct": day_pct,
            "day_eur": value_eur * day_pct / (100 + day_pct),
            "month_pct": st.get("month_pct"),
            "stale": st.get("stale"),
        })

    if not lines:
        if missing:
            print(f"Portefeuille : aucune des {len(missing)} ligne(s) n'a pu être valorisée.")
        return None

    total = sum(l["value_eur"] for l in lines)
    cost = sum(l["cost_eur"] for l in lines)
    day_eur = sum(l["day_eur"] for l in lines)
    for l in lines:
        l["weight"] = l["value_eur"] / total * 100
    lines.sort(key=lambda l: l["value_eur"], reverse=True)

    sectors: dict[str, float] = {}
    for l in lines:
        sectors[l["sector"]] = sectors.get(l["sector"], 0.0) + l["weight"]

    month_lines = [l for l in lines if l["month_pct"] is not None and math.isfinite(l["month_pct"])]
    month_w = sum(l["weight"] for l in month_lines)
    month_pct = sum(l["month_pct"] * l["weight"] for l in month_lines) / month_w if month_w else None

    if missing:
        print(f"Portefeuille : {len(missing)} ligne(s) non valorisée(s), détail dans l'e-mail.")
    return {
        "lines": lines,
        "total_eur": total,
        "cost_eur": cost,
        "pnl_eur": total - cost,
        "pnl_pct": (total / cost - 1) * 100 if cost else 0.0,
        "day_eur": day_eur,
        "day_pct": day_eur / (total - day_eur) * 100 if total != day_eur else 0.0,
        "month_pct": month_pct,
        "sectors": sorted(sectors.items(), key=lambda kv: kv[1], reverse=True),
        "benchmarks": benchmarks,
        "missing": missing,
    }


def benchmark_perf(points: list[tuple]) -> dict | None:
    """Variation du jour et sur 1 mois (21 séances) à partir d'une série de clôtures."""
    closes = [p for _, p in points if p and p > 0]
    if len(closes) < 2:
        return None
    ref = closes[-22] if len(closes) >= 22 else closes[0]
    return {
        "day_pct": (closes[-1] / closes[-2] - 1) * 100,
        "month_pct": (closes[-1] / ref - 1) * 100,
    }


def week_pct(points: list[tuple], monday: date) -> float | None:
    """Variation depuis la dernière clôture d'avant ce lundi ; None s'il n'y a eu aucune séance depuis."""
    ref = close_on_or_before(points, monday - timedelta(days=1))
    if not ref or points[-1][0] < monday:
        return None
    return (points[-1][1] / ref - 1) * 100


def week_pct_in_eur(points: list[tuple], fx_points: list[tuple], monday: date) -> float | None:
    """Même chose, vue par un investisseur en euros (fx_points : combien de devise pour 1 €)."""
    local = week_pct(points, monday)
    fx_ref = close_on_or_before(fx_points, monday - timedelta(days=1))
    if local is None or not fx_ref:
        return None
    return ((1 + local / 100) * fx_ref / fx_points[-1][1] - 1) * 100


def compute_weekly_portfolio(
    positions: list[dict],
    quotes_by_name: dict[str, dict],
    extra_quotes: dict[str, dict],
    watchlist: dict,
    fx_series: dict[str, list[tuple]],
    monday: date,
) -> dict | None:
    """Portefeuille du bilan du dimanche : valeur actuelle et évolution depuis la clôture du vendredi précédent.

    L'évolution est en euros, change compris, sur les quantités actuelles (un achat fait cette semaine
    est donc compté comme s'il datait d'avant).
    """
    def as_stock(quote: dict) -> dict:
        last_day, last_price = quote["points"][-1]
        return {
            "last_price": last_price,
            "currency": quote["currency"],
            "currency_code": quote["currency_code"],
            "points": quote["points"],
            "stale": last_day.strftime("%d/%m") if last_day < monday else None,
        }

    market = {name: as_stock(q) for name, q in quotes_by_name.items()}
    extra = {ticker: as_stock(q) for ticker, q in extra_quotes.items()}
    before = monday - timedelta(days=1)
    fx_now, fx_ref = {"EUR": 1.0}, {"EUR": 1.0}
    for code, pts in fx_series.items():
        if pts:
            fx_now[code] = pts[-1][1]
            fx_ref[code] = close_on_or_before(pts, before) or pts[0][1]

    summary = compute_portfolio(positions, market, extra, watchlist, fx_now, {})
    if not summary:
        return None

    resolved, _ = resolve_positions(positions, market, extra, watchlist)
    by_name = {p["name"]: p for p in resolved}
    for line in summary["lines"]:
        pos = by_name[line["name"]]
        stock, code = pos["stock"], currency_code(pos["stock"])
        ref_price = close_on_or_before(stock["points"], before) or stock["points"][0][1]
        start_eur = _to_eur(pos["qty"] * ref_price, code, fx_ref)
        same_fx_eur = _to_eur(pos["qty"] * stock["last_price"], code, fx_ref)
        line["week_pct"] = (stock["last_price"] / ref_price - 1) * 100
        line["week_eur"] = line["value_eur"] - start_eur
        line["week_fx_eur"] = line["value_eur"] - same_fx_eur

    summary["week_eur"] = sum(l["week_eur"] for l in summary["lines"])
    summary["week_fx_eur"] = sum(l["week_fx_eur"] for l in summary["lines"])
    start = summary["total_eur"] - summary["week_eur"]
    summary["week_pct"] = summary["week_eur"] / start * 100 if start else 0.0
    summary["lines"].sort(key=lambda l: l["week_eur"], reverse=True)  # ce qui a porté, puis ce qui a pesé
    return summary
