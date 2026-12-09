"""Safe Acca — only on the markets Ricardo's BETS has actually proved.

Proved hit rates (live, Ricardo's BETS, 9 Dec 2026): Over 1.5 goals
78.5–78.9%, Double Chance 78.5–78.9%, BTTS ~54–55%, Over 2.5 ~55%.
An 8-leg BTTS acca at ~54% a leg is ~0.7% to land all 8 — so BTTS is
banned from accas here, legs are capped at 2, and every leg must be 70%+.

Paper tracker only. No real bets.
"""

from __future__ import annotations

# Candidate "key" values from godmode.candidates(): o15 = Over 1.5,
# 1X / X2 = Double Chance.
PROVED_MARKETS = ("o15", "1X", "X2")
BANNED_FOR_ACCA = ("btts_y", "btts_n")
MAX_LEGS = 2
MIN_PROB = 0.70


def safe_acca(candidates, max_legs: int = MAX_LEGS, min_prob: float = MIN_PROB) -> dict:
    """Build the Safe Acca from godmode candidates, or honestly say none
    passes. ``candidates`` are dicts with key/probability/fixture_id and
    optionally sharp_prob / book_odds for the trap check."""
    from app.superbrain import trap_check

    kept = []
    seen_fixtures = set()
    for cand in sorted(candidates or [], key=lambda c: -float(c.get("probability") or 0)):
        key = cand.get("key")
        if key in BANNED_FOR_ACCA or key not in PROVED_MARKETS:
            continue
        prob = float(cand.get("probability") or 0)
        if prob < min_prob:
            continue
        fixture_id = cand.get("fixture_id")
        if fixture_id in seen_fixtures:
            continue
        fair = cand.get("fair_odds")
        check = trap_check(prob, cand.get("sharp_prob"), cand.get("best_odds") or cand.get("book_odds"), fair)
        if check["trap"]:
            continue
        seen_fixtures.add(fixture_id)
        kept.append({**cand, "trap": False})
        if len(kept) >= max_legs:
            break
    if len(kept) < 2:
        best = None
        for cand in sorted(candidates or [], key=lambda c: -float(c.get("probability") or 0)):
            if cand.get("key") in PROVED_MARKETS and float(cand.get("probability") or 0) >= min_prob:
                best = cand
                break
        return {
            "legs": kept,
            "status": "no acca — fewer than 2 legs pass the checks",
            "strongest": best,
            "combined_prob": None, "combined_fair_odds": None,
            "note": "That is the system working: a skipped day protects the bankroll. "
                    "BTTS is never used in an acca — it lands about half the time.",
        }
    combined = 1.0
    for leg in kept:
        combined *= float(leg["probability"])
    return {
        "legs": kept,
        "status": "safe acca",
        "combined_prob": round(combined, 4),
        "combined_fair_odds": round(1.0 / combined, 2) if combined > 0 else None,
        "note": f"{len(kept)} legs, every leg 70%+ on a proved market "
                f"(Over 1.5 / Double Chance). Combined probability is a model "
                f"product, not a guarantee.",
    }
