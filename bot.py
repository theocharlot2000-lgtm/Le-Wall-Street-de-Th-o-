import html
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import feedparser
from google import genai
from google.genai import types

# ==========================================
# MODIFIE TA LISTE D'ENTREPRISES ICI :
WATCHLIST = [
    "Schneider Electric",
    "Air Liquide",
    "Intel",
    "SpaceX",
    "S&P 500"
]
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
    - Inclus toutes les entreprises de la liste, dans le même ordre.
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

def build_newsletter_html(items: list[dict], date_str: str) -> str:
    badges = {
        "haussier": ("▲ Haussier", "#dcfce7", "#166534"),
        "baissier": ("▼ Baissier", "#fee2e2", "#991b1b"),
        "neutre":   ("● Neutre",   "#e0f2fe", "#075985"),
        "ras":      ("— RAS",      "#f1f5f9", "#475569"),
    }

    cards_html = ""
    for item in items:
        company = html.escape(item.get("company", ""))
        sentiment = item.get("sentiment", "neutre").lower()
        badge_label, badge_bg, badge_color = badges.get(sentiment, badges["neutre"])
        points = item.get("points", [])

        if points:
            points_html = ""
            for p in points:
                p_text = html.escape(p.get("text", ""))
                p_url = html.escape(p.get("url", "#"), quote=True)
                points_html += f"""
                <tr>
                  <td style="padding: 8px 0; border-top: 1px solid #f1f5f9; font-size: 14px; line-height: 1.55; color: #334155;">
                    <span style="color: #2563eb; font-weight: bold; margin-right: 6px;">▸</span>{p_text}
                    <a href="{p_url}" style="display: inline-block; margin-left: 6px; color: #2563eb; text-decoration: none; font-weight: 600; font-size: 13px;">Source →</a>
                  </td>
                </tr>
                """
            body_section = f'<table width="100%" cellpadding="0" cellspacing="0" style="margin-top: 10px;">{points_html}</table>'
        else:
            body_section = '<p style="margin: 10px 0 0 0; font-size: 13px; color: #64748b; font-style: italic;">Aucune actualité majeure détectée sur les dernières 24h.</p>'

        cards_html += f"""
        <div style="background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 18px 20px; margin-bottom: 14px;">
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td style="font-size: 17px; font-weight: 700; color: #0f172a; letter-spacing: -0.2px;">
                {company}
              </td>
              <td align="right">
                <span style="display: inline-block; background-color: {badge_bg}; color: {badge_color}; font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px;">
                  {badge_label}
                </span>
              </td>
            </tr>
          </table>
          {body_section}
        </div>
        """

    return f"""
    <!DOCTYPE html>
    <html lang="fr">
      <body style="margin: 0; padding: 0; background-color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #f1f5f9; padding: 28px 12px;">
          <tr>
            <td align="center">
              <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 640px;">
                <!-- En-tête -->
                <tr>
                  <td style="background-color: #0f172a; border-radius: 12px; padding: 26px 24px; color: #ffffff;">
                    <div style="font-size: 11px; font-weight: 700; letter-spacing: 1.5px; text-transform: uppercase; color: #38bdf8; margin-bottom: 6px;">
                      Briefing Marchés • {date_str}
                    </div>
                    <div style="font-size: 24px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff;">
                      📈 Le Wall Street de Théo
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 6px;">
                      L'essentiel des dernières 24h sur ta watchlist ({len(items)} valeurs suivies)
                    </div>
                  </td>
                </tr>

                <!-- Espacement -->
                <tr><td style="height: 16px;"></td></tr>

                <!-- Cartes entreprises -->
                <tr>
                  <td>
                    {cards_html}
                  </td>
                </tr>

                <!-- Pied de page -->
                <tr>
                  <td align="center" style="padding: 16px 8px 4px 8px; font-size: 12px; color: #94a3b8;">
                    Envoyé automatiquement par ton bot GitHub Actions • Sources : Google News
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
    print("Récupération des actualités...")
    news_by_company = {company: fetch_recent_news(company) for company in WATCHLIST}
    print("Synthèse par l'IA...")
    structured_news = summarize_news(news_by_company)
    print("Génération du design HTML...")
    newsletter_html = build_newsletter_html(structured_news, date_str)
    print("Envoi de l'e-mail...")
    send_email(newsletter_html, date_str)
    print("Terminé avec succès !")
