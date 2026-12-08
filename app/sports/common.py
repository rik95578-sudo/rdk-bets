"""Shared prediction envelope and small text helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from app.models.metrics import level_for

DISCLAIMER = (
    "These are probabilities, not guarantees. Exact scores are especially uncertain, "
    "and RDK BETS does not place bets or handle money."
)


def pct(probability: float) -> str:
    value = max(0.0, float(probability)) * 100
    if value >= 10:
        return f"{value:.0f}%"
    return f"{value:.1f}%"


def r4(value: float) -> float:
    return round(float(value), 4)


def likely_line(label: str, key: str, probability: float, *, person: bool = False) -> str:
    shown = pct(probability)
    if key in {"draw", "tie"}:
        return f"A {label.lower()} is the most likely result, at {shown}."
    verb = "is" if person else "are"
    return f"{label} {verb} the most likely result, at {shown}."


def confidence_payload(score: float, summary: str) -> dict:
    score = max(0.0, min(0.9, float(score)))
    return {"score": round(score, 2), "level": level_for(score), "summary": summary}


def prediction_payload(
    *,
    sport: str,
    sport_name: str,
    home: str,
    away: str,
    model: str,
    confidence: dict,
    outcomes: list[dict],
    analysis: dict,
    competition_id: str | None = None,
    competition_name: str | None = None,
    fixture_id: str | None = None,
    start_time: str | None = None,
    time_label: str | None = None,
    expected: dict | None = None,
    most_likely_scores: list[dict] | None = None,
    markets: list[dict] | None = None,
    score_matrix: dict | None = None,
    ratings: dict | None = None,
    market_used: bool = False,
    data_through: str | None = None,
    warnings: list[str] | None = None,
) -> dict:
    cleaned = []
    for outcome in outcomes:
        cleaned.append(
            {
                "key": outcome["key"],
                "label": outcome["label"],
                "probability": r4(outcome["probability"]),
            }
        )
    total = sum(item["probability"] for item in cleaned)
    if total > 0 and abs(total - 1) > 1e-6:
        for item in cleaned:
            item["probability"] = r4(item["probability"] / total)
    scores = [
        {"label": item["label"], "probability": r4(item["probability"])}
        for item in (most_likely_scores or [])
    ]
    markets_out = []
    for market in markets or []:
        markets_out.append(
            {
                "key": market["key"],
                "label": market["label"],
                "selections": [
                    {"label": sel["label"], "probability": r4(sel["probability"])}
                    for sel in market["selections"]
                ],
            }
        )
    return {
        "sport": sport,
        "sport_name": sport_name,
        "competition_id": competition_id,
        "competition_name": competition_name,
        "fixture_id": fixture_id,
        "start_time": start_time,
        "time_label": time_label,
        "home": home,
        "away": away,
        "model": model,
        "confidence": confidence,
        "outcomes": cleaned,
        "expected": expected,
        "most_likely_scores": scores,
        "markets": markets_out,
        "score_matrix": score_matrix,
        "ratings": ratings,
        "analysis": analysis,
        "market_used": market_used,
        "data_through": data_through,
        "warnings": warnings or [],
        "disclaimer": DISCLAIMER,
    }


def matrix_payload(mat, labels: list[str] | None = None) -> dict:
    size = mat.shape[0]
    if labels is None:
        labels = [str(i) for i in range(size)]
    return {
        "home_labels": labels,
        "away_labels": labels,
        "probabilities": [[r4(float(mat[i, j])) for j in range(size)] for i in range(size)],
    }


def parse_iso_date(value: str) -> date | None:
    value = (value or "")[:10]
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


@dataclass
class ScoredGame:
    date: str
    home: str
    away: str
    home_key: str
    away_key: str
    hs: float | None
    as_: float | None
    neutral: bool = False
    event_id: str = ""
    competition: str = ""
    start_time: str | None = None
    moneyline: tuple[float, float] | None = None
    total_line: float | None = None


@dataclass
class Fixture:
    id: str
    sport: str
    competition_id: str
    competition_name: str
    start_time: str | None
    home: str
    away: str
    status: str = "scheduled"
    time_label: str | None = None
    odds: tuple[float, float, float] | None = None
    home_key: str = ""
    away_key: str = ""
    extra: dict = field(default_factory=dict)
    badge: str | None = None

    def public(self) -> dict:
        return {
            "id": self.id,
            "sport": self.sport,
            "competition_id": self.competition_id,
            "competition_name": self.competition_name,
            "start_time": self.start_time,
            "time_label": self.time_label,
            "home": self.home,
            "away": self.away,
            "status": self.status,
            "badge": self.badge,
        }
