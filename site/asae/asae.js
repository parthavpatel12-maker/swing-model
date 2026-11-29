// ASAE stage 1 page. Data: ../data/asae/summary.json (research), ../data/asae/plan.json (daily plan), ../config/asae_v1.json
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const isNum = (x) => typeof x === "number" && Number.isFinite(x);
const pct = (x, d = 1, sign = true) => (isNum(x) ? `${sign && x > 0 ? "+" : ""}${(x * 100).toFixed(d)}%` : "—");
const upct = (x, d = 1) => pct(x, d, false);
const usd = (x, d = 2) => (isNum(x) ? `${x < 0 ? "−" : ""}$${Math.abs(x).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d })}` : "—");
const num = (x, d = 2) => (isNum(x) ? x.toFixed(d) : "—");
const cls = (x) => (isNum(x) ? (x > 0 ? "up" : x < 0 ? "down" : "") : "");
const fmtDate = (d) => { try { return new Date(d + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }); } catch { return d; } };
function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch { return null; } }
async function j(u) { try { const r = await fetch(u, { cache: "no-store" }); return r.ok ? r.json() : null; } catch { return null; } }
let S = null, P = null, C = null, chart = null;
const cap = () => Math.max(0, +$("#cap").value || 0);
const npos = () => Math.min(10, Math.max(1, Math.round(+$("#npos").value || 5)));
const perPos = () => cap() / npos();
const V = (v) => S?.variants?.find((x) => x.variant === v);
const ruleText = (v) => { if (!v) return ""; const [o, c, t] = v.split("|"); return `buy when s-score < −${o.slice(4)}; sell when it rises above −${c.slice(5)}${t === "TSnone" ? "" : `, or after ${t.slice(2)} trading days`}`; };

async function main() {
  [S, P, C] = await Promise.all([j("../data/asae/summary.json"), j("../data/asae/plan.json"), j("../config/asae_v1.json")]);
  $("#cap").value = store("asae_cap") || 100;
  $("#npos").value = store("asae_npos") || 5;
  ["#cap", "#npos"].forEach((s) => $(s).addEventListener("input", () => { store("asae_cap", $("#cap").value); store("asae_npos", $("#npos").value); draw(); }));
  $("#asof").textContent = P ? `prices through ${P.data_through} · updated ${new Date(P.generated).toLocaleString()}` : S ? `research ${S.generated?.slice(0, 10)}` : "no data yet";
  how(); details(); results();
  draw();
}

function draw() {
  $("#per").innerHTML = `≈ <b>${usd(perPos())}</b> per position · fractional shares needed`;
  status(); plan(); mine();
}

function status() {
  if (!S) { $("#status").innerHTML = `<div class="empty">The research has not finished yet.</div>`; return; }
  const v = S.recommended || S.best_devval, x = V(v) || {}, pt = x.portfolio?.test || {}, b = S.benchmarks?.SPY?.test || {}, mn = S.market_neutral || {};
  const dsr = S.deflated_sharpe_test?.dsr;
  if (S.recommended) {
    $("#status").innerHTML = `<div class="banner ok"><span class="light"></span><div><div class="big">Model passed its tests: ${esc(ruleText(v))}</div>
      <p>2021–2026 (untouched): long-only paper portfolio ${pct(pt.cagr)} a year (worst drop ${pct(pt.max_drawdown)}) vs SPY ${pct(b.cagr)} (${pct(b.max_drawdown)}). Long-short signal test Sharpe ${num(mn.test?.sharpe)}. Deflated Sharpe ${isNum(dsr) ? upct(dsr, 0) : "—"}.</p></div></div>`;
  } else {
    $("#status").innerHTML = `<div class="banner no"><span class="light"></span><div><div class="big">No ASAE rule passed its tests: experimental, paper trading only</div>
      <p>Showing the rule that scored best in 2006–2020 (${esc(ruleText(v))}). In 2021–2026 its long-only paper portfolio returned <b>${pct(pt.cagr)}</b> a year (worst drop ${pct(pt.max_drawdown)}) vs SPY ${pct(b.cagr)} (${pct(b.max_drawdown)}). The long-short version, which tests the signal itself, had a Sharpe ratio of <b>${num(mn.test?.sharpe)}</b> in 2021–2026 (above about 1 would be strong). Treat the list below as a learning tool, not as advice to put money in.</p></div></div>`;
  }
}

function plan() {
  const el = $("#planBody");
  if (!P) { el.innerHTML = `<div class="empty">The daily scan has not run yet.</div>`; return; }
  const held = Math.max(0, Math.min(npos(), +(store("asae_held") ?? 0)));
  const free = Math.max(0, npos() - held);
  const buys = (P.today || []).slice().sort((a, b) => a.s_at_signal - b.s_at_signal);
  const exp = P.status !== "RECOMMENDED";
  if (!buys.length) { el.innerHTML = `<div class="empty">No stock is stretched below the buy line (s-score below −${P.rule.s_open}) at the ${esc(P.data_through)} close. That's normal; the model only buys unusual dislocations. The most stretched today: ${(P.scores_today?.most_negative || []).slice(0, 5).map(([k, v]) => `${esc(k)} ${v}`).join(", ") || "—"}.</div>`; return; }
  el.innerHTML = `<p style="margin:0 0 10px">${buys.length} stock${buys.length > 1 ? "s" : ""} signalled at the ${esc(P.data_through)} close.
      I already hold <input id="held" type="number" min="0" max="${npos()}" value="${held}" style="width:52px;background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:6px;padding:3px 6px"> of my ${npos()} positions,
      so buy the highlighted <b>${Math.min(free, buys.length)}</b> (most stretched first) at the open on <b>${fmtDate(buys[0].planned_entry)}</b>, ${usd(perPos())} each.${exp ? ` <span class="pill no">EXPERIMENTAL · FAILED TESTS</span>` : ""}</p>
    <div class="scroll"><table><thead><tr><th class="l">#</th><th class="l">Stock</th><th>s-score</th><th>Half-life</th><th>Last close</th><th>Buy</th><th>≈ Shares</th><th class="l">Why</th></tr></thead><tbody>
    ${buys.map((e, i) => `<tr class="${i < free ? "hl" : ""}"><td class="l">${i + 1}</td><td class="l"><b><a href="https://finance.yahoo.com/quote/${esc(e.sym)}" target="_blank" rel="noopener">${esc(e.sym)}</a></b> <span class="sub">${esc(e.sector || "")}</span></td>
      <td class="down">${num(e.s_at_signal)}</td><td>${num(e.half_life_days, 1)} d</td><td>${usd(e.close_at_signal)}</td><td>${i < free ? usd(perPos()) : `<span class="sub">no slot</span>`}</td>
      <td>${i < free ? (perPos() / e.close_at_signal).toFixed(3) : "—"}</td><td class="wrap"><details><summary class="sub">read</summary><ul class="why">${(e.why || []).map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details></td></tr>`).join("")}
    </tbody></table></div>
    <p class="sub">The model's own paper portfolio (up to ${C?.portfolios?.LONG_ONLY?.max_positions ?? 10} positions) is tracked below; your smaller version simply takes the most stretched signals while you have free slots.</p>
    <details class="order"><summary>How to place these orders</summary><ol>
      <li>Use a commission-free broker that supports <b>fractional shares</b> (needed for ${usd(perPos())} positions).</li>
      <li>On ${fmtDate(buys[0].planned_entry)}, before 9:30 am ET, place a <b>dollar-amount market buy</b> of ${usd(perPos())} for each highlighted stock.</li>
      <li>There is no stop-loss or price target. The model sells when the stock's s-score recovers${P.rule.time_stop ? ` or after ${P.rule.time_stop} days` : ""}. Check <i>Positions</i> each evening; when it says <b>SELL</b>, sell at the next open.</li>
      <li>No margin and no short selling. A $100 account is long-only.</li></ol></details>`;
}

document.addEventListener("input", (ev) => { if (ev.target && ev.target.id === "held") { store("asae_held", ev.target.value); const v = ev.target.value; plan(); const h = $("#held"); if (h) { h.focus(); h.value = v; } } });

function mine() {
  const el = $("#mineBody");
  if (!P) { el.innerHTML = ""; return; }
  const open = (P.open || []).filter((e) => e.portfolio), closed = (P.closed || []).filter((e) => e.portfolio), f = P.forward || {};
  el.innerHTML = `<p class="note">The model's paper portfolio since <b>${esc(P.go_live)}</b>, recorded every evening in an append-only ledger. ${f.closed ? `${f.closed} closed, ${f.wins} won (${upct(f.wins / f.closed)}), average ${pct(f.mean, 2)}.` : "No closed trades yet."}</p>
    <div class="scroll"><table><thead><tr><th class="l">Stock</th><th>Bought</th><th>Price</th><th>Now</th><th>P/L</th><th>s now</th><th>Day</th><th class="l">Do this today</th></tr></thead><tbody>
    ${open.map((e) => `<tr><td class="l"><b>${esc(e.sym)}</b></td><td>${esc(e.entry_date)}</td><td>${usd(e.entry_px)}</td><td>${usd(e.mark)}</td><td class="${cls(e.unrealized)}">${pct(e.unrealized, 2)} <span class="sub">${usd(e.unrealized * perPos())}</span></td><td>${num(e.s_now)}</td><td>${e.session}</td><td class="wrap"><b>${esc(e.action || "")}</b></td></tr>`).join("") || `<tr><td class="l dim" colspan="8">No open positions.</td></tr>`}
    </tbody></table></div>
    ${closed.length ? `<details class="box" style="margin-top:10px"><summary>Closed (${closed.length})</summary><div class="scroll" style="margin-top:8px"><table><thead><tr><th class="l">Stock</th><th>Bought</th><th>Sold</th><th>Why</th><th>Days</th><th>Result</th><th>On ${usd(perPos(), 0)}</th></tr></thead><tbody>
      ${closed.map((e) => `<tr><td class="l">${esc(e.sym)}</td><td>${esc(e.entry_date)}</td><td>${esc(e.exit_date)}</td><td>${esc(e.reason)}</td><td>${e.hold}</td><td class="${cls(e.net)}">${pct(e.net, 2)}</td><td class="${cls(e.net)}">${usd(e.net * perPos())}</td></tr>`).join("")}
    </tbody></table></div></details>` : ""}`;
}

function results() {
  const el = $("#resultsBody");
  if (!S) { el.innerHTML = ""; return; }
  const v = S.recommended || S.best_devval, x = V(v) || {}, B = S.benchmarks, mn = S.market_neutral || {};
  const per = [["holdout", "1998–2005 · untouched"], ["dev", "2006–2016 · build"], ["val", "2017–2020 · choose"], ["test", "2021–2026 · untouched"]];
  const t = x.test || {}, conf = t.excess_ci && t.excess_ci[0] > 0;
  el.innerHTML = `<div class="verdict">
      <p><b>Per trade, 2021–2026:</b> ${upct(t.win_rate)} of ${(t.n || 0).toLocaleString()} trades won, average ${pct(t.mean, 2)} after costs, held ${num(t.avg_hold, 1)} days. Edge over random entries with the same exit: ${pct(t.excess_mean, 2)}, ${conf ? `<span class="up">statistically confirmed</span>` : `<span class="warn">not statistically confirmed</span> (95% interval ${pct(t.excess_ci?.[0], 2)} to ${pct(t.excess_ci?.[1], 2)})`}.</p>
      ${S.diagnostic_market_neutral_close_execution ? `<p><b>Diagnostic</b> (added after the first real run, not used to choose anything): the long-short rule traded at the signal's own close, as in the original paper, had Sharpe ratios of ${[["holdout", "1998–2005"], ["dev", "2006–2016"], ["val", "2017–2020"], ["test", "2021–2026"]].map(([k, l]) => `${l} <b class="${cls(S.diagnostic_market_neutral_close_execution[k]?.sharpe)}">${num(S.diagnostic_market_neutral_close_execution[k]?.sharpe)}</b>`).join(", ")}, versus one day later: ${[["holdout", "1998–2005"], ["dev", "2006–2016"], ["val", "2017–2020"], ["test", "2021–2026"]].map(([k, l]) => `${l} ${num(S.market_neutral?.[k]?.sharpe)}`).join(", ")}.</p>` : ""}
      <p><b>Deflated Sharpe ratio</b> (probability that the return beyond the market is real after trying ${S.n_variants} rules): 2006–2020 ${isNum(S.deflated_sharpe_devval?.dsr) ? upct(S.deflated_sharpe_devval.dsr, 0) : "—"}, 2021–2026 ${isNum(S.deflated_sharpe_test?.dsr) ? upct(S.deflated_sharpe_test.dsr, 0) : "—"} (above 95% would be convincing).</p></div>
    <div class="scroll"><table><thead><tr><th class="l">Period</th><th>Long-only / yr</th><th>Worst drop</th><th>Sharpe</th><th>Long-short signal Sharpe</th><th>SPY / yr</th><th>Worst drop</th><th>SPY trend / yr</th><th>Worst drop</th></tr></thead><tbody>
    ${per.map(([k, l]) => { const p = x.portfolio?.[k] || {}, m = mn[k] || {}, s = B.SPY[k] || {}, tr = B.SPY_TREND[k] || {}; return `<tr class="${k === "test" || k === "holdout" ? "hl" : ""}"><td class="wrap">${l}</td>
      <td class="${cls(p.cagr)}"><b>${pct(p.cagr)}</b></td><td class="down">${pct(p.max_drawdown)}</td><td>${num(p.sharpe)}</td><td class="${cls(m.sharpe)}">${num(m.sharpe)}</td>
      <td class="${cls(s.cagr)}">${pct(s.cagr)}</td><td class="down">${pct(s.max_drawdown)}</td><td class="${cls(tr.cagr)}">${pct(tr.cagr)}</td><td class="down">${pct(tr.max_drawdown)}</td></tr>`; }).join("")}
    </tbody></table></div>`;
  const ds = [];
  const add = (key, label, color, dash) => { const cv = S.curves?.[key]; if (cv) ds.push({ label, data: cv.map((p) => p[1]), borderColor: color, borderDash: dash || [], borderWidth: dash ? 1.2 : 1.8, pointRadius: 0 }); };
  add(v, `Long-only (${S.recommended ? "recommended" : "experimental"})`, "#5eead4");
  add("MARKET_NEUTRAL", "Long-short signal test", "#a78bfa", [3, 3]);
  add("SPY", "SPY buy & hold", "#8b95a3", [5, 4]);
  const go = () => {
    if (!window.Chart) return setTimeout(go, 200);
    chart = new Chart($("#eq"), { type: "line", data: { labels: (S.curves?.SPY || []).map((p) => p[0]), datasets: ds }, options: { maintainAspectRatio: false, animation: false,
      plugins: { legend: { labels: { color: "#cdd4dc", boxWidth: 12 } }, tooltip: { mode: "index", intersect: false } },
      scales: { x: { ticks: { color: "#8b95a3", maxTicksLimit: 12 }, grid: { color: "#1b2129" } }, y: { type: "logarithmic", ticks: { color: "#8b95a3", callback: (q) => (q >= 1e9 ? "$" + Math.round(q / 1e9) + "B" : q >= 1e6 ? "$" + (q / 1e6).toFixed(q >= 1e7 ? 0 : 1) + "M" : "$" + Math.round(q / 1000) + "k") }, grid: { color: "#1b2129" } } } } });
  };
  go();
  const miss = (S.coverage?.stocks_considered || 0) - (S.coverage?.stocks_with_prices || 0);
  $("#eqNote").innerHTML = `$100,000 from 1998, log scale, costs 5 bps per side included. Long-only = up to 10 equal positions, cash otherwise. Long-short = the paper's rule, long and short, dollar-neutral, one day of execution delay (research only; not possible in a $100 account).
    <br><b class="warn">Read the long-only line with care:</b> its lead over SPY comes from owning stocks and from survivorship bias (${miss} former S&P 500 members have no price history, so failed companies are missing). Random entries in the same stocks with the same exit did ${isNum(x.test?.excess_mean) && x.test.excess_mean < 0 ? "better" : "about as well"} (edge per trade ${pct(x.test?.excess_mean, 2)} in 2021–2026). The long-short line is the honest test of the signal.`;
}

function how() {
  $("#howBody").innerHTML = `<div class="steps">
    <div><b>Find hidden forces (PCA)</b>From the last 252 days of returns of ~500 S&P 500 stocks, extract the 15 strongest common patterns ("eigenportfolios"): the market, sectors, styles.</div>
    <div><b>Strip them out</b>For each stock, regress its last 60 days of returns on those 15 factors: R = α + Σ βⱼFⱼ + ε. The leftover ε is the stock's own move.</div>
    <div><b>Model the leftovers (OU)</b>Add up ε into a level X and fit dX = κ(m − X)dt + σdW. κ is how fast it snaps back; half-life = ln 2 / κ. Slow ones (over 30 days) are ignored.</div>
    <div><b>Score the stretch</b>s = −(m − m̄) / σ_eq: how many "normal ranges" the stock sits below its equilibrium. Very negative = unusually cheap relative to its own behaviour.</div>
    <div><b>Trade the snap-back</b>Buy when s is below the buy line; sell when it recovers. Every rule was frozen first and judged on untouched years against random entries.</div></div>
    <div class="calc"><b>Half-life calculator.</b> Mispricing <input id="g" type="number" value="8" step="1">% · reversion speed κ per day <input id="k" type="number" value="0.20" step="0.05">.
      Half-life <b id="hl"></b> days; share of the gap expected to close within 10 days <b id="c10"></b> (if the OU model holds, which it often does not).</div>`;
  const upd = () => { const k = +$("#k").value || 0.0001, g = +$("#g").value || 0; $("#hl").textContent = (Math.log(2) / k).toFixed(1); $("#c10").textContent = `${((1 - Math.exp(-k * 10)) * 100).toFixed(1)}% (≈ ${(g * (1 - Math.exp(-k * 10))).toFixed(1)} points of ${g}%)`; };
  ["#g", "#k"].forEach((s) => $(s).addEventListener("input", upd));
  upd();
}

function details() {
  if (!S) { $("#detailsBody").innerHTML = ""; return; }
  const rows = [...S.variants].sort((a, b) => (b.portfolio?.devval?.sharpe ?? -9) - (a.portfolio?.devval?.sharpe ?? -9));
  $("#detailsBody").innerHTML = `<details class="box"><summary>All ${S.n_variants} rules tested</summary><p class="note">Chosen on 2006–2020 only. "Edge" = return beyond random entries on the same day with the same exit; "Holm p" corrects for testing ${S.n_variants} rules.</p>
    <div class="scroll"><table><thead><tr><th class="l">Rule</th><th>Trades 06–16</th><th>Win 06–20</th><th>Edge 06–16</th><th>Holm p</th><th>Sharpe 06–20</th><th>Worst drop 06–20</th><th>CAGR 21–26</th><th>CAGR 98–05</th></tr></thead><tbody>
    ${rows.map((x) => `<tr class="${x.variant === (S.recommended || S.best_devval) ? "hl" : ""}"><td class="l">${esc(ruleText(x.variant))}</td><td>${(x.dev?.n || 0).toLocaleString()}</td><td>${upct(x.devval?.win_rate)}</td><td class="${cls(x.dev?.excess_mean)}">${pct(x.dev?.excess_mean, 2)}</td><td>${num(x.p_dev_holm, 3)}</td><td>${num(x.portfolio?.devval?.sharpe)}</td><td class="down">${pct(x.portfolio?.devval?.max_drawdown)}</td><td class="${cls(x.portfolio?.test?.cagr)}">${pct(x.portfolio?.test?.cagr)}</td><td class="${cls(x.portfolio?.holdout?.cagr)}">${pct(x.portfolio?.holdout?.cagr)}</td></tr>`).join("")}
    </tbody></table></div></details>
    <details class="box"><summary>Small-account notes and limits</summary><div class="note" style="max-width:none"><ul>${(C?.small_account?.notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}${(C?.known_limits || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
      <p class="sub">Research ${esc(S.generated)} · config ${esc(S.config_version)} (sha ${esc(S.config_sha256_16)}) · code ${esc(S.code_commit)} · <a href="../config/asae_v1.json">frozen rules</a> · runtime ${S.runtime_s}s</p></div></details>`;
}

main();
