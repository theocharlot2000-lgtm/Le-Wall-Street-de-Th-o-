import html
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import feedparser
import yfinance as yf
from google import genai
from google.genai import types

# ==========================================
# MODIFIE TA LISTE ICI ("Nom": "Ticker Yahoo Finance") :
# Astuce : ajoute .PA pour les actions françaises (ex: "MC.PA" pour LVMH)
# Laisse "" si tu ne veux pas de graphique pour une ligne.
WATCHLIST = {
    "Schneider Electric": "SU.PA",
    "Air Liquide": "AI.PA",
    "Intel": "INTC",
    "SpaceX": "SPCX",
    "S&P 500": "^GSPC",
}
# ==========================================

GMAIL_USER = os.environ["GMAIL_USER"]
BREVO_API_KEY = os.environ["BREVO_API_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]


def fetch_recent_news(company: str, hours: int = 24) -> list[dict]:
    query = quote(f'"{company}" (bourse OR action OR investissement OR résultats OR contrat)')
    url = f"https://news.google.com/rss/search?q={query}&hl=fr&gl=FR&ceid=FR:fr"
    feed = feedparser.parse(url)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)

    articles = []
    for entry in feed.entries[:10]:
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
                }.get(cur_code, f" {cur_code}" if cur_code else "")
            except Exception:
                currency = " €" if ticker.endswith(".PA") else " $"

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
            "plugins": {
                "legend": {"display": False},
            },
            "scales": {
                "x": {
                    "grid": {"display": False},
                    "border": {"color": "rgba(250, 204, 21, 0.35)"},
                    "ticks": {
                        "maxTicksLimit": 4,
                        "font": {"size": 9},
                        "color": "#94a3b8",
                    },
                },
                "y": {
                    "grid": {"color": "rgba(250, 204, 21, 0.14)"},
                    "border": {"color": "rgba(250, 204, 21, 0.35)"},
                    "ticks": {
                        "maxTicksLimit": 5,
                        "font": {"size": 9},
                        "color": "#cbd5e1",
                    },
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
        "company": "Nom exact de l'entreprise",
        "sentiment": "haussier" | "baissier" | "neutre" | "ras",
        "points": [
          {{"text": "Résumé factuel en une phrase claire.", "url": "URL exacte de l'article"}}
        ]
      }}
    ]

    Règles :
    - Inclus toutes les entreprises de la liste, dans le même ordre et avec exactement le même nom.
    - Maximum 3 points clés par entreprise.
    - Si aucune actu marquante sur les dernières 24h, mets "sentiment": "ras" et "points": [].

    Données brutes : {json.dumps(raw_data, ensure_ascii=False)}
    """
    candidates = ["gemini-3.1-flash-lite", "gemini-3.1-flash", "gemini-flash-latest"]
    response = None
    last_err = None
    for model_name in candidates:
        try:
            print("Essai avec le modèle :", model_name)
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json"
                ),
            )
            break
        except Exception as e:
            last_err = e
            print(f"Échec sur {model_name} : {e}")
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
        "neutre":   ("● Neutre",   "#261f04", "#facc15", "#a16207"),
        "ras":      ("— RAS",      "#1e293b", "#94a3b8", "#334155"),
    }
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}

    cards_html = ""
    for item in items:
        raw_company = item.get("company", "")
        company = html.escape(raw_company)
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_bg, badge_color, badge_border = badges.get(sentiment, badges["neutre"])
        points = item.get("points", [])
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())

        # Prix et variation du jour sous le titre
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

        # Colonne de gauche : actualités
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

        # Colonne de droite : petit graphique gradué sur 1 mois
        chart_col = ""
        if stock:
            chart_url = html.escape(build_chart_url(stock), quote=True)
            m_sign = "+" if stock["month_pct"] >= 0 else ""
            m_color = "#4ade80" if stock["month_pct"] >= 0 else "#f87171"
            chart_col = f"""
            <td width="235" valign="top" align="right" style="padding-left: 14px;">
              <div style="border: 1px solid #a16207; border-radius: 8px; padding: 6px; background-color: #07111f; text-align: center;">
                <img src="{chart_url}" width="220" height="127" alt="Graphique {company}" style="display: block; max-width: 100%; height: auto; border: 0;" />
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
              <td valign="top">
                {news_block}
              </td>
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
                  </td>
                </tr>
                <tr><td style="height: 16px;"></td></tr>
                <tr>
                  <td>
                    {cards_html}
                  </td>
                </tr>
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
    date_str = datetime.now().strftime("%d/%m/%Y")
    print("Récupération des actualités et des cours...")
    news_by_company = {company: fetch_recent_news(company) for company in WATCHLIST}
    market_data = {company: fetch_stock_data(ticker) for company, ticker in WATCHLIST.items()}
    print("Synthèse par l'IA...")
    structured_news = summarize_news(news_by_company)
    print("Génération du design HTML...")
    newsletter_html = build_newsletter_html(structured_news, market_data, date_str)
    print("Envoi de l'e-mail...")
    send_email(newsletter_html, date_str)
    print("Terminé avec succès !")
