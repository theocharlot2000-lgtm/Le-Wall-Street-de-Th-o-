import html
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo
import yfinance as yf

GMAIL_USER = os.environ["GMAIL_USER"]
BREVO_API_KEY = os.environ["BREVO_API_KEY"]
TEST_MODE = os.environ.get("TEST_MODE", "false").lower() == "true"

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


def check_intraday_moves(watchlist: list[dict], today_date) -> tuple[list[dict], list[dict]]:
    triggered = []
    all_moves = []

    for item in watchlist:
        ticker = item.get("yf", "")
        threshold = item.get("alert_pct")
        if not ticker or threshold is None:
            continue

        try:
            t = yf.Ticker(ticker)
            hist = t.history(period="5d", interval="1d")
            closes = hist["Close"].dropna()
            if len(closes) < 2:
                continue

            last_bar_date = closes.index[-1].date()
            # Ignore les marchés pas encore ouverts aujourd'hui (ex: US à 11h Paris)
            if not TEST_MODE and last_bar_date != today_date:
                continue

            last_price = round(float(closes.iloc[-1]), 2)
            prev_price = round(float(closes.iloc[-2]), 2)
            day_pct = ((last_price - prev_price) / prev_price) * 100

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

            entry = {
                "name": item["name"],
                "sector": item.get("sector", ""),
                "tv": item.get("tv", ""),
                "price": last_price,
                "prev_price": prev_price,
                "currency": currency,
                "day_pct": day_pct,
                "threshold": float(threshold),
            }
            all_moves.append(entry)

            if abs(day_pct) >= float(threshold):
                triggered.append(entry)
                print(f"ALERTE : {item['name']} ({day_pct:+.2f}%, seuil ±{threshold}%)")
        except Exception as e:
            print(f"Erreur récupération {ticker} : {e}")

    triggered.sort(key=lambda x: abs(x["day_pct"]), reverse=True)
    all_moves.sort(key=lambda x: abs(x["day_pct"]), reverse=True)
    return triggered, all_moves


def build_alert_html(alerts: list[dict], time_str: str, is_test: bool) -> str:
    rows_html = ""
    for a in alerts:
        is_up = a["day_pct"] >= 0
        sign = "+" if is_up else ""
        color = "#4ade80" if is_up else "#f87171"
        bg_badge = "#052e16" if is_up else "#450a0a"
        brd_badge = "#166534" if is_up else "#991b1b"
        icon = "🚀" if is_up else "🔻"

        link_html = ""
        if TERMINAL_URL and a["tv"]:
            deep_link = html.escape(f"{TERMINAL_URL}?symbol={quote(a['tv'])}", quote=True)
            link_html = f'<a href="{deep_link}" style="color: #facc15; text-decoration: none; font-weight: 700; font-size: 12px;">Ouvrir sur TradingView →</a>'

        rows_html += f"""
        <div style="background-color: #0c1626; border: 1px solid #facc15; border-left: 5px solid {color}; border-radius: 10px; padding: 16px 18px; margin-bottom: 12px;">
          <table width="100%" cellpadding="0" cellspacing="0">
            <tr>
              <td valign="top">
                <div style="font-size: 17px; font-weight: 800; color: #f8fafc;">{icon} {html.escape(a['name'])}</div>
                <div style="font-size: 11.5px; color: #94a3b8; margin-top: 2px;">{html.escape(a['sector'])} &nbsp;•&nbsp; Seuil configuré : ±{a['threshold']:.1f}%</div>
              </td>
              <td align="right" valign="top" style="white-space: nowrap;">
                <span style="display: inline-block; background-color: {bg_badge}; color: {color}; border: 1px solid {brd_badge}; font-size: 15px; font-weight: 800; padding: 5px 12px; border-radius: 8px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                  {sign}{a['day_pct']:.2f}%
                </span>
              </td>
            </tr>
            <tr>
              <td style="padding-top: 10px; font-size: 13px; color: #cbd5e1; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                Cours actuel : <strong style="color: #facc15;">{format_price(a['price'])}{a['currency']}</strong>
                <span style="color: #64748b;"> (veille : {format_price(a['prev_price'])}{a['currency']})</span>
              </td>
              <td align="right" style="padding-top: 10px;">
                {link_html}
              </td>
            </tr>
          </table>
        </div>
        """

    test_banner = (
        '<div style="background-color: #422006; border: 1px solid #facc15; color: #fde047; padding: 8px 12px; border-radius: 8px; font-size: 12px; font-weight: 700; margin-bottom: 14px;">MODE TEST : aucun seuil dépassé aujourd\'hui, aperçu des 3 plus gros mouvements récents.</div>'
        if is_test else ""
    )

    return f"""
    <!DOCTYPE html>
    <html lang="fr">
      <body style="margin: 0; padding: 0; background-color: #071221; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color: #071221; background-image: linear-gradient(rgba(250, 204, 21, 0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(250, 204, 21, 0.06) 1px, transparent 1px); background-size: 36px 36px; padding: 24px 12px;">
          <tr>
            <td align="center">
              <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 640px;">
                <tr>
                  <td style="background-color: #0b192c; background-image: linear-gradient(135deg, #2b0f14 0%, #091526 55%, #0f2440 100%); border: 1.5px solid #facc15; border-top: 5px solid #facc15; border-radius: 12px; padding: 22px 24px; color: #ffffff;">
                    <div style="font-size: 10.5px; font-weight: 800; letter-spacing: 2px; text-transform: uppercase; color: #facc15; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; margin-bottom: 6px;">
                      FLASH SÉANCE • {time_str}
                    </div>
                    <div style="font-size: 22px; font-weight: 800; color: #ffffff;">
                      🚨 Mouvement anormal détecté
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 5px;">
                      {len(alerts)} valeur(s) de ta watchlist ont franchi leur seuil d'alerte en séance.
                    </div>
                  </td>
                </tr>
                <tr><td style="height: 14px;"></td></tr>
                <tr><td>{test_banner}{rows_html}</td></tr>
                <tr>
                  <td align="center" style="padding: 12px 8px 4px 8px; font-size: 11.5px; color: #64748b;">
                    Alerte automatique GitHub Actions • Seuils modifiables dans watchlist.json
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """


def send_email(subject: str, html_content: str):
    payload = json.dumps({
        "sender": {"name": "Alertes — Wall Street de Théo", "email": GMAIL_USER},
        "to": [{"email": GMAIL_USER}],
        "subject": subject,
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
    time_str = now.strftime("%d/%m/%Y à %Hh%M")
    watchlist = load_watchlist()

    print(f"Vérification des mouvements anormaux ({time_str})...")
    triggered, all_moves = check_intraday_moves(watchlist, now.date())

    is_test_fallback = False
    if not triggered and TEST_MODE:
        print("Mode test activé : envoi d'un aperçu avec les 3 plus gros écarts.")
        triggered = all_moves[:3]
        is_test_fallback = True

    if not triggered:
        print("Aucun mouvement anormal détecté. Aucun e-mail envoyé.")
    else:
        top = triggered[0]
        sign = "+" if top["day_pct"] >= 0 else ""
        prefix = "[TEST] " if is_test_fallback else ""
        subject = f"{prefix}🚨 Flash Bourse : {top['name']} ({sign}{top['day_pct']:.1f}%)"
        if len(triggered) > 1:
            subject += f" +{len(triggered) - 1} autre(s)"
        html_body = build_alert_html(triggered, time_str, is_test_fallback)
        send_email(subject, html_body)
        print("Alerte envoyée avec succès !")
