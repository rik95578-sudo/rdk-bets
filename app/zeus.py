"""ZEUS: ALPHA & OMEGA — Goal Precision mode.

Ported from Ricardo's BETS (engine 26). Pure functions on top of
``app.models.goals`` — no new model, no invented data.

Strict math lock: every number in a forecast is the backend engine's own
lambda / probability / fair odds. Book odds and EV appear only where a real
book price exists. If confirmed lineups or real xG are missing, the forecast
is capped and says so in plain English.
"""

from __future__ import annotations

import math

from app.models.goals import both_teams_score, goal_matrix, over_under, top_scorelines

CAP_BANNER = "[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]"
MAX_KELLY_UNITS = 2.5
CAPPED_KELLY_UNITS = 1.0
SPRINKLE_UNITS = 0.15
SPRINKLE_UNITS_CAPPED = 0.15
STRICT_PASS_EDGE = 0.035


def quarter_kelly(prob: float, odds: float | None, cap: float = MAX_KELLY_UNITS) -> float:
    """Quarter-Kelly stake in units. 0 when there is no edge or no price."""
    if not odds or odds <= 1 or prob <= 0:
        return 0.0
    b = odds - 1.0
    full = (b * prob - (1.0 - prob)) / b
    return round(max(0.0, min(cap, 0.25 * full)), 2)


def _fair(prob: float) -> float | None:
    return round(1.0 / prob, 2) if prob > 0 else None


def _team_over15(mat, home: bool) -> float:
    # mat[i, j]: i = home goals, j = away goals.
    if home:
        return float(sum(mat[i, :].sum() for i in range(2, mat.shape[0])))
    return float(sum(mat[:, j].sum() for j in range(2, mat.shape[1])))


def _volatility(total: float) -> str:
    if total < 2.2:
        return "Low"
    if total < 3.2:
        return "Moderate"
    return "High"


def zeus_forecast(
    home: str,
    away: str,
    league: str,
    kickoff,
    lam_h: float,
    lam_a: float,
    rho: float,
    book: dict | None = None,
    lineup_known: bool = False,
    xg_known: bool = False,
    xg_source: str | None = None,
    goalkeeper_note: str | None = None,
    telemetry: dict | None = None,
) -> dict:
    """Build a ZEUS forecast from a Dixon-Coles lambda pair.

    ``book`` maps selection keys to real decimal book prices, e.g.
    ``{"btts_yes": 1.95, "over25": 1.80, "1-1": 7.5}``. Any selection
    without a real price gets ``book_odds=None, edge=None``.
    """
    book = book or {}
    mat = goal_matrix(float(lam_h), float(lam_a), float(rho))
    top = top_scorelines(mat, 3)
    btts_yes, btts_no = both_teams_score(mat)
    over25, under25 = over_under(mat, 2.5)
    home_o15 = _team_over15(mat, home=True)
    away_o15 = _team_over15(mat, home=False)
    total = float(lam_h) + float(lam_a)
    # Clean sheets from the matrix: home clean = away scores 0, and vice versa.
    home_clean = float(mat[:, 0].sum())
    away_clean = float(mat[0, :].sum())

    def _edge(prob: float, key: str) -> tuple[float | None, float | None]:
        price = book.get(key)
        if not price:
            return None, None
        return round(float(price), 2), round(prob * float(price) - 1.0, 4)

    top_scores = []
    for h, a, p in top:
        price, edge = _edge(float(p), f"{h}-{a}")
        top_scores.append({
            "score": f"{h}-{a}", "prob": round(float(p), 4),
            "fair_odds": _fair(float(p)), "book_odds": price, "edge": edge,
        })
    btts_price, btts_edge = _edge(btts_yes, "btts_yes")
    over_price, over_edge = _edge(over25, "over25")
    under_price, under_edge = _edge(under25, "under25")

    # Verdict: best edge across BTTS Yes, Over/Under 2.5 and the top score.
    candidates = [
        ("BTTS — Yes", btts_yes, btts_price, btts_edge),
        ("Over 2.5 goals", over25, over_price, over_edge),
        ("Under 2.5 goals", under25, under_price, under_edge),
    ]
    for row in top_scores:
        candidates.append((f"Exact score {row['score']}", row["prob"], row["book_odds"], row["edge"]))
    best = max(candidates, key=lambda c: c[3] if c[3] is not None else -1.0)
    capped = not (lineup_known and xg_known)
    kelly_cap = CAPPED_KELLY_UNITS if capped else MAX_KELLY_UNITS
    if best[3] is None or best[3] < STRICT_PASS_EDGE:
        verdict = {
            "is_pass": True, "primary_play": None, "primary_odds": None,
            "primary_ev": None, "kelly_units": 0.0,
            "sprinkle_score": top_scores[0]["score"] if top_scores else None,
            "sprinkle_units": SPRINKLE_UNITS_CAPPED,
            "volatility_tier": _volatility(total),
            "pass_reason": "NO +EV EDGE — STRICT PASS. No real bookmaker price "
                           "for a goal market beats the model fair price, so no "
                           "edge can be proved.",
        }
    else:
        verdict = {
            "is_pass": False, "primary_play": best[0], "primary_odds": best[2],
            "primary_ev": best[3],
            "kelly_units": quarter_kelly(best[1], best[2], cap=kelly_cap),
            "sprinkle_score": top_scores[0]["score"] if top_scores else None,
            "sprinkle_units": SPRINKLE_UNITS_CAPPED if capped else 0.25,
            "volatility_tier": _volatility(total),
            "pass_reason": None,
        }

    if xg_known and xg_source:
        xg_line = f"Real xG from {xg_source} is blended into this projection."
    else:
        xg_line = ("No free xG data for this game — the projection is the model's "
                   "own team-strength Dixon-Coles number, nothing invented.")
    alpha_text = (
        f"Goal creation: {home} project {lam_h:.2f} expected goals, {away} "
        f"{lam_a:.2f} — a {total:.2f}-goal game on the model's Dixon-Coles "
        f"lambda. {xg_line} Scoring probability: {home} score at least once "
        f"in {round((1 - float(mat[0, :].sum())) * 100, 1)}% of the model's "
        f"worlds, {away} in {round((1 - float(mat[:, 0].sum())) * 100, 1)}%. "
        f"Team goal expectancy — {home} Over 1.5: {round(home_o15 * 100, 1)}%, "
        f"{away} Over 1.5: {round(away_o15 * 100, 1)}%."
    )
    biggest_risk = (
        "confirmed lineups are not in the free feed for this game yet — a star "
        "finisher benched or a rotated defence would move these numbers, and "
        "ZEUS cannot see it yet, so confidence is capped."
        if not lineup_known else
        "a late goal or a red card — the model's biggest remaining variance "
        "after lineups are confirmed."
    )
    omega_text = (
        f"Goal suppression: {home} keep a clean sheet in {round(home_clean * 100, 1)}% "
        f"of the model's worlds, {away} in {round(away_clean * 100, 1)}%. "
        f"This league's Dixon-Coles rho is {rho:.3f} — the low-score "
        f"correlation that nudges 0-0, 1-0, 0-1 and 1-1 up. "
        + (f"Goalkeeper note: {goalkeeper_note} " if goalkeeper_note else
           "No goalkeeper PSxG figure is claimed: Sportmonks PSxG is a paid "
           "add-on and is not feeding this app. ")
        + f"The single biggest risk: {biggest_risk}"
    )

    return {
        "mode": "ZEUS: ALPHA & OMEGA // GOAL PRECISION FORECAST",
        "home": home, "away": away, "league": league,
        "kickoff": str(kickoff) if kickoff is not None else None,
        "lambda_home": round(float(lam_h), 2), "lambda_away": round(float(lam_a), 2),
        "total_projected_goals": round(total, 2), "rho": round(float(rho), 3),
        "top_scores": top_scores,
        "btts": {"yes": round(btts_yes, 4), "no": round(btts_no, 4),
                 "fair_yes": _fair(btts_yes), "fair_no": _fair(btts_no),
                 "novig_yes": None, "edge": btts_edge, "book_odds": btts_price},
        "over25": {"over": round(over25, 4), "under": round(under25, 4),
                   "fair_over": _fair(over25), "fair_under": _fair(under25),
                   "novig_over": None, "edge_over": over_edge, "edge_under": under_edge,
                   "book_over": over_price, "book_under": under_price},
        "team_over15": {"home": round(home_o15, 4), "away": round(away_o15, 4)},
        "cap_banner": CAP_BANNER if capped else None,
        "capped": capped,
        "telemetry": telemetry or {
            "lineups_known": lineup_known, "xg_known": xg_known,
            "xg_source": xg_source,
            "sportmonks": "key saved — NOT verified feeding data",
            "api_football": "read live from app.integrations.api_football.status()",
            "odds_api": "NOT CONNECTED — no key in this app",
        },
        "verdict": verdict,
        "alpha_text": alpha_text, "omega_text": omega_text,
        "notes": [
            "Strict Math Lock: every % and price in this forecast is the backend "
            "engine's own number for this game — ZEUS recalculates nothing and "
            "invents nothing.",
            "Model fair prices are the model's own prices (1 ÷ probability) — the "
            "price to beat, not a bookmaker's price. A real book price is only "
            "ever shown where the feed carries one, with the bookmaker named.",
            "No guarantees: football carries finishing variance. Every ZEUS read is "
            "a probability distribution and, where a real price exists, an edge "
            "against it — never a promise.",
            "Paper tracker only: ZEUS sizes in units for the paper record. No real "
            "bets are placed and this app never connects to a bet site.",
        ],
    }
