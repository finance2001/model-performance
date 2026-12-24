const INDEXES = [
  { symbol: "^GSPC", name: "S&P 500" },
  { symbol: "^IXIC", name: "Nasdaq" },
  { symbol: "^DJI", name: "Dow" }
];
const MAG7_BENCH = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA"];
const PRICE_RELOAD_MS = 5 * 60 * 1000;

let MODELS = null;
let STYLE = null;
let PRICES = null;
let loadError = null;
let current = { view: "home" };

function pct(n, alreadyPercent) {
  if (n == null || Number.isNaN(n)) return "—";
  const v = alreadyPercent ? n : n * 100;
  const abs = Math.abs(v).toFixed(2) + "%";
  if (v > 0) return "+" + abs;
  if (v < 0) return "−" + abs;
  return "0.00%";
}
function priceFmt(n) {
  if (n == null || Number.isNaN(n)) return "—";
  const digits = Math.abs(n) >= 1 ? 2 : 4;
  return Number(n).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  });
}
function weightPct(w) {
  if (w == null || Number.isNaN(w)) return "";
  return (w * 100).toFixed(1) + "%";
}
function cls(n) { return n > 0 ? "up" : n < 0 ? "down" : ""; }
function visibleModels() {
  return (MODELS && MODELS.models) || [];
}
function quotes() {
  return (PRICES && PRICES.quotes) || {};
}
function holdingChange(h, q) {
  if (!h || h.unpriced) return null;
  if ((h.symbol || "").toUpperCase() === "CASH") return 0;
  const row = q[h.symbol];
  if (!row || row.change_pct == null || Number.isNaN(row.change_pct)) return null;
  return row.change_pct;
}
function modelDayPct(model, q) {
  let sum = 0;
  for (const h of model.holdings || []) {
    if (h.unpriced) continue;
    const chg = holdingChange(h, q);
    sum += (h.weight || 0) * (chg == null ? 0 : chg);
  }
  return sum;
}
// Since-inception line under a holding: "Since 1/2/26  +12.34%".
// Shown only when the holding has an invested_date and/or a computed percentage.
function shortDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ""));
  if (!m) return "";
  return `${Number(m[2])}/${Number(m[3])}/${m[1].slice(2)}`;
}
function inceptionInfo(slug, h) {
  if (!h || h.unpriced || !h.symbol || h.symbol.toUpperCase() === "CASH") return null;
  const si = (PRICES && PRICES.since_inception) || {};
  const row = si[slug + "|" + h.symbol];
  const date = h.invested_date || (row && row.invested_date) || "";
  const p = row && row.pct != null && !Number.isNaN(row.pct) ? row.pct : null;
  if (!date && p == null) return null;
  return { date, pct: p };
}
function inceptionLine(slug, h) {
  const info = inceptionInfo(slug, h);
  if (!info) return "";
  const d = shortDate(info.date);
  const label = d ? `Since ${esc(d)}` : "Since inception";
  const val = info.pct == null ? "" : ` <span class="ip ${cls(info.pct)}">${pct(info.pct, true)}</span>`;
  return `<div class="incep">${label}${val}</div>`;
}

// Holdings sort: "az" (ticker A–Z, default), "day" (highest daily return first),
// or "since" (highest since-inception return first).
// CASH and unpriced rows always sit at the bottom.
let holdSort = "az";
function holdSortKey(h) {
  return String(h.symbol || h.name || "").toUpperCase();
}
function holdPinned(h) {
  return !!h.unpriced || (h.symbol || "").toUpperCase() === "CASH";
}
function sincePct(slug, h) {
  const info = inceptionInfo(slug, h);
  return info && info.pct != null ? info.pct : null;
}
function modelHasSince(p) {
  return !!p && (p.holdings || []).some(h => sincePct(p.slug, h) != null);
}
function sortHoldings(list, mode, q, slug) {
  const top = [], bottom = [];
  for (const h of list) (holdPinned(h) ? bottom : top).push(h);
  const byName = (a, b) => holdSortKey(a).localeCompare(holdSortKey(b));
  if (mode === "day") {
    top.sort((a, b) => {
      const ca = holdingChange(a, q), cb = holdingChange(b, q);
      if (ca == null && cb == null) return byName(a, b);
      if (ca == null) return 1;
      if (cb == null) return -1;
      return cb - ca || byName(a, b);
    });
  } else if (mode === "since") {
    top.sort((a, b) => {
      const pa = sincePct(slug, a), pb = sincePct(slug, b);
      if (pa == null && pb == null) return byName(a, b);
      if (pa == null) return 1;
      if (pb == null) return -1;
      return pb - pa || byName(a, b);
    });
  } else {
    top.sort(byName);
  }
  bottom.sort((a, b) => {
    const ac = (a.symbol || "").toUpperCase() === "CASH", bc = (b.symbol || "").toUpperCase() === "CASH";
    if (ac !== bc) return ac ? 1 : -1;
    return byName(a, b);
  });
  return top.concat(bottom);
}

function el(html) {
  const d = document.createElement("div");
  d.innerHTML = html.trim();
  return d.firstElementChild;
}
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  }[c]));
}

function parsePath(path) {
  const parts = String(path || "").replace(/^#/, "").split("/").filter(Boolean);
  if (parts[0] === "p" && parts[1] && parts[2] === "returns") return { view: "p-returns", slug: parts[1] };
  if (parts[0] === "p" && parts[1]) return { view: "portfolio", slug: parts[1] };
  if (parts[0] === "returns") return { view: "returns" };
  return { view: "home" };
}
function pathFor(route) {
  if (route.view === "p-returns") return "/p/" + route.slug + "/returns";
  if (route.view === "portfolio") return "/p/" + route.slug;
  if (route.view === "returns") return "/returns";
  return "/";
}
function canUseHash() {
  try {
    if (window.top !== window) return false;
    const h = location.hostname || "";
    if (/sharepoint\.com|onedrive\.live\.com|office\.com|officeapps\.live\.com/i.test(h)) return false;
    return true;
  } catch (e) { return false; }
}
function go(path) {
  current = parsePath(path);
  if (canUseHash()) {
    const h = "#" + pathFor(current);
    try { if (location.hash !== h) history.pushState(current, "", h); } catch (e) {}
  }
  render();
}
function render() {
  const root = document.getElementById("app");
  if (loadError && !MODELS) {
    root.replaceChildren(el('<p class="error">' + esc(loadError) + "</p>"));
    return;
  }
  if (!MODELS) {
    root.replaceChildren(el('<p class="loading">Loading…</p>'));
    return;
  }
  const route = current;
  if (route.view === "home") root.replaceChildren(viewHome());
  else if (route.view === "returns") root.replaceChildren(viewReturns());
  else if (route.view === "portfolio") root.replaceChildren(viewPortfolio(route.slug));
  else if (route.view === "p-returns") root.replaceChildren(viewPortfolioReturns(route.slug));
  window.scrollTo(0, 0);
}
function header(title, { back, action } = {}) {
  return el(`<header class="app">
    ${back ? `<button type="button" class="back" data-go="${esc(back)}">← Back</button>` : `<span class="back"></span>`}
    <h1>${esc(title)}</h1>
    ${action ? `<button type="button" class="action" data-go="${esc(action.href)}">${esc(action.label)}</button>` : `<span></span>`}
  </header>`);
}
function backFoot(path, label) {
  return el(`<button type="button" class="back-foot" data-go="${esc(path)}">${esc(label)}</button>`);
}
function pricesAsOfLine() {
  const label = PRICES && PRICES.updated_et_label;
  if (label) return "Prices as of " + label + ", about 15 minutes delayed.";
  return "Live prices have not loaded yet.";
}
function holdingsFootnote(model, holds) {
  const asOf = (model && model.holdings_as_of) || (MODELS && MODELS.holdings_as_of) || "Thursday, Nov 12, 2026, 2:19 PM ET";
  let note = "Holdings and weights are from the Morningstar snapshot on " + asOf + ".";
  const si = (PRICES && PRICES.since_inception) || {};
  let entry = false, close = false;
  for (const h of holds || []) {
    if (!model || !inceptionInfo(model.slug, h)) continue;
    const row = si[model.slug + "|" + h.symbol];
    if ((row && row.basis === "entry") || h.inception_ref) entry = true;
    else close = true;
  }
  if (entry) note += " “Since” shows the first purchase date and the price return versus average cost.";
  if (close) note += " “Since” shows the date invested and the total return since then, with dividends reinvested.";
  return note;
}

function viewHome() {
  const wrap = document.createElement("div");
  const list = visibleModels();
  const q = quotes();
  wrap.appendChild(header("Daily returns", { action: { href: "/returns", label: "Returns" } }));
  const main = el("<main></main>");
  main.innerHTML = `
    <div id="stylebox-wrap"></div>
    <p class="asof">${esc(pricesAsOfLine())}</p>
    <div class="list" id="models"></div>
    <div class="section index-head">Market indexes</div>
    <div class="list" id="indexes"></div>
    <p class="note">Tap a model to see holdings. Open Returns for historical figures. ${esc(holdingsFootnote())}</p>
  `;
  const box = main.querySelector("#models");
  for (const p of list) {
    const day = modelDayPct(p, q);
    box.appendChild(el(`<button type="button" class="row" data-go="/p/${esc(p.slug)}">
      <div class="meta">
        <div class="name">${esc(p.name)}</div>
      </div>
      <div class="chg">
        <div class="p ${cls(day)}">${pct(day, true)}</div>
      </div>
      <span class="chev">›</span>
    </button>`));
  }
  const ibox = main.querySelector("#indexes");
  for (const ix of INDEXES) {
    const row = q[ix.symbol];
    const chg = row && row.change_pct != null && !Number.isNaN(row.change_pct) ? row.change_pct : null;
    ibox.appendChild(el(`<div class="row index-row">
      <div class="meta">
        <div class="name">${esc(ix.name)}</div>
        <div class="sub">${row && row.price != null ? priceFmt(row.price) : "—"}</div>
      </div>
      <div class="chg">
        <div class="p ${cls(chg)}">${pct(chg, true)}</div>
      </div>
    </div>`));
  }
  {
    const chs = MAG7_BENCH.map(s => q[s] && q[s].change_pct).filter(v => v != null && !Number.isNaN(v));
    const avg = chs.length === MAG7_BENCH.length ? chs.reduce((a, b) => a + b, 0) / chs.length : null;
    ibox.appendChild(el(`<div class="row index-row">
      <div class="meta">
        <div class="name">Mag 7 (equal weight)</div>
        <div class="sub">Average of ${MAG7_BENCH.join(", ")}</div>
      </div>
      <div class="chg">
        <div class="p ${cls(avg)}">${pct(avg, true)}</div>
      </div>
    </div>`));
  }
  const sw = main.querySelector("#stylebox-wrap");
  if (sw && STYLE && STYLE.cells && STYLE.cells.length) sw.appendChild(styleBoxCard());
  wrap.appendChild(main);
  return wrap;
}

const SIZES = ["Large", "Mid", "Small"];
const STYLES = ["Value", "Blend", "Growth"];
function styleBoxCard() {
  const by = {};
  for (const c of STYLE.cells) by[c.size + "|" + c.style] = c;
  const cells = SIZES.map(sz => STYLES.map(st => {
    const c = by[sz + "|" + st];
    const v = c && c.pct != null && !Number.isNaN(c.pct) ? c.pct : null;
    const strength = v == null ? 0 : Math.min(Math.abs(v) / 2, 1);
    const tint = v == null || v === 0 ? "" :
      ` style="background:color-mix(in srgb, var(${v > 0 ? "--up" : "--down"}) ${Math.round(6 + strength * 22)}%, #fff)"`;
    return `<div class="sb-cell"${tint}>
      <div class="sb-pct ${v == null ? "none" : cls(v)}">${pct(v, true)}</div>
      <div class="sb-etf">${esc(c ? c.etf : "")}</div>
    </div>`;
  }).join("")).join("");
  const sim = STYLE.simulated ? '<div class="sb-sim">Preview simulation: showing the last regular-session moves as if live.</div>' : "";
  return el(`<div>
    <div class="section sb-head">Market style</div>
    <div class="card sb-card">
      <div class="sb-wrap">
        <div class="sb-side">${SIZES.map(s => `<span>${s}</span>`).join("")}</div>
        <div>
          <div class="sb-grid">${cells}</div>
          <div class="sb-top">${STYLES.map(s => `<span>${s}</span>`).join("")}</div>
        </div>
      </div>
      <div class="sb-result"><span class="sb-badge ${esc(STYLE.session)}">${esc(STYLE.session_label)}</span></div>
      <div class="sb-src">${esc(styleCaption())}</div>
      ${sim}
    </div>
  </div>`);
}
function styleCaption() {
  const asOf = STYLE.updated_et_label ? " As of " + STYLE.updated_et_label + "." : "";
  const what = STYLE.session === "pre" ? "Pre-market moves vs. the previous close" :
    STYLE.session === "live" ? "Today's live moves" : "Today's closing moves";
  return what + " of one ETF representing each style box." + (STYLE.session === "pre" ? " A dash means no recent pre-market trade." : "") + asOf;
}

function findP(slug) {
  return ((MODELS && MODELS.models) || []).find(p => p.slug === slug);
}

function viewPortfolio(slug) {
  const p = findP(slug);
  const wrap = document.createElement("div");
  if (!p) {
    wrap.appendChild(header("Not found", { back: "/" }));
    wrap.appendChild(el("<main></main>")).appendChild(backFoot("/", "← Daily returns"));
    return wrap;
  }
  wrap.appendChild(header(p.name, { back: "/", action: { href: "/p/" + p.slug + "/returns", label: "Returns" } }));
  const main = el("<main></main>");
  const q = quotes();
  const day = modelDayPct(p, q);
  const hasSince = modelHasSince(p);
  const sortMode = holdSort === "since" && !hasSince ? "az" : holdSort;
  const holds = sortHoldings(p.holdings || [], sortMode, q, p.slug);
  main.innerHTML = `
    <p class="asof">${esc(pricesAsOfLine())}</p>
    <section class="hero">
      <div class="label">Today</div>
      <div class="pct ${cls(day)}">${pct(day, true)}</div>
    </section>
    <div class="section section-row"><span>Holdings</span>
      <div class="sort-toggle" role="group" aria-label="Sort holdings">
        <button type="button" class="sort-btn ${sortMode === "az" ? "on" : ""}" data-sort="az" aria-pressed="${sortMode === "az"}">A–Z</button>
        <button type="button" class="sort-btn ${sortMode === "day" ? "on" : ""}" data-sort="day" aria-pressed="${sortMode === "day"}">Day %</button>
        ${hasSince ? `<button type="button" class="sort-btn ${sortMode === "since" ? "on" : ""}" data-sort="since" aria-pressed="${sortMode === "since"}">Since %</button>` : ""}
      </div>
    </div>
    <div class="list" id="holds"></div>
    <p class="note">${esc(holdingsFootnote(p, holds))}</p>
  `;
  const box = main.querySelector("#holds");
  if (!holds.length) box.innerHTML = `<div class="empty">No holdings.</div>`;
  for (const h of holds) {
    const title = h.symbol || h.name || "—";
    const nameBit = h.symbol && h.name && h.name !== h.symbol ? h.name : "";
    const unpriced = !!h.unpriced;
    const wt = !unpriced && h.weight != null ? weightPct(h.weight) : "";
    const sub = [nameBit, wt].filter(Boolean).join(" · ");
    const chg = holdingChange(h, q);
    const quote = h.symbol ? q[h.symbol] : null;
    const isCash = (h.symbol || "").toUpperCase() === "CASH";
    let rhs;
    if (unpriced) {
      rhs = `<div class="p">—</div><div class="d flag">Unpriced</div>`;
    } else if (isCash) {
      rhs = `<div class="p">0.00%</div><div class="d">Cash</div>`;
    } else {
      rhs = `<div class="p ${cls(chg)}">${pct(chg, true)}</div><div class="d">${esc(priceFmt(quote && quote.price))}</div>`;
    }
    box.appendChild(el(`<div class="row">
      <div class="meta">
        <div class="name">${esc(title)}</div>
        <div class="sub">${esc(sub)}</div>
        ${inceptionLine(p.slug, h)}
      </div>
      <div class="chg">${rhs}</div>
    </div>`));
  }
  main.appendChild(backFoot("/", "← Daily returns"));
  wrap.appendChild(main);
  return wrap;
}

function perfTable(perf) {
  if (!perf || !perf.periods || !perf.periods.length) {
    return `<p class="empty">No historical figures for this model yet.</p>`;
  }
  const kinds = [
    ["Personal", perf.personal],
    ["Total", perf.total],
    ["Index", perf.index]
  ].filter(([, s]) => s && s.some(v => v != null));
  const head = `<th>Series</th>` + perf.periods.map(x => `<th class="num">${esc(x)}</th>`).join("");
  const rows = kinds.map(([label, s]) => {
    return `<tr><td>${esc(label)}</td>` + perf.periods.map((_, i) => {
      const v = s[i];
      return `<td class="num ${cls(v)}">${v == null ? "—" : pct(v, true)}</td>`;
    }).join("") + `</tr>`;
  });
  const subtitle = perf.view === "Annual"
    ? "Calendar-year returns. 2026 is year-to-date (Morningstar annual view)."
    : "Trailing 12 months, monthly (Morningstar). Nov ’25 and Nov ’26 are labeled separately.";
  return `<p class="asof">${esc(subtitle)}</p><div class="scroll"><table><thead><tr>${head}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function latestReturn(p) {
  const s = (p.performance && p.performance.personal) || [];
  const periods = (p.performance && p.performance.periods) || [];
  for (let i = s.length - 1; i >= 0; i--) {
    if (s[i] != null) return { period: periods[i], value: s[i], view: p.performance.view };
  }
  return null;
}

function indexYtdSection() {
  const y = PRICES && PRICES.index_ytd;
  const items = (y && y.indexes) || [];
  const by = {};
  for (const it of items) if (it && it.symbol) by[it.symbol] = it;
  if (!INDEXES.some(ix => by[ix.symbol] && by[ix.symbol].ytd_pct != null)) return null;
  const year = y.year || "";
  const rows = INDEXES.map(ix => {
    const it = by[ix.symbol];
    const v = it && it.ytd_pct != null && !Number.isNaN(it.ytd_pct) ? it.ytd_pct : null;
    return `<div class="row index-row">
      <div class="meta"><div class="name">${esc(ix.name)}</div></div>
      <div class="chg"><div class="p ${cls(v)}">${pct(v, true)}</div></div>
    </div>`;
  }).join("");
  const base = INDEXES.map(ix => by[ix.symbol] && by[ix.symbol].base_date).find(Boolean);
  let baseLabel = "";
  if (base) {
    const d = new Date(base + "T12:00:00");
    if (!Number.isNaN(d.getTime())) {
      baseLabel = " Measured from the " + d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" }) + " close.";
    }
  }
  const asOf = PRICES && PRICES.updated_et_label ? " Prices as of " + PRICES.updated_et_label + "." : "";
  return el(`<div class="ytd-block">
    <div class="section">${esc(String(year))} YTD return · Market indexes</div>
    <div class="list">${rows}</div>
    <p class="note">${esc((baseLabel + asOf).trim())}</p>
  </div>`);
}

function viewReturns() {
  const wrap = document.createElement("div");
  wrap.appendChild(header("Historical returns", { back: "/" }));
  const main = el("<main></main>");
  main.innerHTML = `<p class="asof">Morningstar figures from the same snapshot. Annual and trailing-12-month views are not mixed.</p><div class="list" id="list"></div>`;
  const box = main.querySelector("#list");
  for (const p of (MODELS.models || [])) {
    const last = latestReturn(p);
    let sub = (p.performance && p.performance.view) || "";
    let rhs = "—";
    let c = "";
    if (last) {
      const periodLabel = (last.view === "Annual" && last.period === "2026") ? "2026 YTD" : last.period;
      const viewLabel = last.view === "Annual" ? "Annual" : "Trailing 12 months";
      sub = periodLabel + " · " + viewLabel;
      rhs = pct(last.value, true);
      c = cls(last.value);
    }
    box.appendChild(el(`<button type="button" class="row" data-go="/p/${esc(p.slug)}/returns">
      <div class="meta">
        <div class="name">${esc(p.name)}</div>
        <div class="sub">${esc(sub)}</div>
      </div>
      <div class="chg"><div class="p ${c}">${rhs}</div></div>
      <span class="chev">›</span>
    </button>`));
  }
  const ytd = indexYtdSection();
  if (ytd) main.appendChild(ytd);
  main.appendChild(backFoot("/", "← Daily returns"));
  wrap.appendChild(main);
  return wrap;
}

function viewPortfolioReturns(slug) {
  const p = findP(slug);
  const wrap = document.createElement("div");
  if (!p) {
    wrap.appendChild(header("Not found", { back: "/returns" }));
    return wrap;
  }
  wrap.appendChild(header(p.name, { back: "/returns", action: { href: "/p/" + p.slug, label: "Holdings" } }));
  const main = el("<main></main>");
  main.innerHTML = perfTable(p.performance);
  main.appendChild(backFoot("/returns", "← All returns"));
  wrap.appendChild(main);
  return wrap;
}

document.addEventListener("click", (e) => {
  const sb = e.target.closest("[data-sort]");
  if (sb) {
    const raw = sb.getAttribute("data-sort");
    const mode = raw === "day" || raw === "since" ? raw : "az";
    if (mode !== holdSort) {
      holdSort = mode;
      const y = window.scrollY;
      render();
      window.scrollTo(0, y);
    }
    return;
  }
  const t = e.target.closest("[data-go]");
  if (!t) return;
  e.preventDefault();
  e.stopPropagation();
  go(t.getAttribute("data-go"));
}, true);

window.addEventListener("popstate", (e) => {
  if (!canUseHash()) return;
  current = (e.state && e.state.view) ? e.state : parsePath(location.hash);
  render();
});
window.addEventListener("hashchange", () => {
  if (!canUseHash()) return;
  const next = parsePath(location.hash);
  if (pathFor(next) !== pathFor(current)) {
    current = next;
    render();
  }
});

function cacheBust(path) {
  return path + "?t=" + Date.now();
}
function loadJson(path) {
  return fetch(cacheBust(path), { cache: "no-store" }).then(r => {
    if (!r.ok) throw new Error("Could not load " + path);
    return r.json();
  });
}
function refreshPrices() {
  loadJson("data/style_returns.json").then(d => { STYLE = d; }).catch(() => {});
  return loadJson("data/prices.json").then(data => {
    PRICES = data;
  }).catch(err => {
    console.warn("Price refresh failed", err);
  });
}

function boot() {
  if (canUseHash()) current = parsePath(location.hash);
  Promise.all([
    loadJson("data/models.json"),
    loadJson("data/prices.json").catch(() => null),
    loadJson("data/style_returns.json").catch(() => null)
  ]).then(([models, prices, style]) => {
    MODELS = models;
    STYLE = style;
    PRICES = prices;
    render();
  }).catch(err => {
    loadError = "Could not load the model list. Check the connection and try again.";
    console.warn(err);
    render();
  });
  setInterval(() => {
    refreshPrices().then(() => { if (MODELS) render(); });
  }, PRICE_RELOAD_MS);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      refreshPrices().then(() => { if (MODELS) render(); });
    }
  });
}
boot();
