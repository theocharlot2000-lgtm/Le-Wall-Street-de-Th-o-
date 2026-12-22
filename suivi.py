"""Suivi privé des lignes du portefeuille : journal d'investissement, contrôle du risque, dividendes.

Tout vient du secret PORTFOLIO_JSON et ne sort que dans l'e-mail de Théo : ni site, ni amis, ni IA, ni journaux.
Aucune fonction de ce fichier n'affiche quoi que ce soit avec print().
"""

import html
from datetime import date, timedelta

from config import format_price
from email_builder import sign_color, signed_eur
from email_kit import CELL, MONO, NOTE, NUM, PRIVATE, TEXT, TH, WARN, block

LOSS_STEPS = (10, 20, 30, 50)   # paliers de perte par rapport au PRU qui déclenchent un rappel
DAY_DROP = 5.0                  # baisse sur une séance qui déclenche un rappel, en %
SHOCK = 20.0                    # baisse simulée, en %
FX_SHOCK = 10.0                 # baisse simulée d'une devise, en %
MAX_SECTOR, MAX_LINE, MAX_CURRENCY = 40.0, 25.0, 60.0  # au-delà, on prévient (en % du portefeuille)


def _eur(val: float) -> str:
    return f'<span style="white-space: nowrap;">{signed_eur(val)}</span>'


# --- Journal d'investissement ---------------------------------------------------------

def _has_reason(line: dict) -> bool:
    return bool(line["note"]["pourquoi"] or line["note"]["vendre_si"])


def _limits_reached(line: dict) -> list[str]:
    note, price, cur = line["note"], line["price"], line["currency"]
    out = []
    if note["stop"] and price <= note["stop"]:
        out.append(f"sous ton stop de {format_price(note['stop'])}{cur}")
    if note["objectif"] and price >= note["objectif"]:
        out.append(f"objectif de {format_price(note['objectif'])}{cur} atteint")
    return out


def journal_reminders(summary: dict | None, items: list[dict]) -> list[dict]:
    """Lignes à revoir ce matin, avec la raison du rappel.

    Une limite atteinte est rappelée tant qu'elle l'est ; une baisse, seulement le matin qui la suit.
    """
    if not summary:
        return []
    ai_sell = {str(i.get("company", "")).strip().lower() for i in items if str(i.get("action", "")).lower() == "vendre"}
    out = []
    for line in summary["lines"]:
        why = _limits_reached(line)
        if not line["stale"]:
            if line["day_pct"] <= -DAY_DROP:
                why.append(f"{line['day_pct']:+.1f}% sur la dernière séance")
            before = (line["price"] / (1 + line["day_pct"] / 100) / line["pru"] - 1) * 100
            crossed = [s for s in LOSS_STEPS if line["pnl_pct"] <= -s < before]
            if crossed:
                why.append(f"passe sous −{crossed[-1]}% par rapport à ton prix d'achat")
        if line["name"].strip().lower() in ai_sell:
            why.append("l'IA est passée à « Vendre »")
        if why:
            out.append({"line": line, "why": why})
    return out


def _note_html(line: dict) -> str:
    note = line["note"]
    if not _has_reason(line):
        return '<div style="font-size: 12px; color: #64748b;">Tu n\'as pas noté pourquoi tu l\'as achetée.</div>'
    out = ""
    if note["pourquoi"]:
        when = f" (le {note['date']})" if note["date"] else ""
        out += f'<div style="{TEXT}"><strong style="color: #34d399;">Pourquoi tu l\'as achetée{html.escape(when)} :</strong> {html.escape(note["pourquoi"])}</div>'
    if note["vendre_si"]:
        out += f'<div style="{TEXT}"><strong style="color: #fca5a5;">Tu avais prévu de vendre si :</strong> {html.escape(note["vendre_si"])}</div>'
    return out


def build_reminders_block(reminders: list[dict]) -> str:
    if not reminders:
        return ""
    body = ""
    for r in reminders:
        why = " • ".join(r["why"])
        body += (
            f'<div style="padding: 8px 0; border-top: 1px solid #1e293b;">'
            f'<strong style="font-size: 14px; color: #f8fafc;">{html.escape(r["line"]["name"])}</strong> '
            f'<span style="font-size: 12.5px; color: #fde047;">{html.escape(why[0].upper() + why[1:])}</span>'
            f'{_note_html(r["line"])}</div>'
        )
    body += f'<div style="{NOTE}">Relis ta raison avant de décider : si elle tient toujours, une baisse seule n\'oblige pas à vendre.</div>'
    return block("📓 À revoir dans ton portefeuille", body, PRIVATE)


def build_journal_block(summary: dict | None) -> str:
    if not summary:
        return ""
    noted = [l for l in summary["lines"] if _has_reason(l) or l["note"]["stop"] or l["note"]["objectif"]]
    empty = [l["name"] for l in summary["lines"] if not _has_reason(l)]
    body = ""
    for line in noted:
        note, gaps = line["note"], _limits_reached(line)
        if not gaps:
            if note["stop"]:
                gaps.append(f"stop à {(note['stop'] / line['price'] - 1) * 100:+.0f}%")
            if note["objectif"]:
                gaps.append(f"objectif à {(note['objectif'] / line['price'] - 1) * 100:+.0f}%")
        gap = f' <span style="font-size: 12px; color: #94a3b8;">{html.escape(" • ".join(gaps))}</span>' if gaps else ""
        body += (
            f'<div style="padding: 8px 0; border-top: 1px solid #1e293b;">'
            f'<strong style="font-size: 13.5px; color: #f8fafc;">{html.escape(line["name"])}</strong> '
            f'<span style="font-size: 12.5px; {MONO} color: {sign_color(line["pnl_pct"])};">{line["pnl_pct"]:+.1f}%</span>{gap}'
            f'{_note_html(line)}</div>'
        )
    if empty:
        body += f'<div style="{WARN}">Pas encore de raison notée pour : {html.escape(", ".join(empty))}.</div>'
    return block("📓 Mon journal d'investissement", body, PRIVATE)


# --- Contrôle du risque -----------------------------------------------------------------

def compute_risk(summary: dict) -> dict:
    lines, total = summary["lines"], summary["total_eur"]
    currencies: dict[str, float] = {}
    for l in lines:
        code = "GBP" if l["code"] == "GBp" else l["code"]
        currencies[code] = currencies.get(code, 0.0) + l["weight"]
    currencies = dict(sorted(currencies.items(), key=lambda kv: -kv[1]))
    themes = [(s, w) for s, w in summary["sectors"] if s != "ETF"]
    foreign = [(c, w) for c, w in currencies.items() if c != "EUR"]

    warnings = []
    for sector, w in themes:
        if w >= MAX_SECTOR and len(lines) > 1:
            warnings.append(f"{w:.0f}% de ton argent est sur un seul thème : {sector}.")
    for l in sorted(lines, key=lambda x: -x["weight"]):
        if l["weight"] >= MAX_LINE and l["sector"] != "ETF" and len(lines) > 1:
            warnings.append(f"{l['name']} pèse {l['weight']:.0f}% à elle seule.")
    for code, w in foreign:
        if w >= MAX_CURRENCY:
            warnings.append(f"{w:.0f}% est coté en {code} : le taux de change compte beaucoup pour toi.")

    scenarios = [(f"« {s} » baisse de {SHOCK:.0f}%", -total * w / 100 * SHOCK / 100) for s, w in themes[:2]]
    if foreign:
        scenarios.append((f"Le {foreign[0][0]} baisse de {FX_SHOCK:.0f}% face à l'euro", -total * foreign[0][1] / 100 * FX_SHOCK / 100))
    if len(summary["sectors"]) > 1:
        scenarios.append((f"Tout baisse de {SHOCK:.0f}%", -total * SHOCK / 100))
    return {
        "sectors": summary["sectors"],
        "currencies": list(currencies.items()),
        "warnings": warnings,
        "scenarios": [(label, eur, eur / total * 100) for label, eur in scenarios],
        "has_etf": any(s == "ETF" for s, _ in summary["sectors"]),
    }


def build_risk_block(summary: dict | None) -> str:
    if not summary:
        return ""
    risk = compute_risk(summary)

    def bars(rows: list[tuple[str, float]], limit: float) -> str:
        return "".join(
            f'<tr><td width="42%" style="padding: 3px 0; font-size: 12px; color: #cbd5e1;">{html.escape(name)}</td>'
            f'<td style="padding: 3px 6px;"><div style="background-color: #1e293b; border-radius: 4px; height: 9px;">'
            f'<div style="background-color: {"#facc15" if w >= limit and name not in ("ETF", "EUR") else PRIVATE}; width: {max(w, 1):.0f}%; height: 9px; border-radius: 4px;"></div></div></td>'
            f'<td width="44" align="right" style="padding: 3px 0; font-size: 12px; color: #f8fafc; {MONO}">{w:.0f}%</td></tr>'
            for name, w in rows
        )

    def table(title: str, rows: str) -> str:
        return f'<div style="{TH} padding: 10px 0 4px 0;">{title}</div><table width="100%" cellpadding="0" cellspacing="0">{rows}</table>'

    warnings = "".join(f'<div style="{WARN} margin-top: 0; margin-bottom: 4px;">⚠️ {html.escape(w)}</div>' for w in risk["warnings"])
    if not warnings:
        warnings = f'<div style="{TEXT}">✅ Aucune concentration forte repérée.</div>'
    scenarios = "".join(
        f'<tr><td style="{CELL} color: #cbd5e1;">{html.escape(label)}</td>'
        f'<td align="right" style="{NUM} color: #f87171; font-weight: 700;">{_eur(eur)}<div style="font-size: 11px; font-weight: 400;">{pct:+.1f}%</div></td></tr>'
        for label, eur, pct in risk["scenarios"]
    )
    note = "Calcul simple sur tes lignes actuelles : dans la réalité, tout ne baisse pas du même pourcentage."
    if risk["has_etf"]:
        note += " Un ETF est compté dans sa devise de cotation, même s'il contient surtout des actions américaines."
    body = (
        warnings + table("Par thème", bars(risk["sectors"], MAX_SECTOR)) + table("Par devise", bars(risk["currencies"], MAX_CURRENCY))
        + table("Et si…", scenarios) + f'<div style="{NOTE}">{note}</div>'
    )
    return block("🛡️ Contrôle du risque", body, PRIVATE)


# --- Dividendes -------------------------------------------------------------------------

def compute_dividends(summary: dict, quotes_by_name: dict[str, dict], today: date) -> dict:
    """Dividendes bruts versés sur 12 mois par les quantités détenues aujourd'hui, et prochaines dates connues."""
    since = today - timedelta(days=365)
    rows = []
    for l in summary["lines"]:
        quote = quotes_by_name.get(l["name"].strip().lower()) or {}
        per_share = sum(amount for day, amount in quote.get("dividends", []) if day > since)
        to_eur = l["value_eur"] / (l["qty"] * l["price"])
        year_eur = per_share * l["qty"] * to_eur
        dates = {k: d for k, d in (quote.get("dividend_dates") or {}).items() if d and d >= today}
        if year_eur > 0 or dates:
            rows.append({"name": l["name"], "year_eur": year_eur, "yield_pct": year_eur / l["value_eur"] * 100, **dates})
    rows.sort(key=lambda r: -r["year_eur"])
    total = sum(r["year_eur"] for r in rows)
    return {"rows": rows, "total": total, "yield_pct": total / summary["total_eur"] * 100}


def build_dividends_block(summary: dict | None, quotes_by_name: dict[str, dict], today: date) -> str:
    if not summary:
        return ""
    d = compute_dividends(summary, quotes_by_name, today)
    if not d["rows"]:
        return block("💶 Mes dividendes", f'<div style="{TEXT}">Tes lignes actuelles n\'ont versé aucun dividende sur 12 mois.</div>', PRIVATE)
    rows = ""
    for r in d["rows"]:
        dates = []
        if r.get("ex"):
            dates.append(f"détachement le {r['ex'].strftime('%d/%m')}")
        if r.get("pay"):
            dates.append(f"versement le {r['pay'].strftime('%d/%m')}")
        sub = f'<div style="font-size: 11px; color: #facc15;">{" • ".join(dates)}</div>' if dates else ""
        rows += (
            f'<tr><td style="{CELL} color: #f8fafc; font-weight: 600;">{html.escape(r["name"])}{sub}</td>'
            f'<td align="right" style="{NUM} color: #94a3b8;">{r["yield_pct"]:.1f}%</td>'
            f'<td align="right" style="{NUM} color: #4ade80; font-weight: 700;">{format_price(r["year_eur"])} €</td></tr>'
        )
    body = f"""
    <div style="{TEXT} margin-bottom: 8px;">Environ <strong style="color: #4ade80; font-size: 16px;">{format_price(d["total"], 0)} €</strong> par an, soit {d["yield_pct"]:.1f}% de ton portefeuille.</div>
    <table width="100%" cellpadding="0" cellspacing="0">
      <tr><th align="left" style="{TH}">Ligne</th><th align="right" style="{TH}">Rendement</th><th align="right" style="{TH}">Par an</th></tr>
      {rows}
    </table>
    <div style="{NOTE}">Avant impôts. Estimation : ce que tes quantités actuelles auraient touché sur les 12 derniers mois. Un dividende peut changer ou être supprimé.</div>
    """
    return block("💶 Mes dividendes", body, PRIVATE)
