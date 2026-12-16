import html
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo
import feedparser
import yfinance as yf
from google import genai
from google.genai import types

# ==========================================
# MODIFIE TA WATCHLIST ICI :
# "yf" = ticker Yahoo Finance (laisse "" s'il n'existe pas sur Yahoo Finance)
# "tv" = symbole TradingView
# "query" (optionnel) = recherche Google News personnalisée
WATCHLIST = {
    "Schneider Electric": {"yf": "SU.PA", "tv": "EURONEXT:SU"},
    "Air Liquide": {"yf": "AI.PA", "tv": "EURONEXT:AI"},
    "Intel": {"yf": "INTC", "tv": "NASDAQ:INTC"},
    "SpaceX": {"yf": "SPCX", "tv": "SPCX"},
    "S&P 500": {"yf": "^GSPC", "tv": "FOREXCOM:SPXUSD"},
    "Micron Technology": {"yf": "MU", "tv": "NASDAQ:MU"},
    "Thales": {"yf": "HO.PA", "tv": "EURONEXT:HO"},
    "ASML": {"yf": "ASML.AS", "tv": "EURONEXT:ASML"},
    "SK Hynix": {"yf": "000660.KS", "tv": "KRX:000660"},
    "NVIDIA": {"yf": "NVDA", "tv": "NASDAQ:NVDA"},
    "AMD": {"yf": "AMD", "tv": "NASDAQ:AMD"},
    "BYD": {"yf": "1211.HK", "tv": "HKEX:1211"},
    "Safran": {"yf": "SAF.PA", "tv": "EURONEXT:SAF"},
    "Exail Technologies": {"yf": "EXA.PA", "tv": "EURONEXT:EXA"},
    "Oracle": {"yf": "ORCL", "tv": "NYSE:ORCL"},
    "Astera Labs": {"yf": "ALAB", "tv": "NASDAQ:ALAB"},
    "Samsung Electronics": {"yf": "005930.KS", "tv": "KRX:005930"},
    "OAT 10 ans (Dette France)": {
        "yf": "",
        "tv": "TVC:FR10Y",
        "query": '("OAT 10 ans" OR "dette française" OR "taux d\'emprunt") France',
    },
}
# ==========================================

GMAIL_USER = os.environ["GMAIL_USER"]
BREVO_API_KEY = os.environ["BREVO_API_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

GH_REPO = os.environ.get("GITHUB_REPOSITORY", "")
if "/" in GH_REPO:
    _owner, _repo = GH_REPO.split("/", 1)
    TERMINAL_URL = f"https://{_owner}.github.io/{_repo}/"
else:
    TERMINAL_URL = ""


def get_paris_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Paris"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=1)))


def fetch_recent_news(company: str, custom_query: str = "", hours: int = 24) -> list[dict]:
    raw_q = custom_query or f'"{company}" (bourse OR action OR investissement OR résultats OR contrat)'
    query = quote(raw_q)
    url = f"https://news.google.com/rss/search?q={query}&hl=fr&gl=FR&ceid=FR:fr"
    feed = feedparser.parse(url)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    articles = []
    for entry in feed.entries[:6]:
        if hasattr(entry, "published_parsed") and entry.published_parsed:
            pub_date = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
            if pub_date >= cutoff:
                articles.append({"title": entry.title, "link": entry.link})
    return articles


def fetch_stock_data(ticker: str) -> dict | None:
    if not ticker:
        return None
    try:
        t = yf.Ticker(ticker)
        hist = t.history(period="1mo", interval="1d")
        closes = hist["Close"].dropna()
        if len(closes) < 2:
            return None

        dates = [d.strftime("%d/%m") for d in closes.index]
        prices = [round(float(p), 2) for p in closes.values]
        last_price = prices[-1]
        prev_price = prices[-2]
        first_price = prices[0]

        day_pct = ((last_price - prev_price) / prev_price) * 100
        month_pct = ((last_price - first_price) / first_price) * 100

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

        return {
            "ticker": ticker,
            "dates": dates,
            "prices": prices,
            "last_price": last_price,
            "day_pct": day_pct,
            "month_pct": month_pct,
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


def summarize_news(raw_data: dict) -> list[dict]:
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
    Tu es un analyste financier concis. Synthétise uniquement les actualités importantes pour un investisseur
    à partir des titres suivants (dernières 24h). Ignore les doublons, les pubs et les articles sans intérêt.

    Renvoie UNIQUEMENT un tableau JSON valide respectant strictement cette structure :
    [
      {{
        "company": "Nom exact de l'entreprise ou indicateur",
        "sentiment": "haussier" | "baissier" | "neutre" | "ras",
        "points": [
          {{"text": "Résumé factuel en une phrase claire.", "url": "URL exacte de l'article"}}
        ]
      }}
    ]

    Règles :
    - Inclus toutes les entrées de la liste, dans le même ordre et avec exactement le même nom.
    - Maximum 3 points clés par entrée.
    - Si aucune actu marquante sur les dernières 24h, mets "sentiment": "ras" et "points": [].

    Données brutes : {json.dumps(raw_data, ensure_ascii=False)}
    """
    response = None
    last_err = None
    for attempt in range(1, 5):
        try:
            print(f"Essai {attempt}/4 avec gemini-3.1-flash-lite...")
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            break
        except Exception as e:
            last_err = e
            print(f"Échec tentative {attempt} : {e}")
            if attempt < 4:
                wait = attempt * 15
                print(f"Nouvelle tentative dans {wait} secondes...")
                time.sleep(wait)
    if response is None:
        raise last_err

    text = response.text.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.endswith("```"):
        text = text[:-3]
    return json.loads(text.strip())


def build_newsletter_html(items: list[dict], market_data: dict, date_str: str) -> str:
    badges = {
        "haussier": ("▲ Haussier", "#052e16", "#4ade80", "#166534"),
        "baissier": ("▼ Baissier", "#450a0a", "#f87171", "#991b1b"),
        "neutre": ("● Neutre", "#261f04", "#facc15", "#a16207"),
        "ras": ("— RAS", "#1e293b", "#94a3b8", "#334155"),
    }
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    tv_lookup = {k.strip().lower(): v.get("tv", "") for k, v in WATCHLIST.items()}

    terminal_cta = ""
    if TERMINAL_URL:
        safe_url = html.escape(TERMINAL_URL, quote=True)
        terminal_cta = f"""
        <div style="margin-top: 16px;">
          <a href="{safe_url}" style="display: inline-block; background-color: #facc15; color: #071221; text-decoration: none; font-weight: 800; font-size: 13px; padding: 10px 16px; border-radius: 8px; letter-spacing: 0.2px;">
            🖥️ Ouvrir le Terminal interactif (TradingView) →
          </a>
        </div>
        """

    cards_html = ""
    for item in items:
        raw_company = item.get("company", "")
        company = html.escape(raw_company)
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_bg, badge_color, badge_border = badges.get(sentiment, badges["neutre"])
        points = item.get("points", [])
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        tv_symbol = WATCHLIST.get(raw_company, {}).get("tv") or tv_lookup.get(raw_company.strip().lower(), "")

        price_line = ""
        if stock:
            day_sign = "+" if stock["day_pct"] >= 0 else ""
            day_color = "#4ade80" if stock["day_pct"] >= 0 else "#f87171"
            price_str = f"{stock['last_price']:,.2f}".replace(",", " ").replace(".", ",")
            price_line = f"""
            <div style="margin-top: 4px; font-size: 13px; color: #94a3b8; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
              <strong style="color: #facc15;">{price_str}{stock['currency']}</strong>
              <span style="color: {day_color}; font-weight: 700; margin-left: 6px;">{day_sign}{stock['day_pct']:.2f}% (24h)</span>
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

        if points:
            points_html = ""
            for p in points:
                p_text = html.escape(p.get("text", ""))
                p_url = html.escape(p.get("url", "#"), quote=True)
                points_html += f"""
                <tr>
                  <td style="padding: 7px 0; border-top: 1px solid #1e293b; font-size: 13.5px; line-height: 1.5; color: #e2e8f0;">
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
            img_tag = f'<img src="{chart_url}" width="220" height="127" alt="Graphique {company}" style="display: block; max-width: 100%; height: auto; border: 0;" />'
            if TERMINAL_URL and tv_symbol:
                deep_link = html.escape(f"{TERMINAL_URL}?symbol={quote(tv_symbol)}", quote=True)
                img_tag = f'<a href="{deep_link}" style="text-decoration: none;">{img_tag}</a>'
            chart_col = f"""
            <td width="235" valign="top" align="right" style="padding-left: 14px;">
              <div style="border: 1px solid #a16207; border-radius: 8px; padding: 6px; background-color: #07111f; text-align: center;">
                {img_tag}
                <div style="font-size: 11px; color: #94a3b8; margin-top: 5px; border-top: 1px solid #1e293b; padding-top: 4px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                  1M : <strong style="color: {m_color};">{m_sign}{stock['month_pct']:.2f}%</strong>
                </div>
              </div>
            </td>
            """

        cards_html += f"""
        <div style="background-color: #0c1626; border: 1px solid #facc15; border-left: 5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 14px;">
          <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 10px;">
            <tr>
              <td valign="top">
                <div style="font-size: 17px; font-weight: 700; color: #f8fafc; letter-spacing: -0.2px;">
                  {company}
                </div>
                {price_line}
              </td>
              <td align="right" valign="top">
                <span style="display: inline-block; background-color: {badge_bg}; color: {badge_color}; border: 1px solid {badge_border}; font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px;">
                  {badge_label}
                </span>
              </td>
            </tr>
          </table>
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
              <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 680px;">
                <tr>
                  <td style="background-color: #0b192c; background-image: linear-gradient(135deg, #0f2440 0%, #091526 62%, #0c221b 100%); border: 1.5px solid #facc15; border-top: 5px solid #facc15; border-radius: 12px; padding: 24px 24px 22px 24px; color: #ffffff;">
                    <div style="font-size: 10.5px; font-weight: 700; letter-spacing: 2px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 8px;">
                      NYSE • NASDAQ • EURONEXT &nbsp;|&nbsp; {date_str}
                    </div>
                    <div style="font-size: 25px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff;">
                      📈 Le Wall Street de Théo
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 6px;">
                      Briefing salle des marchés — 24h d'actualités et cours sur 1 mois ({len(items)} valeurs suivies)
                    </div>
                    {terminal_cta}
                  </td>
                </tr>
                <tr><td style="height: 16px;"></td></tr>
                <tr><td>{cards_html}</td></tr>
                <tr>
                  <td align="center" style="padding: 16px 8px 4px 8px; font-size: 12px; color: #64748b;">
                    Envoyé automatiquement par ton bot GitHub Actions • Sources : Google News &amp; Yahoo Finance
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """


def build_terminal_html(items: list[dict], market_data: dict, updated_str: str) -> str:
    badges = {
        "haussier": ("▲ Haussier", "badge-up"),
        "baissier": ("▼ Baissier", "badge-down"),
        "neutre": ("● Neutre", "badge-neutral"),
        "ras": ("— RAS", "badge-ras"),
    }
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    tv_lookup = {k.strip().lower(): v.get("tv", "") for k, v in WATCHLIST.items()}

    ticker_symbols = []
    assets_list = []
    for name, cfg in WATCHLIST.items():
        tv_sym = cfg.get("tv", "")
        if tv_sym:
            ticker_symbols.append({"proName": tv_sym, "title": name})
            stock = market_data.get(name)
            assets_list.append({
                "name": name,
                "tv": tv_sym,
                "price": f"{stock['last_price']:,.2f}".replace(",", " ").replace(".", ",") + stock["currency"] if stock else "",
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

    cards_html = ""
    for item in items:
        raw_company = item.get("company", "")
        company = html.escape(raw_company)
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_cls = badges.get(sentiment, badges["neutre"])
        points = item.get("points", [])
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        tv_sym = WATCHLIST.get(raw_company, {}).get("tv") or tv_lookup.get(raw_company.strip().lower(), "")

        price_html = ""
        if stock:
            d_sign = "+" if stock["day_pct"] >= 0 else ""
            d_cls = "pos" if stock["day_pct"] >= 0 else "neg"
            m_sign = "+" if stock["month_pct"] >= 0 else ""
            m_cls = "pos" if stock["month_pct"] >= 0 else "neg"
            price_str = f"{stock['last_price']:,.2f}".replace(",", " ").replace(".", ",")
            price_html = (
                f'<div class="card-price">'
                f'<span class="price-val">{price_str}{stock["currency"]}</span>'
                f'<span class="{d_cls}">{d_sign}{stock["day_pct"]:.2f}% (24h)</span>'
                f'<span class="sep">•</span>'
                f'<span class="{m_cls}">{m_sign}{stock["month_pct"]:.2f}% (1M)</span>'
                f'</div>'
            )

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
        <article class="card">
          <div class="card-head">
            <div>
              <h3>{company}</h3>
              {price_html}
            </div>
            <span class="badge {badge_cls}">{badge_label}</span>
          </div>
          {news_html}
          <div class="card-foot">{btn_html}</div>
        </article>
        """

    template = """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Le Terminal de Théo — Wall Street</title>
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
    .ticker-bar {
      background: #050d18;
      border-bottom: 1.5px solid var(--yellow);
      min-height: 46px;
    }
    .container {
      max-width: 1380px;
      margin: 0 auto;
      padding: 20px 18px 40px;
    }
    .hero {
      background: linear-gradient(135deg, #0f2440 0%, #091526 62%, #0c221b 100%);
      border: 1.5px solid var(--yellow);
      border-top: 5px solid var(--yellow);
      border-radius: 12px;
      padding: 20px 24px;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
      margin-bottom: 18px;
    }
    .hero-tag {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 2px;
      text-transform: uppercase;
      color: var(--yellow);
      margin-bottom: 6px;
    }
    .hero h1 {
      margin: 0;
      font-size: 26px;
      font-weight: 800;
      letter-spacing: -0.4px;
    }
    .hero-sub {
      margin: 5px 0 0;
      font-size: 13px;
      color: var(--muted);
    }
    .switcher {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 18px;
    }
    .pill {
      background: var(--card);
      color: var(--text);
      border: 1px solid var(--yellow-dim);
      border-radius: 8px;
      padding: 8px 14px;
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 8px;
      transition: all 0.15s ease;
    }
    .pill:hover {
      border-color: var(--yellow);
      transform: translateY(-1px);
    }
    .pill.active {
      background: var(--yellow);
      color: #071221;
      border-color: var(--yellow);
    }
    .pill.active .pct-pos,
    .pill.active .pct-neg {
      color: #071221;
    }
    .pill .pct-pos { color: var(--green); font-family: ui-monospace, monospace; font-size: 12px; }
    .pill .pct-neg { color: var(--red); font-family: ui-monospace, monospace; font-size: 12px; }

    .cockpit {
      display: grid;
      grid-template-columns: minmax(0, 2.3fr) minmax(300px, 1fr);
      gap: 16px;
      margin-bottom: 26px;
    }
    @media (max-width: 980px) {
      .cockpit { grid-template-columns: 1fr; }
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--yellow);
      border-radius: 12px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }
    .panel-bar {
      background: #0c1626;
      border-bottom: 1px solid var(--border);
      padding: 10px 14px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 0.8px;
      text-transform: uppercase;
      color: var(--yellow);
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .panel-bar span.sym {
      color: var(--muted);
      font-weight: 600;
    }
    .widget-box {
      height: 540px;
      width: 100%;
    }
    @media (max-width: 980px) {
      .widget-box { height: 440px; }
    }

    .section-title {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
      font-weight: 700;
      letter-spacing: 1.8px;
      text-transform: uppercase;
      color: var(--yellow);
      margin: 0 0 12px 2px;
    }
    .cards-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
      gap: 14px;
    }
    @media (max-width: 500px) {
      .cards-grid { grid-template-columns: 1fr; }
    }
    .card {
      background: var(--card);
      border: 1px solid var(--yellow);
      border-left: 5px solid var(--yellow);
      border-radius: 10px;
      padding: 18px 20px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }
    .card-head {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
      margin-bottom: 10px;
    }
    .card h3 {
      margin: 0;
      font-size: 18px;
      font-weight: 700;
    }
    .card-price {
      margin-top: 4px;
      font-size: 12.5px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .price-val { color: var(--yellow); font-weight: 700; }
    .pos { color: var(--green); font-weight: 700; }
    .neg { color: var(--red); font-weight: 700; }
    .sep { color: #475569; }

    .badge {
      font-size: 11.5px;
      font-weight: 700;
      padding: 4px 10px;
      border-radius: 999px;
      white-space: nowrap;
    }
    .badge-up { background: #052e16; color: #4ade80; border: 1px solid #166534; }
    .badge-down { background: #450a0a; color: #f87171; border: 1px solid #991b1b; }
    .badge-neutral { background: #261f04; color: #facc15; border: 1px solid #a16207; }
    .badge-ras { background: #1e293b; color: #94a3b8; border: 1px solid #334155; }

    .news-list {
      list-style: none;
      padding: 0;
      margin: 0;
    }
    .news-list li {
      padding: 8px 0;
      border-top: 1px solid var(--border);
      font-size: 13.5px;
      line-height: 1.5;
      color: #e2e8f0;
    }
    .news-list .arrow {
      color: var(--yellow);
      font-weight: 700;
      margin-right: 6px;
    }
    .news-list a {
      color: var(--yellow);
      text-decoration: none;
      font-weight: 600;
      font-size: 12.5px;
      margin-left: 4px;
      white-space: nowrap;
    }
    .news-list a:hover { text-decoration: underline; }
    .ras-text {
      margin: 8px 0;
      font-size: 13px;
      color: #64748b;
      font-style: italic;
    }
    .card-foot {
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: flex-end;
    }
    .load-chart-btn {
      background: rgba(250, 204, 21, 0.1);
      color: var(--yellow);
      border: 1px solid var(--yellow-dim);
      border-radius: 6px;
      padding: 6px 12px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      transition: all 0.15s ease;
    }
    .load-chart-btn:hover {
      background: var(--yellow);
      color: #071221;
      border-color: var(--yellow);
    }
    footer {
      text-align: center;
      margin-top: 28px;
      font-size: 12px;
      color: #64748b;
    }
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
      <div>
        <div class="hero-tag">NYSE • NASDAQ • EURONEXT &nbsp;|&nbsp; SALLE DES MARCHÉS</div>
        <h1>📈 Le Terminal de Théo</h1>
        <p class="hero-sub">Graphiques temps réel TradingView &amp; synthèse IA quotidienne — Mis à jour le __UPDATED__</p>
      </div>
    </header>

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

    <h2 class="section-title">Briefing IA des dernières 24h</h2>
    <section class="cards-grid">
      __CARDS_HTML__
    </section>

    <footer>
      Généré automatiquement par GitHub Actions • Graphiques TradingView • Actualités Google News &amp; Gemini
    </footer>
  </main>

  <script>
    const ASSETS = __ASSETS_JSON__;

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

    function selectSymbol(tvSymbol, label) {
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
        document.getElementById("cockpit").scrollIntoView({ behavior: "smooth" });
      });
    });

    if (ASSETS.length > 0) {
      const params = new URLSearchParams(window.location.search);
      const requested = params.get("symbol");
      const matched = ASSETS.find((a) => a.tv.toLowerCase() === (requested || "").toLowerCase());
      const initial = matched || ASSETS[0];
      selectSymbol(initial.tv, initial.name);
    }
  </script>
</body>
</html>
"""

    return (
        template
        .replace("__TICKER_CONFIG__", ticker_config)
        .replace("__UPDATED__", html.escape(updated_str))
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
    updated_str = now.strftime("%d/%m/%Y à %Hh%M")

    print("Récupération des actualités et des cours...")
    news_by_company = {
        company: fetch_recent_news(company, custom_query=cfg.get("query", ""))
        for company, cfg in WATCHLIST.items()
    }
    market_data = {
        company: fetch_stock_data(cfg.get("yf", ""))
        for company, cfg in WATCHLIST.items()
    }

    print("Synthèse par l'IA...")
    structured_news = summarize_news(news_by_company)

    print("Génération du Terminal Web interactif...")
    os.makedirs("site", exist_ok=True)
    terminal_html = build_terminal_html(structured_news, market_data, updated_str)
    with open("site/index.html", "w", encoding="utf-8") as f:
        f.write(terminal_html)

    print("Génération et envoi de l'e-mail...")
    newsletter_html = build_newsletter_html(structured_news, market_data, date_str)
    send_email(newsletter_html, date_str)
    print("Terminé avec succès !")
