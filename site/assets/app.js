// Swing Model site: reads data/research/summary.json and data/live/live.json (both produced by GitHub Actions).
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const pct = (x, d = 1, sign = true) => (isNum(x) ? `${sign && x > 0 ? "+" : ""}${(x * 100).toFixed(d)}%` : "—");
const upct = (x, d = 1) => pct(x, d, false);
const num = (x, d = 2) => (isNum(x) ? x.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }) : "—");
const cls = (x) => (isNum(x) ? (x > 0 ? "up" : x < 0 ? "down" : "") : "");
const LENS = { RECOMMENDED: ["Recommended", "ok"], MAX_PROFIT: ["Max profit", "info"], HIGH_WIN_RATE: ["High win rate", "warn"] };
const ENTRY_TXT = {}; const EXIT_TXT = {};
let CFG = null;

async function j(url) { try { const r = await fetch(url, { cache: "no-store" }); return r.ok ? r.json() : null; } catch { return null; } }
function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch { return null; } }

function ruleText(variant) {
  const [e, x] = variant.split("|");
  return `${ENTRY_TXT[e] || e} → ${EXIT_TXT[x] || x}`;
}

async function main() {
  const [S, L, cfg] = await Promise.all([j("data/research/summary.json"), j("data/live/live.json"), j("config/swing_v1.json")]);
  CFG = cfg;
  (cfg?.entries || []).forEach((e) => (ENTRY_TXT[e.id] = e.rule));
  Object.values(cfg?.exits || {}).flat().forEach((x) => (EXIT_TXT[x.id] = x.rule));
  $("#ver").textContent = cfg ? `v${cfg.version}` : "";
  $("#asof").textContent = L ? `data through ${L.data_through} · updated ${new Date(L.generated).toLocaleString()}` : S ? `research ${S.generated?.slice(0, 10)}` : "no data yet";
  if (!S) { $("#hero").innerHTML = `<h1>The first research run has not finished yet.</h1><p>It runs on GitHub Actions over about 20 years of data; this page fills in automatically.</p>`; return; }
  const cap = $("#cap");
  cap.value = store("swing_cap") || 10000;
  cap.addEventListener("input", () => { store("swing_cap", cap.value); today(S, L); });
  hero(S, L); today(S, L); positions(L); lenses(S); ninety(S); allVariants(S); method(S);
}

const V = (S, v) => S.variants.find((x) => x.variant === v);

function hero(S, L) {
  const rec = S.lenses.RECOMMENDED[0];
  const r = rec && V(S, rec);
  const t = r?.test || {};
  const h = $("#hero");
  if (r) {
    h.innerHTML = `<h1><span class="pill ok">RECOMMENDED MODEL</span> ${esc(ruleText(rec))}</h1>
      <p>On data it never saw while being built (${esc(S.periods.test[0])} to ${esc(S.periods.test[1])}): <b>${upct(t.win_rate)}</b> of ${(t.n || 0).toLocaleString()} trades won,
      average result <b class="${cls(t.mean)}">${pct(t.mean, 2)}</b> per trade after costs (average win ${pct(t.avg_win, 2)}, average loss −${upct(t.avg_loss, 2)}),
      held ${num(t.avg_hold, 1)} trading days on average. Random entries with the same exit won ${upct(t.control_win_rate)}; the setup's edge over them was <b class="${cls(t.excess_mean)}">${pct(t.excess_mean, 2)}</b> per trade.</p>
      ${verdict(r)}
      <p class="dim">It is the only variant of ${S.n_variants} that passed every predeclared test on development and validation data, before the test period was looked at. That makes it the best evidence this project has, not a guarantee.</p>`;
  } else {
    h.innerHTML = `<h1><span class="pill no">NO RECOMMENDED MODEL</span> No setup beat random entries convincingly enough.</h1>
      <p>${S.n_variants} variants were tested. None beat random entries with the same exit by enough to survive the correction for trying ${S.n_variants} ideas, while also staying positive in validation.
      The other two views below are shown for research, with their real numbers. Nothing here is labelled a recommendation.</p>`;
  }
  if (S.synthetic) h.innerHTML += `<p class="warn">This page is showing a SYNTHETIC test run, not market data.</p>`;
}

function verdict(x) {
  const t = x.test || {}, pf = x.portfolio?.test || {};
  const ciTxt = t.excess_ci ? `95% interval ${pct(t.excess_ci[0], 2)} to ${pct(t.excess_ci[1], 2)}` : "";
  const confirmed = t.excess_ci && t.excess_ci[0] > 0;
  const beatSpy = isNum(pf.cagr) && isNum(pf.spy?.cagr) && pf.cagr >= pf.spy.cagr;
  return `<p><b>Test verdict:</b> ${confirmed ? `<span class="up">the edge over random entries was confirmed</span> (${ciTxt})` : `<span class="warn">the edge over random entries was NOT confirmed</span>: the ${ciTxt} includes zero`}.
    With costs doubled the average trade was <span class="${cls(t.mean_stressed)}">${pct(t.mean_stressed, 2)}</span>.
    As a paper portfolio it returned <b class="${cls(pf.cagr)}">${pct(pf.cagr, 1)}</b> a year against <b>${pct(pf.spy?.cagr, 1)}</b> for simply holding SPY (max drawdown ${pct(pf.max_drawdown, 1)} vs ${pct(pf.spy?.max_drawdown, 1)})${beatSpy ? "." : `, so <span class="warn">buy-and-hold did better</span>.`}</p>`;
}

function statLine(st) {
  const t = st?.test || {};
  return `<dl class="kv">
    <dt>Win rate (test)</dt><dd>${upct(t.win_rate)} <span class="sub">random entry ${upct(t.control_win_rate)}</span></dd>
    <dt>Avg win / loss</dt><dd><span class="up">${pct(t.avg_win, 2)}</span> / <span class="down">−${upct(t.avg_loss, 2)}</span></dd>
    <dt>Avg result</dt><dd class="${cls(t.mean)}">${pct(t.mean, 2)} <span class="sub">stressed costs ${pct(t.mean_stressed, 2)}</span></dd>
    <dt>Worst trade · worst 5%</dt><dd class="down">${pct(t.worst, 1)} · ${pct(t.cvar5, 1)}</dd>
    <dt>Avg hold</dt><dd>${num(t.avg_hold, 1)} days</dd></dl>`;
}

function today(S, L) {
  const el = $("#todayBody");
  if (!L) { el.innerHTML = `<div class="empty">The daily scan has not run yet.</div>`; return; }
  const capv = +$("#cap").value || 0;
  const sigs = L.today || [];
  const order = Object.keys(LENS);
  const models = Object.entries(L.lens_variants || {}).sort((a, b) => order.indexOf(a[1]) - order.indexOf(b[1]));
  if (!models.length) { el.innerHTML = `<div class="empty">No model qualified, so there is nothing to scan.</div>`; return; }
  el.classList.remove("cards");
  el.innerHTML = models.map(([v, lens]) => {
    const [lab, k] = LENS[lens] || [lens, ""];
    const mine = sigs.filter((e) => e.variant === v).sort((a, b) => (b.portfolio === true) - (a.portfolio === true));
    const ex = v.split("|")[1];
    const hasLv = mine.some((e) => isNum(e.est_target) || isNum(e.est_stop));
    return `<div class="card" style="margin-bottom:14px"><div class="head"><span><span class="pill ${k}">${esc(lab)}</span> <b>${esc(v)}</b></span><span class="sub">${mine.length} signal${mine.length === 1 ? "" : "s"} at the ${esc(L.data_through)} close</span></div>
      <div class="sub" style="margin-bottom:8px">${esc(ruleText(v))}</div>
      <div class="grid2"><div>${statLine(L.stats[v])}</div>
      <div class="sub">How to act: buy at the open on <b>${esc(mine[0]?.planned_entry || "the next session")}</b>. ${hasLv ? "Place the target (limit sell) and stop (stop sell) from your actual fill price using the same percentages." : `Sell rule: ${esc(EXIT_TXT[ex] || ex)}.`} Sell at the close of the exit-by date at the latest. "Win rate" is how often this exact rule won on untouched test data; it is not a promise for any single trade.</div></div>
      ${mine.length ? `<div class="scroll" style="margin-top:10px"><table><thead><tr><th class="l">Ticker</th><th>Signal close</th>${hasLv ? "<th>Target (est.)</th><th>Stop (est.)</th>" : ""}<th>Enter</th><th>Exit by</th><th>≈ Shares for ${capv.toLocaleString()}</th><th class="l">Paper portfolio</th></tr></thead><tbody>
        ${mine.map((e) => `<tr><td class="l"><a href="https://finance.yahoo.com/quote/${esc(e.sym)}" target="_blank" rel="noopener">${esc(e.sym)}</a></td><td>${num(e.close_at_signal)}</td>${hasLv ? `<td class="up">${num(e.est_target)}</td><td class="down">${num(e.est_stop)}</td>` : ""}<td>${esc(e.planned_entry)}</td><td>${esc(e.planned_time_exit)}</td><td>${e.close_at_signal ? Math.floor(capv / e.close_at_signal).toLocaleString() : "—"}</td><td class="l ${e.portfolio ? "up" : "dim"}">${esc(e.portfolio_note || "")}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="empty" style="margin-top:10px">No signal for this model today.</div>`}</div>`;
  }).join("");
}

function positions(L) {
  const el = $("#posBody");
  if (!L) { el.innerHTML = `<div class="empty">No live data yet.</div>`; return; }
  const fw = Object.entries(L.forward_portfolio || {}).map(([v, f]) => `<span class="pill">${esc(v)}: ${f.closed} closed${f.closed ? `, ${f.wins} won (${upct(f.wins / f.closed)}), avg ${pct(f.mean, 2)}` : ""}</span>`).join(" ");
  const open = (L.open || []).filter((e) => e.portfolio), closed = (L.closed || []).filter((e) => e.portfolio);
  const skipped = (L.open || []).filter((e) => !e.portfolio).length;
  el.innerHTML = `<p class="note">Forward paper trading since <b>${esc(L.go_live)}</b>. Every signal is recorded with the time our system first saw it, in an append-only ledger. The tables show the paper portfolio (at most ${CFG?.portfolio?.max_positions ?? 10} positions per model, 10% of equity each)${skipped ? `; ${skipped} other open signals were skipped because the portfolio was full or already held the ticker` : ""}. ${fw}</p>
    <div class="grid2"><div class="scroll" style="max-height:520px"><table><thead><tr><th class="l">Open</th><th>Entry</th><th>Price</th><th>Now</th><th>P/L</th><th>Day</th><th>Target</th><th>Stop</th><th>Exit by</th></tr></thead><tbody>
      ${open.map((e) => `<tr><td class="l">${esc(e.sym)} <span class="sub">${esc((LENS[e.lens] || [e.lens])[0])}</span></td><td>${esc(e.entry_date)}</td><td>${num(e.entry_px)}</td><td>${num(e.mark)}</td><td class="${cls(e.unrealized)}">${pct(e.unrealized, 2)}</td><td>${e.session}/${e.hold_max}</td><td>${num(e.target)}</td><td>${num(e.stop)}</td><td>${esc(e.planned_time_exit)}</td></tr>`).join("") || `<tr><td class="l dim" colspan="9">No open paper positions.</td></tr>`}
    </tbody></table></div>
    <div class="scroll" style="max-height:520px"><table><thead><tr><th class="l">Closed</th><th>Entry</th><th>Exit</th><th>Why</th><th>Days</th><th>Result</th></tr></thead><tbody>
      ${closed.slice(0, 40).map((e) => `<tr><td class="l">${esc(e.sym)} <span class="sub">${esc((LENS[e.lens] || [e.lens])[0])}</span></td><td>${esc(e.entry_date)}</td><td>${esc(e.exit_date)}</td><td>${esc(e.reason)}</td><td>${e.hold}</td><td class="${cls(e.net)}">${pct(e.net, 2)}</td></tr>`).join("") || `<tr><td class="l dim" colspan="6">No closed forward trades yet.</td></tr>`}
    </tbody></table></div></div>`;
}

function lensRows(S) {
  const out = [];
  for (const [k, [lab, c]] of Object.entries(LENS)) for (const v of (S.lenses[k] || []).slice(0, k === "HIGH_WIN_RATE" ? 3 : 1)) out.push([k, lab, c, v]);
  return out;
}

function lenses(S) {
  const rows = lensRows(S);
  const per = ["dev", "val", "test"], pl = { dev: "Development", val: "Validation", test: "Untouched test" };
  $("#lensBody").innerHTML = rows.length ? `<div class="scroll"><table><thead><tr><th class="l">Model</th><th class="l">Period</th><th>Trades</th><th>/yr</th><th>Win rate</th><th>Random-entry win</th><th>Avg result</th><th>Edge vs random</th><th>Profit factor</th><th>Avg hold</th><th>Portfolio CAGR</th><th>SPY CAGR</th><th>Max drawdown</th></tr></thead><tbody>
    ${rows.map(([k, lab, c, v]) => { const x = V(S, v); return per.map((p, i) => { const t = x[p] || {}, pf = x.portfolio?.[p] || {}; return `<tr class="${p === "test" ? "hl" : ""}">
      ${i === 0 ? `<td class="l" rowspan="3"><span class="pill ${c}">${lab}</span><div class="sub" style="white-space:normal;max-width:260px">${esc(ruleText(v))}</div></td>` : ""}
      <td class="l">${pl[p]}</td><td>${(t.n || 0).toLocaleString()}</td><td>${num(t.per_year, 0)}</td><td>${upct(t.win_rate)}</td><td class="dim">${upct(t.control_win_rate)}</td>
      <td class="${cls(t.mean)}">${pct(t.mean, 2)}</td><td class="${cls(t.excess_mean)}">${pct(t.excess_mean, 2)}</td><td>${num(t.profit_factor, 2)}</td><td>${num(t.avg_hold, 1)}</td>
      <td class="${cls(pf.cagr)}">${pct(pf.cagr, 1)}</td><td class="dim">${pct(pf.spy?.cagr, 1)}</td><td class="down">${pct(pf.max_drawdown, 1)}</td></tr>`; }).join(""); }).join("")}
    </tbody></table></div>` : `<div class="empty">No variant qualified for any view.</div>`;
  const ds = [];
  const colors = ["#5eead4", "#60a5fa", "#fbbf24", "#f472b6", "#a78bfa"];
  rows.forEach(([k, lab, c, v], i) => { const cv = S.curves[v]; if (cv) ds.push({ label: `${lab}: ${v}`, data: cv.map((p) => ({ x: p[0], y: p[1] })), borderColor: colors[i % 5], borderWidth: 1.5, pointRadius: 0 }); });
  if (S.curves.SPY) ds.push({ label: "SPY buy & hold (dividends reinvested)", data: S.curves.SPY.map((p) => ({ x: p[0], y: p[1] })), borderColor: "#8a94a3", borderDash: [5, 4], borderWidth: 1.2, pointRadius: 0 });
  const draw = () => {
    if (!window.Chart) return setTimeout(draw, 200);
    new Chart($("#eq"), { type: "line", data: { datasets: ds }, options: { maintainAspectRatio: false, animation: false, parsing: false,
      plugins: { legend: { labels: { color: "#cbd2db", boxWidth: 12 } }, tooltip: { mode: "index", intersect: false } },
      scales: { x: { type: "category", labels: (S.curves.SPY || []).map((p) => p[0]), ticks: { color: "#8a94a3", maxTicksLimit: 10 }, grid: { color: "#1b2129" } },
        y: { type: "logarithmic", ticks: { color: "#8a94a3", callback: (v) => "$" + Math.round(v / 1000) + "k" }, grid: { color: "#1b2129" } } } } });
  };
  draw();
  $("#eqNote").innerHTML = `Paper portfolios start with $100,000 in ${esc(S.periods.dev[0].slice(0, 4))}: 10% of equity per position, at most 10 positions, one per ticker, cash earns nothing, costs included. Development ${esc(S.periods.dev.join(" to "))}, validation ${esc(S.periods.val.join(" to "))}, untouched test ${esc(S.periods.test.join(" to "))}. A model sits in cash between signals, so lower returns than SPY with a smaller drawdown are common.`;
}

function ninety(S) {
  const top = [...S.variants].filter((x) => x.devval?.n >= 100).sort((a, b) => b.devval.win_rate - a.devval.win_rate).slice(0, 8);
  const best = top[0];
  $("#ninetyBody").innerHTML = `<p class="note">You asked for a model that is right 90–99% of the time. Here are the highest win rates any variant reached, next to what <b>random entries with the same exit</b> achieved, and what the wins and losses were worth.
    ${best ? `The highest was <b>${upct(best.devval.win_rate)}</b>${best.devval.win_rate >= 0.9 ? "" : ", below 90%"}. ` : ""}
    High win rates come almost entirely from the exit: a small profit target with no stop wins most of the time whether the entry is clever or random, and pays for it with rare large losses.</p>
    <div class="scroll"><table><thead><tr><th class="l">Variant</th><th>Win rate (dev+val)</th><th>Random-entry win</th><th>Test win rate</th><th>Avg win</th><th>Avg loss</th><th>Worst trade</th><th>Worst 5% avg</th><th>Avg result (test)</th><th>Edge vs random (test)</th></tr></thead><tbody>
    ${top.map((x) => `<tr><td class="l">${esc(x.variant)}<div class="sub">${esc(ruleText(x.variant))}</div></td><td><b>${upct(x.devval.win_rate)}</b></td><td class="dim">${upct(x.devval.control_win_rate)}</td><td>${upct(x.test?.win_rate)}</td>
      <td class="up">${pct(x.test?.avg_win, 2)}</td><td class="down">−${upct(x.test?.avg_loss, 2)}</td><td class="down">${pct(x.test?.worst, 1)}</td><td class="down">${pct(x.test?.cvar5, 1)}</td><td class="${cls(x.test?.mean)}">${pct(x.test?.mean, 2)}</td><td class="${cls(x.test?.excess_mean)}">${pct(x.test?.excess_mean, 2)}</td></tr>`).join("")}
    </tbody></table></div>`;
}

function allVariants(S) {
  let key = "excess", dir = -1;
  const val = (x, k) => ({ variant: x.variant, n: x.dev?.n, win: x.devval?.win_rate, cwin: x.devval?.control_win_rate, mean: x.dev?.mean, excess: x.dev?.excess_mean, p: x.p_dev_holm,
    vex: x.val?.excess_mean, tex: x.test?.excess_mean, twin: x.test?.win_rate, tmean: x.test?.mean })[k];
  const cols = [["variant", "Variant", (x) => esc(x)], ["n", "Dev trades", (x) => (x || 0).toLocaleString()], ["win", "Win (dev+val)", upct], ["cwin", "Random win", upct], ["mean", "Avg (dev)", (x) => pct(x, 2)],
    ["excess", "Edge (dev)", (x) => pct(x, 2)], ["p", "Holm p", (x) => num(x, 3)], ["vex", "Edge (val)", (x) => pct(x, 2)], ["twin", "Win (test)", upct], ["tmean", "Avg (test)", (x) => pct(x, 2)], ["tex", "Edge (test)", (x) => pct(x, 2)]];
  const chosen = new Set([...S.lenses.RECOMMENDED, ...S.lenses.MAX_PROFIT, ...S.lenses.HIGH_WIN_RATE]);
  const draw = () => {
    const rs = [...S.variants].sort((a, b) => ((val(a, key) ?? -1e9) > (val(b, key) ?? -1e9) ? 1 : -1) * dir);
    $("#allBody").innerHTML = `<p class="note">${S.n_variants} variants (entry rule × exit rule), all decided before any real data was examined. "Edge" is the average return beyond random entries on the same day with the same exit. Holm p corrects for trying all of them; the test columns were never used to choose anything.</p>
      <div class="scroll"><table><thead><tr>${cols.map(([k, l]) => `<th class="sort ${k === "variant" ? "l" : ""}" data-k="${k}">${l}${k === key ? (dir < 0 ? " ▾" : " ▴") : ""}</th>`).join("")}</tr></thead><tbody>
      ${rs.map((x) => `<tr class="${chosen.has(x.variant) ? "hl" : ""}">${cols.map(([k, , f]) => { const v = val(x, k); return `<td class="${k === "variant" ? "l" : ["mean", "excess", "vex", "tex", "tmean"].includes(k) ? cls(v) : ""}">${f(v)}</td>`; }).join("")}</tr>`).join("")}
      </tbody></table></div>`;
    document.querySelectorAll("#allBody th.sort").forEach((th) => th.addEventListener("click", () => { const k = th.dataset.k; dir = k === key ? -dir : -1; key = k; draw(); }));
  };
  draw();
}

function method(S) {
  const c = S.coverage || {};
  $("#methodBody").innerHTML = `<div class="method">
    <p><b>Signals</b> are computed from the daily close; trades enter at the next open and exit by a target, a stop, a signal at a close (sold at the next open), or a time limit. If a day's range contains both the target and the stop, the stop is assumed to fill first. Gaps through a level fill at the open. Costs: ${CFG?.execution?.costs_bps_per_side?.stock ?? 10} bps per side for stocks, ${CFG?.execution?.costs_bps_per_side?.etf ?? 5} for ETFs; "stressed" doubles them.</p>
    <p><b>Universe</b>: S&P 500 members on each signal date (point-in-time) plus ${CFG?.universe?.etfs?.length ?? 24} liquid ETFs; price ≥ $5 and 20-day average dollar volume ≥ $20M.</p>
    <p><b>Honest testing</b>: every rule was frozen before real data was run. Variants are chosen on development and validation data only. The untouched test is reported once. The benchmark is random entries on the same day with the same exit, so a rising market alone cannot make a setup look good. Intervals use a 4-week block bootstrap so signals from the same market move are not counted as independent.</p>
    <p><b>Known limits</b>: ${esc((CFG?.known_limits || []).join(" "))} Coverage: ${(c.price_series || 0).toLocaleString()} price series; ${(c.stocks_missing_prices || 0).toLocaleString()} former S&P 500 members have no Yahoo history (survivorship bias, which flatters pullback strategies on stocks).</p>
    <p class="dim">Research run ${esc(S.generated)} · config ${esc(S.config_version)} (sha ${esc(S.config_sha256_16)}) · code ${esc(S.code_commit)} · <a href="config/swing_v1.json">frozen rules</a></p></div>`;
}

main();
