"""Scoring rules for backtests. Lower log loss and Brier is better."""

from __future__ import annotations

import math

import numpy as np


def clip_probs(rows: np.ndarray) -> np.ndarray:
    arr = np.asarray(rows, dtype=float)
    arr = np.clip(arr, 1e-15, 1.0)
    arr = arr / arr.sum(axis=1, keepdims=True)
    return arr


def log_loss(rows: np.ndarray, outcomes: np.ndarray) -> float:
    probs = clip_probs(rows)
    y = np.asarray(outcomes, dtype=int)
    chosen = probs[np.arange(len(y)), y]
    return float(-np.mean(np.log(chosen)))


def brier(rows: np.ndarray, outcomes: np.ndarray) -> float:
    probs = clip_probs(rows)
    y = np.zeros_like(probs)
    idx = np.asarray(outcomes, dtype=int)
    y[np.arange(len(idx)), idx] = 1.0
    return float(np.mean(np.sum((probs - y) ** 2, axis=1)))


def accuracy(rows: np.ndarray, outcomes: np.ndarray) -> float:
    probs = np.asarray(rows, dtype=float)
    pred = np.argmax(probs, axis=1)
    return float(np.mean(pred == np.asarray(outcomes, dtype=int)))


def american_implied(moneyline: float) -> float:
    """Raw implied probability from American odds, before removing the overround."""
    if moneyline < 0:
        return (-moneyline) / ((-moneyline) + 100.0)
    return 100.0 / (moneyline + 100.0)


def devig(odds: list[float] | tuple[float, ...]) -> list[float]:
    inv = [1.0 / float(o) for o in odds]
    total = sum(inv)
    if total <= 0 or not math.isfinite(total):
        raise ValueError("odds must be finite and greater than 1")
    return [v / total for v in inv]


def level_for(score: float) -> str:
    if score < 0.45:
        return "low"
    if score < 0.68:
        return "medium"
    return "high"
