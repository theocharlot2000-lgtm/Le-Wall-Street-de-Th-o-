import json
import os
import time
from datetime import date

from google import genai
from google.genai import types

from config import GEMINI_API_KEY, GEMINI_TIMEOUT_MS, WATCHLIST, close_on_or_before

GEMINI_MODEL = "gemini-3.1-flash-lite"
WATCHLIST_BATCH_SIZE = 5


class TruncatedResponse(Exception):
    """La réponse a atteint max_output_tokens : le JSON est coupé, inutile de réessayer à l'identique."""


def _is_truncated(response) -> bool:
    try:
        reason = response.candidates[0].finish_reason
    except Exception:
        return False
    return "MAX_TOKENS" in str(getattr(reason, "name", reason) or "")


def call_gemini_json(client: genai.Client, prompt: str, label: str):
    last_err = None
    for attempt in range(1, 5):
        try:
            print(f"[{label}] Essai {attempt}/4 avec {GEMINI_MODEL}...")
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=8192,
                    temperature=0.2,
                    http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_MS),
                ),
            )
            if _is_truncated(response):
                raise TruncatedResponse(f"[{label}] réponse coupée (max_output_tokens atteint)")
            text = (response.text or "").strip()
            if text.startswith("```json"):
                text = text[7:]
            elif text.startswith("```"):
                text = text[3:]
            if text.endswith("```"):
                text = text[:-3]
            return json.loads(text.strip())
        except TruncatedResponse:
            raise
        except Exception as e:
            last_err = e
            print(f"[{label}] Échec tentative {attempt} : {e}")
            if attempt < 4:
                wait = attempt * 10
                print(f"[{label}] Nouvelle tentative dans {wait} secondes...")
                time.sleep(wait)
    raise last_err


# --- Sources : l'IA cite un identifiant (A3, M7…), jamais une URL ---------------
# Les URL Google News font ~250 caractères : les recopier coûte des tokens et l'IA
# peut en inventer. On lui donne un identifiant court et on remet l'URL nous-mêmes.

def _tag_articles(groups: dict[str, list[dict]], prefix: str) -> tuple[dict[str, list[dict]], dict[str, str]]:
    links: dict[str, str] = {}
    tagged: dict[str, list[dict]] = {}
    n = 0
    for key, articles in groups.items():
        out = []
        for art in articles or []:
            n += 1
            art_id = f"{prefix}{n}"
            links[art_id] = art.get("link", "")
            out.append({"id": art_id, **{k: v for k, v in art.items() if k != "link"}})
        tagged[key] = out
    return tagged, links


def _attach_url(obj: dict, links: dict[str, str]) -> dict:
    """Remplace le champ "src" renvoyé par l'IA par la vraie URL ("" si l'identifiant est inconnu)."""
    if not isinstance(obj, dict):
        return obj
    src = str(obj.pop("src", "") or "").strip()
    obj["url"] = links.get(src, "")
    return obj


SRC_FIELD_DOC = "Identifiant de l'article source tel que fourni dans le champ id (ex: A3)"
SRC_RULE = "- Pour \"src\", recopie uniquement un identifiant \"id\" présent dans les données ; n'écris jamais d'URL."


def summarize_macro(
    client: genai.Client,
    macro_news: dict[str, list[dict]],
    market_data: dict,
    thermometer: list[dict],
) -> dict:
    spx = market_data.get("S&P 500")
    spx_info = (
        f"S&P 500 : {spx['last_price']} ({spx['day_pct']:+.2f}% 24h, {spx['month_pct']:+.2f}% 1M)"
        if spx else ""
    )
    thermo_info = ", ".join(f"{m['label']}: {m['value_str']} ({m['pct']:+.2f}%)" for m in thermometer)
    tagged_news, links = _tag_articles(macro_news, "M")

    prompt = f"""
    Tu es un stratégiste de marché et veilleur technologique senior qui rédige un briefing matinal riche et précis EN FRANÇAIS pour un investisseur exigeant.
    À partir des repères cross-asset et des 3 flux d'actualités ci-dessous (finance/macro, géopolitique, science/recherche), produis :
    1) "market_overview" : une synthèse globale de l'ambiance des marchés en 3 à 4 phrases fournies (mode Risk-On ou Risk-Off selon VIX/taux US 10Y/SOX, tendances Europe/US, risques géopolitiques ou politiques du jour).
    2) "macro_highlights" : EXACTEMENT 8 cartes majeures à retenir absolument, afin de remplir une grille de 2 lignes x 4 colonnes sans espace vide.

    Répartition OBLIGATOIRE des 8 cartes (dans cet ordre) :
    - 5 cartes issues du flux "finance_macro" dans les catégories : "Banques centrales", "Politique", "Marchés", "Entreprises".
    - 3 cartes dédiées aux thèmes stratégiques et scientifiques :
      * 1 ou 2 cartes "Géopolitique" (issues du flux "geopolitics" : tensions internationales, sanctions, diplomatie, défense, commerce mondial et impact stratégique/économique).
      * 1 ou 2 cartes "Science & Recherche" (issues du flux "science_research" : avancées scientifiques majeures, découvertes, fusion, quantique, biotech, IA, spatial et implications futures).
      (Total Géopolitique + Science & Recherche = exactement 3, donc 5 + 3 = 8 cartes au total.)

    Renvoie UNIQUEMENT un objet JSON valide respectant strictement cette structure :
    {{
      "market_overview": "Paragraphe dense et fluide de 3 à 4 phrases.",
      "macro_highlights": [
        {{
          "category": "Banques centrales" | "Politique" | "Marchés" | "Entreprises" | "Géopolitique" | "Science & Recherche",
          "title": "Titre clair et informatif (max 14 mots)",
          "impact": "Analyse détaillée en 2 à 3 phrases : ce qui s'est passé (avec chiffres ou faits précis présents dans les sources) ET les conséquences concrètes pour les marchés, la géopolitique ou les secteurs d'avenir.",
          "src": "{SRC_FIELD_DOC}"
        }}
      ]
    }}

    Règles strictes :
    - Traduis et synthétise TOUT en français naturel, même si les sources géopolitiques ou scientifiques sont en anglais.
    - Renvoie exactement 8 éléments dans "macro_highlights", sans doublon.
    - N'invente aucun fait absent des articles fournis.
    {SRC_RULE}

    Repères Cross-Asset : {spx_info} | {thermo_info}
    Articles bruts : {json.dumps(tagged_news, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, "Macro & Veille")
    highlights = [_attach_url(h, links) for h in parsed.get("macro_highlights", [])[:8] if isinstance(h, dict)]
    return {
        "market_overview": parsed.get("market_overview", ""),
        "macro_highlights": highlights,
    }


def _fallback_watchlist_item(company: str, reason: str) -> dict:
    return {
        "company": company,
        "sentiment": "ras",
        "action": "attendre",
        "action_reason": reason,
        "points": [],
        "ai_failed": True,
    }


def _settle_signal(item: dict, prev: dict | None) -> None:
    """Un signal ne change que si l'IA dit pourquoi ; « change_reason » n'existe que pour un vrai changement."""
    why = str(item.pop("change_reason", "") or "").strip()
    action = str(item.get("action", "")).lower().strip()
    if not prev:
        return
    if action == prev["action"]:
        if prev.get("why"):  # déjà changé plus tôt dans la journée : on garde l'explication
            item["change_reason"] = prev["why"]
    elif why:
        item["change_reason"] = why
    else:
        print(f"Signal {item.get('company')} : changement non justifié ({prev['action']} -> {action}), signal précédent conservé.")
        item["action"] = prev["action"]


def summarize_watchlist_batch(
    client: genai.Client,
    batch_companies: list[str],
    raw_data: dict,
    market_data: dict,
    batch_idx: int,
    previous: dict[str, dict] | None = None,
) -> list[dict]:
    tagged_news, links = _tag_articles({c: raw_data.get(c, []) for c in batch_companies}, "A")
    compact_batch = {}
    for company in batch_companies:
        st = market_data.get(company)
        cfg = WATCHLIST.get(company, {})
        compact_batch[company] = {
            "sector": cfg.get("sector", ""),
            "targets": {"buy_below": cfg.get("buy_below"), "sell_above": cfg.get("sell_above")},
            "news": tagged_news.get(company, []),
            "quant": {
                "price": f"{st['last_price']}{st['currency']}",
                "change_24h_pct": round(st["day_pct"], 2),
                "change_5d_pct": round(st["week_pct"], 2),
                "change_1m_pct": round(st["month_pct"], 2),
                "change_3m_pct": round(st["three_month_pct"], 2),
                "alpha_vs_sp500_1m_pct": st["alpha_1m"],
                "alpha_vs_sp500_3m_pct": st["alpha_3m"],
                "rsi_14": st["rsi14"],
                "vs_mm50_pct": st["vs_mm50"],
                "vs_mm200_pct": st["vs_mm200"],
                "ma_structure": st["ma_signal"],
                "drawdown_from_52w_high_pct": st["drawdown_52w"],
                "relative_volume_20d": st["rel_vol"],
                "earnings_within_7d": st["earnings_soon"],
            } if st else None,
            "fundamentals": {
                "forward_pe": st["forward_pe"],
                "operating_margin_pct": st["op_margin"],
                "revenue_growth_pct": st["rev_growth"],
                "analyst_target_upside_pct": st["analyst_upside"],
                "beta": st["beta"],
                "short_interest_pct": st["short_pct"],
                "insiders_60d": st["insiders_60d"],
            } if st else None,
        }
        prev = (previous or {}).get(company.strip().lower())
        if prev:
            compact_batch[company]["previous_signal"] = {k: prev[k] for k in ("date", "action", "reason") if prev.get(k)}
        if st and st.get("stale"):
            compact_batch[company]["price_warning"] = f"Cours non actualisé, dernier connu : {st['stale']}"

    prompt = f"""
    Tu es un analyste quantitatif et fondamental senior. Rédige EN FRANÇAIS une analyse détaillée et rigoureuse pour chaque valeur
    en croisant : actualités 24h + technique (RSI 14j, MM50/MM200, Alpha vs S&P 500, drawdown 52S, volume relatif) + valorisation/consensus (Forward P/E, marges, potentiel cible analystes, short interest, insiders).

    Renvoie UNIQUEMENT un tableau JSON valide respectant strictement cette structure :
    [
      {{
        "company": "Nom exact de l'entreprise ou indicateur",
        "sentiment": "haussier" | "baissier" | "neutre" | "ras",
        "action": "acheter" | "vendre" | "attendre",
        "change_reason": "Vide si \"action\" est la même que dans \"previous_signal\" (ou s'il n'y en a pas). Sinon, une phrase simple de 25 mots maximum : le fait nouveau et précis qui justifie le changement.",
        "action_reason": "Analyse argumentée de 2 à 3 phrases (45 à 65 mots) qui croise explicitement technique (RSI, MM50/MM200, Alpha vs S&P 500), fondamentaux/consensus (Forward P/E, potentiel analystes, insiders ou short interest si présents), catalyseurs des actus et risque de résultats imminents.",
        "points": [
          {{
            "text": "Point développé en 2 phrases complètes : d'abord le fait précis (chiffres, contrat, recommandation, événement), puis son impact concret sur le titre ou le secteur.",
            "src": "{SRC_FIELD_DOC}"
          }}
        ]
      }}
    ]

    Règles strictes :
    - Traduis et synthétise TOUT en français naturel, même si les sources sont en anglais.
    - Inclus toutes les entrées de la liste, dans le même ordre et avec exactement le même nom.
    - Sélectionne entre 2 et 4 points clés par valeur lorsqu'il y a de l'actualité (ignore doublons et bruit).
    - N'invente AUCUN chiffre absent des données fournies.
    {SRC_RULE}
    - Pour "action" ("acheter", "vendre" ou "attendre") : sois discipliné. Évite "acheter" si le RSI est en surachat (>72) ou si le cours dépasse déjà l'objectif moyen des analystes sans nouveau catalyseur ; privilégie "attendre" si les signaux sont mixtes ou pour les indicateurs obligataires (OAT, Spread OAT–Bund).
    - Stabilité du signal : si une valeur a un champ "previous_signal", garde la même "action", sauf si un fait NOUVEAU et important la remet en cause (résultats, contrat majeur, changement d'objectif notable, franchissement de la MM50 ou de la MM200, RSI entré en zone extrême, variation de plus de 5 %). Une petite variation du cours, une actualité mineure ou une nouvelle lecture des mêmes chiffres ne suffisent pas. Passer directement de "acheter" à "vendre", ou l'inverse, doit rester exceptionnel : passe d'abord par "attendre".
    - Si une valeur a un champ "price_warning", son cours n'est pas à jour : ne commente pas sa variation 24h comme si elle datait d'aujourd'hui.
    - Si aucune actu marquante sur les dernières 24h, mets "sentiment": "ras", "points": [], mais rédige tout de même un "action_reason" complet basé sur les indicateurs techniques et fondamentaux (ou le contexte macro pour l'OAT / Spread).

    Données brutes : {json.dumps(compact_batch, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, f"Watchlist lot {batch_idx}")
    if isinstance(parsed, dict):
        parsed = parsed.get("watchlist") or next((v for v in parsed.values() if isinstance(v, list)), [])
    items = [x for x in parsed if isinstance(x, dict)] if isinstance(parsed, list) else []
    for item in items:
        item["points"] = [_attach_url(p, links) for p in item.get("points") or [] if isinstance(p, dict)]
        _settle_signal(item, (previous or {}).get(str(item.get("company", "")).strip().lower()))
    return items


def summarize_watchlist_safe(
    client: genai.Client,
    batch_companies: list[str],
    raw_data: dict,
    market_data: dict,
    batch_idx: str,
    previous: dict[str, dict] | None = None,
) -> list[dict]:
    """Analyse un lot ; si la réponse est coupée, le scinde en deux ; si l'IA échoue, met des cartes neutres
    au lieu de faire planter tout le bot (l'e-mail et le terminal partent quand même)."""
    try:
        return summarize_watchlist_batch(client, batch_companies, raw_data, market_data, batch_idx, previous)
    except TruncatedResponse as e:
        if len(batch_companies) > 1:
            mid = len(batch_companies) // 2
            print(f"{e} -> lot {batch_idx} scindé en deux.")
            return (
                summarize_watchlist_safe(client, batch_companies[:mid], raw_data, market_data, f"{batch_idx}a", previous)
                + summarize_watchlist_safe(client, batch_companies[mid:], raw_data, market_data, f"{batch_idx}b", previous)
            )
        print(f"{e} -> {batch_companies[0]} sans analyse IA.")
    except Exception as e:
        print(f"[Watchlist lot {batch_idx}] Analyse IA impossible : {e}")
    return [
        _fallback_watchlist_item(c, "Analyse IA indisponible aujourd'hui (erreur ou quota Gemini) : seuls les indicateurs chiffrés sont à jour.")
        for c in batch_companies
    ]


def summarize_radar_x(client: genai.Client, radar_news: dict[str, list[dict]]) -> list[dict]:
    if not any(radar_news.values()):
        return []
    tagged_news, links = _tag_articles(radar_news, "R")
    most = 9 if len(radar_news) > 10 else 6  # beaucoup de monde suivi : plus de déclarations gardées

    prompt = f"""
    Tu es un analyste macro et géopolitique senior. À partir des dépêches ci-dessous relayant les posts X (Twitter), Truth Social et déclarations publiques de personnalités influentes, sélectionne UNIQUEMENT les {most - 2} à {most} sorties ayant un réel impact économique, boursier, technologique ou géopolitique.
    Ignore totalement les mèmes, polémiques personnelles ou bruits sans conséquence pour les marchés.

    Renvoie UNIQUEMENT un tableau JSON valide respectant strictement cette structure :
    [
      {{
        "person": "Nom de la personnalité (ex: Elon Musk, Donald Trump, Jensen Huang, Christine Lagarde)",
        "handle": "Compte X ou fonction courte (ex: @elonmusk, @realDonaldTrump, PDG NVIDIA, BCE)",
        "category": "Politique" | "Géopolitique" | "Banques centrales" | "Science & Tech" | "Marchés",
        "impact_level": "fort" | "moyen",
        "headline": "Titre percutant en français (max 14 mots)",
        "quote": "Synthèse fidèle en 1 phrase de ce que la personne a posté ou déclaré.",
        "market_impact": "Conséquence concrète en 1 à 2 phrases pour les marchés, la politique ou les secteurs clés (semi-conducteurs, IA, défense, énergie, taux).",
        "src": "{SRC_FIELD_DOC}"
      }}
    ]

    Règles strictes :
    - Rédige et traduis TOUT en français naturel.
    - N'invente aucune déclaration absente des sources fournies.
    {SRC_RULE}
    - Au maximum 2 sorties par personne, et varie les personnes et les pays quand l'actualité le permet.
    - Classe par ordre d'importance (les impacts "fort" en premier).

    Sources brutes : {json.dumps(tagged_news, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, "Radar X & Pouvoir")
    if isinstance(parsed, dict):
        parsed = next((v for v in parsed.values() if isinstance(v, list)), [])
    if not isinstance(parsed, list):
        return []
    return [_attach_url(r, links) for r in parsed[:most] if isinstance(r, dict)]


def summarize_all(
    raw_data: dict,
    market_data: dict,
    macro_news: dict[str, list[dict]],
    thermometer: list[dict],
    radar_news: dict[str, list[dict]],
    previous_signals: dict[str, dict] | None = None,
) -> dict:
    client = genai.Client(api_key=GEMINI_API_KEY)

    try:
        macro_result = summarize_macro(client, macro_news, market_data, thermometer)
    except Exception as e:
        print(f"Synthèse macro indisponible : {e}")
        macro_result = {"market_overview": "", "macro_highlights": []}
    time.sleep(3)

    try:
        radar_result = summarize_radar_x(client, radar_news)
    except Exception as e:
        print(f"Radar X indisponible : {e}")
        radar_result = []
    time.sleep(3)

    companies = list(raw_data.keys())
    watchlist_results = []
    for idx in range(0, len(companies), WATCHLIST_BATCH_SIZE):
        batch = companies[idx:idx + WATCHLIST_BATCH_SIZE]
        batch_num = (idx // WATCHLIST_BATCH_SIZE) + 1
        watchlist_results.extend(
            summarize_watchlist_safe(client, batch, raw_data, market_data, str(batch_num), previous_signals)
        )
        if idx + WATCHLIST_BATCH_SIZE < len(companies):
            time.sleep(3)

    # Une carte par valeur, dans l'ordre de la watchlist, même si l'IA en a oublié ou renommé une.
    by_name = {}
    for item in watchlist_results:
        key = str(item.get("company", "")).strip().lower()
        by_name.setdefault(key, item)
    ordered = []
    for company in companies:
        item = by_name.get(company.strip().lower())
        if item is None:
            item = _fallback_watchlist_item(company, "Valeur absente de la réponse de l'IA aujourd'hui : seuls les indicateurs chiffrés sont à jour.")
        item["company"] = company
        ordered.append(item)

    return {
        "market_overview": macro_result["market_overview"],
        "macro_highlights": macro_result["macro_highlights"],
        "radar_x": radar_result,
        "watchlist": ordered,
    }


# --- Track record -----------------------------------------------------------------
# Règles de mesure (pour que les chiffres ne flattent pas l'IA) :
# - Entrée : clôture de la première séance datée du jour du signal ou après. Le bot tourne à 7h
#   et l'IA lit des actus publiées après la dernière clôture : acheter à cette clôture-là serait impossible.
# - Horizons : 5 séances (≈ 1 semaine) et 21 séances (≈ 1 mois) après l'entrée, figés une fois atteints.
# - Référence : le S&P 500 sur exactement les mêmes dates.
# - Les résultats sont enregistrés dans signals_history.json : une valeur retirée de la watchlist garde ses stats.

SIGNALS_PATH = "signals_history.json"
SIGNALS_MAX = 3000
SPX_TICKER = "^GSPC"
HORIZONS = (("1s", 5, "1 semaine"), ("1m", 21, "1 mois"))


def load_signal_history(path: str = SIGNALS_PATH) -> list[dict]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_signal_history(history: list[dict], path: str = SIGNALS_PATH) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(history[-SIGNALS_MAX:], f, ensure_ascii=False, indent=2)
        f.write("\n")


def record_ai_signals(
    items: list[dict],
    market_data: dict,
    iso_date: str,
    path: str = SIGNALS_PATH,
) -> list[dict]:
    history = load_signal_history(path)
    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    history = [h for h in history if h.get("date") != iso_date]  # relance le même jour : on remplace

    added = 0
    for item in items:
        action = str(item.get("action", "")).lower().strip()
        if action not in ("acheter", "vendre"):
            continue
        raw_company = item.get("company", "")
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        if not stock or stock.get("_from_cache") or stock.get("stale"):
            continue  # cours périmé : on n'archive pas un signal basé dessus
        history.append({
            "date": iso_date,
            "company": raw_company,
            "ticker": stock["ticker"],
            "action": action,
            "price_at_signal": stock["last_price"],
            "currency": stock["currency"],
        })
        added += 1

    save_signal_history(history, path)
    print(f"Track Record : {added} signal(s) Acheter/Vendre archivé(s) dans {path}.")
    return history


def series_points(series_1y: list[dict] | None) -> list[tuple[date, float]]:
    pts = []
    for pt in series_1y or []:
        try:
            pts.append((date.fromisoformat(pt["d"]), float(pt["p"])))
        except (KeyError, TypeError, ValueError):
            continue
    pts.sort()
    return pts


def update_signal_outcomes(
    history: list[dict],
    series_by_ticker: dict[str, list[tuple[date, float]]],
    today: date,
) -> int:
    """Calcule et fige l'entrée et les performances à 1 semaine / 1 mois. Renvoie le nombre de résultats figés."""
    # La séance du jour peut être incomplète (crypto, Asie) : on ne s'en sert jamais.
    complete = {t: [(d, p) for d, p in pts if d < today and p > 0] for t, pts in series_by_ticker.items()}
    spx = complete.get(SPX_TICKER, [])
    frozen = 0

    for sig in history:
        if all(f"ret_{k}" in sig for k, _, _ in HORIZONS):
            continue
        pts = complete.get(sig.get("ticker", ""))
        try:
            sig_date = date.fromisoformat(sig["date"])
        except (KeyError, ValueError):
            continue
        if not pts:
            continue
        idx = next((i for i, (d, _) in enumerate(pts) if d >= sig_date), None)
        if idx is None:
            continue  # la séance d'entrée n'est pas encore close

        entry_date, entry_price = pts[idx]
        sig["entry_date"] = entry_date.isoformat()
        sig["entry_price"] = round(entry_price, 4)

        for key, n_sessions, _ in HORIZONS:
            if f"ret_{key}" in sig or idx + n_sessions >= len(pts):
                continue
            exit_date, exit_price = pts[idx + n_sessions]
            # Entrée et sortie lues dans la même série : les ajustements de dividendes s'annulent.
            sig[f"ret_{key}"] = round((exit_price / entry_price - 1) * 100, 2)
            sig[f"exit_{key}"] = exit_date.isoformat()
            spx_in = close_on_or_before(spx, entry_date)
            spx_out = close_on_or_before(spx, exit_date)
            if spx_in and spx_out and sig.get("ticker") != SPX_TICKER:
                sig[f"spx_{key}"] = round((spx_out / spx_in - 1) * 100, 2)
            frozen += 1

    print(f"Track Record : {frozen} résultat(s) figé(s) à 1 semaine / 1 mois.")
    return frozen


def _summarize_results(results: list[dict]) -> dict | None:
    if not results:
        return None
    wins = sum(1 for r in results if r["dir_pct"] > 0)
    with_spx = [r for r in results if r["vs_spx"] is not None]
    return {
        "count": len(results),
        "wins": wins,
        "win_rate": round(wins / len(results) * 100, 1),
        "avg_dir": round(sum(r["dir_pct"] for r in results) / len(results), 2),
        "beat_spx": sum(1 for r in with_spx if r["vs_spx"] > 0),
        "spx_count": len(with_spx),
        "avg_vs_spx": round(sum(r["vs_spx"] for r in with_spx) / len(with_spx), 2) if with_spx else None,
    }


def evaluate_live_track_record(history: list[dict], market_data: dict, today: date) -> dict:
    price_by_ticker = {st["ticker"]: st["last_price"] for st in market_data.values() if st}
    rows = []
    stats_input = {key: [] for key, _, _ in HORIZONS}

    for sig in history:
        action = str(sig.get("action", "")).lower()
        sign = 1 if action == "acheter" else -1
        try:
            sig_date = date.fromisoformat(sig["date"])
        except (KeyError, ValueError):
            continue

        row = {
            "date": sig_date.strftime("%d/%m/%Y"),
            "age": (today - sig_date).days,
            "company": sig.get("company", ""),
            "action": action,
            "currency": sig.get("currency", ""),
            "entry": sig.get("entry_price"),
            "entry_date": date.fromisoformat(sig["entry_date"]).strftime("%d/%m") if sig.get("entry_date") else None,
            "live_dir": None,
            "horizons": {},
        }
        for key, _, _ in HORIZONS:
            ret = sig.get(f"ret_{key}")
            if ret is None:
                continue
            spx = sig.get(f"spx_{key}")
            res = {
                "dir_pct": round(sign * ret, 2),
                "vs_spx": round(sign * (ret - spx), 2) if spx is not None else None,
            }
            row["horizons"][key] = res
            stats_input[key].append({**res, "company": row["company"], "action": action, "date": row["date"]})

        current = price_by_ticker.get(sig.get("ticker"))
        if row["entry"] and current and "1m" not in row["horizons"]:
            row["live_dir"] = round(sign * (current / row["entry"] - 1) * 100, 2)
        rows.append(row)

    ref_key = "1m" if stats_input["1m"] else "1s"
    ref = stats_input[ref_key]
    rows.sort(key=lambda r: r["date"][6:] + r["date"][3:5] + r["date"][:2], reverse=True)  # plus récents d'abord
    return {
        "total_logged": len(rows),
        "horizons": {key: _summarize_results(stats_input[key]) for key, _, _ in HORIZONS},
        "best": max(ref, key=lambda r: r["dir_pct"]) if ref else None,
        "worst": min(ref, key=lambda r: r["dir_pct"]) if ref else None,
        "ref_label": dict((k, lbl) for k, _, lbl in HORIZONS)[ref_key],
        "rows": rows[:60],
    }


def weekly_track_record(
    history: list[dict],
    series_by_ticker: dict[str, list[tuple[date, float]]],
    monday: date,
    today: date,
) -> dict:
    """Résumé pour le bilan du dimanche (appeler update_signal_outcomes avant).

    - "emitted" : signaux émis depuis lundi, mesurés provisoirement de leur entrée à la dernière clôture ;
    - "matured" : résultats à 1 semaine / 1 mois tombés cette semaine ;
    - "total"   : cumul de tous les résultats définitifs.
    """
    complete = {t: [(d, p) for d, p in pts if d < today and p > 0] for t, pts in series_by_ticker.items()}
    spx = complete.get(SPX_TICKER, [])
    live, emitted = [], 0
    matured = {key: [] for key, _, _ in HORIZONS}
    total = {key: [] for key, _, _ in HORIZONS}
    entries = []

    def result(sig: dict, ret: float, spx_ret: float | None) -> dict:
        sign = 1 if sig.get("action") == "acheter" else -1
        return {
            "company": sig.get("company", ""),
            "action": sig.get("action", ""),
            "date": sig["date"],
            "dir_pct": round(sign * ret, 2),
            "vs_spx": round(sign * (ret - spx_ret), 2) if spx_ret is not None else None,
        }

    for sig in history:
        try:
            sig_date = date.fromisoformat(sig["date"])
            entry_date = date.fromisoformat(sig["entry_date"]) if sig.get("entry_date") else None
        except (KeyError, ValueError):
            continue
        if entry_date:
            entries.append(entry_date)

        for key, _, _ in HORIZONS:
            if sig.get(f"ret_{key}") is None:
                continue
            res = result(sig, sig[f"ret_{key}"], sig.get(f"spx_{key}"))
            total[key].append(res)
            if monday <= date.fromisoformat(sig[f"exit_{key}"]) <= today:
                matured[key].append(res)

        if not monday <= sig_date <= today:
            continue
        emitted += 1
        pts = complete.get(sig.get("ticker", ""))
        if not entry_date or not pts or pts[-1][0] <= entry_date:
            continue  # entré à la dernière clôture : rien à mesurer pour l'instant
        entry = close_on_or_before(pts, entry_date)
        last_day, last = pts[-1]
        spx_in, spx_out = close_on_or_before(spx, entry_date), close_on_or_before(spx, last_day)
        comparable = spx_in and spx_out and sig.get("ticker") != SPX_TICKER
        spx_ret = (spx_out / spx_in - 1) * 100 if comparable else None
        live.append(result(sig, (last / entry - 1) * 100, spx_ret))

    first_entry = min(entries) if entries else None
    return {
        "logged": len(history),
        "emitted": emitted,
        "live": _summarize_results(live),
        "matured": {key: _summarize_results(matured[key]) for key, _, _ in HORIZONS},
        "total": {key: _summarize_results(total[key]) for key, _, _ in HORIZONS},
        "best": max(live, key=lambda r: r["dir_pct"]) if live else None,
        "worst": min(live, key=lambda r: r["dir_pct"]) if len(live) > 1 else None,
        "first_entry": first_entry,
    }
