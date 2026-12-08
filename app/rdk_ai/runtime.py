"""Live side of RDK AI: replay the app's own history into team states, then score fixtures.

Models are trained offline by scripts/train_models.py and shipped as joblib files.
sklearn is imported only when a model file exists, so a missing model never
breaks startup; callers simply get None and fall back to the base model.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime, timezone
from pathlib import Path

from app.rdk_ai.context import GROUPS, SETPIECE_FEATURES, FootballContext
from app.rdk_ai.features import TeamState

log = logging.getLogger("rdk.ai")
MODEL_DIR = Path(__file__).resolve().parent / "models"
STATS_FILE = Path(__file__).resolve().parents[2] / "data" / "rdk_ai_stats.json"
GENERIC_SPORTS = ("basketball", "american_football", "ice_hockey", "baseball")


def _as_date(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(str(value)[:10]).date()
    except ValueError:
        return None


def load_stats() -> dict:
    try:
        return json.loads(STATS_FILE.read_text())
    except (OSError, ValueError):
        return {}


class RdkAI:
    def __init__(self) -> None:
        self.bundles: dict[str, dict] = {}
        self.states: dict[str, TeamState] = {}
        self.lock = threading.Lock()
        self.ready = False
        self.stats = load_stats()
        self.context: FootballContext | None = None
        self.espn_rows: list[dict] = []

    # -------------------------------------------------------------- loading
    def _bundle(self, sport: str) -> dict | None:
        if sport in self.bundles:
            return self.bundles[sport]
        path = MODEL_DIR / f"{sport}.joblib"
        bundle = None
        if path.exists():
            try:
                import joblib

                bundle = joblib.load(path)
            except Exception as exc:  # noqa: BLE001
                log.warning("RDK AI model %s failed to load: %s", sport, exc)
        self.bundles[sport] = bundle
        return bundle

    def build(self, sports: dict) -> None:
        """Replay each sport's loaded history. Called after every data load."""
        states: dict[str, TeamState] = {}
        football = sports.get("football")
        if football is not None and getattr(football, "matches", None) and self._bundle("football"):
            st = TeamState("football")
            for m in football.matches:
                when = _as_date(m["date"])
                if when is None:
                    continue
                st.features(m["home"], m["away"], when, odds=m.get("odds"), over_odds=m.get("ou"), league=m.get("competition", ""))
                st.update(m["home"], m["away"], when, float(m["hg"]), float(m["ag"]), hst=m.get("hst"), ast=m.get("ast"),
                          league=m.get("competition", ""))
            states["football"] = st
            self.context = self._build_context(football.matches)
        for sid in GENERIC_SPORTS:
            sport = sports.get(sid)
            if sport is None or not self._bundle(sid):
                continue
            rows = []
            for g in getattr(sport, "games", []) or []:
                if g.hs is not None and g.as_ is not None:
                    rows.append((_as_date(g.date), g.home, g.away, float(g.hs), float(g.as_), bool(g.neutral)))
            for m in getattr(sport, "matches", []) or []:
                if m.get("hg") is not None:
                    rows.append((_as_date(m["date"]), m["home"], m["away"], float(m["hg"]), float(m["ag"]), False))
            rows = sorted((r for r in rows if r[0]), key=lambda r: r[0])
            if len(rows) < 50:
                continue
            st = TeamState(sid)
            for when, home, away, hs, as_, neutral in rows:
                st.update(home, away, when, hs, as_, neutral=neutral)
            states[sid] = st
        with self.lock:
            self.states = states
            self.ready = True
        log.info("RDK AI ready for: %s", ", ".join(states) or "none")

    def _build_context(self, matches: list[dict]) -> FootballContext | None:
        try:
            ctx = FootballContext()
            # Only recent seasons: the table, referee and form factors need a few
            # seasons at most, and a shorter replay keeps memory low on the free plan.
            cutoff = date(date.today().year - 3, 7, 1)
            recent = [m for m in matches if (_as_date(m["date"]) or cutoff) >= cutoff]
            keys = {(_as_date(m["date"]), m["home"]) for m in recent} | {(_as_date(m["date"]), m["away"]) for m in recent}
            if self.espn_rows:
                ctx.add_espn(self.espn_rows, keys)
                ctx.sort_late()
            for m in recent:
                g = self._game(m)
                if g:
                    ctx.update(g)
            return ctx
        except Exception as exc:  # noqa: BLE001
            log.warning("context build failed: %s", exc)
            return None

    @staticmethod
    def _game(m: dict) -> dict | None:
        when = _as_date(m["date"])
        if when is None or m.get("hg") is None:
            return None
        return {"date": when, "league": m.get("competition", ""), "season": m.get("season", ""), "home": m["home"],
                "away": m["away"], "hs": float(m["hg"]), "as": float(m["ag"]), "referee": m.get("referee", ""),
                "hthg": m.get("hthg"), "htag": m.get("htag"), "hc": m.get("hc"), "ac": m.get("ac"),
                "hy": m.get("hy"), "ay": m.get("ay"), "hr": m.get("hr"), "ar": m.get("ar")}

    def set_espn(self, rows: list[dict], sports: dict) -> None:
        self.espn_rows = rows
        football = sports.get("football")
        if football is not None and getattr(football, "matches", None):
            self.context = self._build_context(football.matches)

    def context_features(self, home: str, away: str, when: date, league: str, *, season: str = "",
                         referee: str = "", wx=None) -> dict | None:
        if self.context is None:
            return None
        g = {"home": home, "away": away, "date": when, "league": league, "season": season or _season_of(when),
             "referee": referee, "wx": wx}
        return self.context.features(g)

    # -------------------------------------------------------------- scoring
    def football(self, home: str, away: str, when: date, *, odds=None, over_odds=None, league: str = "",
                 referee: str = "", wx=None, season: str = "") -> dict | None:
        st = self.states.get("football")
        bundle = self._bundle("football")
        if st is None or not bundle:
            return None
        if st.games.get(home, 0) < 3 or st.games.get(away, 0) < 3:
            return None
        base = st.features(home, away, when, odds=odds, over_odds=over_odds, league=league)
        groups = bundle.get("context_groups") or []
        extra_names = bundle.get("extra_features") or []
        nan = float("nan")
        cf = self.context_features(home, away, when, league, season=season, referee=referee, wx=wx) if (groups or extra_names) else None
        ctx_vals = [(cf or {}).get(n, nan) for g in groups for n in GROUPS[g]]
        x = [base + ctx_vals]
        models = bundle["models"]
        result = models["result"].predict_proba(x)[0]
        out = {"home": float(result[0]), "draw": float(result[1]), "away": float(result[2])}
        for key in ("over25", "over15", "btts"):
            if key in models:
                out[key] = float(models[key].predict_proba(x)[0][1])
        if extra_names:
            n_main = len(base) + len(ctx_vals)
            xs = [x[0] + [(cf or {}).get(n, nan) for n in extra_names[n_main:]]]
            for key in ("corners_o95", "corners_o105", "cards_o35", "cards_o45", "fh_o05", "fh_o15", "sh_o15"):
                if key in models:
                    out[key] = float(models[key].predict_proba(xs)[0][1])
        out["priced"] = bool(odds)
        out["context"] = cf
        return out

    def generic(self, sport: str, home: str, away: str, when: date, *, neutral: bool = False, odds=None) -> float | None:
        st = self.states.get(sport)
        bundle = self._bundle(sport)
        if st is None or not bundle:
            return None
        if st.games.get(home, 0) < 5 or st.games.get(away, 0) < 5:
            return None
        x = [st.features(home, away, when, neutral=neutral, odds=odds)]
        return float(bundle["model"].predict_proba(x)[0][0])

    def summary(self) -> dict:
        sports = self.stats.get("sports", {})
        return {
            "total_matches": self.stats.get("total_matches", 0),
            "since": "2010",
            "generated": self.stats.get("generated"),
            "live_sports": sorted(self.states),
            "sports": sports,
            "notes": self.stats.get("notes", []),
        }


def _season_of(when: date) -> str:
    start = when.year if when.month >= 7 else when.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


RDK = RdkAI()
