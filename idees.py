"""Chercheur d'idées du dimanche : quelques entreprises hors de la liste, choisies sur des critères simples.

Données publiques seulement : ni le portefeuille ni l'IA n'interviennent dans le choix.
Pour changer les critères, modifie les nombres ci-dessous.
"""

import html
import re
from datetime import date

import yfinance as yf

from config import format_price
from email_kit import NOTE, TEXT, block
from fetchers import fetch_stock_data
from watchlist_resolver import _category

MIN_CAP = 10_000_000_000     # taille en Bourse
MIN_GROWTH = 10              # croissance du chiffre d'affaires et du bénéfice sur un an, en %
MAX_PE = 35                  # prix payé pour 1 de bénéfice
PLACES = {"États-Unis": ("NMS", "NYQ"), "Europe": ("PAR", "AMS", "BRU")}
PER_PLACE = 2
MAX_TRIES = 8                # fiches détaillées téléchargées au plus par zone


def screen(exchanges: tuple[str, ...]) -> list[dict]:
    from yfinance import EquityQuery  # ici : une panne ne doit pas empêcher le bilan de partir
    query = EquityQuery("and", [
        EquityQuery("is-in", ["exchange", *exchanges]),
        EquityQuery("gte", ["intradaymarketcap", MIN_CAP]),
        EquityQuery("btwn", ["peratio.lasttwelvemonths", 1, MAX_PE]),
        EquityQuery("gte", ["totalrevenues1yrgrowth.lasttwelvemonths", MIN_GROWTH]),
        EquityQuery("gte", ["epsgrowth.lasttwelvemonths", MIN_GROWTH]),
    ])
    result = yf.screen(query, sortField="intradaymarketcap", sortAsc=False, size=100)
    return [q for q in (result or {}).get("quotes") or [] if q.get("symbol")]


def _plain(text) -> str:
    return re.sub(r"[^\w]+", " ", str(text or "").lower()).strip()


def candidates(quotes: list[dict], watchlist: dict[str, dict], turn: int) -> list[dict]:
    """Retire la liste suivie et les doublons, puis commence à un endroit différent chaque semaine."""
    tickers = {str(c.get("yf") or "").upper() for c in watchlist.values()}
    names = [_plain(n) for n in watchlist]
    out, seen = [], set()
    for q in quotes:
        name = _plain(q.get("longName") or q.get("shortName") or q["symbol"])
        if q["symbol"].upper() in tickers or name in seen or any(f" {n} " in f" {name} " for n in names):
            continue
        seen.add(name)
        out.append(q)
    if not out:
        return []
    start = turn * PER_PLACE * 2 % len(out)
    return out[start:] + out[:start]


def pick(quotes: list[dict], watchlist: dict, turn: int, today: date, used_sectors: set[str]) -> list[dict]:
    """Garde les entreprises en tendance haussière que les analystes voient monter, une seule par secteur."""
    ideas = []
    for q in candidates(quotes, watchlist, turn)[:MAX_TRIES]:
        st = fetch_stock_data(q["symbol"], today)
        if not st or not st.get("vs_mm200") or st["vs_mm200"] <= 0 or (st.get("analyst_upside") or 0) <= 0:
            continue
        sector = _category({"quoteType": "EQUITY", "sector": st.get("yahoo_sector"), "industry": st.get("yahoo_industry")}) or "Autres"
        if sector in used_sectors:
            continue
        used_sectors.add(sector)
        ideas.append({"name": q.get("longName") or q.get("shortName") or q["symbol"], "sector": sector, "stock": st})
        if len(ideas) == PER_PLACE:
            break
    return ideas


def find_ideas(watchlist: dict[str, dict], today: date) -> list[dict]:
    turn = today.toordinal() // 7
    ideas, used = [], set()
    for place, exchanges in PLACES.items():
        try:
            quotes = screen(exchanges)
            found = pick(quotes, watchlist, turn, today, used)
        except Exception as e:
            print(f"Chercheur d'idées ({place}) indisponible : {type(e).__name__} {e}")
            continue
        print(f"Chercheur d'idées ({place}) : {len(quotes)} entreprise(s) correspondent, {len(found)} retenue(s).")
        ideas += [{**i, "place": place} for i in found]
    return ideas


def _facts(st: dict) -> str:
    facts = []
    if st.get("rev_growth") is not None:
        facts.append(f"ventes {st['rev_growth']:+.0f}% sur un an")
    if st.get("op_margin") is not None:
        facts.append(f"marge de {st['op_margin']:.0f}%")
    if st.get("forward_pe"):
        facts.append(f"prix : {st['forward_pe']:.0f} fois les bénéfices attendus")
    facts.append(f"{st['three_month_pct']:+.0f}% en 3 mois")
    facts.append(f"objectif moyen des analystes : {st['analyst_upside']:+.0f}%")
    return ", ".join(facts)


def build_ideas_block(ideas: list[dict], for_friend: bool = False) -> str:
    if not ideas:
        return ""
    body = ""
    for i in ideas:
        st = i["stock"]
        body += (
            f'<div style="padding: 8px 0; border-top: 1px solid #1e293b;">'
            f'<strong style="font-size: 14px; color: #f8fafc;">{html.escape(i["name"])}</strong> '
            f'<span style="font-size: 11.5px; color: #94a3b8;">{html.escape(st["ticker"])} • {html.escape(i["sector"])}</span> '
            f'<span style="font-size: 12.5px; font-weight: 700; color: #facc15; white-space: nowrap;">{format_price(st["last_price"])}{html.escape(st["currency"])}</span>'
            f'<div style="{TEXT}">{html.escape(_facts(st)[0].upper() + _facts(st)[1:])}.</div></div>'
        )
    follow = "" if for_friend else " Pour en suivre une, ajoute-la depuis le terminal."
    body += (
        f'<div style="{NOTE}">Critères : plus de {MIN_CAP // 10**9} milliards en Bourse, ventes et bénéfices en hausse d\'au moins {MIN_GROWTH}%, '
        f'prix sous {MAX_PE} fois les bénéfices, cours au-dessus de sa moyenne sur 200 jours. '
        f'Ce sont des pistes à étudier, pas des conseils d\'achat.{follow}</div>'
    )
    return block("🔎 Idées hors de la liste", body)
