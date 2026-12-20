import json
import os
import time
from datetime import date

from google import genai
from google.genai import types

from config import GEMINI_API_KEY, WATCHLIST


def call_gemini_json(client: genai.Client, prompt: str, label: str):
    last_err = None
    for attempt in range(1, 5):
        try:
            print(f"[{label}] Essai {attempt}/4 avec gemini-3.1-flash-lite...")
            response = client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=8192,
                    temperature=0.2,
                ),
            )
            text = (response.text or "").strip()
            if text.startswith("```json"):
                text = text[7:]
            elif text.startswith("```"):
                text = text[3:]
            if text.endswith("```"):
                text = text[:-3]
            return json.loads(text.strip())
        except Exception as e:
            last_err = e
            print(f"[{label}] Échec tentative {attempt} : {e}")
            if attempt < 4:
                wait = attempt * 10
                print(f"[{label}] Nouvelle tentative dans {wait} secondes...")
                time.sleep(wait)
    raise last_err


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
          "url": "URL exacte de l'article"
        }}
      ]
    }}

    Règles strictes :
    - Traduis et synthétise TOUT en français naturel, même si les sources géopolitiques ou scientifiques sont en anglais.
    - Renvoie exactement 8 éléments dans "macro_highlights", sans doublon.
    - N'invente aucun fait ni aucune URL absente des articles fournis.

    Repères Cross-Asset : {spx_info} | {thermo_info}
    Articles bruts : {json.dumps(macro_news, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, "Macro & Veille")
    return {
        "market_overview": parsed.get("market_overview", ""),
        "macro_highlights": parsed.get("macro_highlights", [])[:8],
    }


def summarize_watchlist_batch(
    client: genai.Client,
    batch_companies: list[str],
    raw_data: dict,
    market_data: dict,
    batch_idx: int,
) -> list[dict]:
    compact_batch = {}
    for company in batch_companies:
        st = market_data.get(company)
        cfg = WATCHLIST.get(company, {})
        compact_batch[company] = {
            "sector": cfg.get("sector", ""),
            "targets": {"buy_below": cfg.get("buy_below"), "sell_above": cfg.get("sell_above")},
            "news": raw_data.get(company, []),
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

    prompt = f"""
    Tu es un analyste quantitatif et fondamental senior. Rédige EN FRANÇAIS une analyse détaillée et rigoureuse pour chaque valeur
    en croisant : actualités 24h + technique (RSI 14j, MM50/MM200, Alpha vs S&P 500, drawdown 52S, volume relatif) + valorisation/consensus (Forward P/E, marges, potentiel cible analystes, short interest, insiders).

    Renvoie UNIQUEMENT un tableau JSON valide respectant strictement cette structure :
    [
      {{
        "company": "Nom exact de l'entreprise ou indicateur",
        "sentiment": "haussier" | "baissier" | "neutre" | "ras",
        "action": "acheter" | "vendre" | "attendre",
        "action_reason": "Analyse argumentée de 2 à 3 phrases (45 à 65 mots) qui croise explicitement technique (RSI, MM50/MM200, Alpha vs S&P 500), fondamentaux/consensus (Forward P/E, potentiel analystes, insiders ou short interest si présents), catalyseurs des actus et risque de résultats imminents.",
        "points": [
          {{
            "text": "Point développé en 2 phrases complètes : d'abord le fait précis (chiffres, contrat, recommandation, événement), puis son impact concret sur le titre ou le secteur.",
            "url": "URL exacte de l'article"
          }}
        ]
      }}
    ]

    Règles strictes :
    - Traduis et synthétise TOUT en français naturel, même si les sources sont en anglais.
    - Inclus toutes les entrées de la liste, dans le même ordre et avec exactement le même nom.
    - Sélectionne entre 2 et 4 points clés par valeur lorsqu'il y a de l'actualité (ignore doublons et bruit).
    - N'invente AUCUN chiffre absent des données fournies.
    - Pour "action" ("acheter", "vendre" ou "attendre") : sois discipliné. Évite "acheter" si le RSI est en surachat (>72) ou si le cours dépasse déjà l'objectif moyen des analystes sans nouveau catalyseur ; privilégie "attendre" si les signaux sont mixtes ou pour les indicateurs obligataires (OAT, Spread OAT–Bund).
    - Si aucune actu marquante sur les dernières 24h, mets "sentiment": "ras", "points": [], mais rédige tout de même un "action_reason" complet basé sur les indicateurs techniques et fondamentaux (ou le contexte macro pour l'OAT / Spread).

    Données brutes : {json.dumps(compact_batch, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, f"Watchlist lot {batch_idx}")
    if isinstance(parsed, dict) and "watchlist" in parsed:
        return parsed["watchlist"]
    return parsed


def summarize_radar_x(client: genai.Client, radar_news: dict[str, list[dict]]) -> list[dict]:
    if not any(radar_news.values()):
        return []

    prompt = f"""
    Tu es un analyste macro et géopolitique senior. À partir des dépêches ci-dessous relayant les posts X (Twitter), Truth Social et déclarations publiques de personnalités influentes, sélectionne UNIQUEMENT les 4 à 6 sorties ayant un réel impact économique, boursier, technologique ou géopolitique.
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
        "url": "URL exacte de l'article"
      }}
    ]

    Règles strictes :
    - Rédige et traduis TOUT en français naturel.
    - N'invente aucune déclaration ni aucune URL absente des sources fournies.
    - Classe par ordre d'importance (les impacts "fort" en premier).

    Sources brutes : {json.dumps(radar_news, ensure_ascii=False)}
    """
    parsed = call_gemini_json(client, prompt, "Radar X & Pouvoir")
    if isinstance(parsed, dict):
        for val in parsed.values():
            if isinstance(val, list):
                return val[:6]
        return []
    return parsed[:6] if isinstance(parsed, list) else []


def summarize_all(
    raw_data: dict,
    market_data: dict,
    macro_news: dict[str, list[dict]],
    thermometer: list[dict],
    radar_news: dict[str, list[dict]],
) -> dict:
    client = genai.Client(api_key=GEMINI_API_KEY)

    macro_result = summarize_macro(client, macro_news, market_data, thermometer)
    time.sleep(3)

    try:
        radar_result = summarize_radar_x(client, radar_news)
    except Exception as e:
        print(f"Radar X indisponible : {e}")
        radar_result = []
    time.sleep(3)

    companies = list(raw_data.keys())
    batch_size = 10
    watchlist_results = []
    for idx in range(0, len(companies), batch_size):
        batch = companies[idx:idx + batch_size]
        batch_num = (idx // batch_size) + 1
        watchlist_results.extend(
            summarize_watchlist_batch(client, batch, raw_data, market_data, batch_num)
        )
        if idx + batch_size < len(companies):
            time.sleep(3)

    return {
        "market_overview": macro_result["market_overview"],
        "macro_highlights": macro_result["macro_highlights"],
        "radar_x": radar_result,
        "watchlist": watchlist_results,
    }


def record_ai_signals(
    items: list[dict],
    market_data: dict,
    iso_date: str,
    path: str = "signals_history.json",
) -> list[dict]:
    history = []
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                history = json.load(f)
        except Exception:
            history = []

    market_lookup = {k.strip().lower(): v for k, v in market_data.items()}
    history = [h for h in history if h.get("date") != iso_date]

    added = 0
    for item in items:
        action = item.get("action", "").lower().strip()
        if action not in ("acheter", "vendre"):
            continue
        raw_company = item.get("company", "")
        stock = market_data.get(raw_company) or market_lookup.get(raw_company.strip().lower())
        if not stock:
            continue
        history.append({
            "date": iso_date,
            "company": raw_company,
            "ticker": stock["ticker"],
            "action": action,
            "price": stock["last_price"],
            "currency": stock["currency"],
        })
        added += 1

    history = history[-500:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    print(f"Track Record : {added} signal(s) Acheter/Vendre archivé(s) dans {path}.")
    return history


def evaluate_live_track_record(history: list[dict], market_data: dict, today: date) -> dict:
    prices_by_ticker = {st["ticker"]: st["last_price"] for st in market_data.values() if st}
    all_rows = []
    eval_all = []
    d7_rows = []
    d30_rows = []

    for sig in history:
        try:
            sig_date = date.fromisoformat(sig["date"])
            age = (today - sig_date).days
            ticker = sig["ticker"]
            entry = float(sig["price"])
            curr = prices_by_ticker.get(ticker)
            action = sig["action"].lower()
            if curr is None or entry <= 0:
                continue

            raw_pct = round(((curr - entry) / entry) * 100, 2)
            dir_pct = raw_pct if action == "acheter" else -raw_pct
            mature = age >= 5
            is_win = (dir_pct > 0) if mature else None

            row = {
                "date": sig_date.strftime("%d/%m/%Y"),
                "age": age,
                "company": sig["company"],
                "action": action,
                "entry": entry,
                "current": curr,
                "currency": sig.get("currency", ""),
                "raw_pct": raw_pct,
                "dir_pct": dir_pct,
                "mature": mature,
                "is_win": is_win,
            }
            all_rows.append(row)
            if mature:
                eval_all.append(row)
                if age < 25:
                    d7_rows.append(row)
                else:
                    d30_rows.append(row)
        except Exception:
            continue

    def summarize(rows: list[dict]) -> dict | None:
        if not rows:
            return None
        wins = sum(1 for r in rows if r["is_win"])
        avg_dir = sum(r["dir_pct"] for r in rows) / len(rows)
        return {
            "count": len(rows),
            "wins": wins,
            "win_rate": round((wins / len(rows)) * 100, 1),
            "avg_dir": round(avg_dir, 2),
        }

    best = max(eval_all, key=lambda r: r["dir_pct"]) if eval_all else None
    worst = min(eval_all, key=lambda r: r["dir_pct"]) if eval_all else None
    all_rows.reverse()

    return {
        "total_logged": len(all_rows),
        "overall": summarize(eval_all),
        "d7": summarize(d7_rows),
        "d30": summarize(d30_rows),
        "best": best,
        "worst": worst,
        "rows": all_rows[:60],
    }
