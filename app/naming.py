"""Resolve free-text team and player names without club logos or external search."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.errors import PredictError

_DROP = {"fc", "afc", "cf", "sc", "ac", "as", "ss", "bc", "the"}


def norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("&", " and ")
    text = text.replace("'", "").replace(".", "").replace("-", " ")
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    parts = [p for p in text.split() if p and p not in _DROP]
    return " ".join(parts)


def _tokens_match(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    return False


def score_keys(query: str, candidate: str) -> float:
    if not query or not candidate:
        return 0.0
    if query == candidate:
        return 1.0
    qs, cs = query.split(), candidate.split()
    used: set[int] = set()
    hit = 0
    for q in qs:
        for i, c in enumerate(cs):
            if i in used:
                continue
            if _tokens_match(q, c):
                used.add(i)
                hit += 1
                break
    if hit < len(qs):
        # Whole-string similarity, down-weighted so token matches win.
        from difflib import SequenceMatcher

        return 0.84 * SequenceMatcher(None, query, candidate).ratio()
    if hit == len(cs) and len(qs) == len(cs):
        return 0.98
    if len(qs) == 1 and hit == 1:
        return 0.91
    if hit == len(cs):
        return 0.93
    return 0.88


@dataclass
class Candidate:
    key: str
    name: str
    competition_id: str | None = None
    competition_name: str | None = None
    extra: str | None = None

    def public(self) -> dict:
        return {
            "name": self.name,
            "competition_id": self.competition_id,
            "competition_name": self.competition_name,
            "extra": self.extra,
        }


class NameIndex:
    def __init__(self, aliases: dict[str, str] | None = None):
        self.aliases = {norm(k): norm(v) for k, v in (aliases or {}).items()}
        self.rows: list[Candidate] = []

    def add(
        self,
        name: str,
        *,
        competition_id: str | None = None,
        competition_name: str | None = None,
        extra: str | None = None,
        key: str | None = None,
    ) -> None:
        self.rows.append(
            Candidate(
                key=key or norm(name),
                name=name,
                competition_id=competition_id,
                competition_name=competition_name,
                extra=extra,
            )
        )

    def key_of(self, text: str) -> str:
        n = norm(text)
        return self.aliases.get(n, n)

    def _pool(self, competition_id: str | None) -> list[Candidate]:
        if not competition_id:
            return self.rows
        scoped = [r for r in self.rows if r.competition_id == competition_id]
        return scoped or self.rows

    def rank(self, text: str, competition_id: str | None = None, limit: int = 8) -> list[tuple[float, Candidate]]:
        q = self.key_of(text)
        if not q:
            return []
        scored = [(score_keys(q, row.key), row) for row in self._pool(competition_id)]
        scored = [item for item in scored if item[0] >= 0.72]
        scored.sort(key=lambda item: (-item[0], 0 if item[1].extra == "active" else 1, item[1].name))
        # Unique by name + competition, keep best score.
        seen: set[tuple[str, str | None]] = set()
        out: list[tuple[float, Candidate]] = []
        for score, row in scored:
            ident = (row.key, row.competition_id)
            if ident in seen:
                continue
            seen.add(ident)
            out.append((score, row))
            if len(out) >= limit:
                break
        return out

    def resolve(self, text: str, competition_id: str | None = None) -> Candidate:
        text = (text or "").strip()
        if len(text) < 2:
            raise PredictError("Enter at least two characters for each side.")
        ranked = self.rank(text, competition_id, limit=6)
        if not ranked:
            where = f" in that competition" if competition_id else ""
            raise PredictError(f"No match for '{text}'{where}. Check the spelling, or pick a suggestion.", status=404)
        top_s, top = ranked[0]
        q = self.key_of(text)
        siblings = []
        if len(q.split()) == 1:
            for score, row in ranked[1:]:
                first = row.key.split()[0] if row.key else ""
                if score >= 0.86 and (row.key.startswith(q + " ") or first == q) and row.name != top.name:
                    siblings.append(row)
        close = [
            row
            for score, row in ranked[1:]
            if score >= 0.86 and top_s - score <= 0.03 and row.name != top.name
        ]
        ambiguous = siblings or (top_s < 1.0 and close)
        if top_s >= 0.995 and not siblings:
            ambiguous = False
        if ambiguous:
            options = [top, *siblings, *close]
            dedup: list[Candidate] = []
            seen: set[str] = set()
            for row in options:
                if row.name in seen:
                    continue
                seen.add(row.name)
                dedup.append(row)
            if len(dedup) > 1:
                raise PredictError(
                    f"'{text}' matches more than one side. Pick one.",
                    status=409,
                    candidates=[row.public() for row in dedup[:6]],
                )
        return top

    def suggest(self, text: str, competition_id: str | None = None, limit: int = 8) -> list[dict]:
        return [row.public() | {"score": round(score, 3)} for score, row in self.rank(text, competition_id, limit)]
