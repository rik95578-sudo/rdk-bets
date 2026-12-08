"""Ask RDK AI: answers grounded in the app's own live predictions.

The facts always come from the prediction engine. A free, no-key LLM
(Pollinations' OpenAI-compatible endpoint) may rephrase them conversationally;
if it is slow or down, the rule-based answer is returned unchanged.
"""

from __future__ import annotations

import logging
import re

import httpx

from app.godmode import building, candidates, god_mode
from app.rdk_ai.runtime import RDK

log = logging.getLogger("rdk.chat")
LLM_URL = "https://text.pollinations.ai/openai"
LLM_TIMEOUT = 14.0
SYSTEM = (
    "You are RDK AI inside the RDK BETS app. Answer in 2-5 short sentences of plain British English, "
    "friendly and direct. Use ONLY the facts given in FACTS: never invent teams, odds, injuries or numbers. "
    "Probabilities are estimates, never guarantees; never promise wins. If the facts are empty, say you "
    "could not find that match and suggest the Predict tab. Do not use markdown tables. "
    "Mention 18+ and gambling responsibly only if the user asks about staking or betting money."
)
VS = re.compile(r"(.+?)\s+(?:vs\.?|v\.?|versus|against|-)\s+(.+)", re.I)
FILLER = re.compile(r"^(who|which|what)\b.*?\b(win|wins|winning|between)\b\s*|^(predict|tip|tips for|odds for|chances? (for|of))\s+", re.I)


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


def _describe(pred: dict) -> str:
    outs = sorted(pred.get("outcomes", []), key=lambda o: -o["probability"])
    parts = [f"{o['label']} {_pct(o['probability'])}" for o in pred.get("outcomes", [])]
    text = f"{pred['home']} v {pred['away']} ({pred.get('competition_name') or pred.get('sport_name')}): " + ", ".join(parts) + "."
    if outs:
        lead = outs[0]
        text += f" Most likely: {lead['label']} at {_pct(lead['probability'])}."
    scores = pred.get("most_likely_scores") or []
    if scores:
        text += " Likeliest scores: " + ", ".join(f"{s['label']} ({_pct(s['probability'])})" for s in scores[:3]) + "."
    for market in pred.get("markets") or []:
        if market["key"] in {"ou25", "btts"}:
            sel = max(market["selections"], key=lambda s: s["probability"])
            text += f" {market['label']}: {sel['label']} {_pct(sel['probability'])}."
    factors = (pred.get("analysis") or {}).get("key_factors") or []
    if factors:
        text += " Why: " + " ".join(factors[:2])
    return text


def rule_answer(hub, message: str, context: dict | None = None) -> tuple[str, dict]:
    text = (message or "").strip()
    low = text.lower()
    data: dict = {}
    if not text:
        return "Ask me about a match, like “Arsenal v Chelsea”, or say “best 70% picks today”.", data
    if re.search(r"\b(best|top|safest|god ?mode|banker|picks?|tips?)\b", low) and not VS.search(low):
        threshold = 0.75 if "75" in low else 0.8 if "80" in low else 0.70
        sport = next((s for s in ("football", "basketball", "tennis", "hockey", "baseball", "nfl") if s in low), None)
        picks = god_mode(hub, threshold)["picks"]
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
                "roughly 1 in 4 to 1 in 5 picks at this level still lose.\n" + "\n".join(lines)), data
    if re.search(r"\b(explain|why)\b", low) and context and context.get("prediction"):
        pred = context["prediction"]
        data["prediction"] = pred
        return "Here's the reasoning: " + _describe(pred), data
    if re.search(r"\b(value|edge)\b", low):
        rows = [c for c in candidates(hub, wait=False) if c.get("edge") and c["edge"] >= 0.05][:5]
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
    pred = _find_match(hub, text)
    if pred:
        data["prediction"] = pred
        return _describe(pred), data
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


def answer(hub, message: str, history: list[dict] | None = None, context: dict | None = None, use_llm: bool = True) -> dict:
    facts, data = rule_answer(hub, message, context)
    reply, source = facts, "rules"
    if use_llm:
        rephrased = _llm(message, facts, history or [])
        if rephrased and not _overclaims(rephrased):
            reply, source = rephrased, "llm"
            if "guarantee" not in reply.lower():
                reply += " These are estimates, not guarantees."
    return {"answer": reply, "source": source, "facts": facts, "data": data}
