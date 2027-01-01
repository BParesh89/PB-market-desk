(function () {
  "use strict";

  const NEWS_TABS = [["daily", "Daily setups"], ["weekly", "Weekly setups"], ["ipos", "IPOs"]];
  const TAGS = ["All", "Positive", "Negative", "Neutral"];
  const ui = { signal: "all", tab: "daily", tag: "All", query: "", starred: false };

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

  const VIEWS = { other: ["other_signals", otherSignals], news: ["news_filings", news], context: ["market_context", context] };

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
        const pick = ev.target.closest("[data-signal],[data-tab],[data-tag]");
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
