import html
import json
import os

import opportunites
import robot
from analytics import build_correlation_pane_html, build_regime_banner_html
from cache_manager import stale_text
from config import GH_REPO, WATCHLIST, format_price
from resultats import card_html

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _source_link(url: str | None, attrs: str, label: str) -> str:
    """Lien vers l'article, ou rien si l'IA n'a pas cité de source valide."""
    url = str(url or "").strip()
    if not url.startswith(("https://", "http://")):
        return ""
    return f'<a href="{html.escape(url, quote=True)}" {attrs}>{label}</a>'


NEW_TAB_ATTRS = 'target="_blank" rel="noopener"'


def _stale_tag(entry: dict | None) -> str:
    """Badge « ⚠︎ Cours du 21/12 » quand le cours affiché n'a pas pu être actualisé."""
    text = stale_text(entry)
    if not text:
        return ""
    return f'<span class="stale-tag" title="Yahoo Finance n\'a pas renvoyé de cours plus récent">⚠︎ {html.escape(text)}</span>'


def _stale_notice(market_data: dict, thermometer: list[dict]) -> str:
    """Bandeau en haut de page : quels cours ne sont pas à jour."""
    stocks = [name for name, st in market_data.items() if st]
    stale = [name for name in stocks if market_data[name].get("stale")]
    names = stale + [str(m.get("label", "")) for m in thermometer if m.get("stale")]
    if not names:
        return ""
    if stale and len(stale) == len(stocks):
        lead = "Aucun cours de la watchlist n'a pu être actualisé."
    else:
        shown = ", ".join(names[:8]) + (f" + {len(names) - 8} autre(s)" if len(names) > 8 else "")
        lead = f"Cours non actualisés : {shown}."
    return (
        f'<section class="stale-notice">⚠︎ <b>{html.escape(lead)}</b> '
        "Yahoo Finance n'a pas renvoyé de données récentes : le dernier cours connu est affiché, avec sa date.</section>"
    )


INDEX_CURRENCIES = {"^GSPC": "USD", "^IXIC": "USD", "^NDX": "USD", "^DJI": "USD", "^FCHI": "EUR", "^STOXX50E": "EUR", "^GDAXI": "EUR"}


def _currency_of(stock: dict) -> str:
    """Devise du cours, pour le simulateur ("" si inconnue). GBp = pence : le taux de change est celui de la livre."""
    code = stock.get("currency_code") or INDEX_CURRENCIES.get(stock.get("ticker", ""), "")
    return "GBP" if code == "GBp" else code


# Repères du simulateur, en plus du S&P 500 : (nom, ticker Yahoo, devise)
# Places que TradingView n'affiche pas dans son bandeau (un « ! » rouge à la place du cours) :
# Corée, Hong Kong et taux des États. Ces valeurs restent partout ailleurs sur le terminal.
NOT_IN_TICKER = ("KRX:", "HKEX:", "TVC:")

SIMULATOR_REFS = [
    ("Nasdaq 100", "^NDX", "USD"),
    ("CAC 40", "^FCHI", "EUR"),
    ("ETF MSCI World", "IWDA.AS", "EUR"),  # iShares Core MSCI World, coté à Amsterdam, dividendes réinvestis
    ("ETF Marchés émergents", "EMIM.AS", "EUR"),  # iShares Core MSCI EM IMI, coté à Amsterdam, dividendes réinvestis
]


def build_simulator_data(market_data: dict, spx_points: list[tuple], fetch_series) -> dict:
    """S&P 500 et taux de change sur 1 an : le simulateur « Et si ? » compte en euros."""
    def compact(points):
        return [{"d": d.isoformat(), "p": round(p, 4)} for d, p in points]

    codes = {"USD"} | {_currency_of(st) for st in market_data.values() if st}
    fx = {}
    for code in sorted(codes - {"", "EUR"}):
        points = fetch_series(f"EUR{code}=X")
        if points:
            fx[code] = compact(points)
    refs = [{"name": name, "cur": cur, "points": compact(fetch_series(ticker))} for name, ticker, cur in SIMULATOR_REFS]
    print("Repères des graphiques : " + ", ".join(f"{r['name']} ({len(r['points'])} j, {r['points'][-1]['p']})" for r in refs if r["points"]) + ".")
    return {"spx": compact(spx_points), "fx": fx, "refs": [r for r in refs if len(r["points"]) > 1]}


def _upcoming_events(market_data: dict) -> list[dict]:
    """Onglet « Rendez-vous » : une entrée par valeur suivie, avec ses dates connues."""
    return [
        {"name": name, "events": (market_data.get(name) or {}).get("events") or []}
        for name, cfg in WATCHLIST.items()
        if cfg.get("yf") and not cfg["yf"].startswith("^")
    ]


def _risk_assets(market_data: dict) -> list[dict]:
    """Onglet « Risques » : les valeurs suivies (hors indices et taux) ; les cours sont déjà dans COMPARE_DATA."""
    return [
        {"name": name, "beta": stock.get("beta"), "country": stock.get("country") or ""}
        for name, cfg in WATCHLIST.items()
        if (stock := market_data.get(name)) and stock.get("series_1y") and not str(cfg.get("yf") or "").startswith("^")
    ]


def _radar_people(path: str = "radar.json") -> list[dict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return [p for p in json.load(f) if isinstance(p, dict) and p.get("name")]
    except (OSError, ValueError, TypeError):
        return []


THERMO_ICONS = {"VIX": "vix", "US 10Y": "us10y", "EUR/USD": "eurusd", "Or": "gold", "Brent": "brent", "SOX Semi": "sox"}


# Mêmes dessins que les logos de template.html, découpés en morceaux pour s'animer au passage de la souris (style.css).
# "x" : morceau caché au repos.
FUN_ICONS = {
    "vix": '<g class="head"><circle class="f" cx="24" cy="24" r="18"/><circle cx="17.5" cy="19.5" r="4"/><circle cx="30.5" cy="19.5" r="4"/>'
           '<g class="look"><circle cx="17.5" cy="19.5" r=".6"/><circle cx="30.5" cy="19.5" r=".6"/></g><path class="brows" d="M12.5 12.5l4-2.5M35.5 12.5l-4-2.5"/>'
           '<path class="g mouth" d="M14 33l3.5-4.5 4 5.5 4-7 4 6.5 4.5-4"/></g>'
           '<path class="g gf x sweat1" d="M5 8c1.500 2.200 2.400 3.400 2.400 4.800a2.400 2.400 0 0 1-4.800 0C2.600 11.400 3.500 10.200 5 8z"/>'
           '<path class="g gf x sweat2" d="M43 8c1.500 2.200 2.400 3.400 2.400 4.800a2.400 2.400 0 0 1-4.800 0C40.600 11.400 41.500 10.200 43 8z"/>',
    "us10y": '<g class="x coin1"><circle class="f" cx="19" cy="13" r="3.500"/></g><g class="x coin2"><circle class="g gf" cx="29" cy="13" r="3.500"/></g>'
             '<path d="M7 41h34M10 36.5h28"/><path class="col c1" d="M13.5 20v12"/><path class="col c2" d="M20.5 20v12"/><path class="col c3" d="M27.5 20v12"/><path class="col c4" d="M34.5 20v12"/>'
             '<g class="roof"><path class="f" d="M24 6l17 9.5H7z"/><path d="M10 15.5h28"/><circle class="g gf" cx="24" cy="11.8" r="1.5"/></g>',
    "eurusd": '<g class="euro"><g class="spin"><circle class="f" cx="17.5" cy="18.5" r="12"/><path d="M22 14.2a5.8 5.8 0 1 0 0 8.6M10.5 17h7M10.5 20h7"/></g></g>'
              '<g class="dollar"><g class="spin"><path class="g" d="M32.3 20.2a11 11 0 1 1-13.2 13.5"/>'
              '<path class="g" d="M34 25.8c-1-1.3-2.3-1.7-3.7-1.7-2 0-3.6 1-3.6 2.8 0 4 7.6 2 7.6 6 0 1.9-1.7 3-3.9 3-1.7 0-3.2-.6-4.2-2M30.4 22v16"/></g></g>',
    "gold": '<g class="base1"><path class="f" d="M9 25h12l4 13H5z"/></g><g class="base2"><path class="f" d="M27 25h12l4 13H23z"/></g>'
            '<g class="top"><path class="f" d="M18 9h12l4 12H14z"/><path d="M18 9l2.5 4.5h7L30 9M20.5 13.5L18.5 21M27.5 13.5l2 7.5"/></g><path class="g star" d="M39 6v7M35.5 9.5h7"/>',
    "brent": '<g class="barrel"><path class="f" d="M11 9h26v32H11z" stroke="none"/><path d="M9 9h30M9 41h30M11 9c-1.5 5-1.5 11 0 16s1.5 11 0 16M37 9c1.5 5 1.5 11 0 16s-1.5 11 0 16M10 19.5h28M10 30.5h28"/>'
             '<path class="g gf drop" d="M24 13c3.5 5 5.5 8 5.5 11.5a5.5 5.5 0 0 1-11 0C18.5 21 20.5 18 24 13z"/>'
             '<path class="g x hic" d="M18 5c0-3 3-3 3-6M27 5c0-3 3-3 3-6"/></g>',
    "sox": '<g class="chip"><path class="legs1" d="M17 8V13M24 35v5M31 8V13M8 17h5M35 24h5M8 31h5"/><path class="legs2" d="M17 35v5M24 8V13M31 35v5M35 17h5M8 24h5M35 31h5"/>'
           '<rect class="f" x="13" y="13" width="22" height="22" rx="3"/><rect class="g gf core" x="19" y="19" width="10" height="10" rx="1.5"/>'
           '<g class="x face"><circle cx="19.5" cy="21" r="1.400"/><circle cx="28.5" cy="21" r="1.400"/><path class="g" d="M18 27c2 4.500 10 4.500 12 0z"/></g></g>',
}


def _thermo_icon(label: str) -> str:
    kind = THERMO_ICONS.get(label)
    return f'<svg class="ico thermo-ico fun fun-{kind}" viewBox="0 0 48 48" aria-hidden="true">{FUN_ICONS[kind]}</svg>' if kind else ""


def _signal(kind: str, label: str) -> str:
    """Libellé d'un signal avec son logo (dessiné dans template.html)."""
    return f'<svg class="ico sig" aria-hidden="true"><use href="#ico-{kind}" /></svg>{label}'


def _mini_chart(item: dict) -> str:
    """Emplacement du petit graphique d'un mois, dessiné par miniChart() dans template.html."""
    vals = item.get("series") or []
    if len(vals) < 5 or not vals[0]:
        return ""
    days = item.get("days") or []
    good = (vals[-1] >= vals[0]) != bool(item.get("invert_color"))  # même sens que la couleur du chiffre
    data = json.dumps({"v": vals, "d": days if len(days) == len(vals) else [], "good": good})
    return f'<div class="hm-mini" data-mini="{html.escape(data, quote=True)}"></div>'


def _thermo_month(item: dict) -> str:
    vals = item.get("series") or []
    if len(vals) < 5 or not vals[0]:
        return ""
    move = (vals[-1] / vals[0] - 1) * 100
    cls = "pos" if (move >= 0) != bool(item.get("invert_color")) else "neg"
    return f'<span class="thermo-month">1 mois <b class="{cls}">{move:+.1f}%</b></span>'


def _home_data(items: list[dict], overview: str, macro: list[dict], regime: dict, track: dict) -> dict:
    """Page d'accueil : le résumé de ce que les autres sections détaillent."""
    actions = [str(i.get("action", "")).lower().strip() for i in items if not i.get("ai_failed")]
    week = track["horizons"].get("1s")
    buys = [i["company"] for i in items if not i.get("ai_failed") and str(i.get("action", "")).lower().strip() == "acheter"]
    return {
        "overview": overview or "",
        "macro": [
            {"category": str(m.get("category") or "Marchés").strip(), "cls": resolve_cat_css_class(str(m.get("category") or "")),
             "title": str(m.get("title") or ""), "url": str(m.get("url") or "")}
            for m in macro or []
        ],
        "regime": {"score": regime["score"], "label": regime["label"], "breadth": regime.get("breadth_pct")} if regime else None,
        "signals": {a: actions.count(a) for a in ("acheter", "attendre", "vendre")},
        "buys": buys,
        "track": {"wins": week["wins"], "count": week["count"]} if week else None,
    }


def _json_script(data) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def resolve_cat_css_class(cat_raw: str) -> str:
    key = cat_raw.strip().lower()
    if "géopolit" in key or "geopolit" in key:
        return "cat-geo"
    if "science" in key or "recherche" in key or "tech" in key:
        return "cat-sci"
    if "politique" in key:
        return "cat-pol"
    if "banque" in key:
        return "cat-cb"
    if "entreprise" in key:
        return "cat-corp"
    return "cat-mkt"


def build_track_record_pane_html(tr: dict) -> str:
    def pct_html(val: float | None, suffix: str = "%") -> str:
        if val is None:
            return '<span class="muted">—</span>'
        cls = "pos" if val >= 0 else "neg"
        return f'<span class="{cls}">{val:+.2f}{suffix}</span>'

    def render_kpi(label: str, stats: dict | None, wait_txt: str) -> str:
        if not stats:
            return f"""
            <div class="tr-kpi">
              <span class="tr-kpi-lbl">{label}</span>
              <span class="tr-kpi-val muted">En attente</span>
              <span class="tr-kpi-sub">{wait_txt}</span>
            </div>
            """
        cls = "pos" if stats["win_rate"] >= 50 else "neg"
        spx_line = ""
        if stats["avg_vs_spx"] is not None:
            spx_line = f'<span class="tr-kpi-sub">vs S&amp;P 500 : {pct_html(stats["avg_vs_spx"], " pts")} • battu {stats["beat_spx"]}/{stats["spx_count"]}</span>'
        return f"""
        <div class="tr-kpi">
          <span class="tr-kpi-lbl">{label} ({stats['count']} signaux)</span>
          <span class="tr-kpi-val {cls}">{stats['win_rate']}% <small>gagnants ({stats['wins']}/{stats['count']})</small></span>
          <span class="tr-kpi-sub">Perf. moy. : {pct_html(stats['avg_dir'])}</span>
          {spx_line}
        </div>
        """

    def render_extreme(title: str, r: dict | None, cls: str) -> str:
        if not r:
            return f'<div class="tr-kpi"><span class="tr-kpi-lbl">{title}</span><span class="tr-kpi-val muted">—</span><span class="tr-kpi-sub">Aucun résultat à {tr["ref_label"]}</span></div>'
        return (
            f'<div class="tr-kpi"><span class="tr-kpi-lbl">{title} ({tr["ref_label"]})</span>'
            f'<span class="tr-kpi-val {cls}">{html.escape(r["company"])}</span>'
            f'<span class="tr-kpi-sub {cls}">{r["dir_pct"]:+.1f}% ({r["action"].upper()} le {r["date"]})</span></div>'
        )

    rows_html = ""
    for r in tr["rows"]:
        act_cls = "act-buy" if r["action"] == "acheter" else "act-sell"
        act_lbl = _signal("buy", "Acheter") if r["action"] == "acheter" else _signal("sell", "Vendre")
        h1s = r["horizons"].get("1s")
        h1m = r["horizons"].get("1m")

        if r["entry"] is None:
            entry_html = '<span class="muted">clôture à venir</span>'
        else:
            entry_html = f'{format_price(r["entry"])}{r["currency"]} <span class="muted">({r["entry_date"]})</span>'

        if h1m:
            final = h1m["dir_pct"] > 0
            status_html = '<span class="tr-status win">✅ Gagné</span>' if final else '<span class="tr-status loss">❌ Perdu</span>'
        elif r["live_dir"] is not None:
            status_html = f'<span class="tr-status pending">⏳ En cours {r["live_dir"]:+.1f}%</span>'
        else:
            status_html = '<span class="tr-status pending">⏳ En attente</span>'

        vs = (h1m or h1s or {}).get("vs_spx")
        rows_html += f"""
        <tr>
          <td class="mono">{r['date']} <span class="muted">(J+{r['age']})</span></td>
          <td><strong>{html.escape(r['company'])}</strong></td>
          <td><span class="action-pill {act_cls}">{act_lbl}</span></td>
          <td class="mono num">{entry_html}</td>
          <td class="mono num">{pct_html(h1s['dir_pct'] if h1s else None)}</td>
          <td class="mono num">{pct_html(h1m['dir_pct'] if h1m else None)}</td>
          <td class="mono num">{pct_html(vs, " pts")}</td>
          <td class="num">{status_html}</td>
        </tr>
        """

    if not rows_html:
        rows_html = '<tr><td colspan="8" class="muted" style="text-align:center; padding: 24px;">Aucun signal Acheter ou Vendre enregistré pour le moment.</td></tr>'

    horizons = tr["horizons"]
    return f"""
    <div class="panel">
      <div class="panel-bar">
        <span><svg class="ico" aria-hidden="true"><use href="#ico-track" /></svg>Track Record IA — Performance réelle des signaux ({tr['total_logged']} archivés)</span>
        <span class="sym">Entrée à la clôture suivant le signal • comparé au S&amp;P 500</span>
      </div>
      <div class="tr-body">
        <div class="tr-kpis">
          {render_kpi("À 1 semaine", horizons.get("1s"), "Résultat 5 séances après l'entrée")}
          {render_kpi("À 1 mois", horizons.get("1m"), "Résultat 21 séances après l'entrée")}
          {render_extreme("🏆 Meilleur appel", tr["best"], "pos")}
          {render_extreme("⚠️ Pire appel", tr["worst"], "neg")}
        </div>
        <p class="muted" style="font-size: 11.5px; margin: 0 0 10px 0;">
          Les performances sont vues du côté du signal : une baisse après « Vendre » compte en positif.
          « vs S&amp;P 500 » = écart avec l'indice sur les mêmes dates (positif = le signal a battu le marché).
        </p>
        <div class="table-scroll">
          <table class="pro-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Valeur</th>
                <th>Signal IA</th>
                <th class="num">Entrée</th>
                <th class="num">1 semaine</th>
                <th class="num">1 mois</th>
                <th class="num">vs S&amp;P 500</th>
                <th class="num">Statut</th>
              </tr>
            </thead>
            <tbody>{rows_html}</tbody>
          </table>
        </div>
      </div>
    </div>
    """


def build_radar_x_pane_html(radar_items: list[dict]) -> str:
    cards = ""
    for r in radar_items:
        person = html.escape(r.get("person", "Influenceur"))
        handle = html.escape(r.get("handle", ""))
        cat_raw = r.get("category", "Marchés").strip()
        cat_cls = resolve_cat_css_class(cat_raw)
        lvl = r.get("impact_level", "moyen").strip().lower()
        lvl_lbl = "🔥 Impact Fort" if lvl == "fort" else "● Impact Moyen"
        lvl_cls = "radar-lvl-high" if lvl == "fort" else "radar-lvl-mid"
        headline = html.escape(r.get("headline", ""))
        quote_txt = html.escape(r.get("quote", ""))
        impact_txt = html.escape(r.get("market_impact", ""))
        src_link = _source_link(r.get("url"), 'target="_blank" rel="noopener"', "Source →")

        cards += f"""
        <article class="radar-card">
          <div class="radar-top">
            <div>
              <div class="radar-author">{person}</div>
              <div class="radar-handle">{handle}</div>
            </div>
            <div class="radar-tags">
              <span class="cat-tag {cat_cls}">{html.escape(cat_raw)}</span>
              <span class="radar-lvl {lvl_cls}">{lvl_lbl}</span>
            </div>
          </div>
          <h4>{headline}</h4>
          <blockquote class="radar-quote">« {quote_txt} »</blockquote>
          <p class="radar-effect">{impact_txt} {src_link}</p>
        </article>
        """

    if not cards:
        cards = '<p class="ras-text" style="padding: 16px;">Aucune sortie X ou déclaration majeure détectée sur les dernières 36h.</p>'

    return f"""
    <div class="panel">
      <div class="panel-bar">
        <span><svg class="ico" aria-hidden="true"><use href="#ico-radar" /></svg>Radar Influence &amp; Pouvoir — Posts X &amp; Déclarations clés</span>
        <span class="sym">Filtré par IA • 36h</span>
      </div>
      <div class="flt-group rd-tabs" id="rd-tabs">
        <button type="button" class="flt-btn active" data-view="rd-news">📡 Déclarations</button>
        <button type="button" class="flt-btn" data-view="rd-people">👥 Personnes suivies (<span id="rd-count">0</span>)</button>
      </div>
      <div class="radar-grid" id="rd-news">{cards}</div>
      <div class="rd-people" id="rd-people" hidden>
        <form class="rd-form" id="rd-form" autocomplete="off" hidden>
          <input type="text" id="rd-name" class="search-input" maxlength="60" autocapitalize="words" spellcheck="false" enterkeyhint="done" aria-label="Personne à ajouter" placeholder="Personne (ex. Warren Buffett)" />
          <select id="rd-lang" class="sort-select" aria-label="Langue des articles à chercher">
            <option value="both">Presse FR + EN</option>
            <option value="en">Presse EN</option>
            <option value="fr">Presse FR</option>
          </select>
          <button type="submit" class="wl-save-btn">Ajouter</button>
        </form>
        <p class="wl-quick-msg" id="rd-msg" role="status"></p>
        <ul class="rd-list" id="rd-list"></ul>
        <p class="tool-note">Le terminal cherche ce que la presse rapporte de leurs posts et déclarations sur 36 h, puis l'IA garde les plus importants (9 au maximum). Une personne suivie n'apparaît donc pas forcément chaque jour.</p>
      </div>
    </div>
    """


def build_terminal_html(
    items: list[dict],
    market_overview: str,
    macro_highlights: list[dict],
    thermometer: list[dict],
    sector_pulse: list[dict],
    track_record: dict,
    radar_x: list[dict],
    regime: dict,
    corr_data: dict,
    market_data: dict,
    updated_str: str,
    changes: str = "",
    simulator: dict | None = None,
    zonebourse: dict | None = None,
    robot_state: dict | None = None,
    finds: dict | None = None,
    template_path: str = "template.html",
    style_path: str = "style.css",
) -> str:
    badges = {
        "haussier": ("▲ Haussier", "badge-up"),
        "baissier": ("▼ Baissier", "badge-down"),
        "neutre": ("● Neutre", "badge-neutral"),
        "ras": ("— RAS", "badge-ras"),
    }
    action_badges = {
        "acheter": (_signal("buy", "Acheter"), "act-buy"),
        "vendre": (_signal("sell", "Vendre"), "act-sell"),
        "attendre": (_signal("hold", "Attendre"), "act-hold"),
    }
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    cfg_lookup = {k.strip().lower(): v for k, v in WATCHLIST.items()}

    ticker_symbols = []
    assets_list = []
    sectors_seen = []
    compare_series = []

    for name, cfg in WATCHLIST.items():
        sec = cfg.get("sector", "Autres")
        if sec not in sectors_seen:
            sectors_seen.append(sec)
        tv_sym = cfg.get("tv", "")
        stock = market_data.get(name)
        if tv_sym:
            if not tv_sym.upper().startswith(NOT_IN_TICKER):
                ticker_symbols.append({"proName": tv_sym, "title": name})
            assets_list.append({
                "name": name,
                "tv": tv_sym,
                "price": format_price(stock["last_price"]) + stock["currency"] if stock else "",
                "dayPct": round(stock["day_pct"], 2) if stock else None,
                "stale": stock.get("stale") if stock else None,
            })
        if stock and stock.get("series_1y"):
            compare_series.append({
                "name": name,
                "sector": sec,
                "cur": _currency_of(stock),
                "points": stock["series_1y"],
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
    compare_json = json.dumps(compare_series, ensure_ascii=False).replace("</", "<\\/")
    watchlist_json = json.dumps(list(WATCHLIST.values()), ensure_ascii=False).replace("</", "<\\/")
    gh_repo_json = json.dumps(GH_REPO, ensure_ascii=False)

    thermo_bar_html = ""
    if thermometer:
        t_items = ""
        for m in thermometer:
            is_pos = m["pct"] >= 0
            sign = "+" if is_pos else ""
            cls = ("neg" if is_pos else "pos") if m["invert_color"] else ("pos" if is_pos else "neg")
            t_items += f"""
            <div class="thermo-card">
              <div class="thermo-txt">
              <span class="thermo-lbl">{html.escape(m['label'])}</span>
              <span class="thermo-val">{html.escape(m['value_str'])}</span>
              <span class="thermo-pct {cls}">{sign}{m['pct']:.2f}%</span>
              {_thermo_month(m)}
              {_stale_tag(m)}
              </div>
              {_mini_chart(m)}
              {_thermo_icon(m['label'])}
            </div>
            """
        thermo_bar_html = f'<section class="thermo-bar">{t_items}</section>'

    sector_bar_html = ""
    if sector_pulse:
        s_items = ""
        for sp in sector_pulse:
            d_cls = "pos" if sp["day_pct"] >= 0 else "neg"
            m_cls = "pos" if sp["month_pct"] >= 0 else "neg"
            s_items += f"""
            <div class="sector-chip {'up' if sp["day_pct"] >= 0 else 'down'}">
              <span class="sector-name">{html.escape(sp['sector'])} <small>({sp['count']})</small></span>
              <span class="sector-vals">
                <span class="sector-day"><b class="{d_cls}">{sp['day_pct'] + 0.0:+.2f}%</b> <span class="muted">24h</span></span>
                <span class="sector-month"><b class="{m_cls}">{sp['month_pct'] + 0.0:+.1f}%</b> <span class="muted">1M</span></span>
              </span>
            </div>
            """
        sector_bar_html = f"""
        <section class="sector-pulse">
          <div class="sector-pulse-lbl"><svg class="ico" aria-hidden="true"><use href="#ico-pulse" /></svg>Pouls Sectoriel</div>
          <div class="sector-pulse-grid" style="--cols: {len(sector_pulse) if len(sector_pulse) < 7 else (len(sector_pulse) + 1) // 2};">{s_items}</div>
        </section>
        """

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
            m_link = _source_link(m.get("url"), 'target="_blank" rel="noopener"', "Source →")
            macro_cards += f"""
            <div class="macro-item">
              <div class="macro-item-head">
                <span class="cat-tag {cat_cls}">{html.escape(cat_raw)}</span>
                <h4>{m_title}</h4>
              </div>
              <p>{m_impact} {m_link}</p>
            </div>
            """
        macro_box_html = f"""
        <section class="macro-box">
          <div class="macro-bar">
            <span><svg class="ico" aria-hidden="true"><use href="#ico-key" /></svg>À retenir — Macro, Politique, Géopolitique &amp; Science</span>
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
    screener_rows_html = ""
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
        funda_html = ""
        day_pct_val = 0.0
        month_pct_val = 0.0
        alpha_val = -999.0
        rsi_val = 50.0
        mm50_val = -999.0
        pe_val = 9999.0
        upside_val = -999.0
        price_display = "—"
        day_display = "—"
        day_cls = "muted"
        m_display = "—"
        m_cls = "muted"
        alpha_display = "—"
        alpha_cls = "muted"
        rsi_display = "—"
        rsi_cls = ""
        mm50_display = "—"
        mm50_cls = "muted"
        pe_display = "—"
        up_display = "—"
        up_cls = "muted"

        if stock:
            day_pct_val = stock["day_pct"]
            month_pct_val = stock["month_pct"]
            price_display = f"{format_price(stock['last_price'])}{stock['currency']}"
            d_sign = "+" if stock["day_pct"] >= 0 else ""
            day_cls = "pos" if stock["day_pct"] >= 0 else "neg"
            day_display = f"{d_sign}{stock['day_pct']:.2f}%"

            m_sign = "+" if stock["month_pct"] >= 0 else ""
            m_cls = "pos" if stock["month_pct"] >= 0 else "neg"
            m_display = f"{m_sign}{stock['month_pct']:.2f}%"

            tm_sign = "+" if stock["three_month_pct"] >= 0 else ""
            tm_cls = "pos" if stock["three_month_pct"] >= 0 else "neg"

            price_html = (
                f'<div class="card-price">'
                f'<span class="price-val">{price_display}</span>'
                f'{_stale_tag(stock)}'
                f'<span class="{day_cls}">{day_display} (24h)</span>'
                f'<span class="sep">•</span>'
                f'<span class="{m_cls}">{m_display} (1M)</span>'
                f'<span class="sep">•</span>'
                f'<span class="{tm_cls}">{tm_sign}{stock["three_month_pct"]:.2f}% (3M)</span>'
                f'</div>'
            )

            q_chips = []
            if stock.get("rsi14") is not None:
                rsi_val = stock["rsi14"]
                rsi_display = f"{stock['rsi14']}"
                rsi_cls = "pos" if stock["rsi14"] < 35 else ("neg" if stock["rsi14"] > 70 else "")
                q_chips.append(f'<span class="q-chip">RSI14 <b class="{rsi_cls}">{stock["rsi14"]}</b></span>')
            if stock.get("vs_mm50") is not None:
                mm50_val = stock["vs_mm50"]
                mm50_cls = "pos" if stock["vs_mm50"] >= 0 else "neg"
                mm50_display = f"{stock['vs_mm50']:+.1f}%"
                q_chips.append(f'<span class="q-chip">MM50 <b class="{mm50_cls}">{mm50_display}</b></span>')
            if stock.get("vs_mm200") is not None:
                c200 = "pos" if stock["vs_mm200"] >= 0 else "neg"
                q_chips.append(f'<span class="q-chip">MM200 <b class="{c200}">{stock["vs_mm200"]:+.1f}%</b></span>')
            if stock.get("alpha_1m") is not None:
                alpha_val = stock["alpha_1m"]
                alpha_cls = "pos" if stock["alpha_1m"] >= 0 else "neg"
                alpha_display = f"{stock['alpha_1m']:+.1f}%"
                q_chips.append(f'<span class="q-chip">Alpha 1M <b class="{alpha_cls}">{alpha_display}</b></span>')
            q_chips.append(f'<span class="q-chip">52S <b>{stock["drawdown_52w"]:.1f}%</b></span>')
            if stock.get("rel_vol") is not None:
                vc = "warn" if stock["rel_vol"] >= 1.5 else ""
                q_chips.append(f'<span class="q-chip">Vol <b class="{vc}">{stock["rel_vol"]}x</b></span>')
            if stock.get("ma_signal") in ("Golden Cross", "Death Cross"):
                mc = "pos" if stock["ma_signal"] == "Golden Cross" else "neg"
                q_chips.append(f'<span class="q-chip"><b class="{mc}">★ {stock["ma_signal"]}</b></span>')

            buy_b = cfg.get("buy_below")
            sell_a = cfg.get("sell_above")
            if buy_b is not None:
                q_chips.append(f'<span class="q-chip">🎯 Achat ≤ <b>{buy_b}</b></span>')
            if sell_a is not None:
                q_chips.append(f'<span class="q-chip">🎯 Vente ≥ <b>{sell_a}</b></span>')
            quant_html = f'<div class="quant-row">{"".join(q_chips)}</div>'

            f_chips = []
            if stock.get("forward_pe") is not None:
                pe_val = stock["forward_pe"]
                pe_display = f"{stock['forward_pe']}x"
                f_chips.append(f'<span class="q-chip funda">Fwd P/E <b>{pe_display}</b></span>')
            if stock.get("analyst_upside") is not None:
                upside_val = stock["analyst_upside"]
                up_cls = "pos" if stock["analyst_upside"] >= 0 else "neg"
                up_display = f"{stock['analyst_upside']:+.1f}%"
                f_chips.append(f'<span class="q-chip funda">Cible Wall St. <b class="{up_cls}">{up_display}</b></span>')
            if stock.get("op_margin") is not None:
                f_chips.append(f'<span class="q-chip funda">Marge <b>{stock["op_margin"]}%</b></span>')
            if stock.get("rev_growth") is not None:
                gc = "pos" if stock["rev_growth"] >= 0 else "neg"
                f_chips.append(f'<span class="q-chip funda">CA <b class="{gc}">{stock["rev_growth"]:+.1f}%</b></span>')
            if stock.get("beta") is not None:
                f_chips.append(f'<span class="q-chip funda">Bêta <b>{stock["beta"]}</b></span>')
            if stock.get("short_pct") is not None:
                sc = "neg" if stock["short_pct"] >= 8 else ""
                f_chips.append(f'<span class="q-chip funda">Short <b class="{sc}">{stock["short_pct"]}%</b></span>')
            if stock.get("insiders_60d"):
                f_chips.append(f'<span class="q-chip funda">Insiders <b class="warn">{html.escape(stock["insiders_60d"])}</b></span>')
            if f_chips:
                funda_html = f'<div class="quant-row">{"".join(f_chips)}</div>'
        elif not cfg.get("yf"):
            price_html = (
                '<div class="card-price"><span class="warn">⚠︎ Symbole boursier introuvable : '
                "vérifie le nom, ou indique le symbole dans ⚙️ Ma Watchlist</span></div>"
            )

        reason_html = ""
        if action_reason:
            why = html.escape(item.get("change_reason") or "")
            why_html = f'<div class="signal-why">🔁 Signal changé : {why}</div>' if why else ""
            reason_html = f'<div class="action-note {act_cls}-border"><strong>Analyse IA ({act_label}) :</strong> {action_reason}{why_html}</div>'

        if points:
            li_html = "".join(
                f'<li><span class="arrow">▸</span>{html.escape(p.get("text", ""))} '
                f'{_source_link(p.get("url"), NEW_TAB_ATTRS, "Source →")}</li>'
                for p in points
            )
            news_html = f'<ul class="news-list">{li_html}</ul>'
        else:
            news_html = '<p class="ras-text">Aucune actualité majeure détectée sur les dernières 24h.</p>'

        btn_html = ""
        mini_btn = ""
        if tv_sym:
            safe_tv = html.escape(tv_sym, quote=True)
            safe_name = html.escape(raw_company, quote=True)
            btn_html = f'<button class="load-chart-btn" data-tv="{safe_tv}" data-name="{safe_name}">📊 Charger sur TradingView</button>'
            mini_btn = f'<button class="mini-tv-btn" data-tv="{safe_tv}" data-name="{safe_name}" title="Ouvrir sur TradingView">📈</button>'

        cards_html += f"""
        <article class="card"
                 data-index="{idx}"
                 data-name="{html.escape(raw_company.lower(), quote=True)}"
                 data-sector="{html.escape(sector, quote=True)}"
                 data-action="{html.escape(action, quote=True)}"
                 data-daypct="{day_pct_val:.4f}"
                 data-rsi="{rsi_val:.2f}"
                 data-upside="{upside_val:.2f}">
          <div>
            <div class="card-head">
              <div>
                <div class="card-title-row">
                  <h3>{company}</h3>
                  {earnings_tag}
                </div>
                <div class="card-sector">{html.escape(sector)}</div>
              </div>
              <div class="badges-wrap">
                <span class="badge {badge_cls}">{badge_label}</span>
                <span class="action-pill {act_cls}">{act_label}</span>
              </div>
            </div>
            {price_html}
            {card_html(stock)}
            {quant_html}
            {funda_html}
            {reason_html}
            {news_html}
          </div>
          <div class="card-foot">{btn_html}</div>
        </article>
        """

        screener_rows_html += f"""
        <tr class="scr-row"
            data-index="{idx}"
            data-name="{html.escape(raw_company.lower(), quote=True)}"
            data-sector="{html.escape(sector, quote=True)}"
            data-action="{html.escape(action, quote=True)}"
            data-daypct="{day_pct_val:.4f}"
            data-monthpct="{month_pct_val:.4f}"
            data-alpha="{alpha_val:.4f}"
            data-rsi="{rsi_val:.2f}"
            data-mm50="{mm50_val:.4f}"
            data-pe="{pe_val:.2f}"
            data-upside="{upside_val:.2f}">
          <td><strong>{company}</strong> {earnings_tag}</td>
          <td class="muted">{html.escape(sector)}</td>
          <td class="mono num price-val">{price_display}{_stale_tag(stock)}</td>
          <td class="mono num {day_cls}">{day_display}</td>
          <td class="mono num {m_cls}">{m_display}</td>
          <td class="mono num {alpha_cls}">{alpha_display}</td>
          <td class="mono num {rsi_cls}">{rsi_display}</td>
          <td class="mono num {mm50_cls}">{mm50_display}</td>
          <td class="mono num">{pe_display}</td>
          <td class="mono num {up_cls}">{up_display}</td>
          <td><span class="action-pill {act_cls}">{act_label}</span></td>
          <td class="num">{mini_btn}</td>
        </tr>
        """

    track_record_pane_html = build_track_record_pane_html(track_record)
    radar_x_pane_html = build_radar_x_pane_html(radar_x)
    regime_bar_html = build_regime_banner_html(regime)
    corr_pane_html = build_correlation_pane_html(corr_data)

    tpl_full = template_path if os.path.isabs(template_path) else os.path.join(BASE_DIR, template_path)
    css_full = style_path if os.path.isabs(style_path) else os.path.join(BASE_DIR, style_path)

    with open(tpl_full, "r", encoding="utf-8") as f:
        template = f.read()
    with open(css_full, "r", encoding="utf-8") as f:
        style_css = f.read()

    return (
        template
        .replace("__STYLE_CSS__", style_css)
        .replace("__TICKER_CONFIG__", ticker_config)
        .replace("__UPDATED__", html.escape(updated_str))
        .replace("__STALE_NOTICE__", _stale_notice(market_data, thermometer))
        .replace("__CHANGES__", changes)
        .replace("__HOME_JSON__", _json_script(_home_data(items, market_overview, macro_highlights, regime, track_record)))
        .replace("__ZONEBOURSE_JSON__", _json_script(zonebourse or {}))
        .replace("__RISK_JSON__", _json_script(_risk_assets(market_data)))
        .replace("__RADAR_JSON__", _json_script(_radar_people()))
        .replace("__EVENTS_JSON__", _json_script(_upcoming_events(market_data)))
        .replace("__SIMULATOR_JSON__", _json_script(simulator or {"spx": [], "fx": {}, "refs": []}))
        .replace("__THERMO_BAR__", thermo_bar_html)
        .replace("__REGIME_BAR__", regime_bar_html)
        .replace("__SECTOR_BAR__", sector_bar_html)
        .replace("__MACRO_BOX__", macro_box_html)
        .replace("__FINDS_PANE__", opportunites.page_html(finds))
        .replace("__ROBOT_PANE__", robot.page_html(robot_state))
        .replace("__ROBOT_JSON__", _json_script((robot_state or {}).get("courbe", [])))
        .replace("__TRACK_RECORD_PANE__", track_record_pane_html)
        .replace("__RADAR_X_PANE__", radar_x_pane_html)
        .replace("__CORR_PANE__", corr_pane_html)
        .replace("__SECTOR_BTNS__", sector_btns)
        .replace("__SCREENER_ROWS__", screener_rows_html)
        .replace("__CARDS_HTML__", cards_html)
        .replace("__ASSETS_JSON__", assets_json)
        .replace("__COMPARE_JSON__", compare_json)
        .replace("__WATCHLIST_JSON__", watchlist_json)
        .replace("__GH_REPO_JSON__", gh_repo_json)
    )
