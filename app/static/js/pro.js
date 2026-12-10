/* RDK BETS pro tools: God Mode, value, odds moves, tracker, bankroll, acca, Kelly,
   match centre + simulator, Ask RDK AI (text, dictation and hands-free Call), push alerts.
   Everything here is an estimate. High-confidence picks, not guarantees. */
(function () {
  const BASE = (document.querySelector('meta[name="app-base"]')?.content || "").replace(/\/$/, "");
  const LS = {
    get(key, fallback) { try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch { return fallback; } },
    set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage full or private mode */ } },
  };
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (p, d = 0) => (p == null || Number.isNaN(Number(p)) ? "–" : `${(Number(p) * 100).toFixed(d)}%`);
  const num = (v, d = 2) => (v == null || Number.isNaN(Number(v)) ? "–" : Number(v).toFixed(d));
  const money = (v) => `${v < 0 ? "−" : ""}£${Math.abs(v).toFixed(2)}`;

  const S = {
    threshold: LS.get("rdk_gm_threshold", 70),
    market: "all",
    god: null, godLoading: false, godError: null,
    ai: null,
    tool: LS.get("rdk_tool", "value"),
    minEdge: LS.get("rdk_min_edge", 3),
    value: null, moves: null, tracker: null, scan: null, sharp: null, pm: null, sd: {}, sdTab: "nba", scanTab: "corners",
    chat: LS.get("rdk_chat", []),
    chatBusy: false,
    call: false,
    extras: {},
    alerts: [],
    godLimit: 80,
    pushNote: null,
  };
  const settings = () => Object.assign({ bankroll: 100, fraction: 0.25, cap: 5 }, LS.get("rdk_bank_settings", {}));
  const bets = () => LS.get("rdk_bets", []);
  const legs = () => LS.get("rdk_acca", []);

  async function api(path, opts, attempt = 0) {
    const r = await fetch(`${BASE}${path}`, opts);
    if (r.status === 401 || r.status === 429) { location.replace("/"); throw new Error("Private"); }
    const t = await r.text();
    let b = null; try { b = t ? JSON.parse(t) : null; } catch { b = { detail: t }; }
    if (r.status === 503 && attempt < 400 && (!opts || !opts.method || opts.method === "GET")) {
      if (window.RDKUpdating) window.RDKUpdating(true);
      await new Promise((ok) => setTimeout(ok, 6000));
      return api(path, opts, attempt + 1);
    }
    if (!r.ok) throw new Error((b && (typeof b.detail === "string" ? b.detail : b.detail?.message)) || `Request failed (${r.status})`);
    if (r.headers.get("X-RDK-Stale") === "1" && window.RDKUpdating) window.RDKUpdating(true);
    if ((!opts || !opts.method) && window.RDKCache) window.RDKCache.set(path, b);
    return b;
  }
  function rerender() { if (window.RDKApp) window.RDKApp.render(); }
  // Visible inline feedback. Native dialogs (alert/prompt/confirm) are
  // dismissed or blocked silently in some browsers/webviews, so every
  // action in this file reports through this instead.
  let toastTimer = null;
  function toast(msg, action) {
    document.querySelectorAll(".toast").forEach((t) => t.remove());
    const el = document.createElement("div");
    el.className = "toast";
    el.setAttribute("role", "status");
    el.style.cssText = "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:9999;background:#111827;color:#fff;padding:10px 16px;border-radius:10px;font-size:15px;box-shadow:0 4px 16px rgba(0,0,0,.4);max-width:90vw;text-align:center;";
    el.textContent = msg;
    if (action) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = action.label;
      btn.style.cssText = "margin-left:10px;font-weight:700;color:#3dff8f;background:none;border:none;cursor:pointer;text-decoration:underline;";
      btn.addEventListener("click", () => { action.onClick(); el.remove(); });
      el.appendChild(btn);
    }
    document.body.appendChild(el);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.remove(), 4000);
  }
  function when(iso) {
    if (!iso) return "";
    const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 16).replace("T", " ");
    return new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/London", weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(d) + " UK";
  }

  // ---------------------------------------------------------------- Kelly
  function kellyFrac(p, odds) {
    if (!p || !odds || odds <= 1) return 0;
    const b = odds - 1;
    return Math.max(0, (b * p - (1 - p)) / b);
  }
  function stakeFor(p, odds) {
    const s = settings();
    const f = Math.min(kellyFrac(p, odds) * s.fraction, s.cap / 100);
    return { frac: f, stake: f * s.bankroll };
  }
  const fractionLabel = (f) => ({ 1: "full", 0.5: "half", 0.25: "quarter" }[f] || `${f}x`);

  // ---------------------------------------------------------------- shared bits
  const honesty = `<p class="gm-honest"><b>High-confidence picks, not guarantees.</b> In testing, roughly 1 in 4 or 5 picks at 70%+ still lost. Never stake money you can't afford to lose. 18+ · <a href="https://www.begambleaware.org/" rel="noopener noreferrer">begambleaware.org</a></p>`;

  function pickCard(p, { showAdd = true } = {}) {
    const price = p.best_odds || p.book_odds;
    const k = price ? stakeFor(p.probability, price) : null;
    const edgeCls = p.edge == null ? "" : p.edge >= 0 ? "pos" : "neg";
    const id = `${p.fixture_id}|${p.key}`;
    const inAcca = legs().some((l) => l.id === id);
    return `<article class="card pick">
      <div class="pick-top">
        <div class="pick-prob"><b>${pct(p.probability)}</b><span>${esc(p.market)}</span></div>
        <div class="pick-main">
          <p class="pick-sel">${esc(p.selection)}</p>
          <p class="muted pick-match">${esc(p.home)} v ${esc(p.away)}</p>
          <p class="kicker">${esc(p.sport_name)} · ${esc(p.competition || "")} · ${esc(when(p.start_time))}</p>
        </div>
      </div>
      <div class="pick-grid">
        <div><span>Fair odds</span><b>${num(p.fair_odds)}</b></div>
        <div><span>Bookmaker</span><b>${num(p.book_odds)}</b></div>
        <div><span>Best price</span><b>${num(p.best_odds)}</b></div>
        <div><span>Edge</span><b class="${edgeCls}">${p.edge == null ? "no price" : pct(p.edge, 1)}</b></div>
      </div>
      ${p.interval ? `<p class="muted pick-foot">Backtest hit rate for picks like this: 95% range ${pct(p.interval[0])}–${pct(p.interval[1])}</p>` : ""}
      <p class="muted pick-foot">${k ? `Kelly (${fractionLabel(settings().fraction)}, cap ${settings().cap}%): <b>${k.stake > 0 ? money(k.stake) : "no bet, no edge"}</b> · ` : ""}${esc(p.source || "")}</p>
      ${showAdd ? `<div class="pick-actions">
        <button type="button" class="btn secondary small" data-acca='${esc(JSON.stringify({ id, sel: p.selection, match: `${p.home} v ${p.away}`, p: p.probability, odds: price || null, fixture_id: p.fixture_id, key: p.key, sport: p.sport }))}'>${inAcca ? "In acca ✓" : "+ Acca"}</button>
        <button type="button" class="btn secondary small" data-logbet='${esc(JSON.stringify({ id, desc: `${p.selection} · ${p.home} v ${p.away}`, odds: price || null, p: p.probability, fixture_id: p.fixture_id, key: p.key }))}'>Log bet</button>
        <button type="button" class="btn secondary small" data-open-sim='${esc(JSON.stringify({ sport: p.sport, fixture_id: p.fixture_id }))}'>Simulate</button>
      </div>` : ""}
    </article>`;
  }

  // ---------------------------------------------------------------- GOD MODE
  async function loadGod(silent = false) {
    const gPath = `/api/godmode?threshold=${S.threshold / 100}&days=7`;
    if (!S.god && window.RDKCache) { const saved = window.RDKCache.get(gPath); if (saved) { S.god = saved; silent = true; } }
    if (!silent || !S.god) { S.godLoading = !S.god; }
    S.godError = null; rerender();
    try {
      const [g, ai] = await Promise.all([
        api(`/api/godmode?threshold=${S.threshold / 100}&days=7`),
        S.ai ? Promise.resolve(S.ai) : api("/api/ai/summary").catch(() => null),
      ]);
      S.god = g; S.ai = ai;
    } catch (e) { if (!S.god) S.godError = e.message; }
    S.godLoading = false; rerender();
    if (window.RDKUpdating && (S.god?.building || S.god?.stale)) window.RDKUpdating(true);
    else if (window.RDKUpdating) window.RDKUpdating(false);
    if (S.god?.building || S.god?.stale) { clearTimeout(S.godTimer); S.godTimer = setTimeout(() => { if (window.RDKApp && document.querySelector(".gm-hero")) loadGod(true); }, 15000); }
  }
  function aiStats() {
    const ai = S.ai;
    if (!ai || !ai.sports) return "";
    const f = ai.sports.football?.report || {};
    const row = (label, hit, n) => (hit == null ? "" : `<div class="stat-row"><span>${esc(label)}</span><b>${pct(hit)}</b><small>${n} picks</small></div>`);
    const gen = (id, label) => { const r = ai.sports[id]?.report?.rdk_ai; return r ? row(label, r.hit_rate_70, r.picks_70) : ""; };
    return `<section class="card gm-stats">
      <p class="kicker">RDK AI · backtest at 70%+</p>
      <p class="gm-trained">Trained on <b>${Number(ai.total_matches || 0).toLocaleString("en-GB")}</b> matches since ${esc(ai.since || "2010")}</p>
      <p class="muted">Out-of-sample: trained on older seasons, tested on the latest season it never saw. Hit rate = share of 70%+ picks that won.</p>
      ${row("Football · match result", f.result?.hit_rate_70, f.result?.picks_70)}
      ${row("Football · double chance", f.double_chance_70?.hit_rate, f.double_chance_70?.picks)}
      ${row("Football · over 1.5 goals", f.over15?.either_side_70?.hit_rate ?? f.over15?.over_70?.hit_rate, f.over15?.either_side_70?.picks ?? f.over15?.over_70?.picks)}
      ${gen("basketball", "NBA · winner")}${gen("american_football", "NFL · winner")}${gen("ice_hockey", "NHL · winner")}${gen("baseball", "MLB · winner")}${gen("tennis", "Tennis · winner (backtest only)")}
      ${f.result_70_betting ? `<p class="muted">Profit check, football 70%+ results: ROI ${pct(f.result_70_betting.roi_avg_odds, 1)} at average odds, ${pct(f.result_70_betting.roi_best_odds, 1)} at best odds over ${f.result_70_betting.bets} bets. Favourites are short prices, so a high hit rate does not mean profit.</p>` : ""}
    </section>`;
  }
  function renderGod() {
    if (!S.god && !S.godLoading && !S.godError) setTimeout(loadGod, 0);
    const present = new Set((S.god?.picks || []).map((p) => p.market));
    const markets = ["all", "Match winner", "Double chance", "Goals 1.5", "Goals 2.5", "Goals 3.5", "Both teams to score", "Asian handicap", "Corners", "Cards", "First half goals", "Second half goals", "Winner"].filter((m) => m === "all" || m === S.market || present.has(m));
    const chipName = { "Both teams to score": "BTTS", "First half goals": "1st half", "Second half goals": "2nd half" };
    const picks = (S.god?.picks || []).filter((p) => S.market === "all" || p.market === S.market);
    const body = S.godLoading ? `<div class="skel"></div><div class="skel"></div>`
      : S.godError ? `<section class="card error-box"><p class="warn">${esc(S.godError)}</p><button class="btn" type="button" data-gm-reload>Try again</button></section>`
      : (!picks.length && S.god?.building) ? `<section class="card empty"><h3>Crunching this week's fixtures…</h3><p class="muted">The first run after a restart takes a minute or two on the free server. This refreshes by itself.</p></section>`
      : picks.length ? picks.slice(0, S.godLimit).map((p) => pickCard(p)).join("")
      : `<section class="card empty"><h3>No picks at ${S.threshold}%+ right now</h3><p class="muted">Lower the slider or check back after the next data refresh.</p></section>`;
    return `<section class="gm-hero">
        <h1 class="gm-title">GOD MODE</h1>
        <p class="gm-sub">Every sport, next 7 days, sorted by confidence</p>
        ${honesty}
        <label class="gm-slider"><span>Minimum confidence <b id="gm-th">${S.threshold}%</b></span>
          <input type="range" min="60" max="90" step="1" value="${S.threshold}" id="gm-threshold"></label>
        <div class="sports gm-markets">${markets.map((m) => `<button type="button" class="chip" data-gm-market="${esc(m)}" aria-pressed="${S.market === m}">${m === "all" ? "All markets" : esc(chipName[m] || m)}</button>`).join("")}</div>
        <p class="muted">${S.god ? `${S.god.count} picks at ${S.threshold}%+ · showing ${Math.min(picks.length, S.godLimit)} of ${picks.length}` : ""}</p>
        ${S.ai ? `<p class="gm-trained">RDK AI · trained on <b>${Number(S.ai.total_matches || 0).toLocaleString("en-GB")}</b> matches since ${esc(S.ai.since || "2010")}</p>` : ""}
        ${pushCard()}
      </section>
      <div class="list">${body}</div>
      ${picks.length > S.godLimit ? `<div class="pick-actions"><button type="button" class="btn secondary" id="gm-more">Load more (80)</button></div>` : ""}
      ${aiStats()}`;
  }

  // ---------------------------------------------------------------- push + alerts
  function pushCard() {
    const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
    const standalone = window.matchMedia?.("(display-mode: standalone)").matches || navigator.standalone;
    const unseen = unseenAlerts();
    const list = S.alerts.slice(0, 2).map((a) => `<li>${esc(a.body)}</li>`).join("");
    let status;
    if (S.pushNote) status = S.pushNote;
    else if (!supported) status = standalone ? "Push isn't available on this device. New alerts show here as a badge instead." : "On iPhone, push works only from the Home Screen app (iOS 16.4+). Alerts also show here as a badge.";
    else if (Notification.permission === "granted") status = "Alerts are on for 75%+ picks and 10%+ edges.";
    else if (Notification.permission === "denied") status = "Notifications are blocked in Settings. Alerts still show here as a badge.";
    else status = "Get a notification for new 75%+ picks or 10%+ edges.";
    return `<div class="card alerts-card">
      <div class="alerts-head"><b>Alerts${unseen ? ` <span class="dot">${unseen}</span>` : ""}</b>
      ${supported && Notification.permission === "default" ? `<button type="button" class="btn small" id="push-on">Turn on alerts</button>` : ""}</div>
      <p class="muted">${status}</p>${list ? `<ul class="alerts-list">${list}</ul>` : ""}</div>`;
  }
  function unseenAlerts() {
    const seen = LS.get("rdk_alerts_seen", "");
    return S.alerts.filter((a) => (a.at || "") > seen).length;
  }
  function markAlertsSeen() {
    if (S.alerts[0]?.at) LS.set("rdk_alerts_seen", S.alerts[0].at);
    updateBadge();
  }
  function updateBadge() {
    const tab = document.querySelector('[data-tab="god"]');
    if (!tab) return;
    const n = unseenAlerts();
    let b = tab.querySelector(".tab-badge");
    if (!n) { b?.remove(); return; }
    if (!b) { b = document.createElement("span"); b.className = "tab-badge"; tab.appendChild(b); }
    b.textContent = n > 9 ? "9+" : String(n);
  }
  async function loadAlerts() {
    try { const r = await api("/api/alerts"); S.alerts = r.alerts || []; updateBadge(); } catch { /* optional */ }
  }
  function b64ToBytes(s) {
    const pad = "=".repeat((4 - (s.length % 4)) % 4);
    const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
  }
  async function subscribePush(ask) {
    try {
      if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return false;
      if (ask && Notification.permission === "default") {
        const res = await Notification.requestPermission();
        if (res !== "granted") return false;
      }
      if (Notification.permission !== "granted") return false;
      const key = await api("/api/push/key").catch(() => null);
      if (!key?.enabled || !key.key) return false;
      const reg = await navigator.serviceWorker.ready;
      let sub = await reg.pushManager.getSubscription();
      if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key.key) });
      // The server keeps subscriptions on a temporary disk, so send it on every open.
      await api("/api/push/subscribe", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(sub.toJSON()) });
      return true;
    } catch { return false; }
  }

  // ---------------------------------------------------------------- Tools
  const TOOLS = [["value", "Value"], ["scan", "Scanners"], ["markets", "Sharp & markets"], ["sportsdata", "Sport stats"], ["health", "Model health"], ["moves", "Odds moves"], ["tracker", "Tracker"], ["bank", "Bankroll"], ["acca", "Acca"], ["kelly", "Kelly"], ["about", "About"]];
  function renderTools() {
    const chips = `<div class="sports tool-chips">${TOOLS.map(([id, label]) => `<button type="button" class="chip" data-tool="${id}" aria-pressed="${S.tool === id}">${label}</button>`).join("")}</div>`;
    let body = "";
    if (S.tool === "value") body = renderValue();
    else if (S.tool === "moves") body = renderMoves();
    else if (S.tool === "scan") body = renderScan();
    else if (S.tool === "markets") body = renderMarkets();
    else if (S.tool === "sportsdata") body = renderSportData();
    else if (S.tool === "health") body = renderHealth();
    else if (S.tool === "tracker") body = renderTracker();
    else if (S.tool === "bank") body = renderBank();
    else if (S.tool === "acca") body = renderAcca();
    else if (S.tool === "kelly") body = renderKelly();
    else if (S.tool === "about") body = window.RDKApp ? window.RDKApp.about() : "";
    return chips + body;
  }
  function loadOnce(name, path) {
    if (S[name] !== null) return;
    S[name] = { loading: true };
    api(path).then((r) => { S[name] = r; }).catch((e) => { S[name] = { error: e.message }; }).finally(rerender);
  }
  function renderValue() {
    loadOnce("value", `/api/value?min_edge=${S.minEdge / 100}`);
    const v = S.value || {};
    const rows = (v.bets || []);
    return `<section class="card"><p class="kicker">Value bet finder</p>
      <h2 class="tool-h">Model probability vs best price</h2>
      <p class="muted">Edge = probability × best odds − 1. A positive edge is the model disagreeing with the market, and the market is usually right. In testing, betting every 5%+ edge at best odds returned about −5%, so treat these as leads, not money.</p>
      <label class="gm-slider"><span>Minimum edge <b id="edge-th">${S.minEdge}%</b></span><input type="range" min="0" max="20" step="1" value="${S.minEdge}" id="min-edge"></label>
    </section>
    ${v.loading ? `<div class="skel"></div>` : v.error ? `<p class="warn">${esc(v.error)}</p>` : (!rows.length && v.building) ? `<section class="card empty"><p class="muted">Crunching this week's prices… open this again in a minute.</p></section>` : rows.length ? rows.map((p) => pickCard(p)).join("") : `<section class="card empty"><p class="muted">No bets at ${S.minEdge}%+ edge right now.</p></section>`}
    ${v.note ? `<p class="muted">${esc(v.note)}</p>` : ""}`;
  }
  // ---------------------------------------------------------------- Scanners
  const SCANS = [["corners", "Corners"], ["cards", "Cards"], ["first_half", "1st half"], ["second_half", "2nd half"], ["asian_handicap", "Asian handicap"], ["over_under", "Over/Under"]];
  const SCAN_BT = { corners: ["corners_o95", "corners_o105"], cards: ["cards_o35", "cards_o45"], first_half: ["fh_o05", "fh_o15"], second_half: ["sh_o15"] };
  function renderScan() {
    loadOnce("scan", "/api/scanners?threshold=0.7");
    const v = S.scan || {};
    const chips = `<div class="sports tool-chips">${SCANS.map(([id, l]) => `<button type="button" class="chip" data-scan="${id}" aria-pressed="${S.scanTab === id}">${l}</button>`).join("")}</div>`;
    const rows = (v.scanners || {})[S.scanTab] || [];
    const bt = (SCAN_BT[S.scanTab] || []).map((k) => { const b = (v.backtest || {})[k]; if (!b) return ""; return `<div class="stat-row"><span>${esc(k.replace("_o", " over ").replace("5", ".5").replace("corners", "Corners").replace("cards", "Cards").replace("fh", "1st half").replace("sh", "2nd half"))}</span><b>${b.hit_rate_70 == null ? "–" : pct(b.hit_rate_70)}</b><small>${b.picks_70 || 0} picks${b.interval_70 ? ` · 95% ${pct(b.interval_70[0])}–${pct(b.interval_70[1])}` : ""}</small></div>`; }).join("");
    return `<section class="card"><p class="kicker">Market scanners · 70%+</p><h2 class="tool-h">Every fixture, one market at a time</h2>
      <p class="muted">Corners, cards and half-time models are RDK AI models kept only because they beat a league-average baseline on unseen seasons. Asian handicap and O/U come from the score grid.</p>${chips}
      ${bt ? `<div class="gm-stats">${bt}<p class="muted">Backtest hit rate of 70%+ picks on the hold-out season.</p></div>` : ""}</section>
      ${v.loading ? `<div class="skel"></div>` : v.error ? `<p class="warn">${esc(v.error)}</p>` : rows.length ? rows.map((p) => pickCard(p)).join("") : `<section class="card empty"><p class="muted">Nothing at 70%+ in this market right now.</p></section>`}`;
  }
  // ---------------------------------------------------------------- Sharp & prediction markets
  function renderMarkets() {
    loadOnce("sharp", "/api/markets/sharp");
    loadOnce("pm", "/api/markets/prediction");
    const sh = S.sharp || {}; const pm = S.pm || {};
    const arb = (sh.arbitrage || []).slice(0, 15).map((a) => `<div class="market"><span>${esc(a.match)} · ${esc(a.market)}<br><small class="muted">${(a.legs || []).map((l) => `${esc(l.selection)} @${num(l.odds)} ${esc(l.book)}`).join(" · ")}</small></span><b class="pos">+${pct(a.profit, 2)}</b></div>`).join("");
    const mid = (sh.middles || []).slice(0, 15).map((m) => `<div class="market"><span>${esc(m.match)}<br><small class="muted">Over ${esc(m.over?.point)} @${num(m.over?.price)} ${esc(m.over?.book || "")} · Under ${esc(m.under?.point)} @${num(m.under?.price)} ${esc(m.under?.book || "")}</small></span><b>${esc(m.window)} goal window · risk ${pct(m.worst_case_loss, 1)}</b></div>`).join("");
    const lines = sh.lines || {};
    const steam = (lines.steam || []).slice(0, 12).map((r) => `<div class="market"><span>${esc(r.selection)} · ${esc(r.market)} · ${r.books} books</span><b class="pos">${pct(r.avg_move, 1)}</b></div>`).join("");
    const rev = (lines.reverse || []).slice(0, 12).map((r) => `<div class="market"><span>${esc(r.selection)} · ${esc(r.market)}</span><b>Pin ${pct(r.pinnacle_move, 1)} / soft ${pct(r.soft_move, 1)}</b></div>`).join("");
    const sharp = (sh.sharp_vs_soft || []).slice(0, 15).map((c) => `<div class="market"><span>${esc(c.selection)} · ${esc(c.home)} v ${esc(c.away)}</span><b>Pin ${pct(c.sharp_prob)} · us ${pct(c.probability)}${c.best_odds ? ` · best ${num(c.best_odds)}${c.best_book ? ` (${esc(c.best_book)})` : ""}` : ""}</b></div>`).join("");
    const pmRows = (pm.rows || []).slice(0, 25).map((r) => `<div class="market"><span>${esc(r.selection)} · ${esc(r.match)} · ${esc(r.market)}</span><b class="${r.diff >= 0 ? "pos" : "neg"}">us ${pct(r.ours)} / ${pct(r.market_prob)}</b></div>`).join("");
    const st = sh.odds_api || {};
    return `<section class="card"><p class="kicker">Sharp vs soft · Pinnacle</p>
      ${sh.loading ? `<div class="skel"></div>` : sharp || `<p class="muted">No Pinnacle prices matched yet. The Odds API refreshes a few leagues a day within the free 500 credits.</p>`}
      <p class="muted">Odds API credits left this month: <b>${st.remaining ?? "–"}</b>${st.error ? ` · ${esc(st.error)}` : ""}</p></section>
      <section class="card"><p class="kicker">Arbitrage (sure bets)</p>${arb || `<p class="muted">No arbitrage right now. These close within minutes and books limit accounts that take them.</p>`}</section>
      <section class="card"><p class="kicker">Middles (totals)</p>${mid || `<p class="muted">No middles under 6% cost right now.</p>`}</section>
      <section class="card"><p class="kicker">Steam moves · last 48h</p>${steam || `<p class="muted">${esc(lines.note || "No steam yet.")}</p>`}
      <p class="kicker">Sharp vs soft divergence (reverse-line proxy)</p>${rev || `<p class="muted">None yet.</p>`}</section>
      <section class="card"><p class="kicker">Prediction markets · Polymarket & Kalshi</p>
      ${pm.loading ? `<div class="skel"></div>` : pmRows || `<p class="muted">No matching games right now.</p>`}
      <p class="muted">${esc(pm.note || "")} Polymarket games: ${pm.polymarket_events ?? "–"} · Kalshi: ${esc(String(pm.kalshi ?? "–"))}</p></section>`;
  }
  // ---------------------------------------------------------------- Sport stats
  const SD = [["nba", "NBA four factors"], ["nhl", "NHL Corsi/Fenwick"], ["mlb", "MLB starters & parks"], ["f1", "Formula 1"]];
  function renderSportData() {
    const tab = S.sdTab;
    if (!S.sd[tab]) { S.sd[tab] = { loading: true }; api(`/api/sportsdata/${tab}`).then((r) => { S.sd[tab] = r; }).catch((e) => { S.sd[tab] = { error: e.message }; }).finally(rerender); }
    const d = S.sd[tab] || {};
    const chips = `<div class="sports tool-chips">${SD.map(([id, l]) => `<button type="button" class="chip" data-sd="${id}" aria-pressed="${tab === id}">${l}</button>`).join("")}</div>`;
    const table = (head, rows) => `<div class="tbl-wrap"><table class="tbl"><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
    const f3 = (x, n = 3) => (x == null ? "–" : Number(x).toFixed(n));
    let body = "";
    if (d.loading) body = `<div class="skel"></div>`;
    else if (d.error) body = `<p class="warn">${esc(d.error)}</p>`;
    else if (tab === "nba") body = table(["Team", "Net", "Off", "Def", "Pace", "eFG%", "TOV%", "ORB", "FTr"], (d.teams || []).map((t) => `<tr><td>${esc(t.team)}</td><td>${f3(t.net_rtg, 1)}</td><td>${f3(t.off_rtg, 1)}</td><td>${f3(t.def_rtg, 1)}</td><td>${f3(t.pace, 1)}</td><td>${f3(t.efg)}</td><td>${f3(t.tov_pct)}</td><td>${f3(t.orb_pg, 1)}</td><td>${f3(t.ft_rate)}</td></tr>`));
    else if (tab === "nhl") body = table(["Team", "GP", "Corsi%", "Fenwick%", "CF% close", "PDO", "GF%"], (d.teams || []).map((t) => `<tr><td>${esc(t.team)}</td><td>${t.gp ?? "–"}</td><td>${pct(t.corsi_pct, 1)}</td><td>${pct(t.fenwick_pct, 1)}</td><td>${pct(t.corsi_close_pct, 1)}</td><td>${f3(t.pdo)}</td><td>${pct(t.goals_for_pct, 1)}</td></tr>`));
    else if (tab === "mlb") body = ((d.games || []).length ? table(["Game", "Away SP (FIP)", "Home SP (FIP)"], d.games.map((g) => `<tr><td>${esc(g.away)} @ ${esc(g.home)}</td><td>${esc(g.away_pitcher || "TBD")} (${f3(g.away_fip, 2)})</td><td>${esc(g.home_pitcher || "TBD")} (${f3(g.home_fip, 2)})</td></tr>`)) : "")
      + ((d.park_factors || []).length ? `<p class="kicker">Park factors · runs at home vs away, last 3 seasons</p>` + table(["Team", "Park factor", "Home games"], d.park_factors.map((r) => `<tr><td>${esc(r.team)}</td><td>${f3(r.park_factor)}</td><td>${r.home_games}</td></tr>`)) : "");
    else if (tab === "f1") body = `${d.next_race ? `<p><b>Next:</b> ${esc(d.next_race.name)} · ${esc(d.next_race.date)} · ${esc(d.next_race.circuit)}</p>` : `<p class="muted">Season finished: no next race scheduled.</p>`}${d.last_winner ? `<p class="muted">Last winner: ${esc(d.last_winner)}</p>` : ""}`
      + table(["#", "Driver", "Team", "Pts", "Wins", "Win chance*"], (d.drivers || []).slice(0, 20).map((r) => `<tr><td>${r.pos}</td><td>${esc(r.driver)}</td><td>${esc(r.team || "")}</td><td>${r.points}</td><td>${r.wins}</td><td>${pct(r.win_chance, 1)}</td></tr>`));
    return `<section class="card"><p class="kicker">Sport stats · free official feeds</p>${chips}${body}
      <p class="muted">${esc(d.note || "")}${d.source ? ` Source: ${esc(d.source)}.` : ""} Display only: not yet inputs to RDK AI.</p></section>`;
  }
  // ---------------------------------------------------------------- Model health
  function renderHealth() {
    if (!S.ai) { api("/api/ai/summary").then((r) => { S.ai = r; rerender(); }).catch(() => {}); return `<div class="skel"></div>`; }
    const f = (S.ai.sports?.football?.report) || {};
    const fs = f.feature_selection || {};
    const groups = Object.entries(fs.groups || {}).map(([g, v]) => `<div class="stat-row"><span>${esc(g)}</span><b class="${v.kept ? "pos" : "neg"}">${v.kept ? "kept" : "dropped"}</b><small>Δ log loss ${v.mean_delta > 0 ? "+" : ""}${Number(v.mean_delta).toFixed(5)}</small></div>`).join("");
    const b = f.result_before_context || {}; const a = f.result || {};
    const dd = f.drawdown_result_70_avg_odds || {}; const dv = f.drawdown_value_5pct || {};
    const decay = (f.edge_decay_result_70 || []).map((m) => `<div class="gcol"><i style="height:${Math.min(60, Math.abs(m.roi) * 400)}px;background:${m.roi >= 0 ? "#34c759" : "#e5484d"}"></i><span>${esc(m.month.slice(2))}</span></div>`).join("");
    const clv = Object.entries(f.clv_by_league || {}).sort((x, y) => y[1].mean_clv - x[1].mean_clv).map(([lg, v]) => `<div class="stat-row"><span>${esc(lg)}</span><b class="${v.mean_clv >= 0 ? "pos" : "neg"}">${pct(v.mean_clv, 2)}</b><small>${v.n} bets</small></div>`).join("");
    const extra = Object.entries(f.extra_markets || {}).map(([k, v]) => `<div class="stat-row"><span>${esc(k)}</span><b>${Number(v.model?.log_loss).toFixed(4)}</b><small>baseline ${Number(v.baseline?.log_loss).toFixed(4)} · ${v.kept ? "kept" : "dropped"}</small></div>`).join("");
    return `<section class="card gm-stats"><p class="kicker">Factors test · rolling-origin validation</p>
      <p class="muted">Each factor group was added to the model and kept only if it lowered log loss on average over three validation seasons (2022/23–2024/25) with at most one worse season. Hold-out season never used for the choice.</p>${groups}
      <p class="muted">Hold-out season: log loss ${Number(b.log_loss).toFixed(4)} → <b>${Number(a.log_loss).toFixed(4)}</b>, accuracy ${pct(b.accuracy, 1)} → <b>${pct(a.accuracy, 1)}</b>, 70%+ hit rate ${pct(b.hit_rate_70, 1)} (${b.picks_70}) → <b>${pct(a.hit_rate_70, 1)}</b> (${a.picks_70}).</p></section>
      <section class="card gm-stats"><p class="kicker">Corners, cards & halves models vs baseline (log loss, lower is better)</p>${extra}</section>
      <section class="card gm-stats"><p class="kicker">Drawdown & stress test (1-unit stakes)</p>
      <div class="stat-row"><span>70%+ results, avg odds</span><b>${dd.max_drawdown_units ?? "–"}u</b><small>worst run ${dd.longest_losing_run ?? "–"} · p95 shuffled ${dd.stress_drawdown_p95_units ?? "–"}u · ROI ${pct(dd.roi, 1)}</small></div>
      <div class="stat-row"><span>Every 5%+ edge, best odds</span><b>${dv.max_drawdown_units ?? "–"}u</b><small>worst run ${dv.longest_losing_run ?? "–"} · p95 shuffled ${dv.stress_drawdown_p95_units ?? "–"}u · ROI ${pct(dv.roi, 1)}</small></div>
      <p class="muted">Stress test reshuffles the bet order 2,000 times to show how deep a losing spell can get by chance alone.</p></section>
      <section class="card gm-stats"><p class="kicker">Edge decay · monthly ROI of 70%+ picks</p><div class="gchart">${decay}</div><p class="muted">Green = profit month, red = loss. No steady upward trend: the edge over the market is small and noisy.</p></section>
      <section class="card gm-stats"><p class="kicker">Closing-line value by league</p>${clv}<p class="muted">Positive CLV = we got a better price than the closing line, the best long-run sign of skill.</p></section>`;
  }
  function renderMoves() {
    loadOnce("moves", "/api/odds/moves");
    const m = S.moves || {};
    if (m.loading) return `<div class="skel"></div>`;
    if (m.error) return `<p class="warn">${esc(m.error)}</p>`;
    const rows = (m.moves || []).map((x) => `<div class="card move">
      <div class="move-top"><span class="tag ${esc(x.type)}">${esc(x.type)}</span><b>${esc(x.selection)}</b></div>
      <p class="muted">${esc(x.match)} · ${esc(when(x.start))}</p>
      <p>${num(x.from)} → <b>${num(x.to)}</b> (${x.change > 0 ? "+" : ""}${pct(x.change, 1)}) since ${esc(when(x.since))}</p></div>`).join("");
    return `<section class="card"><p class="kicker">Odds movement</p><h2 class="tool-h">Drops and steam</h2>
      <p class="muted">A snapshot of every price is taken every 30 minutes. Steam = price shortened 8%+; drop = shortened 3%+; drift = lengthened 3%+.</p>
      <p class="warn">History so far: ${num(m.history_hours, 1)} hours across ${m.fixtures_tracked || 0} fixtures. ${esc(m.note || "")}</p></section>
      ${rows || `<section class="card empty"><p class="muted">No moves of 3%+ yet. This fills in as snapshots build up.</p></section>`}`;
  }
  function hitRow(label, o) { return `<div class="stat-row"><span>${esc(label)}</span><b>${o.hit_rate == null ? "–" : pct(o.hit_rate)}</b><small>${o.won}/${o.n}</small></div>`; }
  function renderTracker() {
    loadOnce("tracker", "/api/tracker");
    const t = S.tracker || {};
    if (t.loading) return `<div class="skel"></div>`;
    if (t.error) return `<p class="warn">${esc(t.error)}</p>`;
    const live = t.live || { overall: { n: 0, won: 0 } };
    const bt = t.backtest || {};
    const fb = bt.football || {};
    const btRows = [];
    if (fb.result_70) btRows.push(hitRow("Football result", { hit_rate: fb.result_70.hit_rate_70, won: Math.round(fb.result_70.hit_rate_70 * fb.result_70.picks_70), n: fb.result_70.picks_70 }));
    for (const [k, label] of [["double_chance_70", "Football double chance"], ["over15_70", "Football over/under 1.5"], ["over25_70", "Football over/under 2.5"], ["btts_70", "Football BTTS"]]) {
      if (fb[k]) btRows.push(hitRow(label, { hit_rate: fb[k].hit_rate, won: fb[k].hits, n: fb[k].picks }));
    }
    for (const [id, label] of [["basketball", "NBA"], ["american_football", "NFL"], ["ice_hockey", "NHL"], ["baseball", "MLB"], ["tennis", "Tennis"]]) {
      const r = bt[id]?.rdk_ai; if (r) btRows.push(hitRow(`${label} winner`, { hit_rate: r.hit_rate_70, won: Math.round(r.hit_rate_70 * r.picks_70), n: r.picks_70 }));
    }
    const recent = (t.recent || []).slice(0, 25).map((p) => `<div class="market"><span>${esc(p.selection)}<br><small class="muted">${esc(p.home)} v ${esc(p.away)} · ${pct(p.probability)}${p.clv != null ? ` · CLV ${pct(p.clv, 1)}` : ""}</small></span><b class="${p.result === "won" ? "pos" : p.result === "lost" ? "neg" : ""}">${esc(p.result || "pending")}</b></div>`).join("");
    return `<section class="card"><p class="kicker">Accuracy tracker</p><h2 class="tool-h">Live God Mode picks</h2>
      <p class="muted">Every 70%+ pick is logged when first shown and settled automatically from results. CLV compares the price when logged to the closing price (positive = you beat the close).</p>
      ${hitRow("Overall", live.overall)}
      ${Object.entries(live.per_market || {}).map(([k, o]) => hitRow(k, o)).join("")}
      ${Object.entries(live.per_sport || {}).map(([k, o]) => hitRow(k, o)).join("")}
      <p class="muted">Pending: ${live.pending || 0}${live.mean_clv != null ? ` · Mean CLV ${pct(live.mean_clv, 2)}` : ""}</p>
      ${live.overall.n < 30 ? `<p class="warn">Too few settled picks to judge yet. ${esc(t.note || "")}</p>` : ""}
    </section>
    <section class="card"><p class="kicker">RDK AI backtest · 70%+ picks · latest season, unseen</p>${btRows.join("")}
      ${fb.betting ? `<p class="muted">Closing-line check (football 70%+ results): mean CLV ${pct(fb.betting.mean_clv, 2)} over ${fb.betting.clv_n} bets; ROI ${pct(fb.betting.roi_avg_odds, 1)} at average odds.</p>` : ""}</section>
    <section class="card"><p class="kicker">Recent picks</p>${recent || `<p class="muted">Nothing logged yet.</p>`}</section>`;
  }

  // Bankroll
  function bankStats(list) {
    const settled = list.filter((b) => b.result && b.result !== "pending");
    let profit = 0, staked = 0, won = 0, lost = 0, cur = 0, bestW = 0, bestL = 0;
    const curve = [settings().bankroll];
    for (const b of settled) {
      const p = b.result === "won" ? b.stake * (b.odds - 1) : b.result === "lost" ? -b.stake : 0;
      profit += p; if (b.result !== "void") staked += b.stake;
      if (b.result === "won") { won += 1; cur = cur > 0 ? cur + 1 : 1; } else if (b.result === "lost") { lost += 1; cur = cur < 0 ? cur - 1 : -1; }
      bestW = Math.max(bestW, cur); bestL = Math.min(bestL, cur);
      curve.push(curve[curve.length - 1] + p);
    }
    return { profit, staked, roi: staked ? profit / staked : null, strike: won + lost ? won / (won + lost) : null, cur, bestW, bestL: -bestL, curve, n: settled.length };
  }
  function equitySvg(curve) {
    if (curve.length < 2) return `<p class="muted">The equity chart appears after your first settled bet.</p>`;
    const w = 340, h = 120, min = Math.min(...curve), max = Math.max(...curve), span = max - min || 1;
    const pts = curve.map((v, i) => `${(i / (curve.length - 1)) * w},${h - ((v - min) / span) * (h - 10) - 5}`).join(" ");
    const up = curve[curve.length - 1] >= curve[0];
    return `<svg class="equity" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Bankroll over time"><polyline points="${pts}" fill="none" stroke="${up ? "#3dff8f" : "#ff6b7a"}" stroke-width="2.5"/></svg>
      <p class="muted">From ${money(curve[0])} to ${money(curve[curve.length - 1])} (low ${money(min)}, high ${money(max)})</p>`;
  }
  async function autoSettle() {
    const list = bets();
    if (!list.some((b) => b.result === "pending" && b.pick_id)) return;
    try {
      const t = await api("/api/tracker");
      const res = {};
      for (const p of t.recent || []) if (p.result) res[`${p.fixture_id}|${p.key}`] = p.result;
      let changed = false;
      for (const b of list) if (b.result === "pending" && b.pick_id && res[b.pick_id]) { b.result = res[b.pick_id]; b.auto = true; changed = true; }
      if (changed) { LS.set("rdk_bets", list); rerender(); }
    } catch { /* manual settle still works */ }
  }
  function renderBank() {
    const s = settings();
    const list = bets();
    const st = bankStats(list);
    const rows = list.slice().reverse().map((b) => `<div class="bet-row">
      <div><b>${esc(b.desc)}</b><br><small class="muted">${money(b.stake)} @ ${num(b.odds)} · ${esc(b.date || "")}${b.auto ? " · auto-settled" : ""}</small></div>
      <div class="bet-res">${b.result === "pending"
        ? `<button class="btn small" data-settle="${b.id}" data-res="won">Won</button><button class="btn secondary small" data-settle="${b.id}" data-res="lost">Lost</button><button class="btn secondary small" data-settle="${b.id}" data-res="void">Void</button>`
        : `<b class="${b.result === "won" ? "pos" : b.result === "lost" ? "neg" : ""}">${esc(b.result)}</b> <button class="link" data-delbet="${b.id}" aria-label="Delete bet">✕</button>`}</div></div>`).join("");
    return `<section class="card"><p class="kicker">Bankroll and staking</p>
      <div class="form-grid">
        <div class="field"><label for="bk-bankroll">Bankroll (£)</label><input id="bk-bankroll" type="number" min="0" step="1" value="${s.bankroll}" inputmode="decimal"></div>
        <div class="field"><label for="bk-fraction">Kelly</label><select id="bk-fraction" class="select"><option value="1" ${s.fraction === 1 ? "selected" : ""}>Full</option><option value="0.5" ${s.fraction === 0.5 ? "selected" : ""}>Half</option><option value="0.25" ${s.fraction === 0.25 ? "selected" : ""}>Quarter (safer)</option></select></div>
        <div class="field"><label for="bk-cap">Max per bet (%)</label><input id="bk-cap" type="number" min="0.5" max="25" step="0.5" value="${s.cap}" inputmode="decimal"></div>
      </div>
      <p class="muted">Stored only on this phone. Stakes on every pick use these settings.</p></section>
    <section class="card"><p class="kicker">Results</p>
      <div class="pick-grid">
        <div><span>Profit</span><b class="${st.profit >= 0 ? "pos" : "neg"}">${money(st.profit)}</b></div>
        <div><span>ROI</span><b>${st.roi == null ? "–" : pct(st.roi, 1)}</b></div>
        <div><span>Strike rate</span><b>${st.strike == null ? "–" : pct(st.strike)}</b></div>
        <div><span>Streak</span><b>${st.cur > 0 ? `W${st.cur}` : st.cur < 0 ? `L${-st.cur}` : "–"}</b></div>
      </div>
      <p class="muted">Settled ${st.n} · staked ${money(st.staked)} · longest winning run ${st.bestW} · longest losing run ${st.bestL}</p>
      ${equitySvg(st.curve)}</section>
    <section class="card"><p class="kicker">Add a bet</p>
      <form id="bet-form" class="form-grid">
        <div class="field wide"><label for="bf-desc">Bet</label><input id="bf-desc" required placeholder="Arsenal to win"></div>
        <div class="field"><label for="bf-stake">Stake (£)</label><input id="bf-stake" type="number" min="0.01" step="0.01" required inputmode="decimal"></div>
        <div class="field"><label for="bf-odds">Odds (decimal)</label><input id="bf-odds" type="number" min="1.01" step="0.01" required inputmode="decimal"></div>
        <button class="btn full wide" type="submit">Add bet</button>
      </form></section>
    <section class="card"><p class="kicker">Your bets</p>${rows || `<p class="muted">No bets logged. Use "Log bet" on any pick, or add one above.</p>`}
      <div class="pick-actions"><button class="btn secondary small" type="button" id="bk-export">Export JSON</button>
      <label class="btn secondary small file-btn">Import JSON<input type="file" id="bk-import" accept="application/json,.json" hidden></label></div></section>`;
  }

  // Acca
  function renderAcca() {
    const L = legs();
    const p = L.reduce((a, l) => a * l.p, 1);
    const priced = L.every((l) => l.odds);
    const odds = priced ? L.reduce((a, l) => a * l.odds, 1) : null;
    const ev = odds ? p * odds - 1 : null;
    const k = odds ? stakeFor(p, odds) : null;
    const rows = L.map((l) => `<div class="market"><span>${esc(l.sel)}<br><small class="muted">${esc(l.match)}</small></span><span><b>${pct(l.p)}</b> · ${num(l.odds)} <button class="link" data-rmleg="${esc(l.id)}" aria-label="Remove leg">✕</button></span></div>`).join("");
    return `<section class="card"><p class="kicker">Acca builder</p><h2 class="tool-h">${L.length} leg${L.length === 1 ? "" : "s"}</h2>
      ${rows || `<p class="muted">Add legs with "+ Acca" on any God Mode or value pick.</p>`}
      ${L.length ? `<div class="pick-grid">
        <div><span>True chance</span><b>${pct(p, 1)}</b></div>
        <div><span>Combined odds</span><b>${odds ? num(odds) : "need prices"}</b></div>
        <div><span>Fair odds</span><b>${num(1 / p)}</b></div>
        <div><span>EV per £1</span><b class="${ev == null ? "" : ev >= 0 ? "pos" : "neg"}">${ev == null ? "–" : money(ev)}</b></div>
      </div>
      ${k ? `<p class="muted">Kelly stake: ${k.stake > 0 ? money(k.stake) : "no bet (negative EV)"}</p>` : ""}
      <p class="warn">Risk compounds: ${L.length} legs at ${pct(L.reduce((a, l) => a + l.p, 0) / L.length)} each average only win together ${pct(p)} of the time. One loser sinks the lot. This also assumes the legs are independent.</p>
      <button class="btn secondary small" type="button" id="acca-clear">Clear acca</button>` : ""}</section>`;
  }
  function renderKelly() {
    return `<section class="card"><p class="kicker">Kelly calculator</p>
      <form id="kelly-form" class="form-grid">
        <div class="field"><label for="kc-p">Your probability (%)</label><input id="kc-p" type="number" min="1" max="99" step="0.1" value="60" inputmode="decimal"></div>
        <div class="field"><label for="kc-o">Decimal odds</label><input id="kc-o" type="number" min="1.01" step="0.01" value="2.00" inputmode="decimal"></div>
        <div class="field"><label for="kc-b">Bankroll (£)</label><input id="kc-b" type="number" min="0" step="1" value="${settings().bankroll}" inputmode="decimal"></div>
        <div class="field"><label for="kc-c">Max per bet (%)</label><input id="kc-c" type="number" min="0.5" max="100" step="0.5" value="${settings().cap}" inputmode="decimal"></div>
      </form>
      <div id="kelly-out"></div>
      <p class="muted">Kelly assumes your probability is right. It rarely is exactly, which is why quarter Kelly is the default.</p></section>`;
  }
  function kellyOut() {
    const out = document.querySelector("#kelly-out"); if (!out) return;
    const p = Number(document.querySelector("#kc-p").value) / 100, o = Number(document.querySelector("#kc-o").value);
    const b = Number(document.querySelector("#kc-b").value), cap = Number(document.querySelector("#kc-c").value) / 100;
    const f = kellyFrac(p, o);
    const row = (label, m) => { const x = Math.min(f * m, cap); return `<div class="stat-row"><span>${label}</span><b>${money(x * b)}</b><small>${pct(x, 1)}</small></div>`; };
    out.innerHTML = f > 0 ? `<p class="muted">Edge ${pct(p * o - 1, 1)}</p>${row("Full Kelly", 1)}${row("Half Kelly", 0.5)}${row("Quarter Kelly", 0.25)}` : `<p class="warn">No edge at these odds: don't bet. You'd need odds above ${num(1 / p)}.</p>`;
  }

  // ---------------------------------------------------------------- Match centre + simulator
  function extraKey(d) { return `${d.sport}|${d.fixture || ""}|${d.home}|${d.away}`; }
  function hydrate(root) {
    root.querySelectorAll(".pro-extra").forEach((el) => {
      const d = el.dataset; const key = extraKey(d);
      const cached = S.extras[key];
      if (cached && cached.html) { el.innerHTML = cached.html; return; }
      if (cached) return;
      S.extras[key] = { loading: true };
      el.innerHTML = `<p class="muted">Loading form, head-to-head and 10,000 simulations…</p>`;
      const simQ = new URLSearchParams({ sport: d.sport }); if (d.fixture) simQ.set("fixture_id", d.fixture); else { simQ.set("home", d.home); simQ.set("away", d.away); }
      Promise.all([
        api(`/api/match/${encodeURIComponent(d.sport)}/centre?${new URLSearchParams({ home: d.home, away: d.away })}`).catch(() => null),
        api(`/api/simulate?${simQ}`).catch(() => null),
        d.sport === "football" && d.fixture ? api(`/api/match/football/factors?${new URLSearchParams({ fixture_id: d.fixture })}`).catch(() => null) : Promise.resolve(null),
      ]).then(([c, sim, fac]) => {
        S.extras[key] = { html: factorsHtml(fac) + centreHtml(c) + simHtml(sim) };
        document.querySelectorAll(".pro-extra").forEach((x) => { if (extraKey(x.dataset) === key) x.innerHTML = S.extras[key].html; });
      });
    });
  }
  function factorsHtml(f) {
    if (!f || !f.available || !(f.groups || []).length) return "";
    const v = (x, u) => (x == null ? "–" : `${typeof x === "number" ? x.toLocaleString("en-GB") : esc(x)}${u && u !== "" ? ` ${esc(u)}` : ""}`);
    const wx = f.weather ? `<p class="muted">Forecast at the ground: ${f.weather.rain_mm != null ? `${num(f.weather.rain_mm, 1)} mm rain · ` : ""}${f.weather.wind_kmh != null ? `wind ${num(f.weather.wind_kmh, 0)} km/h · ` : ""}${f.weather.temp_max != null ? `${num(f.weather.temp_min, 0)}–${num(f.weather.temp_max, 0)}°C` : ""}</p>` : "";
    const groups = f.groups.map((g) => `<details class="factor-group"${g.used ? " open" : ""}><summary><span>${esc(g.name)}</span><small class="${g.used ? "used" : "ctx"}">${g.used ? "used by RDK AI" : "context only"}</small></summary>
      ${g.rows.map((r) => r.match_level
        ? `<div class="market"><span>${esc(r.label)}</span><b>${v(r.away, r.unit)}</b></div>`
        : `<div class="factor-row"><span>${esc(r.label)}</span><b>${v(r.home, r.unit)}</b><b>${v(r.away, r.unit)}</b></div>`).join("")}</details>`).join("");
    return `<div class="factors"><p class="kicker">Factors</p>
      <div class="factor-row head"><span></span><b>${esc(f.home)}</b><b>${esc(f.away)}</b></div>
      ${f.referee ? `<p class="muted">Referee: ${esc(f.referee)}</p>` : ""}${wx}${groups}
      <p class="muted">${esc(f.note || "")}</p></div>`;
  }
  function formStrip(team) {
    if (!team?.last10?.length) return "";
    return `<div class="form-strip">${team.last10.map((g) => `<span class="fm ${esc(g.result)}" title="${esc(g.date)} ${esc(g.venue)} ${esc(g.opponent)} ${esc(g.score)}">${esc(g.result)}</span>`).join("")}</div>`;
  }
  function centreHtml(c) {
    if (!c || (!c.home && !c.h2h)) return "";
    const split = (x) => (x && x.games ? `${pct(x.win_rate)} won, ${num(x.for, 1)}–${num(x.against, 1)} goals (${x.games})` : "–");
    const side = (t, label) => t ? `<div class="centre-side"><p class="kicker">${esc(label)} · last 10</p><b>${esc(t.team)}</b>${formStrip(t)}
      <p class="muted">${t.avg_for != null ? `Scored ${num(t.avg_for, 1)} · conceded ${num(t.avg_against, 1)} per game` : ""}${t.over25_rate != null ? ` · O2.5 ${pct(t.over25_rate)} · BTTS ${pct(t.btts_rate)}` : ""}</p>
      ${t.home && t.home.games ? `<p class="muted">At home: ${split(t.home)}<br>Away: ${split(t.away)}</p>` : ""}
      ${t.corners_avg != null ? `<p class="muted">Corners ${num(t.corners_avg, 1)} · cards ${num(t.cards_avg, 1)} per game</p>` : ""}</div>` : "";
    const h2h = (c.h2h || []).slice(0, 10).map((g) => `<div class="market"><span>${esc(g.date)} · ${esc(g.home)} v ${esc(g.away)}</span><b>${esc(g.score)}</b></div>`).join("");
    return `<div class="centre"><p class="kicker">Match centre</p><div class="centre-grid">${side(c.home, "Home")}${side(c.away, "Away")}</div>
      <p class="kicker">Head to head</p>${h2h || `<p class="muted">No recent meetings in the data.</p>`}
      ${c.source ? `<p class="muted">Source: ${esc(c.source)}</p>` : ""}</div>`;
  }
  function simHtml(s) {
    if (!s || !s.sims) return "";
    const scores = (s.scores || []).slice(0, 10);
    const max = Math.max(...scores.map((x) => x.share), 0.01);
    const bars = scores.map((x) => `<div class="sim-bar"><span>${esc(x.score)}</span><i style="width:${(x.share / max) * 100}%"></i><b>${pct(x.share, 1)}</b></div>`).join("");
    const goals = (s.goals || []).slice(0, 8);
    const gmax = Math.max(...goals.map((x) => x.share), 0.01);
    const gcols = goals.map((x) => `<div class="gcol"><i style="height:${(x.share / gmax) * 70}px"></i><span>${esc(x.total)}${x.total === 7 ? "+" : ""}</span></div>`).join("");
    const mk = [["Home win", s.home_win], ["Draw", s.draw], ["Away win", s.away_win], ["Over 1.5", s.over15], ["Over 2.5", s.over25], ["Over 3.5", s.over35], ["BTTS", s.btts]].filter(([, v]) => v != null);
    return `<div class="sim"><p class="kicker">Simulator · ${Number(s.sims).toLocaleString("en-GB")} Monte Carlo runs</p>
      <div class="pick-grid">${mk.map(([l, v]) => `<div><span>${l}</span><b>${pct(v, 1)}</b></div>`).join("")}</div>
      <p class="kicker">Most common scores</p>${bars}
      ${gcols ? `<p class="kicker">Total ${s.unit || "goals"}</p><div class="gchart">${gcols}</div>` : ""}</div>`;
  }

  // ---------------------------------------------------------------- Ask RDK AI + Call
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recog = null;
  function renderAI() {
    const msgs = S.chat.slice(-30).map((m) => `<div class="msg ${m.role}"><p>${esc(m.text).replace(/\n/g, "<br>")}</p>${m.source ? `<small>${m.source === "llm" ? "RDK AI · language model on live data" : "RDK AI · rule-based on live data"}</small>` : ""}</div>`).join("");
    const cp = window.RDKApp?.currentPrediction?.();
    const gameChip = cp && cp.home && cp.away
      ? `<button type="button" class="btn secondary small" data-followup="What is the prediction for ${esc(cp.home)} v ${esc(cp.away)}?">Ask about ${esc(cp.home)} v ${esc(cp.away)}</button>` : "";
    const chips = (S.chatFollowups || []).map((f) => `<button type="button" class="btn secondary small" data-followup="${esc(f)}">${esc(f)}</button>`).join("");
    return `<section class="card ai-card"><p class="kicker">Ask RDK AI</p>
      <p class="muted">Answers come from the live predictions in this app. High-confidence picks, not guarantees. 18+.</p>
      <div class="chat" id="chat">${msgs || `<div class="msg bot"><p>Ask me things like "best picks this week", "any value bets?", "Arsenal v Chelsea" or "how accurate are you?"</p></div>`}${S.chatBusy ? `<div class="msg bot"><p class="typing">Thinking…</p></div>` : ""}</div>
      ${(gameChip || chips) ? `<div class="followups">${gameChip}${chips}</div>` : ""}
      <form id="chat-form" class="chat-form">
        <input id="chat-in" autocomplete="off" placeholder="Ask about a match or picks" enterkeyhint="send" aria-label="Message">
        <button type="button" class="btn secondary mic" id="mic" aria-label="Speak">🎤</button>
        <button type="submit" class="btn">Send</button>
      </form>
      <button type="button" class="btn full ${S.call ? "call-on" : "secondary"}" id="call">${S.call ? "■ End call" : "📞 Call RDK AI (hands-free)"}</button>
      <p class="muted" id="call-note">${S.call ? (SR ? "Listening between replies. Speak after the reply finishes." : "Voice input isn't available here: tap the mic on your keyboard to dictate. I'll read replies aloud.") : ""}</p>
      ${S.chat.length ? `<button type="button" class="link" id="chat-clear">Clear chat</button>` : ""}</section>`;
  }
  function scrollChat() { const c = document.querySelector("#chat"); if (c) c.scrollTop = c.scrollHeight; }
  async function sendChat(text) {
    text = (text || "").trim(); if (!text || S.chatBusy) return;
    S.chat.push({ role: "me", text }); S.chatBusy = true; LS.set("rdk_chat", S.chat.slice(-40)); rerender(); scrollChat();
    let reply;
    // The game the user is looking at, so follow-ups ("why?", "BTTS?") know
    // which game is meant. The server resolves the numbers from the loaded
    // board — the client never sends a prediction of its own.
    const context = {};
    try {
      const cp = window.RDKApp?.currentPrediction?.();
      if (cp && cp.home && cp.away) {
        context.sport = window.RDKApp?.currentSport?.() || "football";
        context.fixture_id = cp.fixture_id || null;
        context.home = cp.home; context.away = cp.away;
      }
    } catch { /* no game open: chat answers without a game context */ }
    // Never wait in silence: 25 seconds and the chat says so honestly,
    // instead of showing "Thinking…" forever.
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 25000);
    try {
      reply = await api("/api/chat", { method: "POST", signal: ctrl.signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, history: S.chat.slice(-8).map((m) => ({ role: m.role === "me" ? "user" : "assistant", content: m.text })), context }) });
    } catch (e) {
      reply = { answer: e.name === "AbortError" ? "Sorry, that took too long — the server is busy. Try again in a moment." : `Sorry, I couldn't reach the server (${e.message}).`, source: "rules", followups: [] };
    } finally { clearTimeout(timer); }
    S.chatFollowups = reply.followups || [];
    S.chat.push({ role: "bot", text: reply.answer, source: reply.source }); S.chatBusy = false; LS.set("rdk_chat", S.chat.slice(-40));
    rerender(); scrollChat();
    if (S.call) speak(reply.answer, () => { if (S.call) listen(true); });
  }
  function speak(text, done) {
    if (!("speechSynthesis" in window)) { done && done(); return; }
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(String(text).replace(/[•*#]/g, "").slice(0, 600));
    u.lang = "en-GB"; u.rate = 1.03;
    const v = speechSynthesis.getVoices().find((x) => /en-GB/i.test(x.lang)); if (v) u.voice = v;
    u.onend = () => done && done(); u.onerror = () => done && done();
    speechSynthesis.speak(u);
  }
  function listen(auto) {
    if (!SR) {
      const input = document.querySelector("#chat-in"); if (input) input.focus();
      const note = document.querySelector("#call-note"); if (note) note.textContent = "Tap the mic on your keyboard to dictate, then Send. Replies are read aloud in Call mode.";
      return;
    }
    try { recog && recog.abort(); } catch { /* ignore */ }
    recog = new SR(); recog.lang = "en-GB"; recog.interimResults = true; recog.continuous = false;
    let finalText = "";
    const micBtn = document.querySelector("#mic"); if (micBtn) micBtn.classList.add("live");
    recog.onresult = (e) => {
      let interim = "";
      for (const r of e.results) { if (r.isFinal) finalText = r[0].transcript; else interim += r[0].transcript; }
      const input = document.querySelector("#chat-in"); if (input) input.value = finalText || interim;
    };
    recog.onerror = (e) => {
      const note = document.querySelector("#call-note");
      if (e.error === "not-allowed" || e.error === "service-not-allowed") { if (note) note.textContent = "Microphone or speech recognition isn't allowed. Use keyboard dictation instead; replies are still read aloud."; S.call && (S.callSR = false); }
    };
    recog.onend = () => {
      document.querySelector("#mic")?.classList.remove("live");
      if (finalText) sendChat(finalText);
      else if (auto && S.call && S.callSR !== false) setTimeout(() => S.call && listen(true), 400);
    };
    try { recog.start(); } catch { /* already started */ }
  }

  // ---------------------------------------------------------------- events
  document.addEventListener("input", (e) => {
    if (e.target.id === "gm-threshold") { const el = document.querySelector("#gm-th"); if (el) el.textContent = `${e.target.value}%`; }
    if (e.target.id === "min-edge") { const el = document.querySelector("#edge-th"); if (el) el.textContent = `${e.target.value}%`; }
    if (e.target.closest && e.target.closest("#kelly-form")) kellyOut();
  });
  document.addEventListener("change", (e) => {
    const id = e.target.id;
    if (id === "gm-threshold") { S.threshold = Number(e.target.value); LS.set("rdk_gm_threshold", S.threshold); loadGod(); }
    if (id === "min-edge") { S.minEdge = Number(e.target.value); LS.set("rdk_min_edge", S.minEdge); S.value = null; rerender(); }
    if (id === "bk-bankroll" || id === "bk-fraction" || id === "bk-cap") {
      const s = settings();
      s.bankroll = Math.max(0, Number(document.querySelector("#bk-bankroll").value) || 0);
      s.fraction = Number(document.querySelector("#bk-fraction").value) || 0.25;
      s.cap = Math.min(25, Math.max(0.5, Number(document.querySelector("#bk-cap").value) || 5));
      LS.set("rdk_bank_settings", s); rerender();
    }
    if (id === "bk-import" && e.target.files?.[0]) {
      e.target.files[0].text().then((t) => {
        const data = JSON.parse(t);
        if (Array.isArray(data.bets)) LS.set("rdk_bets", data.bets);
        if (data.settings) LS.set("rdk_bank_settings", data.settings);
        rerender();
      }).catch(() => toast("That file isn't an RDK BETS export."));
    }
  });
  document.addEventListener("submit", (e) => {
    if (e.target.id === "chat-form") { e.preventDefault(); const i = document.querySelector("#chat-in"); const v = i.value; i.value = ""; sendChat(v); }
    if (e.target.id === "bet-form") {
      e.preventDefault();
      const list = bets();
      list.push({ id: Date.now(), desc: document.querySelector("#bf-desc").value, stake: Number(document.querySelector("#bf-stake").value), odds: Number(document.querySelector("#bf-odds").value), result: "pending", date: new Date().toISOString().slice(0, 10) });
      LS.set("rdk_bets", list); rerender();
    }
    if (e.target.id === "kelly-form") { e.preventDefault(); kellyOut(); }
  });
  document.addEventListener("click", (e) => {
    const t = e.target;
    const m = t.closest("[data-gm-market]"); if (m) { S.market = m.dataset.gmMarket; rerender(); return; }
    if (t.closest("[data-gm-reload]")) { loadGod(); return; }
    if (t.id === "gm-more") { S.godLimit += 80; rerender(); return; }
    const scan = t.closest("[data-scan]"); if (scan) { S.scanTab = scan.dataset.scan; rerender(); return; }
    const sd = t.closest("[data-sd]"); if (sd) { S.sdTab = sd.dataset.sd; rerender(); return; }
    const tool = t.closest("[data-tool]"); if (tool) { S.tool = tool.dataset.tool; LS.set("rdk_tool", S.tool); if (S.tool === "tracker") S.tracker = null; if (S.tool === "moves") S.moves = null; if (S.tool === "markets") { S.sharp = null; S.pm = null; } if (S.tool === "scan") S.scan = null; if (S.tool === "bank") autoSettle(); rerender(); return; }
    const acca = t.closest("[data-acca]");
    if (acca) {
      const leg = JSON.parse(acca.dataset.acca); let L = legs();
      L = L.some((l) => l.id === leg.id) ? L.filter((l) => l.id !== leg.id) : L.filter((l) => l.fixture_id !== leg.fixture_id).concat([leg]);
      LS.set("rdk_acca", L); rerender(); return;
    }
    const rm = t.closest("[data-rmleg]"); if (rm) { LS.set("rdk_acca", legs().filter((l) => l.id !== rm.dataset.rmleg)); rerender(); return; }
    if (t.id === "acca-clear") { LS.set("rdk_acca", []); rerender(); return; }
    const lb = t.closest("[data-logbet]");
    if (lb) {
      const d = JSON.parse(lb.dataset.logbet);
      const k = d.odds ? stakeFor(d.p, d.odds) : { stake: 0 };
      const actions = lb.closest(".pick-actions");
      if (!actions) return;
      actions.innerHTML = `<label class="muted">Stake (£) <input id="lb-stake" type="number" min="0.01" step="0.01" value="${(k.stake > 0 ? k.stake : 1).toFixed(2)}" inputmode="decimal" aria-label="Stake"></label>
        ${d.odds ? `<span class="muted">Odds ${num(d.odds)}</span>` : `<label class="muted">Odds <input id="lb-odds" type="number" min="1.01" step="0.01" value="1.50" inputmode="decimal" aria-label="Odds"></label>`}
        <button type="button" class="btn small" id="lb-confirm">Confirm log</button>
        <button type="button" class="btn secondary small" id="lb-cancel">Cancel</button>`;
      document.querySelector("#lb-stake")?.focus();
      document.querySelector("#lb-cancel")?.addEventListener("click", () => rerender());
      document.querySelector("#lb-confirm")?.addEventListener("click", () => {
        const stake = Number(document.querySelector("#lb-stake")?.value) || 0;
        const odds = d.odds ? Number(d.odds) : (Number(document.querySelector("#lb-odds")?.value) || 1);
        const list = bets();
        list.push({ id: Date.now(), desc: d.desc, stake, odds, result: "pending", pick_id: d.id, date: new Date().toISOString().slice(0, 10) });
        LS.set("rdk_bets", list);
        toast(`Bet logged ✓ — ${d.desc}`);
        rerender();
      });
      return;
    }
    const st = t.closest("[data-settle]"); if (st) { const list = bets(); const b = list.find((x) => String(x.id) === st.dataset.settle); if (b) b.result = st.dataset.res; LS.set("rdk_bets", list); rerender(); return; }
    const del = t.closest("[data-delbet]");
    if (del) {
      const list = bets();
      const idx = list.findIndex((x) => String(x.id) === del.dataset.delbet);
      if (idx >= 0) {
        const removed = list.splice(idx, 1)[0];
        LS.set("rdk_bets", list);
        rerender();
        toast("Bet deleted", { label: "Undo", onClick: () => { const l = bets(); l.push(removed); LS.set("rdk_bets", l); rerender(); toast("Bet restored"); } });
      }
      return;
    }
    if (t.id === "bk-export") {
      const file = `rdk-bets-bankroll-${new Date().toISOString().slice(0, 10)}.json`;
      const blob = new Blob([JSON.stringify({ app: "RDK BETS", exported: new Date().toISOString(), settings: settings(), bets: bets() }, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a"); a.href = url; a.download = file; a.click();
      toast(`Bankroll exported — check your downloads (${file})`);
      const card = t.closest(".card");
      if (card && !card.querySelector("#bk-export-fallback")) {
        const p = document.createElement("p");
        p.className = "muted";
        p.innerHTML = `Download didn't start? <a id="bk-export-fallback" href="${url}" download="${file}">Tap here</a>`;
        card.appendChild(p);
      }
      setTimeout(() => URL.revokeObjectURL(url), 60000); return;
    }
    const sim = t.closest("[data-open-sim]");
    if (sim) { const d = JSON.parse(sim.dataset.openSim); window.RDKApp && window.RDKApp.openFixture(d.sport, d.fixture_id); return; }
    if (t.id === "push-on") {
      const pushFail = "Alerts couldn't be turned on here. On iPhone, open RDK BETS from the Home Screen icon (iOS 16.4+). You'll still see a badge in the app.";
      subscribePush(true).then((ok) => {
        if (ok) {
          S.pushNote = null;
          const btn = document.querySelector("#push-on");
          if (btn) btn.textContent = "Alerts on ✓";
          toast("Alerts on — you'll get 75%+ picks and 10%+ edges");
        } else {
          S.pushNote = pushFail;
          toast(pushFail);
        }
        rerender();
      }).catch(() => { S.pushNote = pushFail; toast(pushFail); rerender(); });
      return;
    }
    if (t.id === "chat-clear") { S.chat = []; S.chatFollowups = []; LS.set("rdk_chat", []); rerender(); return; }
    const fu = t.closest("[data-followup]");
    if (fu) { sendChat(fu.dataset.followup); return; }
    if (t.id === "mic") {
      // Voice input is not available in this browser (no SpeechRecognition,
      // e.g. iOS Safari): say so plainly instead of failing silently.
      if (!SR) { toast("Voice input isn't available in this browser — tap the mic on your keyboard to dictate, then Send."); const input = document.querySelector("#chat-in"); if (input) input.focus(); return; }
      if ("speechSynthesis" in window) speechSynthesis.cancel(); listen(false); return;
    }
    if (t.id === "call") {
      S.call = !S.call; S.callSR = undefined;
      if (S.call) {
        // iOS needs speech to start inside a tap before it will speak later replies.
        if ("speechSynthesis" in window) { const u = new SpeechSynthesisUtterance(SR ? "I'm listening." : "Call mode on. Dictate with your keyboard and I'll read replies aloud."); u.lang = "en-GB"; u.onend = () => { if (S.call) listen(true); }; speechSynthesis.speak(u); } else listen(true);
      } else { try { recog && recog.abort(); } catch { /* ignore */ } if ("speechSynthesis" in window) speechSynthesis.cancel(); }
      rerender(); return;
    }
  });

  window.RDKPro = {
    tabs: ["god", "tools", "ai"],
    render(tab) {
      if (tab === "god") { setTimeout(markAlertsSeen, 1500); return renderGod(); }
      if (tab === "tools") { if (S.tool === "kelly") setTimeout(kellyOut, 0); return renderTools(); }
      if (tab === "ai") { setTimeout(scrollChat, 0); return renderAI(); }
      return "";
    },
    hydrate,
    extraPlaceholder(pred) {
      if (!pred) return "";
      return `<div class="pro-extra" data-sport="${esc(pred.sport)}" data-fixture="${esc(pred.fixture_id || "")}" data-home="${esc(pred.home)}" data-away="${esc(pred.away)}"></div>`;
    },
  };
  // On every open: refresh alerts badge, re-send the push subscription, settle logged bets.
  loadAlerts();
  subscribePush(false).catch(() => {});
  autoSettle();
  setInterval(loadAlerts, 10 * 60 * 1000);
  // Fresh picks without reloading: every 5 minutes while open, and when the server finishes loading.
  setInterval(() => { if (document.visibilityState === "visible" && document.querySelector(".gm-hero")) loadGod(true); }, 5 * 60 * 1000);
  window.addEventListener("rdk:fresh", () => { if (S.god || document.querySelector(".gm-hero")) loadGod(true); });
})();
