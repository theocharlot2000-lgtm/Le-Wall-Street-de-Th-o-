import html
import json
import os
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo
import yfinance as yf

from mailer import friend_footer, friends_for, load_friends, send_email, send_to_friends
from notify import send_push

SENDER_NAME = "Alertes — Golden Bull Trading"
TEST_MODE = os.environ.get("TEST_MODE", "false").lower() == "true"
EN_PAUSE = True  # alertes de seuil suspendues pour tout le monde ; mettre False pour les relancer

GH_REPO = os.environ.get("GITHUB_REPOSITORY", "")
if "/" in GH_REPO:
    _owner, _repo = GH_REPO.split("/", 1)
    TERMINAL_URL = f"https://{_owner}.github.io/{_repo}/"
else:
    TERMINAL_URL = ""

STATE_PATH = "alerts_state.json"
DEFAULT_ALERT_PCT = 5.0   # seuil si "alert_pct" est absent ; 0 ou null = alertes de variation coupées
MAX_BAR_AGE_DAYS = 4      # au-delà, la dernière séance est trop vieille (valeur suspendue, ticker mort…)
STATE_KEEP_DAYS = 14
PUSH_MAX_ALERTS = 5       # au-delà, la notification du téléphone renvoie vers l'e-mail

CURRENCY_SYMBOLS = {
    "EUR": " €",
    "USD": " $",
    "GBP": " £",
    "CHF": " CHF",
    "HKD": " HKD",
    "KRW": " KRW",
    "JPY": " ¥",
}


def get_paris_now() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Paris"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=1)))


def format_price(val: float) -> str:
    return f"{val:,.2f}".replace(",", " ").replace(".", ",")


def format_level(val: float) -> str:
    return f"{val:,.4f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")


def load_watchlist(path: str = "watchlist.json") -> list[dict]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def alert_threshold(item: dict) -> float | None:
    """Seuil de variation en %. Absent = valeur par défaut ; null ou 0 = pas d'alerte de variation."""
    if "alert_pct" not in item:
        return DEFAULT_ALERT_PCT
    try:
        val = float(item["alert_pct"])
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def _level(item: dict, field: str) -> float | None:
    try:
        val = float(item.get(field))
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


# --- Mémoire des alertes déjà envoyées (alerts_state.json, sauvegardé par le workflow) ---
# "moves"  : une alerte de variation par valeur et par séance, clé "TICKER|AAAA-MM-JJ".
# "levels" : seuils d'achat/vente franchis, clé "TICKER|buy|120". La clé est retirée quand le cours
#            repasse de l'autre côté : l'alerte se réarme et repartira au prochain franchissement.

def load_state(path: str = STATE_PATH) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        "moves": data.get("moves") if isinstance(data.get("moves"), dict) else {},
        "levels": data.get("levels") if isinstance(data.get("levels"), dict) else {},
    }


def save_state(state: dict, today: date, path: str = STATE_PATH) -> None:
    cutoff = today - timedelta(days=STATE_KEEP_DAYS)
    moves = {}
    for key, sent_at in state["moves"].items():
        try:
            if date.fromisoformat(key.rsplit("|", 1)[1]) >= cutoff:
                moves[key] = sent_at
        except (IndexError, ValueError):
            continue
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"moves": moves, "levels": state["levels"]}, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def fetch_headlines(item: dict, hours: int = 36, limit: int = 3) -> list[dict]:
    """2-3 titres Google News récents pour comprendre pourquoi ça bouge (facultatif)."""
    try:
        import feedparser
    except ImportError:
        return []
    query = item.get("query") or f'"{item["name"]}"'
    lang = str(item.get("lang", "fr")).lower()
    locale = "hl=en-US&gl=US&ceid=US:en" if lang == "en" else "hl=fr&gl=FR&ceid=FR:fr"
    url = f"https://news.google.com/rss/search?q={quote(query)}&{locale}"
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    titles = []
    try:
        for entry in feedparser.parse(url).entries[:15]:
            published = getattr(entry, "published_parsed", None)
            if not published or datetime(*published[:6], tzinfo=timezone.utc) < cutoff:
                continue
            titles.append({"title": entry.title, "link": entry.link})
            if len(titles) >= limit:
                break
    except Exception as e:
        print(f"Titres indisponibles pour {item['name']} : {e}")
    return titles


def check_watchlist(
    watchlist: list[dict],
    today: date,
    state: dict,
    test_mode: bool = False,
) -> tuple[list[dict], list[dict], dict]:
    """Renvoie (alertes à envoyer, tous les mouvements, clés à mémoriser une fois l'e-mail parti)."""
    triggered = []
    all_moves = []
    to_mark = {"moves": [], "levels": []}
    active_level_keys = set()

    for item in watchlist:
        ticker = item.get("yf", "")
        if not ticker:
            continue
        buy_below = _level(item, "buy_below")
        sell_above = _level(item, "sell_above")
        buy_key = f"{ticker}|buy|{buy_below:g}" if buy_below else None
        sell_key = f"{ticker}|sell|{sell_above:g}" if sell_above else None
        active_level_keys.update(k for k in (buy_key, sell_key) if k)
        threshold = alert_threshold(item)
        if threshold is None and not buy_key and not sell_key:
            continue

        try:
            t = yf.Ticker(ticker)
            closes = t.history(period="5d", interval="1d")["Close"].dropna()
            if len(closes) < 2:
                continue

            bar_date = closes.index[-1].date()
            if not test_mode and (today - bar_date).days > MAX_BAR_AGE_DAYS:
                print(f"{item['name']} : dernière séance trop ancienne ({bar_date}), ignorée.")
                continue

            last_price = float(closes.iloc[-1])
            prev_price = float(closes.iloc[-2])
            day_pct = ((last_price - prev_price) / prev_price) * 100

            currency = ""
            if not ticker.startswith("^"):
                try:
                    cur_code = t.fast_info.get("currency", "")
                    currency = CURRENCY_SYMBOLS.get(cur_code, f" {cur_code}" if cur_code else "")
                except Exception:
                    currency = " €" if ticker.endswith((".PA", ".AS")) else " $"

            base = {
                "name": item["name"],
                "sector": item.get("sector", ""),
                "tv": item.get("tv", ""),
                "price": last_price,
                "prev_price": prev_price,
                "currency": currency,
                "day_pct": day_pct,
                "bar_date": bar_date,
                "item": item,
            }
            all_moves.append({**base, "kind": "move", "threshold": threshold or 0.0})

            move_key = f"{ticker}|{bar_date.isoformat()}"
            if threshold is not None and abs(day_pct) >= threshold and move_key not in state["moves"]:
                triggered.append({**base, "kind": "move", "threshold": threshold})
                to_mark["moves"].append(move_key)
                print(f"ALERTE : {item['name']} ({day_pct:+.2f}%, seuil ±{threshold}%, séance du {bar_date})")

            for key, level, kind, crossed in (
                (buy_key, buy_below, "buy", buy_below is not None and last_price <= (buy_below or 0)),
                (sell_key, sell_above, "sell", sell_above is not None and last_price >= (sell_above or 0)),
            ):
                if not key:
                    continue
                if not crossed:
                    state["levels"].pop(key, None)  # repassé de l'autre côté : alerte réarmée
                elif key not in state["levels"]:
                    triggered.append({**base, "kind": kind, "threshold": level})
                    to_mark["levels"].append(key)
                    print(f"ALERTE SEUIL : {item['name']} {kind} {level} (cours {last_price:.2f})")
        except Exception as e:
            print(f"Erreur récupération {ticker} : {e}")

    # Seuils modifiés ou valeurs retirées de la watchlist : on oublie les anciennes clés.
    for key in list(state["levels"]):
        if key not in active_level_keys:
            del state["levels"][key]

    # Une seule carte par valeur : le seuil d'achat/vente prime (la carte affiche déjà la variation du jour).
    with_level = {a["name"] for a in triggered if a["kind"] != "move"}
    triggered = [a for a in triggered if a["kind"] != "move" or a["name"] not in with_level]

    kind_order = {"sell": 0, "buy": 0, "move": 1}
    triggered.sort(key=lambda x: (kind_order[x["kind"]], -abs(x["day_pct"])))
    all_moves.sort(key=lambda x: abs(x["day_pct"]), reverse=True)
    return triggered, all_moves, to_mark


def _headlines_html(headlines: list[dict]) -> str:
    if not headlines:
        return ""
    items = "".join(
        f'<div style="padding: 4px 0; font-size: 12.5px; line-height: 1.45; color: #cbd5e1;">'
        f'<span style="color: #facc15; margin-right: 6px;">▸</span>'
        f'<a href="{html.escape(h["link"], quote=True)}" style="color: #cbd5e1; text-decoration: none;">{html.escape(h["title"])}</a></div>'
        for h in headlines
    )
    return f"""
            <tr>
              <td colspan="2" style="padding-top: 10px; border-top: 1px solid #1e293b; margin-top: 8px;">
                <div style="font-size: 10.5px; font-weight: 800; letter-spacing: 1px; text-transform: uppercase; color: #64748b; margin: 8px 0 2px 0;">Dans l'actu</div>
                {items}
              </td>
            </tr>"""


def build_alert_html(alerts: list[dict], time_str: str, is_test: bool, for_friend: bool = False, test_note: str = "") -> str:
    """E-mail d'alerte. for_friend : même contenu, mais les textes parlent des seuils et de la watchlist de Théo."""
    if for_friend:
        buy_txt, sell_txt, whose = "Sous le seuil d'achat de Théo", "Au-dessus de l'objectif de vente de Théo", "la watchlist de Théo"
        footer = f"Une seule alerte par valeur et par séance<br />{friend_footer()}"
    else:
        buy_txt, sell_txt, whose = "Sous ton seuil d'achat", "Au-dessus de ton objectif de vente", "ta watchlist"
        footer = "Alerte automatique GitHub Actions • Une seule alerte par valeur et par séance • Seuils modifiables dans watchlist.json ou dans le Terminal"

    rows_html = ""
    for a in alerts:
        is_up = a["day_pct"] >= 0
        sign = "+" if is_up else ""
        color = "#4ade80" if is_up else "#f87171"
        bg_badge = "#052e16" if is_up else "#450a0a"
        brd_badge = "#166534" if is_up else "#991b1b"
        cur = a["currency"]

        if a["kind"] == "buy":
            icon = "🎯"
            subtitle = f"{buy_txt} (≤ {format_level(a['threshold'])}{cur})"
        elif a["kind"] == "sell":
            icon = "🎯"
            subtitle = f"{sell_txt} (≥ {format_level(a['threshold'])}{cur})"
        else:
            icon = "🚀" if is_up else "🔻"
            subtitle = f"Seuil configuré : ±{a['threshold']:.1f}%"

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
                <div style="font-size: 11.5px; color: #94a3b8; margin-top: 2px;">{html.escape(a['sector'])} &nbsp;•&nbsp; {html.escape(subtitle)}</div>
              </td>
              <td align="right" valign="top" style="white-space: nowrap;">
                <span style="display: inline-block; background-color: {bg_badge}; color: {color}; border: 1px solid {brd_badge}; font-size: 15px; font-weight: 800; padding: 5px 12px; border-radius: 8px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                  {sign}{a['day_pct']:.2f}%
                </span>
              </td>
            </tr>
            <tr>
              <td style="padding-top: 10px; font-size: 13px; color: #cbd5e1; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;">
                Cours : <strong style="color: #facc15;">{format_price(a['price'])}{cur}</strong>
                <span style="color: #64748b;"> (veille : {format_price(a['prev_price'])}{cur} • séance du {a['bar_date'].strftime('%d/%m')})</span>
              </td>
              <td align="right" style="padding-top: 10px;">
                {link_html}
              </td>
            </tr>{_headlines_html(a.get("headlines", []))}
          </table>
        </div>
        """

    test_banner = (
        '<div style="background-color: #422006; border: 1px solid #facc15; color: #fde047; padding: 8px 12px; border-radius: 8px; font-size: 12px; line-height: 1.6; font-weight: 700; margin-bottom: 14px;">'
        f"{test_note or 'MODE TEST : simple aperçu, rien n’est mémorisé.'}</div>"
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
                      🚨 Seuil franchi sur {whose}
                    </div>
                    <div style="font-size: 13px; color: #94a3b8; margin-top: 5px;">
                      {len(alerts)} alerte(s) : variation anormale ou seuil d'achat / de vente atteint.
                    </div>
                  </td>
                </tr>
                <tr><td style="height: 14px;"></td></tr>
                <tr><td>{test_banner}{rows_html}</td></tr>
                <tr>
                  <td align="center" style="padding: 12px 8px 4px 8px; font-size: 11.5px; line-height: 1.6; color: #64748b;">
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


def build_subject(alerts: list[dict], is_test: bool) -> str:
    top = alerts[0]
    prefix = "[TEST] " if is_test else ""
    if top["kind"] == "buy":
        subject = f"{prefix}🎯 Seuil d'achat : {top['name']} à {format_price(top['price'])}{top['currency']}"
    elif top["kind"] == "sell":
        subject = f"{prefix}🎯 Objectif de vente : {top['name']} à {format_price(top['price'])}{top['currency']}"
    else:
        sign = "+" if top["day_pct"] >= 0 else ""
        subject = f"{prefix}🚨 Flash Bourse : {top['name']} ({sign}{top['day_pct']:.1f}%)"
    if len(alerts) > 1:
        subject += f" +{len(alerts) - 1} autre(s)"
    return subject


def build_push(alerts: list[dict], is_test: bool) -> tuple[str, str, str]:
    """Titre, texte et lien de la notification téléphone : l'essentiel tient sur un écran verrouillé."""
    def level(a: dict) -> str:
        return f"{format_level(a['threshold'])}{a['currency']}"

    top = alerts[0]
    others = len(alerts) - 1
    if top["kind"] == "buy":
        title = f"🎯 {top['name']} sous {level(top)}"
    elif top["kind"] == "sell":
        title = f"🎯 {top['name']} au-dessus de {level(top)}"
    else:
        title = f"{'🚀' if top['day_pct'] >= 0 else '🔻'} {top['name']} {top['day_pct']:+.1f}%"
    if others:
        title += f" (+{others} autre{'s' if others > 1 else ''})"
    if is_test:
        title = f"[TEST] {title}"

    lines = []
    for a in alerts[:PUSH_MAX_ALERTS]:
        reason = {
            "buy": f"sous ton seuil d'achat ({level(a)})",
            "sell": f"au-dessus de ton objectif de vente ({level(a)})",
        }.get(a["kind"], f"seuil ±{a['threshold']:g}%")
        lines.append(f"{a['name']} {a['day_pct']:+.2f}% à {format_price(a['price'])}{a['currency']}, {reason}")
        lines += [f"▸ {h['title']}" for h in a.get("headlines", [])[:1 if others else 2]]
    if len(alerts) > PUSH_MAX_ALERTS:
        lines.append(f"… et {len(alerts) - PUSH_MAX_ALERTS} autre(s) sur ton terminal.")

    click = TERMINAL_URL
    if TERMINAL_URL and top["tv"]:
        click = f"{TERMINAL_URL}?symbol={quote(top['tv'])}"  # ouvre directement le graphique de la valeur
    return title, "\n".join(lines), click


def friends_test_note(friends: dict[str, tuple[str, ...]], unknown: list[str]) -> str:
    """Récapitulatif envoyé à Théo seul en mode test : un secret GitHub ne peut plus être relu une fois enregistré."""
    lines = ["MODE TEST : voici la version que reçoivent tes amis. Rien ne leur a été envoyé."]
    lines += [f"• {html.escape(email)} : {', '.join(kinds)}" for email, kinds in friends.items()]
    if not friends:
        lines.append("Aucune adresse valide dans EMAILS_AMIS.")
    if unknown:
        lines.append(f"⚠︎ Non reconnu, donc ignoré : {html.escape(', '.join(unknown))}")
    if any(k != "alertes" for kinds in friends.values() for k in kinds):
        lines.append("Pour « matin » et « bilan », la ligne EMAILS_AMIS doit aussi figurer dans main.yml et weekly.yml.")
    return "<br />".join(lines)


def share_with_friends(alerts: list[dict], time_str: str) -> None:
    """Après l'e-mail de Théo. En mode test, seul Théo reçoit l'aperçu de la version de ses amis."""
    if TEST_MODE:
        friends, unknown = load_friends()
        if friends or unknown:
            page = build_alert_html(alerts, time_str, True, for_friend=True, test_note=friends_test_note(friends, unknown))
            send_email(f"[TEST] Version pour tes amis ({len(friends)})", page, SENDER_NAME)
        return
    friends = friends_for("alertes")
    if friends:
        send_to_friends(friends, build_subject(alerts, False), build_alert_html(alerts, time_str, False, for_friend=True), SENDER_NAME)


if __name__ == "__main__":
    if EN_PAUSE and not TEST_MODE:
        print("Alertes de seuil en pause : rien n'est vérifié ni envoyé.")
        raise SystemExit(0)
    now = get_paris_now()
    time_str = now.strftime("%d/%m/%Y à %Hh%M")
    watchlist = load_watchlist()
    state = load_state()

    print(f"Vérification des seuils ({time_str})...")
    triggered, all_moves, to_mark = check_watchlist(watchlist, now.date(), state, test_mode=TEST_MODE)

    if TEST_MODE:
        if not triggered:
            print("Mode test activé : envoi d'un aperçu avec les 3 plus gros écarts.")
            triggered = all_moves[:3]
        to_mark = {"moves": [], "levels": []}

    if not triggered:
        print("Aucun seuil franchi (ou alerte déjà envoyée). Ni e-mail ni notification.")
    else:
        for a in triggered[:6]:
            a["headlines"] = fetch_headlines(a["item"])
        # Notification sur le téléphone, sans e-mail. L'e-mail ne sert que de secours, pour ne jamais perdre une alerte.
        if not send_push(*build_push(triggered, TEST_MODE)):
            send_email(build_subject(triggered, TEST_MODE), build_alert_html(triggered, time_str, TEST_MODE), SENDER_NAME)
        print("Alerte envoyée avec succès !")
        try:
            share_with_friends(triggered, time_str)
        except Exception as e:  # l'alerte est déjà chez Théo : elle doit être mémorisée quoi qu'il arrive ici
            print(f"Envoi aux amis impossible ({type(e).__name__}).")
        sent_at = now.isoformat(timespec="minutes")
        for key in to_mark["moves"]:
            state["moves"][key] = sent_at
        for key in to_mark["levels"]:
            state["levels"][key] = sent_at

    if not TEST_MODE:
        save_state(state, now.date())
