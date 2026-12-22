import html
import json
import os
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo
import feedparser
import yfinance as yf
from google import genai
from google.genai import types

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


def format_price(val: float) -> str:
    return f"{val:,.2f}".replace(",", " ").replace(".", ",")


def load_watchlist(path: str = "watchlist.json") -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def clean_snippet(raw_html: str, max_len: int = 220) -> str:
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def extract_next_earnings(ticker_obj, today: date) -> str | None:
    try:
        cal = ticker_obj.calendar
        if not cal:
            return None

        raw_dates = []
        if isinstance(cal, dict):
            val = cal.get("Earnings Date")
            if isinstance(val, (list, tuple)):
                raw_dates = list(val)
            elif val is not None:
                raw_dates = [val]
        elif hasattr(cal, "loc") and "Earnings Date" in cal.index:
            raw_dates = list(cal.loc["Earnings Date"].values)

        window_end = today + timedelta(days=9)
        for d in raw_dates:
            if hasattr(d, "date"):
                d = d.date()
            if isinstance(d, date) and today <= d <= window_end:
                return d.strftime("%d/%m/%Y")
    except Exception:
        pass
    return None


def fetch_weekly_performance(watchlist: list[dict], today: date) -> tuple[list[dict], list[dict]]:
    perfs = []
    upcoming_earnings = []

    for item in watchlist:
        ticker = item.get("yf", "")
        if not ticker:
            continue
        try:
            t = yf.Ticker(ticker)
            hist = t.history(period="1mo", interval="1d")
            closes = hist["Close"].dropna()
            if len(closes) < 2:
                continue

            last_price = round(float(closes.iloc[-1]), 2)
            # Variation sur les 5 dernières séances (clôture vendredi vs vendredi précédent)
            ref_idx = -6 if len(closes) >= 6 else 0
            ref_price = round(float(closes.iloc[ref_idx]), 2)
            week_pct = ((last_price - ref_price) / ref_price) * 100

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

            perfs.append({
                "name": item["name"],
                "sector": item.get("sector", ""),
                "tv": item.get("tv", ""),
                "price": last_price,
                "currency": currency,
                "week_pct": week_pct,
            })

            earn_date = extract_next_earnings(t, today)
            if earn_date:
                upcoming_earnings.append({
                    "name": item["name"],
                    "sector": item.get("sector", ""),
                    "date": earn_date,
                })
        except Exception as e:
            print(f"Erreur perf hebdo {ticker} : {e}")

    perfs.sort(key=lambda x: x["week_pct"], reverse=True)
    return perfs, upcoming_earnings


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
                        "snippet": clean_snippet(getattr(entry, "summary", "")),
                        "link": entry.link,
                    })
    return articles[:22]


def generate_weekly_analysis(perfs: list[dict], upcoming_earnings: list[dict], news: list[dict]) -> dict:
    client = genai.Client(api_key=GEMINI_API_KEY)
    # L'IA cite un identifiant court (W3) au lieu de recopier l'URL : moins de tokens, aucun lien inventé.
    links = {}
    tagged_news = []
    for i, art in enumerate(news, start=1):
        links[f"W{i}"] = art.get("link", "")
        tagged_news.append({"id": f"W{i}", **{k: v for k, v in art.items() if k != "link"}})
    payload = {
        "watchlist_5d_ranking": [
            {"name": p["name"], "sector": p["sector"], "week_pct": round(p["week_pct"], 2)}
            for p in perfs
        ],
        "watchlist_earnings_next_week": upcoming_earnings,
        "news_and_agenda": tagged_news,
    }

    prompt = f"""
    Tu es un stratégiste de marché senior qui rédige EN FRANÇAIS l'Édition Spéciale Week-end (dimanche soir) pour préparer la semaine boursière.
    À partir du classement 5 jours de la watchlist, des publications de résultats détectées et des articles d'agenda, produis un JSON strict :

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

    response = None
    last_err = None
    for attempt in range(1, 5):
        try:
            print(f"[Weekly] Essai {attempt}/4 avec gemini-3.1-flash-lite...")
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=6000,
                ),
            )
            break
        except Exception as e:
            last_err = e
            print(f"[Weekly] Échec tentative {attempt} : {e}")
            if attempt < 4:
                time.sleep(attempt * 15)
    if response is None:
        raise last_err

    text = (response.text or "").strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    result = json.loads(text.strip())
    for ev in result.get("macro_agenda", []) or []:
        if isinstance(ev, dict):
            ev["url"] = links.get(str(ev.pop("src", "") or "").strip(), "")
    return result


def build_weekly_html(perfs: list[dict], upcoming_earnings: list[dict], ai: dict, date_str: str) -> str:
    top3 = perfs[:3]
    flop3 = list(reversed(perfs[-3:])) if len(perfs) >= 6 else []

    def render_podium_rows(entries: list[dict], is_top: bool) -> str:
        color = "#4ade80" if is_top else "#f87171"
        rows = ""
        for e in entries:
            sign = "+" if e["week_pct"] >= 0 else ""
            rows += f"""
            <tr>
              <td style="padding: 6px 0; border-top: 1px solid #1e293b; font-size: 13px; color: #f8fafc; font-weight: 600;">
                {html.escape(e['name'])}
              </td>
              <td align="right" style="padding: 6px 0; border-top: 1px solid #1e293b; font-size: 13px; font-weight: 800; color: {color}; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                {sign}{e['week_pct']:.2f}%
              </td>
            </tr>
            """
        return rows

    all_rows = ""
    for p in perfs:
        is_up = p["week_pct"] >= 0
        sign = "+" if is_up else ""
        color = "#4ade80" if is_up else "#f87171"
        name_html = html.escape(p["name"])
        if TERMINAL_URL and p["tv"]:
            deep_link = html.escape(f"{TERMINAL_URL}?symbol={quote(p['tv'])}", quote=True)
            name_html = f'<a href="{deep_link}" style="color: #f8fafc; text-decoration: none; font-weight: 600;">{name_html}</a>'
        all_rows += f"""
        <tr>
          <td style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 13px; color: #f8fafc;">{name_html}</td>
          <td style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 11.5px; color: #94a3b8;">{html.escape(p['sector'])}</td>
          <td align="right" style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 12.5px; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
            {format_price(p['price'])}{p['currency']}
          </td>
          <td align="right" style="padding: 7px 6px; border-top: 1px solid #1e293b; font-size: 12.5px; font-weight: 800; color: {color}; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
            {sign}{p['week_pct']:.2f}%
          </td>
        </tr>
        """

    earnings_html = ""
    if upcoming_earnings:
        e_items = "".join(
            f'<span style="display: inline-block; background-color: #261f04; border: 1px solid #facc15; color: #fde047; font-size: 12px; font-weight: 700; padding: 5px 10px; border-radius: 6px; margin: 4px 6px 4px 0;">📅 {html.escape(e["name"])} — {html.escape(e["date"])}</span>'
            for e in upcoming_earnings
        )
        earnings_html = f"""
        <div style="background-color: #0c1626; border: 1px solid #facc15; border-left: 5px solid #facc15; border-radius: 10px; padding: 16px 20px; margin-bottom: 16px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 8px;">
            📅 Publications de résultats détectées dans ta watchlist
          </div>
          <div>{e_items}</div>
        </div>
        """

    agenda_rows = ""
    for idx, ev in enumerate(ai.get("macro_agenda", [])):
        border_top = "border-top: 1px solid #1e293b;" if idx > 0 else ""
        ev_url = ev.get("url", "").strip()
        link_tag = f' <a href="{html.escape(ev_url, quote=True)}" style="color: #facc15; text-decoration: none; font-weight: 600; font-size: 12px;">Source →</a>' if ev_url else ""
        agenda_rows += f"""
        <tr>
          <td style="padding: 10px 0; {border_top}">
            <div style="margin-bottom: 4px;">
              <span style="display: inline-block; background-color: #172554; color: #93c5fd; border: 1px solid #2563eb; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; margin-right: 6px;">
                {html.escape(ev.get('timing', 'Semaine'))}
              </span>
              <span style="display: inline-block; background-color: #261f04; color: #fde047; border: 1px solid #ca8a04; font-size: 10px; font-weight: 800; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; margin-right: 6px;">
                {html.escape(ev.get('category', 'Macro'))}
              </span>
              <strong style="font-size: 14px; color: #f8fafc;">{html.escape(ev.get('event', ''))}</strong>
            </div>
            <div style="font-size: 13px; line-height: 1.55; color: #cbd5e1;">
              {html.escape(ev.get('why', ''))}{link_tag}
            </div>
          </td>
        </tr>
        """

    cta_html = ""
    if TERMINAL_URL:
        cta_html = f"""
        <div style="margin-top: 14px;">
          <a href="{html.escape(TERMINAL_URL, quote=True)}" style="display: inline-block; background-color: #facc15; color: #071221; text-decoration: none; font-weight: 800; font-size: 13px; padding: 9px 16px; border-radius: 8px;">
            🖥️ Ouvrir le Terminal de Théo →
          </a>
        </div>
        """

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
                    <div style="font-size: 10.5px; font-weight: 800; letter-spacing: 2px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 8px;">
                      ÉDITION SPÉCIALE WEEK-END &nbsp;|&nbsp; {date_str}
                    </div>
                    <div style="font-size: 25px; font-weight: 800; color: #ffffff;">
                      🏆 Bilan de la semaine &amp; Agenda
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 6px;">
                      Top/Flop 5 jours de ta watchlist, publications de résultats et rendez-vous clés de la semaine prochaine.
                    </div>
                    {cta_html}
                  </td>
                </tr>

                <tr><td style="height: 16px;"></td></tr>

                <!-- Résumé de la semaine -->
                <tr>
                  <td>
                    <div style="background-color: #0c1626; border: 1px solid #facc15; border-left: 5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 16px;">
                      <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 8px;">
                        📝 Ce qu'il s'est passé cette semaine
                      </div>
                      <div style="font-size: 13.5px; line-height: 1.6; color: #e2e8f0;">
                        {html.escape(ai.get('week_recap', ''))}
                      </div>
                    </div>
                  </td>
                </tr>

                <!-- Podium Top / Flop -->
                <tr>
                  <td>
                    <table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom: 16px;">
                      <tr>
                        <td width="49%" valign="top" style="background-color: #0c1626; border: 1px solid #166534; border-top: 4px solid #4ade80; border-radius: 10px; padding: 14px 16px;">
                          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.2px; text-transform: uppercase; color: #4ade80; font-family: ui-monospace, monospace; margin-bottom: 8px;">
                            ▲ Top 3 de la semaine (5J)
                          </div>
                          <table width="100%" cellpadding="0" cellspacing="0">
                            {render_podium_rows(top3, True)}
                          </table>
                        </td>
                        <td width="2%"></td>
                        <td width="49%" valign="top" style="background-color: #0c1626; border: 1px solid #991b1b; border-top: 4px solid #f87171; border-radius: 10px; padding: 14px 16px;">
                          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.2px; text-transform: uppercase; color: #f87171; font-family: ui-monospace, monospace; margin-bottom: 8px;">
                            ▼ Flop 3 de la semaine (5J)
                          </div>
                          <table width="100%" cellpadding="0" cellspacing="0">
                            {render_podium_rows(flop3, False)}
                          </table>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>

                <!-- Résultats imminents -->
                <tr><td>{earnings_html}</td></tr>

                <!-- Agenda semaine suivante -->
                <tr>
                  <td>
                    <div style="background-color: #09172b; border: 1.5px solid #facc15; border-radius: 10px; padding: 18px 20px; margin-bottom: 16px;">
                      <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 10px; padding-bottom: 8px; border-bottom: 1px solid #a16207;">
                        🗓️ Agenda macro &amp; catalyseurs de la semaine prochaine
                      </div>
                      <table width="100%" cellpadding="0" cellspacing="0">
                        {agenda_rows}
                      </table>
                      <div style="margin-top: 12px; padding: 10px 12px; background-color: #07111f; border-left: 3px solid #facc15; border-radius: 6px; font-size: 13px; line-height: 1.55; color: #cbd5e1;">
                        <strong style="color: #facc15;">Focus Watchlist :</strong> {html.escape(ai.get('watchlist_focus', ''))}
                      </div>
                    </div>
                  </td>
                </tr>

                <!-- Classement complet -->
                <tr>
                  <td>
                    <div style="background-color: #0c1626; border: 1px solid #facc15; border-radius: 10px; padding: 18px 20px;">
                      <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 10px;">
                        📊 Classement complet de la watchlist (5 séances)
                      </div>
                      <table width="100%" cellpadding="0" cellspacing="0">
                        <tr>
                          <th align="left" style="padding: 6px; font-size: 11px; color: #94a3b8; text-transform: uppercase;">Valeur</th>
                          <th align="left" style="padding: 6px; font-size: 11px; color: #94a3b8; text-transform: uppercase;">Secteur</th>
                          <th align="right" style="padding: 6px; font-size: 11px; color: #94a3b8; text-transform: uppercase;">Clôture</th>
                          <th align="right" style="padding: 6px; font-size: 11px; color: #94a3b8; text-transform: uppercase;">5 jours</th>
                        </tr>
                        {all_rows}
                      </table>
                    </div>
                  </td>
                </tr>

                <tr>
                  <td align="center" style="padding: 16px 8px 4px 8px; font-size: 11.5px; color: #64748b;">
                    Édition Spéciale Week-end • Générée automatiquement par GitHub Actions (Google News, Yahoo Finance &amp; Gemini)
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
        "subject": f"🏆 Bilan de la semaine & Agenda — {date_str}",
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
    watchlist = load_watchlist()

    print("Calcul du classement hebdomadaire et détection des résultats...")
    perfs, upcoming_earnings = fetch_weekly_performance(watchlist, now.date())

    print("Récupération de l'agenda de la semaine prochaine...")
    agenda_news = fetch_week_ahead_news()

    print("Rédaction de l'édition spéciale par l'IA...")
    ai_weekly = generate_weekly_analysis(perfs, upcoming_earnings, agenda_news)

    print("Envoi du bilan hebdomadaire...")
    weekly_html = build_weekly_html(perfs, upcoming_earnings, ai_weekly, date_str)
    send_email(weekly_html, date_str)
    print("Bilan hebdomadaire envoyé avec succès !")
