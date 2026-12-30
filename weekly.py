"""Bilan du dimanche soir : semaine écoulée, portefeuille, track record de l'IA et agenda à venir.

Le portefeuille n'apparaît que dans l'e-mail : il n'est ni envoyé à l'IA, ni écrit dans les journaux
(ceux d'un dépôt public sont lisibles par tous).
"""

import html
import json
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import feedparser
from google import genai

from ai_engine import (
    HORIZONS,
    SPX_TICKER,
    call_gemini_json,
    load_signal_history,
    update_signal_outcomes,
    weekly_track_record,
)
from config import (
    GEMINI_API_KEY,
    PORTFOLIO_RAW,
    SEND_EMAILS,
    TERMINAL_URL,
    EMAIL_WATCHLIST,
    WATCHLIST,
    clean_snippet,
    format_price,
    get_paris_now,
)
from email_builder import minify_html, sign_color, signed_eur, stale_mark
from email_kit import CELL, MONO, NOTE, NUM, TH, block, logo
from fetchers import fetch_close_series, fetch_weekly_quote
from idees import build_ideas_block, find_ideas
from mailer import friend_footer, scheduled_friends, send_email, send_to_friends
from portfolio import (
    compute_weekly_portfolio,
    parse_portfolio,
    private_logs,
    week_pct,
    week_pct_in_eur,
)
from suivi import build_dividends_block, build_journal_block, build_risk_block

SENDER_NAME = "Golden Bull Trading"
CAC_TICKER = "^FCHI"
WEEKDAYS = ("Lun.", "Mar.", "Mer.", "Jeu.", "Ven.", "Sam.", "Dim.")


# --- Dates -----------------------------------------------------------------------

def day_label(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]} {d.strftime('%d/%m')}"


def week_start(spx_points: list[tuple], today: date) -> date:
    """Lundi de la semaine commentée : celle de la dernière séance connue du S&P 500."""
    last = spx_points[-1][0] if spx_points else today
    if (today - last).days > 7:
        last = today
    return last - timedelta(days=last.weekday())


def week_title(monday: date, today: date) -> str:
    friday = monday + timedelta(days=4)
    if today <= friday:
        return f"Semaine en cours, depuis le {monday.strftime('%d/%m')} (bilan provisoire)"
    return f"Semaine du {monday.strftime('%d/%m')} au {friday.strftime('%d/%m')}"


# --- Données ---------------------------------------------------------------------

def compute_weekly_performance(watchlist: list[dict], quotes: dict, monday: date) -> tuple[list[dict], list[str]]:
    """Classement de la semaine : dernière clôture contre dernière clôture d'avant lundi.
    (Plus juste que « 5 séances » les semaines avec un jour férié.)"""
    perfs, skipped = [], []
    for item in watchlist:
        quote_ = quotes.get(item.get("yf", ""))
        pct = week_pct(quote_["points"], monday) if quote_ else None
        if pct is None:
            skipped.append(item["name"])
            continue
        perfs.append({
            "name": item["name"],
            "sector": item.get("sector", ""),
            "tv": item.get("tv", ""),
            "price": quote_["points"][-1][1],
            "currency": quote_["currency"],
            "week_pct": pct,
        })
    perfs.sort(key=lambda x: x["week_pct"], reverse=True)
    return perfs, skipped


def collect_events(watchlist: list[dict], quotes: dict, positions: list[dict], extra_quotes: dict) -> list[dict]:
    """Résultats et dividendes à venir, watchlist et portefeuille réunis, dans l'ordre des dates."""
    held = {p["name"].strip().lower() for p in positions}
    rows = []
    for item in watchlist:
        for ev in (quotes.get(item.get("yf", "")) or {}).get("events", []):
            rows.append({**ev, "name": item["name"], "held": item["name"].strip().lower() in held, "private": False})
    for pos in positions:
        for ev in (extra_quotes.get(pos["yf"]) or {}).get("events", []):
            rows.append({**ev, "name": pos["name"], "held": True, "private": True})
    rows.sort(key=lambda e: (e["date"], e["name"]))
    return rows


def event_label(ev: dict) -> str:
    if ev["kind"] == "ex_dividend":
        return "Détachement du dividende"
    if ev["kind"] == "dividend":
        return "Versement du dividende"
    if ev["range"]:
        first, last = ev["range"]
        return f"Résultats, entre le {first.strftime('%d/%m')} et le {last.strftime('%d/%m')}"
    return "Résultats (date estimée)" if ev["estimate"] else "Résultats"


def fetch_week_ahead_news() -> list[dict]:
    queries = [
        ('("semaine prochaine" OR "agenda bourse" OR "agenda économique" OR résultats) (bourse OR marchés OR Fed OR BCE OR inflation)', "hl=fr&gl=FR&ceid=FR:fr"),
        ('("week ahead" OR "earnings next week" OR "economic calendar") (stocks OR markets OR Fed OR CPI)', "hl=en-US&gl=US&ceid=US:en"),
        ('(bilan OR semaine) ("Wall Street" OR "CAC 40" OR semi-conducteurs OR taux OR OAT)', "hl=fr&gl=FR&ceid=FR:fr"),
    ]
    cutoff = datetime.now(timezone.utc) - timedelta(days=3)
    seen = set()
    articles = []

    for raw_q, loc in queries:
        url = f"https://news.google.com/rss/search?q={quote(raw_q)}&{loc}"
        feed = feedparser.parse(url)
        for entry in feed.entries[:10]:
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                pub_date = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
                key = entry.title.strip().lower()
                if pub_date >= cutoff and key not in seen:
                    seen.add(key)
                    articles.append({
                        "title": entry.title,
                        "snippet": clean_snippet(getattr(entry, "summary", ""), 220),
                        "link": entry.link,
                    })
    return articles[:22]


def generate_weekly_analysis(perfs: list[dict], events: list[dict], news: list[dict]) -> dict:
    client = genai.Client(api_key=GEMINI_API_KEY)
    # L'IA cite un identifiant court (W3) au lieu de recopier l'URL : moins de tokens, aucun lien inventé.
    links = {}
    tagged_news = []
    for i, art in enumerate(news, start=1):
        links[f"W{i}"] = art.get("link", "")
        tagged_news.append({"id": f"W{i}", **{k: v for k, v in art.items() if k != "link"}})
    payload = {
        "watchlist_week_ranking": [
            {"name": p["name"], "sector": p["sector"], "week_pct": round(p["week_pct"], 2)}
            for p in perfs
        ],
        # Watchlist seulement : rien de ce qui vient du portefeuille ne part vers l'IA.
        "watchlist_events_next_week": [
            {"name": e["name"], "date": day_label(e["date"]), "event": event_label(e)}
            for e in events if not e["private"]
        ],
        "news_and_agenda": tagged_news,
    }

    prompt = f"""
    Tu es un stratégiste de marché senior qui rédige EN FRANÇAIS l'Édition Spéciale Week-end (dimanche soir) pour préparer la semaine boursière.
    À partir du classement hebdomadaire de la watchlist, des résultats et dividendes à venir et des articles d'agenda, produis un JSON strict :

    {{
      "week_recap": "Bilan structuré de la semaine écoulée en 4 phrases (dynamique globale des marchés, secteurs forts/faibles de la watchlist, faits marquants).",
      "macro_agenda": [
        {{
          "timing": "Jour ou période (ex: Mercredi, Semaine, Jeudi)",
          "category": "Banques centrales" | "Macro & Inflation" | "Politique" | "Résultats",
          "event": "Nom clair de l'événement ou publication à surveiller",
          "why": "Pourquoi c'est important pour les marchés et/ou la watchlist en 2 phrases précises.",
          "src": "Identifiant de l'article source tel que fourni dans le champ id (ex: W3), ou vide si issu directement de la watchlist"
        }}
      ],
      "watchlist_focus": "Paragraphe de 3 phrases sur les valeurs de la watchlist à surveiller en priorité la semaine prochaine (résultats imminents, rebonds techniques ou prises de bénéfices potentielles)."
    }}

    Règles :
    - Tout rédiger en français fluide (même si certaines sources sont en anglais).
    - 5 à 6 éléments maximum dans "macro_agenda", triés par importance.
    - N'invente aucune date ni aucun chiffre absent des données fournies.
    - Pour "src", recopie uniquement un identifiant "id" présent dans les données ; n'écris jamais d'URL.

    Données : {json.dumps(payload, ensure_ascii=False)}
    """
    result = call_gemini_json(client, prompt, "Bilan hebdo")
    if not isinstance(result, dict):
        raise ValueError("réponse inattendue de l'IA")
    agenda = [ev for ev in result.get("macro_agenda") or [] if isinstance(ev, dict)]
    for ev in agenda:
        ev["url"] = links.get(str(ev.pop("src", "") or "").strip(), "")
    result["macro_agenda"] = agenda
    return result


# --- Blocs de l'e-mail -----------------------------------------------------------

def _pct(val: float | None, suffix: str = "%", decimals: int = 2) -> str:
    if val is None:
        return '<span style="color: #64748b;">—</span>'
    return f'<span style="color: {sign_color(val)};">{val:+.{decimals}f}{suffix}</span>'


def build_portfolio_block(summary: dict, benchmarks: dict[str, float | None]) -> str:
    def kpi(label: str, main: str, sub: str, color: str) -> str:
        return (
            f'<td width="33%" valign="top" style="padding: 8px 9px; background-color: #07111f; border: 1px solid #1e293b; border-radius: 8px;">'
            f'<div style="font-size: 10px; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.8px;">{label}</div>'
            f'<div style="font-size: 17px; font-weight: 800; color: {color}; {MONO}">{main}</div>'
            f'<div style="font-size: 11px; color: {color}; {MONO}">{sub}</div></td>'
        )

    week_sub = f"{summary['week_pct']:+.2f}%"
    if abs(summary["week_fx_eur"]) >= 1:
        week_sub += f'<br>dont change <span style="white-space: nowrap;">{signed_eur(summary["week_fx_eur"])}</span>'
    kpis = (
        '<table width="100%" cellpadding="0" cellspacing="6" style="margin: 0 -6px;"><tr>'
        + kpi("Valeur totale", f"{format_price(summary['total_eur'], 0)} €", f'investi : <span style="white-space: nowrap;">{format_price(summary["cost_eur"], 0)} €</span>', "#f8fafc")
        + kpi("Cette semaine", signed_eur(summary["week_eur"]), week_sub, sign_color(summary["week_eur"]))
        + kpi("Plus-value latente", signed_eur(summary["pnl_eur"]), f"{summary['pnl_pct']:+.1f}%", sign_color(summary["pnl_eur"]))
        + "</tr></table>"
    )

    rows = [("Ton portefeuille", summary["week_pct"], "800")]
    rows += [(name, pct, "500") for name, pct in benchmarks.items() if pct is not None]
    bench_rows = "".join(
        f'<tr><td style="{CELL} color: #f8fafc; font-weight: {weight};">{html.escape(name)}</td>'
        f'<td align="right" style="{NUM} font-weight: {weight};">{_pct(pct)}</td></tr>'
        for name, pct, weight in rows
    )

    line_rows = "".join(
        f'<tr><td style="{CELL} color: #f8fafc; font-weight: 600;">{html.escape(l["name"])}'
        f'<div style="font-size: 11px; font-weight: 400; color: #94a3b8;">{l["weight"]:.0f}% du total</div>{stale_mark(l)}</td>'
        f'<td align="right" style="{NUM}">{_pct(l["week_pct"])}</td>'
        f'<td align="right" style="{NUM} color: {sign_color(l["week_eur"])}; font-weight: 700;">{signed_eur(l["week_eur"])}</td>'
        f'<td align="right" style="{NUM} color: {sign_color(l["pnl_eur"])};">{signed_eur(l["pnl_eur"])}'
        f'<div style="font-size: 11px;">{l["pnl_pct"]:+.1f}%</div></td></tr>'
        for l in summary["lines"]
    )

    missing = ""
    if summary["missing"]:
        missing = f'<div style="font-size: 11px; color: #fde047; margin-top: 8px;">Non valorisé : {html.escape(", ".join(summary["missing"]))}.</div>'

    body = f"""
    {kpis}
    <table width="100%" cellpadding="0" cellspacing="0" style="margin-top: 10px;">
      <tr><th align="left" style="{TH}">Face aux indices</th><th align="right" style="{TH}">Semaine</th></tr>
      {bench_rows}
    </table>
    <table width="100%" cellpadding="0" cellspacing="0" style="margin-top: 14px;">
      <tr><th align="left" style="{TH}">Ce qui a porté ou pesé</th><th align="right" style="{TH}">Cours</th><th align="right" style="{TH}">Effet en €</th><th align="right" style="{TH}">+/- latente</th></tr>
      {line_rows}
    </table>
    {missing}
    <div style="{NOTE}">Évolution en euros sur tes quantités actuelles, change compris. Un achat ou une vente faits cette semaine ne sont pas pris en compte. Ce bloc n'existe que dans cet e-mail.</div>
    """
    return block("🔒 Mon portefeuille cette semaine", body, accent="#10b981")


def build_track_record_block(tr: dict) -> str:
    def stat_row(label: str, stats: dict | None, sub: str) -> str:
        if not stats:
            return ""
        return (
            f'<tr><td style="{CELL} color: #f8fafc; font-weight: 600;">{label}'
            f'<div style="font-size: 11px; font-weight: 400; color: #94a3b8;">{sub}</div></td>'
            f'<td align="right" style="{NUM} color: #f8fafc;">{stats["win_rate"]:.0f}%'
            f'<div style="font-size: 11px; color: #94a3b8;">{stats["wins"]}/{stats["count"]}</div></td>'
            f'<td align="right" style="{NUM}">{_pct(stats["avg_dir"])}</td>'
            f'<td align="right" style="{NUM}">{_pct(stats["avg_vs_spx"], " pt")}</td></tr>'
        )

    def signals(n: int) -> str:
        return f"{n} signal" if n == 1 else f"{n} signaux"

    rows = ""
    if tr["live"]:
        waiting = tr["emitted"] - tr["live"]["count"]
        sub = f"{signals(tr['emitted'])}, chiffres provisoires" + (f" ({waiting} trop récent{'s' if waiting > 1 else ''} pour être mesuré{'s' if waiting > 1 else ''})" if waiting else "")
        rows += stat_row("Émis cette semaine", tr["live"], sub)
    for key, _, label in HORIZONS:
        rows += stat_row(f"Arrivés à {label} cette semaine", tr["matured"][key], "résultat définitif")
    for key, _, label in HORIZONS:
        rows += stat_row(f"Cumul à {label}", tr["total"][key], "depuis le début")

    table = ""
    if rows:
        table = f"""
        <table width="100%" cellpadding="0" cellspacing="0">
          <tr><th align="left" style="{TH}">Signaux de l'IA</th><th align="right" style="{TH}">Gagnants</th><th align="right" style="{TH}">Perf. moy.</th><th align="right" style="{TH}">vs S&amp;P 500</th></tr>
          {rows}
        </table>
        """

    notes = []
    if not tr["logged"]:
        notes.append("Aucun signal Acheter ou Vendre archivé pour l'instant.")
    elif not tr["emitted"]:
        notes.append("Aucun signal Acheter ou Vendre cette semaine.")
    elif not tr["live"]:
        notes.append(f"{signals(tr['emitted'])} cette semaine, trop récent{'s' if tr['emitted'] > 1 else ''} pour être mesuré{'s' if tr['emitted'] > 1 else ''}.")
    waiting_for = []
    if tr["first_entry"]:
        for key, days, label in (("1s", 7, "1 semaine"), ("1m", 30, "1 mois")):
            if not tr["total"][key]:
                waiting_for.append(f"à {label} vers le {(tr['first_entry'] + timedelta(days=days)).strftime('%d/%m')}")
    if waiting_for:
        notes.append(f"Premiers résultats définitifs : {', '.join(waiting_for)}.")

    def call_line(icon: str, title: str, r: dict | None) -> str:
        if not r:
            return ""
        day = date.fromisoformat(r["date"]).strftime("%d/%m")
        return (
            f'<div style="font-size: 12.5px; color: #cbd5e1; margin-top: 6px;">{icon} {title} : '
            f'<strong style="color: #f8fafc;">{html.escape(r["company"])}</strong>, « {html.escape(r["action"])} » le {day}, '
            f'<strong style="{MONO}">{_pct(r["dir_pct"])}</strong></div>'
        )

    notes_html = "".join(f'<div style="font-size: 12.5px; line-height: 1.5; color: #cbd5e1; margin-top: 8px;">{html.escape(n)}</div>' for n in notes)
    legend = f'<div style="{NOTE}">Vu du côté du signal : une baisse après « Vendre » compte en positif. L\'écart avec le S&amp;P 500 est mesuré sur les mêmes dates.</div>' if rows else ""
    body = (
        table
        + call_line("🏆", "Meilleur signal de la semaine", tr["best"])
        + call_line("⚠️", "Moins bon signal", tr["worst"])
        + notes_html
        + legend
    )
    return block("🎯 Track record de l'IA", body)


def build_calendar_block(events: list[dict], end: date, no_calendar: list[str], yahoo_ok: bool) -> str:
    title = f"📅 Résultats et dividendes d'ici le {end.strftime('%d/%m')}"
    if not yahoo_ok:
        return block(title, '<div style="font-size: 13px; color: #fde047;">Calendrier indisponible : Yahoo Finance n\'a pas répondu.</div>')
    if events:
        rows = "".join(
            f'<tr><td width="78" style="{NUM} color: #facc15;">{day_label(e["date"])}</td>'
            f'<td style="{CELL} color: #f8fafc; font-weight: 600;">{html.escape(e["name"])}{" 💼" if e["held"] else ""}</td>'
            f'<td style="{CELL} color: #cbd5e1;">{html.escape(event_label(e))}</td></tr>'
            for e in events
        )
        body = f'<table width="100%" cellpadding="0" cellspacing="0">{rows}</table>'
    else:
        body = '<div style="font-size: 13px; color: #cbd5e1;">Yahoo n\'annonce aucun résultat ni dividende pour ces valeurs sur cette période.</div>'

    notes = []
    if any(e["held"] for e in events):
        notes.append("💼 = valeur de ton portefeuille.")
    if any(e["kind"] == "ex_dividend" for e in events):
        notes.append("Détachement : pour toucher le dividende, il faut avoir acheté l'action au plus tard la veille.")
    if no_calendar:
        notes.append(f"Calendrier non fourni par Yahoo pour : {', '.join(no_calendar)}.")
    if notes:
        body += f'<div style="{NOTE}">{html.escape(" ".join(notes))}</div>'
    return block(title, body)


def build_podium(perfs: list[dict]) -> str:
    def rows(entries: list[dict]) -> str:
        return "".join(
            f'<tr><td style="padding: 6px 0; border-top: 1px solid #1e293b; font-size: 13px; color: #f8fafc; font-weight: 600;">{html.escape(e["name"])}</td>'
            f'<td align="right" style="padding: 6px 0; border-top: 1px solid #1e293b; font-size: 13px; font-weight: 800; {MONO}">{_pct(e["week_pct"])}</td></tr>'
            for e in entries
        )

    def side(title: str, entries: list[dict], color: str, border: str) -> str:
        return f"""
        <td width="49%" valign="top" style="background-color: #0c1626; border: 1px solid {border}; border-top: 4px solid {color}; border-radius: 10px; padding: 14px 16px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.2px; text-transform: uppercase; color: {color}; {MONO} margin-bottom: 8px;">{title}</div>
          <table width="100%" cellpadding="0" cellspacing="0">{rows(entries)}</table>
        </td>
        """

    if not perfs:
        return ""
    flop = list(reversed(perfs[-3:])) if len(perfs) >= 6 else []
    top_side = side("▲ Top 3 de la semaine", perfs[:3], "#4ade80", "#166534")
    flop_side = side("▼ Flop 3 de la semaine", flop, "#f87171", "#991b1b")
    return f"""
    <tr>
      <td>
        <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 16px;">
          <tr>{top_side}<td width="2%"></td>{flop_side}</tr>
        </table>
      </td>
    </tr>
    """


def build_agenda_block(ai: dict) -> str:
    rows = ""
    for idx, ev in enumerate(ai.get("macro_agenda") or []):
        border_top = "border-top: 1px solid #1e293b;" if idx > 0 else ""
        url = str(ev.get("url") or "").strip()
        link = f' <a href="{html.escape(url, quote=True)}" style="color: #facc15; text-decoration: none; font-weight: 600; font-size: 12px;">Source →</a>' if url else ""
        rows += f"""
        <tr>
          <td style="padding: 10px 0; {border_top}">
            <div style="margin-bottom: 4px;">
              <span style="display: inline-block; background-color: #172554; color: #93c5fd; border: 1px solid #2563eb; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; margin-right: 6px;">{html.escape(str(ev.get('timing') or 'Semaine'))}</span>
              <span style="display: inline-block; background-color: #261f04; color: #fde047; border: 1px solid #ca8a04; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; margin-right: 6px;">{html.escape(str(ev.get('category') or 'Macro'))}</span>
              <strong style="font-size: 14px; color: #f8fafc;">{html.escape(str(ev.get('event') or ''))}</strong>
            </div>
            <div style="font-size: 13px; line-height: 1.55; color: #cbd5e1;">{html.escape(str(ev.get('why') or ''))}{link}</div>
          </td>
        </tr>
        """
    focus = str(ai.get("watchlist_focus") or "")
    if focus:
        rows += f"""
        <tr><td><div style="margin-top: 12px; padding: 10px 12px; background-color: #07111f; border-left: 3px solid #facc15; border-radius: 6px; font-size: 13px; line-height: 1.55; color: #cbd5e1;">
          <strong style="color: #facc15;">Focus Watchlist :</strong> {html.escape(focus)}
        </div></td></tr>
        """
    if not rows:
        return ""
    return block("🗓️ Agenda macro &amp; catalyseurs de la semaine prochaine", f'<table width="100%" cellpadding="0" cellspacing="0">{rows}</table>')


def build_ranking_block(perfs: list[dict], skipped: list[str]) -> str:
    rows = ""
    for p in perfs:
        name = html.escape(p["name"])
        if TERMINAL_URL and p["tv"]:
            link = html.escape(f"{TERMINAL_URL}?symbol={quote(p['tv'])}", quote=True)
            name = f'<a href="{link}" style="color: #f8fafc; text-decoration: none; font-weight: 600;">{name}</a>'
        rows += (
            f'<tr><td style="{CELL} color: #f8fafc;">{name}<div style="font-size: 11px; color: #94a3b8;">{html.escape(p["sector"])}</div></td>'
            f'<td align="right" style="{NUM} color: #facc15;">{format_price(p["price"])}{p["currency"]}</td>'
            f'<td align="right" style="{NUM} font-weight: 800;">{_pct(p["week_pct"])}</td></tr>'
        )
    if rows:
        body = f"""
        <table width="100%" cellpadding="0" cellspacing="0">
          <tr><th align="left" style="{TH}">Valeur</th><th align="right" style="{TH}">Clôture</th><th align="right" style="{TH}">Semaine</th></tr>
          {rows}
        </table>
        """
    else:
        body = '<div style="font-size: 13px; color: #fde047;">Yahoo Finance n\'a renvoyé aucun cours pour cette semaine.</div>'
    if skipped and rows:
        body += f'<div style="{NOTE}">Sans cours Yahoo cette semaine : {html.escape(", ".join(skipped))}.</div>'
    return block("📊 Classement complet de la watchlist", body)


def build_weekly_html(ctx: dict) -> str:
    ai = ctx["ai"]
    cta_html = ""
    if TERMINAL_URL:
        cta_html = f"""
        <div style="margin-top: 14px;">
          <a href="{html.escape(TERMINAL_URL, quote=True)}" style="display: inline-block; background-color: #facc15; color: #071221; text-decoration: none; font-weight: 800; font-size: 13px; padding: 9px 16px; border-radius: 8px;">
            🖥️ Ouvrir Golden Bull Trading →
          </a>
        </div>
        """

    if ai.get("week_recap"):
        recap = block("📝 Ce qu'il s'est passé cette semaine", f'<div style="font-size: 13.5px; line-height: 1.6; color: #e2e8f0;">{html.escape(str(ai["week_recap"]))}</div>')
    else:
        recap = block("📝 Ce qu'il s'est passé cette semaine", '<div style="font-size: 13px; color: #fde047;">Synthèse de l\'IA indisponible aujourd\'hui (Gemini n\'a pas répondu). Le reste du bilan ne dépend pas d\'elle.</div>')

    return f"""
    <!DOCTYPE html>
    <html lang="fr">
      <body style="margin: 0; padding: 0; background-color: #071221; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #071221; background-image: linear-gradient(rgba(250, 204, 21, 0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(250, 204, 21, 0.06) 1px, transparent 1px); background-size: 36px 36px; padding: 28px 12px;">
          <tr>
            <td align="center">
              <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 700px;">
                <tr>
                  <td style="background-color: #0b192c; background-image: linear-gradient(135deg, #1b2845 0%, #091526 60%, #1c1a0a 100%); border: 1.5px solid #facc15; border-top: 5px solid #facc15; border-radius: 12px; padding: 24px; color: #ffffff;">
                    <div style="font-size: 10.5px; font-weight: 800; letter-spacing: 2px; text-transform: uppercase; color: #facc15; {MONO} margin-bottom: 8px;">
                      ÉDITION SPÉCIALE WEEK-END &nbsp;|&nbsp; {ctx["date_str"]}
                    </div>
                    <div style="font-size: 25px; font-weight: 800; color: #ffffff;">
                      {logo(TERMINAL_URL, "🏆")} Bilan de la semaine &amp; Agenda
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 6px;">
                      {html.escape(ctx["week_title"])}
                    </div>
                    {cta_html}
                  </td>
                </tr>
                <tr><td style="height: 16px;"></td></tr>
                {recap}
                {ctx["portfolio_html"]}
                {build_podium(ctx["perfs"])}
                {ctx["calendar_html"]}
                {build_agenda_block(ai)}
                {ctx["ideas_html"]}
                {ctx["track_html"]}
                {build_ranking_block(ctx["perfs"], ctx["skipped"])}
                <tr>
                  <td align="center" style="padding: 16px 8px 4px 8px; font-size: 11.5px; line-height: 1.5; color: #64748b;">
                    Édition Spéciale Week-end • Générée automatiquement par GitHub Actions (Google News, Yahoo Finance &amp; Gemini)<br />
                    {ctx["footer"]}
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """


# --- Assemblage ------------------------------------------------------------------

def prepare_track_record(quotes: dict, spx_points: list[tuple], monday: date, today: date) -> str:
    """Résultats recalculés avec la clôture de vendredi, sans rien enregistrer (le bot du matin s'en charge)."""
    hidden = {cfg.get("yf") for name, cfg in WATCHLIST.items() if name not in EMAIL_WATCHLIST}
    history = [s for s in load_signal_history() if s.get("ticker") not in hidden]
    series = {ticker: q["points"] for ticker, q in quotes.items()}
    series[SPX_TICKER] = spx_points
    pending = {s["ticker"] for s in history if "ret_1m" not in s and s.get("ticker")}
    for ticker in sorted(pending - set(series)):
        series[ticker] = fetch_close_series(ticker)  # valeur sortie de la watchlist
    update_signal_outcomes(history, series, today)
    return build_track_record_block(weekly_track_record(history, series, monday, today))


def fetch_private_quotes(positions: list[dict], start: date, end: date) -> dict:
    """Cours des lignes détenues mais absentes de la watchlist."""
    known = {name.strip().lower() for name in WATCHLIST}
    quotes = {}
    with private_logs():
        for pos in positions:
            if pos["yf"] and pos["yf"] not in quotes and pos["name"].strip().lower() not in known:
                quote_ = fetch_weekly_quote(pos["yf"], start, end)
                if quote_:
                    quotes[pos["yf"]] = quote_
    return quotes


def prepare_portfolio(positions: list[dict], quotes: dict, extra_quotes: dict, spx_points: list[tuple], monday: date, today: date) -> str:
    if not positions:
        return ""
    quotes_by_name = {name: quotes[cfg["yf"]] for name, cfg in WATCHLIST.items() if cfg.get("yf") in quotes}
    codes = {"USD"} | {q["currency_code"] for q in [*quotes_by_name.values(), *extra_quotes.values()] if q["currency_code"]}
    codes = {"GBP" if c == "GBp" else c for c in codes} - {"EUR"}
    with private_logs():  # une devise peut trahir une ligne détenue ; un taux manquant est signalé dans l'e-mail
        fx_series = {code: fetch_close_series(f"EUR{code}=X") for code in sorted(codes)}

    summary = compute_weekly_portfolio(positions, quotes_by_name, extra_quotes, WATCHLIST, fx_series, monday)
    if not summary:
        return ""
    spx_eur = week_pct_in_eur(spx_points, fx_series["USD"], monday) if spx_points else None
    cac_points = fetch_close_series(CAC_TICKER)
    benchmarks = {
        "S&P 500 (converti en €)": spx_eur,
        "CAC 40": week_pct(cac_points, monday) if cac_points else None,
    }
    if spx_eur is None and spx_points:
        benchmarks["S&P 500 (en $)"] = week_pct(spx_points, monday)
    page = build_portfolio_block(summary, benchmarks)

    by_name = {name.strip().lower(): q for name, q in quotes_by_name.items()}
    for pos in positions:
        if pos["yf"] in extra_quotes:
            by_name.setdefault(pos["name"].strip().lower(), extra_quotes[pos["yf"]])
    extras = {
        "Contrôle du risque": lambda: build_risk_block(summary),
        "Dividendes": lambda: build_dividends_block(summary, by_name, today),
        "Journal": lambda: build_journal_block(summary),
    }
    for label, build in extras.items():  # un bloc en panne ne fait pas disparaître les autres
        try:
            page += build()
        except Exception as e:
            print(f"{label} indisponible ({type(e).__name__}).")
    return page


def main() -> None:
    now = get_paris_now()
    today = now.date()
    date_str = now.strftime("%d/%m/%Y")
    calendar_end = today - timedelta(days=today.weekday()) + timedelta(days=13)  # dimanche de la semaine prochaine
    watchlist = list(EMAIL_WATCHLIST.values())  # celles du bilan ; les cours, eux, servent aussi au portefeuille

    print("Cours de la semaine, résultats et dividendes à venir...")
    quotes = {}
    for item in WATCHLIST.values():
        ticker = item.get("yf", "")
        if ticker and ticker not in quotes:
            quotes[ticker] = fetch_weekly_quote(ticker, today, calendar_end)
    quotes = {ticker: q for ticker, q in quotes.items() if q}
    spx_points = quotes[SPX_TICKER]["points"] if SPX_TICKER in quotes else fetch_close_series(SPX_TICKER)
    monday = week_start(spx_points, today)
    perfs, skipped = compute_weekly_performance(watchlist, quotes, monday)
    print(f"{week_title(monday, today)} : {len(perfs)} valeur(s) classée(s), {len(skipped)} sans cours.")

    positions = parse_portfolio(PORTFOLIO_RAW)
    if not PORTFOLIO_RAW:
        print("PORTFOLIO_JSON absent : pas de bloc portefeuille (à déclarer dans .github/workflows/weekly.yml).")
    extra_quotes, portfolio_html = {}, ""
    try:
        extra_quotes = fetch_private_quotes(positions, today, calendar_end)
        portfolio_html = prepare_portfolio(positions, quotes, extra_quotes, spx_points, monday, today)
    except Exception as e:
        print(f"Bloc portefeuille indisponible ({type(e).__name__}).")  # pas de détail : journaux publics
    if positions and not portfolio_html:
        portfolio_html = block(
            "🔒 Mon portefeuille cette semaine",
            '<div style="font-size: 13px; color: #fde047;">Impossible à valoriser cette semaine : cours ou taux de change indisponibles chez Yahoo.</div>',
            accent="#10b981",
        )

    track_html = ""
    try:
        track_html = prepare_track_record(quotes, spx_points, monday, today)
    except Exception as e:
        print(f"Bloc track record indisponible : {type(e).__name__} {e}")

    events = collect_events(watchlist, quotes, positions, extra_quotes)
    no_calendar = [
        item["name"] for item in watchlist
        if item.get("yf") and not item["yf"].startswith("^") and quotes.get(item["yf"], {"no_calendar": True})["no_calendar"]
    ]

    print("Récupération de l'agenda de la semaine prochaine...")
    ai_weekly = {}
    try:
        agenda_news = fetch_week_ahead_news()
        print("Rédaction de l'édition spéciale par l'IA...")
        ai_weekly = generate_weekly_analysis(perfs, events, agenda_news)
    except Exception as e:
        print(f"Synthèse IA indisponible, le bilan part sans elle : {type(e).__name__} {e}")

    ideas = []
    try:
        ideas = find_ideas(WATCHLIST, today)
    except Exception as e:
        print(f"Chercheur d'idées indisponible : {type(e).__name__} {e}")

    if not SEND_EMAILS:
        for i in ideas:
            print(f"  {i['name']} ({i['stock']['ticker']}), {i['sector']}")
        print("Essai sans e-mail terminé.")
        return

    common = {
        "date_str": date_str,
        "week_title": week_title(monday, today),
        "ai": ai_weekly,
        "perfs": perfs,
        "skipped": skipped,
        "track_html": track_html,
    }
    subject = f"🏆 Bilan de la semaine & Agenda — {date_str}"
    weekly_html = minify_html(build_weekly_html({
        **common,
        "portfolio_html": portfolio_html,
        "ideas_html": build_ideas_block(ideas),
        "calendar_html": build_calendar_block(events, calendar_end, no_calendar, yahoo_ok=bool(quotes)),
        "footer": "Signaux IA purement indicatifs, pas un conseil en investissement.",
    }))
    print(f"Envoi du bilan hebdomadaire ({len(weekly_html.encode('utf-8')) / 1024:.0f} Ko)...")
    send_email(subject, weekly_html, SENDER_NAME)
    print("Bilan hebdomadaire envoyé avec succès !")

    friends = scheduled_friends("bilan")
    if friends:
        # Sans portefeuille : ni le bloc, ni les 💼 du calendrier, ni les dates des lignes hors watchlist
        public_events = collect_events(watchlist, quotes, [], {})
        friends_html = minify_html(build_weekly_html({
            **common,
            "portfolio_html": "",
            "ideas_html": build_ideas_block(ideas, for_friend=True),
            "calendar_html": build_calendar_block(public_events, calendar_end, no_calendar, yahoo_ok=bool(quotes)),
            "footer": friend_footer(ai_signals=True),
        }))
        send_to_friends(friends, subject, friends_html, SENDER_NAME)


if __name__ == "__main__":
    main()
