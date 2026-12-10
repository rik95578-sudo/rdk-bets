# DOM harness — RDK BETS frontend click-handler verification

## What it is

`harness.js` loads the **real shipped files** `app/static/js/app.js` and
`app/static/js/pro.js` (read from disk at run time, never copies) into a
jsdom document built from the real HTML shell in `app/web.py`, stubs
`fetch` / `localStorage` / push APIs, and drives the UI with **real DOM
events** (`click` / `change` / `submit`) to prove or disprove the fixed
click handlers.

## Run

```sh
node harness.js            # from this directory; prints one JSON object
```

or via pytest (from the repo root), which asserts the harness itself ran
and reported, without requiring every app check to pass:

```sh
/tmp/rdk-venv/bin/python -m pytest tests/test_dom_harness.py -q
```

`results.json` in this directory is the last run's output (regenerated
every run). Exit code 0 means the harness ran to completion — a check
marked FAIL is a finding about the app code, not a harness error.
Non-zero means the harness itself could not run.

## Checks

| id | What is exercised |
|----|-------------------|
| `3-competition` | Competition `<select>` change (real `change` event) picks Europa League (`UEL`) and survives a re-render |
| `1-summary` | Clicking a `<summary>` inside the hydrated `.pro-extra` (which carries `data-sport` + `data-fixture`) does not close the detail or reset the competition — the Dec 2026 hypothesis |
| `2-back` | `#back` closes the detail in narrow (390px, detail-only) and desktop (1280px, split) layouts, and **stays** closed when the in-flight `/api/predict` fetch lands |
| `4-logbet` | Log bet shows the inline stake form; Confirm stores the bet in `localStorage` and toasts |
| `5-delbet` | Settling a bet then Delete removes the row (pending bets have no Delete button by design — only settled ones do) and offers Undo |
| `6-export` | Export JSON toasts and adds the `#bk-export-fallback` link |
| `7-alerts` | Turn on alerts reports inline in both directions: honest failure when the push key is disabled, success when subscription works |
| `8-followups` | Follow-up chips render under a chat reply |
| `hypothesis` | Verdict on the `<summary>`/sport-branch hypothesis, with the exact code path |

## Stubs and limitations

- `fetch` is fully stubbed with canned API data (sports, fixtures,
  predictions, match centre / simulate / factors, God Mode, tracker,
  chat, push key). Every request is logged; checks assert on the
  request log where it matters (e.g. `competition=UEL`).
- Push is emulated: `Notification` (mutable `permission`),
  `PushManager`, and `navigator.serviceWorker.ready` resolving to a
  fake registration, so both the failure and success paths of
  `subscribePush()` run for real. No real push subscription happens.
- jsdom has no real downloads: Export JSON is verified by its toast
  and fallback link, not by a file landing in Downloads. The anchor's
  `blob:` click is a no-op here.
- jsdom's `window.resizeTo()` is not implemented, so layout width is
  controlled by shadowing `window.innerWidth` — `app.js` reads that
  value in `openFixture()` and `render()`, so narrow vs desktop
  behaviour is exercised for real.
- No service worker runs in jsdom; the stale-cache question
  (`ASSET_V`) is a deployment concern, not something this harness can
  observe. Note the working tree already versions assets by content
  hash in `app/web.py` (`asset_version()`), while HEAD still has
  `ASSET_V = "7"`.

## Findings (current files, see `results.json` for hashes)

- Hypothesis **REFUTED** for the current files: the details guard
  (`app.js:580`) now runs before the sport branch (`app.js:598`), so a
  `<summary>` click returns early and the detail stays open with the
  competition intact. The bug as described existed in the earlier
  handler order (the fix's own comment in `app.js` says so).
- **Back button race (real, current files):** the `#back` handler
  itself works — synchronously after the click the detail is closed
  and the prediction is null in both layouts. But `openFixture()` has
  no staleness guard: if its `/api/predict` fetch is still in flight
  (cached render shows the detail at once), the late response
  re-applies `state.prediction` and re-renders — on desktop the detail
  pops back open; on narrow the prediction is silently resurrected.
  `loadFixtures()` already has the matching guard
  (`if (path === fixturesPath())`); `openFixture()` needs the same
  treatment (e.g. only apply if the requested fixture is still the
  open one). Same root cause would also undo a sport switch made while
  a fixture fetch is in flight.
