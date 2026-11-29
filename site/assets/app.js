// Swing Model v2 — today's plan. Data: data/research_v2/summary.json, data/live_v2/plan.json, config/swing_v2.json
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const pct = (x, d = 1, sign = true) => (isNum(x) ? `${sign && x > 0 ? "+" : ""}${(x * 100).toFixed(d)}%` : "—");
const upct = (x, d = 1) => pct(x, d, false);
const usd = (x, d = 0) => (isNum(x) ? `${x < 0 ? "−" : ""}$${Math.abs(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d })}` : "—");
const px = (x) => (isNum(x) ? `$${x.toFixed(2)}` : "—");
const num = (x, d = 2) => (isNum(x) ? x.toFixed(d) : "—");
const cls = (x) => (isNum(x) ? (x > 0 ? "up" : x < 0 ? "down" : "") : "");
const R = (x) => (isNum(x) ? `${x > 0 ? "+" : ""}${x.toFixed(2)} R` : "—");
const LENS = { RECOMMENDED: ["Recommended", "ok", "Best balance of return and risk"], LOWEST_RISK: ["Lowest risk", "info", "Smallest historical drawdown"],
  HIGHEST_RETURN: ["Highest return", "warn", "Most growth, bumpier ride"], EXPERIMENTAL: ["Experimental watchlist", "no", "Failed the tests; paper trading only"] };
const fmtDate = (d) => { try { return new Date(d + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }); } catch { return d; } };
function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch { return null; } }
async function j(u) { try { const r = await fetch(u, { cache: "no-store" }); return r.ok ? r.json() : null; } catch { return null; } }

let S = null, P = null, C = null, model = null;
const charts = [];
const acct = () => Math.max(0, +$("#acct").value || 0);
const riskPct = () => +(store("sw2_risk") || 0.01);
const riskUsd = () => acct() * riskPct();
const V = (v) => S?.variants?.find((x) => x.variant === v);

function rule(v) {
  if (!C || !v) return v || "";
  const [en, ld, ex] = v.split("|");
  const lead = { TOP20: "only the 20% strongest stocks/ETFs (6-month strength)", TOP50: "only the stronger half by 6-month strength", ANY: "any strength" }[ld];
  return `${C.entries[en]} · ${lead} · ${C.exits[ex]}`;
}

async function main() {
  [S, P, C] = await Promise.all([j("data/research_v2/summary.json"), j("data/live_v2/plan.json"), j("config/swing_v2.json")]);
  $("#acct").value = store("sw2_acct") || 25000;
  $("#acct").addEventListener("input", () => { store("sw2_acct", $("#acct").value); refresh(); });
  document.querySelectorAll("#riskSeg button").forEach((b) => b.addEventListener("click", () => { store("sw2_risk", b.dataset.r); refresh(); }));
  $("#asof").textContent = P ? `prices through ${P.data_through} · updated ${new Date(P.generated).toLocaleString()}` : S ? `research ${S.generated?.slice(0, 10)}` : "no data yet";
  let models = P?.models ? Object.entries(P.models) : S?.lenses ? Object.entries(S.lenses).map(([lab, l]) => [l.variant, { lens: lab, mode: l.mode }]) : [];
  if (!models.length && S?.watchlist) models = [[S.watchlist.variant, { lens: "EXPERIMENTAL", mode: "CASH" }]];
  const uniq = [];
  models.forEach(([v, m]) => { if (!uniq.find((u) => u[0] === v)) uniq.push([v, m]); });
  model = uniq.find(([, m]) => m.lens === "RECOMMENDED")?.[0] || uniq[0]?.[0] || null;
  $("#modelSeg").innerHTML = uniq.map(([v, m]) => `<button data-v="${esc(v)}" title="${esc(LENS[m.lens]?.[2] || "")}">${esc(LENS[m.lens]?.[0] || m.lens)}</button>`).join("");
  document.querySelectorAll("#modelSeg button").forEach((b) => b.addEventListener("click", () => { model = b.dataset.v; refresh(); }));
  how(); details();
  refresh();
}

function refresh() {
  document.querySelectorAll("#riskSeg button").forEach((b) => b.classList.toggle("on", +b.dataset.r === riskPct()));
  document.querySelectorAll("#modelSeg button").forEach((b) => b.classList.toggle("on", b.dataset.v === model));
  $("#riskline").innerHTML = `You risk <b>${usd(riskUsd())}</b> per trade (the most you lose if a stop is hit)`;
  charts.splice(0).forEach((c) => c.destroy());
  market(); plan(); mine(); results();
}

function market() {
  const m = P?.market;
  if (!m) { $("#market").innerHTML = ""; return; }
  $("#market").innerHTML = m.healthy
    ? `<div class="banner ok"><span class="light"></span><div><div class="big">Market is healthy: new trades allowed</div>
       <p>SPY closed at ${px(m.spy)}, ${pct(m.spy_vs_sma200)} above its 200-day average (${px(m.spy_sma200)}). The model only buys when this light is green.</p></div></div>`
    : `<div class="banner no"><span class="light"></span><div><div class="big">Market is unhealthy: no new trades</div>
       <p>SPY closed at ${px(m.spy)}, ${pct(m.spy_vs_sma200)} versus its 200-day average (${px(m.spy_sma200)}). Historically most big losses happen below this line, so the model waits in cash. Open trades keep their stops.</p></div></div>`;
}

function sizing(e) {
  const entry = e.est_entry, stop = e.est_stop, per = entry - stop;
  if (!(per > 0)) return null;
  let sh = Math.floor(riskUsd() / per);
  const capSh = Math.floor((0.2 * acct()) / entry);
  const capped = sh > capSh;
  sh = Math.max(0, Math.min(sh, capSh));
  return { sh, cost: sh * entry, loss: sh * per, gain: isNum(e.est_target) ? sh * (e.est_target - entry) : null, capped, per };
}

function orderSteps(e, z, exid) {
  const d = fmtDate(e.planned_entry), last = fmtDate(e.planned_time_exit);
  const after = exid === "TRAIL"
    ? `<li>Place a <b>stop-loss (sell stop) at ${px(e.est_stop)}</b>, good-till-canceled. There is no fixed target: each evening check <i>Open trades</i>; when it says <b>raise your stop</b>, move the stop up to the new price.</li>`
    : exid === "SMA5"
      ? `<li>Place a <b>stop-loss (sell stop) at ${px(e.est_stop)}</b>, good-till-canceled.</li><li>Each evening check <i>Open trades</i>; when it says <b>sell at tomorrow's open</b>, place a market sell order for the next morning.</li>`
      : `<li>As soon as it fills, place a <b>bracket / OCO order</b> (one cancels the other), both good-till-canceled: a <b>stop-loss (sell stop) at ${px(e.est_stop)}</b> and a <b>limit sell at ${px(e.est_target)}</b>. If your broker has no OCO, place the stop-loss and set a price alert at the target.</li>`;
  return `<details class="order"><summary>How to place this trade at your broker</summary><ol>
    <li>On <b>${d}</b>, before 9:30 am ET, place a <b>buy order for ${z ? z.sh : "—"} shares of ${esc(e.sym)}</b>: a "market on open" order, or a limit order a little above ${px(e.est_entry)} if you want price control.</li>
    ${after}
    <li>If your fill price is different, keep the same distances: stop = fill − ${px(z?.per)}${isNum(e.est_target) ? `, target = fill + ${px(e.est_target - e.est_entry)}` : ""}.</li>
    <li>If the trade is still open at the close on <b>${last}</b>, sell it then (time limit).</li></ol></details>`;
}

function trendCard() {
  const m = P?.market, T = S?.benchmarks?.SPY_TREND || {}, B = S?.benchmarks?.SPY || {};
  if (!m) return "";
  const act = m.healthy ? (m.healthy_prev === false ? ["BUY SPY at tomorrow's open", "ok"] : ["HOLD SPY", "ok"])
                        : (m.healthy_prev === true ? ["SELL SPY at tomorrow's open, then hold cash", "no"] : ["STAY IN CASH", "no"]);
  const sh = m.spy ? Math.floor(acct() / m.spy) : 0;
  return `<div class="trade"><div class="thead"><div><span class="ticker">SPY</span><span class="sector">S&P 500 ETF · the low-risk plan</span></div><div><span class="pill ${act[1]}">${esc(act[0])}</span></div></div>
    <div class="cols"><div><div class="sub" style="margin-bottom:4px">The rule</div><ul class="why">
      <li>Hold SPY while it closes above its 200-day average (today ${px(m.spy)} vs ${px(m.spy_sma200)}, ${pct(m.spy_vs_sma200)}). Otherwise hold cash.</li>
      <li>It trades only a few times a year, so there's no daily stock-picking or stop-loss management.</li>
      <li>For your account: about <b>${sh.toLocaleString()} shares</b> (${usd(sh * m.spy)}) when holding.</li></ul></div>
    <div><table><thead><tr><th class="l">Period</th><th>SPY trend</th><th>Worst drop</th><th>Buy & hold</th><th>Worst drop</th></tr></thead><tbody>
      ${[["holdout", "1998–2005"], ["devval", "2006–2020"], ["test", "2021–2026"]].map(([k, l]) => `<tr><td class="l">${l}</td><td class="${cls(T[k]?.cagr)}">${pct(T[k]?.cagr)}</td><td class="down">${pct(T[k]?.max_drawdown)}</td><td class="${cls(B[k]?.cagr)}">${pct(B[k]?.cagr)}</td><td class="down">${pct(B[k]?.max_drawdown)}</td></tr>`).join("")}
    </tbody></table><div class="sub" style="margin-top:6px">Per year, costs included. It roughly halved the worst crashes but gave up some return. It is not a swing strategy and not a guarantee.</div></div></div></div>`;
}

function plan() {
  const el = $("#planBody");
  if (!S) { el.innerHTML = `<div class="empty">The research has not finished yet. This page fills in automatically.</div>`; return; }
  if (!model) { el.innerHTML = trendCard() || `<div class="empty">No model passed and the daily scan has not run yet.</div>`; return; }
  const vv = V(model) || {}, t = vv.test || {};
  const exid = model.split("|")[2];
  const lensNow = P?.models?.[model]?.lens || (S.watchlist?.variant === model && !Object.keys(S.lenses || {}).length ? "EXPERIMENTAL" : null);
  const experimental = lensNow === "EXPERIMENTAL";
  const pre = experimental ? trendCard() + `<div class="banner no" style="margin:6px 0 14px"><span class="light"></span><div><div class="big">Experimental swing watchlist: this rule FAILED the tests</div>
      <p>No swing model passed. These picks come from the rule that scored best in 2006–2020, but in 2021–2026 its paper portfolio returned <b>${pct(vv.portfolio?.CASH?.test?.cagr)}</b> a year with a worst drop of <b>${pct(vv.portfolio?.CASH?.test?.max_drawdown)}</b>, while SPY returned ${pct(S.benchmarks?.SPY?.test?.cagr)}. Use them to learn and paper trade, not with real money. Its live record below is the fair test.</p></div></div>` : "";
  const sigs = (P?.today || []).filter((e) => e.variant === model).sort((a, b) => (b.portfolio === true) - (a.portfolio === true) || (b.rank || 0) - (a.rank || 0));
  const head = pre + `<p class="sub" style="margin:-4px 0 12px">${experimental ? "<b>Watchlist rule:</b> " : ""}${esc(rule(model))}</p>`;
  if (!P) { el.innerHTML = head + `<div class="empty">The daily scan has not run yet.</div>`; return; }
  if (!P.market.healthy) { el.innerHTML = head + `<div class="empty">No new trades today: the market light is red. Check back after tomorrow's close.</div>`; return; }
  if (!sigs.length) { el.innerHTML = head + `<div class="empty">No setups at the ${esc(P.data_through)} close for this model. That is normal: it waits for strong stocks to dip. Check back after tomorrow's close.</div>`; return; }
  el.innerHTML = head + `<p style="margin:0 0 12px">Buy at the open on <b>${fmtDate(sigs[0].planned_entry)}</b>:</p>` + sigs.map((e, i) => {
    const z = sizing(e);
    const ev = isNum(t.mean_R) && z ? t.mean_R * z.loss : null;
    const tgtPct = isNum(e.est_target) ? e.est_target / e.est_entry - 1 : null;
    return `<div class="trade ${e.portfolio ? "" : "skipped"}">
      <div class="thead"><div><span class="ticker"><a href="https://finance.yahoo.com/quote/${esc(e.sym)}" target="_blank" rel="noopener">${esc(e.sym)}</a></span><span class="sector">${esc(e.sector || "")}</span></div>
        <div>${experimental ? `<span class="pill no">FAILED TESTS · PAPER ONLY</span> ` : ""}${e.portfolio ? `<span class="pill ok">IN THE MODEL'S PORTFOLIO</span>` : `<span class="pill">${esc(e.portfolio_note || "")}</span>`}</div></div>
      <div class="cols"><div>
        <div class="sub" style="margin-bottom:4px">Why this stock</div><ul class="why">${(e.why || []).map((w) => `<li>${esc(w)}</li>`).join("")}</ul>
        <div class="levels">
          <div class="lv"><small>Buy</small><b>≈ ${px(e.est_entry)}</b><span>at the open</span></div>
          <div class="lv"><small>Stop-loss</small><b class="down">${px(e.est_stop)}</b><span>${pct(e.est_stop / e.est_entry - 1)}</span></div>
          <div class="lv"><small>Target</small><b class="up">${isNum(e.est_target) ? px(e.est_target) : exid === "TRAIL" ? "trailing" : "exit signal"}</b><span>${isNum(tgtPct) ? pct(tgtPct) : exid === "TRAIL" ? "stop follows price up" : "close above 5-day avg"}</span></div>
          <div class="lv"><small>Risk : reward</small><b>${e.reward_risk ? `1 : ${e.reward_risk}` : "open"}</b><span>sell by ${fmtDate(e.planned_time_exit)}</span></div></div>
        ${z ? `<div class="money"><div><small>Buy</small><b>${z.sh.toLocaleString()} shares</b><span class="sub"> ${usd(z.cost)}</span></div>
          <div><small>If stopped out</small><b class="down">−${usd(z.loss)}</b></div>
          <div><small>${isNum(z.gain) ? "If target hit" : "Typical outcome"}</small><b class="up">${isNum(z.gain) ? "+" + usd(z.gain) : (isNum(ev) ? (ev >= 0 ? "+" : "") + usd(ev) : "—")}</b></div></div>
          ${z.capped ? `<div class="sub" style="margin-top:6px">Capped at 20% of your account so one stock cannot dominate; your real risk is ${usd(z.loss)}.</div>` : ""}` : ""}
        <div class="odds">On untouched 2021–2026 data this exact rule won <b>${upct(t.win_rate)}</b> of ${(t.n || 0).toLocaleString()} trades${isNum(t.target_rate) && isNum(e.est_target) ? ` and reached its target before its stop ${upct(t.target_rate)} of the time` : ""}.
          Average result <b class="${cls(t.mean_R)}">${R(t.mean_R)}</b> per trade${isNum(ev) ? ` ≈ <b class="${cls(ev)}">${ev >= 0 ? "+" : ""}${usd(ev)}</b> at your settings` : ""}. Random entries with the same exit won ${upct(t.control_win_rate)}.</div>
        ${e.earnings ? `<div class="warnbox">⚠ ${esc(e.sym)} reports earnings on ${fmtDate(e.earnings)}, before the time limit. Earnings can gap the price past your stop. Consider skipping or using a smaller size. (This rule was tested without an earnings filter.)</div>` : ""}
        ${orderSteps(e, z, exid)}
      </div><div><div class="chartmini"><canvas id="c${i}"></canvas></div><div class="sub">Last 6 months: price, 50-day (blue) and 200-day (grey) averages; dashed lines = entry, stop, target.</div></div></div></div>`;
  }).join("");
  sigs.forEach((e, i) => miniChart(`c${i}`, e));
}

function miniChart(id, e) {
  const go = () => {
    if (!window.Chart) return setTimeout(go, 200);
    const ch = e.chart || [];
    const lab = ch.map((r) => r[0]);
    const flat = (v) => (isNum(v) ? lab.map(() => v) : []);
    charts.push(new Chart(document.getElementById(id), { type: "line", data: { labels: lab, datasets: [
      { label: "Price", data: ch.map((r) => r[1]), borderColor: "#e8ebef", borderWidth: 1.6, pointRadius: 0 },
      { label: "50-day", data: ch.map((r) => r[2]), borderColor: "#60a5fa", borderWidth: 1, pointRadius: 0 },
      { label: "200-day", data: ch.map((r) => r[3]), borderColor: "#8b95a3", borderWidth: 1, pointRadius: 0 },
      { label: "Entry", data: flat(e.est_entry), borderColor: "#e8ebef", borderDash: [3, 3], borderWidth: 1, pointRadius: 0 },
      { label: "Stop", data: flat(e.est_stop), borderColor: "#f87171", borderDash: [5, 4], borderWidth: 1.2, pointRadius: 0 },
      { label: "Target", data: flat(e.est_target), borderColor: "#34d399", borderDash: [5, 4], borderWidth: 1.2, pointRadius: 0 }] },
      options: { maintainAspectRatio: false, animation: false, plugins: { legend: { display: false }, tooltip: { mode: "index", intersect: false } },
        scales: { x: { ticks: { color: "#8b95a3", maxTicksLimit: 6 }, grid: { color: "#1b2129" } }, y: { ticks: { color: "#8b95a3" }, grid: { color: "#1b2129" } } } } }));
  };
  go();
}

function mine() {
  const el = $("#mineBody");
  if (!P) { el.innerHTML = `<div class="empty">No live data yet.</div>`; return; }
  const open = (P.open || []).filter((e) => e.variant === model && e.portfolio);
  const closed = (P.closed || []).filter((e) => e.variant === model && e.portfolio);
  const f = P.forward?.[model] || {};
  const rU = riskUsd();
  el.innerHTML = `<p class="note">The model's own paper trades since <b>${esc(P.go_live)}</b>, recorded every evening in a public ledger that is never edited. Dollar amounts assume you risked ${usd(rU)} on each trade.
      ${f.closed ? `So far: ${f.closed} closed, ${f.wins} won (${upct(f.wins / f.closed)}).` : "No closed trades yet."}</p>
    <div class="scroll"><table><thead><tr><th class="l">Stock</th><th>Bought</th><th>Price</th><th>Now</th><th>P/L</th><th>Stop</th><th>Target</th><th>Day</th><th class="l">Do this today</th></tr></thead><tbody>
    ${open.map((e) => `<tr><td class="l"><b>${esc(e.sym)}</b></td><td>${esc(e.entry_date)}</td><td>${px(e.entry_px)}</td><td>${px(e.mark)}</td>
      <td class="${cls(e.unrealized_R)}">${R(e.unrealized_R)} <span class="sub">${isNum(e.unrealized_R) ? (e.unrealized_R >= 0 ? "+" : "") + usd(e.unrealized_R * rU) : ""}</span></td>
      <td class="down">${px(e.stop)}</td><td class="up">${px(e.target)}</td><td>${e.session}/${e.hold_max}</td><td class="wrap"><b>${esc(e.action || "")}</b></td></tr>`).join("") || `<tr><td class="l dim" colspan="9">No open trades for this model.</td></tr>`}
    </tbody></table></div>
    ${closed.length ? `<details class="box" style="margin-top:10px"><summary>Closed trades (${closed.length})</summary><div class="scroll" style="margin-top:8px"><table><thead><tr><th class="l">Stock</th><th>Bought</th><th>Sold</th><th>Why</th><th>Days</th><th>Result</th><th>At your risk</th></tr></thead><tbody>
      ${closed.map((e) => `<tr><td class="l">${esc(e.sym)}</td><td>${esc(e.entry_date)}</td><td>${esc(e.exit_date)}</td><td>${esc(e.reason)}</td><td>${e.hold}</td><td class="${cls(e.R)}">${R(e.R)} <span class="sub">${pct(e.net, 2)}</span></td><td class="${cls(e.R)}">${isNum(e.R) ? (e.R >= 0 ? "+" : "") + usd(e.R * rU) : "—"}</td></tr>`).join("")}
    </tbody></table></div></details>` : ""}`;
}

function results() {
  const el = $("#resultsBody");
  if (!S) { el.innerHTML = ""; return; }
  const B = S.benchmarks;
  const per = [["holdout", "1998–2005 · never used to build (dot-com crash)"], ["dev", "2006–2016 · used to build"], ["val", "2017–2020 · used to choose"], ["test", "2021–2026 · untouched by v2"]];
  const mode = model ? (P?.models?.[model]?.mode || Object.values(S.lenses).find((l) => l.variant === model)?.mode || "CASH") : null;
  const noneHead = !Object.keys(S.lenses || {}).length ? `<div class="verdict"><p><b>Bottom line:</b> none of the ${S.n_variants} swing models passed the predeclared tests. The best of them did well in 1998–2020 but not in 2021–2026. The numbers below are for the experimental watchlist (failed) next to SPY and the SPY trend rule.</p></div>` : "";
  const x = model ? V(model) : null;
  const pf = x ? x.portfolio[mode] || x.portfolio.CASH : null;
  const line = (k) => {
    const m = pf?.[k] || {}, s = B.SPY[k] || {}, tr = B.SPY_TREND[k] || {};
    return `<tr class="${k === "test" || k === "holdout" ? "hl" : ""}"><td class="wrap">${per.find((p) => p[0] === k)[1]}</td>
      ${x ? `<td class="${cls(m.cagr)}"><b>${pct(m.cagr)}</b></td><td class="down">${pct(m.max_drawdown)}</td><td>${num(m.sharpe)}</td>` : ""}
      <td class="${cls(s.cagr)}">${pct(s.cagr)}</td><td class="down">${pct(s.max_drawdown)}</td><td>${num(s.sharpe)}</td>
      <td class="${cls(tr.cagr)}">${pct(tr.cagr)}</td><td class="down">${pct(tr.max_drawdown)}</td><td>${num(tr.sharpe)}</td></tr>`;
  };
  let verdict = "";
  if (x) {
    const mt = pf.test || {}, st = B.SPY.test || {}, tt = B.SPY_TREND.test || {}, mh = pf.holdout || {}, sh = B.SPY.holdout || {};
    const t = x.test || {};
    const conf = t.excess_ci && t.excess_ci[0] > 0;
    verdict = `<div class="verdict">
      <p><b>2021–2026 (untouched):</b> the model returned <b class="${cls(mt.cagr)}">${pct(mt.cagr)}</b> a year with a worst drop of <b>${pct(mt.max_drawdown)}</b>. Holding SPY returned ${pct(st.cagr)} (worst drop ${pct(st.max_drawdown)}); the SPY trend rule returned ${pct(tt.cagr)} (worst drop ${pct(tt.max_drawdown)}).
        ${isNum(mt.sharpe) && isNum(st.sharpe) ? (mt.sharpe > st.sharpe ? `<span class="up">Better risk-adjusted than holding SPY</span> (Sharpe ${num(mt.sharpe)} vs ${num(st.sharpe)}).` : `<span class="warn">Not better risk-adjusted than holding SPY</span> (Sharpe ${num(mt.sharpe)} vs ${num(st.sharpe)}).`) : ""}</p>
      <p><b>1998–2005 (never used to build):</b> ${pct(mh.cagr)} a year, worst drop ${pct(mh.max_drawdown)}, versus SPY ${pct(sh.cagr)} (worst drop ${pct(sh.max_drawdown)}).</p>
      <p><b>Per trade, 2021–2026:</b> ${upct(t.win_rate)} won, average ${R(t.mean_R)}; versus random entries with the same exit the edge was ${pct(t.excess_mean, 2)} per trade, ${conf ? `<span class="up">statistically confirmed</span>` : `<span class="warn">not statistically confirmed</span> (95% interval ${pct(t.excess_ci?.[0], 2)} to ${pct(t.excess_ci?.[1], 2)})`}.</p>
      <p class="sub">Idle money: ${mode === "SPY_HEALTHY" ? "held in SPY while the market is healthy" : "kept in cash"}. Positions risk 1% of the account each; at most 10 at a time; costs included.</p></div>`;
  }
  el.innerHTML = noneHead + verdict + `<div class="scroll"><table><thead><tr><th class="l">Period</th>${x ? `<th>Model / yr</th><th>Worst drop</th><th>Sharpe</th>` : ""}<th>SPY / yr</th><th>Worst drop</th><th>Sharpe</th><th>SPY trend / yr</th><th>Worst drop</th><th>Sharpe</th></tr></thead>
    <tbody>${per.map(([k]) => line(k)).join("")}</tbody></table></div>`;
  const ds = [];
  const add = (key, label, color, dash) => { const cv = S.curves[key]; if (cv) ds.push({ label, data: cv.map((p) => p[1]), borderColor: color, borderDash: dash || [], borderWidth: dash ? 1.2 : 1.8, pointRadius: 0 }); };
  const lensOf = model ? ((Object.entries(S.lenses).find(([, l]) => l.variant === model) || [])[0] || (S.watchlist?.variant === model ? "EXPERIMENTAL" : null)) : null;
  if (x) add(`${model}|${mode}`, `${LENS[lensOf]?.[0] || "Model"} (${mode === "SPY_HEALTHY" ? "idle money in SPY" : "idle money in cash"})`, "#5eead4");
  add("SPY", "SPY buy & hold", "#8b95a3", [5, 4]);
  add("SPY_TREND", "SPY trend rule", "#fbbf24", [2, 3]);
  const go = () => {
    if (!window.Chart) return setTimeout(go, 200);
    charts.push(new Chart($("#eq"), { type: "line", data: { labels: (S.curves.SPY || []).map((p) => p[0]), datasets: ds }, options: { maintainAspectRatio: false, animation: false,
      plugins: { legend: { labels: { color: "#cdd4dc", boxWidth: 12 } }, tooltip: { mode: "index", intersect: false } },
      scales: { x: { ticks: { color: "#8b95a3", maxTicksLimit: 12 }, grid: { color: "#1b2129" } }, y: { type: "logarithmic", ticks: { color: "#8b95a3", callback: (v) => (v >= 1e6 ? "$" + (v / 1e6).toFixed(v >= 1e7 ? 0 : 1) + "M" : "$" + Math.round(v / 1000) + "k") }, grid: { color: "#1b2129" } } } } }));
  };
  go();
  $("#eqNote").textContent = `$100,000 starting in 1998, log scale. "SPY trend rule" = hold SPY while it is above its 200-day average, otherwise cash.`;
}

function how() {
  $("#howBody").innerHTML = `<div class="steps">
    <div><b>Check the market light</b>Only trade when SPY is above its 200-day average. Below it, crashes are more common, so the model waits.</div>
    <div><b>Pick leaders</b>Rank every S&P 500 stock and major ETF by 6-month strength. Leaders tend to keep leading.</div>
    <div><b>Wait for a dip</b>Buy a leader in an uptrend only after a short pullback, so you pay less and the stop sits close.</div>
    <div><b>Fix the risk first</b>Stop-loss 2 "normal daily moves" (ATR) below the entry. Size the position so a stop costs about 1% of your account.</div>
    <div><b>Let the plan exit</b>Take profit at the target (2× or 3× the risk) or with a trailing stop, and sell by the time limit. No guessing.</div></div>
    <div class="calc"><b>Why risk-to-reward matters.</b> With 1 : 2, a win makes 2 R and a loss costs 1 R, so you break even winning only 1 in 3.
      If you win <input id="wr" type="number" value="45" min="0" max="100"> % at 1 : <input id="rr" type="number" value="2" min="0.5" step="0.5">, the average trade makes <b id="evo"></b> per trade,
      about <b id="evd"></b> at your risk setting, before costs. Real results also depend on gaps and time exits, which is why every number on this page comes from actual simulated fills.</div>`;
  const upd = () => { const w = (+$("#wr").value || 0) / 100, r = +$("#rr").value || 0; const ev = w * r - (1 - w); $("#evo").textContent = R(ev); $("#evd").textContent = (ev >= 0 ? "+" : "") + usd(ev * riskUsd()); };
  ["#wr", "#rr"].forEach((s) => $(s).addEventListener("input", upd));
  $("#acct").addEventListener("input", upd);
  document.querySelectorAll("#riskSeg button").forEach((b) => b.addEventListener("click", () => setTimeout(upd, 0)));
  upd();
}

function details() {
  if (!S) { $("#detailsBody").innerHTML = ""; return; }
  const rows = [...S.variants].sort((a, b) => (b.portfolio?.CASH?.devval?.sharpe ?? -9) - (a.portfolio?.CASH?.devval?.sharpe ?? -9));
  const chosen = new Set(Object.values(S.lenses).map((l) => l.variant));
  $("#detailsBody").innerHTML = `
    <details class="box"><summary>All ${S.n_variants} models tested (4 entries × 3 strength filters × 4 exits)</summary><p class="note">Sorted by 2006–2020 risk-adjusted return. Models were chosen using 2006–2020 only; the 1998–2005 and 2021–2026 columns were never used to choose. "Edge" = return beyond random entries on the same day with the same exit; "Holm p" corrects for testing ${S.n_variants} models.</p>
      <div class="scroll"><table><thead><tr><th class="l">Model</th><th>Trades 06–20</th><th>Win 06–20</th><th>Avg R 06–20</th><th>Edge 06–20</th><th>Holm p</th><th>Sharpe 06–20</th><th>Worst drop 06–20</th><th>Win 21–26</th><th>Avg R 21–26</th><th>CAGR 21–26</th><th>CAGR 98–05</th></tr></thead><tbody>
      ${rows.map((x) => { const d = x.devval || {}, t = x.test || {}, p = x.portfolio?.CASH || {}; return `<tr class="${chosen.has(x.variant) ? "hl" : ""}"><td class="l">${esc(x.variant)}</td><td>${(d.n || 0).toLocaleString()}</td><td>${upct(d.win_rate)}</td><td class="${cls(d.mean_R)}">${R(d.mean_R)}</td><td class="${cls(x.dev?.excess_mean)}">${pct(x.dev?.excess_mean, 2)}</td><td>${num(x.p_dev_holm, 3)}</td><td>${num(p.devval?.sharpe)}</td><td class="down">${pct(p.devval?.max_drawdown)}</td><td>${upct(t.win_rate)}</td><td class="${cls(t.mean_R)}">${R(t.mean_R)}</td><td class="${cls(p.test?.cagr)}">${pct(p.test?.cagr)}</td><td class="${cls(p.holdout?.cagr)}">${pct(p.holdout?.cagr)}</td></tr>`; }).join("")}
      </tbody></table></div></details>
    <details class="box"><summary>Rules, honesty and limits</summary><div class="note" style="max-width:none">
      <p><b>Frozen rules.</b> Every rule was fixed in <a href="config/swing_v2.json">swing_v2.json</a> before the real-data run. v2 was designed after version 1's results were seen, so its 2021–2026 numbers are less independent than v1's; 1998–2005 is untouched by both, and the live ledger from go-live is the only fully unbiased test.</p>
      <p><b>Fills.</b> Signals at the close; buy at the next open; stops and targets fill at their price, or at the open if the price gaps through; if one day touches both, the stop counts first. Costs 10 bps per side for stocks, 5 for ETFs.</p>
      <p><b>Limits.</b> ${esc((C?.known_limits || []).join(" "))} Coverage: ${(S.coverage?.price_series || 0).toLocaleString()} price series; ${(S.coverage?.stocks_missing_prices || 0).toLocaleString()} former members missing.</p>
      <p class="sub">Research ${esc(S.generated)} · config ${esc(S.config_version)} (sha ${esc(S.config_sha256_16)}) · code ${esc(S.code_commit)} · <a href="v1/">Version 1 results</a></p></div></details>`;
}

main();
