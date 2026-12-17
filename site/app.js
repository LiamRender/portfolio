"use strict";

let D = null;

// ---------------------------------------------------------------- formatting
const isNum = (x) => typeof x === "number" && isFinite(x);
const pct = (x, d = 1, sign = true) => (isNum(x) ? `${sign && x > 0 ? "+" : ""}${(x * 100).toFixed(d)}%` : "—");
const num = (x, d = 2) => (isNum(x) ? (Math.abs(x) < 0.5 * 10 ** -d ? 0 : x).toFixed(d) : "—");  // no "-0.00"
const money = (x) => (isNum(x) ? (x >= 100 ? x.toFixed(0) : x >= 10 ? x.toFixed(2) : x.toFixed(2)) : "—");
const usd = (x, d = 0) => (isNum(x) ? (x < 0 ? "−$" : "$") + Math.abs(x).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—");
const cls = (x) => (isNum(x) ? (x > 0 ? "gain" : x < 0 ? "loss" : "") : "");
const fmtDate = (s) => (s ? new Date(s + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) : "—");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const $ = (sel) => document.querySelector(sel);
const css = (name) => getComputedStyle($(".viz-root")).getPropertyValue(name).trim();

function md(src) {
  // Small, safe markdown subset for thesis files: headings, lists, bold/italic, links, paragraphs.
  const inline = (t) => esc(t)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\*(.+?)\*/g, "<i>$1</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  const out = []; let list = false;
  for (const line of src.split(/\r?\n/)) {
    const h = line.match(/^(#{1,4})\s+(.*)/), li = line.match(/^\s*[-*]\s+(.*)/);
    if (!li && list) { out.push("</ul>"); list = false; }
    if (h) out.push(`<h${Math.min(h[1].length + 2, 5)}>${inline(h[2])}</h${Math.min(h[1].length + 2, 5)}>`);
    else if (li) { if (!list) { out.push("<ul>"); list = true; } out.push(`<li>${inline(li[1])}</li>`); }
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  if (list) out.push("</ul>");
  return out.join("");
}

// ---------------------------------------------------------------- plotly helpers
function baseLayout(extra = {}) {
  const text = css("--text-primary"), sub = css("--text-secondary"), grid = css("--grid");
  return Object.assign({
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: "system-ui, -apple-system, Segoe UI, Roboto, sans-serif", size: 12, color: text },
    margin: { l: 48, r: 16, t: 8, b: 32 },
    xaxis: { gridcolor: grid, linecolor: grid, tickfont: { color: sub }, zeroline: false, showspikes: true, spikemode: "across", spikethickness: 1, spikecolor: sub, spikedash: "dot" },
    yaxis: { gridcolor: grid, linecolor: grid, tickfont: { color: sub }, zerolinecolor: sub, zerolinewidth: 1 },
    hovermode: "x unified",
    hoverlabel: { bgcolor: css("--surface-1"), bordercolor: grid, font: { color: text } },
    legend: { orientation: "h", x: 0, y: 1.08, font: { color: sub } },
    showlegend: true,
  }, extra);
}
const PLOT_CFG = { displayModeBar: false, responsive: true };

// ---------------------------------------------------------------- sections
function header() {
  const p = D.profile || {};
  if (p.name) { $("#name").textContent = p.name; document.title = `${p.name} · Portfolio`; }
  $("#headline").textContent = p.headline || "";
  $("#goal").textContent = p.goal || "";
  const links = Object.entries(p.links || {}).filter(([, v]) => v);
  const LABEL = { linkedin: "LinkedIn", github: "GitHub", resume: "Résumé" };
  $("#links").innerHTML = links.map(([k, v]) => `<a href="${esc(v)}" target="_blank" rel="noopener">${esc(LABEL[k] || k[0].toUpperCase() + k.slice(1))}</a>`).join("");
  $("#asof").innerHTML = `Prices as of <b>${fmtDate(D.as_of)}</b><br>Inception ${fmtDate(D.inception)}`;
  document.querySelectorAll(".bench-name").forEach((e) => (e.textContent = D.settings.benchmark));
  document.querySelectorAll(".sbench-name").forEach((e) => (e.textContent = D.settings.sector_benchmark));
  $("#sbench-full").textContent = D.settings.sector_benchmark_name;
  $("#ls-sectors").textContent = D.settings.life_science_sectors.join(", ");
  document.querySelectorAll(".start-nav").forEach((e) => (e.textContent = usd(D.settings.start_nav)));
  $("#rf-src").textContent = D.settings.rf_source;
  $("#min-ann").textContent = D.settings.min_days_to_annualize;
  $("#beta-wk").textContent = D.settings.beta_weeks;
  $("#rb-days").textContent = D.settings.rolling_beta_days;
  $("#generated").textContent = D.generated_at;
  $("#warnings").innerHTML = D.warnings.map((w) => `<li>${esc(w)}</li>`).join("") || "<li>None.</li>";
}

function kpis() {
  const s = D.stats, b = D.settings.benchmark, sb = D.settings.sector_benchmark;
  const sl = (g) => (D.sleeves || []).find((r) => r.group === g);
  const bio = sl(D.settings.life_science_label), oth = sl(D.settings.other_label), adj = s.bench_adjusted_alpha;
  const since = new Date(D.inception + "T00:00:00").toLocaleDateString("en-US", { month: "short", year: "numeric" });
  // Headline tiles: what a reader needs in 30 seconds.
  const tiles = [
    ["Portfolio value", usd(s.nav), `${pct(s.total_return)} since ${since}<br>${b} ${pct(s.bench_total_return)} · ${sb} ${pct(s.sector_bench.total_return)}`],
    ["Annualized return", pct(s.cagr), `${b} ${pct(s.bench_cagr)} · ${sb} ${pct(s.sector_bench.cagr)}`],
    [`Alpha vs ${b}`, pct(s.alpha_annual) + "/yr", `Jensen's alpha · beta ${num(s.beta)}`],
    ["Benchmark-adj. alpha", pct(adj.alpha_annual) + "/yr", `each sleeve vs its own index · t ${num(adj.alpha_t)}`],
    ["Sharpe ratio", num(s.sharpe), `${b} ${num(s.bench_sharpe)} · ${sb} ${num(s.sector_bench.sharpe)}`],
    ["Max drawdown", pct(s.max_drawdown), `${b} ${pct(s.bench_max_drawdown)} · ${sb} ${pct(s.sector_bench.max_drawdown)}`],
  ];
  $("#kpis").innerHTML = tiles.map(([l, v, c]) => `<div class="kpi"><div class="label">${l}</div><div class="value">${v}</div><div class="ctx">${c}</div></div>`).join("");
  // Supporting strip: risk and the alpha breakdown behind the benchmark-adjusted figure.
  const perGross = (r, idx) => (r && r.avg_gross ? ` (≈${pct(r[idx].alpha_annual / r.avg_gross, 0)} per $ of its gross)` : "");
  const strip = [
    [`Beta vs ${b}`, num(s.beta), `realized · current ${num(s.exante_beta)}`, ""],
    [`Beta vs ${sb}`, num(s.sector_bench.beta), `realized`, ""],
    [`Biotech alpha vs ${sb}`, pct(bio?.[sb].alpha_annual) + "/yr", `t ${num(bio?.[sb].alpha_t)} · β ${num(bio?.[sb].beta)}`,
      `Biotech sleeve's alpha in portfolio terms (per $ of the whole book)${perGross(bio, sb)}`],
    [`Other-sector alpha vs ${b}`, pct(oth?.[b].alpha_annual) + "/yr", `t ${num(oth?.[b].alpha_t)} · β ${num(oth?.[b].beta)}`,
      `Other-sector sleeve's alpha in portfolio terms (per $ of the whole book)${perGross(oth, b)}`],
    ["Hit rate", pct(s.win_rate, 0, false), `${s.closed_count} closed · win/loss ${num(s.win_loss_ratio, 1)}×`, ""],
    ["Net / gross", `${pct(s.net_exposure, 0, false)} / ${pct(s.gross_exposure, 0, false)}`, `${s.positions_open} positions · ${pct(s.cash_weight, 0, false)} cash`, ""],
  ];
  $("#kpi-strip").innerHTML = strip.map(([l, v, c, tip]) => `<div class="item"${tip ? ` title="${esc(tip)}"` : ""}><div class="label">${l}</div><div class="value">${v}</div><div class="ctx">${c}</div></div>`).join("");
}

let mainView = "growth";
function mainChart() {
  const s = D.series, b = D.settings.benchmark;
  const port = { name: "Portfolio", line: { color: css("--series-1"), width: 2 } };
  const bench = { name: b, line: { color: css("--series-2"), width: 2 } };
  const sbench = { name: D.settings.sector_benchmark, line: { color: css("--series-3"), width: 1.5 } };
  let traces, yaxis;
  if (mainView === "growth") {
    traces = [
      { ...port, x: s.dates, y: s.portfolio, type: "scatter", mode: "lines", hovertemplate: "$%{y:,.0f}<extra></extra>" },
      { ...bench, x: s.dates, y: s.benchmark, type: "scatter", mode: "lines", hovertemplate: "$%{y:,.0f}<extra></extra>" },
      { ...sbench, x: s.dates, y: s.sector_benchmark, type: "scatter", mode: "lines", hovertemplate: "$%{y:,.0f}<extra></extra>" },
    ];
    yaxis = { ...baseLayout().yaxis, tickprefix: "$", tickformat: ",.0f" };
  } else {
    traces = [
      { ...port, x: s.dates, y: s.drawdown, type: "scatter", mode: "lines", hovertemplate: "%{y:.1%}<extra></extra>" },
      { ...bench, x: s.dates, y: s.benchmark_drawdown, type: "scatter", mode: "lines", hovertemplate: "%{y:.1%}<extra></extra>" },
      { ...sbench, x: s.dates, y: s.sector_benchmark_drawdown, type: "scatter", mode: "lines", hovertemplate: "%{y:.1%}<extra></extra>" },
    ];
    yaxis = { ...baseLayout().yaxis, tickformat: ".0%" };
  }
  Plotly.react("chart-main", traces, baseLayout({ yaxis }), PLOT_CFG);
}

function monthly() {
  const rows = D.monthly;
  const c = (x) => (isNum(x) ? (x > 0 ? "cell-gain" : x < 0 ? "cell-loss" : "") : "");
  $("#monthly").innerHTML = `<div class="table-wrap"><table class="data compact"><thead><tr><th>Month</th><th class="num">Portfolio</th><th class="num">${D.settings.benchmark}</th><th class="num">Active</th></tr></thead><tbody>` +
    rows.map((r) => { const a = r.portfolio - r.benchmark; return `<tr><td>${r.month}</td><td class="num ${c(r.portfolio)}">${pct(r.portfolio)}</td><td class="num ${c(r.benchmark)}">${pct(r.benchmark)}</td><td class="num ${c(a)}">${pct(a)}</td></tr>`; }).join("") +
    "</tbody></table></div>";
}

// Generic sortable table. cols: {key, label, num?, fmt?(row) -> html, sort?(row) -> value, cls?(row)}
// group(row) -> key: rows sharing a key (the legs of a pair trade) stay together, in the place of the
// first one, under any sort; they get the classes grp, grp-first and grp-last.
function table(el, cols, rows, onClick, foot = "", rowCls = null, group = null) {
  let sortKey = null, dir = -1;
  const render = () => {
    let data = [...rows];
    if (sortKey) {
      const c = cols.find((c) => c.key === sortKey);
      const v = (r) => (c.sort ? c.sort(r) : r[c.key]);
      data.sort((a, b) => { const x = v(a), y = v(b); if (x == null) return 1; if (y == null) return -1; return (x > y ? 1 : x < y ? -1 : 0) * dir; });
    }
    const gcls = new Map();
    if (group) {
      const seen = new Set(), out = [];
      for (const r of data) {
        const k = group(r);
        if (k == null) { out.push(r); continue; }
        if (seen.has(k)) continue;
        seen.add(k);
        const members = data.filter((x) => group(x) === k).sort((a, b) => (b.is_pair ? 1 : 0) - (a.is_pair ? 1 : 0));
        members.forEach((m, i) => gcls.set(m, `grp${i === 0 ? " grp-first" : ""}${i === members.length - 1 ? " grp-last" : ""}`));
        out.push(...members);
      }
      data = out;
    }
    el.innerHTML = `<thead><tr>${cols.map((c) => `<th class="${c.num ? "num" : ""}" data-k="${c.key}" ${c.key === sortKey ? `aria-sort="${dir > 0 ? "ascending" : "descending"}"` : ""}>${c.label}</th>`).join("")}</tr></thead>` +
      `<tbody>${data.map((r, i) => `<tr data-i="${rows.indexOf(r)}" class="${onClick ? "clickable" : ""} ${rowCls ? rowCls(r) : ""} ${gcls.get(r) || ""}">${cols.map((c) => `<td class="${c.num ? "num" : ""} ${c.cls ? c.cls(r) : ""}">${c.fmt ? c.fmt(r) : esc(r[c.key])}</td>`).join("")}</tr>`).join("")}</tbody>` + foot;
    el.querySelectorAll("th").forEach((th) => th.addEventListener("click", () => {
      const k = th.dataset.k; dir = sortKey === k ? -dir : -1; sortKey = k; render();
    }));
    if (onClick) el.querySelectorAll("tbody tr").forEach((tr) => tr.addEventListener("click", () => onClick(rows[+tr.dataset.i])));
  };
  render();
}

const SIDE = { LONG: "Long", SHORT: "Short", PAIR: "Pair" };
const dirTag = (r) => `<span class="tag ${r.direction.toLowerCase()}">${SIDE[r.direction] || r.direction}</span>`;
const pairOf = (r) => (r.pair ? `${r.pair.name}|${r.open_date}` : null);
// Every individual position, including the legs inside pair trades.
const allTrades = () => [...D.open_positions, ...D.closed_trades].flatMap((r) => (r.is_pair ? r.legs : [r]));
// A pair trade is one row (it counts once); its legs follow it, indented, so each side's result shows.
const withLegs = (rows) => rows.flatMap((r) => (r.is_pair ? [r, ...r.legs.map((l) => ({ ...l, is_leg: true }))] : [r]));
const tickCell = (r) => r.is_pair
  ? `<span class="tick">${esc(r.ticker)}</span><span class="tname">${esc(r.name || "")}</span>` +
    `<span class="pair-badge">Counted as one trade</span>`
  : `${r.is_leg ? '<span class="leg-mark">↳</span>' : ""}<span class="tick">${esc(r.ticker)}</span>${r.interpolated ? ' <span class="flag" title="Part of the price history was interpolated">≈</span>' : ""}` +
    `<span class="tname">${esc(r.name || "")}${r.is_leg ? ` · ${r.direction === "SHORT" ? "short" : "long"} leg` : ""}</span>`;
const openTrade = (r) => detail(r.is_pair ? r.legs[0] : r);
const clip = (s, n = 160) => (s.length > n ? s.slice(0, n).replace(/\s+\S*$/, "") + "…" : s);
const noteCell = (s) => (s ? clip(esc(s)) : '<span class="muted">—</span>');
const dateCell = (s) => `<span class="nowrap">${fmtDate(s)}</span>`;

function openBook() {
  const rows = D.open_positions;
  const s = D.stats;
  $("#book-summary").textContent = `${rows.length} positions · long ${pct(s.long_exposure, 0, false)} · short ${pct(-s.short_exposure, 0, false)} · cash ${pct(s.cash_weight, 1, false)} · current beta ${num(s.exante_beta)}`;
  table($("#t-open"), [
    { key: "ticker", label: "Ticker", fmt: tickCell },
    { key: "direction", label: "Side", fmt: dirTag },
    { key: "sector", label: "Sector" },
    { key: "open_date", label: "Opened", fmt: (r) => dateCell(r.open_date) },
    { key: "weight_now", label: "Weight", num: true, fmt: (r) => pct(r.weight_now, 1, false) },
    { key: "value_now", label: "Value", num: true, fmt: (r) => usd(r.value_now) },
    { key: "entry_price", label: "Entry", num: true, fmt: (r) => money(r.entry_price) },
    { key: "current_price", label: "Last", num: true, fmt: (r) => money(r.current_price) },
    { key: "ret", label: "Return", num: true, fmt: (r) => pct(r.ret), cls: (r) => cls(r.ret) },
    { key: "alpha", label: "Alpha", num: true, fmt: (r) => pct(r.alpha), cls: (r) => cls(r.alpha) },
    { key: "position_beta", label: "Beta", num: true, fmt: (r) => `<span title="Stock beta ${num(r.beta_now)}${r.direction === "SHORT" ? ", negative because the position is short" : ""}">${num(r.position_beta)}</span>` },
    { key: "note", label: "Latest note", fmt: (r) => noteCell(r.latest_note), cls: () => "note", sort: (r) => r.ticker },
  ], withLegs(rows), openTrade,
  `<tfoot><tr><td><span class="tick">Cash</span><span class="tname">earns the T-bill rate</span></td><td></td><td></td><td></td>` +
  `<td class="num">${pct(s.cash_weight, 1, false)}</td><td class="num">${usd(s.cash_value)}</td><td colspan="6"></td></tr>` +
  `<tr class="total"><td>Total</td><td></td><td></td><td></td><td class="num">100.0%</td><td class="num">${usd(s.nav)}</td><td colspan="6"></td></tr></tfoot>`,
  (r) => (r.is_leg ? "leg" : r.is_pair ? "pair-head" : ""), pairOf);
}

function closedTrades() {
  const rows = D.closed_trades, s = D.stats;
  $("#closed-summary").textContent = `${rows.length} trades${rows.some((r) => r.is_pair) ? " (a pair counts as one)" : ""} · ${pct(s.win_rate, 0, false)} profitable · ${pct(s.alpha_win_rate, 0, false)} positive alpha · longs ${pct(s.long_win_rate, 0, false)}, shorts ${pct(s.short_win_rate, 0, false)}`;
  table($("#t-closed"), [
    { key: "ticker", label: "Ticker", fmt: tickCell },
    { key: "direction", label: "Side", fmt: dirTag },
    { key: "open_date", label: "Opened", fmt: (r) => dateCell(r.open_date) },
    { key: "close_date", label: "Closed", fmt: (r) => dateCell(r.close_date) },
    { key: "days", label: "Days", num: true, fmt: (r) => r.days },
    { key: "entry_price", label: "Entry", num: true, fmt: (r) => money(r.entry_price) },
    { key: "exit_price", label: "Exit", num: true, fmt: (r) => money(r.exit_price) },
    { key: "ret", label: "Return", num: true, fmt: (r) => pct(r.ret), cls: (r) => cls(r.ret) },
    { key: "ann_ret", label: "Ann.", num: true, fmt: (r) => pct(r.ann_ret, 0) },
    { key: "alpha", label: "Alpha", num: true, fmt: (r) => pct(r.alpha), cls: (r) => cls(r.alpha) },
    { key: "contribution", label: "Contrib.", num: true, fmt: (r) => pct(r.contribution), cls: (r) => cls(r.contribution) },
    { key: "note", label: "Exit rationale", fmt: (r) => noteCell(r.exit_note), cls: () => "note", sort: (r) => r.ticker },
  ], withLegs(rows), openTrade, "", (r) => (r.is_leg ? "leg" : r.is_pair ? "pair-head" : ""), pairOf);
}

function groupTables() {
  const sb = D.settings.sector_benchmark, b = D.settings.benchmark;
  const pick = (r) => `<span class="tick">${esc(r.ticker)}</span> <span class="flag">${(SIDE[r.direction] || "").toLowerCase()}</span> <span class="${cls(r.ret)}">${pct(r.ret, 0)}</span>`;
  const cols = [
    { key: "group", label: "Group", fmt: (r) => r.group === "All" ? "All positions" : esc(r.group) },
    { key: "count", label: "Trades", num: true, fmt: (r) => `${r.count} <span class="flag">${r.longs}L / ${r.shorts}S${r.pairs ? ` / ${r.pairs}P` : ""}</span>` },
    { key: "win_rate", label: "Hit rate", num: true, fmt: (r) => `${pct(r.win_rate, 0, false)}${(r.longs && r.shorts) ? ` <span class="flag">L ${pct(r.long_win_rate, 0, false)} · S ${pct(r.short_win_rate, 0, false)}</span>` : ""}` },
    { key: "avg_ret", label: "Avg return", num: true, fmt: (r) => pct(r.avg_ret), cls: (r) => cls(r.avg_ret) },
    { key: "median_ret", label: "Median", num: true, fmt: (r) => pct(r.median_ret), cls: (r) => cls(r.median_ret) },
    { key: "avg_alpha", label: `Avg alpha vs ${b}`, num: true, fmt: (r) => pct(r.avg_alpha), cls: (r) => cls(r.avg_alpha) },
    { key: "avg_sector_alpha", label: `Avg alpha vs ${sb}`, num: true, fmt: (r) => pct(r.avg_sector_alpha), cls: (r) => cls(r.avg_sector_alpha) },
    { key: "contribution", label: "Contrib.", num: true, fmt: (r) => pct(r.contribution), cls: (r) => cls(r.contribution) },
    { key: "best", label: "Best", fmt: (r) => pick(r.best), sort: (r) => r.best.ret },
    { key: "worst", label: "Worst", fmt: (r) => pick(r.worst), sort: (r) => r.worst.ret },
  ];
  for (const [status, id] of [["CLOSED", "#t-groups-closed"], ["OPEN", "#t-groups-open"]]) {
    const rows = D.groups.filter((r) => r.status === status);
    if (!rows.length) { $(id).innerHTML = '<tbody><tr><td class="note">None yet.</td></tr></tbody>'; continue; }
    table($(id), cols, rows, null, "", (r) => (r.group === "All" ? "total" : ""));
  }
  $("#groups-note").textContent = `Averages weight every position equally; contribution is each group's dollar P&L as a share of the starting value. ` +
    `Alpha is beta-adjusted (CAPM): vs ${b} with the stock's beta to ${b}; vs ${sb} (biotech names only) with its beta to ${sb}, so a short is credited for what it made beyond its ${sb} exposure, not for simply beating the index.`;

  // Each sleeve against its natural benchmark: biotech vs XBI, everything else vs SPY; then the two combined.
  const own = [[D.settings.life_science_label, sb], [D.settings.other_label, b]];
  const adj = D.stats.bench_adjusted_alpha;
  $("#sleeve-vs").innerHTML = own.map(([g, idx]) => {
    const r = D.sleeves.find((x) => x.group === g);
    if (!r) return "";
    const x = r[idx];
    return `<div class="kpi"><div class="label">${esc(g)} vs ${idx}</div>` +
      `<div class="value ${cls(x.alpha_annual)}">${pct(x.alpha_annual)}/yr</div>` +
      `<div class="ctx">share of portfolio alpha · t-stat ${num(x.alpha_t)} · beta ${num(x.beta)} to ${idx}<br>` +
      `≈${pct(x.alpha_annual / r.avg_gross, 0)}/yr per $ of the sleeve's gross exposure<br>` +
      `avg ${pct(r.avg_net, 0)} net, ${pct(r.avg_gross, 0, false)} gross · contribution ${pct(r.contribution)}</div></div>`;
  }).join("") + `<div class="kpi"><div class="label">Whole book, benchmark-adjusted</div>` +
    `<div class="value ${cls(adj.alpha_annual)}">${pct(adj.alpha_annual)}/yr</div>` +
    `<div class="ctx">sum of the two sleeve alphas · t-stat ${num(adj.alpha_t)}<br>vs ${pct(D.stats.alpha_annual)}/yr with the whole book on ${b} alone</div></div>`;

  const S = D.sleeves, ab = (x) => `${pct(x.alpha_annual)}<span class="flag"> t ${num(x.alpha_t, 1)}</span>`;
  table($("#t-sleeves"), [
    { key: "group", label: "Sleeve", fmt: (r) => esc(r.group) },
    { key: "avg_net", label: "Avg net", num: true, fmt: (r) => pct(r.avg_net, 0) },
    { key: "avg_gross", label: "Avg gross", num: true, fmt: (r) => pct(r.avg_gross, 0, false) },
    { key: "contribution", label: "Contrib.", num: true, fmt: (r) => pct(r.contribution), cls: (r) => cls(r.contribution) },
    { key: "bs", label: `β vs ${b}`, num: true, fmt: (r) => num(r[b].beta), sort: (r) => r[b].beta },
    { key: "as", label: `α vs ${b} /yr`, num: true, fmt: (r) => ab(r[b]), cls: (r) => cls(r[b].alpha_annual), sort: (r) => r[b].alpha_annual },
    { key: "bx", label: `β vs ${sb}`, num: true, fmt: (r) => num(r[sb].beta), sort: (r) => r[sb].beta },
    { key: "ax", label: `α vs ${sb} /yr`, num: true, fmt: (r) => ab(r[sb]), cls: (r) => cls(r[sb].alpha_annual), sort: (r) => r[sb].alpha_annual },
  ], S, null, "", (r) => (r.group === "Whole book" ? "total" : ""));
  const bio = S.find((r) => r.group === D.settings.life_science_label);
  $("#sleeves-note").textContent = `Regression of each sleeve's daily P&L (share of portfolio value, net of financing at the T-bill rate) on the index's daily excess return. ` +
    `The biotech sleeve averaged ${pct(bio?.avg_net, 0)} net on ${pct(bio?.avg_gross, 0, false)} gross with a ${sb} beta of ${num(bio?.[sb].beta)}, against ${sb}'s 1.00, ` +
    `so comparing its return with ${sb}'s (${pct(D.stats.sector_bench.total_return)} over the record) would mostly measure exposure. The alpha column removes that exposure. ` +
    `Exposures, contributions, alphas and betas are all in portfolio terms over the whole record, so the sleeves add up to the whole book.`;
}

const until = (r) => {
  const span = (n) => (n < 60 ? `${n}d` : `~${Math.round(n / 30.4)} mo`);
  if (r.exact) return r.days < 0 ? `${-r.days}d ago` : r.days === 0 ? "today" : `in ${span(r.days)}`;
  return r.days_end < 0 ? "window passed" : `by ${span(r.days_end)}`;  // guided window: latest it should land
};

function catalysts() {
  if (!D.catalysts.length) { $("#t-cat").innerHTML = '<tbody><tr><td class="note">No upcoming catalysts recorded.</td></tr></tbody>'; return; }
  table($("#t-cat"), [
    { key: "end", label: "When", fmt: (r) => `<b class="nowrap">${esc(r.when)}</b><span class="tname">${r.exact ? until(r) : `guided · ${until(r)}`}</span>`, sort: (r) => r.end },
    { key: "ticker", label: "Ticker", fmt: (r) => `<span class="tick">${esc(r.ticker)}</span><span class="tname">${esc(r.name || "")}</span>` },
    { key: "weight", label: "Weight", num: true, fmt: (r) => pct(r.weight, 1, false) },
    { key: "type", label: "Type", fmt: (r) => `<span class="tag">${esc(r.type)}</span>` },
    { key: "event", label: "Event" },
    { key: "note", label: "Notes", cls: () => "note" },
  ], D.catalysts, (r) => detail(D.open_positions.find((p) => p.ticker === r.ticker) || { ticker: r.ticker }));
}

function riskCharts() {
  // Contribution by position: horizontal bars, diverging gain/loss, sorted.
  const all = [...D.open_positions, ...D.closed_trades].sort((a, b) => a.contribution - b.contribution);
  // A ticker traded more than once gets one bar per trade, labeled with the year it opened.
  const count = all.reduce((m, r) => m.set(r.ticker, (m.get(r.ticker) || 0) + 1), new Map());
  const label = (r) => (count.get(r.ticker) > 1 ? `${r.ticker} (${new Date(r.open_date + "T00:00:00").toLocaleDateString("en-US", { month: "short", year: "2-digit" })})` : r.ticker);
  Plotly.react("chart-contrib", [{
    type: "bar", orientation: "h", y: all.map(label), x: all.map((r) => r.contribution),
    marker: { color: all.map((r) => (r.contribution >= 0 ? css("--pos") : css("--neg"))), line: { color: css("--surface-1"), width: 1 } },
    customdata: all.map((r) => [r.direction, r.status]),
    hovertemplate: "<b>%{y}</b> %{customdata[0]} (%{customdata[1]})<br>%{x:+.2%} of starting value<extra></extra>",
  }], baseLayout({ showlegend: false, hovermode: "closest", margin: { l: 80, r: 16, t: 8, b: 32 },
    xaxis: { ...baseLayout().xaxis, tickformat: ".0%", showspikes: false }, yaxis: { ...baseLayout().yaxis, automargin: true }, bargap: 0.25 }), PLOT_CFG);

  const s = D.series;
  Plotly.react("chart-exposure", [
    { name: "Long", x: s.dates, y: s.long, type: "scatter", mode: "lines", fill: "tozeroy", line: { color: css("--series-1"), width: 2 }, hovertemplate: "%{y:.0%}<extra></extra>" },
    { name: "Short", x: s.dates, y: s.short, type: "scatter", mode: "lines", fill: "tozeroy", line: { color: css("--series-2"), width: 2 }, hovertemplate: "%{y:.0%}<extra></extra>" },
    { name: "Cash", x: s.dates, y: s.cash, type: "scatter", mode: "lines", line: { color: css("--text-secondary"), width: 1.5, dash: "dot" }, hovertemplate: "%{y:.0%}<extra></extra>" },
  ], baseLayout({ yaxis: { ...baseLayout().yaxis, tickformat: ".0%" } }), PLOT_CFG);

  Plotly.react("chart-beta", [
    { name: "Rolling beta", x: s.rolling_beta_dates, y: s.rolling_beta, type: "scatter", mode: "lines", line: { color: css("--series-1"), width: 2 }, hovertemplate: "%{y:.2f}<extra></extra>" },
  ], baseLayout({ showlegend: false }), PLOT_CFG);

  attrChart();

  const sec = [...D.sectors].reverse();
  Plotly.react("chart-sector", [
    { name: "Long", type: "bar", orientation: "h", y: sec.map((r) => r.sector), x: sec.map((r) => r.long), marker: { color: css("--series-1") }, hovertemplate: "%{x:.1%}<extra>Long</extra>" },
    { name: "Short", type: "bar", orientation: "h", y: sec.map((r) => r.sector), x: sec.map((r) => r.short), marker: { color: css("--series-2") }, hovertemplate: "%{x:.1%}<extra>Short</extra>" },
  ], baseLayout({ barmode: "relative", hovermode: "y unified", margin: { l: 150, r: 16, t: 36, b: 32 }, bargap: 0.35,
    legend: { ...baseLayout().legend, y: 1.02, yanchor: "bottom" },
    xaxis: { ...baseLayout().xaxis, tickformat: ".0%", showspikes: false } }), PLOT_CFG);

  const st = D.stats, b = D.settings.benchmark, sb = D.settings.sector_benchmark, xb = st.sector_bench;
  const rows = [
    ["", "Portfolio", b, sb],
    ["Total return", pct(st.total_return), pct(st.bench_total_return), pct(xb.total_return)],
    ["Annualized return", pct(st.cagr), pct(st.bench_cagr), pct(xb.cagr)],
    ["Volatility (ann.)", pct(st.volatility, 1, false), pct(st.bench_volatility, 1, false), pct(xb.volatility, 1, false)],
    ["Sharpe", num(st.sharpe), num(st.bench_sharpe), num(xb.sharpe)],
    ["Max drawdown", pct(st.max_drawdown), pct(st.bench_max_drawdown), pct(xb.max_drawdown)],
    ["Beta (realized)", num(st.beta), "1.00", "—"],
    ["Beta (current book)", num(st.exante_beta), "1.00", "—"],
    ["Jensen's alpha (ann.)", `${pct(st.alpha_annual)} (t ${num(st.alpha_t)})`, "—", "—"],
    [`Benchmark-adjusted alpha<span class="tname">biotech vs ${sb}, other vs ${b}</span>`, `${pct(st.bench_adjusted_alpha.alpha_annual)} (t ${num(st.bench_adjusted_alpha.alpha_t)})`, "—", "—"],
    [`Beta / alpha vs ${sb} (realized)`, `${num(xb.beta)} / ${pct(xb.alpha_annual)} (t ${num(xb.alpha_t)})`, "—", "1.00"],
    ["Correlation / R²", `${num(st.correlation)} / ${num(st.r2)}`, "—"],
    ["Tracking error", pct(st.tracking_error, 1, false), "—"],
    ["Information ratio", num(st.information_ratio), "—"],
    ["Up / down capture", `${num(st.up_capture)} / ${num(st.down_capture)}`, "—"],
    ["Contribution: long / short / cash", `${pct(st.contribution_long)} / ${pct(st.contribution_short)} / ${pct(st.contribution_cash)}`, "—"],
    [`Short borrow fees paid<span class="tname">included in short contribution</span>`, pct(st.contribution_borrow), "—"],
    ["Avg win / avg loss", `${pct(st.avg_win)} / ${pct(st.avg_loss)}`, "—"],
    ["Median holding period", `${num(st.median_days_held, 0)} days`, "—"],
  ];
  rows.slice(1).forEach((r) => { while (r.length < 4) r.push("—"); });
  $("#t-risk").innerHTML = `<thead><tr>${rows[0].map((h, i) => `<th class="${i ? "num" : ""}">${h}</th>`).join("")}</tr></thead><tbody>` +
    rows.slice(1).map((r) => `<tr>${r.map((c, i) => `<td class="${i ? "num nowrap" : ""}">${c}</td>`).join("")}</tr>`).join("") + "</tbody>";
  Plotly.Plots.resize("chart-sector");  // the stats table sets the card height the chart fills
}

let attrView = "side";
function attrChart() {
  const A = D.attribution, groups = A[attrView], names = Object.keys(groups);
  // Fixed slots: the two main groups take series 1 and 2; Cash / Other are recessive dotted gray.
  // Long/Short keep the site-wide colors (long = series 1, short = series 2).
  const main = names.filter((n) => n !== "Cash" && n !== "Other");
  const slot = (n) => (n === "Long" ? 0 : n === "Short" ? 1 : main.indexOf(n));
  const style = (n) => (n === "Cash" || n === "Other")
    ? { color: css("--text-secondary"), width: 1.5, dash: n === "Cash" ? "dot" : "dash" }
    : { color: css(slot(n) === 0 ? "--series-1" : "--series-2"), width: 2 };
  const traces = names.map((n) => ({
    name: n, x: A.dates, y: groups[n], type: "scatter", mode: "lines", line: style(n),
    hovertemplate: "%{y:+.1%}<extra>" + esc(n) + "</extra>",
  }));
  Plotly.react("chart-attr", traces, baseLayout({ yaxis: { ...baseLayout().yaxis, tickformat: ".0%" } }), PLOT_CFG);
}

function riskRules() {
  const R = D.risk;
  const status = (ok, label) => `<span class="status ${ok ? "ok" : "breach"}">${ok ? "✓ Within" : "⚠ Breach"}${label ? " · " + label : ""}</span>`;
  const openShorts = R.shorts.filter((s) => s.open);
  const shortBreaches = R.shorts.filter((s) => s.breach_date);
  const rows = [
    [status(!R.drift_breaches.length),
      `<b>Max position size ${pct(R.max_position_weight, 0, false)} of the portfolio.</b> ` +
      `<span>No buy or add may take a position above it. Largest position now: ${esc(R.largest_position_ticker || "—")} at ${pct(R.largest_position, 1, false)}.` +
      (R.drift_breaches.length ? ` Drifted above the limit: ${R.drift_breaches.map((b) => `${esc(b.ticker)} ${pct(b.weight, 1, false)}`).join(", ")}.` : "") + `</span>`],
    [status(!shortBreaches.length),
      `<b>Shorts are force-covered at a ${pct(R.short_stop_loss, 0, false)} loss.</b> ` +
      `<span>${openShorts.length ? `Open shorts: ${openShorts.map((s) => `${esc(s.ticker)} ${pct(s.current)}`).join(", ")}.` : "No open shorts."}` +
      (shortBreaches.length ? ` Stop hit: ${shortBreaches.map((s) => `${esc(s.ticker)} on ${fmtDate(s.breach_date)}`).join(", ")}.` : "") + `</span>`],
    [`<span class="status ok">Automatic</span>`,
      `<b>Longs capped at ${pct(R.long_cap_trigger, 0, false)} of the portfolio.</b> ` +
      `<span>When buying takes total longs above ${pct(R.long_cap_trigger, 0, false)}, every long except pair-trade legs (including the new buy) is trimmed by the same fraction so longs end at ${pct(R.long_cap_target, 0, false)}. ` +
      `Longs now: ${pct(R.long_exposure, 1, false)}.` +
      (R.long_cap_days.length ? ` Applied on ${R.long_cap_days.map(fmtDate).join(", ")}.` : "") + `</span>`],
    [`<span class="status ok">Discretionary</span>`,
      `<b>Otherwise, winners are trimmed only by decision.</b> <span>Positions are left to drift between trades; apart from the long cap, every trim in the log is a recorded choice.</span>`],
  ];
  const goal = (D.profile || {}).goal;
  if (goal) {
    const secBeta = [...D.sectors].sort((a, b) => Math.abs(b.beta) - Math.abs(a.beta))
      .map((r) => `${esc(r.sector)} ${r.beta >= 0 ? "+" : ""}${num(r.beta)}`).join(", ");
    rows.push([`<span class="status goal">Goal</span>`,
      `<b>${esc(goal)}</b> <span>Current beta ${num(D.stats.exante_beta)}; beta by sector: ${secBeta}.</span>`]);
  }
  $("#rules").innerHTML = rows.map(([s, r]) => `<li>${s}<div class="rule">${r}</div></li>`).join("");
  const pre = R.shorts.filter((s) => s.pre_rule_breach);
  $("#rules-note").textContent = `Rules adopted ${fmtDate(R.effective)} and checked daily from then on.` +
    (pre.length ? ` Before that, ${pre.map((s) => `${s.ticker} (worst ${pct(s.worst, 0)} on ${fmtDate(s.worst_date)})`).join(", ")} went past the stop-loss level; they are shown for reference, not counted as breaches.` : "");
}

// ---------------------------------------------------------------- detail dialog
const ACTION_SYMBOL = { OPEN: "triangle-up", ADD: "triangle-up", TRIM: "triangle-down", CLOSE: "square", HOLD: "circle", NOTE: "diamond" };

function detail(row) {
  const t = row.ticker, d = D.details[t];
  if (!d) return;
  const trade = allTrades().find((r) => r.ticker === t && (!row.open_date || r.open_date === row.open_date));
  $("#d-title").textContent = `${t}${d.name ? " · " + d.name : ""}`;
  $("#d-sub").textContent = [d.sector, trade ? `${trade.direction === "SHORT" ? "Short" : "Long"} · ${trade.status === "OPEN" ? "open" : `closed ${fmtDate(trade.close_date)}`} · opened ${fmtDate(trade.open_date)}` : ""].filter(Boolean).join(" · ");
  $("#d-stats").innerHTML = trade ? [
    ["Return", pct(trade.ret)], ["Alpha", pct(trade.alpha)], [`${D.settings.benchmark} same period`, pct(trade.spy_ret)],
    [`${D.settings.sector_benchmark} same period`, pct(trade.sector_bench_ret)],
    ...(trade.sector_alpha != null ? [[`Alpha vs ${D.settings.sector_benchmark}`, `${pct(trade.sector_alpha)} <span class="flag">${D.settings.sector_benchmark} beta ${num(trade.sector_beta)}${trade.direction === "SHORT" ? " (short)" : ""}</span>`]] : []),
    ["Beta", `${num(trade.direction === "SHORT" ? -trade.beta : trade.beta)} <span class="flag">${trade.direction === "SHORT" ? `short; stock beta ${num(trade.beta)}, ` : ""}${esc(trade.beta_source)} at entry</span>`], ["Days held", trade.days],
    ["Annualized", pct(trade.ann_ret, 0)], ["Contribution", pct(trade.contribution)],
    ...(trade.direction === "SHORT" && trade.borrow_fee != null ? [["Borrow fee", `${pct(trade.borrow_fee, 1, false)}/yr avg <span class="flag">${
      trade.borrow_fee_real_share >= 0.995 ? "IBKR daily rates" : `IBKR daily rates for ${pct(trade.borrow_fee_real_share, 0, false)} of days, est. for the rest`
    }; cost ${pct(-trade.borrow_cost)} of return</span>`]] : []),
  ].map(([k, v]) => `<div>${k}<b>${v}</b></div>`).join("") : "";
  const links = [[d.model_url, "Model"], [d.thesis_url, "Full write-up"]].filter(([u]) => u);
  $("#d-links").innerHTML = links.map(([u, l]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${l} ↗</a>`).join(" ");
  const cats = D.catalysts.filter((c) => c.ticker === t);
  $("#d-thesis").innerHTML = (cats.length ? `<h4>Upcoming catalysts</h4><ul>${cats.map((c) => `<li><b>${esc(c.when)}</b> · ${esc(c.event)}${c.note ? ` <span class="flag">(${esc(c.note)})</span>` : ""}</li>`).join("")}</ul>` : "") +
    (d.thesis_md ? md(d.thesis_md) : "");
  const ACT = { OPEN: "Open", ADD: "Add", TRIM: "Trim", CLOSE: "Close", HOLD: "Hold", NOTE: "Note" };
  $("#d-timeline").innerHTML = d.events.map((e) => `<li class="${e.auto ? "auto" : ""}"><div class="when"><span class="nowrap">${fmtDate(e.date)}</span> · ` +
    `<b>${ACT[e.action] || e.action}${e.direction ? " " + e.direction.toLowerCase() : ""}</b>${e.auto ? ' <span class="tag">automatic</span>' : ""}` +
    `${isNum(e.price) ? " @ " + money(e.price) : ""}${isNum(e.weight) && e.action !== "CLOSE" ? ` · ${+e.weight.toFixed(2)}% of portfolio` : ""}</div>` +
    `${e.note ? `<p>${esc(e.note)}</p>` : ""}</li>`).join("");
  const p = trade && trade.pair;
  const whole = p && [...D.open_positions, ...D.closed_trades].find((r) => r.is_pair && r.legs.some((l) => l.ticker === t && l.open_date === trade.open_date));
  $("#d-pair").innerHTML = p ? `<span class="pair-badge">Pair · ${esc(p.name)}</span> ${esc(p.label)}.` +
    (whole ? ` Counted as one trade: <b>${pct(whole.ret)}</b> return, <b>${pct(whole.alpha)}</b> alpha, ${pct(whole.contribution)} contribution.` : "") +
    ` Other leg: ${p.legs.filter((x) => x !== t)
    .map((x) => `<a href="#trade-${esc(x)}" data-leg="${esc(x)}">${esc(x)}</a>`).join(", ")}.` : "";
  $("#d-pair").querySelectorAll("a[data-leg]").forEach((a) => a.addEventListener("click", (ev) => {
    ev.preventDefault(); $("#detail").close();
    detail(allTrades().find((r) => r.ticker === a.dataset.leg && r.open_date === trade.open_date) || { ticker: a.dataset.leg });
  }));

  $("#detail").showModal();
  // Automatic trims get a small unlabeled marker so they don't crowd the decisions on the chart.
  const ev = d.events.filter((e) => isNum(e.chart_price));
  const shapes = d.interpolated.map(([a, b]) => ({ type: "rect", xref: "x", yref: "paper", x0: a, x1: b, y0: 0, y1: 1, fillcolor: css("--neutral"), opacity: 0.5, line: { width: 0 }, layer: "below" }));
  Plotly.react("d-chart", [
    { name: "Price", x: d.dates, y: d.prices, type: "scatter", mode: "lines", line: { color: css("--series-1"), width: 2 }, hovertemplate: "%{y:.2f}<extra></extra>" },
    { name: "Events", x: ev.map((e) => e.date), y: ev.map((e) => e.chart_price), type: "scatter", mode: "markers+text",
      text: ev.map((e) => (e.auto ? "" : e.action)), textposition: "top center", textfont: { size: 10, color: css("--text-secondary") },
      marker: { size: ev.map((e) => (e.auto ? 7 : 11)), symbol: ev.map((e) => ACTION_SYMBOL[e.action] || "circle"),
        color: ev.map((e) => (e.auto ? css("--text-secondary") : css("--series-2"))), line: { color: css("--surface-1"), width: 2 } },
      customdata: ev.map((e) => [e.auto ? "Automatic trim" : e.action, money(e.price)]), hovertemplate: "%{customdata[0]} @ %{customdata[1]}<extra></extra>" },
  ], baseLayout({ showlegend: false, shapes, margin: { l: 48, r: 16, t: 16, b: 32 },
    annotations: d.interpolated.length ? [{ xref: "paper", yref: "paper", x: 0, y: 1.06, showarrow: false, text: "Shaded: market data unavailable, interpolated", font: { size: 10, color: css("--text-secondary") }, xanchor: "left" }] : [] }), PLOT_CFG);
}

// ---------------------------------------------------------------- boot
function renderCharts() { mainChart(); riskCharts(); }

async function main() {
  try {
    D = await (await fetch("data.json", { cache: "no-store" })).json();
  } catch (e) {
    $("main").innerHTML = '<div class="card">Could not load data.json. Run <code>python -m portfolio.build</code> and serve the <code>site/</code> folder.</div>';
    return;
  }
  header(); kpis(); monthly(); openBook(); closedTrades(); groupTables(); catalysts(); riskRules(); renderCharts();

  document.querySelectorAll("#performance .seg button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#performance .seg button").forEach((x) => x.classList.toggle("on", x === b));
    mainView = b.dataset.view; mainChart();
  }));
  document.querySelectorAll("#attr-seg button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#attr-seg button").forEach((x) => x.classList.toggle("on", x === b));
    attrView = b.dataset.view; attrChart();
  }));
  $("#detail .close").addEventListener("click", () => $("#detail").close());
  // Deep link: #trade-TICKER opens that position (its latest trade).
  const m = location.hash.match(/^#trade-([A-Za-z0-9.\-]+)$/);
  if (m) { const t = m[1].toUpperCase(); detail(allTrades().find((r) => r.ticker === t) || { ticker: t }); }
  $("#detail").addEventListener("click", (e) => { if (e.target.id === "detail") $("#detail").close(); });

  const saved = localStorage.getItem("theme");
  if (saved) document.documentElement.dataset.theme = saved;
  $("#theme").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "light" : "dark";
    localStorage.setItem("theme", document.documentElement.dataset.theme);
    renderCharts();
  });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", renderCharts);
}

window.addEventListener("DOMContentLoaded", () => {
  if (window.Plotly) main(); else window.addEventListener("load", main);
});
