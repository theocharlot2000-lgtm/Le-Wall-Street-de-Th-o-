import os
from functools import partial

import opportunites
import robot
from watchlist_resolver import resolve_and_save_watchlist
from ai_engine import (
    SPX_TICKER,
    evaluate_live_track_record,
    load_signal_history,
    record_ai_signals,
    save_signal_history,
    series_points,
    summarize_all,
    update_signal_outcomes,
)
from analytics import (
    compute_correlation_matrix,
    compute_market_regime,
    detect_conditional_alerts,
)
from cache_manager import (
    flag_stale_prices,
    load_cache,
    merge_market_data,
    merge_radar_x,
    merge_thermometer,
    save_cache,
)
from config import (
    PORTFOLIO_RAW,
    SEND_EMAILS,
    TERMINAL_URL,
    WATCHLIST,
    EMAIL_WATCHLIST,
    get_paris_now,
)
from email_builder import build_morning_email_html, morning_subject
from fetchers import (
    compute_sector_pulse,
    enrich_relative_strength,
    fetch_macro_news,
    fetch_macro_thermometer,
    fetch_radar_x_news,
    fetch_recent_news,
    fetch_close_series,
    fetch_fx_to_eur,
    fetch_stock_data,
)
from mailer import scheduled_friends, send_email, send_to_friends
from portfolio import (
    PORTFOLIO_BENCHMARKS,
    benchmark_perf,
    compute_portfolio,
    currency_code,
    parse_portfolio,
    private_logs,
    resolve_positions,
)
from memoire import build_snapshot, changes_html, last_signals, load_previous, publish as publish_history, save_snapshot
from pwa_assets import generate_pwa_assets
from resultats import attach_sheets, build_results_block, update_watch
from suivi import build_reminders_block, journal_reminders
from terminal_builder import build_simulator_data, build_terminal_html
from zonebourse import fetch_or_cached as fetch_zonebourse


SENDER_NAME = "Golden Bull Trading"


def build_portfolio_summary(market_data: dict, series_by_ticker: dict, today) -> dict | None:
    positions = parse_portfolio(PORTFOLIO_RAW)
    if not positions:
        return None
    print("Valorisation du portefeuille privé...")
    known = {k.strip().lower() for k in WATCHLIST}
    extra_data = {}
    with private_logs():  # lignes détenues mais pas suivies : ni sur le site, ni dans les journaux publics
        for pos in positions:
            if pos["yf"] and pos["name"].strip().lower() not in known:
                st = fetch_stock_data(pos["yf"], today)
                if st:
                    extra_data[pos["yf"]] = st
        flag_stale_prices(extra_data, [], today)

        resolved, _ = resolve_positions(positions, market_data, extra_data, WATCHLIST)
        codes = {currency_code(p["stock"]) for p in resolved}
        codes = {"GBP" if c == "GBp" else c for c in codes}
        fx = fetch_fx_to_eur(codes)

    benchmarks = {}
    for label, ticker in PORTFOLIO_BENCHMARKS:
        pts = series_by_ticker.get(ticker) or fetch_close_series(ticker)
        benchmarks[label] = benchmark_perf(pts)

    return compute_portfolio(positions, market_data, extra_data, WATCHLIST, fx, benchmarks)


def main() -> None:
    now = get_paris_now()
    date_str = now.strftime("%d/%m/%Y")
    iso_date = now.strftime("%Y-%m-%d")
    updated_str = now.strftime("%d/%m/%Y à %Hh%M")
    
    resolve_and_save_watchlist(WATCHLIST)
    print("Récupération Cross-Asset, actualités (macro/géopo/science), quantitatif & fondamentaux...")
    prev_cache = load_cache()
    thermometer = fetch_macro_thermometer()
    macro_news = fetch_macro_news()
    radar_news = fetch_radar_x_news()
    zonebourse = fetch_zonebourse(prev_cache)
    news_by_company = {
        company: fetch_recent_news(company, cfg)
        for company, cfg in WATCHLIST.items()
    }
    market_data = {
        company: fetch_stock_data(cfg.get("yf", ""), now.date())
        for company, cfg in WATCHLIST.items()
    }

    thermometer, th_rec = merge_thermometer(thermometer, prev_cache)
    market_data, md_rec = merge_market_data(market_data, prev_cache)
    if th_rec or md_rec:
        print(f"Filet de sécurité cache : {th_rec} indicateurs macro et {md_rec} valeurs restaurés.")
    stale_names = flag_stale_prices(market_data, thermometer, now.date())
    if stale_names:
        print(f"Cours non actualisés, signalés sur le terminal et dans l'e-mail : {', '.join(stale_names)}.")

    enrich_relative_strength(market_data)
    sector_pulse = compute_sector_pulse(market_data)

    update_watch(market_data, prev_cache, now.date())
    print(f"Fiches résultats : {attach_sheets(market_data, now.date())} valeur(s) concernée(s).")

    print("Synthèse quantitative, fondamentale, macro, géopolitique et scientifique par l'IA...")
    previous_signals = {}
    try:
        previous_signals = last_signals(iso_date)
    except Exception as e:
        print(f"Signaux précédents indisponibles ({type(e).__name__}).")
    ai_result = summarize_all(news_by_company, market_data, macro_news, thermometer, radar_news, previous_signals)
    changed = [
        f"{it['company']} ({previous_signals[key]['action']} -> {it.get('action')} : {it.get('change_reason', '')})"
        for it in ai_result["watchlist"]
        if (key := it["company"].strip().lower()) in previous_signals
        and not it.get("ai_failed") and it.get("action") != previous_signals[key]["action"]
    ]
    print(f"Signaux changés depuis la dernière fois : {len(changed)}/{len(previous_signals)}. {' | '.join(changed)}")
    market_overview = ai_result["market_overview"]
    macro_highlights = ai_result["macro_highlights"]
    radar_x = merge_radar_x(ai_result["radar_x"], prev_cache)
    save_cache(thermometer, market_data, radar_x, updated_str, zonebourse=zonebourse)
    structured_news = ai_result["watchlist"]

    print("Calcul du régime de marché, matrice de corrélation et alertes...")
    regime = compute_market_regime(thermometer, market_data)
    corr_data = compute_correlation_matrix(market_data)
    # Les alertes ne servent qu'à l'e-mail : elles ne regardent que les valeurs qui y figurent
    email_market = {name: st for name, st in market_data.items() if name in EMAIL_WATCHLIST}
    email_radar = radar_x[:5]  # l'e-mail reste court : les plus importantes seulement
    alerts = detect_conditional_alerts(thermometer, email_market, email_radar, EMAIL_WATCHLIST)
    with_news = sum(1 for arts in news_by_company.values() if arts)
    print(f"Actus récupérées : {with_news}/{len(news_by_company)} valeurs ont au moins un article.")
    if news_by_company and with_news < len(news_by_company) * 0.3:
        alerts.insert(0, {
            "level": "high",
            "tag": "DONNÉES",
            "title": f"Actus quasi absentes : {with_news} valeur(s) sur {len(news_by_company)} ont des articles",
            "detail": "Google News n'a presque rien renvoyé : les analyses IA reposent surtout sur les chiffres. Vérifie les logs GitHub Actions.",
        })
    print(f"Régime : {regime['score']}/100 ({regime['label']}) | Alertes détectées : {len(alerts)}")

    print("Archivage et évaluation du Track Record IA...")
    if SEND_EMAILS:
        history = record_ai_signals(structured_news, market_data, iso_date)
    else:  # la liste vient de changer : les signaux déjà envoyés ce matin restent, même ceux d'une valeur retirée
        history = load_signal_history()
    series_by_ticker = {
        st["ticker"]: series_points(st.get("series_1y"))
        for st in market_data.values()
        if st and st.get("series_1y")
    }
    pending = {s["ticker"] for s in history if "ret_1m" not in s and s.get("ticker")}
    for ticker in sorted((pending | {SPX_TICKER}) - set(series_by_ticker)):
        series_by_ticker[ticker] = fetch_close_series(ticker)  # valeur retirée de la watchlist, ou S&P 500
    update_signal_outcomes(history, series_by_ticker, now.date())
    save_signal_history(history)
    track_record = evaluate_live_track_record(history, market_data, now.date())

    finds = None
    try:
        finds = opportunites.update(now, WATCHLIST, series_by_ticker.get(SPX_TICKER, []), opportunites.load())
        opportunites.save(finds)
    except Exception as e:  # cet onglet ne doit jamais bloquer le terminal ni l'e-mail
        print(f"Opportunités indisponibles ({type(e).__name__} : {e}).")

    robot_state = None
    try:
        robot_state = robot.update(market_data, {n: c.get("sector") for n, c in WATCHLIST.items()}, now, robot.load())
        if robot_state:
            robot.save(robot_state)
            print("Robot test (argent fictif) : " + ", ".join(f"{k} {r['argent']:.0f} €" for k, r in robot_state["robots"].items()) + f", séance du {robot_state['dernier']}.")
    except Exception as e:  # un jeu ne doit jamais bloquer le terminal ni l'e-mail
        print(f"Robot test indisponible ({type(e).__name__} : {e}).")

    print("Génération du Terminal Web Pro (sans données privées)...")
    os.makedirs("site", exist_ok=True)
    generate_pwa_assets("site")
    changes = ""
    try:
        snapshot = build_snapshot(structured_news, market_data, regime, market_overview, macro_highlights, iso_date, updated_str)
        changes = changes_html(load_previous(iso_date), snapshot)
        save_snapshot(snapshot, replace=SEND_EMAILS)
        publish_history("site")
    except Exception as e:  # un historique abîmé ne doit empêcher ni le terminal ni l'e-mail
        print(f"Historique indisponible ({type(e).__name__} : {e}).")
    terminal_html = build_terminal_html(
        structured_news,
        market_overview,
        macro_highlights,
        thermometer,
        sector_pulse,
        track_record,
        radar_x,
        regime,
        corr_data,
        market_data,
        updated_str,
        changes=changes,
        zonebourse=zonebourse,
        robot_state=robot_state,
        finds=finds,
        simulator=build_simulator_data(market_data, series_by_ticker.get(SPX_TICKER, []), fetch_close_series),
    )
    with open("site/index.html", "w", encoding="utf-8") as f:
        f.write(terminal_html)

    if not SEND_EMAILS:
        print("Terminé avec succès : terminal mis à jour, sans e-mail.")
        return

    portfolio_summary = None
    try:
        portfolio_summary = build_portfolio_summary(market_data, series_by_ticker, now.date())
    except Exception as e:
        print(f"Bloc portefeuille indisponible ({type(e).__name__}).")  # pas de détail : journaux publics
    reminders_html = ""
    try:
        reminders_html = build_reminders_block(journal_reminders(portfolio_summary, structured_news))
    except Exception as e:
        print(f"Journal d'investissement indisponible ({type(e).__name__}).")

    print("Génération et envoi de l'e-mail privé...")
    email_names = {name.strip().lower() for name in EMAIL_WATCHLIST}
    build_page = partial(
        build_morning_email_html,
        [item for item in structured_news if str(item.get("company", "")).strip().lower() in email_names],
        market_overview,
        macro_highlights,
        thermometer,
        compute_sector_pulse(email_market),
        email_market,
        date_str,
        EMAIL_WATCHLIST,
        regime=regime,
        radar_x=email_radar,
        terminal_url=TERMINAL_URL,
        results_html=build_results_block(email_market),
    )
    page = build_page(
        alerts=alerts, portfolio_raw=PORTFOLIO_RAW, portfolio_summary=portfolio_summary, reminders_html=reminders_html
    )
    send_email(morning_subject(date_str, alerts), page, SENDER_NAME)

    try:
        friends = scheduled_friends("matin")
        if friends:
            public_alerts = [a for a in alerts if a["tag"] != "DONNÉES"]  # message technique, pour Théo seulement
            friends_page = build_page(alerts=public_alerts, for_friend=True)  # sans portefeuille
            send_to_friends(friends, morning_subject(date_str, public_alerts), friends_page, SENDER_NAME)
    except Exception as e:  # ne doit empêcher ni la sauvegarde de l'historique, ni la mise en ligne du terminal
        print(f"Envoi aux amis impossible ({type(e).__name__}).")
    print("Terminé avec succès !")


if __name__ == "__main__":
    main()
