import html
import json
import re
from urllib.parse import quote

from cache_manager import stale_text
from email_kit import logo
from mailer import friend_footer


EMAIL_COMPANIES = False       # True : remet les cartes et le tableau des entreprises dans l'e-mail du matin
MAX_EMAIL_BYTES = 95_000      # Gmail tronque au-delà de 102 Ko : on garde une marge
MAX_DETAILED_CARDS = 8
FOCUS_MIN_SCORE = 20          # en dessous : la valeur va dans le tableau compact
DEFAULT_ALERT_PCT = 5.0


def _alert_pct(cfg: dict) -> float:
    try:
        val = float(cfg.get("alert_pct"))
        return val if val > 0 else DEFAULT_ALERT_PCT
    except (TypeError, ValueError):
        return DEFAULT_ALERT_PCT


def _portfolio_names(portfolio_raw: str) -> set[str]:
    try:
        data = json.loads(portfolio_raw) if portfolio_raw else {}
    except ValueError:
        return set()
    return {str(k).strip().lower() for k in data} if isinstance(data, dict) else set()


def price_label(val: float, currency: str) -> str:
    """Prix insécable (jamais coupé en deux lignes sur téléphone), sans centimes au-delà de 10 000."""
    text = f"{_format_price(val, 0 if abs(val) >= 10_000 else 2)}{currency}"
    return f'<span style="white-space: nowrap;">{html.escape(text)}</span>'


def minify_html(page: str) -> str:
    """Retire l'indentation et les lignes vides : ~15 % du poids, aucun effet visuel."""
    return re.sub(r"\n\s+", "\n", page).strip()


def _build_compact_table(
    rest: list[dict],
    market_data: dict,
    market_lookup: dict,
    watchlist: dict,
    cfg_lookup: dict,
    action_badges: dict,
    terminal_url: str,
    has_cards: bool,
) -> str:
    if not rest:
        return ""
    cell = "padding: 6px 3px; border-top: 1px solid #1e293b; font-size: 11.5px; font-family: ui-monospace, monospace;"
    rows = ""
    for item in rest:
        name = str(item.get("company", ""))
        stock = market_data.get(name) or market_lookup.get(name.strip().lower())
        cfg = watchlist.get(name) or cfg_lookup.get(name.strip().lower(), {})
        act_label, _, act_color, _ = action_badges.get(str(item.get("action", "attendre")).lower(), action_badges["attendre"])

        label = html.escape(name)
        tv_symbol = cfg.get("tv", "")
        if terminal_url and tv_symbol:
            link = html.escape(f"{terminal_url}?symbol={quote(tv_symbol)}", quote=True)
            label = f'<a href="{link}" style="color: #f8fafc; text-decoration: none;">{label}</a>'

        if stock:
            d, m = stock["day_pct"], stock["month_pct"]
            price = price_label(stock["last_price"], stock["currency"]) + stale_mark(stock)
            day = f'<span style="color: {"#4ade80" if d >= 0 else "#f87171"};">{d:+.2f}%</span>'
            month = f'<span style="color: {"#4ade80" if m >= 0 else "#f87171"};">{m:+.1f}%</span>'
        else:
            price = day = month = '<span style="color: #475569;">—</span>'
        rows += (
            f'<tr><td style="{cell} font-family: inherit; font-weight: 600; color: #f8fafc;">{label}</td>'
            f'<td align="right" style="{cell} color: #facc15;">{price}</td>'
            f'<td align="right" style="{cell}">{day}</td>'
            f'<td align="right" style="{cell}">{month}</td>'
            f'<td align="right" style="{cell} color: {act_color}; font-weight: 700; white-space: nowrap;">{act_label}</td></tr>'
        )

    title = "Le reste de la watchlist" if has_cards else "Toute la watchlist"
    th = "padding: 4px 3px; font-size: 10px; color: #64748b; text-transform: uppercase;"
    more = ""
    if terminal_url:
        more = f' • <a href="{html.escape(terminal_url, quote=True)}" style="color: #facc15; text-decoration: none;">analyses complètes sur le Terminal →</a>'
    return f"""
    <div style="background-color: #0c1626; border: 1px solid #334155; border-radius: 10px; padding: 14px 16px; margin-bottom: 14px;">
      <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.4px; text-transform: uppercase; color: #94a3b8; font-family: ui-monospace, monospace; margin-bottom: 8px;">
        {title}{more}
      </div>
      <table width="100%" cellpadding="0" cellspacing="0">
        <tr><th align="left" style="{th}">Valeur</th><th align="right" style="{th}">Cours</th><th align="right" style="{th}">24h</th><th align="right" style="{th}">1M</th><th align="right" style="{th}">Signal IA</th></tr>
        {rows}
      </table>
    </div>
    """


def _source_link(url: str | None, attrs: str, label: str) -> str:
    """Lien vers l'article, ou rien si l'IA n'a pas cité de source valide."""
    url = str(url or "").strip()
    if not url.startswith(("https://", "http://")):
        return ""
    return f'<a href="{html.escape(url, quote=True)}" {attrs}>{label}</a>'


def _format_price(val: float, decimals: int = 2) -> str:
    return f"{val:,.{decimals}f}".replace(",", " ").replace(".", ",")


def _resolve_cat_style(cat_raw: str) -> tuple[str, str, str]:
    key = cat_raw.strip().lower()
    if "géopolit" in key or "geopolit" in key:
        return ("#450a0a", "#fca5a5", "#dc2626")
    if "science" in key or "recherche" in key or "tech" in key:
        return ("#083344", "#67e8f9", "#06b6d4")
    if "politique" in key:
        return ("#3b0764", "#e9d5ff", "#9333ea")
    if "banque" in key:
        return ("#172554", "#93c5fd", "#2563eb")
    if "entreprise" in key:
        return ("#052e16", "#86efac", "#16a34a")
    return ("#422006", "#fde047", "#ca8a04")


def _build_chart_url(stock: dict) -> str:
    is_up = stock["month_pct"] >= 0
    line_color = "#22c55e" if is_up else "#ef4444"
    fill_color = "rgba(34, 197, 94, 0.18)" if is_up else "rgba(239, 68, 68, 0.18)"
    chart_config = {
        "type": "line",
        "data": {
            "labels": stock["dates"],
            "datasets": [{
                "data": stock["prices"],
                "borderColor": line_color,
                "backgroundColor": fill_color,
                "borderWidth": 2,
                "pointRadius": 0,
                "fill": True,
                "tension": 0.25,
            }],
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


def _build_alerts_block(alerts: list[dict] | None) -> str:
    if not alerts:
        return ""
    palette = {
        "high": ("#450a0a", "#fca5a5", "#dc2626"),
        "opp": ("#052e16", "#86efac", "#16a34a"),
        "warn": ("#422006", "#fde047", "#ca8a04"),
        "info": ("#1e1b4b", "#c4b5fd", "#7c3aed"),
    }
    rows = ""
    for idx, a in enumerate(alerts):
        bg, txt, brd = palette.get(a.get("level", "info"), palette["info"])
        border_top = "border-top: 1px solid #3f1d2e;" if idx > 0 else ""
        rows += f"""
        <tr>
          <td style="padding: 8px 0; {border_top}">
            <span style="display: inline-block; background-color: {bg}; color: {txt}; border: 1px solid {brd}; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; margin-right: 6px; vertical-align: middle;">
              {html.escape(a.get("tag", "ALERTE"))}
            </span>
            <strong style="font-size: 13.5px; color: #f8fafc; vertical-align: middle;">{html.escape(a.get("title", ""))}</strong>
            <div style="font-size: 12px; color: #cbd5e1; margin-top: 3px; line-height: 1.45;">{html.escape(a.get("detail", ""))}</div>
          </td>
        </tr>
        """
    return f"""
    <tr>
      <td>
        <div style="background-color: #1a0b12; border: 1.5px solid #ef4444; border-left: 5px solid #ef4444; border-radius: 10px; padding: 14px 18px; margin-bottom: 14px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #fca5a5; font-family: ui-monospace, monospace; margin-bottom: 8px;">
            🚨 Alertes Conditionnelles du Matin ({len(alerts)})
          </div>
          <table width="100%" cellpadding="0" cellspacing="0">{rows}</table>
        </div>
      </td>
    </tr>
    """


def _build_regime_block(regime: dict | None) -> str:
    if not regime:
        return ""
    score = regime["score"]
    color = regime["color"]
    breadth = (
        f"{regime['breadth_pct']:.0f}% ({regime['above_mm50']}/{regime['total_mm50']})"
        if regime.get("breadth_pct") is not None else "—"
    )
    rsi = f"{regime['avg_rsi']:.1f}" if regime.get("avg_rsi") is not None else "—"
    vix = f"{regime['vix']:.2f}" if regime.get("vix") is not None else "—"

    return f"""
    <tr>
      <td>
        <div style="background-color: #0c1626; border: 1px solid #334155; border-left: 5px solid {color}; border-radius: 10px; padding: 12px 16px; margin-bottom: 12px;">
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td valign="middle">
                <div style="font-size: 10px; font-weight: 800; letter-spacing: 1.4px; text-transform: uppercase; color: #94a3b8; font-family: ui-monospace, monospace;">
                  🌡️ Régime de Marché
                </div>
                <div style="margin-top: 3px;">
                  <strong style="font-size: 20px; color: {color}; font-family: ui-monospace, monospace;">{score}/100</strong>
                  <span style="font-size: 13.5px; font-weight: 700; color: #f8fafc; margin-left: 8px;">{html.escape(regime["label"])}</span>
                  <span style="display: inline-block; margin-left: 6px; padding: 2px 7px; border-radius: 4px; border: 1px solid {color}; color: {color}; font-size: 10px; font-weight: 800;">{html.escape(regime["mode"])}</span>
                </div>
              </td>
              <td align="right" valign="middle" style="font-size: 11px; color: #94a3b8; font-family: ui-monospace, monospace; line-height: 1.6;">
                VIX : <strong style="color:#f8fafc;">{vix}</strong> &nbsp;|&nbsp;
                &gt;MM50 : <strong style="color:#f8fafc;">{breadth}</strong> &nbsp;|&nbsp;
                RSI moy. : <strong style="color:#f8fafc;">{rsi}</strong>
              </td>
            </tr>
          </table>
        </div>
      </td>
    </tr>
    """


def _build_radar_x_block(radar_x: list[dict] | None) -> str:
    if not radar_x:
        return ""
    rows = ""
    for idx, r in enumerate(radar_x):
        person = html.escape(r.get("person", "Influenceur"))
        handle = html.escape(r.get("handle", ""))
        cat_raw = r.get("category", "Marchés").strip()
        c_bg, c_txt, c_brd = _resolve_cat_style(cat_raw)
        is_high = str(r.get("impact_level", "")).strip().lower() == "fort"
        lvl_bg = "#450a0a" if is_high else "#261f04"
        lvl_txt = "#fca5a5" if is_high else "#fde047"
        lvl_brd = "#dc2626" if is_high else "#a16207"
        lvl_lbl = "🔥 Impact Fort" if is_high else "● Impact Moyen"
        border_top = "border-top: 1px solid #1e293b;" if idx > 0 else ""

        rows += f"""
        <tr>
          <td style="padding: 11px 0; {border_top}">
            <div style="margin-bottom: 5px;">
              <strong style="font-size: 14px; color: #f8fafc;">{person}</strong>
              <span style="font-size: 11.5px; color: #94a3b8; font-family: ui-monospace, monospace; margin-left: 5px;">{handle}</span>
              <span style="display: inline-block; background-color: {c_bg}; color: {c_txt}; border: 1px solid {c_brd}; font-size: 9.5px; font-weight: 800; padding: 2px 6px; border-radius: 4px; text-transform: uppercase; margin-left: 6px;">{html.escape(cat_raw)}</span>
              <span style="display: inline-block; background-color: {lvl_bg}; color: {lvl_txt}; border: 1px solid {lvl_brd}; font-size: 9.5px; font-weight: 800; padding: 2px 6px; border-radius: 4px; text-transform: uppercase; margin-left: 4px;">{lvl_lbl}</span>
            </div>
            <div style="font-size: 14px; font-weight: 700; color: #facc15; margin-bottom: 5px;">{html.escape(r.get("headline", ""))}</div>
            <div style="background-color: #07111f; border-left: 3px solid #a16207; border-radius: 5px; padding: 7px 10px; font-size: 12.5px; font-style: italic; color: #e2e8f0; margin-bottom: 6px;">
              « {html.escape(r.get("quote", ""))} »
            </div>
            <div style="font-size: 13px; line-height: 1.5; color: #cbd5e1;">
              {html.escape(r.get("market_impact", ""))}
              {_source_link(r.get('url'), 'style="color: #facc15; text-decoration: none; font-weight: 600; margin-left: 5px;"', 'Source →')}
            </div>
          </td>
        </tr>
        """

    return f"""
    <tr>
      <td>
        <div style="background-color: #0c1626; border: 1.5px solid #a16207; border-left: 5px solid #facc15; border-radius: 10px; padding: 16px 20px; margin-bottom: 16px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, monospace; margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px solid #1e293b;">
            𝕏 Radar Influence &amp; Pouvoir — Posts X &amp; Déclarations clés (36h)
          </div>
          <table width="100%" cellpadding="0" cellspacing="0">{rows}</table>
        </div>
      </td>
    </tr>
    """


def stale_mark(entry: dict | None) -> str:
    """« ⚠︎ Cours du 21/12 » sous un prix qui n'a pas pu être actualisé."""
    text = stale_text(entry)
    if not text:
        return ""
    return f'<div style="font-size: 10.5px; font-weight: 700; color: #fde047; font-family: Arial, sans-serif;">⚠︎ {html.escape(text)}</div>'


def signed_eur(val: float, decimals: int = 0) -> str:
    sign = "+" if val >= 0 else "−"
    return f"{sign}{_format_price(abs(val), decimals)} €"


def sign_color(val: float | None) -> str:
    if val is None:
        return "#64748b"
    return "#4ade80" if val >= 0 else "#f87171"


def _build_private_portfolio_block(summary: dict | None) -> str:
    if not summary:
        return ""
    mono = "font-family: ui-monospace, monospace;"
    cell = f"padding: 6px 5px; border-top: 1px solid #1e293b; font-size: 12px; {mono}"
    th = "padding: 4px 5px; font-size: 10px; color: #94a3b8; text-transform: uppercase;"
    box_title = "font-size: 10.5px; font-weight: 800; letter-spacing: 1.2px; text-transform: uppercase; color: #94a3b8; margin: 14px 0 6px 0;"

    # --- Chiffres clés
    def kpi(label: str, main: str, sub: str, color: str) -> str:
        return (
            f'<td width="33%" valign="top" style="padding: 8px 10px; background-color: #07111f; border: 1px solid #1e293b; border-radius: 8px;">'
            f'<div style="font-size: 10px; color: #94a3b8; text-transform: uppercase; letter-spacing: 1px;">{label}</div>'
            f'<div style="font-size: 18px; font-weight: 800; color: {color}; {mono}">{main}</div>'
            f'<div style="font-size: 11.5px; color: {color}; {mono}">{sub}</div></td>'
        )

    kpis = (
        '<table width="100%" cellpadding="0" cellspacing="6" style="margin: 0 -6px;"><tr>'
        + kpi("Valeur totale", f"{_format_price(summary['total_eur'], 0)} €", f'investi : <span style="white-space: nowrap;">{_format_price(summary["cost_eur"], 0)} €</span>', "#f8fafc")
        + kpi("Plus-value latente", signed_eur(summary["pnl_eur"]), f"{summary['pnl_pct']:+.1f}%", sign_color(summary["pnl_eur"]))
        + kpi("Dernière séance", signed_eur(summary["day_eur"]), f"{summary['day_pct']:+.2f}%", sign_color(summary["day_eur"]))
        + "</tr></table>"
    )

    # --- Comparaison aux indices
    bench_rows = ""
    rows_def = [("Ton portefeuille", {"day_pct": summary["day_pct"], "month_pct": summary["month_pct"]}, True)]
    rows_def += [(name, perf, False) for name, perf in summary["benchmarks"].items() if perf]
    for name, perf, is_me in rows_def:
        weight = "800" if is_me else "500"
        cells = ""
        for key in ("day_pct", "month_pct"):
            v = perf.get(key)
            txt = f"{v:+.2f}%" if v is not None else "—"
            cells += f'<td align="right" style="{cell} color: {sign_color(v)}; font-weight: {weight};">{txt}</td>'
        bench_rows += f'<tr><td style="{cell} font-family: inherit; color: #f8fafc; font-weight: {weight};">{html.escape(name)}</td>{cells}</tr>'
    bench_html = ""
    if len(rows_def) > 1:
        bench_html = f"""
        <div style="{box_title}">Face aux indices</div>
        <table width="100%" cellpadding="0" cellspacing="0">
          <tr><th align="left" style="{th}"></th><th align="right" style="{th}">Dernière séance</th><th align="right" style="{th}">1 mois*</th></tr>
          {bench_rows}
        </table>
        <div style="font-size: 10.5px; color: #64748b; margin-top: 4px;">* Lignes actuelles pondérées par leur poids d'aujourd'hui, en devise locale (hors effet de change).</div>
        """

    # --- Répartition par secteur
    sector_rows = "".join(
        f'<tr><td width="38%" style="padding: 3px 0; font-size: 12px; color: #cbd5e1;">{html.escape(sec)}</td>'
        f'<td style="padding: 3px 6px;"><div style="background-color: #1e293b; border-radius: 4px; height: 9px;">'
        f'<div style="background-color: #10b981; width: {max(w, 1):.0f}%; height: 9px; border-radius: 4px;"></div></div></td>'
        f'<td width="48" align="right" style="padding: 3px 0; font-size: 12px; color: #f8fafc; {mono}">{w:.0f}%</td></tr>'
        for sec, w in summary["sectors"]
    )
    biggest = summary["lines"][0]
    concentration = ""
    if biggest["weight"] >= 30 and len(summary["lines"]) > 1 and biggest["sector"] != "ETF":  # un ETF est déjà diversifié
        concentration = f'<div style="font-size: 11.5px; color: #fde047; margin-top: 4px;">⚠️ {html.escape(biggest["name"])} pèse {biggest["weight"]:.0f}% du portefeuille.</div>'

    # --- Lignes
    line_rows = ""
    for l in summary["lines"]:
        stale = stale_mark(l)
        line_rows += (
            f'<tr><td style="{cell} font-family: inherit; color: #f8fafc; font-weight: 600;">{html.escape(l["name"])}'
            f'<div style="font-size: 11px; font-weight: 400; color: #94a3b8;">{l["weight"]:.0f}% du total<br>{l["qty"]:g} × {price_label(l["pru"], l["currency"])}</div>{stale}</td>'
            f'<td align="right" style="{cell} color: #facc15;">{price_label(l["price"], l["currency"])}</td>'
            f'<td align="right" style="{cell} color: {sign_color(l["day_pct"])};">{l["day_pct"]:+.2f}%</td>'
            f'<td align="right" style="{cell} color: {sign_color(l["pnl_eur"])}; font-weight: 700; white-space: nowrap;">{signed_eur(l["pnl_eur"])}<br>'
            f'<span style="font-size: 11px; font-weight: 400;">{l["pnl_pct"]:+.1f}%</span></td></tr>'
        )

    missing_html = ""
    if summary["missing"]:
        missing_html = (
            f'<div style="font-size: 11px; color: #fde047; margin-top: 8px;">Non valorisé : {html.escape(", ".join(summary["missing"]))}. '
            'Pour une ligne hors watchlist, ajoute "yf" (ticker Yahoo) dans PORTFOLIO_JSON.</div>'
        )

    return f"""
    <tr>
      <td>
        <div style="background-color: #0c1626; border: 1.5px solid #10b981; border-left: 5px solid #10b981; border-radius: 10px; padding: 16px 18px; margin-bottom: 16px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #34d399; {mono} margin-bottom: 10px;">
            🔒 Mon Portefeuille Privé (e-mail uniquement, converti en €)
          </div>
          {kpis}
          {bench_html}
          <div style="{box_title}">Répartition par secteur</div>
          <table width="100%" cellpadding="0" cellspacing="0">{sector_rows}</table>
          {concentration}
          <div style="{box_title}">Lignes</div>
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><th align="left" style="{th}">Ligne (qté × PRU)</th><th align="right" style="{th}">Cours</th><th align="right" style="{th}">24h</th><th align="right" style="{th}">+/- latente</th></tr>
            {line_rows}
          </table>
          {missing_html}
        </div>
      </td>
    </tr>
    """


def build_morning_email_html(
    items: list[dict],
    market_overview: str,
    macro_highlights: list[dict],
    thermometer: list[dict],
    sector_pulse: list[dict],
    market_data: dict,
    date_str: str,
    watchlist: dict,
    regime: dict | None = None,
    radar_x: list[dict] | None = None,
    alerts: list[dict] | None = None,
    terminal_url: str = "",
    portfolio_raw: str = "",
    portfolio_summary: dict | None = None,
    reminders_html: str = "",
    results_html: str = "",
    for_friend: bool = False,
) -> str:
    if for_friend:
        # Double sécurité : même transmis par erreur, le portefeuille n'entre pas dans la version des amis
        # (ni son bloc, ni l'ordre des cartes, qui met en avant les lignes détenues).
        portfolio_raw, portfolio_summary, reminders_html = "", None, ""
        footer = f"Sources : Google News &amp; Yahoo Finance<br />{friend_footer(ai_signals=True)}"
    else:
        footer = (
            "Envoyé automatiquement par ton bot GitHub Actions • Sources : Google News &amp; Yahoo Finance<br />"
            "Signaux IA purement indicatifs — ne constituent pas un conseil en investissement."
        )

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
    cfg_lookup = {k.strip().lower(): v for k, v in watchlist.items()}

    terminal_cta = ""
    if terminal_url:
        safe_url = html.escape(terminal_url, quote=True)
        terminal_cta = f"""
        <div style="margin-top: 16px;">
          <a href="{safe_url}" style="display: inline-block; background-color: #facc15; color: #071221; text-decoration: none; font-weight: 800; font-size: 15px; padding: 13px 24px; border-radius: 8px;">
            🖥️ Ouvrir le terminal →
          </a>
        </div>
        """

    thermo_html = ""
    if thermometer:
        cells = ""
        for m in thermometer:
            is_pos = m["pct"] >= 0
            sign = "+" if is_pos else ""
            c = ("#f87171" if is_pos else "#4ade80") if m["invert_color"] else ("#4ade80" if is_pos else "#f87171")
            cells += f"""
            <td align="center" style="padding: 8px 4px; border-right: 1px solid #1e293b;">
              <div style="font-size: 10px; font-weight: 700; color: #94a3b8; text-transform: uppercase;">{html.escape(m['label'])}</div>
              <div style="font-size: 12.5px; font-weight: 800; color: #f8fafc; font-family: ui-monospace, monospace; margin-top: 2px; white-space: nowrap;">{html.escape(m['value_str'])}</div>
              <div style="font-size: 11px; font-weight: 700; color: {c}; font-family: ui-monospace, monospace;">{sign}{m['pct']:.2f}%</div>
              {stale_mark(m)}
            </td>
            """
        thermo_html = f"""
        <tr>
          <td>
            <div style="background-color: #091526; border: 1px solid #a16207; border-radius: 10px; overflow: hidden; margin-bottom: 12px;">
              <table width="100%" cellpadding="0" cellspacing="0"><tr>{cells}</tr></table>
            </div>
          </td>
        </tr>
        """

    sector_html = ""
    if sector_pulse:
        s_pills = ""
        for sp in sector_pulse:
            dc = "#4ade80" if sp["day_pct"] >= 0 else "#f87171"
            mc = "#4ade80" if sp["month_pct"] >= 0 else "#f87171"
            s_pills += f"""
            <span style="display: inline-block; background-color: #07111f; border: 1px solid #1e293b; border-radius: 6px; padding: 5px 9px; margin: 3px 5px 3px 0; font-size: 11px; color: #cbd5e1; font-family: ui-monospace, monospace;">
              <strong style="color: #f8fafc; font-family: -apple-system, sans-serif;">{html.escape(sp['sector'])}</strong>
              &nbsp;<span style="color: {dc}; font-weight: 700;">{sp['day_pct']:+.2f}%</span>
              <span style="color: #64748b;">(1M: <span style="color: {mc};">{sp['month_pct']:+.1f}%</span>)</span>
            </span>
            """
        sector_html = f"""
        <tr>
          <td>
            <div style="background-color: #0c1626; border: 1px solid #334155; border-radius: 10px; padding: 10px 14px; margin-bottom: 14px;">
              <div style="font-size: 10px; font-weight: 800; letter-spacing: 1.4px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, monospace; margin-bottom: 6px;">
                🧭 Pouls par Secteur (Moyenne Watchlist 24h / 1M)
              </div>
              <div>{s_pills}</div>
            </div>
          </td>
        </tr>
        """

    alerts_html = _build_alerts_block(alerts)
    regime_html = _build_regime_block(regime)
    radar_html = _build_radar_x_block(radar_x)
    portfolio_html = _build_private_portfolio_block(portfolio_summary)

    macro_section_html = ""
    if market_overview or macro_highlights:
        overview_html = ""
        if market_overview:
            overview_html = f"""
            <div style="background-color: #07111f; border-left: 3px solid #facc15; border-radius: 6px; padding: 11px 13px; margin-bottom: 12px; font-size: 13.5px; line-height: 1.6; color: #e2e8f0;">
              <strong style="color: #facc15; display: block; margin-bottom: 4px; font-size: 12px; text-transform: uppercase;">Ambiance générale des marchés</strong>
              {html.escape(market_overview)}
            </div>
            """
        macro_rows = ""
        for idx, m in enumerate(macro_highlights):
            cat_raw = m.get("category", "Marchés").strip()
            c_bg, c_txt, c_brd = _resolve_cat_style(cat_raw)
            border_top = "border-top: 1px solid #1e293b;" if idx > 0 else ""
            macro_rows += f"""
            <tr>
              <td style="padding: 11px 0; {border_top}">
                <div style="margin-bottom: 5px;">
                  <span style="display: inline-block; background-color: {c_bg}; color: {c_txt}; border: 1px solid {c_brd}; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; margin-right: 6px; vertical-align: middle;">
                    {html.escape(cat_raw)}
                  </span>
                  <strong style="font-size: 14.5px; color: #f8fafc; vertical-align: middle;">{html.escape(m.get('title', ''))}</strong>
                </div>
                <div style="font-size: 13.5px; line-height: 1.55; color: #cbd5e1;">
                  {html.escape(m.get('impact', ''))}
                  {_source_link(m.get('url'), 'style="display: inline-block; margin-left: 6px; color: #facc15; text-decoration: none; font-weight: 600; font-size: 12.5px;"', 'Lire →')}
                </div>
              </td>
            </tr>
            """
        macro_section_html = f"""
        <tr>
          <td>
            <div style="background-color: #09172b; border: 1.5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 16px;">
              <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.6px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, monospace; margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid #a16207;">
                ⚡ À retenir — Macro, Politique, Géopolitique &amp; Science
              </div>
              {overview_html}
              <table width="100%" cellpadding="0" cellspacing="0">{macro_rows}</table>
            </div>
          </td>
        </tr>
        """

    portfolio_names = _portfolio_names(portfolio_raw)

    def render_card(item: dict) -> str:
        raw_company = item.get("company", "")
        company = html.escape(raw_company)
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_bg, badge_color, badge_border = badges.get(sentiment, badges["neutre"])
        action = item.get("action", "attendre").lower()
        act_label, act_bg, act_color, act_border = action_badges.get(action, action_badges["attendre"])
        action_reason = html.escape(item.get("action_reason", "").strip())

        points = item.get("points", [])
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        cfg = watchlist.get(raw_company) or cfg_lookup.get(raw_company.strip().lower(), {})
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
        funda_strip = ""
        if stock:
            day_sign = "+" if stock["day_pct"] >= 0 else ""
            day_color = "#4ade80" if stock["day_pct"] >= 0 else "#f87171"
            tm_sign = "+" if stock["three_month_pct"] >= 0 else ""
            tm_color = "#4ade80" if stock["three_month_pct"] >= 0 else "#f87171"
            price_line = f"""
            <div style="margin-top: 4px; font-size: 12.5px; color: #94a3b8; font-family: ui-monospace, monospace;">
              <strong style="color: #facc15;">{_format_price(stock['last_price'])}{stock['currency']}</strong>
              <span style="color: {day_color}; font-weight: 700; margin-left: 6px;">{day_sign}{stock['day_pct']:.2f}% (24h)</span>
              <span style="color: #475569; margin: 0 4px;">|</span>
              <span style="color: {tm_color}; font-weight: 700;">{tm_sign}{stock['three_month_pct']:.2f}% (3M)</span>
              {stale_mark(stock)}
            </div>
            """

            q_parts = []
            if stock.get("rsi14") is not None:
                rsi_c = "#4ade80" if stock["rsi14"] < 35 else ("#f87171" if stock["rsi14"] > 70 else "#e2e8f0")
                q_parts.append(f'RSI14: <strong style="color:{rsi_c};">{stock["rsi14"]}</strong>')
            if stock.get("vs_mm50") is not None:
                c50 = "#4ade80" if stock["vs_mm50"] >= 0 else "#f87171"
                q_parts.append(f'MM50: <strong style="color:{c50};">{stock["vs_mm50"]:+.1f}%</strong>')
            if stock.get("vs_mm200") is not None:
                c200 = "#4ade80" if stock["vs_mm200"] >= 0 else "#f87171"
                q_parts.append(f'MM200: <strong style="color:{c200};">{stock["vs_mm200"]:+.1f}%</strong>')
            if stock.get("alpha_1m") is not None:
                ca = "#4ade80" if stock["alpha_1m"] >= 0 else "#f87171"
                q_parts.append(f'Alpha 1M: <strong style="color:{ca};">{stock["alpha_1m"]:+.1f}%</strong>')
            q_parts.append(f'52S: <strong style="color:#cbd5e1;">{stock["drawdown_52w"]:.1f}%</strong>')
            if stock.get("rel_vol") is not None:
                vc = "#facc15" if stock["rel_vol"] >= 1.5 else "#cbd5e1"
                q_parts.append(f'Vol: <strong style="color:{vc};">{stock["rel_vol"]}x</strong>')
            quant_strip = f"""
            <div style="margin-bottom: 6px; padding: 6px 10px; background-color: #07111f; border: 1px solid #1e293b; border-radius: 6px; font-size: 11px; color: #94a3b8; font-family: ui-monospace, monospace;">
              {" &nbsp;•&nbsp; ".join(q_parts)}
            </div>
            """

            f_parts = []
            if stock.get("forward_pe") is not None:
                f_parts.append(f'Fwd P/E: <strong style="color:#e2e8f0;">{stock["forward_pe"]}x</strong>')
            if stock.get("analyst_upside") is not None:
                uc = "#4ade80" if stock["analyst_upside"] >= 0 else "#f87171"
                f_parts.append(f'Cible Wall St.: <strong style="color:{uc};">{stock["analyst_upside"]:+.1f}%</strong>')
            if stock.get("op_margin") is not None:
                f_parts.append(f'Marge Op: <strong style="color:#e2e8f0;">{stock["op_margin"]}%</strong>')
            if stock.get("rev_growth") is not None:
                gc = "#4ade80" if stock["rev_growth"] >= 0 else "#f87171"
                f_parts.append(f'Croiss. CA: <strong style="color:{gc};">{stock["rev_growth"]:+.1f}%</strong>')
            if stock.get("insiders_60d"):
                f_parts.append(f'Insiders: <strong style="color:#fde047;">{html.escape(stock["insiders_60d"])}</strong>')
            if f_parts:
                funda_strip = f"""
                <div style="margin-bottom: 9px; padding: 6px 10px; background-color: #07111f; border: 1px solid #1e293b; border-radius: 6px; font-size: 11px; color: #94a3b8; font-family: ui-monospace, monospace;">
                  {" &nbsp;•&nbsp; ".join(f_parts)}
                </div>
                """
        elif terminal_url and tv_symbol:
            deep_link = html.escape(f"{terminal_url}?symbol={quote(tv_symbol)}", quote=True)
            price_line = f"""
            <div style="margin-top: 4px; font-size: 12.5px;">
              <a href="{deep_link}" style="color: #facc15; text-decoration: none; font-weight: 600;">📊 Voir la courbe en direct sur le Terminal →</a>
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
            points_html = "".join(
                f"""
                <tr>
                  <td style="padding: 8px 0; border-top: 1px solid #1e293b; font-size: 13.5px; line-height: 1.55; color: #e2e8f0;">
                    <span style="color: #facc15; font-weight: bold; margin-right: 6px;">▸</span>{html.escape(p.get('text', ''))}
                    {_source_link(p.get('url'), 'style="display: inline-block; margin-left: 6px; color: #facc15; text-decoration: none; font-weight: 600; font-size: 12.5px;"', 'Source →')}
                  </td>
                </tr>
                """
                for p in points
            )
            news_block = f'<table width="100%" cellpadding="0" cellspacing="0">{points_html}</table>'
        else:
            news_block = '<p style="margin: 6px 0 0 0; font-size: 13px; color: #64748b; font-style: italic;">Aucune actualité majeure détectée sur les dernières 24h.</p>'

        chart_col = ""
        if stock:
            chart_url = html.escape(_build_chart_url(stock), quote=True)
            m_sign = "+" if stock["month_pct"] >= 0 else ""
            m_color = "#4ade80" if stock["month_pct"] >= 0 else "#f87171"
            w_sign = "+" if stock["week_pct"] >= 0 else ""
            w_color = "#4ade80" if stock["week_pct"] >= 0 else "#f87171"
            img_tag = f'<img src="{chart_url}" width="220" height="127" alt="Graphique {company}" style="display: block; max-width: 100%; height: auto; border: 0;" />'
            if terminal_url and tv_symbol:
                deep_link = html.escape(f"{terminal_url}?symbol={quote(tv_symbol)}", quote=True)
                img_tag = f'<a href="{deep_link}" style="text-decoration: none;">{img_tag}</a>'
            chart_col = f"""
            <td width="235" valign="top" align="right" style="padding-left: 14px;">
              <div style="border: 1px solid #a16207; border-radius: 8px; padding: 6px; background-color: #07111f; text-align: center;">
                {img_tag}
                <div style="font-size: 11px; color: #94a3b8; margin-top: 5px; border-top: 1px solid #1e293b; padding-top: 4px; font-family: ui-monospace, monospace;">
                  5J : <strong style="color: {w_color};">{w_sign}{stock['week_pct']:.2f}%</strong> &nbsp;|&nbsp;
                  1M : <strong style="color: {m_color};">{m_sign}{stock['month_pct']:.2f}%</strong>
                </div>
              </div>
            </td>
            """

        return f"""
        <div style="background-color: #0c1626; border: 1px solid #facc15; border-left: 5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 14px;">
          <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 8px;">
            <tr>
              <td valign="top">
                <div style="font-size: 17px; font-weight: 700; color: #f8fafc;">{company}{earnings_badge}</div>
                {price_line}
              </td>
              <td align="right" valign="top" style="white-space: nowrap;">
                <span style="display: inline-block; background-color: {badge_bg}; color: {badge_color}; border: 1px solid {badge_border}; font-size: 11.5px; font-weight: 700; padding: 4px 9px; border-radius: 999px; margin-right: 4px;">{badge_label}</span>
                <span style="display: inline-block; background-color: {act_bg}; color: {act_color}; border: 1px solid {act_border}; font-size: 11.5px; font-weight: 800; padding: 4px 10px; border-radius: 6px; text-transform: uppercase;">{act_label}</span>
              </td>
            </tr>
          </table>
          {quant_strip}
          {funda_strip}
          {reason_block}
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr><td valign="top">{news_block}</td>{chart_col}</tr>
          </table>
        </div>
        """

    def render_page(cards_html: str) -> str:
        return f"""
    <!DOCTYPE html>
    <html lang="fr">
      <body style="margin: 0; padding: 0; background-color: #071221; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #071221; padding: 28px 12px;">
          <tr>
            <td align="center">
              <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 700px;">
                <tr>
                  <td style="background-color: #0b192c; background-image: linear-gradient(135deg, #0f2440 0%, #091526 62%, #0c221b 100%); border: 1.5px solid #facc15; border-top: 5px solid #facc15; border-radius: 12px; padding: 24px; color: #ffffff;">
                    <div style="font-size: 10.5px; font-weight: 700; letter-spacing: 2px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, monospace; margin-bottom: 8px;">
                      NYSE • NASDAQ • EURONEXT &nbsp;|&nbsp; {date_str}
                    </div>
                    <div style="font-size: 25px; font-weight: 800; color: #ffffff;">{logo(terminal_url, "📈")} Golden Bull Trading</div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 6px;">
                      {"Briefing — Régime de marché, Radar X, fondamentaux &amp; alertes (" + str(len(items)) + " valeurs)" if EMAIL_COMPANIES else "L'essentiel du matin"}
                    </div>
                    {terminal_cta}
                  </td>
                </tr>
                <tr><td style="height: 14px;"></td></tr>
                {alerts_html}
                {reminders_html}
                {results_html}
                {thermo_html}
                {regime_html}
                {sector_html}
                {portfolio_html}
                {radar_html}
                {macro_section_html}
                <tr><td>{cards_html}</td></tr>
                <tr>
                  <td align="center" style="padding: 16px 8px 4px 8px; font-size: 11.5px; color: #64748b; line-height: 1.5;">
                    {footer}
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """

    # --- Cartes détaillées seulement pour ce qui mérite l'attention, tableau compact pour le reste.
    # Gmail coupe les e-mails de plus de 102 Ko ("Message tronqué") : on reste en dessous.
    def priority(item: dict) -> float:
        name = str(item.get("company", ""))
        stock = market_data.get(name) or market_lookup.get(name.strip().lower())
        cfg = watchlist.get(name) or cfg_lookup.get(name.strip().lower(), {})
        score = 0.0
        if name.strip().lower() in portfolio_names:
            score += 100
        if str(item.get("action", "")).lower() in ("acheter", "vendre"):
            score += 50
        if stock and stock.get("earnings_soon"):
            score += 30
        if stock:
            move = abs(stock.get("day_pct") or 0)
            if move >= _alert_pct(cfg) * 0.6:
                score += 20 + move
        return score

    ranked = sorted(
        (it for it in items if priority(it) >= FOCUS_MIN_SCORE),
        key=priority,
        reverse=True,
    )[:MAX_DETAILED_CARDS]

    if not EMAIL_COMPANIES:  # l'essentiel seulement : les entreprises se lisent sur le terminal
        link_html = f"""
        <div style="background-color: #0c1626; border: 1.5px solid #facc15; border-radius: 10px; padding: 22px 20px; margin-bottom: 14px; text-align: center;">
          <div style="font-size: 16px; font-weight: 800; color: #f8fafc;">Les entreprises sont sur le terminal</div>
          <div style="font-size: 13.5px; line-height: 1.55; color: #cbd5e1; margin: 6px 0 16px 0;">Cours, graphiques, signaux et analyses IA de chaque valeur.</div>
          <a href="{html.escape(terminal_url, quote=True)}" style="display: inline-block; background-color: #facc15; color: #071221; text-decoration: none; font-weight: 800; font-size: 15px; padding: 13px 24px; border-radius: 8px;">🖥️ Ouvrir le terminal →</a>
        </div>
        """ if terminal_url else ""
        page = minify_html(render_page(link_html))
        print(f"E-mail du matin{' (version amis)' if for_friend else ''} : {len(page.encode('utf-8')) / 1024:.0f} Ko, sans les entreprises.")
        return page

    n_detailed = len(ranked)
    while True:
        focus = ranked[:n_detailed]
        focus_names = {str(it.get("company", "")) for it in focus}
        rest = sorted((it for it in items if str(it.get("company", "")) not in focus_names), key=priority, reverse=True)
        cards_html = "".join(render_card(it) for it in focus)
        cards_html += _build_compact_table(rest, market_data, market_lookup, watchlist, cfg_lookup, action_badges, terminal_url, bool(focus))
        page = minify_html(render_page(cards_html))
        size = len(page.encode("utf-8"))
        if size <= MAX_EMAIL_BYTES or n_detailed == 0:
            break
        n_detailed -= 1

    print(f"E-mail du matin{' (version amis)' if for_friend else ''} : {size / 1024:.0f} Ko, {n_detailed} carte(s) détaillée(s) + {len(rest)} valeur(s) en tableau.")
    if size > MAX_EMAIL_BYTES:
        print("Attention : l'e-mail reste au-dessus de la limite Gmail, il risque d'être tronqué.")
    return page


def morning_subject(date_str: str, alerts: list[dict] | None) -> str:
    has_high = any(a.get("level") == "high" for a in (alerts or []))
    prefix = "🚨 Alerte • " if has_high else "📈 "
    return f"{prefix}Golden Bull Trading — {date_str}"
