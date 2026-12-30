import html
import math
import re


def _parse_num(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = str(raw).replace(" ", "").replace("\u202f", "").replace(",", ".")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
    return float(m.group(0)) if m else None


def _clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def compute_market_regime(thermometer: list[dict], market_data: dict) -> dict:
    thermo_map = {m.get("label", ""): m for m in thermometer if isinstance(m, dict)}
    vix_item = thermo_map.get("VIX")
    us10y_item = thermo_map.get("US 10Y")

    vix_val = _parse_num(vix_item.get("value_str")) if vix_item else None
    vix_pct = vix_item.get("pct") if vix_item else None
    us10y_val = _parse_num(us10y_item.get("value_str")) if us10y_item else None
    us10y_pct = us10y_item.get("pct") if us10y_item else None

    valid_stocks = [st for st in market_data.values() if isinstance(st, dict) and st.get("last_price")]

    mm50_vals = [st["vs_mm50"] for st in valid_stocks if st.get("vs_mm50") is not None]
    above_mm50 = sum(1 for v in mm50_vals if v >= 0)
    breadth_pct = round((above_mm50 / len(mm50_vals)) * 100, 1) if mm50_vals else None

    rsi_vals = [st["rsi14"] for st in valid_stocks if st.get("rsi14") is not None]
    avg_rsi = round(sum(rsi_vals) / len(rsi_vals), 1) if rsi_vals else None

    spx = market_data.get("S&P 500")
    if isinstance(spx, dict) and spx.get("month_pct") is not None:
        mom_1m = float(spx["month_pct"])
    else:
        m_vals = [st["month_pct"] for st in valid_stocks if st.get("month_pct") is not None]
        mom_1m = (sum(m_vals) / len(m_vals)) if m_vals else 0.0

    weighted_parts = []
    if vix_val is not None:
        vix_score = _clamp(100.0 - (vix_val - 12.0) * (100.0 / 23.0))
        weighted_parts.append((vix_score, 0.30))
    if breadth_pct is not None:
        weighted_parts.append((breadth_pct, 0.30))
    if avg_rsi is not None:
        rsi_score = _clamp((avg_rsi - 30.0) * 2.5)
        weighted_parts.append((rsi_score, 0.25))
    mom_score = _clamp(50.0 + mom_1m * 5.0)
    weighted_parts.append((mom_score, 0.15))

    total_w = sum(w for _, w in weighted_parts) or 1.0
    score = sum(s * w for s, w in weighted_parts) / total_w

    if us10y_pct is not None and us10y_pct >= 2.5:
        score = _clamp(score - 6.0)
    elif us10y_pct is not None and us10y_pct <= -2.5:
        score = _clamp(score + 4.0)

    score_int = int(round(score))
    if score_int < 25:
        label, mode, color = "Peur Extrême", "RISK-OFF", "#f87171"
    elif score_int < 45:
        label, mode, color = "Prudence / Tension", "DÉFENSIF", "#fb923c"
    elif score_int < 60:
        label, mode, color = "Neutre / Sélectif", "ÉQUILIBRÉ", "#facc15"
    elif score_int < 75:
        label, mode, color = "Optimisme", "RISK-ON", "#4ade80"
    else:
        label, mode, color = "Euphorie / Surchauffe", "SURCHAUFFE", "#38bdf8"

    return {
        "score": score_int,
        "label": label,
        "mode": mode,
        "color": color,
        "vix": vix_val,
        "vix_pct": vix_pct,
        "us10y": us10y_val,
        "us10y_pct": us10y_pct,
        "breadth_pct": breadth_pct,
        "above_mm50": above_mm50,
        "total_mm50": len(mm50_vals),
        "avg_rsi": avg_rsi,
    }


def compute_correlation_matrix(
    market_data: dict,
    window: int = 60,
    max_assets: int = 20,
) -> dict:
    returns_by_name: dict[str, dict[str, float]] = {}
    names: list[str] = []

    for name, st in market_data.items():
        if not isinstance(st, dict):
            continue
        pts = st.get("series_1y") or []
        if len(pts) < 25:
            continue
        recent = pts[-(window + 1):]
        rets = {}
        for i in range(1, len(recent)):
            p0 = recent[i - 1].get("p")
            p1 = recent[i].get("p")
            d1 = recent[i].get("d")
            if p0 and p1 and p0 > 0 and d1:
                rets[d1] = (p1 - p0) / p0
        if len(rets) >= 20:
            returns_by_name[name] = rets
            names.append(name)
            if len(names) >= max_assets:
                break

    def pearson(r1: dict[str, float], r2: dict[str, float]) -> float | None:
        common = [d for d in r1 if d in r2]
        n = len(common)
        if n < 15:
            return None
        xs = [r1[d] for d in common]
        ys = [r2[d] for d in common]
        mx = sum(xs) / n
        my = sum(ys) / n
        cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        denom = math.sqrt(vx * vy)
        if denom <= 1e-12:
            return None
        return round(max(-1.0, min(1.0, cov / denom)), 2)

    matrix: list[list[float | None]] = []
    pairs: list[tuple[str, str, float]] = []

    for i, a in enumerate(names):
        row = []
        for j, b in enumerate(names):
            if i == j:
                val = 1.0
            elif j < i:
                val = matrix[j][i]
            else:
                val = pearson(returns_by_name[a], returns_by_name[b])
                if val is not None:
                    pairs.append((a, b, val))
            row.append(val)
        matrix.append(row)

    pairs_desc = sorted(pairs, key=lambda x: x[2], reverse=True)
    pairs_asc = sorted(pairs, key=lambda x: x[2])

    return {
        "window": window,
        "names": names,
        "matrix": matrix,
        "top_pos": pairs_desc[:3],
        "top_low": pairs_asc[:3],
    }


def detect_conditional_alerts(
    thermometer: list[dict],
    market_data: dict,
    radar_x: list[dict],
    watchlist: dict,
) -> list[dict]:
    alerts: list[dict] = []

    # 1. Stress VIX
    for m in thermometer:
        if m.get("label") == "VIX":
            vix_v = _parse_num(m.get("value_str"))
            vix_p = m.get("pct") or 0
            if vix_v is not None and vix_v >= 25:
                alerts.append({
                    "level": "high",
                    "tag": "VIX ÉLEVÉ",
                    "title": f"Volatilité en tension : VIX à {m.get('value_str')} ({vix_p:+.1f}%)",
                    "detail": "Régime nerveux : prudence sur les entrées agressives et taille de position.",
                })
            elif vix_p >= 12:
                alerts.append({
                    "level": "high",
                    "tag": "PIC VIX",
                    "title": f"Sursaut brutal du VIX ({vix_p:+.1f}% en 24h, niveau {m.get('value_str')})",
                    "detail": "Aversion au risque soudaine sur les marchés actions.",
                })

    # 2. Déclarations Radar X à impact fort
    for r in radar_x or []:
        if str(r.get("impact_level", "")).strip().lower() == "fort":
            person = r.get("person", "Influenceur")
            headline = r.get("headline", "")
            alerts.append({
                "level": "high",
                "tag": f"𝕏 {person}",
                "title": headline,
                "detail": r.get("market_impact", ""),
            })

    # 3. Signaux techniques, seuils perso et résultats imminents
    for name, st in market_data.items():
        if not isinstance(st, dict) or not st.get("last_price"):
            continue
        cfg = watchlist.get(name, {})
        price = st["last_price"]
        cur = st.get("currency", "")

        buy_b = cfg.get("buy_below")
        sell_a = cfg.get("sell_above")
        if buy_b is not None and price <= float(buy_b):
            alerts.append({
                "level": "opp",
                "tag": "SEUIL ACHAT",
                "title": f"{name} sous le seuil d'achat ({price}{cur} ≤ {buy_b})",
                "detail": f"Variation 24h : {st.get('day_pct', 0):+.2f}% | RSI14 : {st.get('rsi14', '—')}",
            })
        if sell_a is not None and price >= float(sell_a):
            alerts.append({
                "level": "warn",
                "tag": "SEUIL VENTE",
                "title": f"{name} au-dessus de l'objectif de vente ({price}{cur} ≥ {sell_a})",
                "detail": f"Variation 24h : {st.get('day_pct', 0):+.2f}% | RSI14 : {st.get('rsi14', '—')}",
            })

        rsi = st.get("rsi14")
        if rsi is not None and rsi <= 30:
            alerts.append({
                "level": "opp",
                "tag": "SURVENTE RSI",
                "title": f"{name} en survente extrême (RSI14 = {rsi})",
                "detail": f"Cours {price}{cur} ({st.get('month_pct', 0):+.1f}% sur 1M) — zone de rebond potentiel à surveiller.",
            })
        elif rsi is not None and rsi >= 75:
            alerts.append({
                "level": "warn",
                "tag": "SURACHAT RSI",
                "title": f"{name} en zone de surchauffe (RSI14 = {rsi})",
                "detail": f"Cours {price}{cur} ({st.get('month_pct', 0):+.1f}% sur 1M) — risque de prise de bénéfices.",
            })

        ma_sig = st.get("ma_signal")
        if ma_sig == "Golden Cross":
            alerts.append({
                "level": "opp",
                "tag": "GOLDEN CROSS",
                "title": f"{name} : croisement haussier MM50 > MM200",
                "detail": "Signal technique de retournement ou de confirmation de tendance haussière.",
            })
        elif ma_sig == "Death Cross":
            alerts.append({
                "level": "high",
                "tag": "DEATH CROSS",
                "title": f"{name} : croisement baissier MM50 < MM200",
                "detail": "Signal de dégradation technique moyen/long terme.",
            })

        if st.get("earnings_soon"):
            alerts.append({
                "level": "info",
                "tag": "RÉSULTATS",
                "title": f"{name} publie ses résultats le {st['earnings_soon']}",
                "detail": "Risque de volatilité et de gap d'ouverture imminent.",
            })

    order = {"high": 0, "opp": 1, "warn": 2, "info": 3}
    alerts.sort(key=lambda a: order.get(a["level"], 9))
    return alerts[:10]


# Zones de la jauge : mêmes limites que compute_market_regime (25, 45, 60, 75)
REGIME_ZONES = [(0, "Peur"), (25, "Prudence"), (45, "Neutre"), (60, "Optimisme"), (75, "Euphorie")]
REGIME_NOTES = {
    "RISK-OFF": "Les investisseurs ont peur et vendent.",
    "DÉFENSIF": "Les investisseurs jouent la prudence.",
    "ÉQUILIBRÉ": "Pas de direction claire pour le moment.",
    "RISK-ON": "Les investisseurs prennent plus de risques.",
    "SURCHAUFFE": "Tout monte vite : attention au retournement.",
}


def build_regime_banner_html(regime: dict) -> str:
    if not regime:
        return ""
    score = regime["score"]
    color = regime["color"]
    vix_txt = f"{regime['vix']:.2f}" if regime["vix"] is not None else "—"
    us10_txt = f"{regime['us10y']:.2f}%" if regime["us10y"] is not None else "—"
    breadth_txt = (
        f"{regime['breadth_pct']:.0f}% ({regime['above_mm50']}/{regime['total_mm50']})"
        if regime["breadth_pct"] is not None else "—"
    )
    rsi_txt = f"{regime['avg_rsi']:.1f}" if regime["avg_rsi"] is not None else "—"
    current = max(start for start, _ in REGIME_ZONES if start <= score)
    zones = "".join(f'<span{" class=on" if start == current else ""}>{name}</span>' for start, name in REGIME_ZONES)
    note = REGIME_NOTES.get(regime["mode"], "")

    return f"""
    <section class="regime-box">
      <div class="regime-left">
        <div class="regime-head">
          <span class="regime-kicker"><svg class="ico" aria-hidden="true"><use href="#ico-regime" /></svg>Régime de Marché</span>
          <span class="regime-mode" style="color: {color}; border-color: {color};">{html.escape(regime['mode'])}</span>
        </div>
        <div class="regime-score-row">
          <span class="regime-score" style="color: {color};">{score}<small>/100</small></span>
          <span class="regime-label">{html.escape(regime['label'])}</span>
        </div>
        <p class="regime-note">{note}</p>
      </div>
      <div class="regime-mid">
        <div class="regime-track">
          <div class="regime-pin" style="left: {score}%;"></div>
        </div>
        <div class="regime-scale" style="--now: {color};">{zones}</div>
      </div>
      <div class="regime-stats">
        <div class="r-stat"><span>VIX</span><b>{vix_txt}</b></div>
        <div class="r-stat"><span>US 10Y</span><b>{us10_txt}</b></div>
        <div class="r-stat"><span>&gt; MM50</span><b>{breadth_txt}</b></div>
        <div class="r-stat"><span>RSI moy.</span><b>{rsi_txt}</b></div>
      </div>
    </section>
    """


def _corr_cell_style(val: float | None, is_diag: bool) -> str:
    if is_diag:
        return "background: #132238; color: #94a3b8; font-weight: 700;"
    if val is None:
        return "background: #07111f; color: #475569;"
    if val >= 0.75:
        return "background: #7f1d1d; color: #fecaca; font-weight: 800;"
    if val >= 0.45:
        return "background: #422006; color: #fde047; font-weight: 700;"
    if val <= -0.15:
        return "background: #083344; color: #67e8f9; font-weight: 700;"
    return "background: #0c1626; color: #cbd5e1;"


def build_correlation_pane_html(corr_data: dict) -> str:
    names = corr_data.get("names") or []
    matrix = corr_data.get("matrix") or []
    window = corr_data.get("window", 60)

    if len(names) < 2:
        return """
        <div class="panel">
          <div class="panel-bar"><span><svg class="ico" aria-hidden="true"><use href="#ico-corr" /></svg>Matrice de corrélation</span><span class="sym">Données insuffisantes</span></div>
          <p class="ras-text" style="padding: 16px;">Pas assez d'historique disponible pour calculer les corrélations.</p>
        </div>
        """

    short_names = [n[:10] + ("…" if len(n) > 10 else "") for n in names]
    head_cells = "".join(f'<th title="{html.escape(full, quote=True)}">{html.escape(sh)}</th>' for full, sh in zip(names, short_names))

    body_rows = ""
    for i, name in enumerate(names):
        cells = ""
        for j, val in enumerate(matrix[i]):
            style = _corr_cell_style(val, i == j)
            txt = "1.00" if i == j else (f"{val:+.2f}" if val is not None else "—")
            tip = f"{name} vs {names[j]} : {txt}"
            cells += f'<td class="mono corr-cell" style="{style}" title="{html.escape(tip, quote=True)}">{txt}</td>'
        body_rows += f'<tr><td class="corr-row-lbl" title="{html.escape(name, quote=True)}">{html.escape(name)}</td>{cells}</tr>'

    pos_pills = "".join(
        f'<span class="corr-pill corr-hot">{html.escape(a)} ↔ {html.escape(b)} <b>{v:+.2f}</b></span>'
        for a, b, v in corr_data.get("top_pos", [])
    )
    low_pills = "".join(
        f'<span class="corr-pill corr-cool">{html.escape(a)} ↔ {html.escape(b)} <b>{v:+.2f}</b></span>'
        for a, b, v in corr_data.get("top_low", [])
    )

    return f"""
    <div class="panel">
      <div class="panel-bar">
        <span><svg class="ico" aria-hidden="true"><use href="#ico-corr" /></svg>Matrice de corrélation ({len(names)} actifs • {window} séances)</span>
        <span class="sym">Pearson sur rendements journaliers</span>
      </div>
      <div class="corr-body">
        <div class="corr-summary">
          <div>
            <span class="corr-sub-lbl">🔴 Plus corrélés (risque de doublon)</span>
            <div class="corr-pills">{pos_pills or '<span class="muted">—</span>'}</div>
          </div>
          <div>
            <span class="corr-sub-lbl">🧊 Plus décorrélés (diversification)</span>
            <div class="corr-pills">{low_pills or '<span class="muted">—</span>'}</div>
          </div>
        </div>
        <div class="corr-legend">
          <span><i style="background:#7f1d1d;"></i> ≥ +0.75 (très corrélés)</span>
          <span><i style="background:#422006;"></i> +0.45 à +0.74 (modéré)</span>
          <span><i style="background:#0c1626;"></i> -0.14 à +0.44 (neutre)</span>
          <span><i style="background:#083344;"></i> ≤ -0.15 (décorrélés / couverture)</span>
        </div>
        <div class="table-scroll">
          <table class="pro-table corr-table">
            <thead>
              <tr><th>Actif</th>{head_cells}</tr>
            </thead>
            <tbody>{body_rows}</tbody>
          </table>
        </div>
      </div>
    </div>
    """
