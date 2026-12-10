const BASE = (document.querySelector('meta[name="app-base"]')?.content || "").replace(/\/$/, "");
const main = document.querySelector("#main");
const sportsEl = document.querySelector("#sports");
const compEl = document.querySelector("#comp-wrap");

const state = {
  sports: [],
  sport: "football",
  competition: null,
  tab: "fixtures",
  fixtures: [],
  prediction: null,
  detailOnly: false,
  loading: false,
  error: null,
  fullMatrix: false,
  live: [],
  predictHome: "",
  predictAway: "",
};

if (new URLSearchParams(location.search).has("standalone")) {
  document.body.classList.add("standalone-preview");
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

// Last good responses are kept on the phone, so the app opens with data at once and
// refreshes in the background. A small "updating…" badge shows meanwhile.
const LSC = {
  get(path) { try { const v = JSON.parse(localStorage.getItem(`rdkc:${path}`)); return v ? v.b : null; } catch { return null; } },
  set(path, body) { try { const s = JSON.stringify({ t: Date.now(), b: body }); if (s.length < 450000) localStorage.setItem(`rdkc:${path}`, s); } catch { /* storage full */ } },
};
window.RDKCache = LSC;
let readyTimer = null;
let inflight = 0;
let serverStale = false;
// on=true: the server is still loading (stale snapshot or 503) until /healthz says loaded.
// on=false: just re-evaluate (background requests finishing).
function setUpdating(on) {
  if (on) serverStale = true;
  document.body.classList.toggle("is-updating", serverStale || inflight > 0);
  if (on && !readyTimer) {
    readyTimer = setInterval(async () => {
      try {
        const r = await fetch(`${BASE}/healthz`, { cache: "no-store" });
        const j = await r.json();
        if (j.loaded) {
          clearInterval(readyTimer); readyTimer = null;
          serverStale = false;
          document.body.classList.toggle("is-updating", inflight > 0);
          window.dispatchEvent(new Event("rdk:fresh"));
        }
      } catch { /* offline: keep showing the saved data */ }
    }, 8000);
  }
}
window.RDKUpdating = setUpdating;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function api(path, attempt = 0) {
  const response = await fetch(`${BASE}${path}`);
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = { message: text }; }
  if (response.status === 401 || response.status === 429) {
    window.location.replace("/");
    throw new Error("Private");
  }
  if (response.status === 503 && attempt < 10) {
    // Only retry a 503 that is the server-still-loading signal ("Updating data"
    // or a Retry-After header). Any other 503 means the data is unavailable,
    // not loading, so fail at once instead of retrying for ~40 minutes.
    const detail = body?.detail;
    const detailText = typeof detail === "string" ? detail : detail?.message || body?.message || "";
    const isLoadingSignal = detailText.includes("Updating data") || Boolean(response.headers.get("Retry-After"));
    if (isLoadingSignal) {
      setUpdating(true);
      await sleep(6000);
      return api(path, attempt + 1);
    }
  }
  if (!response.ok) {
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail : detail?.message || body?.message || `Request failed (${response.status})`;
    const error = new Error(message);
    error.candidates = detail?.candidates || [];
    error.status = response.status;
    throw error;
  }
  if (response.headers.get("X-RDK-Stale") === "1") setUpdating(true);
  LSC.set(path, body);
  return body;
}

// ---------------------------------------------------------------- live scores
const norm = (name) => String(name || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
  .replace(/\b(fc|afc|cf|sc|ac|the|and|club|de|real)\b|&|\./g, " ").replace(/\s+/g, " ").trim();
function sameTeam(a, b) {
  const x = norm(a); const y = norm(b);
  if (!x || !y) return false;
  if (x === y || x.includes(y) || y.includes(x)) return true;
  const tx = x.split(" ").filter((t) => t.length >= 4);
  return tx.some((t) => y.split(" ").includes(t));
}
function liveFor(fixture) {
  return (state.live || []).find((e) => sameTeam(e.home, fixture.home) && sameTeam(e.away, fixture.away)
    || sameTeam(e.home_short, fixture.home) && sameTeam(e.away_short, fixture.away));
}
async function loadLive() {
  try {
    const r = await fetch(`${BASE}/api/live`, { cache: "no-store" });
    if (!r.ok) return;
    const j = await r.json();
    state.live = j.events || [];
    if (state.tab === "fixtures" && !state.detailOnly && !state.loading) render();
  } catch { /* optional */ }
}

function pct(probability) {
  const value = Number(probability) * 100;
  return value >= 10 ? `${value.toFixed(0)}%` : `${value.toFixed(1)}%`;
}

function initials(name) {
  const skip = new Set(["fc", "afc", "the", "and"]);
  const parts = String(name).replace(/&/g, " ").split(/\s+/).filter((part) => part && !skip.has(part.toLowerCase()));
  if (!parts.length) return "—";
  if (parts.length === 1) return parts[0].slice(0, 3).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function zoneOffsetMs(instant, timeZone) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone, hourCycle: "h23",
    year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(instant).map((part) => [part.type, part.value]));
  const asUtc = Date.UTC(Number(parts.year), Number(parts.month) - 1, Number(parts.day), Number(parts.hour) % 24, Number(parts.minute), Number(parts.second));
  return asUtc - instant.getTime();
}

function parseInZone(iso, timeZone) {
  const [day, clock = "00:00:00"] = iso.split("T");
  const [year, month, date] = day.split("-").map(Number);
  const [hour, minute, second] = clock.split(":").map(Number);
  const wall = Date.UTC(year, month - 1, date, hour || 0, minute || 0, second || 0);
  let utc = wall;
  for (let step = 0; step < 3; step += 1) {
    utc = wall - zoneOffsetMs(new Date(utc), timeZone);
  }
  return new Date(utc);
}

function formatUk(instant) {
  const label = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/London",
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(instant);
  return `${label} UK`;
}

function whenLabel(fixture) {
  if (fixture.time_label) return fixture.time_label;
  const iso = fixture.start_time;
  if (!iso) return "Date to be confirmed";
  if (!iso.includes("T")) return pretty(iso.slice(0, 10));
  const hasZone = /[zZ]|[+-]\d\d:?\d\d$/.test(iso);
  const parsed = hasZone
    ? new Date(iso)
    : (fixture.sport === "american_football" ? parseInZone(iso, "America/New_York") : null);
  if (!parsed || Number.isNaN(parsed.getTime())) {
    const [day, time] = iso.split("T");
    return `${pretty(day)} · ${time.slice(0, 5)}`;
  }
  return formatUk(parsed);
}

function pretty(day) {
  const parsed = new Date(`${day}T12:00:00`);
  if (Number.isNaN(parsed.getTime())) return day;
  return new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" }).format(parsed);
}

function isProTab() {
  return Boolean(window.RDKPro && window.RDKPro.tabs.includes(state.tab));
}

function renderSports() {
  if (isProTab()) {
    sportsEl.innerHTML = "";
    compEl.innerHTML = "";
    return;
  }
  sportsEl.innerHTML = state.sports.map((sport) => `
    <button type="button" class="chip" role="tab" data-sport="${esc(sport.id)}" aria-pressed="${sport.id === state.sport}">
      ${esc(sport.name)}
    </button>`).join("");
  const current = state.sports.find((sport) => sport.id === state.sport);
  const comps = current?.competitions || [];
  if (!comps.length || state.tab === "about") {
    compEl.innerHTML = "";
    return;
  }
  const options = [`<option value="">All competitions</option>`].concat(comps.map((comp) => (
    `<option value="${esc(comp.id)}" ${comp.id === state.competition ? "selected" : ""}>${comp.badge ? `${esc(comp.badge)} · ` : ""}${esc(comp.name)}</option>`
  )));
  // Rebuilding the <select> on every render can replace it while the user is
  // choosing (a concurrent refresh discards the click). If an identical select
  // already exists, keep it and only sync its value.
  const existing = compEl.querySelector("#comp");
  const optionIds = ["", ...comps.map((comp) => comp.id)];
  if (existing && existing.options.length === optionIds.length
    && [...existing.options].every((opt, i) => opt.value === optionIds[i])) {
    existing.value = state.competition || "";
    return;
  }
  compEl.innerHTML = `<label class="kicker" for="comp">Competition</label><select id="comp" class="select">${options.join("")}</select>`;
}

function skeleton() {
  return `<div class="skel"></div><div class="skel"></div><div class="skel"></div>`;
}

function renderFixtures() {
  if (state.loading) return skeleton();
  if (state.error) {
    return `<section class="card error-box"><h3>Couldn't load fixtures</h3><p class="muted">${esc(state.error)}</p><button class="btn" type="button" id="retry">Try again</button></section>`;
  }
  if (!state.fixtures.length) {
    return `<section class="card empty"><p class="kicker">Fixtures</p><h3>Nothing scheduled in this window</h3><p class="muted">You can still price any matchup from the Predict tab.</p><button class="btn" type="button" data-go="predict">Predict a matchup</button></section>`;
  }
  return state.fixtures.map((fixture) => { const lv = liveFor(fixture); return `
    <article class="card fixture${lv && lv.state === "in" ? " is-live" : ""}" data-fixture="${esc(fixture.id)}">
      ${lv ? `<p class="live-score"><span class="${lv.state === "in" ? "live-dot" : "ft"}">${lv.state === "in" ? "LIVE" : "FT"}</span> <b>${esc(lv.score_home)}–${esc(lv.score_away)}</b> ${lv.state === "in" ? esc(lv.detail || lv.clock || "") : ""}</p>` : ""}
      <div class="fixture-top">
        <p class="kicker">${fixture.badge ? `<span class="comp-badge">${esc(fixture.badge)}</span>` : ""}${esc(fixture.competition_name)}</p>
        <p class="when">${esc(whenLabel(fixture))}</p>
      </div>
      <div class="sides">
        <div class="side"><span class="mark">${esc(initials(fixture.home))}</span>${esc(fixture.home)}</div>
        <div class="vs">VS</div>
        <div class="side"><span class="mark">${esc(initials(fixture.away))}</span>${esc(fixture.away)}</div>
      </div>
      <button class="btn full" type="button" data-fixture="${esc(fixture.id)}">Probabilities</button>
    </article>`; }).join("");
}

function renderPredictForm(message = "", candidates = []) {
  const sport = state.sports.find((item) => item.id === state.sport);
  const person = sport?.participant === "player" || sport?.participant === "fighter";
  const homeLabel = person ? "First name" : "Home side";
  const awayLabel = person ? "Second name" : "Away side";
  const tennis = state.sport === "tennis";
  const candidateHtml = candidates.length
    ? `<div class="suggest">${candidates.map((row) => `<button type="button" data-fill="${esc(row.name)}" data-which="home">${esc(row.name)}${row.competition_name ? ` · ${esc(row.competition_name)}` : ""}</button>`).join("")}</div>`
    : "";
  return `
    <section class="card">
      <p class="kicker">Any matchup</p>
      <h2 style="margin:0 0 8px">Name two sides</h2>
      <p class="muted">Same league or tour when you can. Boxing and MMA use public records and stay low confidence.</p>
      <form id="predict-form">
        <div class="field"><label for="home">${homeLabel}</label><input id="home" name="home" autocomplete="off" required placeholder="${person ? "Jannik Sinner" : "Arsenal"}" value="${esc(state.predictHome)}"></div>
        <div id="home-suggest"></div>
        <div class="field"><label for="away">${awayLabel}</label><input id="away" name="away" autocomplete="off" required placeholder="${person ? "Carlos Alcaraz" : "Liverpool"}" value="${esc(state.predictAway)}"></div>
        ${tennis ? `<div class="field"><label for="surface">Surface</label><select id="surface" class="select"><option value="">Unknown</option><option>Hard</option><option>Clay</option><option>Grass</option></select></div>
        <div class="field"><label for="best">Match length</label><select id="best" class="select"><option value="">Auto</option><option value="3">Best of 3</option><option value="5">Best of 5</option></select></div>` : ""}
        ${message ? `<p class="warn">${esc(message)}</p>${candidateHtml}` : ""}
        <button class="btn full" type="submit" id="go">Get probabilities</button>
      </form>
    </section>`;
}

function matrixHtml(prediction) {
  const matrix = prediction.score_matrix;
  if (!matrix) return "";
  const limit = state.fullMatrix ? matrix.home_labels.length : Math.min(7, matrix.home_labels.length);
  const max = Math.max(...matrix.probabilities.flat().map(Number));
  let head = `<tr><th></th>${matrix.away_labels.slice(0, limit).map((label) => `<th>${esc(label)}</th>`).join("")}</tr>`;
  let body = "";
  for (let i = 0; i < limit; i += 1) {
    body += `<tr><th>${esc(matrix.home_labels[i])}</th>`;
    for (let j = 0; j < limit; j += 1) {
      const value = Number(matrix.probabilities[i][j]);
      const alpha = max ? (0.08 + 0.85 * (value / max)).toFixed(3) : "0.1";
      body += `<td style="--a:${alpha}">${(value * 100).toFixed(0)}</td>`;
    }
    body += "</tr>";
  }
  return `
    <p class="kicker">Scoreline probabilities (%)</p>
    <p class="muted">Rows are ${esc(prediction.home)} goals or points, columns are ${esc(prediction.away)}.</p>
    <div class="matrix-wrap"><table class="matrix">${head}${body}</table></div>
    <button class="btn secondary" type="button" id="matrix-toggle" style="margin-top:8px">${state.fullMatrix ? "Show fewer rows" : "Show full matrix"}</button>`;
}

function renderPrediction(prediction) {
  const outcomes = prediction.outcomes || [];
  const bars = outcomes.map((outcome, index) => `
    <div class="bar-row">
      <span class="bar-label">${esc(outcome.label)}</span>
      <span class="bar-track"><span class="bar-fill o${index}" style="width:${Math.max(2, outcome.probability * 100)}%"></span></span>
      <span class="bar-pct">${pct(outcome.probability)}</span>
    </div>`).join("");
  const expected = prediction.expected ? `
    <div class="split">
      <div class="stat"><span>${esc(prediction.home)}</span><b>${esc(prediction.expected.home)}</b><span>${esc(prediction.expected.label)}</span></div>
      <div class="stat"><span>${esc(prediction.away)}</span><b>${esc(prediction.expected.away)}</b><span>${esc(prediction.expected.label)}</span></div>
    </div>` : "";
  const scores = (prediction.most_likely_scores || []).length ? `
    <p class="kicker">Most likely exact scores</p>
    <div class="scores">${prediction.most_likely_scores.slice(0, 6).map((score) => `
      <div class="score-pill"><strong>${esc(score.label)}</strong><span>${pct(score.probability)}</span></div>`).join("")}</div>` : "";
  const markets = (prediction.markets || []).map((market) => `
    <div>
      <p class="kicker">${esc(market.label)}</p>
      ${market.selections.map((sel) => `<div class="market"><span>${esc(sel.label)}</span><strong>${pct(sel.probability)}</strong></div>`).join("")}
    </div>`).join("");
  const factors = (prediction.analysis?.key_factors || []).map((factor) => `<li>${esc(factor)}</li>`).join("");
  const warnings = (prediction.warnings || []).filter(Boolean).map((warning) => `<p class="warn">${esc(warning)}</p>`).join("");
  const level = prediction.confidence?.level || "low";
  return `
    <article class="card detail">
      <button class="btn secondary back" type="button" id="back">Back to fixtures</button>
      <div class="names">
        <div>
          <p class="kicker">${esc(prediction.competition_name || prediction.sport_name)}</p>
          <h2>${esc(prediction.home)}</h2>
          <div class="meta">vs ${esc(prediction.away)}${prediction.start_time ? ` · ${esc(whenLabel(prediction))}` : ""}</div>
        </div>
        <span class="badge ${esc(level)}">${esc(level)} confidence</span>
      </div>
      ${bars}
      ${expected}
      ${scores}
      <div class="markets">${markets}</div>
      ${matrixHtml(prediction)}
      <p class="prose">${esc(prediction.analysis?.summary || "")}</p>
      <p class="kicker">Form</p>
      <p class="prose">${esc(prediction.analysis?.form || "")}</p>
      <p class="kicker">Head to head</p>
      <p class="prose">${esc(prediction.analysis?.head_to_head || "")}</p>
      <p class="kicker">Key factors</p>
      <ul class="factors">${factors}</ul>
      <p class="muted">${esc(prediction.analysis?.confidence_note || "")}</p>
      ${warnings}
      ${window.RDKPro ? window.RDKPro.extraPlaceholder(prediction) : ""}
      <p class="muted">${esc(prediction.disclaimer || "Probabilities, not guarantees.")}</p>
      <p class="muted">Model: ${esc(prediction.model)}${prediction.data_through ? ` · data through ${esc(prediction.data_through)}` : ""}</p>
    </article>`;
}

function renderAbout() {
  const rows = state.sports.map((sport) => `
    <div class="market"><span>${esc(sport.name)}</span><span>${sport.available ? "Ready" : "Unavailable"}</span></div>
    <p class="muted">${esc(sport.description || "")}${sport.data_through ? ` Data through ${esc(sport.data_through)}.` : ""}</p>`).join("");
  return `
    <section class="card">
      <p class="kicker">About</p>
      <h2 style="margin-top:0">RDK BETS</h2>
      <p class="prose">Probabilities, not guarantees. This app estimates how often a result would happen if the match were played over and over. It does not take bets and it does not handle money.</p>
      <p class="prose">Exact scores are the noisiest part of any forecast. A most likely score of 11% means that score still fails about nine times in ten.</p>
      <p class="warn">18+. Please gamble responsibly. If gambling is causing harm, visit <a href="https://www.begambleaware.org/" rel="noopener noreferrer">begambleaware.org</a> or call 0808 8020 133.</p>
      <p class="kicker">Install on iPhone</p>
      <p class="prose">Open this site in Safari over HTTPS, tap Share, then Add to Home Screen. The icon is RDK on navy.</p>
      <p class="kicker">Coverage</p>
      ${rows || "<p class='muted'>Sports are still loading.</p>"}
      <button class="btn secondary" type="button" id="refresh">Refresh data</button>
      <p id="refresh-note" class="muted"></p>
    </section>`;
}

function pageDisclaimer() {
  return `<p class="page-disclaimer">Probabilities, not guarantees. RDK BETS does not take bets or handle money. 18+. Please gamble responsibly: <a href="https://www.begambleaware.org/" rel="noopener noreferrer">begambleaware.org</a> · 0808 8020 133.</p>`;
}

function render() {
  renderInner();
  if (window.RDKPro) window.RDKPro.hydrate(main);
}

function renderInner() {
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("is-on", button.dataset.tab === state.tab);
  });
  renderSports();
  if (isProTab()) {
    main.classList.remove("with-detail");
    main.innerHTML = `${window.RDKPro.render(state.tab)}${pageDisclaimer()}`;
    return;
  }
  if (state.tab === "about") {
    main.classList.remove("with-detail");
    main.innerHTML = `${renderAbout()}${pageDisclaimer()}`;
    return;
  }
  if (state.tab === "predict") {
    main.classList.remove("with-detail");
    const form = renderPredictForm(state.error || "");
    const body = state.prediction && !state.detailOnly ? `${form}${renderPrediction(state.prediction)}` : form;
    main.innerHTML = `${state.prediction && state.detailOnly ? renderPrediction(state.prediction) : body}${pageDisclaimer()}`;
    return;
  }
  const list = `<div class="list">${renderFixtures()}</div>`;
  if (state.prediction && window.innerWidth >= 960) {
    main.classList.add("with-detail");
    document.body.classList.add("desktop-split");
    main.innerHTML = `${list}<div class="detail-col">${renderPrediction(state.prediction)}${pageDisclaimer()}</div>`;
  } else if (state.detailOnly && state.prediction) {
    main.classList.remove("with-detail");
    main.innerHTML = `${renderPrediction(state.prediction)}${pageDisclaimer()}`;
  } else {
    main.classList.remove("with-detail");
    main.innerHTML = `${list}${pageDisclaimer()}`;
  }
}

// Filter-reset guard for refreshes / live updates: applySports() defaults
// state.competition when it is null, but null also means the user chose
// "All competitions", so a refresh would silently re-apply "E0". Record the
// select's real value before a refresh render and restore it after.
let preservedCompetition;
function preserveCompetition() {
  const select = compEl.querySelector("#comp");
  preservedCompetition = select ? select.value : undefined;
}
function restoreCompetition() {
  if (preservedCompetition === undefined) return;
  const value = preservedCompetition;
  preservedCompetition = undefined;
  const select = compEl.querySelector("#comp");
  if (!select) return;
  if (!value) {
    // The user had "All competitions": keep the filter open, do not re-apply a default.
    state.competition = null;
    select.value = "";
    return;
  }
  if ([...select.options].some((opt) => opt.value === value)) {
    state.competition = value;
    select.value = value;
  }
}

function applySports() {
  if (!state.sports.some((sport) => sport.id === state.sport) && state.sports[0]) {
    state.sport = state.sports[0].id;
  }
  const current = state.sports.find((sport) => sport.id === state.sport);
  // Only pick a default competition on first load (nothing preserved), never
  // over a choice the user already made during a refresh / live update.
  if (preservedCompetition === undefined && current?.competitions?.length && !state.competition) {
    state.competition = current.id === "football" ? "E0" : current.competitions[0].id;
  }
}

async function loadSports(silent = false) {
  preserveCompetition();
  const saved = LSC.get("/api/sports");
  if (saved && !state.sports.length) { state.sports = saved; applySports(); silent = true; }
  if (!silent) { state.loading = true; render(); }
  inflight += 1; setUpdating(false);
  try {
    state.sports = await api("/api/sports");
    applySports();
    state.error = null;
  } catch (error) {
    if (!state.sports.length) state.error = error.message;
  } finally {
    inflight -= 1; setUpdating(false);
    state.loading = false;
    render();
    restoreCompetition();
    if (!state.error && state.tab === "fixtures") loadFixtures(silent);
  }
}

function fixturesPath() {
  const params = new URLSearchParams({ days: "16" });
  if (state.competition) params.set("competition", state.competition);
  return `/api/sports/${state.sport}/fixtures?${params}`;
}

async function loadFixtures(silent = false) {
  const sport = state.sports.find((item) => item.id === state.sport);
  if (sport && sport.available === false) {
    state.loading = false;
    state.fixtures = [];
    state.error = sport.error || `${sport.name} is unavailable right now.`;
    render();
    return;
  }
  const path = fixturesPath();
  const saved = LSC.get(path);
  state.error = null;
  if (saved) { state.fixtures = saved; silent = true; }
  if (!silent) { state.loading = true; }
  render();
  inflight += 1; setUpdating(false);
  try {
    const rows = await api(path);
    if (path === fixturesPath()) state.fixtures = rows;
  } catch (error) {
    if (!state.fixtures.length || !silent) { state.error = error.message; state.fixtures = []; }
  } finally {
    inflight -= 1; setUpdating(false);
    state.loading = false;
    if (state.tab === "fixtures" && !(state.detailOnly && state.prediction)) render();
  }
}

// The fixture whose prediction is currently being loaded. A late
// /api/predict response must not resurrect a detail the user already
// closed with Back, or left by switching sport/tab or opening another
// fixture: without this guard the detail popped back open ~400ms after
// Back was pressed (found by the DOM harness, Dec 2026).
let openFixtureId = null;

async function openFixture(id) {
  openFixtureId = id;
  state.detailOnly = window.innerWidth < 960;
  const path = `/api/predict/${state.sport}/${encodeURIComponent(id)}`;
  const saved = LSC.get(path);
  if (saved) { state.prediction = saved; state.loading = false; render(); } else { state.loading = true; render(); }
  try {
    const prediction = await api(`/api/predict/${state.sport}/${encodeURIComponent(id)}`);
    if (openFixtureId !== id) return; // superseded: Back, sport/tab switch, or another fixture
    state.prediction = prediction;
    state.error = null;
    state.fullMatrix = false;
  } catch (error) {
    if (openFixtureId !== id) return; // superseded: must not clear a newer prediction
    state.error = error.message;
    state.prediction = null;
    state.detailOnly = false;
  } finally {
    if (openFixtureId !== id) return;
    state.loading = false;
    render();
  }
}

async function submitPredict(form) {
  openFixtureId = null;
  const data = new FormData(form);
  state.predictHome = data.get("home") || "";
  state.predictAway = data.get("away") || "";
  const params = new URLSearchParams({
    sport: state.sport,
    home: data.get("home"),
    away: data.get("away"),
  });
  if (state.competition) params.set("competition", state.competition);
  if (data.get("surface")) params.set("surface", data.get("surface"));
  if (data.get("best")) params.set("best_of", data.get("best"));
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  button.textContent = "Calculating…";
  try {
    state.prediction = await api(`/api/predict?${params}`);
    state.error = null;
    state.detailOnly = false;
    render();
  } catch (error) {
    state.prediction = null;
    main.innerHTML = renderPredictForm(error.message, error.candidates || []);
    const home = document.querySelector("#home");
    const away = document.querySelector("#away");
    if (home) home.value = data.get("home");
    if (away) away.value = data.get("away");
  }
}

document.body.addEventListener("click", (event) => {
  // Native disclosure toggle only. Clicks inside a <details>/<summary>
  // must not re-open a fixture, switch sport, or reset the competition.
  // This guard MUST run first: the detail's .pro-extra carries
  // data-sport and data-fixture attributes (pro.js hydrate needs them to
  // match extras), so before this fix a disclosure click fell into the
  // sport branch below, cleared the prediction, reset the competition to
  // Premier League ("E0") and re-rendered the list — the live Dec 2026
  // failure, even though a details guard existed further down the handler.
  if (event.target.closest("details, summary")) return;
  // Inside the open detail, only Back and the matrix toggle act here.
  // Nothing inside the detail may fall through to the sport/tab/fixture
  // branches below.
  if (event.target.closest(".detail, .pro-extra")) {
    if (event.target.closest("#back")) {
      // Invalidate any in-flight fixture fetch: its late response must
      // not resurrect this detail (see openFixture staleness guard).
      openFixtureId = null;
      state.detailOnly = false;
      state.prediction = null;
      render();
      return;
    }
    if (event.target.id === "matrix-toggle") {
      state.fullMatrix = !state.fullMatrix;
      render();
      return;
    }
    return;
  }
  const sport = event.target.closest("[data-sport]");
  if (sport) {
    openFixtureId = null;
    state.sport = sport.dataset.sport;
    const current = state.sports.find((item) => item.id === state.sport);
    state.competition = state.sport === "football" ? "E0" : (current?.competitions?.[0]?.id || null);
    state.prediction = null;
    state.detailOnly = false;
    state.tab = state.tab === "about" ? "fixtures" : state.tab;
    render();
    if (state.tab === "fixtures") loadFixtures();
    return;
  }
  const tab = event.target.closest("[data-tab]");
  if (tab) {
    openFixtureId = null;
    state.tab = tab.dataset.tab;
    state.detailOnly = false;
    if (state.tab !== "fixtures") state.prediction = state.tab === "predict" ? state.prediction : null;
    render();
    if (state.tab === "fixtures" && !state.fixtures.length) loadFixtures();
    return;
  }
  const fixture = event.target.closest("[data-fixture]");
  if (fixture) {
    openFixture(fixture.dataset.fixture);
    return;
  }
  if (event.target.id === "retry") loadFixtures();
  if (event.target.dataset.go === "predict") {
    state.tab = "predict";
    render();
  }
  const fill = event.target.closest("[data-fill]");
  if (fill) {
    const input = document.querySelector("#home");
    if (input && !input.value) input.value = fill.dataset.fill;
    else {
      const away = document.querySelector("#away");
      if (away) away.value = fill.dataset.fill;
    }
  }
  if (event.target.id === "refresh") {
    fetch(`${BASE}/api/refresh`, { method: "POST" }).then(() => {
      const note = document.querySelector("#refresh-note");
      if (note) note.textContent = "Refresh started. It can take a minute. Reload when you want the new numbers.";
    });
  }
});

document.body.addEventListener("change", (event) => {
  if (event.target.id === "comp") {
    state.competition = event.target.value || null;
    state.prediction = null;
    if (state.tab === "fixtures") loadFixtures();
  }
});

document.body.addEventListener("submit", (event) => {
  if (event.target.id === "predict-form") {
    event.preventDefault();
    submitPredict(event.target);
  }
});

let suggestTimer = null;
document.body.addEventListener("input", (event) => {
  if (event.target.id !== "home" && event.target.id !== "away") return;
  // Remember the typed names so switching sport tab does not clear them.
  if (event.target.id === "home") state.predictHome = event.target.value;
  else state.predictAway = event.target.value;
  const field = event.target;
  clearTimeout(suggestTimer);
  suggestTimer = setTimeout(async () => {
    const boxId = field.id === "home" ? "home-suggest" : null;
    if (!boxId || field.value.trim().length < 2) return;
    const params = new URLSearchParams({ sport: state.sport, q: field.value.trim(), limit: "6" });
    if (state.competition) params.set("competition", state.competition);
    try {
      const rows = await api(`/api/suggest?${params}`);
      const host = document.querySelector("#home-suggest");
      if (!host) return;
      host.innerHTML = `<div class="suggest">${rows.map((row) => `<button type="button" data-fill="${esc(row.name)}">${esc(row.name)}${row.competition_name ? ` · ${esc(row.competition_name)}` : ""}</button>`).join("")}</div>`;
    } catch { /* suggestions are optional */ }
  }, 220);
});

// Auto-refresh without reloading the page: live scores every 45s, fixtures every 5 minutes,
// and everything once the server finishes loading fresh data after a restart.
window.addEventListener("rdk:fresh", () => loadSports(true));
setInterval(() => { if (document.visibilityState === "visible") loadLive(); }, 45000);
setInterval(() => {
  if (document.visibilityState === "visible" && state.tab === "fixtures" && !state.detailOnly && !state.loading) loadFixtures(true);
}, 5 * 60 * 1000);
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { loadLive(); if (state.tab === "fixtures") loadFixtures(true); } });
loadLive();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register(`${BASE}/sw.js`).catch(() => {});
}

window.RDKApp = {
  render,
  about: renderAbout,
  currentPrediction: () => state.prediction,
  currentSport: () => state.sport,
  openFixture(sport, id) {
    state.sport = sport;
    state.competition = null;
    state.tab = "fixtures";
    openFixture(id);
  },
};

if (location.hash === "#god" || new URLSearchParams(location.search).get("tab")) {
  const wanted = (new URLSearchParams(location.search).get("tab") || location.hash.slice(1));
  if (["god", "tools", "ai", "predict", "fixtures"].includes(wanted)) state.tab = wanted;
}

loadSports();
