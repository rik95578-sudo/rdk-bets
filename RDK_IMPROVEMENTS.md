# RDK BETS — Improvements ported from Ricardo's BETS

Date: 9 December 2026
Status: **APPLIED 9 Dec 2026 — code written, tests passing, NOT committed or pushed.**
Repo: https://github.com/rik95578-sudo/rdk-bets
Source system: Ricardo's BETS (Muse artifact `all-sports-predictions`) — **NOT modified in any way.**
Rule from Ricardo: improve RDK BETS with everything from Ricardo's BETS, do **not** modify Ricardo's BETS.

## Applied — 9 Dec 2026 (after Ricardo said "Go ahead apply it")

Ricardo gave the explicit go-ahead in plain words on 9 Dec 2026, and the
plan below (§4–§6) was applied to the local clone at `~/workspace/rdk-bets`.

**What was actually written (all new, uncommitted — nothing pushed to GitHub):**
- `app/zeus.py` — ZEUS ALPHA & OMEGA forecast on the fitted Dixon-Coles
  λ, top-3 scores, BTTS / Over 2.5 scanner, fair odds = 1/prob, EV only
  from real book prices, STRICT PASS below 3.5% edge, Quarter-Kelly capped
  2.5u (1.0u when capped), sprinkle 0.15u, exact capped banner.
- `app/accuracy.py` — locked predictions (refuses past kick-off and
  overwrites), grading vs real finals with the fan rule, accuracy summary
  overall / by league / by day / by market / by confidence bracket with
  calibration factor clamped 0.9–1.1, lessons log with miss-reason taxonomy.
- `app/superbrain.py` — learn after every graded game (per-league rows,
  re-fit via `fit_goals` at ≥20 rows, rho / home-adv / goal-bias
  diagnostics), trap detector, second opinion.
- `app/safe_acca.py` — Safe Acca on proved markets only (Over 1.5,
  Double Chance), 2 legs max, 70%+ per leg, BTTS banned, honest "no acca"
  state when fewer than 2 legs pass.
- `app/integrations/pitchapi.py`, `football_data_org.py`, `sportmonks.py` —
  env-var only, honest "key not set / NOT verified feeding data" status,
  cached fetches, 429 handling. No key values anywhere.
- `app/main.py` — new routes `GET /api/zeus`, `GET /api/accuracy`,
  `GET /api/accuracy/lessons`, `POST /api/accuracy/lock`,
  `POST /api/accuracy/grade`, `GET /api/acca/safe`,
  `GET /api/football-data/backtest`, `GET /api/superbrain`; `/api/status`
  extended with pitchapi / football-data.org / sportmonks; background cycle
  calls `accuracy.grade_finished(hub)` after `settle(hub)`.
- `app/config.py` — env-var reads only: `PITCHAPI_KEY`,
  `FOOTBALL_DATA_ORG_KEY`, `SPORTMONKS_KEY`, `API_FOOTBALL_KEY`.
- `tests/test_zeus_accuracy.py` — the 9 named test cases from §5.

**Verified (9 Dec 2026, clean venv from `requirements.txt`):**
- `python -m pytest` — **60 passed** (51 pre-existing + 9 new), 0 failures.
- Live in-process app check (TestClient, `SKIP_DATA_LOAD=1`): `/healthz`,
  `/api/status`, `/api/accuracy`, `/api/accuracy/lessons`,
  `/api/acca/safe` ("no acca — fewer than 2 legs pass the checks"),
  `/api/football-data/backtest` (available False, "key not set"),
  `/api/superbrain`, `POST /api/accuracy/grade` (0 graded, starts at 0 —
  correct) all 200. `/api/zeus` returns an honest 503 while data is not
  loaded. Status shows all three new integrations as disabled with their
  env-var names.
- ZEUS with a real book price (BTTS Yes @ 2.2 vs model 54.7%): edge
  +20.3%, primary play BTTS — Yes, Kelly 0.04u — the EV path works.
- `git status`: only the files above are new/modified. Nothing committed,
  nothing pushed. Ricardo's BETS was not touched.

**What still needs Ricardo (Render env vars, set by him in Render only):**
`PITCHAPI_KEY`, `FOOTBALL_DATA_ORG_KEY`, `SPORTMONKS_KEY` (plus the
already-existing `API_FOOTBALL_KEY` / `ODDS_API_KEY` / `DATABASE_URL`).
Until he sets them, ZEUS is capped, the back-test reports "key not set",
and accuracy starts at 0 games — all labelled honestly, never faked.
Deploy: review the diff, commit on a branch / open a PR, let Render
auto-deploy from `main`, then check `/healthz` and `/api/status`.

## Blocker — now superseded (was read-only, 9 Dec 2026, before the go-ahead)

The local clone at `~/workspace/rdk-bets` was already present when this work started.
A runtime execution-risk check on the clone's content blocked running, importing,
testing, building, or executing any of its code — including `python -m pytest`,
`git` commands inside it, and applying code changes to it.

So this file does **not** claim code was written or tests were run. It does three
things that were safe to do by plain reading only:

1. A complete gap analysis (what RDK already has vs what Ricardo's BETS has).
2. Exact, ready-to-apply implementation specs for every missing piece, in RDK's
   own Python/FastAPI style, with file names, function signatures, formulas,
   endpoints, and test cases.
3. Render deploy + env-var instructions.

**To finish the job, Ricardo needs to say "go ahead and apply the code" in plain
words.** On that go-ahead, the next run can write the new modules listed in
§4, wire the routes in §5, add the tests in §6, run `python -m pytest`, fix
failures, and only then commit/push — never push without his explicit approval.

Nothing in this file contains an API key. No key was extracted from Ricardo's
BETS, and none ever should be.

---

## 1. What RDK BETS already has (verified by reading the clone)

RDK is a real, working, well-built system — much of Ricardo's BETS is already
here in a different form. Do not rebuild these:

| Area | RDK today | File(s) |
|---|---|---|
| Dixon–Coles Poisson | Maher attack/defence init + joint MLE, per-league rho grid (-0.2 to 0.1), 140-day half-life decay, 0–10 goal matrix, top scorelines, Over/Under, BTTS | `app/models/goals.py` (`fit_goals`, `goal_matrix`, `top_scorelines`, `over_under`, `both_teams_score`, `outcome_probs`, `blend_market`) |
| Football model | Per-league Dixon–Coles (E0, E1, E2, E3, SC0–SC3, D1/D2, I1/I2, SP1/SP2, F1/F2, N1, B1, P1, T1, G1), ClubElo cross-league fallback, market blend 50/50 | `app/sports/football.py` |
| Other sports | Elo / Poisson models for NBA, NFL, NHL, MLB, tennis, boxing/MMA, cricket | `app/models/elo.py`, `app/sports/*.py` |
| Godmode / value | Candidates for every fixture, Double Chance, Over 1.5/2.5/3.5, BTTS, Asian handicap, DNB, Quarter-Kelly (`kelly(prob, odds, fraction=0.25, cap=0.05)`), value bets, odds moves, CLV tracker | `app/godmode.py` (`candidates`, `god_mode`, `value_bets`, `kelly`, `tracker`, `settle`, `odds_moves`) |
| Pick settlement | Picks logged at ≥70%, settled vs real results from the results index, per-market / per-sport hit rates, mean CLV | `app/godmode.py` (`log_picks`, `settle`, `tracker`, `_settle_one`) |
| RDK AI ensemble | Gradient-boosting ensemble blended 70% AI / 30% Dixon–Coles or Elo, context features (travel, weather, congestion, motivation, referee, manager, halves, late goals, set-piece) | `app/rdk_ai/`, `app/godmode.py` (`football_factors`) |
| Live / odds | Live scores poll, Odds API (Pinnacle sharp vs soft, arbitrage, middles), API-Football module (lineups/injuries/xG, 90/day budget, plan check) | `app/live.py`, `app/integrations/odds_api.py`, `app/integrations/api_football.py` |
| Chat / push / weather | RDK AI chat, push notifications, weather, tips hub, match centre (form, H2H, corners/cards) | `app/chat.py`, `app/push.py`, `app/weather.py`, `app/hub.py`, `app/godmode.py` (`match_centre`, `simulate`) |
| Storage | JSON on disk + Postgres `rdk_kv` / `rdk_odds_snapshots` mirror when `DATABASE_URL` is set; local fallback | `app/storage.py` |
| Privacy | Access-hash gate (SHA-256 only, never the key), noindex, installable web app | `app/access.py`, `app/main.py` |
| API surface | `/health`, `/api/sports`, `/api/predict`, `/api/godmode`, `/api/value`, `/api/odds/moves`, `/api/tracker`, `/api/match/*/centre`, `/api/simulate`, `/api/chat`, `/api/live`, `/api/status` | `app/main.py` |
| Backtests (held-out) | Football 2025/26, 8 leagues, 2,576 matches: Dixon–Coles only 50.0% result, 12.4% exact top-1; book only 53.0%; 50/50 blend 52.0%. NBA 65.6%, NFL 64.8%, tennis 64.8% | `README.md`, `scripts/backtest.py`, `data/backtest_results.json` |

Measured accuracy in Ricardo's BETS for comparison (live, 9 Dec 2026):
362–436 games, ~62–63% right result, ~7.5–8.8% exact. Over 1.5 and Double
Chance 78.5–78.9%, BTTS ~54–55%, Over 2.5 ~55%, 1X2 ~62–63%.
80%+ confidence bracket: 90–92.9% landed. 70–79% bracket: ~70–78%.

---

## 2. What RDK lacks that Ricardo's BETS has (gap list)

1. **No ZEUS ALPHA & OMEGA Goal Precision mode.** No λ-first forecast page,
   no top-3 exact scores with fair/book/EV, no BTTS + Over 2.5 +EV scanner,
   no STRICT PASS rule, no Quarter-Kelly cap 2.5u, no
   `[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]` banner.
2. **No locked-prediction accuracy system.** Picks are logged, but there is no
   frozen-before-kick-off prediction record graded against real final scores
   with result % / exact % overall, by league, by market, and by confidence
   bracket, and no calibration scaling of future confidence from those brackets.
3. **No Safe Acca built on the proved markets.** Godmode picks are per-selection;
   there is no acca builder that restricts to Over 1.5 / Double Chance only,
   2 legs max, 70%+ per leg, and explicitly refuses 8-leg BTTS accas.
   (BTTS at ~54% means an 8-leg BTTS acca is ~0.7% to land all 8.)
4. **No Super Brain learning after every game / lessons log.** No per-league
   re-fit after each finished game, no miss-reason tagging (too few goals /
   wrong winner / one-goal split / cup blowout / late event / injury-lineup
   miss), no visible lessons log, no per-player learning.
5. **No trap detector / second opinion.** No "case AGAINST this pick" text,
   no sharp-money / trap flag on a pick.
6. **No PitchAPI or football-data.org integrations.** Only Odds API and
   API-Football exist. No shot-by-shot xG, no independent results back-test
   source. API-Football's own module already notes the free plan only covers
   seasons 2022–2024 (checked 8 Dec 2026), so current lineups/injuries are
   not available on it — that must be labelled, not hidden.
7. **No honest per-source status page.** `/api/status` reports Odds API,
   API-Football and weather, but not PitchAPI / football-data.org / Sportmonks
   with "key missing / not feeding" labels.
8. **No per-league rho / home-advantage re-fit after every game as a visible
   diagnostic.** `fit_goals` fits at load time; there is no incremental
   re-fit hook called from settlement, and no Teacher page showing rho,
   home advantage, goal bias per league.

---

## 3. Design rules for everything below (from Ricardo's BETS)

- Strict math lock: never recalculate, round arbitrarily, or invent numbers.
  Output the backend engine's own λ, probabilities, fair odds, edges, Kelly.
- Missing data rule: if confirmed lineups or real xG are null, output
  `[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]` and restrict sizing
  (Quarter-Kelly capped at 1.0u, exact-score sprinkle at 0.15u).
- No guarantees: every projection is a probability distribution + EV edge.
- Paper tracker only. No real bets, no bet-site connection.
- Honest labels: a source is claimed only where it really supplied data for
  that game. "Key missing" / "not feeding" / "paused 429" are shown, never hidden.
- Locked predictions are frozen before kick-off and never changed.
- Free servers only.

---

## 4. Implementation specs (ready to apply on go-ahead)

### 4.1 `app/zeus.py` — ZEUS ALPHA & OMEGA (new module)

Pure functions on top of `app/models/goals.py` — no new model, no invented data.

```python
# Inputs: lam_h, lam_a, rho (from the fitted GoalModel for the league),
#         book prices dict or None (real book prices only, bookmaker named),
#         lineup_known: bool, xg_known: bool, xg_source: str | None
# Outputs: dict matching the ZEUS template below.

def zeus_forecast(home, away, league, kickoff, lam_h, lam_a, rho,
                  book=None, lineup_known=False, xg_known=False,
                  xg_source=None, goalkeeper_note=None) -> dict
```

Steps, in order:
1. `mat = goal_matrix(lam_h, lam_a, rho)`; `top3 = top_scorelines(mat, 3)`.
2. `btts_yes, btts_no = both_teams_score(mat)`; `over25, under25 = over_under(mat, 2.5)`;
   team Over 1.5: home = P(home goals ≥ 2) from the matrix rows, away likewise.
3. Fair odds = `1 / prob` for every selection. Book odds / EV only where a real
   book price exists: `edge = prob * book_odds - 1`. No book price → `book_odds=None,
   edge=None`, and the verdict is a strict pass for that market.
4. No-vig market: if Pinnacle / best-book 1X2 or totals prices exist, de-vig
   with `app/models/metrics.py: devig` (already in RDK) and compare.
5. Verdict: best edge across BTTS Yes/No, Over/Under 2.5, and the top exact
   score. If max edge < 0.035 → `primary_play=None`,
   `verdict="NO +EV EDGE — STRICT PASS"`, `kelly_units=0.0`.
   Otherwise `primary_play` = best selection, `kelly_units =
   quarter_kelly(prob, book_odds)` capped at 2.5u (see 4.2).
6. Exact-score sprinkle: top score, `0.15u` when capped, `0.15–0.25u` otherwise.
7. Capped flag: `capped = not (lineup_known and xg_known)`. When capped,
   set `cap_banner="[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]"`,
   cap Kelly at 1.0u, sprinkle at 0.15u.
8. ALPHA text: λ, total projected goals, BTTS/Over 1.5 numbers, xG source
   (PitchAPI / Understat / model-only — name it, or say "no free xG data for
   this game"). OMEGA text: clean-sheet probs from the matrix, league rho,
   goalkeeper note only if a real PSxG figure exists (Sportmonks PSxG is a
   paid add-on — never claim it), plus the single biggest risk
   (lineups missing / low block / weather / key finisher benched — only if
   the underlying data says so).

Response shape (also the JSON the UI renders):

```json
{
  "mode": "ZEUS: ALPHA & OMEGA // GOAL PRECISION FORECAST",
  "home": "Sevilla", "away": "Málaga", "league": "La Liga",
  "kickoff": "2026-12-07T20:00:00Z",
  "lambda_home": 1.84, "lambda_away": 1.01, "total_projected_goals": 2.85,
  "rho": -0.111,
  "top_scores": [{"score": "1-1", "prob": 0.118, "fair_odds": 8.47,
                  "book_odds": null, "edge": null}],
  "btts": {"yes": 0.55, "no": 0.45, "fair_yes": 1.82, "fair_no": 2.22,
           "novig_yes": null, "edge": null},
  "over25": {"over": 0.54, "under": 0.46, "fair_over": 1.85, "fair_under": 2.17,
             "novig_over": null, "edge_over": null, "edge_under": null},
  "team_over15": {"home": 0.549, "away": 0.268},
  "cap_banner": "[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]",
  "capped": true,
  "telemetry": {"lineups_known": false, "xg_known": false,
                "xg_source": null, "sportmonks": "key saved — NOT verified feeding data",
                "api_football": "paused 429 (example — read live from app.integrations.api_football.status())",
                "odds_api": "NOT CONNECTED — no key in this app"},
  "verdict": {"is_pass": true, "primary_play": null, "primary_odds": null,
              "primary_ev": null, "kelly_units": 0.0,
              "sprinkle_score": "1-1", "sprinkle_units": 0.15,
              "volatility_tier": "Moderate"},
  "alpha_text": "...", "omega_text": "...",
  "notes": ["Strict Math Lock: ...", "No guarantees: ...", "Paper tracker only: ..."]
}
```

### 4.2 `app/accuracy.py` — locked predictions, grading, calibration (new module)

Storage: reuse `app/storage.py` (`storage.read/write`, Postgres-backed when
`DATABASE_URL` is set). File names: `locked_predictions.json`,
`accuracy_log.json`, `lessons.json`.

```python
def lock_prediction(fixture_id, sport, league, home, away, kickoff,
                    predicted_score, pick, confidence, probs, markets) -> dict
    # Refuse to lock if kickoff is in the past or < 0 minutes away.
    # Refuse to overwrite an existing lock for the same fixture_id.
    # Returns the stored lock, with locked_at (UTC).

def grade_finished(hub) -> int
    # For every unlocked-graded lock whose kickoff + 2.5h has passed, find the
    # real final score from the sport's results index (same source as
    # godmode._results_index). Set result_correct (pick OR predicted score
    # called the right home/draw/away — the fan rule), exact_correct,
    # market outcomes for 1X2 / BTTS / Over 1.5 / Over 2.5 / Double Chance.
    # Never change the locked prediction itself. Return games graded.

def accuracy_summary() -> dict
    # {total, result_pct, exact_pct,
    #  by_league: [{league, n, result_pct, exact_pct}],
    #  by_market: [{market, n, hit_pct}]  # 1X2, BTTS, Over 1.5, Over 2.5, Double Chance, Exact
    #  by_day: [{date, n, result_pct, exact_pct}],
    #  by_confidence: [{bracket: "80+", "70-79", "60-69", "<60",
    #                   n, stated_avg, actual_pct, factor}]}
    # Calibration factor per bracket: actual / stated, clamped 0.9–1.1,
    # applied to future displayed confidence in that bracket only.

def record_lesson(fixture_id, predicted, actual, reason) -> None
    # reason in: tooFewGoals | tooManyGoals | wrongWinner | oneGoalSplit |
    # cupBlowout | lateEvent | injuryLineupMiss | xgMismatch
    # Appends to lessons.json with what was learned / what changed.
```

Endpoints (add in `app/main.py`, §5):
- `GET /api/accuracy` → `accuracy_summary()`
- `GET /api/accuracy/lessons` → last 50 lessons + top miss patterns
- `POST /api/accuracy/grade` → `grade_finished(hub)` (also called from the
  30-minute background cycle in `main.py:_background_cycle`, after `settle(hub)`)

### 4.3 `app/superbrain.py` — learning after every game (new module)

```python
def learn_from_game(league, home, away, predicted_score, actual_score,
                    predicted_lambda, actual_goals) -> dict
    # 1. Append the finished game to the league's training rows (in-memory
    #    list persisted via storage, capped at e.g. 5,000 rows/league).
    # 2. Re-fit that league's GoalModel via app.models.goals.fit_goals
    #    (only if ≥20 rows; otherwise keep the loaded model).
    # 3. Update per-league diagnostics: rho, home_adv, goal bias
    #    (mean actual goals − mean expected goals), stored in
    #    superbrain_state.json.
    # 4. Return {"league": ..., "rho": ..., "home_adv": ..., "goal_bias": ...,
    #            "refit": True/False}
    # Called from grade_finished() for every newly graded game.

def trap_check(pred, sharp_prob, book_odds) -> dict
    # Flag TRAP when the model pick is short-priced but the sharp (Pinnacle)
    # probability disagrees by ≥10 points, or the model's true price is much
    # bigger than the book price (crowd paying for the name).
    # Returns {"trap": bool, "reason": str | None}

def second_opinion(pred, actual_record) -> str
    # One plain-English paragraph arguing AGAINST the pick, using the pick's
    # own numbers: "the model gives it 60%, which means it still fails
    # about 40 times in 100" + the biggest risk (lineups / form / H2H).
```

### 4.4 `app/safe_acca.py` — Safe Acca on the proved markets (new module)

```python
PROVED_MARKETS = ("o15", "1X", "X2")   # Over 1.5, Double Chance — 78.5–78.9% proved
BANNED_FOR_ACCA = ("btts_y",)          # BTTS ~54% — never in an acca

def safe_acca(candidates, max_legs=2, min_prob=0.70) -> dict
    # candidates: rows from godmode.candidates() (already have probability,
    # market, key, fixture_id, trap flags via superbrain.trap_check).
    # Keep only market in PROVED_MARKETS, probability >= 0.70, no trap flag,
    # one leg per fixture, sorted by probability desc, take at most 2.
    # combined_prob = product of leg probs (state it as a model product, not
    # a guarantee). combined_fair_odds = 1 / combined_prob.
    # If fewer than 2 legs pass: return {"legs": [...], "status": "no acca —
    # fewer than 2 legs pass the checks", "strongest": <best single leg>}.
    # Never build an 8-leg BTTS acca. Never include a leg under 70%.
```

Endpoint: `GET /api/acca/safe` → `safe_acca(candidates(hub, wait=False))`.

### 4.5 New integrations (env-var only, honest status) — `app/integrations/`

No key values in code, files, or chat. Ever. Each module reads one env var,
returns `{"enabled": False, "reason": "… key not set …"}` when it is missing,
and works without it.

| Module | Env var | Free tier | What it adds |
|---|---|---|---|
| `pitchapi.py` | `PITCHAPI_KEY` | 15,000 req/day, 77 leagues, current + previous season only | Shot-by-shot xG per team (home/away xG for/against), aggregated; blend 40% alone / 20% alongside Understat into λ. Cache shot files forever (never re-fetch a match). Status: teams/leagues loaded, matches aggregated. |
| `football_data_org.py` | `FOOTBALL_DATA_ORG_KEY` | 12 competitions, 10 req/min | Finished matches for back-test (independent second source). `GET /api/football-data/backtest` → games served/graded, old vs new exact % / result %. Per-competition plain-English note when one serves nothing; retry within the hour on 429, never silently return 0. Header: `X-Auth-Token`. Base: `https://api.football-data.org/v4`. |
| `sportmonks.py` | `SPORTMONKS_KEY` | Free plan, small league set; xG is a PAID add-on — never claim it | Fixtures/results/lineups in free leagues only. Status must say "key saved — NOT verified feeding data" until a real feed is observed. |
| (existing) `api_football.py` | `API_FOOTBALL_KEY` | 100 req/day | Already exists. Add to status: live budget used today + 429 pause state. Note in status: free plan only covers seasons 2022–2024 (checked 8 Dec 2026). |
| (existing) `odds_api.py` | `ODDS_API_KEY` | 500 credits/month | Already exists. No change except ZEUS must read its status, not assume it. |

Status endpoint: extend `GET /api/status` in `app/main.py` to include
`pitchapi`, `football_data_org`, `sportmonks` status dicts alongside the
existing `odds_api` / `api_football` / `weather`.

### 4.6 Wiring (only on go-ahead)

`app/main.py` — add imports + routes, no other behaviour change:
- `GET /api/zeus?fixture_id=…&sport=football` → build λ from the fitted
  league model (`app.sports.football` GoalModel), call `zeus.zeus_forecast`,
  return it. If the fixture is not found or not football: 404 with a
  plain-English reason, never a guessed forecast.
- `GET /api/accuracy`, `GET /api/accuracy/lessons`, `POST /api/accuracy/grade`
- `GET /api/acca/safe`
- `GET /api/football-data/backtest`
- Extend `/api/status` as in §4.5.
- In `_background_cycle`, after `settle(hub)`: call `accuracy.grade_finished(hub)`
  and `superbrain` re-fit for newly graded games.

`app/config.py` — add only env-var reads (no values):
`pitchapi_key`, `football_data_org_key`, `sportmonks_key` (all `os.getenv(..., "")`).

No change to `requirements.txt` (numpy/scipy/httpx already present), no change
to the access gate, no change to the existing prediction endpoints.

---

## 5. Tests to add (run only on go-ahead, after the code is applied)

New file `tests/test_zeus_accuracy.py` — network-free, using synthetic
matrices and the existing `fit_goals` fixtures:

- `test_zeus_top3_sums_and_fair_odds`: top-3 probs sum ≤ 1, fair odds = 1/prob.
- `test_zeus_strict_pass_below_3_5pct`: with no book prices, `is_pass` is True,
  `kelly_units == 0.0`, sprinkle is 0.15u.
- `test_zeus_capped_when_lineups_missing`: `capped` True and the exact
  banner string is present when `lineup_known=False`.
- `test_zeus_kelly_capped_at_2_5u`: with a large edge, Kelly never exceeds 2.5.
- `test_safe_acca_never_btts_and_max_2_legs`: feed 8 BTTS candidates at 90% —
  result must contain 0 BTTS legs and at most 2 legs.
- `test_safe_acca_min_70pct`: a 69% Over 1.5 leg is excluded.
- `test_lock_is_frozen`: locking the same fixture twice returns the first lock
  unchanged; locking after kick-off raises / is refused.
- `test_grade_counts_result_and_exact`: a locked 2-1 vs actual 2-1 is exact;
  locked 2-1 vs actual 1-1 is wrong result; locked 2-1 vs actual 3-1 is right
  result, wrong score (fan rule).
- `test_calibration_bracket_factor`: given a bracket with stated 73% / actual
  78%, factor is ~1.07 (clamped).

Then run the full suite: `python -m pytest` (existing 10 test files must still
pass) and fix any failure before committing anything.

---

## 6. Render deploy — what Ricardo must set (env vars, by him, in Render)

In Render → his RDK BETS service → Environment. **Never paste a key into
GitHub, into chat, or into code.** Set these in Render only:

| Render env var | Required? | Notes |
|---|---|---|
| `DATABASE_URL` | Already set (Postgres) | Keep as is — accuracy/locked data survives redeploys only with it. Without it, locks live on Render's free disk and are wiped on deploy/sleep. |
| `RDK_ACCESS_KEY` or `RDK_ACCESS_KEY_SHA256` | Recommended | Private access. Already documented in README. |
| `PITCHAPI_KEY` | Optional, high value | Shot xG. Free, 15,000/day. Get it at pitchapi.dev, paste in Render, never in chat. |
| `FOOTBALL_DATA_ORG_KEY` | Optional, high value | Results back-test. Free, 12 competitions. Get it at football-data.org. |
| `SPORTMONKS_KEY` | Optional | Free plan only. Already saved in Ricardo's BETS; set the *same kind* of key here by pasting it in Render himself (do not copy the value out of Ricardo's BETS — it is not visible there). |
| `API_FOOTBALL_KEY` | Optional | Already exists in RDK. Free 100/day; current-season lineups are not on the free plan (see §4.5). |
| `ODDS_API_KEY` | Optional | Already exists in RDK. Free 500 credits/month. |
| `PORT` | Set by Render | Leave as Render sets it. Procfile runs `uvicorn app.main:app`. |

Deploy steps (after code is applied and tests pass):
1. Commit on a branch, open a pull request, review the diff — no direct push to `main` without review.
2. Render auto-deploys from `main` (or deploy the branch manually).
3. Check `GET /healthz` and `GET /api/status` — every integration must show
   its honest status, and ZEUS must return a forecast for a known fixture,
   e.g. a Premier League fixture from `/api/sports/football/fixtures`.
4. Check `GET /api/accuracy` — it will start at 0 games and grow as locks
   are graded; that is correct, do not backfill it with invented history.

---

## 7. What is still missing after this (honest list)

- **The Odds API key is not in RDK or in Ricardo's BETS** (it was emailed to
  Rik95578@gmail.com; the dashboard was blocked by a human check). ZEUS will
  say NOT CONNECTED until Ricardo sets `ODDS_API_KEY` in Render himself.
- **Sportmonks is not verified feeding data anywhere yet** — key saved, feed
  unproven. Do not claim Sportmonks npxG/PSxG until a real feed is observed.
- **API-Football free plan does not cover the current season** — lineups/
  injuries for current games will mostly be "awaiting telemetry" until/unless
  a paid plan is used (Ricardo chose free only — do not buy it for him).
- **Understat is bot-blocked and FBref is unreachable** from the server —
  no xG claimed from either.
- **Exact-score accuracy is still ~7–9% live in Ricardo's BETS** (target
  15–18% near-term, 20–25% long-term). Porting the model does not port the
  accuracy — RDK's accuracy must be earned on its own locked record, starting
  from 0, and reported honestly.
- **Boxing page visual render in Ricardo's BETS is still unconfirmed** — data
  verified, render not. RDK's boxing model is a record comparison with
  confidence capped low; do not port a Boxing Brain claim RDK cannot prove.

---

## 8. Files changed (applied 9 Dec 2026 — uncommitted, not pushed)

New: `app/zeus.py`, `app/accuracy.py`, `app/superbrain.py`, `app/safe_acca.py`,
`app/integrations/pitchapi.py`, `app/integrations/football_data_org.py`,
`app/integrations/sportmonks.py`, `tests/test_zeus_accuracy.py`,
`RDK_IMPROVEMENTS.md` (this file).

Changed: `app/main.py` (routes + background cycle + status), `app/config.py`
(env-var reads only).

Unchanged: `app/models/goals.py`, `app/godmode.py`
(except calls into the new modules), `app/storage.py`, `app/access.py`,
`requirements.txt`, `README.md` (except a short ZEUS/accuracy section),
and **Ricardo's BETS (`all-sports-predictions`) — never touched**.
(`app/sports/football.py` was unchanged by the 9 Dec daytime work, then
changed by the evening Football fixtures fix — see §9.)

---

## 9. Football fixtures fix (9 Dec 2026, evening — uncommitted, not pushed)

### What was wrong (verified live 20:26 GMT, 9 Dec 2026)

The Football tab on https://rdk-bets.onrender.com showed
"Couldn't load fixtures — football-data.co.uk did not return enough
results", even after Try again / reload. Basketball worked (80 NBA
fixtures). Deploy logs showed the same cause: background football-data
downloads failing `[Errno 101] Network is unreachable` for
football-data.co.uk data.zip files (seasons 2122 and 2223).

Root cause, in `app/sports/football.py` (`Football._load`):

- Football's history came from **one host only**: six season zips from
  `https://www.football-data.co.uk/mmz4281/{season}/data.zip`.
- When all six failed, `matches` was 0, and `_load` raised
  `RuntimeError("football-data.co.uk did not return enough results")`
  because of the `len(matches) < 100` check.
- `load()` caught that and set `available = False`, so the frontend
  short-circuited (`app/static/js/app.js`: `sport.available === false`
  → show `sport.error`) and never even asked for fixtures.
- The fixtures themselves come from **ESPN's scoreboard, which was
  returning 200 OK** — but `_load_fixtures()` never ran, because it sits
  after the history load, and it also skipped any league with no fitted
  model (`if code not in self.models: continue`).
- Extra aggravation: the Docker image ships no `data/cache`
  (`.dockerignore` excludes it) and Render's free disk is wiped on every
  deploy, so a cold start has no stale zip cache to fall back on
  (`cached_bytes` does return stale cache on failure — but only if a
  cache file exists).

### What changed

- **`app/integrations/football_data_org.py`** — new `fetch_history_matches()`
  (plus `parse_fdorg_match()` and `current_season()`): finished matches
  for the 8 mapped domestic leagues (E0, E1, SP1, I1, D1, F1, P1, N1)
  via the football-data.org API (`FOOTBALL_DATA_ORG_KEY`, env var only),
  one season (the current one), `limit=500`, paced at 6s per request so
  the free plan's 10 requests/minute is never tripped. Results are cached
  12 hours in storage (`football_data_org_history.json`). Returns `[]`,
  never raises, when the key is unset or the API fails; a 429 stops the
  loop and keeps what was already fetched.
- **`app/sports/football.py`** — `_load()` now:
  - tries the .co.uk zips first (extracted unchanged into
    `_matches_from_football_data_co_uk()`),
  - tops history up from football-data.org when under 100 matches
    (deduped by date + league + normalised teams),
  - **never raises for thin history**. `degraded = len(matches) < 100`
    is recorded with `history_source`; models are fitted for whatever
    leagues have ≥80 rows.
  - **always loads fixtures from ESPN**, even with zero history:
    `_load_fixtures()` no longer skips leagues without a model, and
    `_resolve_fixture_team()` adds fixture teams to the name index when
    they have no league rows, so fixtures appear and are resolvable.
  - only raises when there are **no fixtures at all**, with an honest
    message naming the cause — the old
    "football-data.co.uk did not return enough results" string is gone
    from the code path (it survives only in a comment and in tests
    asserting it never appears).
  - `describe()["available"]` is now `self.available`, not
    `self.available and bool(self.models)` — a sport with fixtures is
    available; a sport with no fitted league says so in its `model`
    string ("ClubElo … — league history is unavailable").
  - `predict()` no longer requires `self.models` up front. A fixture in
    a league with no model is priced from ClubElo (`_from_elo`,
    labelled as such), and only raises 503 when there is neither a
    fitted model nor a ClubElo rating for the pair.
- **`app/main.py`** — `/api/status` now includes a `football` block:
  `available`, `degraded`, `history_source`, `matches`,
  `leagues_fitted`, `fixtures`, `data_through`, `error`.
- **`tests/test_football_fallback.py`** (new, 4 tests):
  - .co.uk down + football-data.org synthetic history (190 E0 matches)
    → league fits, fixtures load, Dixon-Coles prediction works.
  - both history sources down + ESPN up → degraded mode, fixtures load,
    prediction is ClubElo, no old error message.
  - history and ESPN both down → `available` False with the honest
    "fixtures unavailable" message.
  - football-data.org parser + history fetch (mocked API, cached second
    call makes no more requests).

### Verification

- Full suite: **64 passed** (60 before + 4 new), 0 failures.
- App starts (`SKIP_DATA_LOAD=1`): `/healthz` and `/api/status` 200;
  `/api/sports/football` 503 only because data loading is skipped in
  that check, as before.

### What still needs checking live (after the next deploy)

- On Render, confirm `/api/status` shows `football.degraded: false`,
  `history_source` including football-data.org, `leagues_fitted` ≥ 8,
  and the Football tab listing fixtures. If `degraded` is still true,
  the tab will still load (ClubElo predictions), but league models are
  missing — check the football-data.org key and rate limit then.

### Second fault found after that deploy (9 Dec 2026, ~20:44 GMT)

Deploy dep-dccrqmvb9u1s739uthd0 (commit 4bebb9d, "Deploy succeeded |
Live", 20:43:07 GMT) was live, but the Football tab STILL showed the
exact old error, zero fixtures, "All competitions" only — even after
Try again, a 30s wait, and reload. The fix above was in the deployed
code, so the error could not have come from the new code path: the
string "did not return enough results" no longer exists in any live
code path (only in a comment and in tests asserting it never appears).

What actually happened — two layers, both verified in code:

1. **Stale snapshot poisoning (the real second bug).** On boot the app
   restores its API snapshot from Postgres (`snapshot.load()` in
   `_restore()`) BEFORE `hub.load()` runs, and `hub.loaded` only flips
   true after all 9 sports load sequentially. While not loaded, the
   `last_known` middleware serves the snapshot for every cacheable GET
   — including `/api/sports`, whose saved copy was written by the OLD
   code run: football `available:false` with the old fatal error. The
   frontend shows `sport.error` verbatim, so the user saw the old
   error as if it were today's answer. Try again / reload just
   re-serve the same stale snapshot. The phone makes it worse:
   `app/static/js/app.js` also caches responses in localStorage
   (`LSC`), including stale ones.
2. **Cold start is minutes long, so the stale window is wide.**
   `/healthz` at 20:44 GMT — a minute after the deploy — still said
   `{"ok": true, "loaded": false}`. Football alone spent ~80s on
   doomed retries: `cached_bytes` (3 attempts) × `http_get`
   (3 attempts, with 1s/2s sleeps) per .co.uk season zip, plus the
   fixtures.csv, before the football-data.org fallback (8 calls × 6s
   pacing) and ~250 uncached ESPN scoreboard calls even started.
   A 30s wait was nowhere near enough; the app self-heals once load
   finishes (`rdk:fresh` reloads sports when /healthz says loaded),
   but nothing told the user that.

What changed for this second fault (uncommitted, not pushed):

- **`app/main.py`** — new `_neutralise_stale_sports()` + `STALE_SPORT_MESSAGE`:
  when the middleware serves a stale `/api/sports` or
  `/api/sports/<id>` snapshot while the hub is still loading, any
  sport with `available:false` has its `error` replaced serve-time
  with "Updating data — the first load after this deploy is still
  running. Fixtures will appear when it finishes." The stored
  snapshot is never changed; healthy sports pass through unchanged.
- **`app/store.py`** — `http_get()` and `cached_bytes()` take an
  `attempts` parameter (default 3, unchanged behaviour elsewhere).
  `attempts` now bounds the total retries instead of multiplying
  (was 3 cached_bytes attempts × 3 http_get attempts).
- **`app/sports/football.py`** — the six .co.uk season zips and
  fixtures.csv now call `cached_bytes(..., timeout=10, attempts=1)`:
  one short attempt each, ~80s of doomed retries removed from every
  cold start. A cache hit is still used when one exists.
- **`app/integrations/football_data_org.py`** — no 6s pacing sleep
  after the last of the 8 competitions.
- **`tests/test_cold_start.py`** (new, 6 tests): stale `/api/sports`
  and `/api/sports/football` snapshots have the dead error rewritten
  to the updating message (stored snapshot untouched, healthy sports
  unchanged); `cached_bytes(attempts=1)` makes exactly one HTTP
  attempt; the .co.uk loader makes one short attempt per season/file;
  football-data.org pacing sleeps 7 times for 8 competitions.
- **`tests/test_store.py`** — its `fake_get` now accepts the new
  `attempts` keyword (same behaviour).

Verification: full suite **70 passed** (64 before + 6 new), 0
failures; app starts with `SKIP_DATA_LOAD=1`, `/healthz` 200,
`/api/status` 200 with the football block present.

Live checks NOT completed in this run (no access key available to
this agent): `/api/status` and `/api/sports/football` are gated by
the owner access hash, so they could not be read here — `/healthz`
(public) was the only live endpoint read, and it said `loaded:false`
at 20:44 GMT. After the next push + deploy, check in the signed-in
browser: (1) during the cold start the Football tab must show the
"Updating data…" message, never the old .co.uk error; (2) once
`/healthz` says `loaded:true` (allow several minutes for the first
load after a deploy — the disk cache is wiped each time), the
Football tab must list fixtures and `/api/status` must show the
football block as in §9 above.

Files to push next (changed since GitHub commit 4bebb9d):
`RDK_IMPROVEMENTS.md`, `app/integrations/football_data_org.py`,
`app/main.py`, `app/sports/football.py`, `app/store.py`,
`tests/test_store.py`, `tests/test_cold_start.py`.
(`tests/test_football_fallback.py` is already on GitHub in 4bebb9d.)

- The football-data.org free plan returns at most the current season
  (~15 rounds in December), so fitted leagues are thinner than the old
  six-season .co.uk sample. Predictions stay honest (confidence falls
  with short samples), but do not compare RDK's accuracy to Ricardo's
  BETS until its own locked record grows.
- The .co.uk zips are still tried first on every load; if that host
  becomes reachable again from Render, history silently goes back to the
  fuller sample and `history_source` will say so.
