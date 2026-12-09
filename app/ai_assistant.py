"""AI upgrades + AI ANALYSIS for RDK BETS.

Pure functions over the app's own numbers — every sentence is built from
data the caller supplies (a pick's prob/EV, a game's real form/H2H/xG, the
locked accuracy record). Nothing here invents a team, a score, an injury or
a news story, and nothing here changes a locked prediction or a model weight.

Back end only: no UI, no styling, no colours — the app's existing colour
scheme is untouched by this module.

Storage reuses ``app.storage`` (JSON on disk, Postgres mirror when
``DATABASE_URL`` is set). ``_read``/``_write`` are module-level wrappers so
tests can monkeypatch them without touching the disk.
"""

from __future__ import annotations

import hashlib
import math
import random
import re
from datetime import datetime, timezone

from app import accuracy, storage
from app.safe_acca import MAX_LEGS, MIN_PROB, PROVED_MARKETS
from app.superbrain import second_opinion

FEEDBACK_FILE = "ai_feedback.json"
MEMORY_FILE = "ai_memory.json"

# Thumbs inform the coach, never the model. Say so wherever feedback is shown.
THUMBS_NOTE = ("Thumbs inform the coach, not the model — 👍/👎 never change "
               "model weights, only what the coach warns you about.")
COIN_TOSS_NOTE = ("A market landing near 50% is a coin toss: no edge can be "
                  "proved from it, whatever the confidence sounds like.")
GENERAL_LABEL = "general answer, not a prediction"
SIM_LABEL = "a story from the probabilities, not a predicted real score"

# BTTS on the locked record lands ~54-55%: near a coin toss.
COIN_TOSS_MARKETS = {"btts": 0.55, "btts_y": 0.55, "btts_n": 0.55,
                     "over25": 0.55, "ou25": 0.55}

_REASON_PLAIN = {
    "wrongWinner": "called the wrong winner",
    "tooFewGoals": "predicted too few goals",
    "tooManyGoals": "predicted too many goals",
    "oneGoalSplit": "got the winner right but the margin wrong by one goal",
    "cupBlowout": "missed a cup blowout (a big favourite ran away with it)",
    "lateEvent": "a late goal, red card or injury changed the game",
    "injuryLineupMiss": "missed a key injury or lineup change",
    "xgMismatch": "the xG said one thing and the finishing said another",
}

# ---------------------------------------------------------------- helpers


def _read(name, default):
    return storage.read(name, default)


def _write(name, value) -> None:
    storage.write(name, value)


def _pct(p: float | None) -> str:
    if p is None:
        return "unknown"
    return f"{float(p) * 100:.0f}%"


def _num(value, default=None):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _fail_rate(prob: float) -> int:
    return round((1.0 - float(prob)) * 100)


def _norm_thumb(thumb) -> str | None:
    t = str(thumb or "").strip().lower()
    if t in {"up", "👍", "thumbs_up", "like", "+1"}:
        return "up"
    if t in {"down", "👎", "thumbs_down", "dislike", "-1"}:
        return "down"
    return None


# ================================================================ B. AI upgrades
# 1. Voice AI


def voice_answer(text: str) -> dict:
    """Plain-English spoken text + a speech payload. No real TTS audio is
    generated — the payload is labelled 'text response ready for TTS'."""
    spoken = (text or "").strip()
    if not spoken:
        spoken = "I did not hear a question — ask me about a match, a pick, or the acca."
    return {
        "text": spoken,
        "speech": {
            "ssml": f"<speak>{spoken}</speak>",
            "text": spoken,
            "voice": "en-GB",
            "rate": 1.0,
        },
        "label": "text response ready for TTS",
        "audio_generated": False,
        "note": "No audio was produced. The text above is ready for the device's text-to-speech voice.",
    }


_MARKETS = {
    "btts": ("btts", "both teams to score"),
    "both teams to score": ("btts", "both teams to score"),
    "over 2.5": ("over25", "over 2.5 goals"),
    "under 2.5": ("under25", "under 2.5 goals"),
    "over 1.5": ("over15", "over 1.5 goals"),
    "draw": ("draw", "draw"),
    "win": ("1x2", "match result"),
    "winner": ("1x2", "match result"),
    "acca": ("acca", "acca"),
    "accumulator": ("acca", "acca"),
}
_LEAGUES = ("premier league", "la liga", "serie a", "bundesliga", "ligue 1",
            "champions league", "europa league", "nba", "euroleague", "nfl")


def voice_input(transcript: str) -> dict:
    """Parse a spoken question into an intent. Never invents a team: the
    team is only set when two names sit either side of 'v', 'versus' or 'against'."""
    text = (transcript or "").strip()
    low = text.lower()
    intent, team, league, market = "general", None, None, None
    m = re.search(r"(.+?)\s+(?:vs\.?|v\.?|versus|against)\s+(.+)", low)
    if m:
        home_raw = re.sub(r"^(who|which|what)\s+(will\s+|would\s+|does\s+|do\s+)?(win|wins|win\s+the\s+game|win\s+the\s+match)\s+", "", m.group(1).strip())
        home_raw = re.sub(r"^(will|can|does|do|is)\s+", "", home_raw)
        team = f"{home_raw.strip().title()} v {re.sub(r'[?!.]+$', '', m.group(2).strip()).title()}"
        intent = "prediction"
    elif re.search(r"\b(best|top|safest|acca|picks?|tips?)\b", low):
        intent = "best_picks"
    elif re.search(r"\b(accura\w*|how good|hit rate|right)\b", low):
        intent = "accuracy"
    for name in _LEAGUES:
        if name in low:
            league = name.title()
            break
    for phrase, (key, _label) in _MARKETS.items():
        if phrase in low:
            market = key
            break
    return {"intent": intent, "team": team, "league": league, "market": market,
            "transcript": text}


# 2. AI debate


def debate_pick(pick: dict) -> dict:
    """Two paragraphs — FOR and AGAINST — both built from the pick's own
    numbers. The against side uses the real fail rate (1 - prob)."""
    pick = pick or {}
    label = str(pick.get("selection") or pick.get("label") or "this pick")
    prob = _num(pick.get("prob") or pick.get("probability"), 0.5)
    ev = _num(pick.get("ev") or pick.get("edge"))
    risk = pick.get("biggest_risk") or pick.get("risk")
    for_text = (f"FOR {label}: the model gives it {_pct(prob)}, so in 100 "
                f"similar games it lands about {round(prob * 100)} times.")
    if ev is not None:
        for_text += f" Against a real book price the edge is {ev:+.1%}."
    if pick.get("fair_odds") is not None and pick.get("book_odds") is not None:
        for_text += (f" The model's fair price is {pick['fair_odds']}, the "
                     f"book pays {pick['book_odds']}.")
    for_text += " That is the whole case for it: the numbers, not a feeling."
    against_text = second_opinion(prob, label, risk)
    return {
        "selection": label, "prob": round(prob, 4), "fail_rate": _fail_rate(prob),
        "for": for_text, "against": against_text,
        "note": f"The against side uses the real fail rate: {_fail_rate(prob)} in 100.",
    }


# 3. AI researcher


def research_game(game: dict, news_items: list | None) -> dict:
    """One-paragraph summary per game from the supplied news items only.
    Every claim is tagged with its source name. No news item, no claim —
    never invent a news story."""
    game = game or {}
    home, away = game.get("home"), game.get("away")
    items = list(news_items or [])
    if not items:
        return {"home": home, "away": away,
                "summary": "no team news available",
                "claims": [],
                "note": "No news items were supplied for this game, so nothing is claimed about injuries, lineups or form."}
    topics = ("injuries", "lineups", "manager", "transfers", "form")
    claims = []
    for item in items:
        text = str(item.get("text") or "").strip()
        source = str(item.get("source") or "unnamed source")
        topic = str(item.get("topic") or "").strip().lower()
        if topic not in topics:
            topic = "form"
        if text:
            claims.append({"topic": topic, "source": source, "text": text})
    parts = []
    for topic in topics:
        rows = [c for c in claims if c["topic"] == topic]
        if rows:
            parts.append(f"{topic.title()}: " + "; ".join(
                f"{c['text']} (source: {c['source']})" for c in rows))
    return {"home": home, "away": away,
            "summary": " ".join(parts) if parts else "no team news available",
            "claims": claims,
            "note": "Every claim above comes from a supplied news item and names its source."}


# 4. AI coach


def _graded(picks: list | None) -> list[dict]:
    return [p for p in (picks or []) if isinstance(p, dict) and p.get("won") is not None]


def coach_advice(user_picks: list | None, user_style: str | None = None) -> dict:
    """Learn the user's style (safe vs high-profit, leagues trusted) from
    their graded paper picks only. Warns when a market is near a coin toss."""
    graded = _graded(user_picks)
    n = len(graded)
    if n == 0:
        return {"style": user_style or "unknown", "n_graded": 0,
                "advice": ["No graded paper picks yet — the coach learns only from picks that have finished, never from guesses."],
                "warnings": [], "by_market": [], "by_league": []}
    won = sum(1 for p in graded if p.get("won"))
    by_market: dict[str, dict] = {}
    by_league: dict[str, dict] = {}
    confs = []
    for p in graded:
        m = str(p.get("market") or "unknown")
        slot = by_market.setdefault(m, {"n": 0, "won": 0})
        slot["n"] += 1
        slot["won"] += 1 if p.get("won") else 0
        lg = str(p.get("league") or "unknown")
        slot = by_league.setdefault(lg, {"n": 0, "won": 0})
        slot["n"] += 1
        slot["won"] += 1 if p.get("won") else 0
        c = _num(p.get("confidence"))
        if c is not None:
            confs.append(c)
    avg_conf = sum(confs) / len(confs) if confs else None
    style = user_style
    if not style:
        style = "safe" if (avg_conf or 0) >= 0.70 else "high-profit"
    markets = [{"market": k, "n": v["n"], "won": v["won"],
                "hit_pct": round(100 * v["won"] / v["n"], 1) if v["n"] else None}
               for k, v in sorted(by_market.items(), key=lambda kv: -kv[1]["n"])]
    leagues = [{"league": k, "n": v["n"], "won": v["won"],
                "hit_pct": round(100 * v["won"] / v["n"], 1) if v["n"] else None}
               for k, v in sorted(by_league.items(), key=lambda kv: -kv[1]["n"])]
    advice = [f"Your graded paper record is {won} won of {n} ({round(100 * won / n)}%)."]
    best = [m for m in markets if m["n"] >= 3]
    if best:
        top = max(best, key=lambda m: m["hit_pct"])
        advice.append(f"Your best market so far is {top['market']} at {top['hit_pct']}% over {top['n']} graded picks — lean on it.")
    trusted = [lg for lg in leagues if lg["n"] >= 3 and (lg["hit_pct"] or 0) >= 60]
    if trusted:
        advice.append("Leagues you trust most (60%+ over 3+ graded picks): " +
                      ", ".join(f"{lg['league']} ({lg['hit_pct']}%)" for lg in trusted) + ".")
    if style == "safe":
        advice.append("You play safe: keep legs at 70%+ on proved markets (Over 1.5, Double Chance) and keep accas to 2 legs.")
    else:
        advice.append("You chase high profit: that only works with a proved edge — check the edge, not the price, before every pick.")
    warnings = []
    for m in markets:
        key = m["market"].lower()
        if key in COIN_TOSS_MARKETS and m["n"] >= 3 and (m["hit_pct"] or 0) <= 58:
            warnings.append(f"{m['market']} is near a coin toss for you: {m['hit_pct']}% over {m['n']} graded picks. {COIN_TOSS_NOTE}")
    if not warnings:
        for m in markets:
            if m["market"].lower() in COIN_TOSS_MARKETS:
                warnings.append(f"{m['market']} lands about 54% on the locked record. {COIN_TOSS_NOTE}")
    return {"style": style, "n_graded": n, "overall_hit_pct": round(100 * won / n, 1),
            "avg_confidence": round(avg_conf, 1) if avg_conf is not None else None,
            "advice": advice, "warnings": warnings,
            "by_market": markets, "by_league": leagues,
            "note": "Learned only from your graded paper picks. Nothing here changes a model weight."}


# 5. Live AI commentary


def live_commentary(event: dict, game_state: dict | None = None) -> dict:
    """One plain-English line per live event, from the event's real numbers."""
    event = event or {}
    state = game_state or {}
    home = str(event.get("home") or state.get("home") or "the home side")
    away = str(event.get("away") or state.get("away") or "the away side")
    minute = event.get("minute")
    minute_txt = f"{minute}' " if minute is not None else ""
    hg = event.get("home_score", state.get("home_score"))
    ag = event.get("away_score", state.get("away_score"))
    score_txt = f" — {home} {hg}, {away} {ag}" if hg is not None and ag is not None else ""
    kind = str(event.get("type") or event.get("event") or "").lower()
    player = event.get("player") or event.get("scorer")
    team = event.get("team") or ""
    if kind == "goal":
        line = (f"{minute_txt}GOAL — {player or team or 'a scorer'} scores{score_txt}. "
                f"The game's expected-goals picture now says {home} "
                f"{_num(event.get('xg_home', state.get('xg_home')), 0):.2f} xG, {away} "
                f"{_num(event.get('xg_away', state.get('xg_away')), 0):.2f} xG.")
    elif kind == "red_card":
        line = (f"{minute_txt}RED CARD — {player or team} is off{score_txt}. "
                f"Ten men changes the game: the model would re-price this from "
                f"here, not from kick-off.")
    elif kind == "xg_jump":
        line = (f"{minute_txt}Big chance — {team or 'a side'}'s xG jumped to "
                f"{_num(event.get('xg'), 0):.2f}. The chances are coming, even if "
                f"the score has not moved yet{score_txt}.")
    elif kind == "kickoff":
        line = f"Kick-off: {home} v {away}. The model's pre-match picture is set — now the game has to prove it."
    elif kind == "half_time":
        line = f"{minute_txt}Half-time{score_txt}. The model re-prices on what actually happened, not on the pre-match guess."
    elif kind == "full_time":
        line = f"Full-time{score_txt}. This game is now graded against the locked prediction — the record, not the hype, is what counts."
    else:
        line = f"{minute_txt}{str(event.get('type') or 'Update')}{score_txt}."
    return {"minute": minute, "type": kind or "update", "home": home, "away": away,
            "commentary": line}


# 6. Ask-it-anything


_GENERAL = {
    "btts": "BTTS means both teams to score. On the locked record it lands about 54% of the time — close to a coin toss, so it is a weak acca leg.",
    "over 2.5": "Over 2.5 goals means 3 or more goals in the game. On the locked record it lands about 55% — again near a coin toss.",
    "over 1.5": "Over 1.5 goals means 2 or more goals in the game. On the locked record it lands about 79% — one of the two proved markets.",
    "double chance": "Double Chance covers two of the three results — 1X means home win or draw, X2 means away win or draw. It lands about 79% on the locked record.",
    "acca": "An acca links several picks: every leg must land. The Safe Acca here is 2 legs max, every leg 70%+ on a proved market (Over 1.5 or Double Chance).",
    "ev": "EV is expected value: model probability times the book price, minus 1. Above zero the price beats the model's fair price; below zero it does not.",
    "kelly": "Quarter-Kelly sizes a stake from the edge — a quarter of the full Kelly fraction, capped at 2.5 units. It is paper sizing only; no real bets are placed.",
    "how do predictions work": "The model blends 20 signals — Dixon-Coles goals, Elo, form, xG, head-to-head and more — locks the pick before kick-off, then grades it against the real final score.",
}


def ask_anything(question: str) -> dict:
    """General questions in plain English, labelled 'general answer, not a
    prediction'. Prediction questions are routed to the model instead.
    Never says 'I can't' — it answers or says honestly what is not known."""
    q = (question or "").strip()
    low = q.lower()
    if not q:
        return {"kind": "general", "label": GENERAL_LABEL,
                "answer": "Ask me anything — how a market works, what the acca rules are, or a match prediction. What would you like to know?"}
    if re.search(r"\b(who (will )?win|predict|tip|pick for|score (will|prediction)|bet on)\b", low) and re.search(r"\b(vs?\.?|versus|against| v )\b", low):
        return {"kind": "prediction", "label": "prediction question — routed to the model",
                "answer": ("That is a prediction question, so it goes to the model, not to a general answer. "
                           "Ask RDK AI in the chat with the two teams, for example 'Arsenal v Chelsea', "
                           "and it will answer from the locked prediction engine."),
                "routed_to": "model"}
    for phrase, answer in _GENERAL.items():
        if phrase in low:
            return {"kind": "general", "label": GENERAL_LABEL, "answer": answer}
    if "how to" in low or "how do i" in low or "recipe" in low or "cook" in low:
        return {"kind": "general", "label": GENERAL_LABEL,
                "answer": ("I do not have a recipe book or a how-to guide inside this app, so I cannot give you "
                           "steps I have not been given. What I can do is explain anything about the predictions, "
                           "the acca, or a match — ask me about one of those.")}
    return {"kind": "general", "label": GENERAL_LABEL,
            "answer": ("I do not know that — it is outside what this app holds. I can answer anything about "
                       "the predictions, the markets, the acca rules, or a match's numbers. Ask me about one of those.")}


# 7. Thumbs learning


def record_feedback(fixture_id, pick, thumb) -> dict:
    """Store 👍/👎 per pick. Thumbs inform the coach, not the model."""
    norm = _norm_thumb(thumb)
    if norm is None:
        raise ValueError("thumb must be 'up' or 'down' (👍/👎)")
    data = _read(FEEDBACK_FILE, {"feedback": []})
    rows = data.setdefault("feedback", [])
    rows.append({"fixture_id": str(fixture_id), "pick": str(pick),
                 "thumb": norm,
                 "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    _write(FEEDBACK_FILE, data)
    return {"fixture_id": str(fixture_id), "pick": str(pick), "thumb": norm,
            "stored": True, "note": THUMBS_NOTE}


def user_feedback_summary() -> dict:
    """What the user doubts most, from their own thumbs."""
    rows = _read(FEEDBACK_FILE, {"feedback": []}).get("feedback") or []
    by_pick: dict[str, dict] = {}
    for row in rows:
        slot = by_pick.setdefault(str(row.get("pick") or "unknown"), {"up": 0, "down": 0})
        if row.get("thumb") == "down":
            slot["down"] += 1
        elif row.get("thumb") == "up":
            slot["up"] += 1
    doubted = [{"pick": k, "up": v["up"], "down": v["down"]}
               for k, v in sorted(by_pick.items(), key=lambda kv: (-kv[1]["down"], kv[0]))]
    most_doubted = next((d for d in doubted if d["down"] > 0), None)
    return {"total": len(rows), "up": sum(1 for r in rows if r.get("thumb") == "up"),
            "down": sum(1 for r in rows if r.get("thumb") == "down"),
            "by_pick": doubted,
            "most_doubted": most_doubted,
            "note": THUMBS_NOTE}


# 8. Personas — same numbers, different voice


_PERSONAS = {
    "veteran": ("The old hand. Forty years of watching prices, plain talk, no hype. "
                "Trusts the price, not the name on the shirt."),
    "stats_nerd": ("The numbers first. Every claim is a rate from the record, "
                   "and every rate names its sample."),
    "cautious_coach": ("The careful coach. Protects the downside first: what can "
                       "go wrong, and what to skip."),
    "bold_punter": ("The bold one. Same numbers, louder voice — chases the "
                    "upside but never hides the fail rate."),
}


def persona_answer(persona: str, pick: dict) -> dict:
    """Same numbers, different voice. The numbers block is identical across
    personas — that is the guarantee, and it is tested."""
    pick = pick or {}
    label = str(pick.get("selection") or pick.get("label") or "this pick")
    prob = _num(pick.get("prob") or pick.get("probability"), 0.5)
    ev = _num(pick.get("ev") or pick.get("edge"))
    risk = pick.get("biggest_risk") or pick.get("risk") or "one late goal, one red card or one rotated line-up"
    numbers = {"selection": label, "prob": round(prob, 4),
               "fail_rate_pct": _fail_rate(prob),
               "ev": round(ev, 4) if ev is not None else None,
               "fair_odds": round(1 / prob, 2) if prob > 0 else None}
    key = str(persona or "").lower()
    if key not in _PERSONAS:
        raise ValueError(f"unknown persona '{persona}' — use one of: {', '.join(_PERSONAS)}")
    if key == "veteran":
        text = (f"{label} at {_pct(prob)} — I've seen this price a thousand times. "
                f"It lands about {round(prob * 100)} in 100, it fails about {_fail_rate(prob)} in 100. "
                f"The danger is {risk}. Take it only if the price pays you for that risk.")
    elif key == "stats_nerd":
        text = (f"{label}: p = {prob:.2f} (fail rate {_fail_rate(prob)}%), "
                f"fair odds {numbers['fair_odds']}"
                + (f", EV {ev:+.1%} against the book price." if ev is not None else ", no book price, so no EV can be proved.")
                + f" Biggest risk, from the data: {risk}.")
    elif key == "cautious_coach":
        text = (f"Careful now. {label} is {_pct(prob)}, which still means it fails "
                f"about {_fail_rate(prob)} times in 100. The risk is {risk}. "
                f"If that risk worries you, skip it — a skipped pick costs nothing.")
    else:  # bold_punter
        text = (f"{label} at {_pct(prob)} — that's the one to back. Yes, it fails "
                f"about {_fail_rate(prob)} in 100, and the risk is {risk}, but the "
                f"numbers say the upside is real. Go on, but know the fail rate before you do.")
    return {"persona": key, "persona_style": _PERSONAS[key], "numbers": numbers, "text": text}


# 9. Match previews


def match_preview(game: dict) -> dict:
    """One-minute read: form, H2H, key battle, player to watch, risk, pick —
    all from the game's real data. Missing data is labelled missing."""
    game = game or {}
    home = str(game.get("home") or "Home")
    away = str(game.get("away") or "Away")
    league = game.get("league") or "unknown league"
    form_h = game.get("home_form") or "missing"
    form_w = game.get("away_form") or "missing"
    h2h = game.get("h2h") or "missing"
    battle = game.get("key_battle") or "missing"
    player = game.get("player_to_watch") or "missing"
    risk = game.get("biggest_risk") or game.get("risk") or "missing"
    pick = game.get("pick") or game.get("selection") or "missing"
    conf = _num(game.get("confidence") or game.get("prob"))
    score = game.get("predicted_score") or "missing"
    lines = [
        f"{home} v {away} ({league}) — the one-minute read.",
        f"Form: {home} {form_h}; {away} {form_w}.",
        f"Head-to-head: {h2h}.",
        f"Key battle: {battle}.",
        f"Player to watch: {player}.",
        f"Biggest risk: {risk}.",
        f"Pick: {pick}" + (f" at {_pct(conf)}" if conf is not None else "") +
        f", predicted score {score}.",
    ]
    return {"home": home, "away": away, "league": league,
            "read": "\n".join(lines),
            "sections": {"form": f"{home} {form_h}; {away} {form_w}.",
                         "h2h": str(h2h), "key_battle": str(battle),
                         "player_to_watch": str(player), "risk": str(risk),
                         "pick": str(pick),
                         "confidence": conf, "predicted_score": str(score)},
            "note": "Every line comes from this game's own data. Anything marked missing was not in the feed — it is not guessed."}


# 10. Bias spotter


def spot_bias(user_picks: list | None) -> dict:
    """Patterns in the user's own picks, from their graded paper record
    only — favourite team over-picked, chasing after losses — with counts."""
    graded = _graded(user_picks)
    n = len(graded)
    if n == 0:
        return {"n_graded": 0, "patterns": [],
                "note": "No graded paper picks yet — bias can only be spotted from finished picks, never guessed."}
    patterns = []
    by_team: dict[str, int] = {}
    for p in graded:
        for key in ("team", "pick_team", "favourite_team"):
            if p.get(key):
                by_team[str(p[key])] = by_team.get(str(p[key]), 0) + 1
    if by_team:
        team, count = max(by_team.items(), key=lambda kv: kv[1])
        if count >= 3 and count / n >= 0.35:
            patterns.append({"pattern": "favourite_team_overpicked", "team": team,
                             "count": count, "share_pct": round(100 * count / n, 1),
                             "text": f"You picked {team} {count} times out of {n} graded picks "
                                     f"({round(100 * count / n)}%) — that is a favourite-team bias, not a model signal."})
    # Chasing after losses: a pick placed after a loss, with higher confidence than the user's average.
    confs = [_num(p.get("confidence")) for p in graded]
    confs = [c for c in confs if c is not None]
    avg_conf = sum(confs) / len(confs) if confs else None
    chase = 0
    prev_won = None
    for p in graded:
        if prev_won is False:
            c = _num(p.get("confidence"))
            if avg_conf is not None and c is not None and c > avg_conf:
                chase += 1
        prev_won = p.get("won")
    if chase >= 2:
        patterns.append({"pattern": "chasing_after_losses", "count": chase,
                         "text": f"After a loss you raised your confidence above your average "
                                 f"{chase} times — that is chasing, and chasing is how a bad day becomes a bad week."})
    # Market fixation: one market far above the rest.
    by_market: dict[str, int] = {}
    for p in graded:
        m = str(p.get("market") or "unknown")
        by_market[m] = by_market.get(m, 0) + 1
    if by_market:
        market, count = max(by_market.items(), key=lambda kv: kv[1])
        if count >= 4 and count / n >= 0.6:
            patterns.append({"pattern": "market_fixation", "market": market, "count": count,
                             "share_pct": round(100 * count / n, 1),
                             "text": f"{count} of your {n} graded picks were {market} "
                                     f"({round(100 * count / n)}%) — one market, however good, is not a strategy."})
    return {"n_graded": n, "patterns": patterns,
            "note": "Patterns are counted from your graded paper record only."}


# 11. Game simulator in words


def simulate_game(game: dict) -> dict:
    """Minute-by-minute story built from the model's probabilities.
    Deterministic for the same fixture: seeded from the fixture id."""
    game = game or {}
    home = str(game.get("home") or "Home")
    away = str(game.get("away") or "Away")
    fixture_id = str(game.get("fixture_id") or f"{home}-{away}")
    lam_h = _num(game.get("lambda_home") or game.get("xg_home"), 1.3)
    lam_a = _num(game.get("lambda_away") or game.get("xg_away"), 1.1)
    prob_h = _num(game.get("prob_home") or (game.get("probs") or {}).get("home"), 0.4)
    seed = int(hashlib.sha256(fixture_id.encode()).hexdigest()[:8], 16)
    rng = random.Random(seed)
    # Expected goals, split across the 90 minutes by a seeded draw.
    n_home = sum(1 for _ in range(20) if rng.random() < lam_h / 20)
    n_away = sum(1 for _ in range(20) if rng.random() < lam_a / 20)
    home_minutes = sorted(rng.sample(range(3, 91), min(n_home, 88))) if n_home else []
    away_minutes = sorted(rng.sample(range(3, 91), min(n_away, 88))) if n_away else []
    events = [(m, home) for m in home_minutes] + [(m, away) for m in away_minutes]
    events.sort()
    hg = ag = 0
    story = [f"Minute 0: {home} v {away} kicks off. The model expects about "
             f"{lam_h:.1f} goals from {home} and {lam_a:.1f} from {away} — "
             f"{home} to win is {_pct(prob_h)}."]
    for minute, team in events:
        if team == home:
            hg += 1
        else:
            ag += 1
        story.append(f"Minute {minute}: GOAL — {team} scores. {home} {hg}, {away} {ag}.")
    story.append(f"Minute 90: the story ends {home} {hg}, {away} {ag}.")
    return {"home": home, "away": away, "fixture_id": fixture_id,
            "story": "\n".join(story),
            "story_score": f"{hg}-{ag}",
            "label": SIM_LABEL,
            "note": SIM_LABEL + ". The minutes and the score come from the model's goal "
                    "rates with a fixed seed — run it twice and the same story comes out."}


# 12. AI memory


def remember_user_fact(kind: str, value: str) -> dict:
    """Store a user fact — team followed, acca watched, game asked about —
    via app.storage, surfaced when relevant."""
    kind = str(kind or "").strip().lower()
    allowed = {"team_followed", "acca_watched", "game_asked", "league_followed", "note"}
    if kind not in allowed:
        raise ValueError(f"unknown fact kind '{kind}' — use one of: {', '.join(sorted(allowed))}")
    value = str(value or "").strip()
    if not value:
        raise ValueError("value is required")
    data = _read(MEMORY_FILE, {"facts": []})
    facts = data.setdefault("facts", [])
    row = {"kind": kind, "value": value,
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if row["kind"] and not any(f.get("kind") == kind and f.get("value") == value for f in facts):
        facts.append(row)
    _write(MEMORY_FILE, data)
    return {"stored": True, "kind": kind, "value": value}


def recall_user_context() -> dict:
    """What the AI remembers about the user, grouped by kind."""
    facts = _read(MEMORY_FILE, {"facts": []}).get("facts") or []
    grouped: dict[str, list] = {}
    for f in facts:
        grouped.setdefault(str(f.get("kind")), []).append(str(f.get("value")))
    teams = grouped.get("team_followed") or []
    summary = []
    if teams:
        summary.append(f"You follow {', '.join(teams)}.")
    if grouped.get("acca_watched"):
        summary.append(f"Accas you watched: {', '.join(grouped['acca_watched'])}.")
    if grouped.get("game_asked"):
        summary.append(f"Games you asked about: {', '.join(grouped['game_asked'])}.")
    return {"facts": facts, "grouped": grouped,
            "summary": " ".join(summary) if summary else "Nothing remembered yet — follow a team or ask about a game and it will be remembered here.",
            "note": "Surfaced when relevant: the coach and the chat read this before answering."}


# ================================================================ C. AI ANALYSIS
# 13. Per-game AI chat


def game_chat(fixture_id, question: str, game_data: dict | None) -> dict:
    """Answer from that game's actual numbers only. Anything not in the
    game data is answered honestly as not known — never invented."""
    q = (question or "").strip().lower()
    game = game_data or {}
    home = str(game.get("home") or "the home side")
    away = str(game.get("away") or "the away side")
    if not game:
        return {"fixture_id": str(fixture_id),
                "answer": "I have no data for this game, so I cannot answer from its numbers. Ask again once the game is on the board."}
    if re.search(r"\b(btts|both teams)\b", q):
        btts = game.get("btts_pct") or game.get("btts")
        if btts is None:
            return {"fixture_id": str(fixture_id),
                    "answer": f"No BTTS number is stored for {home} v {away} — that is not known, not guessed."}
        return {"fixture_id": str(fixture_id),
                "answer": f"Both teams to score in {home} v {away} is {_pct(_num(btts))} on the model's numbers."}
    if re.search(r"\b(score|predict|result|win)\b", q):
        score = game.get("predicted_score")
        pick = game.get("pick") or game.get("selection")
        conf = _num(game.get("confidence") or game.get("prob"))
        if score is None and pick is None:
            answer = f"No predicted score or pick is stored for {home} v {away} — that is not known, not guessed."
        else:
            answer = (f"{home} v {away}: predicted score {score or 'not set'}"
                      + (f", pick {pick}" if pick else "")
                      + (f" at {_pct(conf)}" if conf is not None else "") + ".")
        return {"fixture_id": str(fixture_id), "answer": answer}
    if "over" in q or "under" in q or "goals" in q:
        over = game.get("over25_pct") or game.get("over25")
        lam_h = _num(game.get("lambda_home"))
        lam_a = _num(game.get("lambda_away"))
        parts = []
        if over is not None:
            parts.append(f"Over 2.5 goals is {_pct(_num(over))}")
        if lam_h is not None and lam_a is not None:
            parts.append(f"expected goals are {lam_h:.2f} for {home} and {lam_a:.2f} for {away}")
        if not parts:
            return {"fixture_id": str(fixture_id),
                    "answer": f"No goals numbers are stored for {home} v {away} — that is not known, not guessed."}
        return {"fixture_id": str(fixture_id), "answer": " ".join(parts) + "."}
    if "form" in q:
        return {"fixture_id": str(fixture_id),
                "answer": f"Form: {home} {game.get('home_form') or 'not known'}; {away} {game.get('away_form') or 'not known'}."}
    if "h2h" in q or "head" in q:
        return {"fixture_id": str(fixture_id),
                "answer": f"Head-to-head: {game.get('h2h') or 'not known for this fixture'}."}
    return {"fixture_id": str(fixture_id),
            "answer": (f"For {home} v {away} I can answer from its numbers: predicted score "
                       f"{game.get('predicted_score') or 'not set'}, pick "
                       f"{game.get('pick') or game.get('selection') or 'not set'}. "
                       f"Ask about the score, BTTS, goals, form or head-to-head.")}


# 14. AI upset finder


def upset_finder(fixtures: list | None) -> dict:
    """Rank games by model-vs-book disagreement, biggest first, with the
    reason. A fixture needs both a model probability and a real book price
    (implied probability) to be ranked — otherwise it is listed as unranked."""
    ranked, unranked = [], []
    for fx in fixtures or []:
        model_p = _num(fx.get("model_prob") or fx.get("prob") or fx.get("probability"))
        book_p = _num(fx.get("book_prob") or fx.get("implied_prob"))
        if book_p is None and fx.get("book_odds"):
            odds = _num(fx.get("book_odds"))
            book_p = 1.0 / odds if odds else None
        label = str(fx.get("selection") or fx.get("pick") or
                    f"{fx.get('home')} v {fx.get('away')}")
        if model_p is None or book_p is None:
            unranked.append({**fx, "reason": "No model probability or no real book price — cannot measure disagreement."})
            continue
        gap = model_p - book_p
        direction = "model higher than the book" if gap > 0 else "book higher than the model"
        ranked.append({**fx, "model_prob": round(model_p, 4), "book_prob": round(book_p, 4),
                       "gap": round(gap, 4), "abs_gap": round(abs(gap), 4),
                       "reason": f"{direction} by {abs(gap):.0%} — the model says {_pct(model_p)}, "
                                 f"the book's price implies {_pct(book_p)}."})
    ranked.sort(key=lambda r: -r["abs_gap"])
    return {"upsets": ranked, "unranked": unranked,
            "note": "Biggest disagreement first. A gap is not a guarantee — it is where the model and the book disagree most."}


# 15. AI player analysis


def player_analysis(player: str, stats: dict | None) -> dict:
    """Form, record vs this team, xG, fitness, and how the game changes if
    he is out. Missing stats are labelled missing, never filled in."""
    stats = stats or {}
    name = str(player or "the player")
    form = stats.get("form") or stats.get("last_5")
    goals = _num(stats.get("goals_last_5"))
    vs_team = stats.get("record_vs_team")
    xg = _num(stats.get("xg") or stats.get("xg_per_90"))
    fitness = stats.get("fitness") or stats.get("status")
    team = stats.get("opponent") or stats.get("vs_team") or "this team"
    lines = [f"{name} — player analysis."]
    lines.append(f"Form: {form if form is not None else 'missing'}"
                 + (f" ({goals:.0f} goals in the last 5)" if goals is not None else ""))
    lines.append(f"Record vs {team}: {vs_team if vs_team is not None else 'missing'}.")
    lines.append(f"xG: {xg:.2f} per 90" if xg is not None else "xG: missing.")
    lines.append(f"Fitness: {fitness if fitness is not None else 'missing'}.")
    share = _num(stats.get("team_goals_share"))
    if share is not None:
        lines.append(f"If he is out: he scores about {_pct(share)} of his team's goals, "
                     f"so the attack loses roughly that share of its threat.")
    elif goals is not None:
        lines.append("If he is out: his recent goals would need replacing — the exact share is missing, so no number is claimed.")
    else:
        lines.append("If he is out: his goal share is missing, so the effect cannot be priced — it is not guessed.")
    return {"player": name, "analysis": "\n".join(lines),
            "fields": {"form": form if form is not None else "missing",
                       "record_vs_team": vs_team if vs_team is not None else "missing",
                       "xg": xg if xg is not None else "missing",
                       "fitness": fitness if fitness is not None else "missing"},
            "note": "Missing stats are labelled missing, never filled in."}


# 16. AI league analysis


def league_analysis(league: str, games: list | None) -> dict:
    """Story of the league this week: hot/cold, goals up/down, xG
    over/under-performance, 3 best picks — all from the supplied games."""
    games = list(games or [])
    league = str(league or "the league")
    if not games:
        return {"league": league, "story": f"No games supplied for {league} this week.",
                "hot": [], "cold": [], "best_picks": [], "goals": {}, "xg": {}}
    # Goals: predicted totals vs a 2.5 baseline, and actual totals where graded.
    pred_totals = []
    actual_totals = []
    for g in games:
        score = str(g.get("predicted_score") or "")
        try:
            h, a = (int(x) for x in score.replace("–", "-").split("-"))
            pred_totals.append(h + a)
        except (ValueError, TypeError):
            pass
        actual = str(g.get("actual_score") or "")
        try:
            h, a = (int(x) for x in actual.replace("–", "-").split("-"))
            actual_totals.append(h + a)
        except (ValueError, TypeError):
            pass
    avg_pred = sum(pred_totals) / len(pred_totals) if pred_totals else None
    avg_actual = sum(actual_totals) / len(actual_totals) if actual_totals else None
    goals = {"avg_predicted_total": round(avg_pred, 2) if avg_pred is not None else None,
             "avg_actual_total": round(avg_actual, 2) if avg_actual is not None else None,
             "verdict": ("goals up" if (avg_actual or avg_pred or 0) > 2.5 else "goals down")
                        if (avg_actual is not None or avg_pred is not None) else "missing"}
    # xG over/under-performance where both xG and actual goals exist.
    xg_rows = []
    for g in games:
        xg = _num(g.get("xg_total"))
        actual = str(g.get("actual_score") or "")
        try:
            h, a = (int(x) for x in actual.replace("–", "-").split("-"))
            if xg is not None:
                xg_rows.append((h + a) - xg)
        except (ValueError, TypeError):
            pass
    xg = {"n": len(xg_rows),
          "avg_overperformance": round(sum(xg_rows) / len(xg_rows), 2) if xg_rows else None,
          "verdict": ("scoring above xG" if sum(xg_rows) / len(xg_rows) > 0.2 else
                      "scoring below xG" if sum(xg_rows) / len(xg_rows) < -0.2 else
                      "scoring in line with xG") if xg_rows else "missing"}
    # Hot/cold from form strings (W counts) where supplied.
    form_rows = []
    for g in games:
        for side in ("home", "away"):
            form = str(g.get(f"{side}_form") or "")
            if form and set(form) <= set("WDL"):
                form_rows.append((str(g.get(side)), form.count("W"), form.count("L")))
    hot = [{"team": t, "wins_last_5": w} for t, w, _l in
           sorted(form_rows, key=lambda r: -r[1])[:3] if w >= 3]
    cold = [{"team": t, "losses_last_5": l} for t, _w, l in
            sorted(form_rows, key=lambda r: -r[2])[:3] if l >= 3]
    best = sorted((g for g in games if _num(g.get("confidence") or g.get("prob")) is not None),
                  key=lambda g: -_num(g.get("confidence") or g.get("prob")))[:3]
    best_picks = [{"fixture": f"{g.get('home')} v {g.get('away')}",
                   "pick": g.get("pick") or g.get("selection"),
                   "confidence": _num(g.get("confidence") or g.get("prob"))} for g in best]
    best_txt = "; ".join(
        "{} — {} ({})".format(p["fixture"], p["pick"], _pct(p["confidence"]))
        for p in best_picks) if best_picks else "No pick clears a confidence bar this week."
    story = (f"{league} this week: {len(games)} games. "
             f"Goals are {goals['verdict']}"
             + (f" (predicted average {avg_pred:.2f} per game)" if avg_pred is not None else "") + ". "
             f"xG: {xg['verdict']}. "
             + (f"Hot: {', '.join(t['team'] for t in hot)}. " if hot else "")
             + (f"Cold: {', '.join(t['team'] for t in cold)}. " if cold else "")
             + f"Best picks: {best_txt}.")
    return {"league": league, "story": story, "hot": hot, "cold": cold,
            "best_picks": best_picks, "goals": goals, "xg": xg}


# 17. AI lessons


def ai_lessons() -> dict:
    """From accuracy.lessons_summary(): one plain-English line per top miss
    pattern + what changed."""
    summary = accuracy.lessons_summary()
    lines = []
    for row in summary.get("top_patterns") or []:
        reason = str(row.get("reason"))
        plain = _REASON_PLAIN.get(reason, reason)
        count = int(row.get("count") or 0)
        lines.append({"reason": reason, "count": count,
                      "line": f"We {plain} {count} time{'s' if count != 1 else ''}.",
                      "what_changed": ("That league's goal rate, home advantage and rho are "
                                       "re-fit on the next refresh, and the same total is not "
                                       "trusted again until the re-fit lands.")})
    return {"total_lessons": summary.get("total", 0),
            "lessons": lines,
            "recent": summary.get("recent") or [],
            "note": "Every lesson comes from a graded game — a locked prediction checked against a real final score."}


# 18. AI acca explainer


def acca_explainer(legs: list | None, candidates: list | None = None) -> dict:
    """One sentence per leg (why it is in, from its real hit rate) + a swap
    suggestion for any weak leg, or 'no swap passes the checks'."""
    legs = list(legs or [])
    explained = []
    swaps = []
    for leg in legs:
        market = str(leg.get("market") or leg.get("key") or "unknown")
        prob = _num(leg.get("probability") or leg.get("prob") or leg.get("hit_rate"))
        hit = _num(leg.get("hit_rate"))
        rate = hit if hit is not None else prob
        selection = str(leg.get("selection") or leg.get("label") or
                        f"{leg.get('home')} v {leg.get('away')}")
        weak = False
        why = ""
        if prob is not None and prob < MIN_PROB:
            weak = True
            why = f"it is only {_pct(prob)} — under the {int(MIN_PROB * 100)}% floor"
        elif market not in PROVED_MARKETS and market not in {"o15", "1X", "X2"}:
            weak = True
            why = f"{market} is not a proved market (Over 1.5 / Double Chance only)"
        if rate is not None:
            sentence = (f"{selection} ({market}) is in because it lands "
                        f"{_pct(rate)} on the record.")
        else:
            sentence = f"{selection} ({market}) is in, but no hit rate is stored for it — that is not known, not guessed."
        if weak:
            sentence += f" WEAK: {why}."
        explained.append({"leg": leg, "sentence": sentence, "weak": weak,
                          "market": market, "prob": prob})
        if weak:
            replacement = None
            for cand in candidates or []:
                if str(cand.get("fixture_id")) == str(leg.get("fixture_id")):
                    continue
                if str(cand.get("key") or cand.get("market")) not in PROVED_MARKETS:
                    continue
                if _num(cand.get("probability") or cand.get("prob"), 0) < MIN_PROB:
                    continue
                replacement = cand
                break
            if replacement is not None:
                swaps.append({"for_fixture": str(leg.get("fixture_id")),
                              "suggestion": (f"Swap it for {replacement.get('selection') or replacement.get('home')} "
                                             f"v {replacement.get('away')} "
                                             f"({replacement.get('key') or replacement.get('market')}) at "
                                             f"{_pct(_num(replacement.get('probability') or replacement.get('prob')))}.")})
            else:
                swaps.append({"for_fixture": str(leg.get("fixture_id")),
                              "suggestion": "no swap passes the checks"})
    combined = 1.0
    for leg in legs:
        p = _num(leg.get("probability") or leg.get("prob"))
        if p is not None:
            combined *= p
    return {"legs": explained, "swaps": swaps,
            "n_legs": len(legs),
            "combined_prob": round(combined, 4) if legs and all(
                _num(l.get("probability") or l.get("prob")) is not None for l in legs) else None,
            "max_legs": MAX_LEGS,
            "note": "Weak legs are named, not hidden. A swap is only suggested if it clears the same 70%+ proved-market checks."}


# ---------------------------------------------------------------- route specs
# The parent wires these into app/main.py. No route is registered here.
# Request/response shapes use the function signatures above; bodies are JSON.

ROUTES = [
    {"method": "POST", "path": "/api/ai/voice-answer", "function": "ai_assistant.voice_answer",
     "request": {"text": "str — plain-English answer text"},
     "response": {"text": "str", "speech": {"ssml": "str", "text": "str", "voice": "en-GB", "rate": 1.0},
                  "label": "'text response ready for TTS'", "audio_generated": "false", "note": "str"}},
    {"method": "POST", "path": "/api/ai/voice-input", "function": "ai_assistant.voice_input",
     "request": {"transcript": "str — spoken question"},
     "response": {"intent": "prediction | best_picks | accuracy | general", "team": "str | null",
                  "league": "str | null", "market": "str | null", "transcript": "str"}},
    {"method": "POST", "path": "/api/ai/debate", "function": "ai_assistant.debate_pick",
     "request": {"pick": {"selection": "str", "prob": "float 0-1", "ev": "float | null", "biggest_risk": "str | null"}},
     "response": {"selection": "str", "prob": "float", "fail_rate": "int (percent)", "for": "str", "against": "str", "note": "str"}},
    {"method": "POST", "path": "/api/ai/research", "function": "ai_assistant.research_game",
     "request": {"game": {"home": "str", "away": "str"}, "news_items": "[{topic, source, text}]"},
     "response": {"home": "str", "away": "str", "summary": "str — 'no team news available' when empty", "claims": "[{topic, source, text}]", "note": "str"}},
    {"method": "POST", "path": "/api/ai/coach", "function": "ai_assistant.coach_advice",
     "request": {"user_picks": "[{market, league, won: bool, confidence}] — graded paper picks only", "user_style": "safe | high-profit | null"},
     "response": {"style": "str", "n_graded": "int", "overall_hit_pct": "float", "avg_confidence": "float | null",
                  "advice": "[str]", "warnings": "[str]", "by_market": "[{market, n, won, hit_pct}]", "by_league": "[{league, n, won, hit_pct}]", "note": "str"}},
    {"method": "POST", "path": "/api/ai/live-commentary", "function": "ai_assistant.live_commentary",
     "request": {"event": {"type": "goal | red_card | xg_jump | kickoff | half_time | full_time", "minute": "int", "team": "str", "player": "str | null", "home_score": "int", "away_score": "int", "xg_home": "float", "xg_away": "float"}, "game_state": "{home, away, home_score, away_score, xg_home, xg_away}"},
     "response": {"minute": "int | null", "type": "str", "home": "str", "away": "str", "commentary": "str"}},
    {"method": "POST", "path": "/api/ai/ask", "function": "ai_assistant.ask_anything",
     "request": {"question": "str"},
     "response": {"kind": "general | prediction", "label": "str — 'general answer, not a prediction' for general questions", "answer": "str", "routed_to": "'model' (prediction questions only)"}},
    {"method": "POST", "path": "/api/ai/feedback", "function": "ai_assistant.record_feedback",
     "request": {"fixture_id": "str", "pick": "str", "thumb": "up | down (👍/👎)"},
     "response": {"fixture_id": "str", "pick": "str", "thumb": "up | down", "stored": "bool", "note": "str — thumbs inform the coach, not the model"}},
    {"method": "GET", "path": "/api/ai/feedback/summary", "function": "ai_assistant.user_feedback_summary",
     "request": None,
     "response": {"total": "int", "up": "int", "down": "int", "by_pick": "[{pick, up, down}]", "most_doubted": "{pick, up, down} | null", "note": "str"}},
    {"method": "POST", "path": "/api/ai/persona", "function": "ai_assistant.persona_answer",
     "request": {"persona": "veteran | stats_nerd | cautious_coach | bold_punter", "pick": {"selection": "str", "prob": "float 0-1", "ev": "float | null", "biggest_risk": "str | null"}},
     "response": {"persona": "str", "persona_style": "str", "numbers": {"selection": "str", "prob": "float", "fail_rate_pct": "int", "ev": "float | null", "fair_odds": "float"}, "text": "str"}},
    {"method": "POST", "path": "/api/ai/match-preview", "function": "ai_assistant.match_preview",
     "request": {"game": {"home": "str", "away": "str", "league": "str", "home_form": "str", "away_form": "str", "h2h": "str", "key_battle": "str", "player_to_watch": "str", "biggest_risk": "str", "pick": "str", "confidence": "float", "predicted_score": "str"}},
     "response": {"home": "str", "away": "str", "league": "str", "read": "str (one-minute read)", "sections": "{form, h2h, key_battle, player_to_watch, risk, pick, confidence, predicted_score}", "note": "str"}},
    {"method": "POST", "path": "/api/ai/bias", "function": "ai_assistant.spot_bias",
     "request": {"user_picks": "[{team, market, league, won: bool, confidence}] — graded paper picks only"},
     "response": {"n_graded": "int", "patterns": "[{pattern, count, text, ...}]", "note": "str"}},
    {"method": "POST", "path": "/api/ai/simulate", "function": "ai_assistant.simulate_game",
     "request": {"game": {"home": "str", "away": "str", "fixture_id": "str", "lambda_home": "float", "lambda_away": "float", "prob_home": "float"}},
     "response": {"home": "str", "away": "str", "fixture_id": "str", "story": "str (minute-by-minute)", "story_score": "str", "label": "'a story from the probabilities, not a predicted real score'", "note": "str"}},
    {"method": "POST", "path": "/api/ai/memory", "function": "ai_assistant.remember_user_fact",
     "request": {"kind": "team_followed | acca_watched | game_asked | league_followed | note", "value": "str"},
     "response": {"stored": "bool", "kind": "str", "value": "str"}},
    {"method": "GET", "path": "/api/ai/memory", "function": "ai_assistant.recall_user_context",
     "request": None,
     "response": {"facts": "[{kind, value, at}]", "grouped": "{kind: [values]}", "summary": "str", "note": "str"}},
    {"method": "POST", "path": "/api/ai/game-chat", "function": "ai_assistant.game_chat",
     "request": {"fixture_id": "str", "question": "str", "game_data": "{home, away, predicted_score, pick, confidence, btts_pct, over25_pct, lambda_home, lambda_away, home_form, away_form, h2h}"},
     "response": {"fixture_id": "str", "answer": "str — from that game's numbers only"}},
    {"method": "POST", "path": "/api/ai/upset-finder", "function": "ai_assistant.upset_finder",
     "request": {"fixtures": "[{fixture_id, home, away, selection, model_prob, book_prob | book_odds}]"},
     "response": {"upsets": "[{...fixture, model_prob, book_prob, gap, abs_gap, reason}] — biggest disagreement first", "unranked": "[{...fixture, reason}]", "note": "str"}},
    {"method": "POST", "path": "/api/ai/player-analysis", "function": "ai_assistant.player_analysis",
     "request": {"player": "str", "stats": {"form": "str", "goals_last_5": "int", "record_vs_team": "str", "opponent": "str", "xg": "float", "fitness": "str", "team_goals_share": "float 0-1"}},
     "response": {"player": "str", "analysis": "str", "fields": "{form, record_vs_team, xg, fitness} — 'missing' where absent", "note": "str"}},
    {"method": "POST", "path": "/api/ai/league-analysis", "function": "ai_assistant.league_analysis",
     "request": {"league": "str", "games": "[{home, away, predicted_score, actual_score, xg_total, home_form, away_form, pick, confidence}]"},
     "response": {"league": "str", "story": "str", "hot": "[{team, wins_last_5}]", "cold": "[{team, losses_last_5}]", "best_picks": "[{fixture, pick, confidence}] (max 3)", "goals": "{avg_predicted_total, avg_actual_total, verdict}", "xg": "{n, avg_overperformance, verdict}"}},
    {"method": "GET", "path": "/api/ai/lessons", "function": "ai_assistant.ai_lessons",
     "request": None,
     "response": {"total_lessons": "int", "lessons": "[{reason, count, line, what_changed}]", "recent": "[lesson rows]", "note": "str"}},
    {"method": "POST", "path": "/api/ai/acca-explainer", "function": "ai_assistant.acca_explainer",
     "request": {"legs": "[{fixture_id, selection, market | key, probability, hit_rate}]", "candidates": "[{fixture_id, key, probability, selection}] | null — swap pool"},
     "response": {"legs": "[{leg, sentence, weak, market, prob}]", "swaps": "[{for_fixture, suggestion}] — 'no swap passes the checks' when none qualifies", "n_legs": "int", "combined_prob": "float | null", "max_legs": 2, "note": "str"}},
]
