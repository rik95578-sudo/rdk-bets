"""Errors the API turns into HTTP responses."""

from __future__ import annotations


class PredictError(Exception):
    def __init__(self, message: str, status: int = 400, candidates: list | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.candidates = candidates or []
