"""Ask RDK AI: answers grounded in the app's own live predictions.

The facts always come from the prediction engine. A free, no-key LLM
(Pollinations' OpenAI-compatible endpoint) may rephrase them conversationally;
if it is slow or down, the rule-based answer is returned unchanged.

CHAT_STYLE — how RDK AI communicates (Ricardo asked for "a full
communication like I do with you", i.e. like Muse talks to him):
- Natural, warm, plain British English — not robotic, not a list of numbers
  with no sentences. Short when the answer is short, deeper when the
  question needs it. Contractions, varied sentences, like a person texting.
- It remembers the user: his name is Ricardo, his teams and leagues (from
  ``app.ai_assistant`` memory), what he asked before in this conversation,
  and what he likes (safe vs high-profit). It brings that up naturally —
  "you asked about Sevilla last time, same risk today" — never as a lecture.
- It asks follow-up questions when that helps, and offers the next useful
  step ("want me to build tonight's acca from that?") instead of stopping.
- It listens and reacts: if Ricardo says "no", it stops and does not push;
  if he says "what else?", it gives more ideas; if he corrects it, it
  remembers the correction (stored as a note in AI memory) and says so.
- It is honest about what it does not know, and about accuracy — never
  invents a score, a price or a result, never claims a guarantee, and says
  plainly when data is missing.
- It can talk about anything (football, food, travel, life) while keeping
  predictions honest and separate: predictions come from the locked model,
  general chat is general chat, and the two are never mixed up.
- It speaks with a voice too (text-to-speech ready payload on every reply),
  and understands voice input where the browser allows it, with an honest
  message where it does not.

Speed rules (why the chat felt broken before): the old code called the
remote LLM on *every* message with a 14-second timeout, and re-computed
the whole God Mode pick list on every message, so a simple "best picks"
could sit silent for ~19 seconds. Now: factual lists and no-data answers
never wait on the LLM, the LLM has a 5-second cap, and God Mode picks and
value rows are cached for 60 seconds. A reply is instant when the facts
are already in hand.
"""

from __future__ import annotations

import logging
import re
import time

import httpx

from app.godmode import building, candidates, god_mode
from app.rdk_ai.runtime import RDK

log = logging.getLogger("rdk.chat")
LLM_URL = "https://text.pollinations.ai/openai"
LLM_TIMEOUT = 5.0
USER_NAME = "Ricardo"
SYSTEM = (
    "You are RDK AI inside the RDK BETS app, talking to Ricardo. Answer in "
    "2-5 short sentences of plain British English, friendly and direct, like "
    "a person texting — contractions, varied sentences, no robot voice. "
    "Use ONLY the facts given in FACTS: never invent teams, odds, injuries "
    "or numbers. Probabilities are estimates, never guarantees; never promise "
    "wins. If the facts are empty, say you could not find that match and "
    "suggest the Predict tab. Do not use markdown tables. Mention 18+ and "
    "gambling responsibly only if the user asks about staking or betting money."
)
VS = re.compile(r"(.+?)\s+(?:vs\.?|v\.?|versus|against|-)\s+(.+)", re.I)
FILLER = re.compile(r"^(who|which|what)\b.*?\b(win|wins|winning|between)\b\s*|^(predict|tip|tips for|odds for|chances? (for|of))\s+", re.I)

# ---------------------------------------------------------------- CHAT_STYLE
CHAT_STYLE = {
    "name": "Ricardo",
    "voice": "warm, plain British English; contractions; short when the answer is short, deeper when it needs it",
    "memory": "remembers his teams, leagues, style (safe vs high-profit) and corrections from AI memory, and brings them up naturally",
    "follow_ups": "asks a follow-up question or offers the next useful step instead of stopping",
    "listening": "'no' stops the offer without pushing; 'what else?' gives more; a correction is stored and acknowledged",
    "honesty": "never invents a score, price or result; never guarantees; says plainly when data is missing",
    "general_chat": "can talk about anything, but predictions come from the locked model and general chat is labelled general — never mixed up",
    "voice": "every reply ships a text-to-speech-ready payload; voice input works where the browser allows it, with an honest message where it does not",
}

_FOLLOWUP_GENERIC = ["Best 70% picks today", "Any value bets?", "How accurate are you?"]
_NO_PATTERN = re.compile(r"^\s*(no|nope|nah|not really|no thanks|leave it|stop)\b", re.I)
_WHAT_ELSE = re.compile(r"\b(what else|anything else|any more|more picks|more ideas)\b", re.I)
_CORRECTION = re.compile(
    r"^\s*(?:no,?\s+)?(?:i meant|it'?s|it is|that'?s wrong|you got .*? wrong|actually(,| it'?s| it was)?)\s*[:\-]?\s*(.+)$", re.I)
_GREETING = re.compile(r"^\s*(hi|hello|hey|morning|afternoon|evening)\b", re.I)

# God Mode picks / value rows are re-computed from the whole board, so cache
# them briefly: a chat question 10 seconds after the last one must not pay
# for a full re-scan. 60 seconds keeps answers fresh and fast.
_PICKS_CACHE: dict = {"at": 0.0, "threshold": None, "picks": []}
_VALUE_CACHE: dict = {"at": 0.0, "rows": []}
_CACHE_TTL = 60.0


def _god_picks(hub, threshold: float) -> list:
    now = time.monotonic()
    if _PICKS_CACHE["threshold"] == threshold and now - _PICKS_CACHE["at"] < _CACHE_TTL:
        return _PICKS_CACHE["picks"]
    picks = god_mode(hub, threshold)["picks"]
    _PICKS_CACHE.update({"at": now, "threshold": threshold, "picks": picks})
    return picks


def _value_rows(hub) -> list:
    now = time.monotonic()
    if now - _VALUE_CACHE["at"] < _CACHE_TTL:
        return _VALUE_CACHE["rows"]
    rows = [c for c in candidates(hub, wait=False) if c.get("edge") and c["edge"] >= 0.05][:5]
    _VALUE_CACHE.update({"at": now, "rows": rows})
    return rows


def _pct(p: float) -> str:
    return f"{p * 100:.0f}%"


def _find_match(hub, text: str):
    text = re.sub(r"[?!.]+$", "", text.strip())
    text = FILLER.sub("", text)
    m = VS.search(text)
    if not m:
        return None
    home = re.sub(r"^(will|can|does|do|is)\s+", "", m.group(1).strip(), flags=re.I)
    home = re.sub(r"^(the\s+)", "", home, flags=re.I)
    away = re.sub(r"\b(tonight|today|tomorrow|this weekend|game|match|fight)\b", "", m.group(2), flags=re.I).strip()
    order = ["football", "basketball", "american_football", "ice_hockey", "baseball", "tennis", "boxing", "mma", "cricket"]
    for sid in order:
        sport = hub.get(sid)
        if sport is None:
            continue
        try:
            return sport.predict(home=home, away=away)
        except Exception:  # noqa: BLE001
            continue
    return None


def _find_team_fixture(hub, text: str):
    """One team named, no opponent: find the *only* fixture in the loaded
    board that team is playing, and predict that. Ambiguous (two fixtures)
    or none → None, so the chat asks for both teams instead of guessing."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'’\-]{3,}", text.lower())
             if w not in {"will", "win", "wins", "tonight", "today", "tomorrow", "match", "game", "play", "playing", "what", "about", "does", "chance", "predict", "score"}]
    if not words:
        return None
    try:
        sports = hub.snapshot()
    except Exception:  # noqa: BLE001
        return None
    found = []
    for sid, sport in (sports or {}).items():
        try:
            fixtures = sport.fixtures_public(None, 30)
        except Exception:  # noqa: BLE001
            continue
        for fx in fixtures or []:
            home = str(fx.get("home") or "")
            away = str(fx.get("away") or "")
            if any(w in home.lower() or w in away.lower() for w in words):
                found.append((sid, home, away))
    if len(found) != 1:
        return None
    sid, home, away = found[0]
    sport = hub.get(sid)
    if sport is None:
        return None
    try:
        return sport.predict(home=home, away=away)
    except Exception:  # noqa: BLE001
        return None


def _fixture_from_history(history: list | None):
    """The last 'Team v Team' mentioned in the conversation, so follow-ups
    like 'why?' or 'what about BTTS?' know which game is meant."""
    for turn in reversed(history or []):
        content = str(turn.get("content") or "")
        m = VS.search(content)
        if m:
            return content
    return None


def _remember_correction(text: str) -> bool:
    """Store a user correction in AI memory so it is remembered next time.
    Never crashes the chat if storage is unavailable."""
    try:
        from app import ai_assistant

        ai_assistant.remember_user_fact("note", f"Correction from Ricardo: {text.strip()[:200]}")
        return True
    except Exception:  # noqa: BLE001
        return False


def _recall_user() -> str:
    """One natural line about what is remembered of Ricardo, or ''."""
    try:
        from app import ai_assistant

        summary = ai_assistant.recall_user_context().get("summary") or ""
        if summary.startswith("Nothing remembered"):
            return ""
        return summary
    except Exception:  # noqa: BLE001
        return ""


def _describe(pred: dict) -> str:
    raw_outs = pred.get("outcomes", [])
    # Outcomes arrive either as a list of {label, probability} (sport.predict)
    # or as a {key: probability} map (the summarised game shape) — read both.
    if isinstance(raw_outs, dict):
        outs = [{"label": k, "probability": v} for k, v in raw_outs.items()]
    else:
        outs = list(raw_outs or [])
    outs = sorted(outs, key=lambda o: -o["probability"])
    parts = [f"{o['label']} {_pct(o['probability'])}" for o in outs]
    text = f"{pred['home']} v {pred['away']} ({pred.get('competition_name') or pred.get('sport_name') or pred.get('league') or 'unknown competition'}): " + ", ".join(parts) + "."
    if outs:
        lead = outs[0]
        text += f" Most likely: {lead['label']} at {_pct(lead['probability'])}."
    scores = pred.get("most_likely_scores") or []
    if scores:
        text += " Likeliest scores: " + ", ".join(f"{s['label']} ({_pct(s['probability'])})" for s in scores[:3]) + "."
    elif pred.get("predicted_score"):
        text += f" Predicted score: {pred['predicted_score']}."
    for market in pred.get("markets") or []:
        if market["key"] in {"ou25", "btts"}:
            sel = max(market["selections"], key=lambda s: s["probability"])
            text += f" {market['label']}: {sel['label']} {_pct(sel['probability'])}."
    factors = (pred.get("analysis") or {}).get("key_factors") or []
    if factors:
        text += " Why: " + " ".join(factors[:2])
    return text


def _btts_line(pred: dict) -> str:
    for market in pred.get("markets") or []:
        if market["key"] == "btts":
            sel = max(market["selections"], key=lambda s: s["probability"])
            return (f"Both teams to score in {pred['home']} v {pred['away']} is "
                    f"{sel['label']} at {_pct(sel['probability'])} — and remember, BTTS lands "
                    f"about 54% on the locked record, so it's close to a coin toss.")
    return (f"No BTTS number is stored for {pred['home']} v {pred['away']} — "
            "that's not known, not guessed.")


def _goals_line(pred: dict) -> str:
    for market in pred.get("markets") or []:
        if market["key"] == "ou25":
            sel = max(market["selections"], key=lambda s: s["probability"])
            return f"Over/Under 2.5 in {pred['home']} v {pred['away']}: {sel['label']} at {_pct(sel['probability'])}."
    expected = pred.get("expected") or {}
    if expected.get("home") is not None and expected.get("away") is not None:
        return (f"Expected goals in {pred['home']} v {pred['away']}: "
                f"{expected['home']:.2f} for {pred['home']}, {expected['away']:.2f} for {pred['away']}.")
    return (f"No goals numbers are stored for {pred['home']} v {pred['away']} — "
            "that's not known, not guessed.")


def _safe_acca_line(hub) -> str:
    from app.safe_acca import MAX_LEGS, MIN_PROB, PROVED_MARKETS, safe_acca

    cands = candidates(hub, wait=False)
    acca = safe_acca(cands)
    legs = acca.get("legs") or []
    if not legs:
        return ("No Safe Acca today — fewer than 2 legs clear 70% on a proved "
                "market (Over 1.5 or Double Chance). I'd rather tell you that than force one.")
    lines = [f"{leg.get('selection')} — {leg.get('home')} v {leg.get('away')} ({_pct(leg.get('probability') or 0)})"
             for leg in legs[:MAX_LEGS]]
    combined = acca.get("combined_prob")
    text = "Here's tonight's Safe Acca, 2 legs max, every leg 70%+:\n" + "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
    if combined is not None:
        text += f"\nTogether that's about {_pct(combined)} on the model's numbers — likely, not certain."
    return text


def _resolve_prediction(hub, context: dict | None, history: list | None):
    """The game this turn is about: explicit context first (the fixture the
    user is looking at), then the last fixture mentioned in the chat."""
    if context and context.get("prediction"):
        return context["prediction"]
    if context and context.get("home") and context.get("away"):
        try:
            return _find_match(hub, f"{context['home']} v {context['away']}")
        except Exception:  # noqa: BLE001
            return None
    mentioned = _fixture_from_history(history)
    if mentioned:
        return _find_match(hub, mentioned)
    return None


def rule_answer(hub, message: str, context: dict | None = None, history: list | None = None) -> tuple[str, dict]:
    text = (message or "").strip()
    low = text.lower()
    data: dict = {}
    if not text:
        return "Ask me about a match, like “Arsenal v Chelsea”, or say “best 70% picks today”.", data

    # --- Listening: a correction is stored and acknowledged. (Checked
    # before the "no" rule: "No, I meant Arsenal v Chelsea" is a
    # correction, not a refusal.) --------------------------------------
    corr = _CORRECTION.match(text)
    if corr and len(corr.group(2)) > 2:
        corrected = corr.group(2).strip()
        stored = _remember_correction(text)
        pred = _find_match(hub, corrected)
        if pred:
            data["prediction"] = pred
            note = " I'll remember that." if stored else ""
            return f"Got it — thanks for correcting me.{note} " + _describe(pred), data
        return ("Got it — thanks for correcting me."
                + (" I'll remember that." if stored else "")
                + f" I still can't match “{corrected}” to a fixture, though — try both team names, like “Arsenal v Chelsea”.", data)

    # --- Listening: "no" stops an offer, without pushing. ----------------
    if _NO_PATTERN.match(low) and history:
        data["stopped"] = True
        return "No problem — I'll leave it there. Just ask when you want something.", data

    # --- Listening: "what else?" gives more, not the same list again. ----
    if _WHAT_ELSE.search(low):
        picks = _god_picks(hub, 0.70)
        extra = picks[5:10]
        if extra:
            lines = [f"{i + 1}. {p['selection']} — {p['home']} v {p['away']} ({_pct(p['probability'])}, {p['market']})"
                     for i, p in enumerate(extra)]
            return ("Here's a few more, just under the top five:\n" + "\n".join(lines)
                    + "\nWant me to build tonight's acca from the strongest of these?", data)
        return ("That's the strongest of the lot right now — nothing else clears "
                "70% at the moment. Want me to check the value bets instead?", data)

    # --- Follow-ups about the game already being discussed. ---------------
    pred = _resolve_prediction(hub, context, history)
    if pred and re.search(r"\b(why|explain|reason)\b", low):
        data["prediction"] = pred
        return "Here's the reasoning: " + _describe(pred), data
    if pred and re.search(r"\b(btts|both teams)\b", low):
        data["prediction"] = pred
        return _btts_line(pred), data
    if pred and re.search(r"\b(over|under|goals|total)\b", low):
        data["prediction"] = pred
        return _goals_line(pred), data
    if pred and re.search(r"\b(score|result|who wins|who will win)\b", low):
        data["prediction"] = pred
        return _describe(pred), data
    if re.search(r"\b(acca|accumulator)\b", low) and not VS.search(low):
        data["acca"] = True
        return _safe_acca_line(hub), data

    if re.search(r"\b(best|top|safest|god ?mode|banker|picks?|tips?)\b", low) and not VS.search(low):
        threshold = 0.75 if "75" in low else 0.8 if "80" in low else 0.70
        sport = next((s for s in ("football", "basketball", "tennis", "hockey", "baseball", "nfl") if s in low), None)
        picks = _god_picks(hub, threshold)
        if sport:
            key = {"hockey": "ice_hockey", "nfl": "american_football"}.get(sport, sport)
            picks = [p for p in picks if p["sport"] == key]
        if "today" in low or "tonight" in low:
            from datetime import datetime, timezone
            today = datetime.now(timezone.utc).date().isoformat()
            picks = [p for p in picks if (p.get("start_time") or "")[:10] == today] or picks
        picks = picks[:5]
        data["picks"] = picks
        if not picks and building():
            return "I'm still working through this week's fixtures after a restart. Ask again in a minute or two.", data
        if not picks:
            return f"I can't see any picks at {_pct(threshold)} or higher in the next week right now. Try a lower threshold in God Mode.", data
        lines = [f"{i + 1}. {p['selection']} — {p['home']} v {p['away']} ({_pct(p['probability'])}, {p['market']})" for i, p in enumerate(picks)]
        return ("Here are the strongest high-confidence picks I can see. They are likely, not certain: "
                "roughly 1 in 4 to 1 in 5 picks at this level still lose.\n" + "\n".join(lines)
                + "\nWant me to build tonight's acca from the strongest of these?", data)
    if re.search(r"\b(value|edge)\b", low):
        rows = _value_rows(hub)
        data["value"] = rows
        if not rows:
            return "No value bets with a 5%+ edge right now. Prices move, so check the Value tab later.", data
        return "Biggest edges against the best available price:\n" + "\n".join(
            f"• {r['selection']} ({r['home']} v {r['away']}) — model {_pct(r['probability'])} at {r['best_odds'] or r['book_odds']}, edge {_pct(r['edge'])}" for r in rows), data
    if re.search(r"\b(accuracy|trained|how good|hit rate|backtest)\b", low):
        s = RDK.summary()
        fb = (s["sports"].get("football") or {}).get("report", {})
        r = fb.get("result", {})
        return (f"RDK AI was trained on {s['total_matches']:,} matches since 2010. On the held-out 2025/26 football season it picked "
                f"{_pct(r.get('accuracy', 0))} of results correctly overall, and {_pct(r.get('hit_rate_70') or 0)} of picks it rated 70% or higher "
                f"({r.get('picks_70', 0)} picks). That is about the same as the bookmakers' closing prices, not better."), data
    pred = _find_match(hub, text) or _find_team_fixture(hub, text)
    if pred:
        data["prediction"] = pred
        return _describe(pred), data
    # --- General chat: anything else, labelled general, never mixed up
    # with a prediction. Honest when it is outside what the app holds.
    try:
        from app import ai_assistant

        general = ai_assistant.ask_anything(text)
        if general.get("kind") == "general" and not str(general.get("answer", "")).startswith("I do not know"):
            data["kind"] = "general"
            data["label"] = general.get("label")
            return general["answer"], data
    except Exception:  # noqa: BLE001
        pass
    return ("I couldn't match that to a fixture. Try “Team A v Team B” (for example “Liverpool v Everton” or “Lakers v Celtics”), "
            "“best 70% picks today”, “value bets”, or “how accurate are you?”."), data


def _llm(message: str, facts: str, history: list[dict]) -> str | None:
    messages = [{"role": "system", "content": SYSTEM}]
    for turn in (history or [])[-6:]:
        role = "assistant" if turn.get("role") == "assistant" else "user"
        messages.append({"role": role, "content": str(turn.get("content", ""))[:600]})
    messages.append({"role": "user", "content": f"QUESTION: {message}\n\nFACTS:\n{facts}"})
    try:
        response = httpx.post(LLM_URL, json={"model": "openai", "messages": messages, "private": True, "referrer": "rdk-bets"},
                              timeout=LLM_TIMEOUT, headers={"User-Agent": "RDK-BETS/1.0"})
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"].strip()
        if not content or len(content) > 2000:
            return None
        return content
    except Exception as exc:  # noqa: BLE001
        log.info("LLM unavailable, using rule-based answer: %s", exc)
        return None


_OVERCLAIM = re.compile(r"\b(guaranteed (win|winner|profit)|sure thing|can'?t lose|cannot lose|always wins?|100% (certain|sure)|risk[- ]free|lock of the)\b", re.I)


def _overclaims(text: str) -> bool:
    """Drop a language-model reply that promises wins; the rule-based facts are used instead."""
    for m in _OVERCLAIM.finditer(text):
        before = text[max(0, m.start() - 12):m.start()].lower()
        if "not" not in before and "no " not in before and "never" not in before:
            return True
    return False


def _is_list_or_nodata(facts: str) -> bool:
    """Factual lists and honest no-data answers are never sent to the LLM
    to be rephrased — rephrasing a list risks dropping picks, and rephrasing
    a 'no data' risks inventing some. Those answers go out instantly."""
    return facts.startswith((
        "Here are the strongest", "No value bets", "I can't see any picks",
        "I couldn't match", "I'm still working", "No problem", "Got it",
        "No Safe Acca", "Here's tonight's Safe Acca", "Here's a few more",
        "That's the strongest of the lot", "RDK AI was trained on",
    ))


def _followups(data: dict) -> list[str]:
    if data.get("stopped"):
        return []
    if data.get("prediction"):
        return ["Why this score?", "What about BTTS?", "Over 2.5 goals?",
                "Want me to build tonight's acca from this?"]
    if data.get("picks"):
        return ["Why is the top pick so strong?", "What else?",
                "Want me to build tonight's acca from these?"]
    if data.get("acca"):
        return ["Why these legs?", "What else?"]
    if data.get("value"):
        return ["Why is the top edge so big?", "Best 70% picks today"]
    return list(_FOLLOWUP_GENERIC)


def _speak_text(reply: str) -> str:
    """What the device reads aloud: plain text, no bullets or markdown,
    capped so a long answer does not talk for a minute."""
    clean = re.sub(r"[•*#>\"]", "", reply).replace("\n", " ")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:600]


def answer(hub, message: str, history: list[dict] | None = None, context: dict | None = None, use_llm: bool = True) -> dict:
    history = history or []
    facts, data = rule_answer(hub, message, context, history)
    reply, source = facts, "rules"
    # Warm first turn: greet Ricardo by name once, and bring up what is
    # remembered of him naturally — teams he follows, games he asked about.
    if not history:
        if _GREETING.match((message or "").strip()) or data.get("prediction"):
            reply = f"Hi {USER_NAME} — " + reply[0].lower() + reply[1:] if reply else reply
        remembered = _recall_user()
        if remembered:
            reply = reply + " " + remembered
    if use_llm and not _is_list_or_nodata(facts):
        rephrased = _llm(message, facts, history)
        if rephrased and not _overclaims(rephrased):
            reply, source = rephrased, "llm"
            if "guarantee" not in reply.lower():
                reply += " These are estimates, not guarantees."
    return {"answer": reply, "source": source, "facts": facts, "data": data,
            "followups": _followups(data),
            "voice": {"text": _speak_text(reply), "audio_generated": False,
                      "note": "Text response ready for text-to-speech — read aloud by the device in Call mode."}}
