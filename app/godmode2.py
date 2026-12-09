"""GOD MODE rebuild (godmode2) — levels, live re-scan, sharp radar, X tier.

Pure logic on top of the existing engines. Nothing here invents a result:
levels are scored from the candidate's own numbers, history starts at 0
and is only ever filled by graded picks, and every pick that fails a
check is dropped with the reason named — never silently kept.

Reused, not duplicated:
- ``app.superbrain.trap_check`` / ``second_opinion`` / ``brains``
- ``app.superteacher`` paused-model status (Teacher approval)
- ``app.live_reprice.reprice`` / ``log_reprice`` (live re-pricing rules)
- ``app.accuracy`` locks (graded finals, where they exist)
- ``app.godmode._settle_one`` (settling a pick against a final score)
- ``app.zeus.STRICT_PASS_EDGE`` (the 3.5% EV edge bar)

No UI lives here, so no colours are introduced or changed — the app's
existing colour scheme is untouched, per Ricardo.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app import live_reprice, storage, superbrain, superteacher
from app.zeus import STRICT_PASS_EDGE

UTC = timezone.utc
HISTORY_FILE = "godmode2_history.json"

# ------------------------------------------------------------------ storage
# Module-level wrappers so tests can monkeypatch them without touching disk
# (same pattern as app.accuracy).
def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_date(value) -> date | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromisoformat(text[:10])
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# ------------------------------------------------------------------ 1. Levels 1-10
LEVEL_10_RULE = (
    "Level 10 only when ALL FIVE agree: model probability >= 80%, "
    "EV edge >= 3.5%, sharp money agrees (Pinnacle-implied probability "
    "within 5 points of the model), the Teacher approves the pick, AND "
    "form agrees. Miss any one and the level is below 10 — no exceptions."
)

LEVEL_CRITERIA = {
    1: "0-1 points: model under 60% and nothing else agrees — not a pick.",
    2: "2 points: a weak lean only (e.g. model 60-70% alone), or trap-capped.",
    3: "3 points: a strong model number alone (80%+) with no edge, no sharp, no Teacher, no form.",
    4: "4 points: model plus one supporting signal.",
    5: "5 points: model plus two supporting signals.",
    6: "6 points: model 70%+ with edge or sharp or Teacher behind it.",
    7: "7 points: strong model with two of edge / sharp / Teacher / form.",
    8: "8 points: model 80%+ with most signals agreeing; one component short.",
    9: "9 points: everything agrees except one component one step short.",
    10: "10 points: " + LEVEL_10_RULE,
}

# Points budget: model 0-3, EV edge 0-2, sharp 0-2, Teacher 0-2, form 0-1.
MODEL_POINTS = ((0.80, 3), (0.70, 2), (0.60, 1))


def _model_points(prob: float) -> int:
    for bar, pts in MODEL_POINTS:
        if prob >= bar:
            return pts
    return 0


def _edge_points(edge) -> int:
    if edge is None:
        return 0
    try:
        edge = float(edge)
    except (TypeError, ValueError):
        return 0
    if edge >= STRICT_PASS_EDGE:
        return 2
    if edge > 0:
        return 1
    return 0


def _sharp_points(prob: float, cand: dict) -> tuple[int, bool]:
    """Sharp points and whether sharp money agrees (within 5 points)."""
    if cand.get("sharp_agree") is True:
        return 2, True
    sharp_prob = cand.get("sharp_prob")
    if sharp_prob is None:
        return 0, False
    try:
        gap = abs(float(sharp_prob) - float(prob))
    except (TypeError, ValueError):
        return 0, False
    if gap <= 0.05:
        return 2, True
    if gap <= 0.10:
        return 1, False
    return 0, False


def _teacher_points(cand: dict) -> tuple[int, bool]:
    if cand.get("teacher_approved") is True:
        return 2, True
    if cand.get("teacher_approved") is False:
        return 0, False
    weight = cand.get("teacher_weight")
    if weight is None:
        return 0, False
    try:
        weight = float(weight)
    except (TypeError, ValueError):
        return 0, False
    if weight >= 0.10:
        return 2, True
    if weight >= 0.05:
        return 1, False
    return 0, False


def score_level(cand: dict) -> dict:
    """Score one godmode candidate 1-10.

    ``cand`` carries the candidate's own numbers: ``probability`` (0-1),
    ``edge`` (decimal EV edge, prob x price - 1), ``sharp_prob`` or
    ``sharp_agree``, ``teacher_approved`` / ``teacher_weight``,
    ``form_agree``. A trap-flagged candidate is capped at level 2.
    """
    prob = float(cand.get("probability") or 0)
    model_pts = _model_points(prob)
    edge_pts = _edge_points(cand.get("edge"))
    sharp_pts, sharp_agree = _sharp_points(prob, cand)
    teacher_pts, teacher_agree = _teacher_points(cand)
    form_pts = 1 if cand.get("form_agree") else 0
    total = model_pts + edge_pts + sharp_pts + teacher_pts + form_pts
    level = max(1, min(10, total))
    trap = bool(cand.get("trap"))
    capped_reason = None
    if trap and level > 2:
        level = 2
        capped_reason = "Trap flagged — level capped at 2."
    points = {"model": model_pts, "edge": edge_pts, "sharp": sharp_pts,
              "teacher": teacher_pts, "form": form_pts, "total": total}
    return {
        "level": level, "points": points,
        "criteria": LEVEL_CRITERIA[level],
        "level_10_rule": LEVEL_10_RULE,
        "agrees": {"model": prob >= 0.80, "sharp": sharp_agree,
                   "teacher": teacher_agree, "form": bool(cand.get("form_agree")),
                   "edge": edge_pts == 2},
        "trap_capped": trap, "capped_reason": capped_reason,
    }


def score_candidates(candidates: list) -> list[dict]:
    """Attach a level to every candidate, strongest first."""
    out = [{**c, **score_level(c)} for c in (candidates or [])]
    out.sort(key=lambda c: (-c["level"], -float(c.get("probability") or 0)))
    return out


# ------------------------------------------------------------------ 4. Teacher second opinion + trap
def _teacher_status(teacher_status: dict | None) -> dict:
    if teacher_status is not None:
        return teacher_status
    try:
        return superteacher.status() or {}
    except Exception:  # noqa: BLE001 - Teacher unreadable: nothing is paused
        return {"paused": []}


def _teacher_approved(cand: dict, status: dict) -> tuple[bool, str | None]:
    paused = {p.get("model") for p in (status.get("paused") or [])}
    model = cand.get("source_model") or cand.get("model") or "ensemble"
    if model in paused:
        return False, f"Teacher paused model '{model}' — it is under 40% right over 20+ graded games."
    if cand.get("teacher_approved") is False:
        return False, "Teacher did not approve this pick."
    return True, None


def vet_pick(cand: dict, teacher_status: dict | None = None,
             min_prob: float = 0.70) -> dict:
    """One pick through the Teacher second opinion and the trap check.

    Returns the pick with ``kept`` True/False, a ``second_opinion`` arguing
    against it, and a ``drop_reason`` when it fails. Nothing failing is
    ever silently kept.
    """
    prob = float(cand.get("probability") or 0)
    label = cand.get("selection") or cand.get("key") or "this pick"
    opinion = superbrain.second_opinion(prob, str(label), cand.get("biggest_risk"))
    check = superbrain.trap_check(prob, cand.get("sharp_prob"),
                                  cand.get("best_odds") or cand.get("book_odds"),
                                  cand.get("fair_odds"))
    status = _teacher_status(teacher_status)
    approved, teacher_reason = _teacher_approved(cand, status)
    drop_reason = None
    if prob < min_prob:
        drop_reason = f"Probability {prob:.0%} is under the {min_prob:.0%} floor."
    elif check["trap"]:
        drop_reason = f"Trap flagged: {check['reason']}"
    elif not approved:
        drop_reason = teacher_reason
    out = {**cand, "second_opinion": opinion, "trap": bool(check["trap"]),
           "trap_reason": check["reason"], "teacher_approved": approved,
           "kept": drop_reason is None, "drop_reason": drop_reason}
    return out


def vet_picks(candidates: list, teacher_status: dict | None = None,
              min_prob: float = 0.70) -> dict:
    vetted = [vet_pick(c, teacher_status=teacher_status, min_prob=min_prob)
              for c in (candidates or [])]
    kept = [c for c in vetted if c["kept"]]
    dropped = [{"candidate": c, "reason": c["drop_reason"]}
               for c in vetted if not c["kept"]]
    return {"kept": kept, "dropped": dropped,
            "note": "Every pick gets a second opinion arguing against it and "
                    "a trap check. Picks that fail are dropped with the reason "
                    "named — never silently kept."}


# ------------------------------------------------------------------ 2. Live God Mode
def _pred_triple(pick: dict) -> dict:
    """Rebuild a (home, draw, away) triple from a single pick probability
    so live_reprice can re-price it. The rest is split evenly — labelled
    as a reconstruction, not a model output."""
    prob = float(pick.get("probability") or 0)
    key = pick.get("key")
    sport = str(pick.get("sport") or "football")
    two_outcome = sport != "football" or pick.get("two_outcome") is True
    if key == "draw":
        return {"home": round((1 - prob) / 2, 4), "draw": round(prob, 4),
                "away": round((1 - prob) / 2, 4)}
    if key == "away":
        home_p = 0.0 if two_outcome else (1 - prob) / 2
        return {"home": round(1 - prob if two_outcome else home_p, 4),
                "draw": 0.0 if two_outcome else round((1 - prob) / 2, 4),
                "away": round(prob, 4)}
    # home (or any other key: treat as a home-side pick)
    away_p = 1 - prob if two_outcome else (1 - prob) / 2
    return {"home": round(prob, 4),
            "draw": 0.0 if two_outcome else round((1 - prob) / 2, 4),
            "away": round(away_p, 4)}


def _same_fixture(pick: dict, event: dict) -> bool:
    def norm(v):
        return str(v or "").strip().lower()
    return (norm(pick.get("home")) == norm(event.get("home"))
            and norm(pick.get("away")) == norm(event.get("away")))


def _parse_score_text(score) -> tuple[int, int] | None:
    try:
        h, a = (int(x) for x in str(score).replace("–", "-").split("-"))
        return h, a
    except (ValueError, TypeError):
        return None


def live_rescan(events: list, picks: list) -> dict:
    """Re-scan God Mode picks on live events.

    ``events`` are goal / red-card / injury / finished dicts from the live
    feed (``type``, ``sport``, ``home``, ``away``, ``score``, ``clock``).
    Goal events re-price affected fixtures via ``app.live_reprice`` rules
    and log before/after. Red cards and injuries are labelled
    "not in this feed" when absent — the feed does not carry them, so
    none are claimed.
    """
    rescanned, unactionable = [], []
    for event in events or []:
        etype = str(event.get("type") or "").lower()
        if etype in {"red_card", "red-card", "injury"}:
            unactionable.append({
                **event, "status": "not in this feed",
                "reason": ("Red cards are not in this feed — the live feed "
                           "does not carry them, so none are claimed."
                           if "red" in etype else
                           "Injuries are not in this feed — in-play injuries "
                           "are not carried, so none are claimed."),
                "action": "none — pick unchanged",
            })
            continue
        if etype == "finished":
            for pick in picks or []:
                if _same_fixture(pick, event):
                    rescanned.append({**event, "fixture_id": pick.get("fixture_id"),
                                      "status": "finished — no re-price, grade on the final score",
                                      "action": "none"})
            continue
        if etype != "goal":
            unactionable.append({**event, "status": "unknown event type",
                                 "reason": f"Event type '{etype}' is not handled.",
                                 "action": "none"})
            continue
        score = _parse_score_text(event.get("score"))
        if score is None:
            unactionable.append({**event, "status": "no score in event",
                                 "reason": "Goal event without a parseable score.",
                                 "action": "none"})
            continue
        matched = False
        for pick in picks or []:
            if not _same_fixture(pick, event):
                continue
            matched = True
            before_triple = _pred_triple(pick)
            pred = {"outcomes": [{"key": k, "probability": v}
                                 for k, v in before_triple.items()]}
            after = live_reprice.reprice(pred, score[0], score[1],
                                         clock=event.get("clock"),
                                         sport=str(pick.get("sport") or event.get("sport") or "football"))
            before_prob = before_triple.get(pick.get("key"), float(pick.get("probability") or 0))
            after_prob = float(after.get(pick.get("key"), before_prob))
            before_level = score_level(pick)["level"]
            after_level = score_level({**pick, "probability": after_prob})["level"]
            live_reprice.log_reprice(event, before_triple, after)
            rescanned.append({
                **event, "fixture_id": pick.get("fixture_id"),
                "selection": pick.get("selection") or pick.get("key"),
                "before_probability": round(float(before_prob), 4),
                "after_probability": round(after_prob, 4),
                "before_level": before_level, "after_level": after_level,
                "reprice": after, "status": "re-priced",
            })
        if not matched:
            unactionable.append({**event, "status": "no pick on this fixture",
                                 "reason": "No God Mode pick covers this game.",
                                 "action": "none"})
    return {"rescanned": rescanned, "unactionable": unactionable,
            "note": "Goals re-price through the live_reprice rules and are "
                    "logged before/after. Red cards and injuries are not in "
                    "this feed and are never guessed."}


# ------------------------------------------------------------------ 3. Sharp Money Radar
def sharp_move(book_odds, pinnacle_prob, soft_prob, moved_at,
               previous_pinnacle_prob=None, previous_at=None) -> dict:
    """Flag sharp money.

    Flags when the Pinnacle-implied probability moves >= 5 points within
    an hour, or disagrees with soft books by >= 10 points. ``moved_at``
    is the time of the current Pinnacle reading (ISO string) or a dict
    ``{"at": iso, "from_prob": previous, "from_at": iso}``. A move can
    only be measured when a previous reading exists — a single reading
    reports the disagreement check and says the move is unmeasurable.
    Returns the move, the time, the direction and what the model thinks.
    """
    now = _now()
    if isinstance(moved_at, dict):
        current_at = _parse_dt(moved_at.get("at")) or now
        prev_prob = moved_at.get("from_prob", previous_pinnacle_prob)
        prev_at = _parse_dt(moved_at.get("from_at")) or _parse_dt(previous_at)
    else:
        current_at = _parse_dt(moved_at) or now
        prev_prob = previous_pinnacle_prob
        prev_at = _parse_dt(previous_at)
    try:
        pinnacle_prob = float(pinnacle_prob) if pinnacle_prob is not None else None
    except (TypeError, ValueError):
        pinnacle_prob = None
    try:
        soft_prob = float(soft_prob) if soft_prob is not None else None
    except (TypeError, ValueError):
        soft_prob = None
    try:
        book_implied = round(1.0 / float(book_odds), 4) if book_odds else None
    except (TypeError, ValueError):
        book_implied = None

    move_points = None
    window_hours = None
    if prev_prob is not None and pinnacle_prob is not None:
        try:
            move_points = round(float(pinnacle_prob) - float(prev_prob), 4)
        except (TypeError, ValueError):
            move_points = None
    if prev_at is not None:
        window_hours = round((current_at - prev_at).total_seconds() / 3600, 2)

    disagreement = None
    if pinnacle_prob is not None and soft_prob is not None:
        disagreement = round(abs(pinnacle_prob - soft_prob), 4)

    move_flag = bool(move_points is not None and abs(move_points) >= 0.05
                     and window_hours is not None and window_hours <= 1.0)
    gap_flag = bool(disagreement is not None and disagreement >= 0.10)
    flagged = move_flag or gap_flag

    if not flagged:
        direction = None
    elif move_points is not None and move_points > 0:
        direction = "steam"  # probability up = price shortening = money coming in
    elif move_points is not None and move_points < 0:
        direction = "drift"
    elif gap_flag and pinnacle_prob is not None and soft_prob is not None:
        direction = "steam" if pinnacle_prob > soft_prob else "drift"
    else:
        direction = None

    if flagged and move_flag and gap_flag:
        model_view = (f"Sharp money is moving AND disagreeing: Pinnacle moved "
                      f"{move_points:+.1%} in {window_hours}h and sits "
                      f"{disagreement:.0%} from soft books. The model treats "
                      f"the Pinnacle-implied probability as the sharper signal "
                      f"— re-price this pick at the Pinnacle number before "
                      f"trusting the soft price.")
    elif flagged and move_flag:
        model_view = (f"Pinnacle moved {move_points:+.1%} within an hour "
                      f"({window_hours}h window) — sharp money is arriving. "
                      f"The model treats the Pinnacle-implied probability as "
                      f"the sharper signal.")
    elif flagged:
        model_view = (f"Sharp money disagrees with soft books by "
                      f"{disagreement:.0%} (Pinnacle {pinnacle_prob:.0%} vs "
                      f"soft {soft_prob:.0%}). The model treats the "
                      f"Pinnacle-implied probability as the sharper signal — "
                      f"re-price this pick at the Pinnacle number before "
                      f"trusting the soft price.")
    elif move_points is None:
        model_view = ("No prior Pinnacle reading in this window, so no move "
                      "can be measured from a single reading — only the "
                      "Pinnacle-vs-soft disagreement was checked.")
    else:
        model_view = ("No sharp move: Pinnacle and soft books agree within "
                      "tolerance and the Pinnacle price is steady.")
    return {
        "flagged": flagged, "move_flag": move_flag, "gap_flag": gap_flag,
        "move_points": move_points, "window_hours": window_hours,
        "moved_at": current_at.isoformat(),
        "direction": direction, "disagreement_points": disagreement,
        "pinnacle_prob": pinnacle_prob, "soft_prob": soft_prob,
        "book_odds": book_odds, "book_implied_prob": book_implied,
        "model_view": model_view,
    }


# ------------------------------------------------------------------ 5. God Mode history
def _settle_one(pick_key: str, hg: int, ag: int) -> bool:
    """Settle a pick key against a final score, reusing godmode's rules."""
    try:
        from app.godmode import _settle_one as real_settle
        return bool(real_settle({"key": pick_key}, hg, ag))
    except Exception:  # noqa: BLE001 - fall back to the same table
        total = hg + ag
        table = {
            "home": hg > ag, "away": ag > hg, "draw": hg == ag,
            "1X": hg >= ag, "X2": ag >= hg, "12": hg != ag,
            "o15": total > 1.5, "u15": total < 1.5,
            "o25": total > 2.5, "u25": total < 2.5,
            "btts_y": hg > 0 and ag > 0, "btts_n": not (hg > 0 and ag > 0),
        }
        return bool(table.get(pick_key, False))


def _history() -> list:
    rows = _read(HISTORY_FILE, [])
    return list(rows) if isinstance(rows, list) else []


def log_godmode_pick(pick: dict) -> dict:
    """Freeze a God Mode pick into history as pending (result None).
    Refuses a pick explicitly marked as not locked before kick-off."""
    if pick.get("locked_before_kickoff") is False:
        return {"logged": False,
                "reason": "Not locked before kick-off — God Mode history only holds frozen picks."}
    rows = _history()
    key = f"{pick.get('fixture_id')}|{pick.get('key')}"
    for row in rows:
        if row.get("key") == key:
            return {"logged": False, "reason": "Already frozen.", "record": row}
    record = {
        "key": key, "fixture_id": str(pick.get("fixture_id")),
        "sport": pick.get("sport"), "league": pick.get("competition") or pick.get("league"),
        "market": pick.get("market"), "pick_key": pick.get("key"),
        "selection": pick.get("selection"), "home": pick.get("home"), "away": pick.get("away"),
        "level": pick.get("level"), "probability": pick.get("probability"),
        "odds": pick.get("best_odds") or pick.get("book_odds"),
        "locked_at": pick.get("locked_at") or _now().isoformat(),
        "result": None, "score": None, "graded_at": None,
    }
    rows.append(record)
    _write(HISTORY_FILE, rows)
    return {"logged": True, "record": record}


def grade_godmode_pick(pick: dict, actual_score: str | None = None) -> dict:
    """Grade one frozen God Mode pick against a real final score.

    ``actual_score`` may be omitted when an accuracy lock for the fixture
    is already graded — the lock's real final score is reused. Returns the
    graded record; an already-graded pick is returned unchanged, and a
    pick with no final score anywhere is reported ungraded, never guessed.
    """
    rows = _history()
    key = f"{pick.get('fixture_id')}|{pick.get('key')}"
    for row in rows:
        if row.get("key") == key and row.get("result") is not None:
            return {"graded": True, "record": row, "note": "Already graded."}
    score = actual_score
    if score is None:
        try:
            from app import accuracy
            locks = accuracy._read(accuracy.LOCKS_FILE, {}) or {}
            lock = locks.get(str(pick.get("fixture_id"))) or {}
            if lock.get("graded") and lock.get("actual_score"):
                score = lock["actual_score"]
        except Exception:  # noqa: BLE001 - no lock available
            score = None
    if score is None:
        return {"graded": False,
                "reason": "No final score available — no graded accuracy lock "
                          "and no score supplied. The pick stays pending."}
    parsed = _parse_score_text(score)
    if parsed is None:
        return {"graded": False, "reason": f"Final score '{score}' is not parseable."}
    won = _settle_one(str(pick.get("key")), parsed[0], parsed[1])
    odds = pick.get("best_odds") or pick.get("book_odds")
    record = {
        "key": key, "fixture_id": str(pick.get("fixture_id")),
        "sport": pick.get("sport"), "league": pick.get("competition") or pick.get("league"),
        "market": pick.get("market"), "pick_key": pick.get("key"),
        "selection": pick.get("selection"), "home": pick.get("home"), "away": pick.get("away"),
        "level": pick.get("level"), "probability": pick.get("probability"),
        "odds": odds, "locked_at": pick.get("locked_at") or _now().isoformat(),
        "result": "won" if won else "lost", "score": score,
        "graded_at": _now().isoformat(),
        "profit_units": round((float(odds) - 1.0), 2) if (won and odds) else (-1.0 if not won else 0.0),
    }
    rows = [r for r in rows if r.get("key") != key]
    rows.append(record)
    _write(HISTORY_FILE, rows)
    return {"graded": True, "record": record}


def _rate(rows: list) -> dict:
    n = len(rows)
    won = sum(1 for r in rows if r.get("result") == "won")
    profit = sum(float(r.get("profit_units") or 0) for r in rows
                 if r.get("result") in {"won", "lost"})
    return {"n": n, "won": won, "lost": n - won,
            "win_rate": round(100.0 * won / n, 1) if n else None,
            "profit_units": round(profit, 2) if n else 0.0,
            "roi_pct": round(100.0 * profit / n, 1) if n else None}


def godmode_history() -> dict:
    """Win rate / ROI by league and market, losses shown. Starts at 0 —
    never backfilled or invented."""
    rows = [r for r in _history() if r.get("result") in {"won", "lost"}]
    by_league: dict[str, list] = {}
    by_market: dict[str, list] = {}
    for r in rows:
        by_league.setdefault(str(r.get("league") or "Unknown"), []).append(r)
        by_market.setdefault(str(r.get("market") or "Unknown"), []).append(r)
    return {
        "overall": _rate(rows),
        "by_league": [{"league": k, **_rate(v)} for k, v in sorted(by_league.items())],
        "by_market": [{"market": k, **_rate(v)} for k, v in sorted(by_market.items())],
        "losses": [r for r in sorted(rows, key=lambda r: r.get("graded_at") or "", reverse=True)
                   if r.get("result") == "lost"][:50],
        "pending": sum(1 for r in _history() if r.get("result") is None),
        "note": "History starts at 0 and grows only from frozen picks graded "
                "against real final scores. No backfilled or invented history.",
    }


# ------------------------------------------------------------------ 6. GOD MODE X
GODMODE_X_RULES = [
    "probability >= 70%",
    "EV edge > 3.5% (model prob x best price - 1)",
    "sharp money agreeing (Pinnacle-implied prob within 5 points of the model)",
    "no trap flagged",
    "Teacher approved (source model not paused)",
    "locked before kick-off",
]
X_MAX_PICKS = 2


def _x_checks(pick: dict) -> dict:
    prob = float(pick.get("probability") or 0)
    odds = pick.get("best_odds") or pick.get("book_odds")
    edge = pick.get("edge")
    if edge is None and odds:
        try:
            edge = round(prob * float(odds) - 1, 4)
        except (TypeError, ValueError):
            edge = None
    sharp_prob = pick.get("sharp_prob")
    sharp_agree = False
    if pick.get("sharp_agree") is True:
        sharp_agree = True
    elif sharp_prob is not None:
        try:
            sharp_agree = abs(float(sharp_prob) - prob) <= 0.05
        except (TypeError, ValueError):
            sharp_agree = False
    return {
        "prob_70": prob >= 0.70,
        "edge_3_5": edge is not None and float(edge) > STRICT_PASS_EDGE,
        "sharp_agree": sharp_agree,
        "no_trap": not bool(pick.get("trap")),
        "teacher_approved": bool(pick.get("teacher_approved")),
        "locked_before_kickoff": pick.get("locked_before_kickoff") is True,
        "edge": edge,
    }


def godmode_x(candidates: list, teacher_status: dict | None = None) -> dict:
    """The top tier: only picks passing ALL six X rules. Returns 0-2
    picks, and an honest 'no X today' state when nothing passes."""
    vetted = vet_picks(candidates, teacher_status=teacher_status)
    picks, near_misses = [], []
    for pick in vetted["kept"]:
        checks = _x_checks(pick)
        if all(checks[k] for k in ("prob_70", "edge_3_5", "sharp_agree",
                                   "no_trap", "teacher_approved", "locked_before_kickoff")):
            picks.append({**pick, "tier": "GOD MODE X", "x_checks": checks})
        else:
            failed = [k for k in ("prob_70", "edge_3_5", "sharp_agree",
                                  "no_trap", "teacher_approved", "locked_before_kickoff")
                      if not checks[k]]
            near_misses.append({**pick, "x_checks": checks, "failed_checks": failed})
    picks.sort(key=lambda p: -float(p.get("probability") or 0))
    picks = picks[:X_MAX_PICKS]
    if not picks:
        return {"picks": [], "status": "no X today",
                "reason": "No pick passed all six GOD MODE X checks — "
                          "prob 70%+, EV edge over 3.5%, sharp agreeing, no "
                          "trap, Teacher approved, locked before kick-off. "
                          "That is the tier working, not failing.",
                "rules": GODMODE_X_RULES, "checked": len(candidates or []),
                "near_misses": near_misses, "dropped": vetted["dropped"]}
    return {"picks": picks, "status": "god mode x", "count": len(picks),
            "rules": GODMODE_X_RULES, "checked": len(candidates or []),
            "near_misses": near_misses, "dropped": vetted["dropped"]}


# ------------------------------------------------------------------ 7. Time Machine
def _default_model_fn(match: dict) -> dict:
    """Score a match dict that already carries the model's numbers
    (probability / edge / sharp_prob / form_agree). Used when no model
    function is supplied — it scores what is in the row, nothing else."""
    return {
        "fixture_id": match.get("fixture_id") or
                      f"{match.get('home')}-v-{match.get('away')}-{str(match.get('date'))[:10]}",
        "sport": match.get("sport") or "football",
        "competition": match.get("league") or match.get("competition"),
        "home": match.get("home"), "away": match.get("away"),
        "market": match.get("market") or "Match winner",
        "selection": match.get("selection") or f"{match.get('home')} to win",
        "key": match.get("key") or "home",
        "probability": match.get("probability"), "edge": match.get("edge"),
        "sharp_prob": match.get("sharp_prob"),
        "form_agree": match.get("form_agree"),
        "teacher_approved": match.get("teacher_approved"),
        "start_time": str(match.get("date")),
    }


def time_machine(as_of, matches: list, model_fn=None) -> dict:
    """Re-run God Mode scoring as of ``as_of`` (ISO date), using ONLY
    matches dated on or before it. No hindsight: any match dated after
    the chosen date is excluded, and the scored set is asserted to
    contain no future data. Returns what it would have picked and its
    graded result where real finals exist."""
    cutoff = _parse_date(as_of)
    if cutoff is None:
        raise ValueError(f"as_of '{as_of}' is not a parseable date")
    model_fn = model_fn or _default_model_fn
    used, excluded_future = [], 0
    for m in matches or []:
        mdate = _parse_date(m.get("date"))
        if mdate is None:
            continue
        if mdate > cutoff:
            excluded_future += 1
            continue
        used.append(m)
    # No hindsight, enforced: the scored set must contain no future data.
    assert all(_parse_date(m.get("date")) <= cutoff for m in used), \
        "Time Machine used data dated after the chosen date"
    picks, graded = [], []
    for m in used:
        cand = model_fn(m)
        if cand is None:
            continue
        levelled = {**cand, **score_level(cand)}
        if levelled["level"] < 7 or float(cand.get("probability") or 0) < 0.70:
            continue
        vetted = vet_pick(levelled)
        if not vetted["kept"]:
            continue
        picks.append(vetted)
        hg, ag = m.get("hg"), m.get("ag")
        if hg is not None and ag is not None:
            won = _settle_one(str(cand.get("key") or "home"), int(hg), int(ag))
            graded.append({"fixture_id": cand.get("fixture_id"),
                           "home": m.get("home"), "away": m.get("away"),
                           "date": str(m.get("date"))[:10],
                           "score": f"{int(hg)}-{int(ag)}",
                           "selection": cand.get("selection"),
                           "won": won, "level": levelled["level"]})
    n = len(graded)
    won_n = sum(1 for g in graded if g["won"])
    return {
        "as_of": cutoff.isoformat(), "picks": picks, "graded": graded,
        "picked": len(picks), "graded_n": n,
        "win_rate": round(100.0 * won_n / n, 1) if n else None,
        "excluded_future": excluded_future,
        "note": "Scored using only matches dated on or before the chosen "
                "date — no hindsight. Graded only where a real final score "
                "exists in the rows supplied.",
    }


# ------------------------------------------------------------------ 8. God Mode Builder
DEFAULT_RULES = {"markets": None, "min_prob": 0.70, "leagues": None,
                 "max_legs": None, "sport": None}


def build_godmode(candidates: list, rules: dict | None = None) -> dict:
    """Rebuild God Mode instantly from user-set rules.

    ``rules``: {markets, min_prob, leagues, max_legs, sport}. Everything
    not named in the rules is left open — no hidden defaults beyond the
    70% probability floor.
    """
    rules = {**DEFAULT_RULES, **(rules or {})}
    markets = rules.get("markets")
    leagues = rules.get("leagues")
    sport = str(rules.get("sport") or "").lower() or None
    min_prob = float(rules.get("min_prob") or 0.70)
    max_legs = rules.get("max_legs")
    filtered = []
    for c in candidates or []:
        if sport and str(c.get("sport") or "").lower() != sport:
            continue
        if markets and c.get("key") not in markets and c.get("market") not in markets:
            continue
        if leagues and (c.get("competition") or c.get("league")) not in leagues:
            continue
        if float(c.get("probability") or 0) < min_prob:
            continue
        filtered.append(c)
    levelled = score_candidates(filtered)
    vetted = vet_picks(levelled)
    picks = vetted["kept"]
    if max_legs is not None:
        picks = picks[: int(max_legs)]
    return {"rules": rules, "picks": picks, "dropped": vetted["dropped"],
            "count": len(picks), "filtered_out": len(candidates or []) - len(filtered),
            "note": "Rebuilt instantly from your rules — the board is "
                    "re-filtered, re-levelled and re-vetted, no data re-fetched."}


# ------------------------------------------------------------------ 9. God Mode for every sport
GODMODE_SPORTS = ("football",) + tuple(superbrain.SPORTS)
# Level caps for sports whose brain has not proved itself yet: ungraded
# brains cap at 6, a small graded record at 8, a proved record at 10.
CAP_UNGRADED = 6
CAP_SMALL_SAMPLE = 8
CAP_PROVED = 10
PROVED_GAMES = 20
PROVED_HIT_PCT = 60.0
SMALL_SAMPLE_GAMES = 5


def godmode_for_sport(sport: str, candidates: list,
                      teacher_status: dict | None = None) -> dict:
    """Levels and X for one sport, through that sport's own brain.

    Football uses the full level scale. Other sports are capped by what
    their brain has actually proved: an ungraded brain caps levels at 6,
    a small graded record at 8, a proved record (20+ games, 60%+) at 10.
    No football-only logic is assumed — two-outcome sports have no draw.
    """
    sport = str(sport or "").lower()
    if sport not in GODMODE_SPORTS:
        return {"sport": sport, "error": f"No God Mode brain for '{sport}'",
                "sports": list(GODMODE_SPORTS), "picks": []}
    brains = {b["sport"]: b for b in superbrain.brains()}
    brain = brains.get(sport)
    if sport == "football":
        cap, cap_reason = CAP_PROVED, "Football uses the full level scale."
        brain_info = {"sport": "football",
                      "note": "Football brains are per-league — see superbrain diagnostics."}
    else:
        brain_info = brain or {"sport": sport, "games": 0, "hit_pct": None,
                               "note": "No graded games yet for this sport's brain."}
        games = int((brain or {}).get("games") or 0)
        hit = (brain or {}).get("hit_pct")
        if games >= PROVED_GAMES and hit is not None and hit >= PROVED_HIT_PCT:
            cap, cap_reason = CAP_PROVED, (f"Brain proved: {hit}% right over "
                                           f"{games} graded games.")
        elif games >= SMALL_SAMPLE_GAMES:
            cap, cap_reason = CAP_SMALL_SAMPLE, (f"Brain has only {games} graded "
                                                f"games — levels capped at 8 until it proves more.")
        else:
            cap, cap_reason = CAP_UNGRADED, (f"Brain ungraded ({games} graded "
                                            f"games) — levels capped at 6, no history to confirm.")
    levelled = []
    for cand in score_candidates([c for c in (candidates or [])
                                  if str(c.get("sport") or "").lower() == sport]):
        if cand["level"] > cap:
            cand = {**cand, "level": cap,
                    "criteria": LEVEL_CRITERIA[cap] + f" Capped at {cap}: {cap_reason}"}
        levelled.append(cand)
    vetted = vet_picks(levelled, teacher_status=teacher_status)
    return {"sport": sport, "brain": brain_info, "level_cap": cap,
            "cap_reason": cap_reason, "picks": vetted["kept"],
            "dropped": vetted["dropped"],
            "note": "Levels and X run through this sport's own brain. "
                    "Football-only logic (draws, goal markets) is never assumed."}


# ------------------------------------------------------------------ 10. Best-odds line shopping
def best_odds(prices) -> dict:
    """Best vs worst price across bookmakers, and the extra return.

    ``prices`` is a dict {bookmaker: decimal odds} or a list of
    {"book", "odds"} rows. Bookmaker names appear only where a real price
    exists; no prices means an honest 'no book prices' state.
    """
    rows = []
    if isinstance(prices, dict):
        items = prices.items()
    elif isinstance(prices, list):
        items = [(r.get("book"), r.get("odds")) for r in prices if isinstance(r, dict)]
    else:
        items = []
    for book, odds in items:
        try:
            odds = float(odds)
        except (TypeError, ValueError):
            continue
        if odds and odds > 1 and book:
            rows.append({"book": str(book), "odds": round(odds, 2)})
    if not rows:
        return {"available": False, "best": None, "worst": None,
                "extra_return_per_unit": None, "extra_return_pct": None,
                "message": "no book prices for this game"}
    best = max(rows, key=lambda r: r["odds"])
    worst = min(rows, key=lambda r: r["odds"])
    return {
        "available": True, "best": best, "worst": worst,
        "books_compared": len(rows),
        "extra_return_per_unit": round(best["odds"] - worst["odds"], 2),
        "extra_return_pct": round(100.0 * (best["odds"] / worst["odds"] - 1), 1),
        "message": (f"Best {best['odds']} at {best['book']} vs worst "
                    f"{worst['odds']} at {worst['book']} — "
                    f"{round(best['odds'] - worst['odds'], 2)} more back per "
                    f"unit staked at the best price."),
    }


# ------------------------------------------------------------------ 11. Streaks
def godmode_streaks(graded_picks: list) -> dict:
    """Hot / cold streaks from graded history only.

    ``graded_picks`` are history records with ``result`` won/lost,
    ``league``, ``market``, ``home``/``away`` and a date (``graded_at``,
    ``locked_at`` or ``date``). A streak is the current run at the end of
    the ordered sequence: positive = consecutive wins (hot), negative =
    consecutive losses (cold).
    """
    rows = [r for r in (graded_picks or []) if r.get("result") in {"won", "lost"}]
    rows.sort(key=lambda r: str(r.get("graded_at") or r.get("locked_at") or r.get("date") or ""))

    def current_streak(seq: list) -> int:
        streak = 0
        for r in reversed(seq):
            if r.get("result") == "won" and streak >= 0:
                streak += 1
            elif r.get("result") == "lost" and streak <= 0:
                streak -= 1
            else:
                break
        return streak

    scopes: dict[str, list] = {}
    for r in rows:
        scopes.setdefault(f"league:{r.get('league') or 'Unknown'}", []).append(r)
        scopes.setdefault(f"market:{r.get('market') or 'Unknown'}", []).append(r)
        for team in (r.get("home"), r.get("away")):
            if team:
                scopes.setdefault(f"team:{team}", []).append(r)
    by_scope = {}
    hot, cold = [], []
    for key, seq in scopes.items():
        streak = current_streak(seq)
        entry = {"scope": key, "streak": streak, "n": len(seq),
                 "type": "hot" if streak >= 2 else "cold" if streak <= -2 else "none"}
        by_scope[key] = entry
        if streak >= 2:
            hot.append(entry)
        elif streak <= -2:
            cold.append(entry)
    hot.sort(key=lambda e: -e["streak"])
    cold.sort(key=lambda e: e["streak"])
    by_league = {k: v for k, v in by_scope.items() if k.startswith("league:")}
    by_market = {k: v for k, v in by_scope.items() if k.startswith("market:")}
    by_team = {k: v for k, v in by_scope.items() if k.startswith("team:")}
    return {"hot": hot, "cold": cold, "by_league": by_league,
            "by_market": by_market, "by_team": by_team,
            "graded_n": len(rows),
            "note": "Streaks come only from graded history. No graded picks "
                    "yet means no streaks — none are invented."}


# ------------------------------------------------------------------ 12. Silent God Mode
def silent_alerts(picks) -> dict:
    """Only Level 10 / GOD MODE X picks produce an alert payload.

    A single pick dict returns {"alert": True/False, ...}. A list returns
    {"alerts": [...], "suppressed": n, "checked": n}. Everything else is
    silent — no noise for ordinary picks.
    """
    def _alert_for(pick: dict) -> dict | None:
        level = pick.get("level")
        if level is None:
            level = score_level(pick)["level"]
        is_x = pick.get("tier") == "GOD MODE X" or pick.get("godmode_x") is True
        if level == 10 or is_x:
            return {"alert": True, "level": int(level),
                    "tier": "GOD MODE X" if is_x else "Level 10",
                    "fixture_id": pick.get("fixture_id"),
                    "selection": pick.get("selection") or pick.get("key"),
                    "home": pick.get("home"), "away": pick.get("away"),
                    "probability": pick.get("probability"),
                    "message": (f"{'GOD MODE X' if is_x else 'Level 10'}: "
                                f"{pick.get('selection') or pick.get('key')} — "
                                f"{pick.get('home')} v {pick.get('away')} "
                                f"at {float(pick.get('probability') or 0):.0%}.")}
        return None

    if isinstance(picks, dict):
        hit = _alert_for(picks)
        if hit:
            return hit
        return {"alert": False,
                "reason": "Not Level 10 and not GOD MODE X — silent by design."}
    alerts = []
    for pick in picks or []:
        hit = _alert_for(pick)
        if hit:
            alerts.append(hit)
    return {"alerts": alerts, "suppressed": len(list(picks or [])) - len(alerts),
            "checked": len(list(picks or []))}
