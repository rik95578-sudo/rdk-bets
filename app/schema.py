"""Response models. OpenAPI is generated from these."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Competition(BaseModel):
    id: str
    name: str
    matches: int | None = None
    badge: str | None = None


class SportInfo(BaseModel):
    id: str
    name: str
    description: str
    participant: str
    available: bool
    error: str | None = None
    model: str
    data_through: str | None = None
    competitions: list[Competition] = Field(default_factory=list)


class FixtureOut(BaseModel):
    id: str
    sport: str
    competition_id: str
    competition_name: str
    start_time: str | None = None
    time_label: str | None = None
    home: str
    away: str
    status: str = "scheduled"
    badge: str | None = None


class Outcome(BaseModel):
    key: str
    label: str
    probability: float


class ScoreItem(BaseModel):
    label: str
    probability: float


class Selection(BaseModel):
    label: str
    probability: float


class Market(BaseModel):
    key: str
    label: str
    selections: list[Selection]


class Confidence(BaseModel):
    score: float
    level: str
    summary: str


class Analysis(BaseModel):
    summary: str
    form: str | None = None
    head_to_head: str | None = None
    key_factors: list[str] = Field(default_factory=list)
    confidence_note: str


class Expected(BaseModel):
    label: str
    home: float
    away: float


class ScoreMatrix(BaseModel):
    home_labels: list[str]
    away_labels: list[str]
    probabilities: list[list[float]]


class Prediction(BaseModel):
    sport: str
    sport_name: str
    competition_id: str | None = None
    competition_name: str | None = None
    fixture_id: str | None = None
    start_time: str | None = None
    time_label: str | None = None
    home: str
    away: str
    model: str
    confidence: Confidence
    outcomes: list[Outcome]
    expected: Expected | None = None
    most_likely_scores: list[ScoreItem] = Field(default_factory=list)
    markets: list[Market] = Field(default_factory=list)
    score_matrix: ScoreMatrix | None = None
    ratings: dict[str, Any] | None = None
    analysis: Analysis
    market_used: bool = False
    data_through: str | None = None
    warnings: list[str] = Field(default_factory=list)
    disclaimer: str


class Health(BaseModel):
    status: str
    app: str
    data_loaded: bool
    serving_snapshot: bool = False
    loaded_at: str | None = None
    sports: list[dict[str, Any]] = Field(default_factory=list)
