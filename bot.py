import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
import feedparser
from google import genai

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

def summarize_news(raw_data: dict) -> str:
    client = genai.Client(api_key=GEMINI_API_KEY)
    prompt = f"""
    Tu es un analyste financier concis. Synthétise uniquement les actualités importantes pour un investisseur
    à partir des titres suivants (dernières 24h). Ignore les doublons, les pubs et les articles sans intérêt.
    
    Règles de formatage strictes :
    - Réponds uniquement avec du code HTML propre (sans balises ```html).
    - Fais une section <h3>Nom de l'entreprise</h3> pour chaque valeur.
    - Liste 2 ou 3 points clés maximum avec <ul><li> et intègre un lien cliquable <a href="URL">Source</a> à la fin de chaque point.
    - Si une entreprise n'a aucune actu marquante, écris simplement : <p style="color:#666;">RAS sur les dernières 24h.</p>

    Données brutes : {raw_data}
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
            )
            break
        except Exception as e:
            last_err = e
            print(f"Échec sur {model_name} : {e}")
    if response is None:
        raise last_err

    text = response.text.strip()
    if text.startswith("```html"):
        text = text[7:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()

def send_email(html_content: str):
    date_str = datetime.now().strftime("%d/%m/%Y")
    full_html = f"""
    <html>
      <body style="font-family: Arial, sans-serif; line-height: 1.5; color: #222; max-width: 650px; margin: auto;">
        <h2 style="border-bottom: 2px solid #0056b3; padding-bottom: 8px;">Briefing Investissement du {date_str}</h2>
        {html_content}
      </body>
    </html>
    """
    payload = json.dumps({
        "sender": {"name": "Le Wall Street de Théo", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER}],
        "subject": f"📈 Veille Bourse — {date_str}",
        "htmlContent": full_html,
    }).encode("utf-8")

    req = urllib.request.Request(
        "[https://api.brevo.com/v3/smtp/email](https://api.brevo.com/v3/smtp/email)",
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
    print("Récupération des actualités...")
    news_by_company = {company: fetch_recent_news(company) for company in WATCHLIST}
    print("Synthèse par l'IA...")
    summary_html = summarize_news(news_by_company)
    print("Envoi de l'e-mail...")
    send_email(summary_html)
    print("Terminé avec succès !")
