"""Money-making layer for God Mode and Predict — paper only.

Wires together pieces that already exist in the app:

- ``app.zeus.quarter_kelly`` — Quarter-Kelly units, max 2.5u, 0u with no edge
- ``app.godmode2.vet_picks`` / ``live_rescan`` — Teacher approval, trap
  check, goal re-pricing
- ``app.context_learn.record_clv`` / ``clv_summary`` — closing-line value
- ``app.personal.PaperBankroll`` — £1,000 paper bankroll, 20% daily
  stop-loss, Quarter-Kelly stakes
- ``app.safe_acca.safe_acca`` — the proved Safe Acca rules (Over 1.5 /
  Double Chance, 2 legs, 70%+)

Nothing here places a real bet, connects to a bet site, or handles real
money. Every pick is tracked as if bet with Kelly stakes on the paper
bankroll, so the profit it *would* have made is visible — losses included.
A pick with no real book price gets no edge, no Kelly stake and no value
claim: the edge is only ever proved against a price the feed actually
carried.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app import context_learn, godmode2, safe_acca
from app.personal import UNIT_GBP, PaperBankroll
from app.zeus import STRICT_PASS_EDGE, quarter_kelly

UTC = timezone.utc

# God Mode Value filter: only picks whose model price beats the book by
# at least this much — the Billy Walters / ZEUS rule.
VALUE_MIN_EDGE = 0.10
# God Mode X (money tier): all six checks, max this many picks a day.
X_MAX_PICKS = 2
X_MIN_PROB = 0.70
# Acca warnings: combined chance under this is a lottery ticket, not a bet.
ACCA_LOW_COMBINED = 0.05
# The 8-leg BTTS maths, stated wherever a BTTS leg is added to an acca:
# BTTS lands about 54% a leg, so 0.54 ** 8 is about 0.7%.
BTTS_LEG_PROB = 0.54

NOTE = ("Paper tracker only. No real bets are placed, no real money is "
        "handled, and this app never connects to a bet site.")


# ------------------------------------------------------------------ helpers
def _f(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out in (float("inf"), float("-inf")):
        return None
    return out


def _price(cand: dict) -> float | None:
    """Best real book price for a candidate, or None when no price exists."""
    for key in ("best_odds", "book_odds"):
        price = _f(cand.get(key))
        if price and price > 1:
            return price
    return None


def edge_of(cand: dict) -> tuple[float | None, float | None]:
    """(edge, book price) for a candidate.

    Edge is prob x price - 1. A candidate's stored ``edge`` is used only
    when it agrees with a real price; with no price the edge is None —
    never claimed from a fair price alone.
    """
    prob = _f(cand.get("probability"))
    price = _price(cand)
    if prob is None or price is None:
        return None, price
    stored = _f(cand.get("edge"))
    if stored is not None and abs(stored - (prob * price - 1.0)) < 0.005:
        return round(stored, 4), price
    return round(prob * price - 1.0, 4), price


def kelly_stake(prob, odds, unit_gbp: float = UNIT_GBP) -> dict:
    """Quarter-Kelly stake for one pick: units (max 2.5) and £ on the
    paper bankroll (1 unit = £10). 0 units and £0 with no edge or no
    price, with the reason named."""
    p = _f(prob)
    price = _f(odds)
    if p is None or price is None:
        return {"units": 0.0, "stake_gbp": 0.0, "edge": None,
                "reason": "No book price — no edge can be proved, stake £0."}
    edge = round(p * price - 1.0, 4)
    if edge <= 0:
        return {"units": 0.0, "stake_gbp": 0.0, "edge": edge,
                "reason": "No edge at that price — stake £0."}
    units = quarter_kelly(p, price)
    return {"units": units, "stake_gbp": round(units * float(unit_gbp), 2),
            "edge": edge, "reason": None}


def kelly_for_pick(cand: dict) -> dict:
    """A candidate with its Kelly stake attached (units + paper £)."""
    stake = kelly_stake(cand.get("probability"), _price(cand))
    edge, price = edge_of(cand)
    return {**cand, "book_price": price, "edge": edge,
            "kelly_units": stake["units"], "kelly_stake_gbp": stake["stake_gbp"],
            "kelly_reason": stake["reason"]}


# ------------------------------------------------------------------ 1. God Mode Value filter
def value_picks(candidates, min_edge: float = VALUE_MIN_EDGE) -> dict:
    """Only picks whose price is at least ``min_edge`` better than the
    book's. Picks with no real book price are excluded with the reason
    named — a value claim needs a price. Sorted by edge, best first."""
    kept, excluded = [], []
    for cand in candidates or []:
        label = cand.get("selection") or cand.get("key") or "this pick"
        edge, price = edge_of(cand)
        if price is None:
            excluded.append({"selection": label, "fixture_id": cand.get("fixture_id"),
                             "reason": "No book price for this pick — no value can be proved."})
            continue
        if edge is None or edge < min_edge:
            excluded.append({"selection": label, "fixture_id": cand.get("fixture_id"),
                             "reason": f"Edge {edge:.1%} is under the {min_edge:.0%} value bar."})
            continue
        kept.append(kelly_for_pick(cand))
    kept.sort(key=lambda c: -(c.get("edge") or 0))
    return {
        "picks": kept, "excluded": excluded, "min_edge": min_edge,
        "note": (f"Value only: model price at least {min_edge:.0%} better than "
                 f"the bookmaker's. {len(kept)} value picks, {len(excluded)} "
                 f"excluded. " + NOTE),
    }


# ------------------------------------------------------------------ 2. Closing-line tracking
def record_closing(fixture_id, market, selection, model_price, closing_price,
                   league: str | None = None) -> dict:
    """Record one closing-line check (the Billy Walters test)."""
    return context_learn.record_clv(fixture_id, market, selection,
                                    model_price, closing_price, league=league)


def clv_report() -> dict:
    """Beat-the-close % and average CLV overall, per market and per
    league. Empty until picks are recorded — an empty record claims
    nothing."""
    summary = context_learn.clv_summary()
    rows = context_learn.clv_rows()
    by_league: dict[str, dict] = {}
    for row in rows:
        slot = by_league.setdefault(str(row.get("league") or "Unknown"), {"n": 0, "beat": 0, "clv": []})
        slot["n"] += 1
        slot["beat"] += 1 if row.get("beat_close") else 0
        if isinstance(row.get("clv_pct"), (int, float)):
            slot["clv"].append(float(row["clv_pct"]))
    return {
        **summary,
        "by_league": [
            {"league": league, "n": v["n"],
             "beat_close_pct": round(100.0 * v["beat"] / v["n"], 1) if v["n"] else None,
             "avg_clv_pct": round(sum(v["clv"]) / len(v["clv"]), 2) if v["clv"] else None}
            for league, v in sorted(by_league.items())],
        "note": ("Beat the closing line and you are sharp: the model price "
                 "should beat the close more than half the time. With no "
                 "recorded picks this claims nothing. " + NOTE),
    }


# ------------------------------------------------------------------ 4. God Mode X (money tier)
def _x_checks_money(cand: dict) -> dict:
    """The six X checks for one candidate. A check is only a pass when
    the data behind it is actually known — an unknown signal is a fail
    with the reason named, never assumed to agree."""
    prob = _f(cand.get("probability")) or 0.0
    edge, price = edge_of(cand)
    sharp_prob = _f(cand.get("sharp_prob"))
    sharp_agree = bool(cand.get("sharp_agree") is True)
    if not sharp_agree and sharp_prob is not None:
        sharp_agree = abs(sharp_prob - prob) <= 0.05
    checks = {
        "value_10": {"passed": edge is not None and edge >= VALUE_MIN_EDGE,
                     "detail": (f"Edge {edge:.1%} at {price}" if edge is not None
                                else "No book price — no edge can be proved")},
        "confidence_70": {"passed": prob >= X_MIN_PROB,
                          "detail": f"Probability {prob:.0%}"},
        "form_agrees": {"passed": cand.get("form_agree") is True,
                        "detail": ("Form agrees" if cand.get("form_agree") is True
                                   else "Form agreement not recorded for this pick")},
        "lineups_known": {"passed": cand.get("lineup_known") is True,
                          "detail": ("Confirmed lineups known" if cand.get("lineup_known") is True
                                     else "Lineups not known for this game")},
        "sharp_money": {"passed": sharp_agree,
                        "detail": ("Sharp money agrees" if sharp_agree
                                   else "Sharp money does not agree or is not known")},
        "teacher_approved": {"passed": bool(cand.get("teacher_approved")),
                             "detail": ("Teacher approved" if cand.get("teacher_approved")
                                        else "Teacher did not approve this pick")},
    }
    return checks


def godmode_x_money(candidates, teacher_status: dict | None = None) -> dict:
    """The elite tier: only picks passing ALL six checks (value ≥10%,
    confidence ≥70%, form agrees, lineups known, sharp money agrees,
    Teacher approved). At most 2 picks; an honest 'no X today' when
    nothing passes, with the near misses and the check each one failed."""
    vetted = godmode2.vet_picks(candidates, teacher_status=teacher_status)
    picks, near_misses = [], []
    for pick in vetted["kept"]:
        checks = _x_checks_money(pick)
        failed = [name for name, c in checks.items() if not c["passed"]]
        entry = {**kelly_for_pick(pick), "checks": checks}
        if not failed:
            picks.append(entry)
        else:
            near_misses.append({"selection": pick.get("selection") or pick.get("key"),
                                "fixture_id": pick.get("fixture_id"),
                                "failed_checks": failed,
                                "checks": checks})
    picks.sort(key=lambda p: -(p.get("edge") or 0))
    picks = picks[:X_MAX_PICKS]
    return {
        "picks": picks,
        "near_misses": near_misses,
        "status": ("god mode x" if picks else
                   "no X today — no pick passed all six checks"),
        "rules": ["value edge >= 10% against a real book price",
                  "confidence >= 70%", "form agrees", "lineups known",
                  "sharp money agrees", "Teacher approved"],
        "note": ("X is deliberately rare: at most 2 picks a day, and an "
                 "empty day is the system working, not a gap to fill. " + NOTE),
    }


# ------------------------------------------------------------------ 5. Acca builder
def _leg_warnings(legs: list) -> list[str]:
    warnings = []
    btts_legs = [leg for leg in legs if str(leg.get("key") or "") in safe_acca.BANNED_FOR_ACCA]
    if btts_legs:
        n = len(legs)
        btts_prob = round(BTTS_LEG_PROB ** n * 100, 1) if n else 0
        warnings.append(
            f"BTTS legs are not proved — BTTS lands about 54% a leg, so an "
            f"{n}-leg all-BTTS acca is about {btts_prob}% to land all of them. "
            f"BTTS is banned from the Safe Acca for exactly this reason.")
    low = [leg for leg in legs if (_f(leg.get("probability")) or 0) < safe_acca.MIN_PROB]
    if low:
        warnings.append(
            f"{len(low)} leg(s) under 70% — the Safe Acca only ever uses "
            f"70%+ legs on proved markets (Over 1.5 / Double Chance).")
    if len(legs) > 2:
        warnings.append(
            f"{len(legs)} legs: every extra leg multiplies the chance of "
            f"losing. The Safe Acca is capped at 2 legs for this reason.")
    return warnings


def build_acca(picks) -> dict:
    """Build an acca from user-picked legs. Shows the true combined
    chance, fair odds, bookmaker odds where every leg has a real price,
    and EV — plus the warnings when the combined chance is too low.
    A leg without a probability is refused, never guessed."""
    legs, refused = [], []
    for pick in picks or []:
        prob = _f(pick.get("probability"))
        label = pick.get("selection") or pick.get("key") or "this leg"
        if prob is None or not 0 < prob < 1:
            refused.append({"selection": label,
                            "reason": "No probability for this leg — refused, never guessed."})
            continue
        price = _price(pick)
        legs.append({**pick, "selection": label, "probability": round(prob, 4),
                     "fair_odds": round(1.0 / prob, 2), "book_odds": price})
    if not legs:
        return {"legs": [], "refused": refused, "status": "no acca — no usable legs",
                "combined_prob": None, "combined_fair_odds": None,
                "combined_book_odds": None, "ev": None, "warnings": [],
                "safe": False, "note": NOTE}
    combined = 1.0
    for leg in legs:
        combined *= leg["probability"]
    combined = round(combined, 4)
    book_product = None
    if all(leg["book_odds"] for leg in legs):
        book_product = round(1.0, 2)
        for leg in legs:
            book_product = round(book_product * leg["book_odds"], 2)
    ev = None
    if book_product:
        ev = round(combined * book_product - 1.0, 4)
    warnings = _leg_warnings(legs)
    if combined < ACCA_LOW_COMBINED:
        warnings.append(
            f"Combined chance {combined:.1%} is under 5% — this is a lottery "
            f"ticket, not a bet. Short accas on proved markets are the shape "
            f"that has actually landed.")
    proved = all(str(leg.get("key") or "") in safe_acca.PROVED_MARKETS for leg in legs)
    safe = (len(legs) == 2 and proved
            and all(leg["probability"] >= safe_acca.MIN_PROB for leg in legs))
    return {
        "legs": legs, "refused": refused,
        "status": "safe acca" if safe else "acca — not a Safe Acca",
        "combined_prob": combined,
        "combined_fair_odds": round(1.0 / combined, 2) if combined > 0 else None,
        "combined_book_odds": book_product, "ev": ev,
        "warnings": warnings, "safe": safe,
        "note": ("Combined probability is the product of the legs' "
                 "probabilities — a model number, not a guarantee. " + NOTE),
    }


def safe_acca_from_candidates(candidates) -> dict:
    """The Safe Acca from God Mode candidates, with Kelly stakes on the
    legs. Reuses app.safe_acca rules exactly."""
    out = safe_acca.safe_acca(candidates)
    out["legs"] = [kelly_for_pick(leg) for leg in out.get("legs") or []]
    out["note"] = out.get("note", "") + " " + NOTE
    return out


# ------------------------------------------------------------------ 6. Predict: best bet on this game
def _book_lookup(book: dict, market_key: str, label: str):
    if not book:
        return None
    for key in (f"{market_key}:{label}", label, market_key):
        price = _f(book.get(key))
        if price and price > 1:
            return price
    return None


def best_bet(prediction: dict, book: dict | None = None) -> dict:
    """Name the single best-value market for one fixture, across 1X2,
    Over/Under, BTTS, Double Chance and Asian handicap — or say honestly
    'no value on this game' when nothing has an edge. ``book`` maps
    selection keys/labels to real book prices; with no book prices at
    all, no edge can be proved and the answer is the honest one."""
    rows = []
    for outcome in prediction.get("outcomes") or []:
        prob = _f(outcome.get("probability"))
        if prob is None:
            continue
        price = _book_lookup(book or {}, str(outcome.get("key") or ""), str(outcome.get("label") or ""))
        rows.append({"market": "Match winner", "key": str(outcome.get("key") or ""),
                     "selection": str(outcome.get("label") or ""), "probability": round(prob, 4),
                     "fair_odds": round(1.0 / prob, 2) if prob > 0 else None,
                     "book_odds": price,
                     "edge": round(prob * price - 1.0, 4) if price else None})
    for market in prediction.get("markets") or []:
        mkey = str(market.get("key") or "")
        mlabel = str(market.get("label") or mkey)
        for sel in market.get("selections") or []:
            prob = _f(sel.get("probability"))
            if prob is None:
                continue
            price = _book_lookup(book or {}, mkey, str(sel.get("label") or ""))
            rows.append({"market": mlabel, "key": mkey,
                         "selection": str(sel.get("label") or ""), "probability": round(prob, 4),
                         "fair_odds": round(1.0 / prob, 2) if prob > 0 else None,
                         "book_odds": price,
                         "edge": round(prob * price - 1.0, 4) if price else None})
    priced = [r for r in rows if r["edge"] is not None]
    highest = max(rows, key=lambda r: r["probability"]) if rows else None
    if not priced:
        return {"best": None, "rows": rows, "highest_probability": highest,
                "status": "no value — no book prices for this game, so no edge can be proved",
                "note": ("The highest-probability selection is shown, but "
                         "without a real book price it is not a value bet. " + NOTE)}
    best = max(priced, key=lambda r: r["edge"])
    if best["edge"] < STRICT_PASS_EDGE:
        return {"best": None, "rows": rows, "highest_probability": highest,
                "status": "no value on this game — best edge is under the 3.5% bar",
                "best_edge": best["edge"], "note": NOTE}
    stake = kelly_stake(best["probability"], best["book_odds"])
    return {"best": {**best, "kelly_units": stake["units"],
                     "kelly_stake_gbp": stake["stake_gbp"]},
            "rows": rows, "highest_probability": highest,
            "status": "best value bet on this game",
            "note": ("Best edge across every market on this game. A 3.5% "
                     "edge bar applies — below it, the honest answer is no "
                     "value. " + NOTE)}


# ------------------------------------------------------------------ 7. Live in-play value
def inplay_value(event: dict, picks) -> dict:
    """Re-price God Mode picks on a live event and flag value moves.

    Goals re-price through the live_rescan rules. Red cards and injuries
    are recorded and labelled 'not in this feed' — the feed does not
    carry them, so no re-price is ever invented for them."""
    etype = str(event.get("type") or "").lower()
    if etype in {"red_card", "red-card", "injury"}:
        return {"event": event, "status": "not in this feed",
                "flags": [],
                "reason": ("Red cards are not in this feed — the live feed "
                           "does not carry them, so no re-price is claimed."
                           if "red" in etype else
                           "Injuries are not in this feed — in-play injuries "
                           "are not carried, so no re-price is claimed."),
                "note": NOTE}
    if etype == "finished":
        return {"event": event, "status": "finished — grade on the final score",
                "flags": [], "reason": "No re-price on a finished game.", "note": NOTE}
    if etype != "goal":
        return {"event": event, "status": "unknown event type",
                "flags": [], "reason": f"Event type '{etype}' is not handled.",
                "note": NOTE}
    rescanned = godmode2.live_rescan([event], picks or [])
    flags = []
    for row in rescanned.get("rescanned") or []:
        before_prob = _f(row.get("before_probability"))
        after_prob = _f(row.get("after_probability"))
        pick = next((p for p in (picks or [])
                     if str(p.get("fixture_id")) == str(row.get("fixture_id"))), {})
        price = _price(pick)
        before_edge = round(before_prob * price - 1.0, 4) if before_prob is not None and price else None
        after_edge = round(after_prob * price - 1.0, 4) if after_prob is not None and price else None
        if price is None:
            flag = "re-priced — no book price, so no value can be proved"
        elif before_edge is not None and before_edge < VALUE_MIN_EDGE <= (after_edge or 0):
            flag = "now value"
        elif before_edge is not None and (before_edge or 0) >= VALUE_MIN_EDGE and (after_edge or 0) >= VALUE_MIN_EDGE:
            flag = "still value"
        elif before_edge is not None and before_edge >= STRICT_PASS_EDGE and (after_edge or 0) < STRICT_PASS_EDGE:
            flag = "no longer value"
        else:
            flag = "re-priced — no value"
        flags.append({**row, "book_odds": price, "before_edge": before_edge,
                      "after_edge": after_edge, "value_flag": flag,
                      "moved_by": f"goal — {event.get('score') or ''} "
                                  f"({event.get('clock') or 'live'})".strip()})
    return {"event": event, "status": "re-priced" if flags else "no pick on this fixture",
            "flags": flags, "unactionable": rescanned.get("unactionable") or [],
            "note": ("A goal moves the price in seconds; the flag says "
                     "whether the pick is value now, still, or no longer. " + NOTE)}


# ------------------------------------------------------------------ 8. Paper profit tracker
def _week_key(placed_at) -> str:
    try:
        day = datetime.fromisoformat(str(placed_at).replace("Z", "+00:00")).date()
    except (TypeError, ValueError):
        day = date.today()
    monday = day - timedelta(days=day.weekday())
    return monday.isoformat()


def paper_profit(bankroll: PaperBankroll | None = None) -> dict:
    """Week-by-week paper P&L for every God Mode / Predict pick tracked
    with Kelly stakes. Losses are shown, not hidden. Empty until a
    paper bet settles — an empty record claims nothing."""
    bank = bankroll if bankroll is not None else PaperBankroll.load()
    bets = list(getattr(bank, "bets", []) or [])
    settled = [b for b in bets if b.get("status") in ("won", "lost")]
    pending = [b for b in bets if b.get("status") == "pending"]
    by_week: dict[str, dict] = {}
    by_market: dict[str, dict] = {}
    for bet in settled:
        week = _week_key(bet.get("placed_at"))
        slot = by_week.setdefault(week, {"n": 0, "won": 0, "staked": 0.0, "profit": 0.0})
        slot["n"] += 1
        slot["won"] += 1 if bet.get("status") == "won" else 0
        slot["staked"] = round(slot["staked"] + float(bet.get("stake") or 0), 2)
        slot["profit"] = round(slot["profit"] + float(bet.get("profit") or 0), 2)
        mslot = by_market.setdefault(str(bet.get("market") or "Unknown"), {"n": 0, "won": 0, "profit": 0.0})
        mslot["n"] += 1
        mslot["won"] += 1 if bet.get("status") == "won" else 0
        mslot["profit"] = round(mslot["profit"] + float(bet.get("profit") or 0), 2)
    weeks = []
    for week, v in sorted(by_week.items()):
        weeks.append({"week_starting": week, "n": v["n"], "won": v["won"],
                      "lost": v["n"] - v["won"], "staked_gbp": v["staked"],
                      "profit_gbp": v["profit"],
                      "roi_pct": round(100.0 * v["profit"] / v["staked"], 1) if v["staked"] else None})
    status = bank.status()
    n = len(settled)
    return {
        "paper_only": True, "balance_gbp": status["balance"],
        "start_gbp": status["start"], "profit_gbp": status["profit"],
        "roi_pct": status["roi_pct"], "bets_placed": len(bets),
        "bets_settled": n, "pending": len(pending),
        "won": sum(1 for b in settled if b["status"] == "won"),
        "lost": sum(1 for b in settled if b["status"] == "lost"),
        "win_rate_pct": round(100.0 * sum(1 for b in settled if b["status"] == "won") / n, 1) if n else None,
        "by_week": weeks,
        "by_market": [{"market": m, "n": v["n"], "won": v["won"],
                       "profit_gbp": v["profit"]} for m, v in sorted(by_market.items())],
        "losses": [b for b in sorted(settled, key=lambda b: str(b.get("settled_at") or ""), reverse=True)
                   if b.get("status") == "lost"][:50],
        "paused": status["paused"],
        "note": ("Paper money only, Quarter-Kelly stakes on a £1,000 paper "
                 "bankroll. With no settled paper bets this claims nothing. " + NOTE),
    }


def record_paper_pick(fixture_id, selection, prob, odds, market=None,
                      bankroll: PaperBankroll | None = None) -> dict:
    """Track one God Mode / Predict pick on the paper bankroll with its
    Kelly stake. Refused with no edge (stake £0) or while the daily
    stop-loss is paused. Paper only — no real bet is placed."""
    bank = bankroll if bankroll is not None else PaperBankroll.load()
    out = bank.record_bet(fixture_id, selection, prob, odds, market=market)
    if bankroll is None and out.get("accepted"):
        bank.save()
    return out


def settle_paper_pick(fixture_id, won: bool, selection=None,
                      bankroll: PaperBankroll | None = None) -> dict:
    """Settle one tracked paper pick against the real result."""
    bank = bankroll if bankroll is not None else PaperBankroll.load()
    out = bank.settle_bet(fixture_id, won, selection=selection)
    if bankroll is None and out.get("status") in ("won", "lost"):
        bank.save()
    return out


# ------------------------------------------------------------------ summary
def money_summary(candidates) -> dict:
    """One-page money summary: value picks, X tier, CLV and the paper
    bankroll — the entry point for the God Mode / Predict money tools."""
    value = value_picks(candidates)
    x = godmode_x_money(candidates)
    return {
        "value_picks": value, "godmode_x": x, "clv": clv_report(),
        "paper": paper_profit(), "note": NOTE,
    }
