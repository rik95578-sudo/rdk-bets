"""Record-only model for boxing and MMA.

Public encyclopaedia records do not include opponent quality, inactivity or
catch-weights. The output is a smoothed comparison of wins, losses and finish
rates, and the confidence score is capped so it cannot read as a sharp price.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date


@dataclass
class FighterRecord:
    name: str
    wins: int
    losses: int
    draws: int
    kos: int | None = None
    submissions: int | None = None
    decisions: int | None = None
    stance: str | None = None
    weight: str | None = None
    height_in: float | None = None
    reach_in: float | None = None
    age: float | None = None
    source: str = "Wikipedia"
    page: str | None = None

    @property
    def bouts(self) -> int:
        return self.wins + self.losses + self.draws

    @property
    def ko_rate(self) -> float | None:
        if self.kos is None or self.wins <= 0:
            return None
        return max(0.0, min(1.0, self.kos / self.wins))

    @property
    def sub_rate(self) -> float | None:
        if self.submissions is None or self.wins <= 0:
            return None
        return max(0.0, min(1.0, self.submissions / self.wins))


def _sigmoid(x: float) -> float:
    if x > 20:
        return 1.0
    if x < -20:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def _strength(rec: FighterRecord) -> float:
    base = math.log((rec.wins + 2.0) / (rec.losses + 2.0))
    ko = rec.ko_rate
    if ko is not None:
        base += 0.22 * (ko - 0.45)
    if rec.age is not None:
        if rec.age >= 38:
            base -= 0.045 * (rec.age - 37)
        elif 25 <= rec.age <= 32:
            base += 0.04
    if rec.bouts < 8:
        # Shrink thin records toward a novice prior.
        base *= rec.bouts / 8.0
    return base


def _classes(text: str | None) -> set[str]:
    if not text:
        return set()
    parts = re.split(r",|/| and ", text.lower())
    return {re.sub(r"[^a-z ]", "", p).strip() for p in parts if p.strip()}


def predict_bout(a: FighterRecord, b: FighterRecord, *, sport: str = "boxing") -> dict:
    sa = _strength(a)
    sb = _strength(b)
    reach_note = None
    if a.reach_in and b.reach_in:
        diff = a.reach_in - b.reach_in
        sa += max(-0.12, min(0.12, 0.015 * diff))
        if abs(diff) >= 3:
            reach_note = f"{a.name if diff > 0 else b.name} has a {abs(diff):.0f} inch reach edge."
    gap = sa - sb
    raw = _sigmoid(0.62 * gap)
    if sport == "mma":
        draw = 0.012
    else:
        ko_pair = ((a.ko_rate or 0.45) + (b.ko_rate or 0.45)) / 2
        draw = max(0.02, min(0.07, 0.055 - 0.03 * (ko_pair - 0.4)))
    p_a = (1.0 - draw) * raw
    p_b = (1.0 - draw) * (1.0 - raw)
    warnings: list[str] = []
    classes_a, classes_b = _classes(a.weight), _classes(b.weight)
    if classes_a and classes_b and classes_a.isdisjoint(classes_b):
        warnings.append(
            f"Weight classes do not overlap ({a.weight} vs {b.weight}). A real bout would be contracted at one weight; this comparison ignores that."
        )
    # Method split. Shares of each fighter's wins, applied to their win probability.
    def finish_split(rec: FighterRecord) -> tuple[float, float, float]:
        ko = rec.ko_rate if rec.ko_rate is not None else (0.45 if sport == "boxing" else 0.35)
        sub = rec.sub_rate if rec.sub_rate is not None else (0.0 if sport == "boxing" else 0.2)
        if sport == "boxing":
            sub = 0.0
        decision = max(0.0, 1.0 - ko - sub)
        total = ko + sub + decision
        return ko / total, sub / total, decision / total

    a_ko, a_sub, a_dec = finish_split(a)
    b_ko, b_sub, b_dec = finish_split(b)
    methods = {
        "a_ko": p_a * a_ko,
        "a_sub": p_a * a_sub,
        "a_dec": p_a * a_dec,
        "b_ko": p_b * b_ko,
        "b_sub": p_b * b_sub,
        "b_dec": p_b * b_dec,
        "draw": draw,
    }
    # Coarse round bins, only as a sketch from the combined finish rate.
    finish = a_ko + b_ko + (a_sub + b_sub) * 0.5
    finish = max(0.15, min(0.8, finish))
    # Higher finish rate shifts mass toward earlier rounds. These are not calibrated.
    early = finish * (0.28 + 0.25 * finish)
    mid = finish * (0.42)
    late = max(0.0, finish - early - mid)
    decision_mass = 1.0 - finish
    rounds = {"early": early, "mid": mid, "late": late, "distance": decision_mass}
    scale = sum(rounds.values())
    rounds = {k: v / scale for k, v in rounds.items()}

    sample = min(a.bouts, b.bouts)
    confidence = 0.22 + min(0.18, sample / 80.0)
    if a.ko_rate is None or b.ko_rate is None:
        confidence -= 0.04
    if warnings:
        confidence -= 0.04
    confidence = max(0.12, min(0.42, confidence))
    return {
        "p_a": p_a,
        "p_b": p_b,
        "p_draw": draw,
        "methods": methods,
        "rounds": rounds,
        "strength": (sa, sb),
        "confidence": confidence,
        "warnings": warnings,
        "reach_note": reach_note,
    }


_INT = re.compile(r"-?\d+")


def _first_int(value: str) -> int | None:
    match = _INT.search(value.replace(",", ""))
    return int(match.group()) if match else None


def _clean_wiki(value: str) -> str:
    value = re.sub(r"<ref[^>]*>.*?</ref>", " ", value, flags=re.S | re.I)
    value = re.sub(r"<ref[^>]*/>", " ", value, flags=re.I)
    value = re.sub(r"\{\{[^{}]*\}\}", " ", value)
    value = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"'{2,}", "", value)
    value = re.sub(r"\s+", " ", value).strip(" \n|")
    return value


def _inches(value: str) -> float | None:
    feet = re.search(r"(\d+)\s*ft(?:\s*(\d+))?", value)
    if feet:
        return int(feet.group(1)) * 12 + int(feet.group(2) or 0)
    cm = re.search(r"(\d+(?:\.\d+)?)\s*cm", value)
    if cm:
        return float(cm.group(1)) / 2.54
    return None


def _age(value: str, today: date | None = None) -> float | None:
    today = today or date.today()
    birth = re.search(r"birth date and age\|(?:df=[^|]*\|)?(\d{4})\|(\d{1,2})\|(\d{1,2})", value)
    if not birth:
        birth = re.search(r"(\d{4})\|(\d{1,2})\|(\d{1,2})", value)
    if not birth:
        return None
    year, month, day = int(birth.group(1)), int(birth.group(2)), int(birth.group(3))
    try:
        born = date(year, month, day)
    except ValueError:
        return None
    return (today - born).days / 365.25


def extract_infobox(wikitext: str) -> str | None:
    match = re.search(r"\{\{Infobox\s+(?:boxer|martial artist|MMA|mixed martial artist)", wikitext, re.I)
    if not match:
        return None
    start = match.start()
    depth = 0
    i = start
    while i < len(wikitext) - 1:
        if wikitext.startswith("{{", i):
            depth += 1
            i += 2
            continue
        if wikitext.startswith("}}", i):
            depth -= 1
            i += 2
            if depth == 0:
                return wikitext[start:i]
            continue
        i += 1
    return None


def parse_infobox(wikitext: str, *, fallback_name: str, today: date | None = None) -> FighterRecord | None:
    box = extract_infobox(wikitext)
    if not box:
        return None
    fields: dict[str, str] = {}
    current = None
    buf: list[str] = []
    for line in box.splitlines():
        if line.startswith("|"):
            if current is not None:
                fields[current] = " ".join(buf)
            body = line[1:]
            if "=" in body:
                key, value = body.split("=", 1)
                current = key.strip().lower().replace(" ", "_")
                buf = [value.strip()]
            else:
                current = None
                buf = []
        elif current is not None:
            buf.append(line.strip())
    if current is not None:
        fields[current] = " ".join(buf)
    cleaned = {k: _clean_wiki(v) for k, v in fields.items()}

    def pick(*keys: str) -> str:
        for key in keys:
            if cleaned.get(key):
                return cleaned[key]
        return ""

    wins = _first_int(pick("wins", "win"))
    losses = _first_int(pick("losses", "loss"))
    draws = _first_int(pick("draws", "draw")) or 0
    total = _first_int(pick("total"))
    kos = _first_int(pick("ko", "ko's", "knockouts", "knockout"))
    subs = _first_int(pick("submission", "submissions", "sub"))
    decisions = _first_int(pick("decisions", "decision"))
    record = pick("record")
    if wins is None and record:
        nums = [int(n) for n in re.findall(r"\d+", record)]
        if len(nums) >= 2:
            wins, losses = nums[0], nums[1]
            if len(nums) >= 3 and draws == 0:
                draws = nums[2]
    if wins is None:
        return None
    if losses is None and total is not None:
        losses = max(0, total - wins - draws)
    if losses is None:
        losses = 0
    name = cleaned.get("name") or fallback_name
    name = re.sub(r"\s+", " ", name).strip() or fallback_name
    return FighterRecord(
        name=name,
        wins=wins,
        losses=losses,
        draws=draws,
        kos=kos,
        submissions=subs,
        decisions=decisions,
        stance=pick("stance", "style") or None,
        weight=pick("weight", "weight_class") or None,
        height_in=_inches(pick("height")),
        reach_in=_inches(pick("reach")),
        age=_age(fields.get("birth_date", ""), today),
        source="Wikipedia",
    )
