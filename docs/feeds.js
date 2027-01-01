(function () {
  "use strict";

  const NEWS_TABS = [["daily", "Daily setups"], ["weekly", "Weekly setups"], ["ipos", "IPOs"]];
  const TAGS = ["All", "Positive", "Negative", "Neutral"];
  const ui = { signal: "all", tab: "daily", tag: "All", query: "", starred: false, list: "ready", status: "active", kind: "all" };
  const calc = { capital: 100000, entry: 100, stop: 5, risk: 1 };

  const app = () => window.TightCoilApp;
  const esc = (v) => app().esc(v);
  const num = (v, d) => (v == null || !Number.isFinite(Number(v)) ? "-" : Number(v).toFixed(d == null ? 2 : d));

  function buttons(items, active, attr) {
    return `<div class="seg-group" role="group">${items.map(([key, label]) =>
      `<button type="button" class="press seg-btn${key === active ? " active" : ""}" data-${attr}="${esc(key)}">${esc(label)}</button>`
    ).join("")}</div>`;
  }

  function matches(row) {
    if (ui.starred && !app().isStarred(row.symbol)) return false;
    return !ui.query || String(row.symbol).includes(ui.query);
  }

  function section(title, note, controls, body) {
    return `<section class="sec-block">
      <div class="sd-sub-head"><div><h2>${title}</h2><p class="hint">${note}</p></div></div>
      <div class="tc-controls-row">${controls}
        <input type="search" class="search-input sd-inp-sm" data-feed-q placeholder="Symbol" aria-label="Filter by symbol" value="${esc(ui.query)}">
        <label class="hint"><input type="checkbox" data-feed-star${ui.starred ? " checked" : ""}> Starred only</label>
      </div>
      ${body}
    </section>`;
  }

  function table(heads, rows, empty) {
    if (!rows.length) return `<div class="empty-state-box">${empty}</div>`;
    return `<div class="table-scroll"><table class="data-table"><thead><tr>${heads.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
      <tbody>${rows.join("")}</tbody></table></div>`;
  }

  function otherSignals(data) {
    const types = data.types || {};
    const filters = [["all", `All (${(data.signals || []).length})`]].concat(
      Object.entries(types).map(([key, t]) => [key, `${t.label} (${(data.counts || {})[key] || 0})`]));
    const rows = (data.signals || [])
      .filter((r) => (ui.signal === "all" || r.signal === ui.signal) && matches(r))
      .map((r) => `<tr class="clickable-row" tabindex="0" data-feed-sym="${esc(r.symbol)}">
        <td><strong>${esc(r.symbol)}</strong></td>
        <td><span class="tag tag-confirmed">${esc((types[r.signal] || {}).label || r.signal)}</span></td>
        <td class="num">${num(r.close)}</td><td class="num">${app().fmtPct(r.pct_change)}</td>
        <td class="num">${num(r.stop)}</td><td class="num">${num(r.risk_pct)}%</td>
        <td class="num">${num(r.target_2r)}</td><td class="num">${num(r.rvol)}x</td>
        <td class="num">${r.rs == null ? "-" : esc(r.rs)}</td><td>${esc(r.reason)}</td></tr>`);
    const note = ui.signal !== "all" && types[ui.signal]
      ? esc(types[ui.signal].desc)
      : `Daily-candle patterns, separate from the tight-coil rules. Not tracked in the Track Record. Scan of ${esc(data.generated_at_ist || "-")}.`;
    return section("Other Signals", note, buttons(filters, ui.signal, "signal"),
      table(["Symbol", "Signal", "Close", "1D%", "Stop", "Risk", "2R", "Volume", "RS", "Why"], rows, "No signals match."));
  }

  function news(data) {
    const cards = (data.tabs || {})[ui.tab] || [];
    const tabs = NEWS_TABS.map(([key, label]) => [key, `${label} (${((data.tabs || {})[key] || []).length})`]);
    const rows = cards
      .filter((c) => (ui.tag === "All" || c.tag === ui.tag) && matches(c))
      .map((c) => {
        const cls = c.tag === "Positive" ? "tag-confirmed" : c.tag === "Negative" ? "tag-forming" : "tag-wide";
        return `<tr><td>${esc(c.filed_at)}</td>
          <td><button type="button" class="press btn-sm" data-feed-sym="${esc(c.symbol)}">${esc(c.symbol)}</button></td>
          <td><span class="tag ${cls}"${c.matched ? ` title="Matched: ${esc(c.matched)}"` : ""}>${esc(c.tag)}</span></td>
          <td class="num">${c.rs == null ? "-" : esc(c.rs)}</td>
          <td style="white-space:normal;min-width:280px;"><strong>${esc(c.subject)}</strong><br><span class="hint">${esc(c.details)}</span></td>
          <td>${/^https:\/\//.test(c.url) ? `<a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">Filing</a>` : ""}</td></tr>`;
      });
    const note = `NSE filings from the last ${esc(data.lookback_days || 10)} days. Tags come from keywords only, so read the filing. Updated ${esc(data.updated_at_ist || "-")}.`;
    return section("News", note,
      buttons(tabs, ui.tab, "tab") + buttons(TAGS.map((t) => [t, t]), ui.tag, "tag"),
      table(["Filed", "Symbol", "Tag", "RS", "Filing", "Link"], rows, "No filings match."));
  }

  const pct = (v) => (v == null ? "-" : app().fmtPct(v));

  function block(title, note, body) {
    return `<section class="sec-block">
      <div class="sd-sub-head"><div><h2>${title}</h2><p class="hint">${note}</p></div></div>
      ${body}
    </section>`;
  }

  function momentumBlock(m) {
    if (!m) return "";
    const top = Math.max(...m.history.map((h) => h.up_pct), 1);
    const bars = m.history.map((h, i) => {
      const height = (h.up_pct / top) * 90;
      return `<rect x="${i * 20 + 2}" y="${90 - height}" width="16" height="${height}" fill="currentColor" opacity="${i === m.history.length - 1 ? 1 : 0.45}"><title>${esc(h.date)}: ${num(h.up_pct)}% (${esc(h.zone)})</title></rect>`;
    }).join("");
    const rows = m.history.slice(-7).reverse().map((h) => `<tr><td>${esc(h.date)}</td><td>${esc(h.zone)}</td>
      <td class="num">${num(h.up_pct)}%</td><td class="num">${num(h.down_pct)}%</td>
      <td class="num">${esc(h.up)}</td><td class="num">${esc(h.down)}</td>
      <td class="num">${num(h.above_20ema, 1)}%</td><td class="num">${num(h.above_50dma, 1)}%</td></tr>`);
    const zones = m.zones.map((z) => `${esc(z.name)} ${z.min ? `from ${num(z.min)}%` : "below that"}`).join(", ");
    return block(`Market Momentum: ${esc(m.zone)}`,
      `${num(m.up_pct)}% of stocks rose 4.5% or more on an average day over the last 10 sessions. Suggested stance: ${esc(m.action)}. Zones: ${zones}.`,
      `<svg viewBox="0 0 ${m.history.length * 20} 90" preserveAspectRatio="none" style="width:100%;height:90px" role="img" aria-label="Momentum over the last ${m.history.length} sessions">${bars}</svg>
      ${table(["Date", "Zone", "Up 4.5%+ (10D avg)", "Down 4.5%+ (10D avg)", "Up today", "Down today", "Above 20 EMA", "Above 50 DMA"], rows, "No history.")}`);
  }

  function ipoBlock(d) {
    if (!d) return "";
    const rows = d.tests.map((t) => `<tr><td>${esc(t.label)}</td><td class="num">${num(t.ipo)}%</td>
      <td class="num">${num(t.main)}%</td><td>${esc(t.winner)}</td></tr>`);
    const strip = d.history.map((h) => `<span class="tag ${h.verdict === "IPOs leading" ? "tag-confirmed" : h.verdict === "Even" ? "tag-wide" : "tag-forming"}" title="${esc(h.verdict)}, score ${num(h.score)}">${esc(h.date.slice(5))}</span>`).join(" ");
    return block(`IPOs vs Main Board: ${esc(d.verdict)}`,
      `${esc(d.ipo_count)} listings under a year old against ${esc(d.main_count)} older stocks. Stocks trading under Rs 1 crore a day are left out.`,
      `${table(["Test", "Recent IPOs", "Main board", "Ahead"], rows, "No comparison.")}
      <p class="hint">Last ${d.history.length} sessions (green: IPOs ahead, red: main board ahead): ${strip}</p>`);
  }

  function flowBlock(title, f, label) {
    if (!f) return "";
    const rows = f.segments.map((s) => `<tr><td><strong>${esc(s.name)}</strong></td><td class="num">${esc(s.count)}</td>
      <td class="num">${num(s.share_pct, 1)}%</td><td class="num">${s.share_change_pts > 0 ? "+" : ""}${num(s.share_change_pts, 1)}</td>
      <td class="num">${num(s.vs_usual)}x</td><td class="num">${pct(s.ret_1w_pct)}</td><td class="num">${pct(s.ret_1m_pct)}</td>
      <td class="num">${num(s.above_20dma_pct, 1)}%</td></tr>`);
    return block(title,
      `Share of traded value over 5 sessions. This shows activity, not money coming in or going out. Strongest now: ${esc(f.leader)}.`,
      table([label, "Stocks", "Share", "Change (points, 1M)", "Vs usual", "1W (median)", "1M (median)", "Above 20 DMA"], rows, "No data."));
  }

  function weeklyShares(f) {
    if (!f || !f.weekly_shares.length) return "";
    const names = f.segments.map((s) => s.name);
    const rows = f.weekly_shares.slice().reverse().map((w) =>
      `<tr><td>${esc(w.end)}</td>${names.map((n) => `<td class="num">${num(w.shares[n], 1)}%</td>`).join("")}</tr>`);
    return block("Weekly share by market cap", "Each row is five sessions ending on the date shown.",
      table(["Week ending"].concat(names.map(esc)), rows, "No data."));
  }

  function context(data) {
    return momentumBlock(data.momentum) + ipoBlock(data.ipo_vs_main)
      + flowBlock("Money by market cap", data.cap_flow, "Segment") + weeklyShares(data.cap_flow)
      + flowBlock("Money by industry", data.industry_flow, "Industry");
  }

  const symbolCell = (r) => `<td><button type="button" class="press btn-sm" data-feed-sym="${esc(r.symbol)}">${esc(r.symbol)}</button></td>`;
  const industry = (r) => `${esc(r.industry || "-")}${r.in_top7 ? ' <span class="tag tag-confirmed">Top 7</span>' : ""}`;

  function calculator() {
    const { capital, entry, stop, risk } = calc;
    let result = "Enter positive numbers, with a stop of 6% or less.";
    if (capital > 0 && entry > 0 && risk > 0 && stop > 0 && stop <= 6) {
      const perShare = (entry * stop) / 100;
      const qty = Math.max(0, Math.min(Math.floor((capital * risk) / 100 / perShare), Math.floor((capital * 0.2) / entry)));
      result = `Buy <strong>${qty}</strong> shares (Rs ${num(qty * entry, 0)}). Stop at ${num(entry - perShare)}, planned loss Rs ${num(qty * perShare, 0)}, 2R target ${num(entry + 2 * perShare)}.`;
    }
    const field = (key, label) => `<label class="hint">${label} <input type="number" class="search-input sd-inp-sm" data-calc="${key}" value="${esc(calc[key])}" min="0" step="any"></label>`;
    return block("Position size", "Keeps the loss at your risk limit, and no position above 20% of capital.",
      `<div class="tc-controls-row">${field("capital", "Capital")}${field("entry", "Entry")}${field("stop", "Stop %")}${field("risk", "Risk %")}</div><p>${result}</p>`);
  }

  function ipo(data) {
    const LISTS = [["ready", "Ready"], ["watch", "Watch"], ["avoid", "Avoid"]];
    const STATUS = [["active", "Triggered and Ready"], ["Forming", "Forming"], ["Failed", "Failed"], ["all", "All"]];
    const listRows = ((data.lists || {})[ui.list] || []).filter(matches).map((r) => `<tr>${symbolCell(r)}
      <td>${esc(r.listed)}</td><td class="num">${num(r.close)}</td><td class="num">${pct(r.vs_listing_pct)}</td>
      <td class="num">${pct(r.off_high_pct)}</td><td class="num">${num(r.range_pct, 1)}%</td>
      <td class="num">${r.rs == null ? "-" : esc(r.rs)}</td><td>${industry(r)}</td><td>${esc(r.note)}</td></tr>`);
    const setupRows = (data.setups || [])
      .filter((r) => (ui.status === "all" || (ui.status === "active" ? r.status === "Triggered" || r.status === "Ready" : r.status === ui.status)) && matches(r))
      .map((r) => {
        const flags = [
          r.status === "Triggered" && !r.volume_confirmed ? "volume not confirmed" : "",
          r.chasing ? `${num(r.from_entry_pct, 1)}% past entry` : "",
          r.low_liquidity ? "low liquidity" : "",
          r.lockin_alert || "",
        ].filter(Boolean).join(", ");
        return `<tr>${symbolCell(r)}<td><span class="tag ${r.status === "Triggered" ? "tag-confirmed" : r.status === "Failed" ? "tag-forming" : "tag-wide"}">${esc(r.status)}</span></td>
          <td class="num">${esc(r.day)}</td><td class="num">${num(r.close)}</td><td class="num">${num(r.entry)}</td>
          <td class="num">${num(r.stop)}</td><td class="num">${num(r.target)}</td><td class="num">${num(r.base_drop_pct, 1)}%</td>
          <td class="num">${num(r.turnover_cr, 1)}</td><td>${esc(flags)}</td><td>${esc(r.reason)}</td></tr>`;
      });
    const stats = Object.entries({ all: "All breakouts", volume_confirmed: "Volume confirmed", volume_not_confirmed: "Not confirmed" })
      .map(([key, label]) => {
        const s = (data.stats || {})[key] || {};
        return `<tr><td>${label}</td><td class="num">${esc(s.finished)}</td><td class="num">${esc(s.open)}</td>
          <td class="num">${esc(s.target)}</td><td class="num">${esc(s.stopped)}</td>
          <td class="num">${s.win_rate_pct == null ? "-" : `${num(s.win_rate_pct, 1)}%`}</td><td class="num">${num(s.avg_r)}</td></tr>`;
      });
    const counts = LISTS.map(([k, label]) => [k, `${label} (${((data.lists || {})[k] || []).length})`]);
    return section("IPO Base", `Daily candles of ${esc(data.listings)} listings under a year old. A quiet low-volume day sets the entry at its high, stop 5% below, target 2R. Updated ${esc(data.generated_at_ist)}.`,
        buttons(STATUS, ui.status, "status"),
        table(["Symbol", "Status", "Day", "Close", "Entry", "Stop", "Target", "Below high", "Rs Cr/day", "Watch out", "Why"], setupRows, "Nothing in this group."))
      + block("IPO lists", "Measured against the listing-day close.",
        `<div class="tc-controls-row">${buttons(counts, ui.list, "list")}</div>`
        + table(["Symbol", "Listed", "Close", "Vs listing", "Off high", "10D range", "RS", "Industry", "Note"], listRows, "Nothing in this list."))
      + block("Past breakouts", "Same rules applied to the history of today's young listings. Delisted or older stocks are missing and costs are ignored, so read it as optimistic.",
        table(["Group", "Finished", "Open", "Target", "Stopped", "Win rate", "Average R"], stats, "No data."))
      + calculator();
  }

  function events(data) {
    const KINDS = [["all", "All"], ["Results", "Results"], ["lock", "Lock-in"]];
    const rows = (data.events || [])
      .filter((e) => (ui.kind === "all" || (ui.kind === "lock" ? e.type !== "Results" : e.type === ui.kind)) && matches(e))
      .map((e) => `<tr><td>${esc(e.date)}</td>${symbolCell(e)}<td>${esc(e.type)}</td>
        <td class="num">${e.rs == null ? "-" : esc(e.rs)}</td><td>${industry(e)}</td></tr>`);
    return section("Events", `Next ${esc(data.window_days)} days. Results dates come from NSE. Lock-in dates are estimates counted from the listing date, so confirm them. Updated ${esc(data.generated_at_ist)}.`,
      buttons(KINDS, ui.kind, "kind"), table(["Date", "Symbol", "Event", "RS", "Industry"], rows, "No events match."));
  }

  const VIEWS = { ipo: ["ipo", ipo], events: ["events", events], other: ["other_signals", otherSignals], news: ["news_filings", news], context: ["market_context", context] };

  async function render(view, host) {
    const [file, draw] = VIEWS[view];
    let data;
    try {
      data = await app().fetchSectorJson(file);
    } catch (err) {
      host.innerHTML = `<section class="sec-block"><div class="empty-state-box">No data yet (${esc(err.message)}). It appears after the next update run.</div></section>`;
      return;
    }
    const paint = () => {
      host.innerHTML = draw(data);
      host.onclick = (ev) => {
        const pick = ev.target.closest("[data-signal],[data-tab],[data-tag],[data-list],[data-status],[data-kind]");
        if (pick) {
          Object.assign(ui, pick.dataset);
          paint();
          return;
        }
        const row = ev.target.closest("[data-feed-sym]");
        if (row) app().selectSymbol(row.dataset.feedSym, "1d");
      };
      host.onchange = (ev) => {
        if (ev.target.matches("[data-feed-star]")) ui.starred = ev.target.checked;
        else if (ev.target.matches("[data-feed-q]")) ui.query = ev.target.value.trim().toUpperCase();
        else if (ev.target.matches("[data-calc]")) calc[ev.target.dataset.calc] = Number(ev.target.value);
        else return;
        paint();
      };
      host.onkeydown = (ev) => {
        const row = ev.target.closest("tr[data-feed-sym]");
        if (row && ev.key === "Enter") app().selectSymbol(row.dataset.feedSym, "1d");
      };
    };
    paint();
  }

  window.MarketDeskFeeds = { render };
})();
