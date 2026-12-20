import os

from watchlist_resolver import resolve_and_save_watchlist
from ai_engine import evaluate_live_track_record, record_ai_signals, summarize_all
from analytics import (
    compute_correlation_matrix,
    compute_market_regime,
    detect_conditional_alerts,
)
from cache_manager import (
    load_cache,
    merge_market_data,
    merge_radar_x,
    merge_thermometer,
    save_cache,
)
from config import (
    BREVO_API_KEY,
    GMAIL_USER,
    PORTFOLIO_RAW,
    TERMINAL_URL,
    WATCHLIST,
    get_paris_now,
)
from email_builder import build_morning_email_html, send_brevo_email
from fetchers import (
    compute_sector_pulse,
    enrich_relative_strength,
    fetch_macro_news,
    fetch_macro_thermometer,
    fetch_radar_x_news,
    fetch_recent_news,
    fetch_stock_data,
)
from pwa_assets import generate_pwa_assets
from terminal_builder import build_terminal_html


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

    enrich_relative_strength(market_data)
    sector_pulse = compute_sector_pulse(market_data)

    print("Synthèse quantitative, fondamentale, macro, géopolitique et scientifique par l'IA...")
    ai_result = summarize_all(news_by_company, market_data, macro_news, thermometer, radar_news)
    market_overview = ai_result["market_overview"]
    macro_highlights = ai_result["macro_highlights"]
    radar_x = merge_radar_x(ai_result["radar_x"], prev_cache)
    save_cache(thermometer, market_data, radar_x, updated_str)
    structured_news = ai_result["watchlist"]

    print("Calcul du régime de marché, matrice de corrélation et alertes...")
    regime = compute_market_regime(thermometer, market_data)
    corr_data = compute_correlation_matrix(market_data)
    alerts = detect_conditional_alerts(thermometer, market_data, radar_x, WATCHLIST)
    print(f"Régime : {regime['score']}/100 ({regime['label']}) | Alertes détectées : {len(alerts)}")

    print("Archivage et évaluation du Track Record IA...")
    history = record_ai_signals(structured_news, market_data, iso_date)
    track_record = evaluate_live_track_record(history, market_data, now.date())

    print("Génération du Terminal Web Pro (sans données privées)...")
    os.makedirs("site", exist_ok=True)
    generate_pwa_assets("site")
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
    )
    with open("site/index.html", "w", encoding="utf-8") as f:
        f.write(terminal_html)

    print("Génération et envoi de l'e-mail privé...")
    newsletter_html = build_morning_email_html(
        structured_news,
        market_overview,
        macro_highlights,
        thermometer,
        sector_pulse,
        market_data,
        date_str,
        WATCHLIST,
        regime=regime,
        radar_x=radar_x,
        alerts=alerts,
        terminal_url=TERMINAL_URL,
        portfolio_raw=PORTFOLIO_RAW,
    )
    send_brevo_email(newsletter_html, date_str, GMAIL_USER, BREVO_API_KEY, alerts=alerts)
    print("Terminé avec succès !")


if __name__ == "__main__":
    main()
