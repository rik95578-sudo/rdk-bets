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
};

if (new URLSearchParams(location.search).has("standalone")) {
  document.body.classList.add("standalone-preview");
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

async function api(path) {
  const response = await fetch(`${BASE}${path}`);
  const text = await response.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = { message: text }; }
  if (response.status === 401 || response.status === 429) {
    window.location.replace("/");
    throw new Error("Private");
  }
  if (!response.ok) {
    const detail = body?.detail;
    const message = typeof detail === "string" ? detail : detail?.message || body?.message || `Request failed (${response.status})`;
    const error = new Error(message);
    error.candidates = detail?.candidates || [];
    error.status = response.status;
    throw error;
  }
  return body;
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
  return state.fixtures.map((fixture) => `
    <article class="card fixture">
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
    </article>`).join("");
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
        <div class="field"><label for="home">${homeLabel}</label><input id="home" name="home" autocomplete="off" required placeholder="${person ? "Jannik Sinner" : "Arsenal"}"></div>
        <div id="home-suggest"></div>
        <div class="field"><label for="away">${awayLabel}</label><input id="away" name="away" autocomplete="off" required placeholder="${person ? "Carlos Alcaraz" : "Liverpool"}"></div>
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
      ${state.detailOnly ? `<button class="btn secondary back" type="button" id="back">Back to fixtures</button>` : ""}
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

async function loadSports() {
  state.loading = true;
  render();
  try {
    state.sports = await api("/api/sports");
    if (!state.sports.some((sport) => sport.id === state.sport) && state.sports[0]) {
      state.sport = state.sports[0].id;
    }
    const current = state.sports.find((sport) => sport.id === state.sport);
    if (current?.competitions?.length && !state.competition) {
      state.competition = current.id === "football" ? "E0" : current.competitions[0].id;
    }
    state.error = null;
  } catch (error) {
    state.error = error.message;
  } finally {
    state.loading = false;
    render();
    if (!state.error && state.tab === "fixtures") loadFixtures();
  }
}

async function loadFixtures() {
  state.loading = true;
  state.error = null;
  render();
  const sport = state.sports.find((item) => item.id === state.sport);
  if (sport && sport.available === false) {
    state.loading = false;
    state.fixtures = [];
    state.error = sport.error || `${sport.name} is unavailable right now.`;
    render();
    return;
  }
  const params = new URLSearchParams({ days: "16" });
  if (state.competition) params.set("competition", state.competition);
  try {
    state.fixtures = await api(`/api/sports/${state.sport}/fixtures?${params}`);
  } catch (error) {
    state.error = error.message;
    state.fixtures = [];
  } finally {
    state.loading = false;
    render();
  }
}

async function openFixture(id) {
  state.loading = true;
  state.detailOnly = window.innerWidth < 960;
  render();
  try {
    state.prediction = await api(`/api/predict/${state.sport}/${encodeURIComponent(id)}`);
    state.error = null;
    state.fullMatrix = false;
  } catch (error) {
    state.error = error.message;
    state.prediction = null;
    state.detailOnly = false;
  } finally {
    state.loading = false;
    render();
  }
}

async function submitPredict(form) {
  const data = new FormData(form);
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
  const sport = event.target.closest("[data-sport]");
  if (sport) {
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
  if (event.target.id === "back") {
    state.detailOnly = false;
    state.prediction = window.innerWidth >= 960 ? state.prediction : null;
    render();
    return;
  }
  if (event.target.id === "retry") loadFixtures();
  if (event.target.dataset.go === "predict") {
    state.tab = "predict";
    render();
  }
  if (event.target.id === "matrix-toggle") {
    state.fullMatrix = !state.fullMatrix;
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

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register(`${BASE}/sw.js`).catch(() => {});
}

window.RDKApp = {
  render,
  about: renderAbout,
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
