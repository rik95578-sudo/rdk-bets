"""The Oracle Score — one original 0–100 score per game.

Built only from RDK's own locked record and live signals — never from
another site's picks, never a guarantee. The score blends five honest
ingredients, each labelled with its source, and always ships with:
- a plain-English sentence explaining it,
- a "why not higher" line naming the single biggest doubt,
- the real confidence bracket behind it (from the locked record).

Ingredients (weights sum to 1):
- model_strength 0.30 — the top outcome probability (the model's own number)
- proof 0.25 — the locked record's result % in this league / confidence
  bracket, scaled: no graded games yet = 0.5 (unknown), never a fake high
- agreement 0.20 — how much the 20-model ensemble agrees (1 − spread)
- data_quality 0.15 — share of signals actually known (lineups, xG, sharp)
- edge 0.10 — proved EV edge vs a real book price, else 0.5 (no edge known)

A game with no graded history and no live data scores near the middle —
the Oracle says "I don't know yet" rather than inventing confidence.
"""

from __future__ import annotations


def oracle_score(top_prob: float, league_result_pct: float | None = None,
                 bracket_result_pct: float | None = None, graded_n: int = 0,
                 ensemble_spread: float | None = None,
                 signals_known: int = 0, signals_total: int = 20,
                 edge: float | None = None) -> dict:
    model_strength = max(0.0, min(1.0, float(top_prob or 0)))
    if graded_n and graded_n >= 5 and league_result_pct is not None:
        proof = max(0.0, min(1.0, float(league_result_pct) / 100.0))
        proof_source = f"Locked record: {graded_n} graded games, {league_result_pct}% right in this league."
    elif graded_n and graded_n >= 5 and bracket_result_pct is not None:
        proof = max(0.0, min(1.0, float(bracket_result_pct) / 100.0))
        proof_source = f"Locked record: {graded_n} graded games, {bracket_result_pct}% right in this confidence bracket."
    else:
        proof = 0.5
        proof_source = "No graded history yet for this league/bracket — proof is scored as unknown (0.5), not as a strength."
    agreement = 1.0 - max(0.0, min(1.0, float(ensemble_spread or 0.3)))
    data_quality = (signals_known / signals_total) if signals_total else 0.5
    edge_score = 0.5 if edge is None else (1.0 if edge >= 0.10 else 0.75 if edge >= 0.035 else 0.4)
    score = round(100 * (0.30 * model_strength + 0.25 * proof + 0.20 * agreement
                         + 0.15 * data_quality + 0.10 * edge_score))
    if score >= 75:
        sentence = (f"The Oracle is {score}/100: the model is strong, the locked "
                    "record backs this kind of pick, and the signals mostly agree.")
    elif score >= 55:
        sentence = (f"The Oracle is {score}/100: a decent pick, but not a strong one — "
                    "the model likes it more than the proof does.")
    elif score >= 40:
        sentence = (f"The Oracle is {score}/100: a watch, not a pick — the model is "
                    "unsure, the proof is thin, or the signals disagree.")
    else:
        sentence = (f"The Oracle is {score}/100: a weak game for a pick — the model "
                    "is close to a coin flip, or the data behind it is missing.")
    doubts = []
    if proof <= 0.55:
        doubts.append("the locked record has not proved this kind of pick yet")
    if agreement < 0.7:
        doubts.append("the 20 models disagree with each other")
    if data_quality < 0.5:
        doubts.append("too much of the data (lineups, xG, sharp money) is missing")
    if edge is None:
        doubts.append("no real book price exists to prove an edge")
    elif edge < 0.035:
        doubts.append("there is no proved edge over the book price")
    if model_strength < 0.55:
        doubts.append("the model itself is barely above a coin flip")
    why_not_higher = ("Why not higher: " + (doubts[0] + "." if doubts else "nothing major — the signals line up.")) if score < 90 else "Why not higher: nothing major — the signals line up."
    return {
        "oracle_score": score,
        "sentence": sentence,
        "why_not_higher": why_not_higher,
        "ingredients": {
            "model_strength": round(model_strength, 3),
            "proof": round(proof, 3),
            "agreement": round(agreement, 3),
            "data_quality": round(data_quality, 3),
            "edge": round(edge_score, 3),
        },
        "proof_source": proof_source,
        "note": "0–100 is a ranking of how much RDK's own evidence backs this "
                "game — not a win probability, and never a guarantee.",
    }
