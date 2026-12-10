/**
 * DOM-level verification harness for the RDK BETS frontend.
 *
 * Loads the REAL shipped files app/static/js/app.js and app/static/js/pro.js
 * (read from disk at run time, never copies) into a jsdom document built from
 * the real shell in app/web.py, stubs fetch/localStorage/push APIs, and drives
 * the UI with real DOM events (click / change / submit) to prove or disprove
 * the fixed click handlers.
 *
 * Run:  node harness.js            (from this directory)
 * Output: one JSON object on stdout: { files, environment, results[] }.
 * Exit code 0 means the harness itself ran to completion, even when a check
 * FAILs — a FAIL is a finding about the app code, not a harness error.
 * A non-zero exit means the harness could not run (missing files, crash).
 */
"use strict";

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { JSDOM, VirtualConsole } = require("jsdom");

const REPO = path.resolve(__dirname, "..", "..");
const APP_JS = path.join(REPO, "app", "static", "js", "app.js");
const PRO_JS = path.join(REPO, "app", "static", "js", "pro.js");

function sha256(file) {
  return crypto.createHash("sha256").update(fs.readFileSync(file)).digest("hex");
}
function lineNo(src, needle) {
  const i = src.indexOf(needle);
  return i < 0 ? null : src.slice(0, i).split("\n").length;
}

const appSrc = fs.readFileSync(APP_JS, "utf8");
const proSrc = fs.readFileSync(PRO_JS, "utf8");

// ---------------------------------------------------------------- fixtures
const SPORTS = [
  {
    id: "football", name: "Football", available: true, participant: "team",
    competitions: [
      { id: "E0", name: "Premier League", badge: "ENG" },
      { id: "UEL", name: "Europa League", badge: "UEL" },
      { id: "UCL", name: "Champions League", badge: "UCL" },
    ],
  },
  {
    id: "tennis", name: "Tennis", available: true, participant: "player",
    competitions: [{ id: "atp", name: "ATP", badge: "" }],
  },
];
const FIXTURES = {
  E0: [{ id: "fx-ars-che", home: "Arsenal", away: "Chelsea", competition_name: "Premier League", competition: "E0", start_time: "2026-12-10T20:00:00Z", sport: "football" }],
  UEL: [{ id: "fx-uel-1", home: "Roma", away: "Porto", competition_name: "Europa League", competition: "UEL", start_time: "2026-12-10T20:00:00Z", sport: "football" }],
};
function predictionFor(fx) {
  return {
    sport: "football", fixture_id: fx.id, home: fx.home, away: fx.away,
    competition_name: fx.competition_name, sport_name: "Football",
    start_time: fx.start_time, confidence: { level: "medium" },
    outcomes: [
      { label: "Home win", probability: 0.55 },
      { label: "Draw", probability: 0.25 },
      { label: "Away win", probability: 0.2 },
    ],
    expected: { home: 2, away: 1, label: "goals" },
    most_likely_scores: [{ label: "2-1", probability: 0.11 }],
    markets: [], analysis: { summary: "s", form: "f", head_to_head: "h", key_factors: ["x"], confidence_note: "n" },
    warnings: [], model: "harness", data_through: "2026-12-09", score_matrix: null,
    disclaimer: "Probabilities, not guarantees.",
  };
}
const FACTORS = {
  available: true, home: "Arsenal", away: "Chelsea", referee: "A. Taylor",
  weather: { rain_mm: 0.2, wind_kmh: 12, temp_min: 4, temp_max: 7 },
  groups: [{ name: "Form", used: true, rows: [{ label: "Last 5", home: "W W D W W", away: "L W W D L", match_level: false }] }],
  note: "harness factors",
};
const GODMODE = {
  count: 1,
  picks: [{
    fixture_id: "fx-ars-che", key: "home", market: "Match winner",
    selection: "Arsenal to win", home: "Arsenal", away: "Chelsea",
    sport: "football", sport_name: "Football", competition: "Premier League",
    start_time: "2026-12-10T20:00:00Z", probability: 0.78,
    fair_odds: 1.28, book_odds: 1.35, best_odds: 1.4, edge: 0.09, source: "harness",
  }],
};

// ---------------------------------------------------------------- shell (from app/web.py render_index)
const SHELL = `<!DOCTYPE html><html><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="app-base" content="">
<title>RDK BETS</title>
</head><body>
<header class="top"><div class="brand"><p class="wordmark"><span class="rdk">RDK</span> <span class="bets">BETS</span></p></div></header>
<div class="sports" id="sports" role="tablist" aria-label="Sports"></div>
<div class="comp-wrap" id="comp-wrap"></div>
<main id="main"></main>
<nav class="tabbar" aria-label="Sections">
  <button type="button" data-tab="fixtures" class="tab is-on">Fixtures</button>
  <button type="button" data-tab="predict" class="tab">Predict</button>
  <button type="button" data-tab="god" class="tab tab-god">GOD MODE</button>
  <button type="button" data-tab="tools" class="tab">Tools</button>
  <button type="button" data-tab="ai" class="tab">RDK AI</button>
</nav>
</body></html>`;

const results = [];
function record(id, title, status, evidence) {
  results.push({ id, title, status, evidence });
}

async function main() {
  const scenario = { pushKeyEnabled: false, predictDelayMs: 0 };
  const fetchLog = [];

  const virtualConsole = new VirtualConsole(); // silence jsdom "not implemented" noise
  const dom = new JSDOM(SHELL, {
    url: "https://rdk-bets.onrender.com/",
    runScripts: "dangerously",
    pretendToBeVisual: true,
    virtualConsole,
  });
  const { window } = dom;
  const { document } = window;

  // ---- fetch stub: canned API, every request logged -----------------------
  function resp(status, body, headers = {}) {
    const text = typeof body === "string" ? body : JSON.stringify(body);
    return {
      status, ok: status >= 200 && status < 300,
      headers: { get: (n) => headers[String(n).toLowerCase()] ?? null },
      text: async () => text,
      json: async () => JSON.parse(text),
    };
  }
  window.fetch = async (url, opts = {}) => {
    const u = new URL(String(url), "https://rdk-bets.onrender.com/");
    const method = opts.method || "GET";
    fetchLog.push(`${method} ${u.pathname}${u.search}`);
    const p = u.pathname;
    if (p === "/healthz") return resp(200, { loaded: true });
    if (p === "/api/sports") return resp(200, SPORTS);
    if (p === "/api/live") return resp(200, { events: [] });
    if (p === "/api/alerts") return resp(200, { alerts: [] });
    if (p === "/api/push/key") {
      return scenario.pushKeyEnabled
        ? resp(200, { enabled: true, key: Buffer.alloc(65, 4).toString("base64url") })
        : resp(200, { enabled: false });
    }
    if (p === "/api/push/subscribe" && method === "POST") return resp(200, { ok: true });
    if (p === "/api/ai/summary") return resp(200, { total_matches: 1000, since: "2010", sports: { football: { report: {} } } });
    if (p === "/api/godmode") return resp(200, GODMODE);
    if (p === "/api/tracker") return resp(200, { live: { overall: { n: 0, won: 0 }, per_market: {}, per_sport: {}, pending: 0 }, backtest: { football: {} }, recent: [], note: "" });
    if (p === "/api/value") return resp(200, { bets: [] });
    if (p === "/api/chat" && method === "POST") {
      return resp(200, { answer: "Arsenal are 55% to win this one.", source: "rules", followups: ["Why is Arsenal favoured?", "What about BTTS?"] });
    }
    const fx = p.match(/^\/api\/sports\/football\/fixtures$/);
    if (fx) return resp(200, FIXTURES[u.searchParams.get("competition")] || FIXTURES.E0);
    const pr = p.match(/^\/api\/predict\/football\/(.+)$/);
    if (pr) {
      const id = decodeURIComponent(pr[1]);
      const row = Object.values(FIXTURES).flat().find((f) => f.id === id);
      // Optional latency, so tests can hold a fetch in flight while the
      // user acts (Back, sport switch) and see whether the late response
      // still applies itself.
      if (scenario.predictDelayMs) await new Promise((r) => setTimeout(r, scenario.predictDelayMs));
      return row ? resp(200, predictionFor(row)) : resp(404, { detail: "unknown fixture" });
    }
    if (p === "/api/match/football/centre") {
      return resp(200, {
        home: { team: u.searchParams.get("home"), last10: [{ result: "W", date: "2026-12-01", venue: "H", opponent: "Spurs", score: "2-0" }] },
        away: { team: u.searchParams.get("away"), last10: [{ result: "L", date: "2026-12-01", venue: "A", opponent: "Spurs", score: "0-1" }] },
        h2h: [{ date: "2026-11-01", home: "Arsenal", away: "Chelsea", score: "2-1" }],
        source: "harness",
      });
    }
    if (p === "/api/simulate") {
      return resp(200, { sims: 10000, scores: [{ score: "2-1", share: 0.11 }], goals: [{ total: 3, share: 0.3 }], home_win: 0.55, draw: 0.25, away_win: 0.2, over15: 0.8, over25: 0.55, over35: 0.3, btts: 0.6, unit: "goals" });
    }
    if (p === "/api/match/football/factors") return resp(200, FACTORS);
    if (p === "/api/refresh" && method === "POST") return resp(200, { ok: true });
    return resp(404, { detail: `not stubbed: ${p}` });
  };

  // ---- browser-capability stubs (push/alerts need these) ------------------
  function NotificationStub() {}
  NotificationStub.permission = "default";
  NotificationStub.requestPermission = async () => { NotificationStub.permission = "granted"; return "granted"; };
  window.Notification = NotificationStub;
  window.PushManager = function PushManager() {};
  const fakeSub = {
    endpoint: "https://example.invalid/push/1",
    keys: { p256dh: "x", auth: "y" },
    toJSON() { return { endpoint: this.endpoint, keys: this.keys }; },
  };
  const fakeReg = { pushManager: { getSubscription: async () => null, subscribe: async () => fakeSub } };
  Object.defineProperty(window.navigator, "serviceWorker", {
    value: { ready: Promise.resolve(fakeReg), register: async () => fakeReg },
    configurable: true,
  });
  window.URL.createObjectURL = () => "blob:harness-fake-url";
  window.URL.revokeObjectURL = () => {};

  // ---- load the REAL files, pro.js first then app.js (as in web.py) -------
  function inject(src) {
    const s = document.createElement("script");
    s.textContent = src;
    document.head.appendChild(s);
  }
  inject(proSrc);
  inject(appSrc);

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  async function waitFor(fn, timeout = 5000) {
    const start = Date.now();
    let v;
    while (Date.now() - start < timeout) {
      v = fn();
      if (v) return v;
      await sleep(25);
    }
    return fn();
  }
  function click(el) {
    el.dispatchEvent(new window.MouseEvent("click", { bubbles: true, cancelable: true }));
  }
  const q = (sel) => document.querySelector(sel);
  const toastText = () => (q(".toast") ? q(".toast").textContent : "");
  // jsdom's resizeTo() is not implemented; shadow innerWidth directly.
  // app.js reads window.innerWidth in openFixture() and render(), so this
  // controls narrow (detail-only) vs desktop (split) layout for real.
  function setWidth(px) {
    Object.defineProperty(window, "innerWidth", { value: px, configurable: true });
  }
  const firstFixtureButton = () => document.querySelector("article.fixture button[data-fixture]");

  // Wait for first load: sports + competition select rendered.
  await waitFor(() => q("#comp"), 8000);
  if (!q("#comp")) {
    record("setup", "Harness setup", "FAIL", "Competition select never rendered after loadSports; fetch log: " + fetchLog.join(" | "));
    finish(1);
    return;
  }

  // ---------------------------------------------------------- (3) competition
  {
    const sel = q("#comp");
    sel.value = "UEL";
    sel.dispatchEvent(new window.Event("change", { bubbles: true }));
    await waitFor(() => fetchLog.some((l) => l.includes("/api/sports/football/fixtures") && l.includes("competition=UEL")));
    window.RDKApp.render(); // re-render must not lose the choice
    await sleep(50);
    const after = q("#comp");
    const fetchedUEL = fetchLog.some((l) => l.includes("competition=UEL"));
    const ok = after && after.value === "UEL" && fetchedUEL;
    record("3-competition", "Competition dropdown: select Europa League, survives re-render",
      ok ? "PASS" : "FAIL",
      `select value after change+render=${after ? JSON.stringify(after.value) : "select gone"}; fixtures fetched with competition=UEL=${fetchedUEL}; last fixtures request=${[...fetchLog].reverse().find((l) => l.includes("fixtures")) || "none"}`);
  }

  // ------------------------------------------- (1) summary click / hypothesis
  let hyp;
  {
    // Open the Europa League fixture in narrow layout (detail-only view).
    setWidth(390);
    const btn = await waitFor(() => document.querySelector('button[data-fixture="fx-uel-1"]'));
    if (!btn) {
      record("1-summary", "Clicking <summary> inside .pro-extra does not close detail / reset competition", "FAIL", "UEL fixture button never rendered; main HTML: " + document.querySelector("#main").innerHTML.slice(0, 300));
      hyp = { verdict: "INCONCLUSIVE", evidence: "could not open fixture" };
    } else {
      click(btn);
      const summary = await waitFor(() => document.querySelector(".pro-extra summary"), 8000);
      const detailsBefore = document.querySelector(".factor-group");
      const openBefore = detailsBefore ? detailsBefore.open : null;
      const predBefore = window.RDKApp.currentPrediction();
      const compBefore = q("#comp") ? q("#comp").value : "(no select in detail view)";
      if (!summary) {
        record("1-summary", "Clicking <summary> inside .pro-extra does not close detail / reset competition", "FAIL",
          `detail opened but .pro-extra <summary> never rendered (hydrate did not fill factors). detail present=${!!q(".detail")}, prediction=${predBefore ? predBefore.home + " v " + predBefore.away : "null"}`);
        hyp = { verdict: "INCONCLUSIVE", evidence: "no summary rendered to click" };
      } else {
        click(summary);
        await sleep(100);
        const predAfter = window.RDKApp.currentPrediction();
        const detailAfter = !!q(".detail");
        const compAfter = q("#comp") ? q("#comp").value : "(no select in detail view)";
        const listAfter = !!document.querySelector("article.fixture");
        const ok = detailAfter && predAfter !== null && compAfter === "UEL";
        const guardLine = lineNo(appSrc, 'if (event.target.closest("details, summary")) return;');
        const sportLine = lineNo(appSrc, 'const sport = event.target.closest("[data-sport]")');
        const extraLine = lineNo(proSrc, 'data-sport="${esc(pred.sport)}"');
        record("1-summary", "Clicking <summary> inside .pro-extra does not close detail / reset competition",
          ok ? "PASS" : "FAIL",
          `before: prediction=${predBefore ? predBefore.home + " v " + predBefore.away : "null"}, competition=${compBefore}, <details>.open=${openBefore}; ` +
          `after summary click: prediction=${predAfter ? predAfter.home + " v " + predAfter.away : "null"}, detail in DOM=${detailAfter}, fixture list shown=${listAfter}, competition=${compAfter}. ` +
          `Code path: app.js details guard at line ${guardLine} runs BEFORE sport branch at line ${sportLine}; pro.js extraPlaceholder renders .pro-extra with data-sport at line ${extraLine}.`);
        hyp = {
          verdict: ok ? "REFUTED" : "CONFIRMED",
          evidence: ok
            ? `Current files: details guard (app.js:${guardLine}) precedes the sport branch (app.js:${sportLine}), so the click returns early; detail stayed open, prediction intact, competition stayed UEL. The bug described (sport branch firing first) is NOT present in these files.`
            : `Current files: summary click closed the detail and/or reset the competition (prediction after=${predAfter ? "present" : "null"}, detail=${detailAfter}, competition=${compAfter}), i.e. the sport branch fired before the details guard.`,
        };
      }
    }
  }

  // ------------------------------------------------------------- (2) Back
  {
    // Deterministic race test: the fixture was opened in check 1, so its
    // prediction is cached and the detail renders at once, while the fresh
    // fetch is still in flight. Back must stick once that fetch lands.
    // openFixture() has no staleness guard (unlike loadFixtures, which
    // checks `path === fixturesPath()` before applying rows), so a late
    // resolution re-applies state.prediction and re-renders the detail.
    scenario.predictDelayMs = 400;
    const out = [];
    let okAll = true;
    async function openThenBack(layout, width) {
      setWidth(width);
      // Setup: make sure we start from the list, not an already-open detail.
      if (q(".detail")) { click(q("#back")); await sleep(700); }
      const b = await waitFor(() => firstFixtureButton());
      if (!b) { okAll = false; out.push(`${layout}: fixture button missing`); return; }
      click(b);
      await waitFor(() => q(".detail")); // cached render: instant, fetch in flight
      const split = document.querySelector("#main").classList.contains("with-detail");
      const back = q("#back");
      if (!back) { okAll = false; out.push(`${layout}: no #back button`); return; }
      click(back);
      const closedSync = !q(".detail") && window.RDKApp.currentPrediction() === null;
      await sleep(800); // let the in-flight /api/predict resolve (400ms) + render
      const closed = !q(".detail") && !!document.querySelector("article.fixture") && window.RDKApp.currentPrediction() === null;
      if (!closed) okAll = false;
      out.push(`${layout} (width ${width}${split ? ", split view" : ", detail-only"}): synchronously after Back click detail closed + prediction null=${closedSync}; after the in-flight fetch landed: detail closed=${!q(".detail")}, list shown=${!!document.querySelector("article.fixture")}, prediction null=${window.RDKApp.currentPrediction() === null}`);
    }
    await openThenBack("narrow", 390);
    await openThenBack("desktop", 1280);
    scenario.predictDelayMs = 0;
    record("2-back", "Back button (#back) closes the detail in narrow and desktop layouts — and stays closed when the in-flight fetch lands",
      okAll ? "PASS" : "FAIL",
      out.join(" | ") + ". Handler: app.js .detail/.pro-extra block, event.target.closest('#back') (line " + lineNo(appSrc, 'if (event.target.closest("#back"))') + "); suspected root cause: openFixture() applies its awaited /api/predict response unconditionally in finally/render with no check that the fixture is still open (contrast loadFixtures' `if (path === fixturesPath())` guard).");
  }

  // ------------------------------------------------------------ (4) Log bet
  {
    setWidth(390);
    click(q('[data-tab="god"]'));
    const logBtn = await waitFor(() => document.querySelector("[data-logbet]"), 8000);
    if (!logBtn) {
      record("4-logbet", "Log bet shows inline stake form; Confirm logs the bet", "FAIL", "No [data-logbet] button rendered in God Mode; fetch log: " + fetchLog.filter((l) => l.includes("godmode") || l.includes("ai/")).join(" | "));
    } else {
      click(logBtn);
      await sleep(50);
      const stake = q("#lb-stake");
      const confirm = q("#lb-confirm");
      if (!stake || !confirm) {
        record("4-logbet", "Log bet shows inline stake form; Confirm logs the bet", "FAIL", `inline form missing after Log bet click: #lb-stake=${!!stake}, #lb-confirm=${!!confirm}`);
      } else {
        stake.value = "5";
        click(confirm);
        await sleep(100);
        let bets = [];
        try { bets = JSON.parse(window.localStorage.getItem("rdk_bets") || "[]"); } catch { /* ignore */ }
        const logged = bets.find((b) => b.desc && b.desc.includes("Arsenal to win"));
        const ok = !!logged && Number(logged.stake) === 5 && toastText().includes("Bet logged");
        record("4-logbet", "Log bet shows inline stake form; Confirm logs the bet",
          ok ? "PASS" : "FAIL",
          `inline form shown (#lb-stake + #lb-confirm); after Confirm: stored bets=${bets.length}, logged stake=${logged ? logged.stake : "none"}, toast=${JSON.stringify(toastText())}`);
      }
    }
  }

  // ---------------------------------------------------------- (5) Delete bet
  {
    click(q('[data-tab="tools"]'));
    await waitFor(() => q("[data-tool]"));
    const bankChip = await waitFor(() => document.querySelector('[data-tool="bank"]'));
    if (!bankChip) {
      record("5-delbet", "Delete bet removes the row", "FAIL", "Bank tool chip never rendered");
    } else {
      click(bankChip);
      // A pending bet has no Delete button by design (renderBank only shows
      // data-delbet on settled bets), so settle it first, then delete it.
      const settle = await waitFor(() => document.querySelector('[data-settle][data-res="won"]'), 8000);
      if (!settle) {
        record("5-delbet", "Delete bet removes the row", "FAIL", "No [data-settle] Won button in Bank view (bet from check 4 may not have been stored)");
      } else {
        click(settle);
        const del = await waitFor(() => document.querySelector("[data-delbet]"), 8000);
        if (!del) {
          record("5-delbet", "Delete bet removes the row", "FAIL", "Bet settled (Won) but no [data-delbet] button appeared");
        } else {
          click(del);
          await sleep(100);
          let bets = [];
          try { bets = JSON.parse(window.localStorage.getItem("rdk_bets") || "[]"); } catch { /* ignore */ }
          const rowGone = !document.querySelector("[data-delbet]");
          const toast = q(".toast");
          const ok = bets.length === 0 && rowGone && toastText().includes("Bet deleted") && !!toast.querySelector("button");
          record("5-delbet", "Delete bet removes the row",
            ok ? "PASS" : "FAIL",
            `bet settled Won, then Delete clicked: stored bets=${bets.length}, row gone=${rowGone}, toast=${JSON.stringify(toastText())}, Undo button present=${!!(toast && toast.querySelector("button"))}`);
        }
      }
    }
  }

  // --------------------------------------------------------- (6) Export JSON
  {
    const exp = q("#bk-export");
    if (!exp) {
      record("6-export", "Export JSON creates toast + fallback link", "FAIL", "No #bk-export button in Bank view");
    } else {
      click(exp);
      await sleep(100);
      const fallback = q("#bk-export-fallback");
      const ok = toastText().includes("Bankroll exported") && !!fallback;
      record("6-export", "Export JSON creates toast + fallback link",
        ok ? "PASS" : "FAIL",
        `toast=${JSON.stringify(toastText())}; fallback link #bk-export-fallback present=${!!fallback}${fallback ? ` (href=${fallback.getAttribute("href")}, download=${fallback.getAttribute("download")})` : ""}; note: jsdom has no real download, so only toast + fallback link are asserted`);
    }
  }

  // ------------------------------------------------------------- (7) Alerts
  {
    click(q('[data-tab="god"]'));
    const pushBtn = await waitFor(() => q("#push-on"), 8000);
    if (!pushBtn) {
      record("7-alerts", "Turn on alerts reports inline (success or honest failure)", "FAIL",
        "No #push-on button in God Mode alerts card (supported=" + ("serviceWorker" in window.navigator) + ", Notification in window=" + ("Notification" in window) + ", permission=" + window.Notification.permission + ")");
    } else {
      // 7a: push key disabled on the server -> honest inline failure.
      scenario.pushKeyEnabled = false;
      click(pushBtn);
      await waitFor(() => toastText().length > 0, 5000);
      await sleep(100);
      const failToast = toastText();
      const cardTextA = (document.querySelector(".alerts-card") || { textContent: "" }).textContent;
      const failOk = failToast.includes("couldn't be turned on") && cardTextA.includes("couldn't be turned on");
      // 7b: push key enabled + working subscription -> success inline.
      scenario.pushKeyEnabled = true;
      window.Notification.permission = "default"; // fresh state for the second attempt
      window.RDKApp.render(); // re-render the God Mode card so #push-on returns
      const pushBtn2 = await waitFor(() => q("#push-on"), 5000);
      let successOk = false;
      let successToast = "";
      let cardTextB = "";
      if (pushBtn2) {
        click(pushBtn2);
        await waitFor(() => toastText().includes("Alerts on"), 5000);
        await sleep(100);
        successToast = toastText();
        cardTextB = (document.querySelector(".alerts-card") || { textContent: "" }).textContent;
        successOk = successToast.includes("Alerts on") && cardTextB.includes("Alerts are on for 75%+ picks");
      }
      const ok = failOk && successOk;
      record("7-alerts", "Turn on alerts reports inline (success or honest failure)",
        ok ? "PASS" : "FAIL",
        `failure path (push key disabled): toast=${JSON.stringify(failToast)}, inline card reports failure=${cardTextA.includes("couldn't be turned on")}; ` +
        `success path (push key enabled): toast=${JSON.stringify(successToast)}, inline card status=${JSON.stringify(cardTextB.slice(0, 120))}, success=${successOk}. Handler: pro.js #push-on -> subscribePush(true), S.pushNote + toast on failure.`);
    }
  }

  // --------------------------------------------------- (8) chat follow-up chips
  {
    click(q('[data-tab="ai"]'));
    const form = await waitFor(() => q("#chat-form"), 8000);
    if (!form) {
      record("8-followups", "Follow-up chips render under a chat reply", "FAIL", "Chat form never rendered on AI tab");
    } else {
      const input = q("#chat-in");
      input.value = "best picks this week";
      form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
      const chips = await waitFor(() => {
        const els = [...document.querySelectorAll(".followups [data-followup]")];
        return els.length ? els : null;
      }, 8000);
      const botMsgs = [...document.querySelectorAll(".msg.bot p")].map((p) => p.textContent);
      const ok = !!chips && chips.length === 2 && botMsgs.some((t) => t.includes("Arsenal are 55%"));
      record("8-followups", "Follow-up chips render under a chat reply",
        ok ? "PASS" : "FAIL",
        chips
          ? `chips=${JSON.stringify(chips.map((c) => c.dataset.followup))}; bot reply present=${botMsgs.some((t) => t.includes("Arsenal are 55%"))}; last bot msg=${JSON.stringify(botMsgs[botMsgs.length - 1] || "")}`
          : `no .followups chips rendered; bot messages=${JSON.stringify(botMsgs)}; fetch log (chat)=${fetchLog.filter((l) => l.includes("/api/chat")).join(" | ") || "none"}`);
    }
  }

  // Hypothesis entry (check 1 is the live test; this is the verdict).
  results.push({
    id: "hypothesis",
    title: "Hypothesis: <summary> click inside .pro-extra fires the sport branch before the details guard",
    status: hyp ? hyp.verdict : "INCONCLUSIVE",
    evidence: hyp ? hyp.evidence : "check 1 did not run",
  });

  finish(0);

  function finish(code) {
    const out = {
      files: {
        "app/static/js/app.js": { sha256: sha256(APP_JS) },
        "app/static/js/pro.js": { sha256: sha256(PRO_JS) },
      },
      environment: { node: process.version, jsdom: require("jsdom/package.json").version },
      results,
    };
    fs.writeFileSync(path.join(__dirname, "results.json"), JSON.stringify(out, null, 2));
    process.stdout.write(JSON.stringify(out, null, 2) + "\n");
    try { dom.window.close(); } catch { /* ignore */ }
    process.exit(code);
  }
}

main().catch((err) => {
  process.stdout.write(JSON.stringify({
    files: {
      "app/static/js/app.js": { sha256: sha256(APP_JS) },
      "app/static/js/pro.js": { sha256: sha256(PRO_JS) },
    },
    environment: { node: process.version, jsdom: require("jsdom/package.json").version },
    results: [...results, { id: "harness", title: "Harness crashed", status: "FAIL", evidence: String(err && err.stack || err) }],
  }, null, 2) + "\n");
  process.exit(2);
});
