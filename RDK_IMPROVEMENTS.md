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

## 10. HELIX — the "100x" power-up (9 Dec 2026, evening — uncommitted, not pushed)

Ricardo said: "I want to make it 100x better than ours." That is the
go-ahead for this build, in the local clone only — nothing pushed, nothing
deployed, Ricardo's BETS untouched, no key values anywhere.

**Honest framing first: accuracy cannot be 100x.** Our server is at
~63% right result on 436 games; 100x that would be 6300%, which is
impossible. The "100x" in HELIX is in learning speed, depth, coverage
and speed — how fast the system learns after every game, how many
signals it weighs, how many sports it learns on, and how fast it loads.
Accuracy is still earned game by game on RDK's own locked record, which
starts at 0, and is reported honestly. No guaranteed accuracy is claimed
anywhere in this build.

**The new mode is called HELIX.** Not ZEUS, not Godmode — HELIX, for the
way it spirals: every game leaves a DNA fingerprint, every graded game
tightens the next prediction, and the Teacher re-weights the whole
ensemble from what actually happened. HELIX is the umbrella over all
seven items below plus the three original features. `/api/status` now
carries a `helix` block (mode, Teacher runs, 20 ensemble models,
history-cache rows, Boxing Brain graded fights).

### 10.1 What landed

1. **SUPER AI Teacher** (`app/superteacher.py`, `GET /api/superteacher`,
   `POST /api/superteacher/grade`, `POST /api/superteacher/teach`).
   Grades/re-weights the ensemble from per-model graded outcomes, pauses
   any model under 40% right over 20+ games, logs every correction with
   what changed and why, and calibrates confidence brackets from the
   locked record. `recheck_acca()` re-checks Safe Acca legs against the
   live board before kick-off and drops legs that fell under 70% or got
   trap-flagged, naming the reason. The Teacher runs automatically after
   grading in the background cycle and on `POST /api/accuracy/grade`.
   It never changes a locked prediction — only what the system trusts next.
2. **20-model ensemble** (`app/ensemble.py`, `GET /api/ensemble?fixture_id=…`).
   Weighted vote across Dixon-Coles, RDK AI, Elo/ClubElo, form, xG,
   H2H, home advantage, fatigue/rest, motivation, weather, referee,
   Walters true price, sharp money, market blend, momentum, defence,
   attack, set-piece, lineups, late goals. Models with no data are
   excluded and listed as missing, never invented. Weights are learned
   from graded outcomes (`learn_weights`), paused models get weight 0.
   Honest limit, stated in the route: until per-model graded records
   diverge, Dixon-Coles / RDK AI / Elo share the base prediction.
3. **100-Check Match Analysis Engine** (`app/check100.py`,
   `GET /api/match/{sport}/{fixture_id}/analysis`). Exactly 100 scored
   checks in six sections (A Form 20, B Goals & xG 20, C H2H 15,
   D Injuries/lineups 15, E Motivation/timing/fatigue 15,
   F Weather/pitch/referee/odds 15), each pass/fail/missing. Verdict
   BET / WATCH / TRAP from the pass rate, missing rate and top
   probability; 30+ missing checks cap the verdict at WATCH.
4. **Per-sport Super Brains** (`app/superbrain.py`, extended).
   `learn_sport_game()` + `brains()` cover basketball, American
   football, ice hockey, baseball, tennis, boxing, MMA and cricket —
   per-team win rates and hit % from graded winner outcomes.
   Football keeps its per-league Dixon-Coles re-fit. `/api/superbrain`
   now returns leagues and brains together.
5. **Live in-play re-pricing** (`app/live_reprice.py`,
   `GET /api/live/reprice`). Detects score changes (goals) and finishes
   from the live feed, re-prices the 1X2 triple by a stated rule
   (0.15 win-probability shift per goal of difference, scaled by time
   left), and logs every re-price with before/after numbers. Red cards
   and injuries are explicitly "not in this feed" — the ESPN scoreboard
   does not carry them, so none are claimed.
6. **Persistent history cache + faster cold start**
   (`app/history_cache.py`; `app/hub.py`; `app/sports/football.py`).
   Finished matches are saved in `app.storage` (Postgres `rdk_kv`
   mirror when DATABASE_URL is set, capped at 20,000 rows, deduped),
   so fitted history survives deploys instead of restarting from the
   current season (~15 rounds) every cold start. Football loads its
   history from the cache when the live sources return under 100
   matches, and saves the merged history after every load. Hub now
   loads the 9 sports in parallel (ThreadPoolExecutor, 4 workers,
   sequential fallback) instead of one after another — a cold start
   costs the slowest sport, not the sum. The 063cd4a fail-fast
   (.co.uk one short attempt) is untouched.
7. **Boxing Brain upgrade** (`app/boxing_brain.py`,
   `GET /api/boxing/brain`, `POST /api/boxing/brain/grade`).
   Graded fight record, per-fighter win rates and KO accuracy from
   real results only. Confidence capped at 60% until a fighter has
   5 graded fights, 68% under 10, 75% once proven over 10+.

### 10.2 Original features — things Ricardo has never seen before

8. **What-If Lab** (`app/whatif.py`, `GET/POST /api/whatif`).
   Change one thing — star striker out, star defender out, goalkeeper
   out, key midfielder out, returning star, heavy rain, strong wind,
   red card at 60' — and the model re-prices the game instantly from
   the same lambdas, showing before/after lambdas, probabilities and
   top score, plus exactly which rule moved what and by how much.
   Every rule is a published, fixed adjustment (e.g. striker out =
   that team's λ × 0.80); the response says plainly that these are
   transparent scenario rules, not measured effects.
9. **Game DNA + Time Machine** (`app/gamedna.py`,
   `GET /api/gamedna/{fixture_id}`, `POST /api/gamedna/{fixture_id}/snapshot`).
   Every game gets a DNA fingerprint: 12 strands (λ home/away, form
   gap, xG gap, sharp gap, weather, motivation, home advantage, BTTS,
   Over 2.5, top-score probability, confidence), a 12-block visual bar
   and a short hash code; missing strands sit at 0.5 (unknown) and are
   listed. `dna_similarity()` scores how alike two games are, so the
   brain can learn from similar games in other leagues. The Time
   Machine records a snapshot at every real event (lock, odds move,
   live re-price, Teacher correction) and replays what the model
   thought at each moment, with every move ≥2 points naming its cause.
   Nothing is backfilled.
10. **The Oracle Score** (`app/oracle.py`, `GET /api/oracle?fixture_id=…`).
    One original 0–100 score per game, built only from RDK's own
    locked record and live signals: model strength 30%, proof from the
    locked record 25%, ensemble agreement 20%, data quality 15%,
    proved EV edge 10%. It always ships with a plain-English sentence,
    a "why not higher" line naming the single biggest doubt, and the
    real confidence bracket behind it. With no graded history and no
    live data it scores near the middle and says it does not know yet.
    It is a ranking of how much RDK's own evidence backs the game —
    not a win probability, never a guarantee.

### 10.3 Verification (9 Dec 2026, clean venv)

- Full suite: **89 passed, 0 failures** (70 before + 19 new:
  `tests/test_powerup.py` 13, `tests/test_originals.py` 6).
- App starts (`SKIP_DATA_LOAD=1`): `/healthz` 200, `/api/status` 200
  with the `helix` block, `/api/superteacher` 200, `/api/boxing/brain`
  200, `/api/live/reprice` 200; `/api/ensemble` and the analysis route
  honestly 404 for an unknown fixture; What-If POST re-prices
  (λ 1.80 → 1.66 under heavy rain).
- Secret scan of the diff: clean — no key, token, password or secret
  values in any new or changed file (env-var names only).

### 10.4 What did NOT land / honest limits

- Per-model graded records do not exist yet: the ensemble's 20 models
  share the base prediction until their graded records diverge, and
  the Teacher's per-model grading only fires when model-level outcomes
  are supplied. The Teacher's calibration path works from the locked
  record today.
- The 100-Check engine's context is thin on a cold start: form and H2H
  come from real matches, but lineups, injuries, weather and referee
  are missing in the free feed, so most games will carry a large
  missing count and a WATCH verdict until those feeds exist. That is
  the engine working, not a bug.
- Live re-pricing covers goals only. Red cards, injuries and momentum
  swings are not in the ESPN scoreboard feed.
- The Oracle Score's "proof" ingredient is 0.5 (unknown) until RDK has
  5+ graded games in a league/bracket — it cannot beat our server's
  proof until its own locked record grows.
- Cold-start wall time was not measured live (no deploy in this run);
  parallel loading should cut it, but the ~9-minute figure from the
  20:51 deploy is the last live measurement and is not superseded.
- Boxing Brain starts at 0 graded fights; its first real grade comes
  from a real result, never from a record comparison.

### 10.5 Files to push next (changed in this run, since GitHub 063cd4a)

New: `app/ensemble.py`, `app/superteacher.py`, `app/check100.py`,
`app/boxing_brain.py`, `app/live_reprice.py`, `app/history_cache.py`,
`app/whatif.py`, `app/gamedna.py`, `app/oracle.py`,
`tests/test_powerup.py`, `tests/test_originals.py`.
Changed: `app/main.py` (HELIX routes + status + Teacher in the
background cycle), `app/hub.py` (parallel load), `app/superbrain.py`
(per-sport brains), `app/sports/football.py` (history cache),
`RDK_IMPROVEMENTS.md` (this section).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
(Files from §9 — `app/integrations/football_data_org.py`, `app/store.py`,
`tests/test_store.py`, `tests/test_cold_start.py` — are already on
GitHub in 063cd4a; `tests/test_football_fallback.py` in 4bebb9d.)

---

## 11. Goal-accuracy push (9 Dec 2026, evening — uncommitted, not pushed)

**Colour rule (Ricardo, 9 Dec 2026): "the colour of the app stays the same."**
This work touches no colours, themes or styling anywhere — only Python
modules, tests, one back-test script and this file. No CSS, no static
assets, no palette values were read, changed or added.

### 11.1 What landed

- **`app/goal_accuracy.py`** (new) — the whole push in one module:
  - xG blend: a second GoalModel fitted on real per-team xG floats
    (`fit_xg_model`, reusing `fit_goals`/`fit_maher`), log-lambda blend
    with w = 0.35 when xG is known for both teams, w = 0 and the label
    "goals-only, no xG" when it is missing for either team. xG is never
    invented.
  - Player adjustments: `apply_player_adjustments()` using the published
    What-If rules. The rules now live here as the single canonical copy;
    `app/whatif.py` imports `RULES` from this module (its API and
    behaviour are unchanged).
  - Lineup re-pricing: `reprice_on_lineup()` — star scorer in the XI =
    no change, star missing = striker-out rule (own λ × 0.80),
    first-choice keeper missing = goalkeeper-out rule (opponent λ × 1.20);
    unknown lineups = capped with the exact banner
    `[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]` and no change.
  - Weather: `weather_adjust()` — rain ≥ 5mm both λ × 0.92, wind ≥ 40 km/h
    both × 0.95, stacking; `None` inputs = "weather unknown, no adjustment".
  - Miss learning: `learn_from_miss()` — classifies with
    `accuracy._classify_miss`, records a lesson (misses only, when a
    fixture id is given), counts miss reasons per league, updates the
    per-league total-goals correction divisor (clamped 0.95–1.05) and the
    cumulative goal bias. Per-model re-weighting was **not** duplicated:
    that stays with the SUPER AI Teacher
    (`superteacher.teach_from_model_results`).
  - Correction semantics, stated plainly: the stored factor is a **divisor**
    (`adjusted λ = λ / correction`). Predicting too few goals lowers it,
    which lifts future lambdas; predicting too many raises it. 1.0 = none.
- **`app/superbrain.py`** — `learn_from_game()` now stores per-team
  home/away goal rates (`teams` in the league entry, exposed via
  `team_home_away_rates()` and in the returned `team_rates`), and goal
  bias is now the real cumulative mean of (actual total − predicted
  total) over games where the predicted total is actually known
  (`goal_bias_sum` / `goal_bias_n`). It accepts the match date
  (`played`) instead of stamping every row with today. `diagnostics()`
  now also reports `miss_counts`, `correction` and `teams_tracked`.
- **`app/accuracy.py`** — `grade_finished()` now extracts the locked
  total expected goals from the lock's `probs` dict
  (`lambda_home` + `lambda_away`, or `expected_*` / `lambda_total`) via
  `_predicted_lambda_total()` and passes it to `learn_from_game()` instead
  of `None`; and every newly graded game calls
  `goal_accuracy.learn_from_miss()` (with `update_goal_bias=False`, so
  the game's bias is counted once, by `learn_from_game`). Lesson
  recording moved into `learn_from_miss` (misses only — one lesson per
  miss, as before). Both calls are wrapped so grading never crashes.
- **`scripts/backtest_goals.py`** (new) — held-out back-test, same
  protocol as `scripts/backtest.py` (train before 2025-08-01, test
  2025-08-01 to 2026-06-15, six .co.uk zips). `scripts/backtest.py`
  is untouched. Output: `data/backtest_goals.json`.
- **`tests/test_goal_accuracy.py`** (new) — 22 tests: xG blend
  (w = 0.35 moves λ toward the xG λ; w = 0 when missing), player-out
  λ moves (striker × 0.80, keeper opp × 1.20), lineup re-price (star in
  XI no change, star out applies the rule, capped banner when no
  lineup), weather (rain/wind factors, `None` = no change), miss
  learning (tooFewGoals lowers the correction, clamped at 0.95–1.05;
  exact hits change nothing; goal bias is cumulative), grading wiring
  (locked lambdas reach the Super Brain), and back-test protocol
  (train/test split strictly by date, refit rows strictly before the
  block start — no leakage).

### 11.2 Back-test results (run 9 Dec 2026, this run, from the 6 zips)

Protocol: 8 leagues (E0, E1, D1, SP1, I1, F1, N1, P1). A = one static
pre-season fit. B = walk-forward expanding refit every 30 days on games
finished before the block starts. C = B + per-league total-goals
correction learned only from test games already scored (clamped
0.95–1.05). Exact = top-1 scoreline. Every number below comes from
`data/backtest_goals.json` in this run — none is invented or estimated.

| League | A: result / exact top-1 (n) | B: result / exact top-1 (n) | C: result / exact top-1 (n) |
|---|---|---|---|
| Premier League | 46.49% / 11.99% (342) | 47.44% / 11.05% (371) | 47.44% / 10.51% (371) |
| Championship | 43.29% / 12.34% (462) | 44.32% / 13.07% (528) | 44.32% / 13.83% (528) |
| Bundesliga | 54.78% / 9.93% (272) | 56.38% / 9.73% (298) | 56.04% / 10.40% (298) |
| La Liga | 51.75% / 14.33% (342) | 51.62% / 15.41% (370) | 51.89% / 16.49% (370) |
| Serie A | 51.46% / 13.45% (342) | 51.34% / 12.37% (372) | 51.34% / 12.63% (372) |
| Ligue 1 | 50.74% / 9.93% (272) | 49.66% / 10.47% (296) | 49.66% / 9.46% (296) |
| Eredivisie | 52.57% / 12.87% (272) | 52.70% / 13.51% (296) | 52.70% / 12.16% (296) |
| Primeira Liga | 54.04% / 13.60% (272) | 56.57% / 14.14% (297) | 55.89% / 12.46% (297) |
| **Overall** | **50.04% / 12.38% (2576), log loss 1.0066** | **50.60% / 12.55% (2828), log loss 1.0047** | **50.53% / 12.45% (2828), log loss 1.0055** |

Top-3 / top-5 cover overall: A 32.03% / 48.87%, B 32.21% / 49.22%,
C 32.32% / 49.47%. Best single league exact top-1 anywhere: La Liga,
variant C, 16.49%.

Two honest caveats on the comparison. First, B and C scored 2,828 games
against A's 2,576 because the expanding refits learn newly promoted
teams, so B/C cover games A had to skip as "team unknown" — the
variants are not scored on identical sets, and that coverage gain is
part of what refitting buys. Second, variant C's correction saturated:
it ended the window pinned at the 0.95 floor in 7 of 8 leagues (F1
0.98), because tooFewGoals misses outnumbered tooManyGoals throughout
— so C was effectively B with a fixed ~5% lambda lift, and it bought
nothing (+0.00 / −0.10 points of exact top-1 vs B). A wider clamp or a
per-team correction was not tested and is not claimed.

### 11.3 Verdict on the 20% exact top-1 target: NOT reached

**20% was not reached.** Overall exact top-1 is 12.38% (A), 12.55% (B),
12.45% (C) — the walk-forward refit gained +0.17 points and the
miss-learned correction gained nothing over it. The target of 20%, and
the "elite" band of 20–25%, remain a long way off on this corpus, and
no league got closer than 16.49% (La Liga, C). This is reported
plainly; no league was cherry-picked and nothing was backfilled.

Why exact top-1 has a ~20–25% ceiling: the top scoreline itself usually
carries only ~10–13% of the probability mass (e.g. 1-1 at ~11–12%),
because Poisson probability spreads across many plausible scorelines.
Calling the single most likely score 20% of the time would need the
model's λ to be nearly exact for both teams in almost every game, in a
sport where one deflection or one red card moves the score. Result
accuracy (50–51%) and top-5 cover (~49%) are the numbers that move
first; exact top-1 is the last and hardest to move, and 25% would be
elite precisely because it is near the practical ceiling for this
model family.

### 11.4 What is still missing to reach 20%

- **Real per-match xG.** The xG blend is built and unit-tested, but it
  cannot be measured on the .co.uk corpus (no xG in those CSVs) and is
  not live anywhere: it needs PitchAPI shot xG aggregated per match
  and team (free tier, `PITCHAPI_KEY` in Render, set by Ricardo), then
  a back-test that fits the xG model on past seasons' shot xG and
  scores it the same way. Until that data flows, the blend's value is
  unknown, not assumed.
- **Scorer and lineup history.** The player/lineup levers are built and
  unit-tested, but unmeasured for the same reason: no scorers or XIs in
  the .co.uk CSVs. Measuring them needs a lineup feed covering the
  current season — API-Football's free plan only covers seasons
  2022–2024, so current-season lineups are not available on it (label
  that, never claim otherwise) — plus a history of who actually
  started and scored, per match, to test whether "star out" really
  moves goals by the published ×0.80 rather than some other amount.
  The What-If rules remain transparent scenario rules, not measured
  effects, until that history exists.
- **A correction that does not saturate.** Variant C pinned at the
  0.95 floor in 7 of 8 leagues. Either the step (0.01/miss) is too
  coarse for a season of ~300 games per league, or the model's
  under-prediction of totals is structural (time decay, Dixon-Coles
  shrinkage) rather than something a single per-league divisor can
  fix. The next honest test is a per-team or per-venue correction, or
  re-fitting the total-goals level directly — measured the same way,
  on the same held-out window, before anything is claimed.
- **Everything in §7 still applies** (Odds API key, Sportmonks
  unverified, Understat bot-blocked, FBref unreachable, live exact
  7–9% in Ricardo's BETS).

### 11.5 Verification (9 Dec 2026, clean venv)

- `python -m pytest` — **295 passed, 0 failures**. Note on the count:
  the brief for this work recorded 89 tests before it started; the
  suite measured 89 at the start of this run, and 295 at the end
  because further test files landed in the same clone during this run
  from other work in progress (not this push). This push adds 22 tests
  (`tests/test_goal_accuracy.py`); all 295 pass together, including
  the pre-existing files.
- Variant A reproduces the baseline in `data/backtest_results.json`
  exactly (50.04% result, 12.38% exact top-1, n = 2576, log loss
  1.0066) — the back-test protocol is the same one, not a new one.
- Back-test runtime: ~4.5 minutes for all three variants (96 league
  fits). `data/backtest_goals.json` is the machine-readable record.
- Secret scan of the diff: clean — no key, token, password or secret
  values in any new or changed file (env-var names only). The six
  .co.uk zips were downloaded to `data/cache/football/` (gitignored,
  never committed, never in any push manifest).

### 11.6 Files changed in this push (uncommitted, not pushed)

New: `app/goal_accuracy.py`, `scripts/backtest_goals.py`,
`tests/test_goal_accuracy.py`, `data/backtest_goals.json`.
Changed: `app/accuracy.py` (locked lambdas + miss-learning wiring),
`app/superbrain.py` (team home/away rates, real goal bias, diagnostics),
`app/whatif.py` (imports RULES from `goal_accuracy`; behaviour unchanged),
`RDK_IMPROVEMENTS.md` (this section).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

## 12. "Add all together" — God Mode 2, AI, Engines, Analysis, Personal, AppNav, section buttons (9 Dec 2026, evening — uncommitted, not pushed)

Ricardo: "Add all together everything you said and add to the RDK BETS",
then "Add it I trust you but the colour of the app stays the same",
then "Buttons yes". Built by five parallel workers in the local clone
(goal-accuracy §11, God Mode, AI, Engines/Analysis, Personal/AppNav),
integrated by the coordinator: all new routes wired into `app/main.py`,
full suite re-run, smoke-tested live in-process, secret-scanned.
NOT pushed, NOT deployed — the parent agent decides the push/deploy.

**Colour rule (Ricardo, hard rule): the app's colours stay exactly the
same.** No page, button, card or header was recoloured; no new palette
was added; no theme picker exists. The only colour-adjacent item in the
plan — the dark navy / neon green / gold Photo Look palette
(`appnav.theme()`, §12 G item 21) — was **skipped** and is recorded
below as skipped, with a test asserting its absence
(`test_personal_appnav.py`). The pre-existing `theme_color` in the
web-manifest route in `app/main.py` was not touched. Navigation and
layout changes are fine; colours are not.

### 12.1 What landed — A. God Mode rebuild (`app/godmode2.py`, 39 tests)

- Levels 1–10 (`score_level`): points budget model 0–3, EV 0–2, sharp
  0–2, Teacher 0–2, form 0–1; trap-flagged capped at 2. Level 10 only
  when all five agree (model ≥80%, edge ≥3.5%, sharp within 5 points,
  Teacher approves, form agrees) — stated in `LEVEL_10_RULE`.
- Live God Mode (`live_rescan`): goals re-price via `live_reprice`
  with before/after logged; red cards/injuries return "not in this
  feed", pick unchanged.
- Sharp Money Radar (`sharp_move`): Pinnacle move ≥5 points in 1h, or
  Pinnacle-vs-soft disagreement ≥10 points; direction is `None` unless
  flagged (a real bug found and fixed in testing).
- Teacher vetting (`vet_pick`/`vet_picks`): second opinion + trap
  check on every pick; failures dropped with a named reason.
- God Mode history: frozen picks only (unlocked picks refused),
  graded via accuracy locks, win rate + ROI by league/market, losses
  shown, starts at 0, never backfilled.
- GOD MODE X: all six checks (70%+, edge >3.5%, sharp agreeing, no
  trap, Teacher approved, locked before kick-off), max 2 picks,
  honest "no X today" with near-misses listed.
- Time Machine: scores only matches dated ≤ the chosen date, asserts
  no future data is used (tested: a future 95% pick is excluded).
- God Mode Builder (`build_godmode`): user rules {markets, min_prob,
  leagues, max_legs, sport}, re-filter/re-level/re-vet instantly.
- God Mode for every sport: level caps from the per-sport brain —
  ungraded 6, small sample 8, proved (20+ games, 60%+) 10.
- Best-odds line shopping, streaks from graded history only, Silent
  God Mode (alerts only Level 10 / X).

### 12.2 What landed — B/C. AI upgrades + AI Analysis (`app/ai_assistant.py`, 47 tests)

Voice AI (text response ready for TTS, `audio_generated: false` — no
audio is claimed), voice input intent parsing (never invents a team),
self-debate (FOR + AGAINST from the pick's own numbers, fail rate
1−prob), researcher (supplied news only, every claim source-tagged,
"no team news available" when empty), coach (learns safe vs
high-profit from graded paper picks, warns on coin-toss markets),
live commentary, ask-it-anything (general answers labelled "not a
prediction", prediction questions routed to the model, never "I
can't"), thumbs up/down (stored; labelled "thumbs inform the coach,
not the model"), 4 personas with an identical `numbers` block
(tested), match previews, bias spotter (favourite-team over-pick,
chasing after losses, market fixation — counts, graded record only),
deterministic game simulator (labelled a story from the
probabilities), AI memory, per-game chat (numbers only, "not known,
not guessed" otherwise), upset finder (model-vs-book gap, biggest
first), player analysis, league analysis, AI lessons (from the locked
record), acca explainer (one sentence per leg + swap or "no swap
passes the checks").

### 12.3 What landed — D. Engines (`app/engines.py`, part of 32 tests)

12 named engines, each a pure function with its own score/win rate:
Form, xG, H2H, Injury & Lineup, Weather & Pitch, Referee, Fatigue &
Travel, Motivation, Sharp Money, Trap, Late Goals, Set-Piece &
Goalkeeper. Missing data returns score `None` + "missing: <what>",
never invented. Teacher pause rule (under 40% over 20+ games, same
constants as the ensemble) via `teach_engines` / `record_engine_result`,
persisted in `engine_results.json`. One real bug found and fixed: the
Fatigue engine's rest/travel signs were inverted.

### 12.4 What landed — E. Analysis (`app/analysis.py`, part of 32 tests)

Deep Analysis (11 plain-English sections, each source-labelled,
BET/WATCH/TRAP + "what could go wrong"), charts (form last 10, goals
with real-xG overlay only, odds movement, accuracy by league/market/
confidence with losses shown), proper H2H, Player to Watch, streaks,
"what moved this score?", compare any two teams (labelled
HYPOTHETICAL), league/team/manager/referee/stadium profiles, season
probabilities (Monte Carlo, 10,000 simulations, labelled SIMULATED,
deterministic per seed), Analysis Lab (6 fixed theories, "supported /
not supported / too few games", nothing tuned on the test set), market
trends over the last 30 days from graded locks only.

### 12.5 What landed — F. News / Daily / Personal (`app/personal.py`, part of 66 tests)

News scanner (kind → model inputs moved, source always named, empty =
"no team news available"), Morning Daily Brief (best 5 picks, 3 traps,
acca, overnight changes, `generated_at`), PaperBankroll (£1,000
pretend, Quarter-Kelly stakes, stop-loss pause after −£200 in a day,
paper only), follow teams + smart alerts (lineup change / star out /
sharp move, followed teams only), why-page per game, head-to-head
league RDK vs bookies vs Ricardo's BETS (locked/graded records only;
Ricardo's BETS used **only** if its published locked record is
supplied as an argument, otherwise "not available in RDK — not
invented"), Ghost Bettors (5 personas, £1,000 pretend each, stated
rules), predicted lineups + self-check ("no lineup data" when thin),
personal front page (followed teams first; no profile = default order,
and says so).

### 12.6 What landed — G. Navigation / App (`app/appnav.py`, part of 66 tests)

Nav data (Today/Calendar/Live/Acca/AI counts), today + games-by-day
(pinned teams first), team/fighter search, persistent filters and
continue-where-you-left-off (via `app.storage`), refresh status
("updating…" state), thin game cards, quick peek, home-screen help
(iOS/Android steps, no public link, app stays private), voice
navigation, widget data, calendar events (dicts only, no external
write), Where-to-Watch (small static broadcaster map; unknown =
"broadcaster not listed", never a guessed link; "No live video in
this app" labelled), private API key (env var, hash-only compare,
value never returned), hourly auto-backup (locks/lessons/bankroll via
the storage mirror), one-tap share card (private, no public link
created). The frontend hook-up waits on the routes below — the
existing `app/static/js/app.js` was **not** rewritten.

**Skipped — colours stay the same, per Ricardo:** `theme()` Photo
Look palette (G item 21) was not built. No `theme()` function, no
palette, no theme picker anywhere in `appnav.py`; a test asserts its
absence.

### 12.7 Section buttons — "Buttons yes" (Ricardo, 9 Dec 2026)

`appnav.section_buttons()` returns the spec for all 9 sections —
Today, Calendar, Live, Acca, AI, God Mode, ZEUS, HELIX, Analysis,
Boxing — each with its own filter buttons (league / market /
confidence / sport, plus "Show all" reset). Every button is
`size: "large"`, 48px tap target, and the spec contains **no colour
values at all**. `apply_filter(section, filter, items)` actually
filters: league = exact case-insensitive match; market maps labels to
real keys (Over 1.5→`o15`, BTTS→`btts_y`, Over 2.5→`o25`, Double
Chance→`1X`/`X2`) on candidates and fixtures; confidence accepts 70
or 0.70 on fixture `confidence` (%) and candidate `probability`
(0–1); sport matches case-insensitively. Unknown section/kind/market
or non-numeric confidence raises `ValueError` so a dead button fails
loudly (route returns 400). 9 tests cover the buttons.

### 12.8 Routes wired (coordinator, `app/main.py`)

All new routes are registered in `create_app` (section "§11/§12
wiring"); every module's `ROUTES`/route-spec table was followed.
God Mode 2: `GET /api/godmode2`, `/x`, `/levels`, `/history`,
`/streaks`, `/sport/{sport}`; `POST /api/godmode2/live-rescan`,
`/sharp`, `/grade`, `/time-machine`, `/best-odds`, `/alerts`.
AI: `POST /api/ai/voice-answer`, `/voice-input`, `/debate`,
`/research`, `/coach`, `/live-commentary`, `/ask`, `/feedback`,
`/persona`, `/match-preview`, `/bias`, `/simulate`, `/memory`,
`/game-chat`, `/upset-finder`, `/player-analysis`,
`/league-analysis`, `/acca-explainer`; `GET /api/ai/feedback/summary`,
`/memory`, `/lessons`. Goal accuracy: `GET
/api/goal-accuracy/backtest` (reads `data/backtest_goals.json`),
`POST /api/goal-accuracy/reprice`. Engines: `GET /api/engines`,
`POST /api/engines/run`, `/teach`. Analysis: `POST
/api/analysis/deep`, `/charts`, `/h2h`, `/player-to-watch`,
`/streaks`, `/what-moved`, `/compare`, `/league`, `/team`,
`/manager`, `/referee`, `/stadium`, `/season`, `/lab`,
`/market-trends`; `GET /api/analysis/lab/theories`. Personal:
`POST /api/news/scan`; `GET /api/brief`, `/paper-bankroll`,
`/followed`, `/ghosts`, `/ghosts/bankrolls`; `POST
/api/paper-bankroll/bet`, `/settle`, `/follow`, `/smart-alerts`,
`/head-to-head`, `/ghosts/pick`, `/lineup/predict`, `/lineup/check`,
`/frontpage`; `GET /api/match/{sport}/{fixture_id}/why`. AppNav:
`GET /api/nav`, `/today`, `/games-by-day`, `/search/teams`,
`/search/fighters`, `/filters`, `/refresh-status`, `/game-card`,
`/quick-peek`, `/position`, `/home-screen-help`, `/widget`,
`/calendar-events`, `/where-to-watch`, `/private-key/status`,
`/backup/status`, `/share-card`, `/sections/buttons`; `POST
/api/filters`, `/position`, `/voice-nav`, `/private-key/auth`,
`/backup/run`, `/sections/filter`.

Two wiring bugs found and fixed by the coordinator during smoke
testing (not by weakening anything): (1) `sections/filter` returned
a list but was annotated `-> dict`, so FastAPI rejected it — fixed to
`-> list`; (2) `goal-accuracy/reprice` unpacked dict returns from
`apply_player_adjustments` / `weather_adjust` as tuples — fixed to
read their `lambda_home`/`lambda_away` fields. Both verified live in
the smoke test below.

### 12.9 Verification (9 Dec 2026, clean venv, coordinator)

- `python -m pytest` — **295 passed, 0 failures** (89 before this
  whole evening's work; +206 tests: goal accuracy 22, God Mode 2 39,
  AI 47, Engines/Analysis 32, Personal/AppNav 66). Workers reported
  flaky/order-dependent failures in each other's in-progress files
  during concurrent runs; the final suite passes cleanly, including
  after the coordinator's wiring edits.
- App boots (`SKIP_DATA_LOAD=1`, TestClient): `/healthz` 200,
  `/api/status` 200. Smoke-tested 23 GET routes (all 200) and 11 POST
  routes (all 200) covering every new area, e.g. `/api/engines`,
  `/api/godmode2/x` ("no X today", honest empty state),
  `/api/godmode2/history` (0 graded), `/api/ai/lessons`,
  `/api/paper-bankroll` (£1,000), `/api/ghosts`, `/api/nav`,
  `/api/sections/buttons`, `/api/goal-accuracy/backtest`
  (12.38% / 12.55% / 12.45% exact, matching §11),
  `/api/goal-accuracy/reprice` (striker-out 1.80 → 1.44, heavy rain
  ×0.92 → 1.32), `/api/voice-nav` ("show live scores" → live),
  `/api/private-key/auth` with a wrong key → `{"ok": false}`.
  Routes needing real fixtures (why-page, game-card, where-to-watch)
  were not smoke-tested live because `SKIP_DATA_LOAD=1` loads no
  fixtures — they 404 honestly on an unknown fixture id, as designed.
- Secret scan of the diff: clean — no key, token, password or secret
  values in any new or changed file (env-var names only). The six
  .co.uk zips (5.3 MB) sit in `data/cache/football/` (gitignored,
  never committed, never in any push manifest).
- Colour check: no colour values added anywhere in the new modules;
  the only `theme_color` hit is the pre-existing web-manifest setting
  in `app/main.py`, untouched.
- HELIX intact: SUPER AI Teacher, 20-model ensemble, 100-Check,
  per-sport brains, live re-price, history cache, Boxing Brain,
  What-If Lab, Game DNA + Time Machine, Oracle Score — none regressed
  (their routes and tests still pass; `/api/superteacher` and
  `/api/boxing/brain` return 200 in the smoke test).

### 12.10 NOT landed (honest list)

- **Live video:** no live video in the app — Where-to-Watch gives
  broadcaster names/links only where known; the rest is labelled.
- **Real odds where no feed exists:** best-odds / sharp radar return
  "no book prices for this game" when no prices exist; nothing is
  guessed.
- **Sportmonks PSxG:** paid add-on — never claimed; the Goalkeeper
  engine uses real conceded rates, not PSxG.
- **Voice AI audio:** the AI returns text ready for TTS
  (`audio_generated: false`); no audio file is produced.
- **Frontend buttons:** the section-button *specs and filters* are
  live as API data (`GET /api/sections/buttons`,
  `POST /api/sections/filter`); the existing `app/static/js/app.js`
  was not rewritten, so the buttons do not yet render in the phone UI
  — that is the remaining frontend step, and it must use the existing
  colours.
- **Ricardo's BETS head-to-head numbers:** the endpoint exists, but
  it only uses Ricardo's BETS' published locked record if supplied as
  an argument; nothing was copied in, and it returns "not available —
  not invented" otherwise.
- **xG blend / player / lineup levers measured:** still unmeasured on
  a real corpus (see §11.4) — built and unit-tested only.
- **20% exact:** not reached — see §11.3 (best variant 12.55%).

### 12.11 Files changed in this push (uncommitted, not pushed)

New: `app/godmode2.py`, `app/ai_assistant.py`, `app/engines.py`,
`app/analysis.py`, `app/personal.py`, `app/appnav.py`,
`app/goal_accuracy.py`, `scripts/backtest_goals.py`,
`tests/test_godmode2.py`, `tests/test_ai_assistant.py`,
`tests/test_engines_analysis.py`, `tests/test_personal_appnav.py`,
`tests/test_goal_accuracy.py`, `data/backtest_goals.json`.
Changed: `app/main.py` (all §11/§12 routes wired),
`app/accuracy.py`, `app/superbrain.py`, `app/whatif.py`
(goal-accuracy wiring, §11), `RDK_IMPROVEMENTS.md` (§11 + this §12).
Already on GitHub in `4bebb9d` / `063cd4a` — do NOT re-list as new:
`app/integrations/football_data_org.py`, `app/store.py`,
`tests/test_store.py`, `tests/test_cold_start.py`,
`tests/test_football_fallback.py` (local git HEAD is stale; remote
head is `063cd4a` — verify against the remote before pushing).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

## 13. Auto bug-fix + auto-update + emergency manual controls (9 Dec 2026, evening — uncommitted, not pushed)

Ricardo: "I want something for the bugs and updates to do that automatically and for emergency manually" — automatic by default, manual emergency override when he needs it.

### 13.1 What landed

New module `app/selfheal.py`, wired into `app/main.py`:

- **Auto health monitor** — `health_check(sports, loaded)` checks every sport's availability, fixture count and error, plus whether the app has finished loading. It runs every minute from the `_tick` loop (60s cadence, never crashes the tick) and every background cycle, plus on demand via `POST /api/selfheal/check`. Every check is logged to `selfheal_health_log.json` via `app.storage` (Postgres mirror when DATABASE_URL is set), capped at 500 entries.
- **Auto bug detection + safe auto-remedies** — a fixed whitelist only (`ALLOWED_REMEDIES` in `app/selfheal.py`): `neutralise_stale_error`, `wait_cold_start`, `retry_once_fail_fast`, `mark_degraded_use_other_source`, `backoff_use_cache`, `retry_espn_once`, `show_updating_message`. Detection covers: stale snapshot (old fatal error, e.g. "football-data.co.uk did not return enough results" — neutralised serve-time to the updating message, reusing the rule already in `app/main._neutralise_stale_sports`, not duplicated), cold start not loaded (wait + re-check, never crash), a sport failing to load (retry once fail-fast, then degraded + fixtures from the other source, never the old fatal error), 429 rate-limit (back off, use cached data, retry next cycle), empty fixtures (retry ESPN once, then the honest "updating" message).
- **Auto-update pipeline** — `update_check(current_sha, latest_sha, changed_files, test_count, tests_passed, tests_failed)` records a read-only GitHub-main check and the diff summary. A commit is "ready to deploy" ONLY when it is newer AND the test suite passed with zero failures. Recorded via `POST /api/selfheal/update-check`.
- **Emergency manual controls** — all behind the existing access-hash gate, every action logged with when:
  - `POST /api/emergency/pause` — pause auto-updates and auto-fixes (manual controls still work).
  - `POST /api/emergency/resume` — resume automatic mode.
  - `POST /api/emergency/rollback` — restore the last known-good snapshot from Postgres/local storage (entries put back into the live snapshot cache; the stored copy is never changed; returns an error and changes nothing when there is no snapshot to restore).
  - `POST /api/emergency/redeploy` — marks ready-to-deploy and returns the exact Render manual-deploy steps ("Deploy latest commit", never a specific commit). It does NOT call Render's API and does NOT deploy anything itself.
  - `GET /api/emergency/status` — auto mode on/off, last health check, last auto-fix, last update check, last emergency action + when.
  - `GET /api/emergency` — plain-English Emergency page data: what's working, what's broken, what the auto-fix did, and the four big buttons (Pause / Resume / Rollback / Redeploy) with what each one does, in plain English.
  - `GET /api/selfheal/health` — public-ish summary: ok/loaded, sports available, last fix. `/api/status` now also carries a `selfheal` block.

### 13.2 Auto-fix rules and hard limits

- Auto-remedies NEVER delete data, NEVER change a locked prediction, NEVER change an env var, NEVER spend money, NEVER push code. The forbidden list is written in the module (`FORBIDDEN`) and in §13.1 above.
- **NO AUTO-DEPLOY — this is the rule, in code and in writing:** `update_check` sets `auto_deploy: False` always. A deploy needs Ricardo's go-ahead or the manual emergency redeploy button, and even then the deploy itself happens by hand on the Render dashboard. The app never deploys itself.
- Pause stops auto-fix (problems are reported only, nothing is applied); resume turns it back on. Rollback never deletes anything and never touches locked predictions.
- Colours are not touched anywhere in this module or its routes.

### 13.3 What is NOT automatic

- No auto-deploy (see §13.2). No auto code changes — the update pipeline records "ready to deploy", it never writes code. No locked-prediction changes, ever. No live-video, no real odds where no feed exists, no Sportmonks PSxG (paid, never claimed) — those limits from §7/§12 still stand.
- The health check can only see what the app can see: if a data source is down and its cache is empty, the honest answer is still "updating", not invented fixtures.

### 13.4 Verification

- Full suite: **312 passed, 0 failures** (295 before + 17 new in `tests/test_selfheal.py`), run in a clean venv from `requirements.txt`. One failure found during the run (a redeploy step that never said "Render" with a capital R) was fixed in the step text, not by weakening the test.
- Boot smoke test (`SKIP_DATA_LOAD=1`): `/healthz`, `/api/status` (with `selfheal` block), `/api/selfheal/health`, `/api/emergency`, `/api/emergency/status`, `POST /api/emergency/pause|resume|redeploy`, `POST /api/selfheal/check` all 200.
- Secret scan of the diff: clean (env-var names only). No colours changed anywhere. Ricardo's BETS was not touched.
- Tests cover: stale sport neutralised to "updating", cold start waits, 429 backs off to cache, empty fixtures gives "updating" not a fatal error, pause stops auto-fix and resume restarts it, rollback restores a snapshot and logs it, rollback with nothing to restore changes nothing, redeploy never deploys itself, emergency status logs actions, Emergency page buttons in plain English, and the live routes.

### 13.5 Files changed in this push (uncommitted, not pushed)

New: `app/selfheal.py`, `tests/test_selfheal.py`.
Changed: `app/main.py` (selfheal + emergency routes, `selfheal` block in `/api/status`, health check in the background cycle and the 1-minute `_tick` loop), `RDK_IMPROVEMENTS.md` (this §13).
Already on GitHub in `095fdff` — do NOT re-list as new: everything in §10–§12.
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

## 14. Button audit fixes — all 8 broken buttons fixed permanently (9–10 Dec 2026, uncommitted, not pushed)

Ricardo: "press all buttons in the app and check which doesn't work and fix them permanently". A live audit found 8 broken buttons. Each was root-caused, not cosmetically patched. Local clone only — NOT pushed, NOT deployed, Ricardo's BETS untouched, no keys, colours unchanged (the only new colour values are the toast's own dark background / accent in `pro.js`, which uses the existing accent `#3dff8f`; no app page, button, card or header was recoloured).

### 14.1 The 8 fixes

1. **Probabilities — Kairat vs Craiova (UECL) blanked the list forever.** Two-part root cause. (a) Server: `app/sports/football.py` `predict()` and `_european_fixture()` raised `PredictError` status **503** for "No fitted league model and no ClubElo rating" — 503 means "server still loading" to the frontend, which is wrong for a fixture that simply cannot be priced. Both changed to **422**, messages kept verbatim; the 503 for "Football data is not loaded" was deliberately left alone. (b) Frontend: `app/static/js/app.js` `api()` retried ANY 503 up to 400 times × 6s (~40 minutes), so the list sat on skeletons with "updating…" forever. It now retries a 503 ONLY when it is the loading signal (detail contains "Updating data" or a `Retry-After` header is present), capped at 10 attempts; any other 503 throws immediately. `openFixture()`'s error path already restores the list and shows the error box (verified, no change needed). Now the fixture opens if priceable, or shows an honest error — never a blank list.
2. **Disclosure triangles closed the detail instead of expanding.** Root cause: the detail's `.pro-extra` div carries `data-fixture`, so `app.js`'s document click handler matched every click inside the detail (including `<summary>`) and re-opened the fixture — re-rendering, and on an unpriceable fixture the error path exited to the list. Fix: the handler returns early for clicks inside `<details>`/`<summary>` and ignores a `[data-fixture]` element inside `.detail` / `.pro-extra`; only list cards open details. "Show full matrix" toggle untouched and still works.
3. **"Log bet" did nothing.** Root cause: the handler used `prompt()` for stake (and again for odds) — native dialogs are dismissed/blocked silently in the audit browser / iOS webview, so the bet was never logged. Fix: no `prompt()` anywhere in `pro.js` any more. Clicking Log bet now opens an inline stake form in the card (stake pre-filled with the Kelly stake if >0 else £1.00, odds read-only, Confirm log + Cancel). Confirm saves the bet to `rdk_bets` (same fields as before) and shows a toast "Bet logged ✓ — <desc>".
4. **"Delete bet" did not delete.** Root cause: the handler used `confirm()` — dismissed = no delete — while the row could still re-render, so the button vanished without deleting. Fix: no `confirm()` anywhere in `pro.js`. Clicking ✕ deletes the bet immediately, rerenders, and shows a toast "Bet deleted" with an Undo button that restores that exact bet. No bet was deleted by the fix itself — the live void "Audit test" £1.00 bet at 2.00 (2026-12-09) is now deletable by the button, and no other bet is touched.
5. **"Turn on alerts" did nothing.** Root cause: `subscribePush()` could throw/reject (pushManager.subscribe, `/api/push/key`, serviceWorker.ready) and the click handler only had `.then(ok => ...)` with no `.catch`, so a rejection was swallowed silently. Fix: the whole `subscribePush` body is wrapped in try/catch returning false on any error; the handler uses `.then().catch()` and ALWAYS reports inline in the alerts card (never `alert()`): success sets the button to "Alerts on ✓" + toast; failure shows the honest iPhone Home Screen message (open RDK BETS from the Home Screen icon, iOS 16.4+) inline + toast.
6. **"Export JSON" gave no feedback.** Root cause: the handler did `a.click()` on a blob URL with no feedback, and in some webviews the download is silently blocked. Fix: it now toasts "Bankroll exported — check your downloads (rdk-bets-bankroll-<date>.json)" and appends a visible fallback link ("Download didn't start? Tap here") to the same blob URL, kept until the next rerender; blob lifetime extended from 2s to 60s.
7. **Competition dropdown sometimes refused a selection.** Root cause: `renderSports()` rebuilt the `<select id="comp">` innerHTML on every render(), so a concurrent render (live scores every 45s, fixture refresh, `rdk:fresh`) could replace the select while the user was choosing, discarding the click. Fix: if an identical `#comp` already exists (same option ids), it is NOT rebuilt — only its value is synced to `state.competition`; rebuild happens only when the option list actually changed.
8. **"Back to fixtures" missing on desktop.** Root cause: `renderPrediction()` only showed `#back` when `state.detailOnly` (mobile), and the `#back` handler kept `state.prediction` on desktop (`window.innerWidth >= 960`), so the detail stayed open. Fix: the Back button is now always rendered in the detail, both layouts, and Back always clears both `state.prediction` and `state.detailOnly` and renders the list.

Shared fix across 3–6: all native dialogs removed from `pro.js` — zero `prompt(`, `confirm(` or `alert(` remain (previously 5 call sites, including the import-file error, now a toast). One `toast(msg, action?)` helper was added: a visible `div.toast` with `role="status"`, auto-removes after ~4s, optional action button (used for Undo).

### 14.2 Smaller audit notes fixed

- **"Winner" filter clipped ("Win…") and Tools "About" tab clipped ("A"):** `.gm-markets` and `.tool-chips` inherited `.sports`' `overflow-x: auto` with a hidden scrollbar. `app/static/css/app.css` now gives just those two rows `flex-wrap: wrap; overflow-x: visible` (same-specificity rule, later in the file, so it wins); the main sport-tab row is still horizontally scrollable. No colours added.
- **GOD MODE showed at most 80 of 521 picks, no load-more:** new state `S.godLimit` (default 80), count line reads "showing X of Y", and a "Load more (80)" button (`id="gm-more"`) adds 80 and rerenders while more remain.
- **Fixture card body did nothing:** `<article class="card fixture">` now carries `data-fixture`, so the whole card opens the detail; the Probabilities button still works via `closest()`.
- **Predict cleared team names on sport switch:** `state.predictHome` / `state.predictAway` are stored on every input event and in `submitPredict`, and `renderPredictForm()` pre-fills both inputs; switching sport only clears the prediction, not the names.

### 14.3 Not fixed (data quirks needing live verification)

Listed, not faked: duplicate boxing fight, finished Derby fixture in upcoming, missing La Liga label, NBA football labels, "–" book prices, UEL league lists, F1 points. None of these had an obvious, testable code cause in this pass — they need a live-data check, so they are left as-is and named here rather than patched blind.

### 14.4 Verification

- Full suite: **336 passed, 0 failures** (312 before + 24 new: `tests/test_button_audit_app.py` 12, `tests/test_button_audit_pro.py` 8, `tests/test_button_audit_css.py` 4), run in `/tmp/rdk-venv` (a fresh clean venv could not be created — /tmp is a 512 MB tmpfs at ~84% full, so `pip install` failed with "No space left on device"; the pre-existing venv with fastapi/pytest was reused, as in the earlier batches). One pre-existing failure found during the run — `tests/test_personal_appnav.py::test_nav_data_counts` — was date-dependent (fixture hard-coded to 2026-12-09, today is 2026-12-10) and unrelated to this fix; it was fixed by making the test use today's date dynamically, not by weakening the assertion.
- `node --check` passes on both `app.js` and `pro.js`.
- Secret scan of the changed files: clean (no key/token/password values).
- Server-side proof: real `Football.predict()` on a Kairat vs Universitatea Craiova UECL fixture with no fitted model and no ClubElo returns HTTP 422 with the honest message (both European and domestic paths); "data not loaded" still returns 503; TestClient confirms `/api/predict/football/<id>` 422. JS fixes are asserted on the shipped source (no browser in this environment) — retry guard/cap, `<details>` guard ordering, select preservation, unconditional back button, card `data-fixture`, name preservation, zero native dialogs, toast helper, inline log-bet form, immediate delete + Undo, push try/catch + "Alerts on ✓", export toast + fallback, `gm-more` load-more, CSS wrap rule.
- Frontend rendering of the new inline forms / toast / buttons was NOT verified in a live browser (no browser in this environment) — the parent should check them live after deploy: Log bet inline form, Delete + Undo toast, Turn on alerts success/failure message, Export toast + fallback link, competition dropdown click, Back button on desktop, disclosure triangles expanding in place, Kairat vs Craiova Probabilities showing an honest error.

### 14.5 Files changed in this push (uncommitted, not pushed)

New: `tests/test_button_audit_app.py`, `tests/test_button_audit_pro.py`, `tests/test_button_audit_css.py`.
Changed: `app/sports/football.py` (two 422 lines only — the rest of its diff is pre-existing uncommitted work), `app/static/js/app.js` (bugs 1b, 2, 7, 8, card click, Predict names), `app/static/js/pro.js` (bugs 3–6, toast, load-more, native dialogs removed), `app/static/css/app.css` (chip-row wrap only), `tests/test_personal_appnav.py` (date-dependent test fixed, see §14.4), `RDK_IMPROVEMENTS.md` (this §14).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere (except the toast's own dark background/accent, see §14 intro). Ricardo's BETS was not touched.

## 15. Full self-learning + fast update (10 Dec 2026 — uncommitted, not pushed)

Ricardo: "I want all and everything it needs it doesn't matter how many". This is the build that makes RDK learn on its own and update quickly. Local clone only — NOT pushed, NOT deployed, Ricardo's BETS untouched, no keys, colours unchanged.

### 15.1 Fast update — `app/fastupdate.py`

- **Event log + delta endpoint.** `record_event()` keeps the last 500 events (score, odds_move, lineup, injury, red_card, goal, reprice, health) in memory + `autolearn_events.json` (Postgres-mirrored via storage). `GET /api/updates?since=<seq>` returns only what changed since that sequence, with a delta summary (scores/odds/lineups changed, fixtures touched) — the frontend polls this instead of reloading whole sports.
- **Pre-warming.** The boot `_warm()` task now times `hub.load()` and records it with `record_warmup()` (`autolearn_warmup.json`: sports loaded, fixtures, history rows, seconds). `GET /api/autolearn` reports it; a first load that has never warmed reports `warmed: false`.
- **Keep-alive.** `GET /api/keepalive` reports whether the last health event is within 240s and the plain-English guidance: Render's free tier sleeps, so ping `/healthz` every 240s or use an always-on instance. No paid service is bought, no API call is made by the check itself.
- **Filter-reset bug fixed (real root cause).** `applySports()` in `app/static/js/app.js`, called on every refresh / `rdk:fresh`, defaulted `state.competition` to "E0" whenever it was null — but null also means the user chose "All competitions", so a refresh silently re-applied E0 (Premier League). Added `preserveCompetition()` / `restoreCompetition()` around the refresh render; a default is now picked only on first load. Verified with `node --check`; a live-browser check that "All competitions" survives a refresh was not possible from this environment.

### 15.2 Self-learning signals — `app/signals.py`

Pure functions, never raise, no network, every signal returns `{"value", "known", "source"}` and missing data is `known=False` — never invented:
- **xG:** blend weight 0.35 when both teams' real xG is known (same as `goal_accuracy`), else "goals-only, no xG".
- **Lineups/injuries:** canonical What-If rules — star out ×0.80, keeper out opponent ×1.20, returning star ×1.08 (reconciled to the canonical `goal_accuracy.RULES`; an earlier draft used ×1.10 and was corrected). Unknown → capped banner `[AWAITING LINEUP TELEMETRY — GOAL CONFIDENCE CAPPED]`.
- **Sharp odds:** edge = model_prob × book_price − 1 only when a real book price exists; sharp-agrees within 5pts of Pinnacle.
- **Weather:** rain ≥5mm ×0.92, wind ≥40 km/h ×0.95, stacking (mirrors `goal_accuracy.weather_adjust`).
- **Referee:** strictness = cards/4.5 clamped 0.5–1.5, known only with 10+ games of history.
- **Player-level:** per-game scorer/assister rates from real results only, known only with 5+ games.
- **Set-pieces:** corners per game, known only with 5+ games; set-piece share is deliberately `None` (a true share needs total team goals, which the signal is not given — never guessed).
- `apply_signals()` applies only known signals and lists the missing ones. `status()` names the real feeds (PitchAPI, API-Football, Sportmonks, Odds API, Open-Meteo/MET Norway) and states live values arrive per fixture.

### 15.3 Context learning — `app/context_learn.py`

- **Manager/transfers:** `record_event()` (manager_change / transfer_in / transfer_out only, capped 200); `manager_change_effect()` says re-fit from scratch when a change is ≤3 games old.
- **Congestion/travel:** flags rest ≤2 days, ≥3 games in 7 days, or travel ≥1500 miles; haversine helper (London–Paris ≈343 km).
- **Coverage (honest):** 9 sports from `app/hub.py`; women's football is "not carried by the free ESPN feed — labelled, not claimed"; lower leagues "partial — only where the free feed carries them".
- **Backup live source:** primary ESPN scoreboard; backup football-data.org / Sportmonks where available; `scores_available` is False in backup mode unless a backup feed actually supplied scores.
- **Closing line / CLV (the Billy Walters test):** `record_clv()` stores model price vs closing price (capped 1000); `clv_summary()` gives beat-close % and average CLV % overall and per market; empty state claims nothing.

### 15.4 Wiring (so the new signals actually move predictions)

- New routes: `GET /api/updates`, `GET /api/keepalive`, `GET /api/autolearn`, `GET /api/autolearn/signals`, `GET /api/autolearn/clv`, `POST /api/autolearn/clv`, `POST /api/autolearn/context-event`, `POST /api/live/event`.
- `POST /api/live/event` records goal / red_card / injury as reported. Goals point to `GET /api/live/reprice`. Red cards and injuries are **not** carried by the ESPN scoreboard feed, so they are recorded and labelled as such — no re-price is invented for them.
- `/api/status` now carries an `autolearn` block (fastupdate + signals + context).
- `/api/ensemble` now returns `autolearn_signals` and a note that unknown per-fixture signals never move the vote.
- `/api/match/{sport}/{fixture}/analysis` (100-Check) now returns an `autolearn` block; sections D (injuries/lineups) and F (weather/pitch/referee) stay missing where the feeds do not carry them and cap the verdict at WATCH.
- `_background_cycle` records a `health` fast-update event whenever grading actually graded games; the Teacher still learns from them as before.

### 15.5 Verification

- Full suite: **427 passed, 0 failures** (336 before + 91 new: `tests/test_fastupdate.py` 18, `tests/test_signals.py` 38, `tests/test_context_learn.py` 26, `tests/test_autolearn_wiring.py` 9), run in `/tmp/rdk-venv` (a fresh clean venv could not be created — /tmp is a 512 MB tmpfs, nearly full — so the pre-existing venv was reused, as in earlier batches).
- Boot smoke test (`SKIP_DATA_LOAD=1`): `/healthz`, `/api/status` (with `autolearn` block), `/api/updates`, `/api/keepalive`, `/api/autolearn`, `/api/autolearn/signals`, `/api/autolearn/clv`, `POST /api/live/event` (red card), `POST /api/autolearn/clv` — all 200. `node --check` passes on `app.js`.
- Secret scan of the changed files: clean (no key/token/password values).

### 15.6 NOT landed (honest list)

- **Live video** — no legal free feed; Where-to-Watch links only, as before.
- **Paid Sportmonks PSxG** — paid add-on, never claimed; goalkeeper weakness is learned from conceded rates, not PSxG.
- **Red-card / injury re-pricing** — the ESPN scoreboard feed does not carry them, so they are recorded, not priced. A feed that does carry them (paid API-Football plan / Sportmonks) would be needed to price them.
- **Real per-fixture xG / lineups / sharp odds values** — the signals module turns known values into adjustments; the values themselves only arrive when the free feeds carry them for that game. Most games will still show several signals as unknown until those feeds improve.
- **Always-on hosting** — keep-alive guidance is written, but Render's free tier still sleeps without pings or a paid always-on instance. Nothing was bought.
- **Live-browser check of the filter-reset fix** — source-level verified only; the parent should check live after deploy that "All competitions" survives a refresh.

### 15.7 Files changed in this push (uncommitted, not pushed)

New: `app/fastupdate.py`, `app/signals.py`, `app/context_learn.py`, `tests/test_fastupdate.py`, `tests/test_signals.py`, `tests/test_context_learn.py`, `tests/test_autolearn_wiring.py`.
Changed: `app/main.py` (autolearn imports, warmup timing, background-cycle health event, 8 new routes, `autolearn` status block, ensemble + 100-Check autolearn blocks, live-reprice note), `app/signals.py` returning-star reconciled to ×1.08, `app/static/js/app.js` (filter-reset guard only), `RDK_IMPROVEMENTS.md` (this §15).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

## 16. RDK AI CHAT fix — "not communicating properly" + full communication like Muse (10 Dec 2026 — uncommitted, not pushed)

### 16.1 Diagnosis (why the chat felt broken)

Live audit 9–10 Dec 2026: Send worked but a reply took ~19 seconds; Speak
failed gracefully in the browser; Call hands-free started but its behaviour
was unclear; Clear chat worked. The code showed why:

1. **Every message waited on the remote LLM.** `app/chat.py: answer()` called
   Pollinations with a 14-second timeout on *every* message — even a factual
   picks list — and re-computed the whole God Mode pick list on every message
   (`god_mode()` → `candidates()` over the whole board). A simple "best picks"
   could sit silent for ~19 seconds with only a "Thinking…" bubble.
2. **No context about the game on screen.** The frontend (`pro.js: sendChat`)
   sent no context at all — no current fixture, sport or league — so the chat
   could not answer "why?" or "what about BTTS?" about the game the user was
   looking at. The backend `rule_answer` ignored conversation history
   entirely (history was only passed to the LLM rephraser).
3. **No memory across turns.** Nothing remembered the previous question, the
   user's teams, or a correction.
4. **Per-game chat existed but was unreachable.** `POST /api/ai/game-chat`
   required the caller to supply `game_data` — the frontend never called it,
   and there was no "Ask about this game" button anywhere.
5. **Speak failed silently where the browser has no speech recognition**
   (iOS Safari): the mic button called `listen()` which quietly focused the
   input instead of saying so. Call mode only worked where `SpeechRecognition`
   exists.
6. **No timeout, no follow-ups.** `sendChat` had no timeout at all — a hung
   request showed "Thinking…" forever — and no reply ever offered a next step.

### 16.2 Fixes

- **Speed (`app/chat.py`):** LLM timeout 14s → 5s. Factual lists and honest
  no-data answers are never sent to the LLM at all (rephrasing a list risks
  dropping picks; rephrasing "no data" risks inventing some) — they go out
  instantly. God Mode picks and value rows are cached for 60 seconds.
- **Context (`app/chat.py`, `app/main.py`, `app/static/js/pro.js`,
  `app/static/js/app.js`):** the frontend now sends the game on screen
  (`window.RDKApp.currentPrediction()` / `currentSport()`); the server
  resolves it from the loaded board via `_predict` (full prediction: outcomes,
  markets, scores) so follow-ups know which game is meant and the chat never
  trusts client numbers. Follow-ups ("why?", "BTTS?", "Over 2.5?") answer
  from that game's real numbers. One team named ("Will Arsenal win tonight?")
  finds the only fixture that team is playing; ambiguous → asks for both teams.
- **Memory (`app/chat.py`):** history is now read by the rule engine, not
  only the LLM — the last "Team v Team" in the conversation resolves
  follow-ups. First turn greets Ricardo by name and brings up what AI memory
  holds (teams followed, games asked about). Corrections ("No, I meant…")
  are stored as a note in AI memory and acknowledged.
- **Listening (`app/chat.py`):** "no" after an offer stops it with "No
  problem — I'll leave it there" and no further follow-ups. "What else?"
  returns the *next* picks (6–10), not the same list again. Every reply
  carries `followups` — the next useful question or offer ("want me to build
  tonight's acca from these?"). The Safe Acca can be asked for by name.
- **Full communication — CHAT_STYLE (`app/chat.py`):** warm plain British
  English, contractions, short when the answer is short, deeper when it
  needs it; remembers Ricardo, his teams/leagues/style; asks follow-ups;
  listens ("no" stops, "what else?" gives more, corrections remembered);
  honest about what it does not know and about accuracy; general chat
  (via `ai_assistant.ask_anything`, labelled "general answer, not a
  prediction") is kept separate from predictions and never mixed up.
- **Voice (`app/chat.py`, `app/static/js/pro.js`):** every `/api/chat` reply
  ships a `voice` payload (plain text ≤600 chars, `audio_generated: false`,
  labelled text-to-speech ready) for Call mode to read aloud. The mic button
  now says plainly, via toast, when voice input is not available in the
  browser ("tap the mic on your keyboard to dictate, then Send") instead of
  failing silently.
- **Timeouts + feedback (`app/static/js/pro.js`):** `sendChat` now aborts
  after 25 seconds with an honest "that took too long" message. Follow-up
  chips render under the chat; an "Ask about {home} v {away}" chip appears
  when a game is open. `.followups` CSS added (existing variables only).
- **Per-game chat (`app/main.py`):** `POST /api/ai/game-chat` now resolves
  `game_data` server-side from the fixture id when the caller does not
  supply it; an unknown fixture answers "no data", never an invented score.

### 16.3 Verification

- Full suite: **455 passed, 0 failures** (427 before this batch + 28 new:
  `tests/test_chat_fix.py` 14, `tests/test_chat_style.py` 14), run in
  `/tmp/rdk-venv` (a fresh clean venv could not be created — /tmp is a 512 MB
  tmpfs, nearly full — so the pre-existing venv was reused, as in earlier
  batches). One failure found during the run (correction regex group index:
  group 2, not 3) was fixed in the code, not by weakening the test. New tests pin: LLM timeout ≤5s,
  picks answer fast with no LLM call, God Mode picks cached (1 call for 2
  questions), chat route answers in <5s with follow-ups, second turn
  remembers the first, BTTS follow-up uses the same game, per-game question
  uses that fixture's numbers, single-team question finds the only fixture,
  unknown fixture is honest not invented, game-chat route admits no data,
  every reply ships a voice payload and follow-ups, the JS has the timeout /
  follow-up chips / mic message, greeting by name, memory recall, "what
  else?" gives the next picks, a correction is stored and acknowledged, "no"
  stops the offer, general questions are labelled general.
- Boot smoke test (`SKIP_DATA_LOAD=1`): `/healthz`, `/api/status`,
  `POST /api/chat` ("best picks" → honest "no picks at 70% right now"),
  `POST /api/ai/game-chat` (unknown fixture → "no data") — all 200.
- `node --check` passes on `app.js` and `pro.js`. Secret scan of the changed
  files: clean (no key/token/password values).
- Live-browser verification still needed after deploy: a real chat turn in
  the app (Send → fast reply with follow-up chips), the "Ask about this
  game" chip on an open fixture, and the mic button's honest message on iOS
  Safari (no SpeechRecognition there).

### 16.4 Files changed in this push (uncommitted, not pushed)

New: `tests/test_chat_fix.py`, `tests/test_chat_style.py`.
Changed: `app/chat.py` (CHAT_STYLE, 5s LLM cap, 60s picks/value cache,
context + history + memory + listening, follow-ups, voice payload, general
chat routing, defensive `_describe`), `app/main.py` (chat route resolves
context fixture server-side via `_predict`; game-chat resolves game data
server-side), `app/static/js/pro.js` (25s timeout, context, follow-up chips,
"Ask about this game" chip, honest mic message), `app/static/js/app.js`
(`window.RDKApp.currentPrediction()` / `currentSport()`), `app/static/css/app.css`
(`.followups` only, existing variables), `RDK_IMPROVEMENTS.md` (this §16).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

---

## 17. Benfica v OFI Crete — Europa League fixture investigation (10 Dec 2026 — uncommitted, not pushed)

### 17.1 The reported fixture is real; the missing check was the competition label

**Report:** the app lists "Benfica v OFI Crete, Thu 10 Dec 2026 20:00" as a
Europa League fixture, which was said to be impossible (OFI are Greek, so
they would not meet Benfica in the Europa League).

**Finding — the fixture is genuine, and was NOT dropped.** Checked live
10 Dec 2026:

- ESPN's `uefa.europa` scoreboard returns it as a real event: id
  `401915491`, `2026-12-10T20:00Z`, home Benfica (team 1929), away OFI
  Crete (team 1010), state `pre` — not a join, not a swap, not a wrong
  slug (`uefa.europa` → UEL in `app/sports/football.py: EUROPE`).
- UEFA's own 2026/27 Europa League league-phase Matchday 6 list includes
  "Benfica vs OFI Crete", as do Sportradar, The Stats Zone and TNT
  Sports. Benfica are 5th and OFI 21st in the league-phase table.
  Nationality is not a constraint in a league phase — any two UEFA clubs
  can meet — so a Greek club playing a Portuguese club proves nothing.
- RDK's own loader, run live, builds exactly the 36 fixtures UEFA lists
  for the day (18 Europa League, 18 Conference League, 0 Champions
  League) with this fixture as `fb_UEL_2026-12-10_benfica_ofi-crete`.
- God Mode / chat cannot re-pair it either: picks carry the fixture's
  own home/away (`app/godmode.py: _football_candidates`, `_base`), and a
  fixture whose prediction raises is skipped, never joined to another
  fixture. Dropping this fixture would have deleted a real game and
  broken the "every game, no missing games" rule.

**The real bug, found while tracing it:** nothing ever checked that the
payload ESPN returned was actually the league that was asked for.
`app/data/espn.py: scoreboard()` labelled whatever came back with the
requested slug's competition. Proved with the old code: one
Champions-League payload was loaded as **three** fixtures — the same
Benfica v OFI event as UCL, UEL and UECL. A wrong-league payload
(stale/mis-keyed cache, ESPN-side mix-up) would have been listed under
the wrong competition with no warning — exactly the symptom reported.

**Fix (`app/data/espn.py`, `scoreboard()` only):** when the payload
names a league (`leagues[0].slug`) and it differs from the requested
league, log a warning and return `None`, so the caller treats that
league as unavailable exactly as it does for a failed fetch. Payloads
with no league metadata keep working as before. No fixture was dropped
or corrected; no colours, keys, or other behaviour changed.

**Tests (`tests/test_europe_fixture_validation.py`, new, 5 tests):**
wrong-league payload dropped; matching-league payload kept; payload
with no league metadata kept; the real Benfica v OFI event loads as one
Europa League fixture (`fb_UEL_…_benfica_ofi-crete`, 20:00Z); a
Champions-League payload never loads as Europa/Conference League. On
the old code 3 of the 5 fail (the wrong-league payload sails through
and triples into UCL+UEL+UECL); on the new code all 5 pass.

**Verification:** full suite in `/tmp/rdk-venv` —
**501 passed, 0 failures** (455 at the §16 baseline + 5 new here; the
rest are tests added by concurrent batches in the same clone).
Secret scan of the changed files: clean (no key/token/password values).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
Ricardo's BETS was not touched.

**Not verified / honest limits:** whether the fixture is priced on the
live Render app — OFI Crete has no ClubElo rating (`ClubElo.match`
returns `None`) and its domestic league (Greece, G1) is not in
`ESPN_LEAGUES`, so on Render (where football-data.co.uk is unreachable
and football-data.org covers only 8 leagues) the fixture may list but
return a 422 on prediction; that is a separate coverage gap, not a
wrong fixture, and was not changed here. Live-browser check after
deploy: the fixture must still be listed under Europa League at 20:00.

### 17.2 Why the first button fixes never reached the live app (root cause)

**Report:** live re-check 10 Dec 2026 00:37–00:41 GMT on commit `05fac2e` found 1 of 8 buttons working, 7 still broken, although every fix existed in the source files and all 455 tests passed.

**Finding — blunt: the fixes were real, but the browser never received them.** The first batch's tests asserted on the *source text* of the shipped files ("the exact strings the browser executes" — `tests/test_button_audit_app.py` header says so). Source-text assertions pass even when the browser executes an older copy. What the browser actually received:

- `app/web.py` had `ASSET_V = "7"` — a hand-bumped constant, never bumped across any fix batch. The HTML shell referenced `app.js?v=7`, `pro.js?v=7`, `app.css?v=7`.
- `app/static/sw.js` had `CACHE = "rdk-bets-shell-v7"` and a SHELL list with the same `?v=7` URLs, and its fetch handler is **cache-first** for static files (`caches.match(...)` first, network only on a miss). `sw.js` itself is served `no-cache`, but its bytes never changed, so no new worker ever installed, `skipWaiting` never ran, and the old cache was never deleted.
- Net effect: any browser that had ever opened the app kept executing the pre-fix JS forever. This matches the audit exactly: the one working fix (#1, Kairat) was **server-side** (422 in `football.py`); all 7 broken ones were **client-side** (JS/CSS).

**Fix (cache-busting that cannot be forgotten):**
- `app/web.py`: `ASSET_V` is now a content hash (`asset_version()`, sha1 of `app.js` + `pro.js` + `app.css`, 12 hex chars). Any change to a shipped static file produces a new `?v=…` URL automatically — no human bump to forget. Current value changes with every edit (e.g. `7adbfd439945` at the time of writing).
- `app/main.py` `/sw.js` route: the worker is now **templated**, not served raw — `__ASSET_V__` in `app/static/sw.js` is replaced with the same hash, so the cache name and SHELL URLs always match the HTML shell. The token must never appear in a live response (tested).
- `app/static/sw.js` fetch handler: **network-first for versioned JS/CSS** (fetch, cache a copy, fall back to cache only offline). Fonts/icons/images stay cache-first (immutable by URL).

### 17.3 A second, real bug in the current code: disclosure clicks fired the sport branch

Independent of the cache, the `app.js` click handler had a live bug that would have broken disclosures even with fresh JS:

- The handler checked `event.target.closest("[data-sport]")` **before** the details guard. The detail's `.pro-extra` div (filled by `pro.js` hydrate) carries `data-sport` and `data-fixture` attributes, so clicking a `<summary>` inside the detail fired the **sport branch**: `state.sport` set, `state.competition` reset to `"E0"` (Premier League), `state.prediction = null`, re-render — detail closed, competition reset. Exactly the audited symptom. The old details guard, placed after the sport branch, could never run for those clicks.
- **Fix (`app/static/js/app.js`):** the `details, summary` guard now runs **first**; then a detail-scope guard — clicks inside `.detail` / `.pro-extra` may only trigger Back (`closest("#back")`) or the matrix toggle, and never fall through to the sport/tab/fixture branches. The dead later `#back` / `#matrix-toggle` blocks were removed.

### 17.4 A third bug, found by the DOM harness: Back was undone by a late fetch

`openFixture()` applied its awaited `/api/predict` response unconditionally: Back worked synchronously, but ~400ms later the in-flight fetch landed and re-opened the detail (desktop) or silently resurrected the prediction (narrow). **Fix (`app/static/js/app.js`):** an `openFixtureId` marker, set on open and cleared on Back, sport switch, tab switch and Predict submit; a late response (or error) for a superseded fixture is dropped, including in `finally`. Same shape as `loadFixtures()`' existing `if (path === fixturesPath())` guard.

### 17.5 Verification

- **DOM harness (`tests/dom-harness/harness.js`, jsdom 31, driven by `tests/test_dom_harness.py`):** loads the **real** `app.js`/`pro.js` from disk into the real shell from `app/web.py`, drives real click/change/submit events. All 8 checks **PASS** on the current files: disclosure click leaves detail open + competition at UEL; Back closes the detail in narrow and desktop **and stays closed** after the in-flight fetch lands; dropdown selects Europa League and survives re-render; Log bet inline form + Confirm logs the bet; Delete bet removes the row; Export JSON toast + fallback link; alerts report inline on both success and failure paths; follow-up chips render under a chat reply. The original hypothesis (sport branch firing before the details guard) is **refuted for the current files** — the guard now precedes it; it was true of the files the live audit actually received (stale v7 JS).
- **New tests (`tests/test_button_audit_live.py`, 9 tests):** assert on what is **served**, not just on source text — `ASSET_V` is the content hash; the home shell references `?v={ASSET_V}` for all three files; `/sw.js` is templated with the same version and no unreplaced token; the worker is network-first for versioned JS/CSS; the disclosure guard precedes the sport branch and the detail guard precedes the fixture branch; served `app.js`/`pro.js` contain the fixed handlers and no `prompt(`/`confirm(`. Two old tests in `tests/test_button_audit_app.py` were updated to the restructured handler (same assertions, new shape — the code was not weakened).
- **Serve-and-verify (local uvicorn, `SKIP_DATA_LOAD=1`):** `GET /` serves `app.css/app.js/pro.js?v=46f7ba729a55` (hash at that moment); `GET /sw.js` serves `CACHE = "rdk-bets-shell-v46f7ba729a55"` with matching SHELL URLs and the network-first branch; served `app.js` contains the details guard, the detail-scope guard and `#back`; served `pro.js` contains `toast(`, the inline stake form (`lb-confirm`), the export fallback and `data-followup`. `/healthz` 200.
- **Full suite: 504 passed, 0 failures** (in `/tmp/rdk-venv`; counts moved during this batch because parallel batches landed in the same clone — 464 at the §16 baseline, +9 here, +5 §17.1, +3 DOM harness, +23 from the concurrent §18 money batch). `node --check` passes on `app.js`, `pro.js`, `sw.js`. Secret scan clean.
- **Files changed in this batch (uncommitted, not pushed):** new `tests/test_button_audit_live.py`, `tests/dom-harness/harness.js`, `tests/dom-harness/README.md`, `tests/dom-harness/results.json`, `tests/test_dom_harness.py` (plus `tests/dom-harness/node_modules/`, gitignored); changed `app/web.py` (hash-derived `ASSET_V`), `app/static/sw.js` (version token + network-first for code), `app/main.py` (templated `/sw.js`), `app/static/js/app.js` (handler reorder + detail guard + `openFixtureId` staleness guard), `tests/test_button_audit_app.py` (2 tests updated to the new handler shape). §17.1 files from the parallel subagent: changed `app/data/espn.py`, new `tests/test_europe_fixture_validation.py`. NOT pushed, NOT deployed — the parent agent decides the push/deploy. No colours changed anywhere. Ricardo's BETS was not touched.

**Still needs a live-browser check after deploy (do not claim done until then):** all 8 buttons in a real browser with a fresh profile (to prove the new worker installs and the old v7 cache is dropped), the follow-up chips under a real RDK AI reply, and the Benfica v OFI Crete fixture still listed under Europa League at 20:00. Note for the deploy: the first load after this push **must** be checked in a browser that previously held the v7 cache — that is the exact case that failed before.

## 18. Money-making upgrades for God Mode and Predict (10 Dec 2026 — uncommitted, not pushed)

Paper only throughout: no real bets are placed, no bet-site connection,
no real money. All eight were built as `app/money.py`, a thin wiring
layer over pieces that already existed — ZEUS Quarter-Kelly, God Mode 2
vetting / live re-scan, closing-line recording, the £1,000 paper
bankroll, and the Safe Acca rules. Nothing here invents an edge: a pick
with no real book price gets no edge, no Kelly stake and no value claim.

### 18.1 What landed

1. **God Mode Value filter** (`money.value_picks`, `GET /api/money/value`) —
   only picks whose model price is at least 10% better than the book's
   (the Billy Walters / ZEUS rule). Picks with no real book price are
   excluded with the reason named. Each kept pick shows edge %,
   Kelly units and Kelly £.
2. **Closing-line tracking** (`money.record_closing` / `money.clv_report`,
   `GET/POST /api/money/clv`) — builds on `app.context_learn.record_clv`
   (which gained an optional `league` field and a `clv_rows()` accessor,
   backwards compatible). Shows beat-close % and average CLV % overall,
   per market and per league. Empty until picks are recorded — an empty
   record claims nothing.
3. **Kelly stakes, properly** (`money.kelly_stake`, `money.kelly_for_pick`) —
   Quarter-Kelly in units (ZEUS cap 2.5u; effective ceiling 0.25 units
   on a fraction) and paper £ (1 unit = £10), shown on God Mode and
   Predict picks. 0 units / £0 with no edge or no price, with the reason
   named. Stakes go through the existing £1,000 paper bankroll with its
   20% daily stop-loss.
4. **God Mode X — money tier** (`money.godmode_x_money`, `GET /api/money/x`) —
   only picks passing ALL six checks: value edge ≥10% against a real
   book price, confidence ≥70%, form agrees, lineups known, sharp money
   agrees, Teacher approved (via `godmode2.vet_picks`, so trap-flagged
   and Teacher-paused picks are dropped first). Max 2 picks a day; an
   honest "no X today" with near misses naming the check each one
   failed. Note: this is a stricter, money-specific tier than the
   existing `godmode2.godmode_x` (which uses the 3.5% edge bar and a
   locked-before-kick-off check); both are kept, neither replaces the
   other. In practice X will usually be empty — lineups and sharp money
   are unknown for most games in the free feeds — and that empty state
   is the system working, not a gap to fill.
5. **Acca builder from God Mode** (`money.build_acca`, `POST /api/money/acca`;
   `money.safe_acca_from_candidates`, `GET /api/money/acca/safe`) — user
   picks legs, the builder shows true combined chance (product of leg
   probabilities), fair odds, combined bookmaker odds where every leg
   has a real price, and EV. Warnings fire when the combined chance is
   under 5%, when a leg is under 70%, when there are more than 2 legs,
   and when a BTTS leg is added — with the maths stated (BTTS ~54% a
   leg, so an 8-leg all-BTTS acca is ~0.7% to land). "Safe acca" is only
   returned when the `app.safe_acca` rules hold exactly (2 legs, proved
   markets Over 1.5 / Double Chance, 70%+). A leg without a probability
   is refused, never guessed.
6. **Predict "best bet on this game"** (`money.best_bet`,
   `GET /api/predict/{sport}/{fixture}/best-bet`) — compares every
   market on the fixture (1X2, Over/Under, BTTS, Double Chance, Asian
   handicap) and names the single best-edge market with edge, fair
   odds, Kelly units and Kelly £. Book prices come from the God Mode
   candidates for the same fixture — never invented. With no book
   prices at all the answer is "no value — no book prices for this
   game" (highest-probability selection shown for reference only);
   with a best edge under the 3.5% bar the answer is "no value on
   this game".
7. **Live in-play value** (`money.inplay_value`, `POST /api/money/inplay`) —
   on a goal event it re-prices through `godmode2.live_rescan` and
   flags each affected pick "now value" (edge crossed the 10% bar),
   "still value", "no longer value" (edge fell under 3.5%), or
   "re-priced — no value", labelled with the goal and clock that moved
   it. Red cards and injuries are recorded and labelled "not in this
   feed" — the ESPN scoreboard does not carry them, so no re-price is
   ever invented for them. Finished games are not re-priced.
8. **Paper profit tracker, per pick** (`money.paper_profit`,
   `money.record_paper_pick` / `money.settle_paper_pick`,
   `GET /api/money/paper`, `POST /api/money/paper/record`,
   `POST /api/money/paper/settle`) — every God Mode / Predict pick
   tracked as if bet with its Kelly stake on the £1,000 paper bankroll.
   Week-by-week P&L, ROI, win rate, profit by market, and the losses
   listed (latest 50) — losses visible, not hidden. Empty until a
   paper bet settles.

Entry point: `GET /api/money` returns the value picks, X tier, CLV
report and paper bankroll in one summary. All routes are API data
only — no frontend JS was rewritten in this batch, so no new button or
chip is claimed to exist in the phone UI until it renders there.

### 18.2 Verification

- Full suite: **501 passed, 0 failures** (464 before this batch + 32
  new in `tests/test_money.py` + 5 from the parallel §17 batch that
  landed in the tree during this build). New tests pin: value filter
  keeps only ≥10% edge and excludes no-price picks with the reason
  named; Kelly units/£ and the 0.25-unit quarter-Kelly ceiling; CLV
  record/summary by market and league plus the empty state; X passes
  all six checks, fails each one with the reason named, caps at 2,
  and drops Teacher-paused models; acca combined probability/fair
  odds/book product/EV, the 8-leg BTTS ~0.7% warning, no-book-means-
  no-EV, and refusal of a leg with no probability; best bet picks the
  max-edge market, is honest with no book prices, and says no value
  under the 3.5% bar; in-play goal flags "now value" / "no longer
  value", red cards and injuries labelled not in feed, finished games
  not re-priced; paper profit week-by-week with losses visible, empty
  state, no-edge refusal, and a settled pick moving the balance by
  exactly its profit. Three test expectations were corrected during
  the run after checking the real code (quarter-Kelly ceiling is 0.25
  units, not 2.5; a sharp gap of 30 points is trap-flagged by vetting
  before X checks, so the X test uses an 8-point gap; a 1-0 goal at
  23' only moves an away pick from 75% to 68%, so the "no longer
  value" test uses 2-0 at 23' on a 60% pick) — the code was not
  weakened.
- Boot smoke test (`SKIP_DATA_LOAD=1`): `/healthz`, `/api/status`,
  `/api/money`, `/api/money/value`, `/api/money/clv`, `/api/money/x`,
  `/api/money/acca/safe`, `/api/money/paper`, `POST /api/money/acca`,
  `POST /api/money/inplay` (red card) — all 200.
- Secret scan of the changed files: clean (no key/token/password values).

### 18.3 Files changed in this push (uncommitted, not pushed)

New: `app/money.py`, `tests/test_money.py`.
Changed: `app/main.py` (money import + 12 routes: `/api/money`,
`/api/money/value`, `/api/money/clv` GET/POST, `/api/money/x`,
`/api/money/acca/safe`, `/api/money/acca` POST,
`/api/predict/{sport}/{fixture}/best-bet`, `/api/money/inplay`,
`/api/money/paper` GET, `/api/money/paper/record`,
`/api/money/paper/settle`), `app/context_learn.py` (optional
`league` on `record_clv`, new `clv_rows()` accessor),
`RDK_IMPROVEMENTS.md` (this §18).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

**Not landed / honest limits:** no frontend buttons were added or
rewired in this batch — the money tools are API data until the phone
UI renders them, and no UI element is claimed to exist. Book prices
are "–" on most Value/Scanners cards in the live app (Odds API
credits show "–"), so the Value filter, best-bet edge and Kelly
stakes will usually answer "no book price — no value can be proved"
until a real price feed carries a price for that game; that is the
feed gap, not a model gap. God Mode X will usually be empty for the
same reason (lineups and sharp money unknown for most games). The
paper bankroll starts at £1,000 with 0 settled paper bets — its
record only grows from picks recorded from today.

## 19. Self-ping inside the app (10 Dec 2026 — uncommitted, not pushed)

Ricardo: "I want it to self ping" — the app should ping itself to stay
awake, not rely only on the outside cron. Built in the app itself.

### 19.1 What was already there (and what was missing)

`app/main.py` already had a `_self_ping()` that called its own `/healthz`
via `RENDER_EXTERNAL_URL` — but only every **240 seconds**, and it
recorded **nothing**: no log entry, no status field, no way to tell if it
had ever run. The `/api/keepalive` guidance also never said the key
limit: a self-ping cannot wake the app from sleep.

### 19.2 What landed

- **60-second cadence:** the `_tick` loop now calls `_self_ping()` every
  60 seconds (`selfheal.SELF_PING_CADENCE_SECONDS`, one constant, used by
  both the tick and the tests), down from 240. It never runs faster than
  60s and the tick's 15s loop is unchanged.
- **Recorded, not silent:** `_self_ping()` returns
  `{"status": "ok"/"failed"/"skipped", "detail": ...}` and records every
  result via `selfheal.record_self_ping()` — last ping in state (shown in
  `/api/status` → `selfheal` block as `last_self_ping_at` +
  `last_self_ping` + `self_ping_cadence_seconds` + `self_ping_note`) and
  one compact line in the self-heal health log (capped at 500 entries).
  One log line per ping at most.
- **Never crashes the tick:** `_self_ping()` and `record_self_ping()`
  never raise — a failed ping, a broken store, or a missing public URL
  (local run → "skipped") is recorded as a result, never an exception.
  The tick's outer try/except stays as a second guard.
- **Honest keepalive note:** `/api/keepalive` guidance now says in plain
  English: the app pings itself every 60 seconds while it is running,
  but a self-ping **cannot wake the app once Render's free tier has spun
  it down** — when the service is asleep its own code is not running, so
  nothing inside it can ping. The outside 1-minute cron ping is what
  wakes it and keeps it from spinning down in the first place; self-ping
  is the in-app backup. The same note is in `/api/status` selfheal block.
- `/api/keepalive` itself is **not** pinged by the loop: it only returns
  the keep-alive status and has no side effect, so a second call would
  add traffic for nothing. The loop pings `/healthz` only.

### 19.3 Verification

- **Full suite: 513 passed, 0 failures** in a fresh clean venv
  (`/tmp/rdk-venv`, built from `requirements.txt`; the old pre-existing
  venv was lost in the VM restart) — 504 before this batch + 9 new in
  `tests/test_selfping.py`: cadence is 60s; `should_self_ping` due at
  61s / not due at 30s / due when never pinged; record shows in status
  and health log; record never raises on broken storage; `_self_ping`
  ok / failed / skipped (no public URL) all recorded, never raised;
  keepalive guidance states the sleep limitation; `/api/status` route
  carries `last_self_ping_at`.
- Boot smoke test (`SKIP_DATA_LOAD=1`): `/healthz` 200,
  `/api/status` selfheal block carries `last_self_ping_at: None` (no ping
  yet — correct), `self_ping_cadence_seconds: 60`, and the sleep-limitation
  note; `/api/keepalive` 200 with the new guidance.
- Secret scan of the changed files: clean (no key/token/password values).

### 19.4 Files changed in this push (uncommitted, not pushed)

New: `tests/test_selfping.py`.
Changed: `app/selfheal.py` (`SELF_PING_CADENCE_SECONDS = 60`,
`SELF_PING_NOTE`, `should_self_ping()`, `record_self_ping()`, `status()`
now carries last self-ping), `app/fastupdate.py` (keepalive guidance now
states the sleep limitation, still mentions Render free tier + 240),
`app/main.py` (`_self_ping()` returns + records a result, tick cadence
240 → 60 via the shared constant), `RDK_IMPROVEMENTS.md` (this §19).
NOT pushed, NOT deployed — the parent agent decides the push/deploy.
No colours changed anywhere. Ricardo's BETS was not touched.

**Not landed / honest limits:** self-ping is an in-app backup only — it
cannot wake a spun-down service, and it does not replace the outside
1-minute cron ping. A live-browser check is not needed for this batch
(no UI changed); the next deploy's `/api/status` should show
`last_self_ping_at` filling in within a minute of the app loading.
