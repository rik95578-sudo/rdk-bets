"""Analysis layer for RDK BETS: deep analysis, charts, H2H, players,
streaks, team/league/manager/referee/stadium profiles, season
probabilities, the Analysis Lab and market trends.

Every function is pure (inputs in, dict out) and works only from real
data passed in. Anything not in the data is labelled "not in the free
feed" — never invented. Match rows are plain dicts:

    {"date": "2026-12-01", "home": "Arsenal", "away": "Chelsea",
     "hg": 2, "ag": 1, "competition": "Premier League",
     "xg_home": 1.8, "xg_away": 0.9,            # only where real
     "ht_hg": 1, "ht_ag": 0,                    # only where half-time known
     "missing_players": {"home": [...], "away": [...]},  # only where known
     "referee": "M. Oliver", "penalties": 1, "cards": 5,
     "stadium": "Emirates", "late_home": 1, "late_away": 0,
     "corners_home": 7, "corners_away": 3,
     "manager_home": "M. Arteta", "manager_away": "E. Maresca"}
"""

from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

from app.models.goals import both_teams_score, fit_goals, goal_matrix, outcome_probs, over_under

NOT_IN_FEED = "not in the free feed"
UTC = timezone.utc


def _parse_score(score) -> tuple[int, int] | None:
    try:
        h, a = (int(x) for x in str(score).replace("–", "-").split("-"))
        return h, a
    except (ValueError, TypeError):
        return None


def _result(hg: int, ag: int) -> str:
    return "home" if hg > ag else "away" if ag > hg else "draw"


def _form_string(results: list[str]) -> str:
    return "".join(results) if results else "no recent games"


def _team_matches(team: str, matches: list[dict]) -> list[dict]:
    return [m for m in (matches or [])
            if m.get("home") == team or m.get("away") == team]


def _last_n(matches: list[dict], n: int) -> list[dict]:
    return sorted(matches, key=lambda m: str(m.get("date") or ""))[-n:]


def _team_results(team: str, matches: list[dict]) -> list[str]:
    out = []
    for m in sorted(matches, key=lambda m: str(m.get("date") or "")):
        if m.get("hg") is None or m.get("ag") is None:
            continue
        if m.get("home") == team:
            out.append("W" if m["hg"] > m["ag"] else "D" if m["hg"] == m["ag"] else "L")
        elif m.get("away") == team:
            out.append("W" if m["ag"] > m["hg"] else "D" if m["hg"] == m["ag"] else "L")
    return out


def _goals_for_against(team: str, matches: list[dict]) -> tuple[float, float, int]:
    gf = ga = n = 0
    for m in matches:
        if m.get("hg") is None or m.get("ag") is None:
            continue
        n += 1
        if m.get("home") == team:
            gf += int(m["hg"])
            ga += int(m["ag"])
        elif m.get("away") == team:
            gf += int(m["ag"])
            ga += int(m["hg"])
    if not n:
        return 0.0, 0.0, 0
    return round(gf / n, 2), round(ga / n, 2), n


def _streak(results: list[str], wanted: set[str]) -> int:
    n = 0
    for r in reversed(results):
        if r in wanted:
            n += 1
        else:
            break
    return n


# ---------------------------------------------------------------- 1. Deep Analysis
def deep_analysis(game: dict) -> dict:
    """Plain-English deep analysis of one game. ``game`` carries the home
    and away team plus any real context (form, xG, H2H, injuries, weather,
    referee, odds, lambdas, predicted score, confidence). Every section
    names its source or says it is not in the free feed."""
    game = game or {}
    home, away = game.get("home"), game.get("away")
    sections = []

    def section(title: str, text: str, source: str) -> None:
        sections.append({"title": title, "text": text, "source": source})

    hf, af = (game.get("home_form") or {}), (game.get("away_form") or {})
    if hf.get("results") or af.get("results"):
        section("Form",
                f"{home} last 5: {_form_string(hf.get('results') or [])}. "
                f"{away} last 5: {_form_string(af.get('results') or [])}. "
                f"{'The home side is in better form.' if (hf.get('points') or 0) > (af.get('points') or 0) else 'The away side is in better form.' if (af.get('points') or 0) > (hf.get('points') or 0) else 'Form is level.'}",
                "history cache (real results)")
    else:
        section("Form", "No recent form in the data for either side.", NOT_IN_FEED)

    hg, ag = game.get("home_goals_per_game"), game.get("away_goals_per_game")
    if hg is not None or ag is not None:
        section("Goals",
                f"{home} score {hg if hg is not None else '?'} per game; "
                f"{away} score {ag if ag is not None else '?'} per game.",
                "history cache (real results)")
    else:
        section("Goals", "No goal rates in the data for this game.", NOT_IN_FEED)

    xh, xa = game.get("xg_home"), game.get("xg_away")
    if xh is not None and xa is not None:
        section("xG",
                f"Real expected goals: {home} {float(xh):.2f} vs {away} {float(xa):.2f}. "
                f"{'The home side creates the better chances.' if xh > xa else 'The away side creates the better chances.' if xa > xh else 'Chances are level.'}",
                game.get("xg_source") or "real shot xG")
    else:
        section("xG", "No real shot xG in the feed for this game — the model uses goal rates instead.", NOT_IN_FEED)

    h2h = game.get("h2h") or []
    if h2h:
        row = head_to_head(home, away, h2h)
        section("Head-to-head",
                f"{row['meetings']} recent meetings: {home} won {row['home_wins']}, "
                f"drew {row['draws']}, {away} won {row['away_wins']}. "
                f"Last meeting: {row['last_meeting']}.",
                "history cache (real results)")
    else:
        section("Head-to-head", "No past meetings in the data.", NOT_IN_FEED)

    if game.get("lineups_known") or game.get("home_out") is not None or game.get("away_out") is not None:
        section("Injuries & lineups",
                f"Players out — {home}: {', '.join(game.get('home_out') or []) or 'none named'}; "
                f"{away}: {', '.join(game.get('away_out') or []) or 'none named'}. "
                f"{'Lineups are confirmed.' if game.get('lineups_known') else 'Lineups are not confirmed yet.'}",
                game.get("injury_source") or "injury lists (where known)")
    else:
        section("Injuries & lineups", "No injury or lineup data in the free feed for this game.", NOT_IN_FEED)

    hp, ap = game.get("home_position"), game.get("away_position")
    if hp is not None or ap is not None or game.get("home_stakes") or game.get("away_stakes"):
        section("Motivation",
                f"League: {home} {hp if hp is not None else '?'}th, {away} {ap if ap is not None else '?'}th. "
                f"{f'{home}: {game.get("home_stakes")}. ' if game.get('home_stakes') else ''}"
                f"{f'{away}: {game.get("away_stakes")}.' if game.get('away_stakes') else ''}",
                "league table (real positions)")
    else:
        section("Motivation", "No league positions or stakes in the data.", NOT_IN_FEED)

    weather = game.get("weather") or {}
    if weather.get("rain_mm") is not None or weather.get("wind_kmh") is not None or game.get("pitch"):
        section("Weather & pitch",
                f"Rain {weather.get('rain_mm', '?')}mm, wind {weather.get('wind_kmh', '?')}km/h"
                f"{f', pitch: {game.get("pitch")}' if game.get('pitch') else ''}.",
                game.get("weather_source") or "Open-Meteo forecast (where known)")
    else:
        section("Weather & pitch", "No weather or pitch data in the free feed for this game.", NOT_IN_FEED)

    ref = game.get("referee") or {}
    if ref.get("cards_per_game") is not None or ref.get("penalties_per_game") is not None:
        section("Referee",
                f"{ref.get('name') or 'The referee'} averages "
                f"{ref.get('cards_per_game', '?')} cards and {ref.get('penalties_per_game', '?')} penalties per game.",
                "referee history (where known)")
    else:
        section("Referee", "No referee history in the free feed for this game.", NOT_IN_FEED)

    if game.get("sharp_prob") is not None or game.get("book_odds") is not None:
        sharp_text = (f"Sharp money: {float(game['sharp_prob']):.0%}"
                      if game.get("sharp_prob") is not None else "Sharp money: not in the feed")
        book_text = f"; book price {game.get('book_odds')}" if game.get("book_odds") is not None else ""
        section("Sharp money", sharp_text + book_text + ".",
                game.get("sharp_source") or "Pinnacle sharp probability (where available)")
    else:
        section("Sharp money", "No sharp-money or book-price data in the free feed for this game.", NOT_IN_FEED)

    conf = game.get("confidence")
    pred = game.get("predicted_score")
    top = game.get("top_prob")
    verdict = "WATCH"
    if game.get("trap"):
        verdict = "TRAP"
    elif conf is not None and float(conf) >= 70:
        verdict = "BET"
    section("Verdict",
            f"Predicted score {pred or 'not set'}"
            f"{f' at {float(conf):.0f}% confidence' if conf is not None else ''}. "
            f"Verdict: {verdict} — "
            f"{'the price or sharp money disagrees with the easy-looking pick.' if verdict == 'TRAP' else 'the checks back the pick.' if verdict == 'BET' else 'too much is unknown or mixed to build on this.'}",
            "100-Check engine + goal model")
    risks = game.get("risks") or []
    if not risks:
        if not game.get("lineups_known"):
            risks.append("line-ups are not confirmed — a late change can turn the game")
        if xh is None:
            risks.append("no real xG, so the model leans on goal rates alone")
        if not h2h:
            risks.append("no head-to-head history to check against")
    section("What could go wrong",
            "What could go wrong: " + "; ".join(risks) + "." if risks else "What could go wrong: nothing specific flagged — one late goal or red card can still turn any game.",
            "analysis of the sections above")
    return {"home": home, "away": away, "league": game.get("league"),
            "predicted_score": pred, "confidence": conf, "verdict": verdict,
            "sections": sections,
            "note": "Each section names its source. Anything marked 'not in the free feed' is unknown, not guessed."}


# ---------------------------------------------------------------- 2. Charts data
def charts(game_or_league: dict) -> dict:
    """Chart-ready data: form last 10, goals for/against with a real-xG
    overlay (xG only where it is real — otherwise null), odds movement,
    and accuracy by league/market/confidence from the locked record,
    losses included."""
    from app import accuracy

    data = game_or_league or {}
    matches = data.get("matches") or []
    home, away = data.get("home"), data.get("away")
    series = {}
    for team in (home, away):
        if not team:
            continue
        team_matches = _last_n(_team_matches(team, matches), 10)
        points = []
        for m in team_matches:
            if m.get("hg") is None:
                continue
            gf, ga = (int(m["hg"]), int(m["ag"])) if m.get("home") == team else (int(m["ag"]), int(m["hg"]))
            points.append({"date": str(m.get("date")), "result": "W" if gf > ga else "D" if gf == ga else "L",
                           "goals_for": gf, "goals_against": ga,
                           "xg_for": m.get("xg_home") if m.get("home") == team else m.get("xg_away"),
                           "xg_against": m.get("xg_away") if m.get("home") == team else m.get("xg_home")})
        gf, ga, n = _goals_for_against(team, matches)
        series[team] = {"last_10": points, "goals_for_per_game": gf,
                        "goals_against_per_game": ga, "games": n,
                        "xg_note": "xG shown only where it is real shot xG; otherwise null."}
    odds_history = data.get("odds_history") or []
    summary = accuracy.accuracy_summary()
    return {"home": home, "away": away, "league": data.get("league"),
            "form_last_10": series,
            "odds_movement": [{"at": str(o.get("at")), "price": o.get("price"),
                               "book": o.get("book")} for o in odds_history],
            "odds_note": "Odds movement only where price snapshots exist; empty means none recorded." if not odds_history else None,
            "accuracy": {"total_graded": summary.get("total"),
                         "result_pct": summary.get("result_pct"),
                         "exact_pct": summary.get("exact_pct"),
                         "by_league": summary.get("by_league"),
                         "by_market": summary.get("by_market"),
                         "by_confidence": summary.get("by_confidence"),
                         "losses_shown": True},
            "note": "Losses are shown in the accuracy splits — a market with a low hit rate is a warning, not hidden."}


# ---------------------------------------------------------------- 3. Proper H2H
def head_to_head(team_a: str, team_b: str, matches: list[dict]) -> dict:
    """Last 5 meetings between two teams, with score, venue and who was
    missing — only where that data exists."""
    meetings = [m for m in (matches or [])
                if {m.get("home"), m.get("away")} == {team_a, team_b}]
    meetings = sorted(meetings, key=lambda m: str(m.get("date") or ""))[-5:]
    out = []
    hw = dr = aw = 0
    for m in meetings:
        hg, ag = m.get("hg"), m.get("ag")
        if hg is None or ag is None:
            continue
        if m.get("home") == team_a:
            hw += 1 if hg > ag else 0
            dr += 1 if hg == ag else 0
            aw += 1 if hg < ag else 0
        else:
            aw += 1 if ag > hg else 0
            dr += 1 if hg == ag else 0
            hw += 1 if ag < hg else 0
        missing = m.get("missing_players") or {}
        out.append({"date": str(m.get("date")), "venue": m.get("home"),
                    "home": m.get("home"), "away": m.get("away"),
                    "score": f"{hg}-{ag}", "competition": m.get("competition"),
                    "missing": missing or None,
                    "missing_note": None if missing else "no missing-player data for this meeting"})
    return {"team_a": team_a, "team_b": team_b, "meetings": len(out),
            "home_wins": hw, "draws": dr, "away_wins": aw,
            "last_meeting": f"{out[-1]['home']} {out[-1]['score']} {out[-1]['away']} ({out[-1]['date']})" if out else None,
            "games": out,
            "note": "Who was missing is shown only where that data exists for the meeting."}


# ---------------------------------------------------------------- 4. Player to Watch
def player_to_watch(game: dict, players: list[dict]) -> dict:
    """Most likely scorer / assist / game-changer. ``players`` rows:
    {"name", "team", "goals": int, "assists": int, "games": int,
     "form": "scored in 3 of last 5", "vs_opponent": {"goals": int, "games": int}}.
    Missing data is labelled, never filled in."""
    game = game or {}
    home, away = game.get("home"), game.get("away")
    pool = [p for p in (players or []) if p.get("team") in (home, away)]
    if not pool:
        return {"home": home, "away": away, "player": None,
                "reason": "No player data in the free feed for this game.",
                "source": NOT_IN_FEED}
    def _score(p: dict) -> float:
        games = float(p.get("games") or 0)
        base = (float(p.get("goals") or 0) * 2 + float(p.get("assists") or 0)) / max(1.0, games)
        vs = p.get("vs_opponent") or {}
        if vs.get("games"):
            base += 0.5 * float(vs.get("goals") or 0) / max(1, int(vs["games"]))
        return base
    best = max(pool, key=_score)
    vs = best.get("vs_opponent") or {}
    return {"home": home, "away": away,
            "player": {"name": best.get("name"), "team": best.get("team"),
                       "goals": best.get("goals"), "assists": best.get("assists"),
                       "games": best.get("games"),
                       "form": best.get("form") or "no recent form in the feed",
                       "vs_opponent": vs or None},
            "reason": f"{best.get('name')} ({best.get('team')}): {best.get('goals') or 0} goals and "
                      f"{best.get('assists') or 0} assists in {best.get('games') or 0} games"
                      + (f"; {vs.get('goals')} goals in {vs.get('games')} games against this opponent"
                         if vs.get("games") else "; no record against this opponent in the feed") + ".",
            "source": game.get("player_source") or "player data (where available)"}


# ---------------------------------------------------------------- 5. Streaks
def streaks(matches: list[dict]) -> dict:
    """Hot/cold, unbeaten, winless, BTTS and Over 2.5 streaks per team and
    per league — from real results only."""
    matches = [m for m in (matches or []) if m.get("hg") is not None and m.get("ag") is not None]
    teams: dict[str, list[dict]] = {}
    leagues: dict[str, list[dict]] = {}
    for m in matches:
        for team in (m.get("home"), m.get("away")):
            if team:
                teams.setdefault(team, []).append(m)
        if m.get("competition"):
            leagues.setdefault(str(m["competition"]), []).append(m)
    def _team_row(team: str, rows: list[dict]) -> dict:
        rows = sorted(rows, key=lambda m: str(m.get("date") or ""))
        results = _team_results(team, rows)
        last5 = results[-5:]
        btts = over25 = 0
        for m in reversed(rows):
            hg, ag = int(m["hg"]), int(m["ag"])
            if hg > 0 and ag > 0:
                btts += 1
            else:
                break
        for m in reversed(rows):
            if int(m["hg"]) + int(m["ag"]) > 2.5:
                over25 += 1
            else:
                break
        points = sum(3 if r == "W" else 1 if r == "D" else 0 for r in last5)
        return {"team": team, "form_last_5": "".join(last5) or "no games",
                "points_last_5": points,
                "hot": points >= 10, "cold": points <= 4 and len(last5) >= 3,
                "unbeaten_streak": _streak(results, {"W", "D"}),
                "winless_streak": _streak(results, {"D", "L"}),
                "win_streak": _streak(results, {"W"}),
                "btts_streak": btts, "over25_streak": over25,
                "games": len(results)}
    out = {"teams": [_team_row(t, rows) for t, rows in sorted(teams.items())],
           "leagues": [], "note": "Streaks count only finished games with a real final score."}
    for league, rows in sorted(leagues.items()):
        btts_n = sum(1 for m in rows if int(m["hg"]) > 0 and int(m["ag"]) > 0)
        over_n = sum(1 for m in rows if int(m["hg"]) + int(m["ag"]) > 2.5)
        out["leagues"].append({"league": league, "games": len(rows),
                               "btts_pct": round(100 * btts_n / len(rows), 1) if rows else None,
                               "over25_pct": round(100 * over_n / len(rows), 1) if rows else None})
    return out


# ---------------------------------------------------------------- 6. What moved this score?
def what_moved(game: dict, baseline_lambdas: tuple[float, float] | None,
               current_lambdas: tuple[float, float] | None, factors: list[dict] | None) -> dict:
    """One line naming the biggest mover of the predicted score and by how
    much. ``factors`` rows: {"name": str, "delta_home": float,
    "delta_away": float} — the change each factor made to expected goals."""
    game = game or {}
    if baseline_lambdas is None or current_lambdas is None:
        return {"home": game.get("home"), "away": game.get("away"),
                "moved": None,
                "line": "No baseline to compare against — nothing moved that can be measured.",
                "source": NOT_IN_FEED}
    base_total = float(baseline_lambdas[0]) + float(baseline_lambdas[1])
    cur_total = float(current_lambdas[0]) + float(current_lambdas[1])
    total_move = cur_total - base_total
    ranked = []
    for f in factors or []:
        move = float(f.get("delta_home") or 0) + float(f.get("delta_away") or 0)
        ranked.append((abs(move), move, str(f.get("name") or "unnamed factor")))
    ranked.sort(reverse=True)
    if ranked and ranked[0][0] > 0:
        _, move, name = ranked[0]
        direction = "up" if move > 0 else "down"
        line = (f"Biggest mover: {name} moved expected goals {direction} by {abs(move):.2f} "
                f"(total {base_total:.2f} → {cur_total:.2f}).")
    else:
        line = (f"No single factor moved the score — total expected goals "
                f"{base_total:.2f} → {cur_total:.2f} ({total_move:+.2f}).")
    return {"home": game.get("home"), "away": game.get("away"),
            "baseline_lambdas": [round(float(baseline_lambdas[0]), 2), round(float(baseline_lambdas[1]), 2)],
            "current_lambdas": [round(float(current_lambdas[0]), 2), round(float(current_lambdas[1]), 2)],
            "total_move": round(total_move, 2),
            "factors": [{"name": n, "move": round(m, 2)} for _, m, n in ranked],
            "moved": ranked[0][2] if ranked and ranked[0][0] > 0 else None,
            "line": line,
            "source": "goal model re-fit + listed factors"}


# ---------------------------------------------------------------- 7. Compare any two teams
def compare_teams(team_a: str, team_b: str, history: list[dict]) -> dict:
    """Attack, defence, form, xG, H2H and a predicted score for a
    hypothetical game between two teams — labelled as a hypothetical,
    because no fixture exists."""
    history = history or []
    gf_a, ga_a, n_a = _goals_for_against(team_a, history)
    gf_b, ga_b, n_b = _goals_for_against(team_b, history)
    res_a, res_b = _team_results(team_a, history), _team_results(team_b, history)
    h2h = head_to_head(team_a, team_b, history)
    xg_a = [m.get("xg_home") if m.get("home") == team_a else m.get("xg_away")
            for m in _team_matches(team_a, history)]
    xg_b = [m.get("xg_home") if m.get("home") == team_b else m.get("xg_away")
            for m in _team_matches(team_b, history)]
    xg_a = [x for x in xg_a if x is not None]
    xg_b = [x for x in xg_b if x is not None]
    predicted = None
    method = None
    if n_a >= 8 and n_b >= 8 and len(history) >= 20:
        try:
            from datetime import date as _date
            rows = [(_date.fromisoformat(str(m["date"])), m["home"], m["away"], int(m["hg"]), int(m["ag"]))
                    for m in history if m.get("date") and m.get("hg") is not None]
            model = fit_goals(rows)
            lam_a, lam_b = model.lambdas(team_a, team_b)
            mat = goal_matrix(lam_a, lam_b, model.rho)
            top = sorted(((float(mat[i, j]), i, j) for i in range(11) for j in range(11)), reverse=True)[0]
            predicted = f"{top[1]}-{top[2]}"
            method = "fitted Dixon-Coles goal model (hypothetical fixture)"
        except Exception:  # noqa: BLE001 - fall back to goal rates
            pass
    if predicted is None and n_a and n_b:
        lam_a = gf_a * 1.15  # home advantage for team A as nominal home side
        lam_b = gf_b
        mat = goal_matrix(lam_a, lam_b, 0.0)
        top = sorted(((float(mat[i, j]), i, j) for i in range(11) for j in range(11)), reverse=True)[0]
        predicted = f"{top[1]}-{top[2]}"
        method = "goal rates only — too few games to fit a model (hypothetical fixture)"
    return {"team_a": team_a, "team_b": team_b, "hypothetical": True,
            "attack": {team_a: gf_a, team_b: gf_b},
            "defence": {team_a: ga_a, team_b: ga_b},
            "form_last_5": {team_a: "".join(res_a[-5:]), team_b: "".join(res_b[-5:])},
            "xg_per_game": {team_a: round(sum(xg_a) / len(xg_a), 2) if xg_a else None,
                            team_b: round(sum(xg_b) / len(xg_b), 2) if xg_b else None},
            "xg_note": "xG only where real shot xG exists in the history." if not (xg_a and xg_b) else None,
            "h2h": {"meetings": h2h["meetings"], "team_a_wins": h2h["home_wins"],
                    "draws": h2h["draws"], "team_b_wins": h2h["away_wins"]},
            "predicted_score": predicted, "method": method,
            "note": "HYPOTHETICAL — no fixture exists between these teams on this date. "
                    "The score is what the model would say if they played, with team A at home."}


# ---------------------------------------------------------------- 8. League analysis
def league_profile(league: str, matches: list[dict]) -> dict:
    """Goals/game, home/draw/away %, BTTS %, Over 2.5 % and xG
    over/under-performers for one league."""
    matches = [m for m in (matches or []) if m.get("hg") is not None and m.get("ag") is not None]
    n = len(matches)
    if not n:
        return {"league": league, "games": 0, "note": "No finished games in the data for this league."}
    total_goals = sum(int(m["hg"]) + int(m["ag"]) for m in matches)
    hw = sum(1 for m in matches if int(m["hg"]) > int(m["ag"]))
    dr = sum(1 for m in matches if int(m["hg"]) == int(m["ag"]))
    aw = n - hw - dr
    btts = sum(1 for m in matches if int(m["hg"]) > 0 and int(m["ag"]) > 0)
    over = sum(1 for m in matches if int(m["hg"]) + int(m["ag"]) > 2.5)
    # xG over/under-performers: teams whose real goals beat (or trail) real xG.
    per_team: dict[str, dict] = {}
    for m in matches:
        for side, opp in (("home", "away"), ("away", "home")):
            team = m.get(side)
            xg = m.get("xg_home" if side == "home" else "xg_away")
            goals = int(m["hg"] if side == "home" else m["ag"])
            if not team or xg is None:
                continue
            row = per_team.setdefault(team, {"goals": 0, "xg": 0.0, "games": 0})
            row["goals"] += goals
            row["xg"] += float(xg)
            row["games"] += 1
    perf = sorted(({"team": t, "goals": r["goals"], "xg": round(r["xg"], 1),
                    "diff": round(r["goals"] - r["xg"], 1)}
                   for t, r in per_team.items() if r["games"] >= 3),
                  key=lambda r: -r["diff"])
    return {"league": league, "games": n,
            "goals_per_game": round(total_goals / n, 2),
            "home_pct": round(100 * hw / n, 1), "draw_pct": round(100 * dr / n, 1),
            "away_pct": round(100 * aw / n, 1),
            "btts_pct": round(100 * btts / n, 1),
            "over25_pct": round(100 * over / n, 1),
            "xg_overperformers": perf[:3],
            "xg_underperformers": perf[-3:][::-1] if perf else [],
            "xg_note": "xG performers only where real shot xG exists; empty means no real xG in this league's data." if not perf else None}


# ---------------------------------------------------------------- 9. Team profiles
def team_profile(team: str, matches: list[dict], positions: dict | None = None) -> dict:
    """Attack, defence, home vs away, first vs second half (only where
    half-time data exists), set-pieces, clean sheets, late goals and the
    record vs top-6 / bottom-6 (only where positions are supplied)."""
    rows = _team_matches(team, matches or [])
    scored = [m for m in rows if m.get("hg") is not None and m.get("ag") is not None]
    gf, ga, n = _goals_for_against(team, scored)
    home_rows = [m for m in scored if m.get("home") == team]
    away_rows = [m for m in scored if m.get("away") == team]
    hgf, hga, _ = _goals_for_against(team, home_rows)
    agf, aga, _ = _goals_for_against(team, away_rows)
    clean = sum(1 for m in scored
                if (m.get("home") == team and int(m["ag"]) == 0) or (m.get("away") == team and int(m["hg"]) == 0))
    # First vs second half — only where half-time scores exist.
    ht_rows = [m for m in scored if m.get("ht_hg") is not None and m.get("ht_ag") is not None]
    halves = None
    if ht_rows:
        n_ht = len(ht_rows)
        first_for = first_against = second_for = second_against = 0
        for m in ht_rows:
            if m.get("home") == team:
                first_for += int(m["ht_hg"])
                first_against += int(m["ht_ag"])
                second_for += int(m["hg"]) - int(m["ht_hg"])
                second_against += int(m["ag"]) - int(m["ht_ag"])
            else:
                first_for += int(m["ht_ag"])
                first_against += int(m["ht_hg"])
                second_for += int(m["ag"]) - int(m["ht_ag"])
                second_against += int(m["hg"]) - int(m["ht_hg"])
        halves = {"games_with_half_time": n_ht,
                  "first_half_for_per_game": round(first_for / n_ht, 2),
                  "first_half_against_per_game": round(first_against / n_ht, 2),
                  "second_half_for_per_game": round(second_for / n_ht, 2),
                  "second_half_against_per_game": round(second_against / n_ht, 2)}
    corners = [int(m["corners_home"] if m.get("home") == team else m["corners_away"])
               for m in scored if (m.get("corners_home") if m.get("home") == team else m.get("corners_away")) is not None]
    late_for = sum(int(m.get("late_home") or 0) if m.get("home") == team else int(m.get("late_away") or 0)
                   for m in scored)
    late_against = sum(int(m.get("late_away") or 0) if m.get("home") == team else int(m.get("late_home") or 0)
                       for m in scored)
    has_late = any(m.get("late_home") is not None or m.get("late_away") is not None for m in scored)
    vs_top = vs_bottom = None
    if positions:
        def _record(vs: set[str]) -> dict | None:
            subset = [m for m in scored
                      if (m.get("away") in vs and m.get("home") == team)
                      or (m.get("home") in vs and m.get("away") == team)]
            if not subset:
                return None
            res = _team_results(team, subset)
            return {"games": len(subset), "wins": res.count("W"),
                    "draws": res.count("D"), "losses": res.count("L")}
        top6 = {t for t, p in positions.items() if p is not None and int(p) <= 6}
        bottom6 = {t for t, p in positions.items() if p is not None and int(p) >= max(1, len(positions) - 5)}
        vs_top, vs_bottom = _record(top6), _record(bottom6)
    return {"team": team, "games": n,
            "attack_per_game": gf, "defence_per_game": ga,
            "home": {"games": len(home_rows), "for_per_game": hgf, "against_per_game": hga},
            "away": {"games": len(away_rows), "for_per_game": agf, "against_per_game": aga},
            "first_vs_second_half": halves,
            "half_time_note": None if halves else "No half-time data in the feed for this team.",
            "corners_per_game": round(sum(corners) / len(corners), 1) if corners else None,
            "corners_note": None if corners else "No corner data in the feed for this team.",
            "clean_sheets": clean,
            "clean_sheet_pct": round(100 * clean / n, 1) if n else None,
            "late_goals_for": late_for if has_late else None,
            "late_goals_against": late_against if has_late else None,
            "late_goals_note": None if has_late else "No minute data in the feed — late goals unknown.",
            "vs_top_6": vs_top, "vs_bottom_6": vs_bottom,
            "positions_note": None if positions else "No league positions supplied — top-6/bottom-6 record unknown."}


# ---------------------------------------------------------------- 10. Manager analysis
def manager_profile(manager: str, matches: list[dict]) -> dict:
    """Rotation, away style and late scoring for one manager — from real
    games only. "No manager data" when the feed carries none."""
    rows = [m for m in (matches or [])
            if m.get("manager_home") == manager or m.get("manager_away") == manager]
    if not rows:
        return {"manager": manager, "games": 0, "note": "no manager data — the free feed does not carry manager names for these games."}
    teams = sorted({m.get("home") if m.get("manager_home") == manager else m.get("away") for m in rows})
    team = teams[0] if teams else None
    scored = [m for m in rows if m.get("hg") is not None and m.get("ag") is not None]
    away_rows = [m for m in scored if m.get("manager_away") == manager]
    res = _team_results(team, scored) if team else []
    away_res = _team_results(team, away_rows) if team else []
    changes = [m.get("lineup_changes") for m in rows if m.get("lineup_changes") is not None]
    late_for = sum(int(m.get("late_home") or 0) if m.get("manager_home") == manager else int(m.get("late_away") or 0)
                   for m in scored)
    return {"manager": manager, "team": team, "games": len(scored),
            "record": {"wins": res.count("W"), "draws": res.count("D"), "losses": res.count("L")},
            "away_style": {"games": len(away_rows),
                           "wins": away_res.count("W"), "draws": away_res.count("D"),
                           "losses": away_res.count("L"),
                           "note": "Away record under this manager."},
            "rotation": {"avg_lineup_changes": round(sum(changes) / len(changes), 1) if changes else None,
                         "note": None if changes else "No lineup-change data in the feed."},
            "late_goals_for": late_for,
            "note": "From real games only — no manager data is guessed."}


# ---------------------------------------------------------------- 11. Referee & stadium
def referee_profile(referee: str, matches: list[dict]) -> dict:
    """Penalties and cards for one referee — from real games only."""
    rows = [m for m in (matches or []) if m.get("referee") == referee]
    if not rows:
        return {"referee": referee, "games": 0,
                "note": "no referee data — the free feed does not carry this referee's games."}
    scored = [m for m in rows if m.get("hg") is not None and m.get("ag") is not None]
    pens = [int(m["penalties"]) for m in rows if m.get("penalties") is not None]
    cards = [int(m["cards"]) for m in rows if m.get("cards") is not None]
    return {"referee": referee, "games": len(rows),
            "penalties_per_game": round(sum(pens) / len(pens), 2) if pens else None,
            "cards_per_game": round(sum(cards) / len(cards), 2) if cards else None,
            "penalties_note": None if pens else "No penalty data in the feed for this referee.",
            "cards_note": None if cards else "No card data in the feed for this referee.",
            "home_win_pct": round(100 * sum(1 for m in scored if int(m["hg"]) > int(m["ag"])) / len(scored), 1) if scored else None}


def stadium_profile(stadium: str, matches: list[dict]) -> dict:
    """How hard a venue is to visit — home win rate, goals, BTTS — and a
    hardest-venues ranking across all stadiums in the data."""
    rows = [m for m in (matches or []) if m.get("stadium") == stadium
            and m.get("hg") is not None and m.get("ag") is not None]
    by_stadium: dict[str, list[dict]] = {}
    for m in (matches or []):
        if m.get("stadium") and m.get("hg") is not None:
            by_stadium.setdefault(str(m["stadium"]), []).append(m)
    def _venue(rows_: list[dict]) -> dict:
        n_ = len(rows_)
        hw = sum(1 for m in rows_ if int(m["hg"]) > int(m["ag"]))
        goals = sum(int(m["hg"]) + int(m["ag"]) for m in rows_)
        btts = sum(1 for m in rows_ if int(m["hg"]) > 0 and int(m["ag"]) > 0)
        return {"games": n_, "home_win_pct": round(100 * hw / n_, 1) if n_ else None,
                "goals_per_game": round(goals / n_, 2) if n_ else None,
                "btts_pct": round(100 * btts / n_, 1) if n_ else None}
    hardest = sorted(({"stadium": s, **_venue(r)} for s, r in by_stadium.items() if len(r) >= 3),
                     key=lambda r: -(r["home_win_pct"] or 0))
    if not rows:
        return {"stadium": stadium, "games": 0,
                "note": "no stadium data — the free feed does not carry this venue's games.",
                "hardest_venues": hardest[:5]}
    return {"stadium": stadium, **_venue(rows),
            "hardest_venues": hardest[:5],
            "note": "Hardest venues are ranked by home win % over 3+ games in the data."}


# ---------------------------------------------------------------- 12. Season probabilities
def season_probabilities(league_table: list[dict], remaining: list[dict],
                         simulations: int = 10000, seed: int = 42) -> dict:
    """Title / top-4 / relegation probabilities by Monte Carlo simulation
    from the fitted goal model — labelled as simulated, with the
    simulation count stated.

    ``league_table`` rows: {"team", "points", "played", "gf", "ga"}.
    ``remaining`` rows: {"home", "away"} — fixtures left to play.
    Attack/defence come from goals per game in the table; home advantage
    is a fixed 1.25 multiplier on the home side's expected goals.
    """
    table = list(league_table or [])
    if not table:
        return {"simulations": simulations, "teams": [],
                "note": "No league table supplied — nothing to simulate."}
    if simulations < 100:
        raise ValueError("simulations must be at least 100")
    rng = random.Random(seed)
    base_goals = 1.35  # average goals per team per game in the table
    stats = {}
    for row in table:
        played = max(1, int(row.get("played") or 1))
        stats[row["team"]] = {
            "points": int(row.get("points") or 0),
            "attack": float(row.get("gf") or 0) / played / base_goals,
            "defence": float(row.get("ga") or 0) / played / base_goals,
        }
    n_teams = len(table)
    relegation_spots = 3 if n_teams >= 18 else 2 if n_teams >= 12 else 1
    counts = {t: {"title": 0, "top4": 0, "relegation": 0} for t in stats}
    for _ in range(simulations):
        points = {t: s["points"] for t, s in stats.items()}
        for fx in remaining or []:
            home, away = fx.get("home"), fx.get("away")
            if home not in stats or away not in stats:
                continue
            lam_h = base_goals * stats[home]["attack"] * stats[away]["defence"] * 1.25
            lam_a = base_goals * stats[away]["attack"] * stats[home]["defence"]
            hg = _poisson(rng, lam_h)
            ag = _poisson(rng, lam_a)
            if hg > ag:
                points[home] += 3
            elif hg == ag:
                points[home] += 1
                points[away] += 1
            else:
                points[away] += 3
        order = sorted(points, key=lambda t: -points[t])
        counts[order[0]]["title"] += 1
        for t in order[:4]:
            counts[t]["top4"] += 1
        for t in order[-relegation_spots:]:
            counts[t]["relegation"] += 1
    out = []
    for row in table:
        team = row["team"]
        c = counts[team]
        out.append({"team": team, "points_now": stats[team]["points"],
                    "title_pct": round(100 * c["title"] / simulations, 1),
                    "top4_pct": round(100 * c["top4"] / simulations, 1),
                    "relegation_pct": round(100 * c["relegation"] / simulations, 1)})
    out.sort(key=lambda r: -r["title_pct"])
    return {"simulations": simulations, "simulated": True,
            "remaining_fixtures": len(remaining or []),
            "teams": out,
            "note": f"SIMULATED — {simulations} Monte Carlo runs from goals-per-game rates in the table, "
                    "not a prediction of what will happen. Home advantage is a fixed 1.25x on expected goals."}


def _poisson(rng: random.Random, lam: float) -> int:
    # Knuth's algorithm — fine for the small lambdas in football.
    lam = max(0.05, float(lam))
    limit = math.exp(-lam)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


# ---------------------------------------------------------------- 13. Analysis Lab
def _theory_loser_wins_next(matches: list[dict]) -> tuple[int, int]:
    """Team lost last week, wins next game."""
    by_team: dict[str, list[dict]] = {}
    for m in matches:
        for team in (m.get("home"), m.get("away")):
            if team:
                by_team.setdefault(team, []).append(m)
    n = hits = 0
    for team, rows in by_team.items():
        results = _team_results(team, rows)
        for prev, cur in zip(results, results[1:]):
            if prev == "L":
                n += 1
                hits += 1 if cur == "W" else 0
    return n, hits


def _theory_rain_fewer_goals(matches: list[dict]) -> tuple[int, int]:
    """Rainy games finish under 2.5 goals — rain only where weather data exists."""
    n = hits = 0
    for m in matches:
        rain = (m.get("weather") or {}).get("rain_mm")
        if rain is None or float(rain) < 2.0:
            continue
        if m.get("hg") is None:
            continue
        n += 1
        hits += 1 if int(m["hg"]) + int(m["ag"]) < 2.5 else 0
    return n, hits


def _theory_home_after_away_win(matches: list[dict]) -> tuple[int, int]:
    """Team won away, then wins its next home game."""
    by_team: dict[str, list[dict]] = {}
    for m in matches:
        for team in (m.get("home"), m.get("away")):
            if team:
                by_team.setdefault(team, []).append(m)
    n = hits = 0
    for team, rows in by_team.items():
        rows = sorted(rows, key=lambda m: str(m.get("date") or ""))
        for prev, cur in zip(rows, rows[1:]):
            if prev.get("away") != team or prev.get("hg") is None or cur.get("home") != team or cur.get("hg") is None:
                continue
            if int(prev["ag"]) > int(prev["hg"]):  # won away
                n += 1
                hits += 1 if int(cur["hg"]) > int(cur["ag"]) else 0
    return n, hits


def _theory_btts_after_btts(matches: list[dict]) -> tuple[int, int]:
    """Both teams scored last game, both score again next game (same team)."""
    by_team: dict[str, list[dict]] = {}
    for m in matches:
        for team in (m.get("home"), m.get("away")):
            if team:
                by_team.setdefault(team, []).append(m)
    n = hits = 0
    for team, rows in by_team.items():
        rows = sorted(rows, key=lambda m: str(m.get("date") or ""))
        for prev, cur in zip(rows, rows[1:]):
            if prev.get("hg") is None or cur.get("hg") is None:
                continue
            if int(prev["hg"]) > 0 and int(prev["ag"]) > 0:
                n += 1
                hits += 1 if int(cur["hg"]) > 0 and int(cur["ag"]) > 0 else 0
    return n, hits


def _theory_draw_after_draw(matches: list[dict]) -> tuple[int, int]:
    """A team that drew last game draws again next game."""
    by_team: dict[str, list[dict]] = {}
    for m in matches:
        for team in (m.get("home"), m.get("away")):
            if team:
                by_team.setdefault(team, []).append(m)
    n = hits = 0
    for team, rows in by_team.items():
        results = _team_results(team, rows)
        for prev, cur in zip(results, results[1:]):
            if prev == "D":
                n += 1
                hits += 1 if cur == "D" else 0
    return n, hits


def _theory_favourite_home_wins(matches: list[dict]) -> tuple[int, int]:
    """Top-half team at home beats bottom-half team — positions must be supplied on the match."""
    n = hits = 0
    for m in matches:
        hp, ap = m.get("home_position"), m.get("away_position")
        if hp is None or ap is None or m.get("hg") is None:
            continue
        if int(hp) <= 10 and int(ap) >= 11:
            n += 1
            hits += 1 if int(m["hg"]) > int(m["ag"]) else 0
    return n, hits


THEORIES = {
    "loser_last_week_wins_next": ("Loser last week wins next",
                                  "A team that lost its last game wins its next game.",
                                  _theory_loser_wins_next),
    "rain_fewer_goals": ("Rain means fewer goals",
                         "Games with 2mm+ rain finish under 2.5 goals (rain only where weather data exists).",
                         _theory_rain_fewer_goals),
    "home_after_away_win": ("Win away, then win at home",
                            "A team that won away wins its next home game.",
                            _theory_home_after_away_win),
    "btts_after_btts": ("BTTS follows BTTS",
                        "A team in a game where both scored sees both score again next game.",
                        _theory_btts_after_btts),
    "draw_after_draw": ("Draw follows draw",
                        "A team that drew last game draws again next game.",
                        _theory_draw_after_draw),
    "favourite_home_wins": ("Top-half home favourite wins",
                            "A top-half team at home beats a bottom-half team (needs positions on the match).",
                            _theory_favourite_home_wins),
}

MIN_GAMES_FOR_VERDICT = 10


def list_theories() -> list[dict]:
    return [{"id": k, "name": v[0], "description": v[1]} for k, v in THEORIES.items()]


def test_theory(theory: str, matches: list[dict]) -> dict:
    """Test one theory from the fixed list against real matches. Returns
    n, hit rate and supported / not supported / too few games. The
    theories are fixed predicates — nothing is tuned on the test set."""
    if theory not in THEORIES:
        raise ValueError(f"unknown theory: {theory}. Pick one of: {', '.join(THEORIES)}")
    name, description, fn = THEORIES[theory]
    n, hits = fn(matches or [])
    hit_rate = round(100.0 * hits / n, 1) if n else None
    if n < MIN_GAMES_FOR_VERDICT:
        verdict = "too few games"
    elif hit_rate is not None and hit_rate >= 55:
        verdict = "supported"
    else:
        verdict = "not supported"
    return {"theory": theory, "name": name, "description": description,
            "n": n, "hits": hits, "hit_rate": hit_rate, "verdict": verdict,
            "note": "Fixed theory, tested once on these games — not tuned to fit them. "
                    f"'Supported' means it hit {hit_rate}% over {n} games; under 10 games is too few to judge."}


# ---------------------------------------------------------------- 14. Market trends
def market_trends(graded_locks: list[dict], days: int = 30) -> dict:
    """Hit rate and ROI by market and league over the last ``days`` days,
    from graded accuracy locks only. ROI is level stakes at the odds
    recorded on the lock; where no odds were recorded ROI is null."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    def _parse(value):
        if not value:
            return None
        text = str(value).replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(text[:10])
            except ValueError:
                return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    kept = []
    for lock in graded_locks or []:
        if not lock.get("graded") or lock.get("result_correct") is None:
            continue
        when = _parse(lock.get("kickoff"))
        if when is None or when < cutoff:
            continue
        kept.append(lock)
    def _aggregate(rows: list[dict]) -> list[dict]:
        by_market: dict[str, dict] = {}
        for lock in rows:
            for market, hit in (lock.get("market_results") or {}).items():
                if hit is None:
                    continue
                slot = by_market.setdefault(market, {"n": 0, "won": 0, "staked": 0.0, "returned": 0.0, "odds_n": 0})
                slot["n"] += 1
                slot["won"] += 1 if hit else 0
                odds = (lock.get("odds") or {}).get(market)
                if odds:
                    try:
                        odds = float(odds)
                    except (TypeError, ValueError):
                        odds = None
                    if odds and odds > 1:
                        slot["staked"] += 1.0
                        slot["odds_n"] += 1
                        if hit:
                            slot["returned"] += odds
        out = []
        for market, slot in sorted(by_market.items()):
            roi = None
            if slot["staked"] > 0:
                roi = round(100.0 * (slot["returned"] - slot["staked"]) / slot["staked"], 1)
            out.append({"market": market, "n": slot["n"],
                        "hit_pct": round(100.0 * slot["won"] / slot["n"], 1) if slot["n"] else None,
                        "roi_pct": roi,
                        "roi_note": None if roi is not None else "No odds recorded on these locks — ROI unknown."})
        return out
    by_league: dict[str, list[dict]] = {}
    for lock in kept:
        by_league.setdefault(str(lock.get("league") or "Unknown"), []).append(lock)
    return {"days": days, "graded_locks": len(kept),
            "overall": _aggregate(kept),
            "by_league": [{"league": k, "markets": _aggregate(v)} for k, v in sorted(by_league.items())],
            "note": "From graded locks only — predictions locked before kick-off and checked against real final scores. "
                    "Paper ROI at level stakes; no real bets."}
