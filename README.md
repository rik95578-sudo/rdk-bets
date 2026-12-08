# RDK BETS

Match probabilities for football, basketball, American football, ice hockey, baseball, tennis, boxing, MMA and cricket. Every number is a probability, not a promise. RDK BETS does not take bets and does not handle money.

The same process serves a JSON API and an installable web app. No API keys, no accounts and no paid data feeds are required.

18+. Please gamble responsibly. [begambleaware.org](https://www.begambleaware.org/) · 0808 8020 133.

## Install and run

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m app
```

Then open http://127.0.0.1:7860 . Interactive docs are at http://127.0.0.1:7860/docs .

The first start downloads public data and fits the models. Later starts read the cache under `data/cache` and are much faster. Set `DATA_CACHE` if you want that directory somewhere else. `PORT` changes the bind port (7860 if unset). `HOST` defaults to `0.0.0.0`.

Leave the access hash unset while you are trying it on your own machine. The app is then open, with no login. See [Keeping it private](#keeping-it-private).

```bash
python -m pytest
PYTHONPATH=. python scripts/backtest.py
```

## Docker

```bash
docker build -t rdk-bets .
docker run --rm -p 7860:7860 -v rdk-data:/app/data/cache rdk-bets
```

The image listens on 7860, runs as a non-root user, and downloads data on first start. The volume keeps the downloaded files and fitted models across container restarts. `PORT` overrides 7860 if the host expects something else.

## Keeping it private

There is no password and no login form. The server never needs the key in the repo, and it does not need a signing secret. It only stores the SHA-256 of the key.

Generate a key and its hash on your own machine. Keep the first line in a password manager. Commit only the second line.

```bash
python -c 'import hashlib,secrets; k=secrets.token_urlsafe(32); print(k); print(hashlib.sha256(k.encode()).hexdigest())'
```

Write that 64-character hex line, and nothing else, to `deploy/access_key.sha256`. A trailing newline is fine. Do not put the key itself in the file: `sha256sum` of a text file adds a newline to the bytes and will not match the key you type.

The hash is read from the first of these that is set:

| Source | When to use it |
| --- | --- |
| `RDK_ACCESS_KEY` | The key itself, if the host can keep a secret. The process hashes it at startup and does not log it. This overrides the file. |
| `RDK_ACCESS_KEY_SHA256` | The hex hash, if you can set an environment variable but not a secret. |
| `deploy/access_key.sha256` | The hex hash committed in the repo. Use this for a public Docker Space that cannot set secrets. |

If none of them is set, the app is open. A hash that is not 64 hex characters locks the app: every key is rejected, and the bad value is not logged.

Open this once, in the browser you want to use:

```text
https://your-host/?key=<the key>
```

The server hashes that value and compares it in constant time with the stored hash. On a match it sets an HttpOnly cookie (`SameSite=Lax`, `Secure` on HTTPS, 120 days) whose value is the key, then redirects to the same address with `key` removed. Later requests hash the cookie again. Wrong keys are rate limited. `RDK_SESSION_SECRET` is not used and does not need to be set.

`/health`, the manifest, icons and the service worker stay reachable so the phone can install the app. Without a valid cookie the manifest is named “Private” and its `start_url` has no key. `robots.txt` disallows everything and responses send `X-Robots-Tag: noindex`.

An iPhone home-screen app does not share Safari’s cookies. While you are signed in in Safari, Add to Home Screen reads a manifest whose `start_url` is `/?key=...` for that same key. The first launch of the icon stores the cookie inside the installed app and drops the key from the address. Add to Home Screen only after the Safari session is already signed in. The public manifest never includes the key.

## Hugging Face Space

Create a Docker Space. Upload these paths into the Space root, and do not upload `.venv` or `data/cache`:

- `Dockerfile`
- `requirements.txt`
- `app/` (the package, including static files)
- `deploy/access_key.sha256` (the hash only, never the key)
- `deploy/huggingface/README.md` renamed to `README.md` at the Space root (Hugging Face only reads the root README for the Space metadata)

The Space README already sets `sdk: docker`, `app_port: 7860`, `title: RDK BETS`. You do not need Space secrets. The committed hash is enough, and a public Space can still read it because the key itself is not in the repo.

If the Space lets you set secrets anyway, `RDK_ACCESS_KEY` overrides the file. `RDK_ACCESS_KEY_SHA256` does too, when the plaintext key is unset. `RDK_SESSION_SECRET` is unused. Optional variables: `ODDS_API_KEY` (Premier League prices; the app runs without it), `PORT` (Spaces injects this; the image already uses 7860), `DATA_CACHE`, `PUBLIC_PREFIX`, `ROOT_PATH`.

Open the Space directly at `https://<owner>-<space>.hf.space/?key=<the key>`, not inside the huggingface.co iframe. The cookie is `SameSite=Lax`, which a top-level visit and the installed app both send. A cross-site iframe on huggingface.co will not. The app trusts `X-Forwarded-Proto` so the cookie is marked Secure behind the Space proxy, and the redirect stays on the same path. After that page loads, use Safari’s Add to Home Screen so the installed icon opens already signed in.

## Put it on an iPhone

Add to Home Screen needs HTTPS (or localhost, which an iPhone is not). Two practical options:

**Caddy on a machine you control**

```caddy
bets.example.com {
    reverse_proxy localhost:7860
}
```

**A tunnel, if you do not want to open a port**

```bash
cloudflared tunnel --url http://localhost:7860
```

Sign in with `/?key=...` first when an access hash is configured, then in Safari tap Share, then Add to Home Screen. The icon is the green RDK mark. The app runs standalone, respects the notch and home indicator, and keeps the shell available offline. Probabilities themselves stay network-first: if you are offline you get a short offline screen, not a stale price.

Host the app at the root of the hostname. If a reverse proxy mounts it under a subpath, set `PUBLIC_PREFIX` (and `ROOT_PATH`) to that path. `APP_NAME` and `APP_SHORT_NAME` override the wordmark and the home-screen name; the default for both is `RDK BETS`.

`ODDS_API_KEY`, if you set it later, asks The Odds API for Premier League prices and blends them in. The app never requires it. A missing or failing key changes nothing.

## What you can ask

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Process up, and which sports loaded |
| GET | `/api/sports` | Sports, competitions, model name, data date |
| GET | `/api/sports/{sport}/fixtures?competition=&days=14` | Upcoming fixtures |
| GET | `/api/predict?sport=&home=&away=` | Any two sides |
| GET | `/api/predict/{sport}/{fixture_id}` | One listed fixture |
| GET | `/api/suggest?sport=&q=` | Name suggestions |
| POST | `/api/refresh` | Reload data in the background |

Football also accepts `competition` (`E0` is the Premier League). Tennis accepts `surface` (`Hard`, `Clay`, `Grass`) and `best_of` (`3` or `5`).

A prediction always includes outcome probabilities, a confidence level, a short written analysis, and this line: these are probabilities, not guarantees.

## Sports that are covered

| Sport | Competitions | What you get |
| --- | --- | --- |
| Football | Premier League, Championship, League One and Two, National League, Scottish leagues, Bundesliga and 2. Bundesliga, Serie A and B, La Liga and La Liga 2, Ligue 1 and 2, Eredivisie, Primeira Liga, Belgian Pro League, Süper Lig, Greek Super League, Champions League, Europa League, Conference League | 1X2, expected goals, full 0–10 scoreline matrix, top exact scores, over/under 2.5 and 3.5, both teams to score |
| Basketball | NBA | Win probability, expected score, a few most likely scores, total points |
| American football | NFL | Win probability, expected score, total. Listed moneylines and totals are blended when nflverse has them |
| Ice hockey | NHL | Win probability, expected goals, scoreline matrix, over/under 5.5 and 6.5, both teams to score |
| Baseball | MLB | Win probability, expected runs, scoreline matrix, over/under 7.5 and 8.5. December is the off-season, so the fixture list may be empty |
| Tennis | ATP and WTA | Win probability, set-score distribution, surface blend when you name a surface |
| Boxing | Named fighters | Win, draw, a rough method split and a coarse early/middle/late sketch. Confidence is capped at low |
| MMA | UFC cards, plus any two names | Same family of record model, with submissions |
| Cricket | Men's Tests, ODIs, T20 internationals, IPL | Win probability by format, and a historical draw rate in Tests |

## Sports that are not covered, and why

There is no free, key-less, licence-clean feed that is good enough for a defensible model, so these are left out rather than faked:

- Women's club football, the Champions League and international football. football-data.co.uk covers domestic leagues; it does not include those competitions.
- Rugby, golf, Formula 1, darts, snooker, horse racing, esports.
- Round-by-round boxing or MMA prices. BoxRec forbids scraping, and encyclopaedia records do not say who someone beat or when they last fought.
- In-play forecasts and player props. Nothing here is a live book.

Some ESPN fixture names in the lower leagues do not match the historical spelling, so those fixtures are skipped. You can still type the two club names. Premier League fixtures for the coming fortnight are matched.

## Models

**Football.** Dixon–Coles (1997): independent Poisson goals, plus the usual correction for 0–0, 1–0, 0–1 and 1–1. Attack and defence are fit by maximum likelihood, started from Maher's multiplicative model. Matches decay with a half-life of 140 days, chosen before looking at the holdout. When football-data.co.uk has a pre-closing price (average book, else Bet365), the overround is removed and the 1X2 probabilities are a 50/50 blend of model and book. The scoreline matrix is rescaled so it matches that blend. Clubs in different leagues use ClubElo when both clubs are on that list. The Elo gap, plus ClubElo's 100-point home edge, becomes expected goals with a fixed split (equal clubs are 1.45 and 1.15). Those rates go through the same Dixon-Coles scoreline grid, with rho fixed at -0.1. The conversion was not fitted on European results. If both clubs are in the same league this server has fitted, that Dixon-Coles model is used instead. If ClubElo is down and the clubs are in different fitted leagues, the older league-quality prior is the fallback and is labelled low confidence. The ratings file is `http://api.clubelo.com/YYYY-MM-DD` when that host answers; otherwise the public ranking at clubelo.com. Fixtures come from ESPN (`uefa.champions`, `uefa.europa`, `uefa.europa.conf`).

**NBA and NFL.** Elo on the classical 400-point scale, with a margin-of-victory multiplier in the FiveThirtyEight form (upsets move the rating more than expected blowouts). Home advantage is calibrated so the average predicted home-win rate matches history. The margin is a normal distribution whose median matches the Elo win probability. Team points for and against are exponential moving averages. NFL ties use the historical rate and are rare.

**NHL and MLB.** The same Poisson family as football. NHL final scores in this file never tie, because overtime and shootouts produce a winner, so tied scorelines are removed at prediction time. MLB tied scorelines are removed because games play extra innings. Shootout "goals" are not separated from played goals.

**Tennis.** One Elo per tour and one per surface (hard, clay, grass). A prediction blends them, and leans on the overall rating when either player has few matches on that surface. Set scores assume independent sets. Best of five is used for men's Grand Slams, or when you pass `best_of=5`.

**Boxing and MMA.** Smoothed comparison of Wikipedia win–loss records, with a small tilt for finish rate, age and reach when both pages state them. Method and round bins are explicitly a sketch. Confidence cannot rise above low. BoxRec is not used.

**Cricket.** A separate Elo for Tests, ODIs, T20 internationals and the IPL. Home advantage is not applied: Cricsheet does not reliably mark the home side. Test draws use the draw rate in the file.

## Measured accuracy

Held-out numbers from `PYTHONPATH=. python scripts/backtest.py`, also stored in `data/backtest_results.json`. Nothing was tuned on the holdout. A three-way coin flip has log loss about 1.099 and accuracy 33%. A two-way coin flip has log loss about 0.693 and accuracy 50%. Lower log loss and Brier score is better.

**Football, 2025/26 season, eight leagues, 2,576 matches.** The model was fit only on matches before 1 August 2025, so it does not see that season at all. The live server is fresher than this: it refits on everything up to the latest result.

| | Log loss | Brier | Outcome accuracy | Exact score in top 1 | Exact score in top 5 |
| --- | --- | --- | --- | --- | --- |
| Dixon–Coles only | 1.007 | 0.602 | 50.0% | 12.4% | 48.9% |
| Bookmaker prices only | 0.979 | 0.583 | 53.0% | — | — |
| 50/50 blend | 0.987 | 0.588 | 52.0% | — | — |

The book is better than the model. The pre-specified blend sits between them, which is what a half-weight blend should do. It does not beat the market. Exact-score rates are from the Dixon–Coles matrix before the blend. A top-1 hit rate of 12% is normal: the single most likely score is often only a 10–14% chance, so it fails most of the time. That is the point of showing a distribution.

Premier League alone (342 matches): model log loss 1.032, outcome accuracy 46.5%, exact score top 1 at 12.0% and top 5 at 48.0%. A fit that never updates during the season goes stale, and this league was harder than the eight-league pool. La Liga was 51.8% outcome accuracy and 14.3% exact top 1. The Championship was 43.3%.

**Champions League, 2024/25, 183 matches** (`PYTHONPATH=. python scripts/backtest_ucl.py`, also `data/ucl_backtest.json`). ClubElo before each kickoff, then the fixed goal conversion above. Log loss 0.950, Brier 0.562, outcome accuracy 57.9%. A constant predictor that uses this sample's own home/draw/away rates has log loss 0.982 and accuracy 51.4% (always picking the home win). A three-way coin flip is about 1.099. The conversion was not adjusted after these scores. The constant baseline is in-sample, so it is a soft comparison, not a forecast made in advance. ESPN listed every match; all 183 had a ClubElo history point before the game.

**NBA, 2025/26, walk-forward Elo, 1,803 games.** Log loss 0.633, Brier 0.437, accuracy 65.6%.

**NFL, 2026 season so far, walk-forward Elo, 193 games.** Log loss 0.623, Brier 0.438, accuracy 64.8%.

**Tennis, 2026, walk-forward overall Elo, 4,111 matches.** Log loss 0.624, Brier 0.435, accuracy 64.8%. The live model also blends surface ratings; this score does not, so it is a lower bound on the surface model rather than a different claim. Players were ordered alphabetically so the winner was not leaked into the row.

**Boxing and MMA.** Not backtested. A current win–loss record is not a history of bouts, and inventing a backtest from it would be dishonest. Confidence stays low for that reason.

## Example predictions

These were returned by the running server on 8 December 2026.

**Premier League, Saturday 12 December: Manchester City vs Chelsea.** Dixon–Coles, medium confidence (0.66). Man City 64%, draw 20%, Chelsea 16%. Expected goals 2.46–1.20. Most likely scores 2–1 (9.3%), 1–1 (8.4%), 2–0 (7.8%). Over 2.5 goals 71%. Both teams to score 65%. No bookmaker price was on the free fixture file for this match, so the market blend was not used.

**NBA: Boston Celtics vs Los Angeles Lakers.** Elo plus a normal score model, medium confidence (0.67). Celtics 66%, Lakers 34%. Expected score about 113–107. The single most likely exact score is only around 0.1%, which is what a distribution over hundreds of basketball scorelines looks like.

**ATP, hard court, best of five: Jannik Sinner vs Carlos Alcaraz.** Surface Elo, medium confidence (0.64). Sinner 62%, Alcaraz 38%. Most likely set score Sinner 3–1 (23%), then Sinner 3–2 (20%). Men's results in the file run through 22 November 2026.

**Boxing: Oleksandr Usyk vs Tyson Fury.** Record comparison, low confidence (0.40), on purpose. Usyk 52%, Fury 44%, draw 5%. Records used: Usyk 25–0–0 (16 KO), Fury 36–2–1 (25 KO), from their Wikipedia infoboxes. The method split is labelled as a sketch. The model does not know they have already fought.

## Data sources

- [football-data.co.uk](https://www.football-data.co.uk/) historical results, odds and the fixtures file. Free to use; please credit them.
- ESPN's public scoreboard JSON for upcoming fixtures and recent finals (football, including `uefa.champions`, `uefa.europa` and `uefa.europa.conf`, plus NBA, ATP, WTA, UFC, MLB). Unofficial, cached, no key. Not an ESPN product.
- [ClubElo](http://clubelo.com/) ratings (`http://api.clubelo.com/YYYY-MM-DD` when it answers, otherwise the public ranking page) for clubs that are not in the same fitted league.
- [sportsdataverse](https://github.com/sportsdataverse/sportsdataverse-data) NBA and NHL schedules.
- [nflverse](https://github.com/nflverse/nflverse-data) NFL schedules, scores and listed prices.
- [Tennis My Life](https://stats.tennismylife.org/) ATP matches, with [Jeff Sackmann's](https://github.com/JeffSackmann) ATP/WTA files via the [Aneeshers archive](https://github.com/Aneeshers/tennis-sackmann-archive) (CC BY-NC-SA 4.0) where that feed is missing. Women's matches in the archive currently stop on 25 May 2026. Non-commercial terms apply to that archive.
- [Cricsheet](https://cricsheet.org/) ball-by-ball files. Only the match info (teams, date, winner) is kept. The IPL file is `ipl_json.zip`, the JSON link on the downloads page. `ipl_male_json.zip` is only a fallback: it has been returned as a short HTML page.
- English Wikipedia, via the MediaWiki API, for boxing and MMA records and for upcoming boxing cards (bout pages in that year's "boxing matches" category). ESPN's scoreboard rejects boxing. BoxRec is not scraped.

Inter is the UI typeface, licensed under the SIL Open Font License. See `app/static/fonts/OFL.txt`.

## Limitations

Nobody can reliably call an exact football score. The useful output is the shape of the distribution: a 2–1 at 9% is a lot more likely than a 4–4, and still loses most of the time.

Ratings do not know injuries, suspensions, rotation, weather, travel or motivation. Football clubs promoted this season have a short sample and shrink toward the league average. Cross-league club matches are a prior, not a fitted model. Tennis set scores ignore momentum. NHL one-goal scorelines are a bit inflated by shootouts. Boxing probabilities ignore opponent quality.

If a sport fails to load, `/health` still returns `ok` and that sport is marked unavailable. The others keep serving.

## GOD MODE, RDK AI and pro tools

High-confidence picks, not guarantees. In out-of-sample testing roughly 1 in 4 or 5 picks at 70%+ still lost.

- **GOD MODE** (`/api/godmode?threshold=0.7`): every sport, next 7 days, picks at or above the slider (60–90%). Covers match winner, double chance, over/under 1.5 and 2.5, BTTS, and Elo/RDK AI winners in other sports. Each pick shows probability, fair odds, bookmaker and best odds, edge and a quarter-Kelly stake.
- **RDK AI**: a scikit-learn HistGradientBoosting model calibrated with isotonic regression, one per sport. Features are Elo, form, home/away, rest, shots on target (football) and odds-implied probabilities. It is ensembled 70/30 with Dixon-Coles plus market (football) or Elo (other sports). Models are in `app/rdk_ai/models/` and retrained with `python scripts/train_models.py`. The script downloads free data and keeps raw CSVs out of the repo. Backtest numbers are in `data/rdk_ai_stats.json`.
- **Tools**: value finder, odds-movement tracker (snapshots every 30 minutes), accuracy tracker with CLV, bankroll tracker (stored only on the phone), acca builder, Kelly calculator, match centre (form, H2H, corners and cards) and a 10,000-run simulator.
- **Ask RDK AI**: answers from live predictions. It uses the free Pollinations text endpoint when that is reachable, with a rule-based fallback. Call mode uses the browser's speech recognition and speech synthesis; where speech recognition isn't available, use keyboard dictation.
- **Push alerts**: set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT` as environment variables (never commit them). On iPhone, push works only from the Home Screen app on iOS 16.4+. Alerts also show as an in-app badge.

Render's free plan has a temporary disk. The pick log, odds history and push subscriptions reset on every redeploy or restart, and the app re-subscribes for push each time it opens.
