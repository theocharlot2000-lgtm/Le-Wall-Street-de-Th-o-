"""Robot test : argent fictif, cours réels. Aucun ordre n'est passé nulle part.

Chaque entreprise est rangée dans une case (monte, baisse, stagne, explose). On regarde, dans le passé connu ce soir-là,
combien de fois le cours a monté dans les 5 séances suivantes. La décision se prend avec les cours d'une clôture et
l'achat se fait à la clôture SUIVANTE : le robot ne peut pas utiliser un cours qu'il ne connaît pas encore.
"""
import html
import json
import os
from bisect import bisect_right
from datetime import date, datetime

PATH = "robot.json"
START = 1000.0
STEP = 5            # une décision toutes les 5 séances, et on mesure la hausse sur 5 séances
SLOTS = 5           # au plus 5 entreprises
FEE = 0.001         # 0,1 % par ordre
MIN_CASES = 30      # pas assez d'exemples : pas de probabilité
CASES = ("monte", "baisse", "stagne", "explose")
ROBOTS = {
    "prudent": {"nom": "Le prudent", "seuil": 0.55, "levier": 1},
    "cassecou": {"nom": "Le casse-cou", "seuil": 0.0, "levier": 5},
}
SKIP_SECTORS = ("ETF", "Indices & Macro")


def _spread(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5


def _num(value) -> bool:
    return isinstance(value, (int, float)) and value == value and value > 0


def _series(stats: dict | None) -> tuple[list[str], list[float]]:
    points = sorted({p["d"]: p["p"] for p in (stats or {}).get("series_1y") or [] if p.get("d") and _num(p.get("p"))}.items())
    return [d for d, _ in points], [p for _, p in points]


def _change(series: tuple, since: str, until: str) -> tuple[float, str]:
    """Variation entre deux dates, lue dans la même série : un fractionnement d'action ne fausse rien."""
    days, prices = series
    a, b = bisect_right(days, since) - 1, bisect_right(days, until) - 1
    if a < 0 or b <= a:
        return 0.0, since
    return prices[b] / prices[a] - 1, days[b]


def _states(prices: list[float]) -> list[tuple[int, float] | None]:
    """Case et élan de chaque séance, avec les seuls cours de cette séance et d'avant."""
    moves = [0.0] + [b / a - 1 for a, b in zip(prices, prices[1:])]
    out: list[tuple[int, float] | None] = [None] * len(prices)
    for i in range(20, len(prices)):
        calm = _spread(moves[i - 19:i + 1])
        if calm <= 0:
            continue
        push = (prices[i] / prices[i - 5] - 1) / (calm * 5 ** 0.5)
        case = 3 if _spread(moves[i - 4:i + 1]) / calm > 1.5 else 0 if push > 0.5 else 1 if push < -0.5 else 2
        out[i] = (case, push)
    return out


def _chances(universe: dict, states: dict, day: str) -> tuple[list[float | None], dict]:
    """Chances de hausse par case, et case actuelle de chaque entreprise, vues le soir de « day »."""
    up, seen, now = [0] * 4, [0] * 4, {}
    for name, (days, prices) in universe.items():
        last = bisect_right(days, day) - 1
        if last < 0 or (date.fromisoformat(day) - date.fromisoformat(days[last])).days > 6:
            continue                      # plus coté ou cours trop ancien
        for i in range(last - STEP + 1):
            if states[name][i]:
                case = states[name][i][0]
                seen[case] += 1
                up[case] += prices[i + STEP] > prices[i]
        if states[name][last]:
            now[name] = states[name][last]
    return [up[k] / seen[k] if seen[k] >= MIN_CASES else None for k in range(4)], now


def _new_robot() -> dict:
    return {"argent": START, "positions": {}, "ordres": None, "ventes": [], "gagnes": 0, "perdus": 0}


def _trade(robot: dict, rules: dict, day: str, universe: dict) -> None:
    """Exécute à la clôture de « day » la décision prise à la clôture d'avant."""
    picks = [n for n in robot["ordres"] if n in universe]
    robot["ordres"] = None
    each = robot["argent"] * rules["levier"] / SLOTS
    old, new, moved = robot["positions"], {}, 0.0
    for name in picks:
        before = old.get(name)
        moved += abs(each - (before["mise"] if before else 0))
        new[name] = {**(before or {"depuis": day, "gain": 1.0, "vu": day}), "mise": each}
    for name, pos in old.items():
        if name not in new:
            moved += pos["mise"]
            won = pos["gain"] > 1 + 1e-9
            robot["gagnes" if won else "perdus"] += 1
            robot["ventes"].append({"nom": name, "achat": pos["depuis"], "vente": day, "gain": round((pos["gain"] - 1) * 100, 2)})
    robot["ventes"] = robot["ventes"][-30:]
    robot["argent"] = max(0.0, robot["argent"] - moved * FEE)
    robot["positions"] = new


def _mark(robot: dict, day: str, universe: dict) -> None:
    for name, pos in robot["positions"].items():
        if name not in universe:
            continue                      # entreprise retirée de la liste : vendue à la prochaine décision
        change, seen = _change(universe[name], pos["vu"], day)
        robot["argent"] += pos["mise"] * change
        pos.update(mise=pos["mise"] * (1 + change), gain=pos["gain"] * (1 + change), vu=seen)
    if robot["argent"] <= 0:              # avec le levier, on peut tout perdre
        robot.update(argent=0.0, positions={}, ordres=None, ruine=day)


def load(path: str = PATH) -> dict | None:
    """None si le robot n'a jamais démarré. Un fichier abîmé lève une erreur : on ne repart pas à zéro en silence."""
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def update(market_data: dict, sectors: dict, now: datetime, state: dict | None) -> dict | None:
    spx = _series(market_data.get("S&P 500"))
    today = now.date().isoformat()
    # Une séance ne compte qu'une fois finie : dans la journée, le dernier cours bouge encore
    closed = [d for d in spx[0] if d < today or (d == today and now.hour >= 23)]
    universe = {n: s for n, st in market_data.items() if sectors.get(n) not in SKIP_SECTORS and len((s := _series(st))[0]) > 25}
    if not closed or not universe:
        return state
    if state is None:
        state = {"debut": closed[-1], "dernier": None, "sp500": START, "attente": 0, "chances": [None] * 4,
                 "robots": {k: _new_robot() for k in ROBOTS}, "courbe": []}
    states = {n: _states(s[1]) for n, s in universe.items()}
    for day in closed if state["dernier"] else closed[-1:]:
        if state["dernier"] and day <= state["dernier"]:
            continue
        if state["dernier"]:
            state["sp500"] *= 1 + _change(spx, state["dernier"], day)[0]
        decide = state["attente"] <= 0
        if decide:
            state["chances"], cases = _chances(universe, states, day)
            state["attente"] = STEP
        state["attente"] -= 1
        for key, rules in ROBOTS.items():
            robot = state["robots"][key]
            if robot.get("ruine"):
                continue
            _mark(robot, day, universe)
            if robot.get("ruine"):
                continue
            if robot["ordres"] is not None:
                _trade(robot, rules, day, universe)
            if decide:
                chance = lambda n: state["chances"][cases[n][0]] or 0
                ranked = sorted(cases, key=lambda n: (-chance(n), -cases[n][1], n))
                robot["ordres"] = [n for n in ranked if chance(n) > rules["seuil"]][:SLOTS]
        state["dernier"] = day
        state["courbe"].append({"d": day, "s": round(state["sp500"], 2), **{k: round(state["robots"][k]["argent"], 2) for k in ROBOTS}})
    return state


def save(state: dict, path: str = PATH) -> None:
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


# ---------- Page ----------

def _euros(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ") + " €"


def _pct(value: float, digits: int = 1) -> str:
    return f"{value:+.{digits}f} %".replace(".", ",")


def _day(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}"


def _tone(value: float) -> str:
    return "pos" if value > 0 else "neg" if value < 0 else ""


def _card(key: str, robot: dict) -> str:
    rules, esc = ROBOTS[key], html.escape
    gain = (robot["argent"] / START - 1) * 100
    lines = []
    if robot.get("ruine"):
        lines.append(f'<p class="rb-state">Il a tout perdu le {_day(robot["ruine"])}. Fin de partie.</p>')
    elif robot["positions"]:
        lines.append('<p class="rb-state">Il possède :</p><ul class="rb-list">' + "".join(
            f'<li><span>{esc(n)}</span><b class="{_tone(p["gain"] - 1)}">{_pct((p["gain"] - 1) * 100)}</b></li>' for n, p in robot["positions"].items()) + "</ul>")
    else:
        lines.append('<p class="rb-state">Il ne possède rien : il garde son argent.</p>')
    if robot["ordres"] is not None and not robot.get("ruine"):
        now, new = set(robot["positions"]), set(robot["ordres"])
        buy, sell = [n for n in robot["ordres"] if n not in now], sorted(now - new)
        if buy or sell:
            todo = ([f"acheter {', '.join(map(esc, buy))}"] if buy else []) + ([f"vendre {', '.join(map(esc, sell))}"] if sell else [])
            lines.append(f'<p class="rb-state"><b>À la prochaine clôture :</b> {" ; ".join(todo)}.</p>')
        elif not now:
            lines.append('<p class="rb-state"><b>Sa décision :</b> attendre, aucune chance au-dessus de 55 %.</p>')
    total = robot["gagnes"] + robot["perdus"]
    lines.append(f'<p class="rb-small">{total} vente{"s" if total > 1 else ""}' + (f', dont {robot["gagnes"]} gagnante{"s" if robot["gagnes"] > 1 else ""}' if total else "") + "</p>")
    for s in reversed(robot["ventes"][-4:]):
        lines.append(f'<p class="rb-small">{_day(s["vente"])} · {esc(s["nom"])} <b class="{_tone(s["gain"])}">{_pct(s["gain"])}</b></p>')
    how = ("Jusqu'à 5 entreprises, seulement si la chance de hausse dépasse 55 %." if key == "prudent"
           else "Toujours 5 entreprises, avec 5 fois plus d'argent qu'il n'en a (levier x5). Il peut tout perdre.")
    return (f'<div class="rb-card rb-{key}"><h3>{rules["nom"]}</h3><p class="rb-how">{how}</p>'
            f'<p class="rb-big">{_euros(robot["argent"])} <span class="{_tone(round(gain, 1))}">{_pct(gain)}</span></p>{"".join(lines)}</div>')


def page_html(state: dict | None) -> str:
    if not state:
        return '<p class="tool-note">Le robot n\'a pas pu démarrer. Il réessaiera à la prochaine mise à jour.</p>'
    sp_gain = (state["sp500"] / START - 1) * 100
    chances = "".join(
        f'<li><span>{name.capitalize()}</span><span class="rb-bar"><i style="width:{(c or 0) * 100:.0f}%"></i></span><b>{f"{c * 100:.0f} %" if c else "—"}</b></li>'
        for name, c in zip(CASES, state["chances"]))
    chart = ('<div class="sim-chart rb-chart"><canvas id="rb-canvas" aria-label="Évolution des 1 000 euros fictifs"></canvas></div>' if len(state["courbe"]) > 1
             else '<p class="rb-wait">La partie vient de commencer. La courbe apparaîtra après la prochaine séance de bourse.</p>')
    return f'''<p class="tool-note">Deux robots jouent avec <b>1 000 € fictifs</b> chacun, sur les vrais cours de tes entreprises. Départ le {_day(state["debut"])}/{state["debut"][:4]}, dernière séance comptée : {_day(state["dernier"])}.</p>
<div class="rb-grid">{"".join(_card(k, state["robots"][k]) for k in ROBOTS)}
<div class="rb-card rb-sp"><h3>S&amp;P 500</h3><p class="rb-how">Le point de comparaison : acheter l'indice et ne plus y toucher.</p><p class="rb-big">{_euros(state["sp500"])} <span class="{_tone(round(sp_gain, 1))}">{_pct(sp_gain)}</span></p>
<p class="rb-state">Chances de hausse mesurées sur 5 séances :</p><ul class="rb-chances">{chances}</ul></div></div>
{chart}
<p class="tool-note">Une décision toutes les 5 séances, achetée à la clôture suivante, avec 0,1 % de frais par ordre. Les écarts entre monnaies et le coût du levier ne sont pas comptés. C'est un jeu pour apprendre, pas un conseil d'investissement.</p>'''
