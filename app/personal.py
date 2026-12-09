"""NEWS / DAILY / PERSONAL layer for RDK BETS.

Pure functions over data the caller supplies, plus small storage-backed
state (follows, pins, paper bankroll, ghost bettors, lineup checks) via
``app.storage`` — the same JSON-on-disk / Postgres-mirror pattern the rest
of the app uses. Nothing here invents a story, a score or a record: every
summary names its source, and anything unknown is labelled as unknown.

Paper only throughout: no real money, no bet-site connection.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone

from app import storage
from app.superbrain import second_opinion as _second_opinion
from app.superbrain import trap_check as _trap_check
from app.zeus import quarter_kelly as _quarter_kelly

UTC = timezone.utc

# ---------------------------------------------------------------- storage
FOLLOWED_FILE = "followed_teams.json"
BANKROLL_FILE = "paper_bankroll.json"
GHOSTS_FILE = "ghost_bettors.json"
LINEUP_CHECKS_FILE = "lineup_checks.json"


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _parse_day(value) -> str | None:
    """'YYYY-MM-DD' for a kick-off / date value, or None."""
    if not value:
        return None
    text = str(value)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


# ---------------------------------------------------------------- 1. news
KIND_MOVES = {
    "injury": ["team strength (attack & defence ratings)", "predicted lineups",
               "expected goals (xG)"],
    "lineup": ["predicted lineups", "team strength", "expected goals (xG)"],
    "manager": ["team motivation & tactics", "form weighting"],
    "transfer": ["team strength (attack & defence ratings)", "predicted lineups"],
    "form": ["form weighting", "expected goals (xG)"],
}


def news_impact(news_item: dict) -> dict:
    """Map one supplied news item's kind to the model inputs it moves.

    Only the item's own title/source/teams are used — nothing is invented.
    """
    item = news_item or {}
    kind = str(item.get("kind") or "").strip().lower()
    moves = KIND_MOVES.get(kind)
    if moves is None:
        return {
            "kind": kind or "unknown",
            "moves": [],
            "note": "Kind not recognised — no model input is moved by this item.",
            "summary": _news_sentence(item, []),
        }
    return {"kind": kind, "moves": list(moves), "summary": _news_sentence(item, moves)}


def _news_sentence(item: dict, moves: list[str]) -> str:
    title = str(item.get("title") or "untitled item").strip()
    source = str(item.get("source") or "unnamed source").strip()
    teams = ", ".join(str(t) for t in (item.get("teams") or []) if t) or "no team named"
    if not moves:
        return f"{source} reports: {title} ({teams}) — kind not recognised, no model input moved."
    return (f"{source} reports: {title} ({teams}) — this moves: "
            + ", ".join(moves) + ".")


def scan_news(news_items) -> dict:
    """Summarise supplied news items per team. No items = no news, never
    an invented story."""
    items = [i for i in (news_items or []) if isinstance(i, dict)]
    if not items:
        return {"status": "no team news available", "count": 0,
                "items": [], "by_team": {},
                "note": "No news items were supplied — nothing is invented here."}
    out_items = []
    by_team: dict[str, list[str]] = {}
    for item in items:
        impact = news_impact(item)
        row = {"title": item.get("title"), "source": item.get("source"),
               "teams": list(item.get("teams") or []), "kind": impact["kind"],
               "moves": impact["moves"], "summary": impact["summary"]}
        out_items.append(row)
        for team in row["teams"]:
            by_team.setdefault(str(team), []).append(impact["summary"])
    return {"status": "ok", "count": len(out_items), "items": out_items,
            "by_team": by_team}


# ---------------------------------------------------------------- 2. daily brief
def daily_brief(fixtures, acca=None, lessons=None) -> dict:
    """Morning brief from real data only: best 5 picks, 3 traps to avoid,
    the acca, overnight changes. Labelled with its generation time."""
    rows = [f for f in (fixtures or []) if isinstance(f, dict)]

    def _conf(f: dict) -> float:
        try:
            return float(f.get("confidence") or 0)
        except (TypeError, ValueError):
            return 0.0

    best = sorted(rows, key=_conf, reverse=True)[:5]
    traps: list[dict] = []
    for f in rows:
        check = _trap_check(_conf(f) / 100.0 if _conf(f) > 1 else _conf(f),
                            f.get("sharp_prob"), f.get("book_odds") or f.get("best_odds"),
                            f.get("fair_odds"))
        if check["trap"]:
            traps.append({"home": f.get("home"), "away": f.get("away"),
                          "pick": f.get("pick"), "confidence": _conf(f),
                          "reason": check["reason"]})
    if len(traps) < 3:
        low = [f for f in sorted(rows, key=_conf)
               if f not in best and _conf(f) < 60
               and not any(t["home"] == f.get("home") and t["away"] == f.get("away") for t in traps)]
        for f in low[: 3 - len(traps)]:
            traps.append({"home": f.get("home"), "away": f.get("away"),
                          "pick": f.get("pick"), "confidence": _conf(f),
                          "reason": f"Low confidence ({_conf(f):.0f}%) — no edge proved, avoid."})
    traps = traps[:3]
    overnight = list(lessons or [])[-5:]
    return {
        "generated_at": _now_iso(),
        "date": _today(),
        "best_picks": [
            {"home": f.get("home"), "away": f.get("away"),
             "league": f.get("league") or f.get("competition_name"),
             "pick": f.get("pick"), "confidence": _conf(f),
             "predicted_score": f.get("predicted_score")}
            for f in best],
        "traps_to_avoid": traps,
        "acca": acca if isinstance(acca, dict) else {"status": "no acca passed the checks"},
        "overnight_changes": [
            {"fixture_id": l.get("fixture_id"), "predicted": l.get("predicted"),
             "actual": l.get("actual"), "reason": l.get("reason"),
             "learned": l.get("learned")}
            for l in overnight if isinstance(l, dict)],
        "overnight_note": ("No overnight changes recorded."
                           if not overnight else f"{len(overnight)} lesson(s) from graded games."),
        "note": "Generated from real fixtures, locks and lessons only. "
                "Paper tracker — no real bets.",
    }


# ---------------------------------------------------------------- 3. paper bankroll
START_BALANCE = 1000.0
STOP_LOSS_DAY_PCT = 0.20
UNIT_GBP = 10.0  # £ per ZEUS quarter-Kelly unit


class PaperBankroll:
    """Pretend £1,000 bankroll, Quarter-Kelly stakes, stop-loss pause after
    losing 20% in one day. Paper only — no real money, no bet-site link."""

    def __init__(self, balance: float = START_BALANCE, bets=None, daily=None):
        self.balance = float(balance)
        self.start = START_BALANCE
        self.bets: list[dict] = list(bets or [])
        self._daily: dict[str, float] = dict(daily or {})

    # -- state ------------------------------------------------------
    def _day_net(self) -> float:
        return self._daily.get(_today(), 0.0)

    @property
    def paused(self) -> bool:
        """Stop-loss: paused once the day's net loss passes 20% of £1,000."""
        return self._day_net() <= -STOP_LOSS_DAY_PCT * self.start

    @property
    def profit(self) -> float:
        return round(self.balance - self.start, 2)

    @property
    def roi_pct(self) -> float | None:
        return round(100.0 * self.profit / self.start, 1)

    def stake(self, prob: float, odds: float | None) -> float:
        """Quarter-Kelly stake in £ (ZEUS units x £10). 0 with no edge."""
        try:
            units = _quarter_kelly(float(prob), float(odds) if odds else None)
        except (TypeError, ValueError):
            return 0.0
        return round(units * UNIT_GBP, 2)

    # -- bets -------------------------------------------------------
    def record_bet(self, fixture_id, selection, prob, odds, stake=None,
                   market=None) -> dict:
        if self.paused:
            return {"accepted": False, "fixture_id": str(fixture_id),
                    "reason": "stop-loss — paused for today after losing 20% "
                              "of the paper bankroll. No more paper bets today."}
        stake = float(stake) if stake is not None else self.stake(prob, odds)
        if stake <= 0:
            return {"accepted": False, "fixture_id": str(fixture_id),
                    "reason": "No Quarter-Kelly edge at that price — stake is £0, bet refused."}
        if stake > self.balance:
            return {"accepted": False, "fixture_id": str(fixture_id),
                    "reason": "Stake is larger than the paper balance — bet refused."}
        bet = {"fixture_id": str(fixture_id), "selection": selection,
               "market": market, "prob": float(prob), "odds": float(odds) if odds else None,
               "stake": round(stake, 2), "status": "pending",
               "placed_at": _now_iso()}
        self.bets.append(bet)
        self.balance = round(self.balance - stake, 2)
        return {"accepted": True, **bet}

    def settle_bet(self, fixture_id, won: bool, selection=None) -> dict:
        for bet in self.bets:
            if (bet["fixture_id"] == str(fixture_id) and bet["status"] == "pending"
                    and (selection is None or bet.get("selection") == selection)):
                stake = float(bet["stake"])
                odds = float(bet.get("odds") or 0)
                returned = round(stake * odds, 2) if won and odds else 0.0
                profit = round(returned - stake, 2)
                bet.update({"status": "won" if won else "lost",
                            "returned": returned, "profit": profit,
                            "settled_at": _now_iso()})
                self.balance = round(self.balance + returned, 2)
                today = _today()
                self._daily[today] = round(self._daily.get(today, 0.0) + profit, 2)
                out = dict(bet)
                if self.paused:
                    out["stop_loss"] = ("stop-loss — paused for today after losing "
                                        "20% of the paper bankroll.")
                return out
        return {"accepted": False, "fixture_id": str(fixture_id),
                "reason": "No pending paper bet for that fixture."}

    # -- reporting / persistence ------------------------------------
    def status(self) -> dict:
        settled = [b for b in self.bets if b["status"] in ("won", "lost")]
        return {"paper_only": True, "balance": round(self.balance, 2),
                "start": self.start, "profit": self.profit, "roi_pct": self.roi_pct,
                "bets_placed": len(self.bets), "bets_settled": len(settled),
                "won": sum(1 for b in settled if b["status"] == "won"),
                "lost": sum(1 for b in settled if b["status"] == "lost"),
                "today_net": round(self._day_net(), 2),
                "paused": self.paused,
                "stop_loss_note": ("Paused for today — daily paper loss passed "
                                   "20% (£200). Paper only; resumes tomorrow.")
                                  if self.paused else None,
                "note": "Paper money only. No real bets are placed and this "
                        "app never connects to a bet site."}

    def to_dict(self) -> dict:
        return {"balance": self.balance, "bets": self.bets, "daily": self._daily}

    @classmethod
    def from_dict(cls, data: dict | None) -> "PaperBankroll":
        data = data or {}
        return cls(balance=data.get("balance", START_BALANCE),
                   bets=data.get("bets"), daily=data.get("daily"))

    def save(self) -> None:
        _write(BANKROLL_FILE, self.to_dict())

    @classmethod
    def load(cls) -> "PaperBankroll":
        return cls.from_dict(_read(BANKROLL_FILE, {}))


# ---------------------------------------------------------------- 4. follows + smart alerts
def follow_team(team: str) -> list[str]:
    followed = _read(FOLLOWED_FILE, [])
    name = str(team or "").strip()
    if name and name.lower() not in [str(t).lower() for t in followed]:
        followed.append(name)
        _write(FOLLOWED_FILE, followed)
    return list(followed)


def unfollow_team(team: str) -> list[str]:
    followed = [t for t in _read(FOLLOWED_FILE, [])
                if str(t).lower() != str(team or "").strip().lower()]
    _write(FOLLOWED_FILE, followed)
    return list(followed)


def followed_teams() -> list[str]:
    return list(_read(FOLLOWED_FILE, []))


ALERT_KINDS = ("lineup_change", "star_out", "sharp_money_move")


def smart_alerts(followed, events) -> list[dict]:
    """Alerts only for lineup changes, a star out, or a sharp money move —
    and only for followed teams/leagues. Everything else stays silent."""
    names = {str(t).strip().lower() for t in (followed or []) if str(t).strip()}
    out = []
    for ev in (events or []):
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("kind") or "").strip().lower()
        if kind not in ALERT_KINDS:
            continue  # silent: not one of the three alert kinds
        team = str(ev.get("team") or "").strip().lower()
        league = str(ev.get("league") or "").strip().lower()
        if team not in names and league not in names:
            continue  # silent: not followed
        labels = {"lineup_change": "Lineup change",
                  "star_out": "Star player out",
                  "sharp_money_move": "Sharp money move"}
        out.append({"kind": kind, "title": labels[kind],
                    "team": ev.get("team"), "league": ev.get("league"),
                    "fixture_id": ev.get("fixture_id"),
                    "body": str(ev.get("detail") or labels[kind]),
                    "at": _now_iso()})
    return out


# ---------------------------------------------------------------- 5. why page
def why_page(game: dict) -> dict:
    """Full plain-English 'why this pick' for one game. Every section says
    when its input is not available — nothing is filled in by guessing."""
    game = game or {}
    home, away = game.get("home") or "?", game.get("away") or "?"
    pick = game.get("pick")
    conf = game.get("confidence")
    lam_h, lam_a = game.get("lambda_home"), game.get("lambda_away")
    form = game.get("form") or {}
    biggest_risk = game.get("biggest_risk")
    model = game.get("model") or "Dixon-Coles Poisson (per-league fit)"
    second = _second_opinion(float(conf) / 100.0 if conf and float(conf) > 1 else float(conf or 0.5),
                             str(pick or f"{home} v {away}"), biggest_risk)
    xg_text = ("No expected-goals figure is available for this game — the "
               "projection below is the model's own team-strength number."
               if lam_h is None or lam_a is None else
               f"{home} project {float(lam_h):.2f} expected goals, {away} "
               f"{float(lam_a):.2f} — a {float(lam_h) + float(lam_a):.2f}-goal game.")
    form_text = ("No recent-form record is available for this game."
                 if not form else
                 f"Recent form — {home}: {form.get('home', 'not recorded')}; "
                 f"{away}: {form.get('away', 'not recorded')}.")
    return {
        "home": home, "away": away,
        "league": game.get("league") or game.get("competition_name"),
        "pick": pick, "confidence": conf,
        "predicted_score": game.get("predicted_score"),
        "model": (f"The pick comes from {model}. It is a probability, not a "
                  f"guarantee — a {conf}% pick still loses about "
                  f"{round(100 - float(conf or 0))} times in 100."
                  if conf is not None else
                  f"The pick comes from {model}. No confidence figure was supplied."),
        "xg": xg_text,
        "form": form_text,
        "risk": (f"Biggest risk: {biggest_risk}."
                 if biggest_risk else
                 "No specific risk is recorded for this game — a late goal, "
                 "a red card or a rotated line-up can still turn it."),
        "second_opinion": second,
        "verdict": game.get("verdict") or "No BET / WATCH / TRAP verdict was supplied.",
    }


# ---------------------------------------------------------------- 6. head-to-head league
def _normalise_record(record) -> dict | None:
    if not isinstance(record, dict):
        return None
    try:
        n = int(record.get("n") or 0)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    if record.get("correct") is not None:
        wins = int(record["correct"])
    elif record.get("result_pct") is not None:
        wins = round(n * float(record["result_pct"]) / 100.0)
    else:
        return None
    if record.get("exact") is not None:
        exact_n = int(record["exact"])
    elif record.get("exact_pct") is not None:
        exact_n = round(n * float(record["exact_pct"]) / 100.0)
    else:
        exact_n = None
    return {"n": n, "wins": wins, "losses": n - wins,
            "result_pct": round(100.0 * wins / n, 1),
            "exact": exact_n,
            "exact_pct": round(100.0 * exact_n / n, 1) if exact_n is not None else None}


def head_to_head_league(rdk_record, book_record, our_record=None) -> dict:
    """Locked, graded records only — RDK vs bookmakers vs Ricardo's BETS.
    Ricardo's BETS numbers are used ONLY if the caller supplies its
    published locked record; otherwise they are reported as unavailable,
    never invented. Losses are shown for all three."""
    rdk = _normalise_record(rdk_record)
    book = _normalise_record(book_record)
    ours = _normalise_record(our_record)
    return {
        "note": "Locked, graded records only. Losses are shown for every side.",
        "rdk_bets": rdk or {"available": False,
                            "note": "No locked RDK record supplied."},
        "bookmakers": book or {"available": False,
                               "note": "No locked bookmaker record supplied."},
        "ricardos_bets": ours or {
            "available": False,
            "note": "Ricardo's BETS record not available in RDK — not invented."},
    }


# ---------------------------------------------------------------- 7. ghost bettors
GHOST_PERSONAS = (
    {"name": "Walters", "rule": "true-price-only",
     "description": "Only backs a pick when its true price beats the book price by 10% or more."},
    {"name": "Safe", "rule": "safe",
     "description": "Only proved markets (Over 1.5 / Double Chance) at 70% or better."},
    {"name": "Value-chaser", "rule": "value",
     "description": "Takes the biggest positive edge (model probability x book price) on the board."},
    {"name": "Trap-player", "rule": "trap",
     "description": "Only plays where the trap detector flags the crowd pick — and fades it."},
    {"name": "Form-only", "rule": "form",
     "description": "Takes the highest-probability pick on the board and ignores the price."},
)
PROVED_MARKET_KEYS = ("o15", "1X", "X2")


def _ghost_state() -> dict:
    state = _read(GHOSTS_FILE, {})
    if not isinstance(state, dict):
        state = {}
    for persona in GHOST_PERSONAS:
        state.setdefault(persona["name"],
                         {"bankroll": START_BALANCE, "bets": [], "won": 0, "lost": 0})
    return state


def ghost_bettors() -> list[dict]:
    """The 5 ghost personas, each with its own pretend £1,000 bankroll."""
    state = _ghost_state()
    return [{**p, "bankroll": float(state[p["name"]]["bankroll"]),
             "bets": len(state[p["name"]]["bets"]),
             "won": state[p["name"]]["won"], "lost": state[p["name"]]["lost"],
             "paper_only": True}
            for p in GHOST_PERSONAS]


def ghost_pick(persona, candidates) -> dict:
    """One pick per persona, by its stated rule, from real candidates only.
    Returns the candidate (or None) with the reason — never an invented pick."""
    name = persona["name"] if isinstance(persona, dict) else str(persona)
    rule = next((p["rule"] for p in GHOST_PERSONAS if p["name"] == name), None)
    if rule is None:
        return {"persona": name, "pick": None, "action": None,
                "reason": f"No ghost bettor called '{name}'."}
    cands = [c for c in (candidates or []) if isinstance(c, dict)]
    if not cands:
        return {"persona": name, "pick": None, "action": None,
                "reason": "No candidates supplied — no pick."}

    def _prob(c):
        try:
            return float(c.get("probability") or 0)
        except (TypeError, ValueError):
            return 0.0

    def _edge(c):
        odds = c.get("book_odds") or c.get("best_odds")
        if not odds:
            return None
        try:
            return _prob(c) * float(odds) - 1.0
        except (TypeError, ValueError):
            return None

    pick, action, reason = None, "back", ""
    if rule == "true-price-only":
        priced = [(c, e) for c in cands for e in [_edge(c)] if e is not None and e >= 0.10]
        if priced:
            pick = max(priced, key=lambda ce: ce[1])[0]
            reason = "True price beats the book price by 10% or more."
    elif rule == "safe":
        ok = [c for c in cands if c.get("key") in PROVED_MARKET_KEYS and _prob(c) >= 0.70]
        if ok:
            pick = max(ok, key=_prob)
            reason = "Proved market (Over 1.5 / Double Chance) at 70% or better."
    elif rule == "value":
        priced = [(c, e) for c in cands for e in [_edge(c)] if e is not None and e > 0]
        if priced:
            pick = max(priced, key=lambda ce: ce[1])[0]
            reason = "Biggest positive edge on the board."
    elif rule == "trap":
        flagged = [c for c in cands
                   if _trap_check(_prob(c), c.get("sharp_prob"),
                                  c.get("book_odds") or c.get("best_odds"),
                                  c.get("fair_odds"))["trap"]]
        if flagged:
            pick = max(flagged, key=_prob)
            action = "fade"
            reason = "Trap detector flagged the crowd pick — fading it."
    elif rule == "form":
        pick = max(cands, key=_prob)
        reason = "Highest-probability pick on the board; price ignored."
    if pick is None:
        return {"persona": name, "pick": None, "action": None,
                "reason": f"No candidate passes the {name} rule today — no pick."}
    return {"persona": name, "pick": pick, "action": action, "reason": reason,
            "paper_only": True}


def ghost_record(persona: str, fixture_id, selection, stake, odds) -> dict:
    state = _ghost_state()
    if persona not in state:
        return {"accepted": False, "reason": f"No ghost bettor called '{persona}'."}
    row = state[persona]
    stake = round(float(stake), 2)
    if stake <= 0 or stake > float(row["bankroll"]):
        return {"accepted": False, "reason": "Stake is £0 or larger than the ghost bankroll."}
    row["bets"].append({"fixture_id": str(fixture_id), "selection": selection,
                        "stake": stake, "odds": float(odds) if odds else None,
                        "status": "pending", "placed_at": _now_iso()})
    row["bankroll"] = round(float(row["bankroll"]) - stake, 2)
    _write(GHOSTS_FILE, state)
    return {"accepted": True, "persona": persona, "stake": stake,
            "bankroll": row["bankroll"]}


def ghost_settle(persona: str, fixture_id, won: bool) -> dict:
    state = _ghost_state()
    row = state.get(persona)
    if row is None:
        return {"accepted": False, "reason": f"No ghost bettor called '{persona}'."}
    for bet in row["bets"]:
        if bet["fixture_id"] == str(fixture_id) and bet["status"] == "pending":
            stake, odds = float(bet["stake"]), float(bet.get("odds") or 0)
            returned = round(stake * odds, 2) if won and odds else 0.0
            bet.update({"status": "won" if won else "lost", "returned": returned,
                        "profit": round(returned - stake, 2), "settled_at": _now_iso()})
            row["bankroll"] = round(float(row["bankroll"]) + returned, 2)
            row["won" if won else "lost"] += 1
            _write(GHOSTS_FILE, state)
            return {"accepted": True, "persona": persona, **bet,
                    "bankroll": row["bankroll"]}
    return {"accepted": False, "reason": "No pending ghost bet for that fixture."}


def ghost_bankrolls() -> list[dict]:
    """Each ghost's paper profit / ROI. Paper only."""
    state = _ghost_state()
    out = []
    for persona in GHOST_PERSONAS:
        row = state[persona["name"]]
        profit = round(float(row["bankroll"]) - START_BALANCE, 2)
        out.append({"persona": persona["name"], "rule": persona["rule"],
                    "bankroll": round(float(row["bankroll"]), 2), "profit": profit,
                    "roi_pct": round(100.0 * profit / START_BALANCE, 1),
                    "bets": len(row["bets"]), "won": row["won"], "lost": row["lost"],
                    "paper_only": True})
    return out


# ---------------------------------------------------------------- 8. predicted lineups
def predicted_lineup(team, history) -> dict:
    """Predicted XI from real past lineups only: most-picked players, minus
    the currently injured. Thin history = 'no lineup data'."""
    rows = [h for h in (history or []) if isinstance(h, dict)]
    lineups = [h for h in rows if isinstance(h.get("players"), list) and h["players"]]
    if len(lineups) < 3:
        return {"team": team, "xi": None,
                "note": f"no lineup data — only {len(lineups)} past lineup(s) "
                        f"for {team}; at least 3 are needed."}
    injured = set()
    for h in lineups:
        for name in (h.get("injured") or []):
            injured.add(str(name))
    # Most recent lineup's injured list is the current one; the union above
    # is the safe reading when history does not date injuries.
    counts: dict[str, int] = {}
    recency: dict[str, int] = {}
    for idx, h in enumerate(reversed(lineups)):  # most recent first
        for name in h["players"]:
            name = str(name)
            counts[name] = counts.get(name, 0) + 1
            recency.setdefault(name, idx)
    eligible = sorted((n for n in counts if n not in injured),
                      key=lambda n: (-counts[n], recency[n]))
    if len(eligible) < 11:
        return {"team": team, "xi": None,
                "note": f"no lineup data — only {len(eligible)} players seen "
                        f"in {team}'s past lineups; 11 are needed for an XI."}
    xi = eligible[:11]
    return {"team": team, "xi": xi, "based_on": len(lineups),
            "injured_out": sorted(injured),
            "note": f"Predicted XI from {len(lineups)} past lineups "
                    f"(most-picked players, injured players left out)."}


def self_check(predicted_xi, real_xi, team=None, fixture_id=None) -> dict:
    """Score a predicted XI against the real one and log the miss."""
    pred = [str(p) for p in (predicted_xi or [])]
    real = [str(p) for p in (real_xi or [])]
    correct = len(set(pred) & set(real))
    missed = [p for p in pred if p not in set(real)]
    out = {"team": team, "fixture_id": fixture_id, "correct": correct,
           "of": 11, "score_pct": round(100.0 * correct / 11, 1),
           "missed": missed, "at": _now_iso()}
    log = _read(LINEUP_CHECKS_FILE, [])
    log.append(out)
    _write(LINEUP_CHECKS_FILE, log[-200:])
    return out


# ---------------------------------------------------------------- 9. personal front page
def personal_frontpage(user_profile, fixtures) -> dict:
    """Reshape the front page from the user's own paper picks and follows.
    No profile = the default order, and it says so."""
    rows = [f for f in (fixtures or []) if isinstance(f, dict)]
    profile = user_profile if isinstance(user_profile, dict) else {}
    teams = [str(t).strip().lower() for t in
             (profile.get("teams") or profile.get("followed_teams") or [])]
    leagues = [str(l).strip().lower() for l in (profile.get("leagues") or [])]
    risk = str(profile.get("risk") or "balanced").strip().lower()
    if not teams and not leagues and not profile.get("risk"):
        return {"personalised": False,
                "note": "No profile yet — showing the default order (kick-off time). "
                        "Follow teams or set a risk style to personalise this page.",
                "fixtures": sorted(rows, key=lambda f: str(f.get("start_time") or ""))}

    def _conf(f):
        try:
            return float(f.get("confidence") or 0)
        except (TypeError, ValueError):
            return 0.0

    kept = rows
    if risk == "safe":
        kept = [f for f in rows
                if f.get("confidence") is None or _conf(f) >= 70]

    def _key(f):
        home = str(f.get("home") or "").lower()
        away = str(f.get("away") or "").lower()
        league = str(f.get("league") or f.get("competition_name") or "").lower()
        team_first = 0 if (home in teams or away in teams) else 1
        league_first = 0 if league in leagues else 1
        conf = -_conf(f) if risk == "high-profit" else 0.0
        return (team_first, league_first, conf, str(f.get("start_time") or ""))

    return {"personalised": True, "risk": risk,
            "order_reason": ("Your followed teams first, then your leagues"
                             + (", highest confidence first" if risk == "high-profit" else
                                ", then kick-off time")
                             + ("; safe style hides picks under 70% confidence."
                                if risk == "safe" else ".")),
            "fixtures": sorted(kept, key=_key)}
