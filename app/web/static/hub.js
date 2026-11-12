/* Assets hub — client. Every figure comes from /api/hub*; nothing is computed from a typed constant.
   Totals shown for a filtered view are summed from the rows in that view. */
(() => {
  'use strict';

  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
  const MINUS = '\u2212';
  const DASH = '<span class="dash" aria-label="none">\u2014</span>';
  const VIEWS = { desk: 'Desk', assets: 'Assets', paths: 'Price paths', income: 'Income', risk: 'Risk', analysis: 'Analysis', decisions: "Today's plan" };
  const PAPER_FRAME = 'Nothing here places an order. Approve or deny on paper; you still buy or sell by hand in the broker app.';

  const state = {
    data: null,
    view: 'desk',
    desk: { q: '', cls: '' },
    assets: { q: '', cls: '', broker: '', sort: 'value_usd', dir: 'desc' },
    paths: { broker: '', symbol: '', mode: 'index', q: '' },
    grids: {},
    pathCache: {},
    analysis: null,
    analysisError: null,
    monitors: null,
    monitorsError: null,
    decisions: null,
    decisionsError: null,
    decShowAll: false,
    themeShowAll: false,
    income: { symbol: '', showAll: false, holdingsAll: false },
    evidence: {},
    lastFocus: null,
  };

  // ---------- formatting ----------
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const nf2 = new Intl.NumberFormat('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const nf1 = new Intl.NumberFormat('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const nf4 = new Intl.NumberFormat('en-US', { minimumFractionDigits: 4, maximumFractionDigits: 4 });
  const money = (v) => (v == null ? '\u2014' : (v < 0 ? MINUS : '') + '$' + nf2.format(Math.abs(v)));
  const smoney = (v) => (v == null ? '\u2014' : v > 0 ? '+$' + nf2.format(v) : v < 0 ? MINUS + '$' + nf2.format(-v) : '$0.00');
  const pct = (v) => (v == null ? '\u2014' : (v < 0 ? MINUS : '') + nf1.format(Math.abs(v)) + '%');
  const spct = (v) => (v == null ? '\u2014' : v > 0 ? '+' + nf1.format(v) + '%' : v < 0 ? MINUS + nf1.format(-v) + '%' : '0.0%');
  const units = (v) => (v == null ? '\u2014' : nf4.format(v));
  const tone = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : 'muted');
  const MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
  const dayLabel = (iso) => `${+iso.slice(8, 10)} ${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}`;
  const monthLabel = (iso) => `${MONTHS[+iso.slice(5, 7) - 1]} ${iso.slice(0, 4)}`;
  const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const round2 = (v) => Math.round(v * 100) / 100;

  const entryCell = (r) => {
    if (r.entry_source === 'buy_ticket') return `<span class="two"><span>${esc(r.entry_date)}</span><span class="l2">buy ticket</span></span>`;
    if (r.entry_source === 'statement_first_seen') return `<span class="two" title="${esc(r.entry_label)}"><span>${esc(monthLabel(r.entry_date))}</span><span class="l2">first seen</span></span>`;
    return `<span class="two">${DASH}<span class="l2">not recorded</span></span>`;
  };
  const entryText = (r) => (r.entry_source === 'buy_ticket' ? `bought ${r.entry_date}` : r.entry_label || 'entry not recorded');
  const estPill = (r) => (r.units_estimated ? `<span class="est" title="Units estimated: ${esc(r.units_source)}">est</span>` : '');
  const gainCell = (r) => `<span class="two"><span>${smoney(r.gain_usd)}</span><span class="l2 ${tone(r.gain_pct)}">${spct(r.gain_pct)}</span></span>`;

  // ---------- data ----------
  async function getJSON(url) {
    const res = await fetch(url, { headers: { accept: 'application/json' } });
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.json();
  }

  function sumRows(rows) {
    const cost = round2(rows.reduce((a, r) => a + r.cost_usd, 0));
    const value = round2(rows.reduce((a, r) => a + r.value_usd, 0));
    const gain = round2(value - cost);
    return { cost, value, gain, gainPct: cost ? (gain / cost) * 100 : 0, n: rows.length };
  }

  function matches(r, q, cls, broker) {
    if (q && !r.symbol.toLowerCase().includes(q.toLowerCase())) return false;
    if (cls && r.instrument_class !== cls) return false;
    if (broker && r.broker !== broker) return false;
    return true;
  }

  // ---------- shell ----------
  function setView(view) {
    state.view = VIEWS[view] ? view : 'desk';
    $$('.nav-item').forEach((a) => (a.dataset.view === state.view ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
    $('#phonebar-title').textContent = VIEWS[state.view];
    document.title = `${VIEWS[state.view]} · Assets hub`;
    closeSheet();
    render();
  }

  function closeSheet() {
    $('#sidebar').classList.remove('open');
    $('#menu-button').setAttribute('aria-expanded', 'false');
  }

  function titleRow(title, sub, controls = '') {
    const meta = state.data.meta;
    const notice = meta.synthetic ? '<p class="notice">Synthetic sample: every figure on this screen is invented.</p>' : '';
    return `<div class="title-row"><div><h1>${esc(title)}</h1><p class="title-sub">${sub}</p>${notice}</div><div class="controls">${controls}</div></div>`;
  }

  const searchField = (id, value, label, placeholder) =>
    `<label class="field"><span class="sr-only">${esc(label)}</span><svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.75"/><path d="m10.5 10.5 3.25 3.25"/></svg><input class="input" id="${id}" type="search" autocomplete="off" spellcheck="false" placeholder="${esc(placeholder)}" value="${esc(value)}"></label>`;

  function classSelect(id, value) {
    const opts = state.data.assets.classes.map((c) => `<option value="${esc(c)}"${c === value ? ' selected' : ''}>${esc(c)}</option>`).join('');
    return `<label><span class="sr-only">Instrument class</span><select class="select" id="${id}"><option value="">All classes</option>${opts}</select></label>`;
  }

  function strip(cells) {
    return `<dl class="strip" style="--cols:${cells.length}">${cells
      .map((c) => `<div><dt>${esc(c.label)}</dt><dd class="${c.lead ? 'lead' : ''}">${c.value}${c.sub ? `<span class="sub">${c.sub}</span>` : ''}</dd></div>`)
      .join('')}</dl>`;
  }

  // ---------- desk ----------
  function deskRow(r) {
    const line2 = `${units(r.units)} sh${r.units_estimated ? ' (est)' : ''} · cost ${money(r.cost_usd)} · <span class="${tone(r.gain_pct)}">${smoney(r.gain_usd)} (${spct(r.gain_pct)})</span> · ${pct(r.weight_pct)} · ${esc(entryText(r))}`;
    return `<tr class="row" tabindex="0" data-key="${esc(r.broker)}/${esc(r.symbol)}" aria-selected="false">
      <td class="c-main"><span class="sym">${esc(r.symbol)}</span>${estPill(r)}<span class="sym-sub">${units(r.units)} sh</span></td>
      <td class="r" data-k>${money(r.cost_usd)}</td>
      <td class="r c-value">${money(r.value_usd)}</td>
      <td class="r" data-k>${gainCell(r)}</td>
      <td class="r" data-k>${pct(r.weight_pct)}</td>
      <td class="r" data-k>${entryCell(r)}</td>
      <td class="c-line2">${line2}</td>
    </tr>`;
  }

  function renderDesk() {
    const { data } = state;
    const { q, cls } = state.desk;
    const all = data.assets.rows;
    const visible = all.filter((r) => matches(r, q, cls));
    const tot = sumRows(visible);
    const filtered = visible.length !== all.length;
    const estimated = visible.filter((r) => r.units_estimated).length;
    const unfiltered = sumRows(all);
    console.assert(Math.abs(unfiltered.value - data.desk.totals.value_usd) < 0.005 && Math.abs(unfiltered.cost - data.desk.totals.cost_usd) < 0.005, 'desk totals do not reconcile with the rows');

    const sub = data.basic.finding ? esc(data.basic.finding) : 'No positions recorded.';
    const controls = searchField('desk-q', q, 'Search symbols', 'Search symbol') + classSelect('desk-cls', cls);
    let html = titleRow('Desk', sub, controls);
    html += strip([
      { label: filtered ? `Value, ${visible.length} of ${all.length} positions` : 'Book value', value: money(tot.value), lead: true },
      { label: 'Cost', value: money(tot.cost) },
      { label: 'Gain on cost', value: `<span class="${tone(tot.gain)}">${smoney(tot.gain)}</span>`, sub: `<span class="${tone(tot.gainPct)}">${spct(tot.gainPct)}</span> on cost` },
      { label: 'Positions', value: String(tot.n), sub: estimated ? `${estimated} with estimated units` : 'all units from statements' },
    ]);

    html += '<div class="desk">';
    for (const col of data.desk.columns) {
      const rows = visible.filter((r) => r.broker === col.broker);
      const t = sumRows(rows);
      const groups = data.desk.columns.find((c) => c.broker === col.broker).groups;
      let body = '';
      for (const g of groups) {
        const members = g.symbols.map((s) => rows.find((r) => r.symbol === s)).filter(Boolean);
        if (!members.length) continue;
        const gt = sumRows(members);
        body += `<tbody><tr class="group"><th colspan="2" scope="rowgroup">${esc(g.class)}<span class="gmeta">${members.length}</span></th><th class="r">${money(gt.value)}</th><th class="r ${tone(gt.gainPct)}">${spct(gt.gainPct)}</th><th colspan="2" data-k></th></tr>${members.map(deskRow).join('')}</tbody>`;
      }
      if (!body) {
        const what = [q && `\u201c${esc(q)}\u201d`, cls && esc(cls)].filter(Boolean).join(' in ');
        body = `<tbody><tr class="empty-row"><td colspan="6">No ${esc(col.label)} holding matches ${what}.</td></tr></tbody>`;
      }
      html += `<section class="panel broker" aria-labelledby="b-${esc(col.broker)}">
        <div class="broker-head">
          <h2 id="b-${esc(col.broker)}">${esc(col.label)}</h2>
          <span class="bvalue">${money(t.value)}</span>
          <span class="bmeta">${t.n} position${t.n === 1 ? '' : 's'} · cost ${money(t.cost)}</span>
          <span class="bgain"><span class="${tone(t.gain)}">${smoney(t.gain)}</span> <span class="muted">(${spct(t.gainPct)})</span></span>
        </div>
        <div class="broker-body">
          <table class="ledger cards">
            <caption class="sr-only">${esc(col.label)} positions by instrument class</caption>
            <thead><tr><th scope="col">Symbol <span class="muted">/ units</span></th><th scope="col" class="r">Cost</th><th scope="col" class="r">Value</th><th scope="col" class="r">Gain</th><th scope="col" class="r">Weight</th><th scope="col" class="r">Entry</th></tr></thead>
            ${body}
          </table>
        </div>
      </section>`;
    }
    html += '</div>';
    html += `<p class="panel-note">${esc(data.meta.framing.estimates)} ${esc(data.meta.framing.alder_dates)}</p>`;
    $('#view').innerHTML = html;

    bindSearch('#desk-q', (v) => { state.desk.q = v; renderDesk(); focusEnd('#desk-q'); });
    $('#desk-cls').addEventListener('change', (e) => { state.desk.cls = e.target.value; renderDesk(); $('#desk-cls').focus(); });
    bindRows();
  }

  // ---------- assets ----------
  const ASSET_COLS = [
    { key: 'symbol', label: 'Symbol', num: false },
    { key: 'units', label: 'Units', num: true },
    { key: 'cost_usd', label: 'Cost', num: true },
    { key: 'value_usd', label: 'Value', num: true },
    { key: 'gain_usd', label: 'Gain', num: true },
    { key: 'gain_pct', label: 'Gain %', num: true },
    { key: 'weight_pct', label: 'Weight', num: true },
    { key: 'entry_date', label: 'Entry', num: true },
    { key: 'dividends_net_usd', label: 'Dividends, net', num: true },
  ];
  const PHONE_SORTS = [
    ['value_usd:desc', 'Value, largest first'],
    ['value_usd:asc', 'Value, smallest first'],
    ['gain_pct:desc', 'Gain %, best first'],
    ['gain_pct:asc', 'Gain %, worst first'],
    ['weight_pct:desc', 'Weight, largest first'],
    ['entry_date:asc', 'Entry, oldest first'],
    ['entry_date:desc', 'Entry, newest first'],
    ['symbol:asc', 'Symbol, A to Z'],
  ];

  function renderAssets() {
    const { data } = state;
    const s = state.assets;
    const all = data.assets.rows;
    const rows = all.filter((r) => matches(r, s.q, s.cls, s.broker));
    const dir = s.dir === 'asc' ? 1 : -1;
    rows.sort((a, b) => {
      const x = a[s.sort], y = b[s.sort];
      if (x === '' || x == null) return 1;
      if (y === '' || y == null) return -1;
      return (typeof x === 'string' ? x.localeCompare(y) : x - y) * dir;
    });
    const brokers = data.desk.columns.map((c) => `<option value="${esc(c.broker)}"${c.broker === s.broker ? ' selected' : ''}>${esc(c.label)}</option>`).join('');
    const controls = searchField('assets-q', s.q, 'Search symbols', 'Search symbol')
      + `<label><span class="sr-only">Broker</span><select class="select" id="assets-broker"><option value="">Both brokers</option>${brokers}</select></label>`
      + classSelect('assets-cls', s.cls)
      + `<label class="phone-only"><span class="sr-only">Sort by</span><select class="select" id="assets-sort">${PHONE_SORTS.map(([v, label]) => `<option value="${v}"${v === `${s.sort}:${s.dir}` ? ' selected' : ''}>${label}</option>`).join('')}${PHONE_SORTS.some(([v]) => v === `${s.sort}:${s.dir}`) ? '' : '<option value="" selected>Sorted by column</option>'}</select></label>`;
    const counts = data.assets.entry_counts;
    const sub = `${all.length} positions. Entry dates: ${counts.buy_ticket} from a buy ticket, ${counts.statement_first_seen} from the first statement that lists them, ${counts.unknown} not recorded.`;
    let html = titleRow('Assets', esc(sub), controls);
    const head = ASSET_COLS.map((c) => {
      const active = s.sort === c.key;
      const aria = active ? (s.dir === 'asc' ? 'ascending' : 'descending') : 'none';
      return `<th scope="col" class="${c.num ? 'r' : ''}" aria-sort="${aria}"><button type="button" class="sort" data-sort="${c.key}">${c.num ? `<span class="glyph" aria-hidden="true">${s.dir === 'asc' ? '\u2191' : '\u2193'}</span>` : ''}${esc(c.label)}${!c.num ? `<span class="glyph" aria-hidden="true">${s.dir === 'asc' ? '\u2191' : '\u2193'}</span>` : ''}</button></th>`;
    }).join('');
    const body = rows.length
      ? rows.map((r) => `<tr class="row" tabindex="0" data-key="${esc(r.broker)}/${esc(r.symbol)}" aria-selected="false">
          <td class="c-main"><span class="two"><span><span class="sym">${esc(r.symbol)}</span>${estPill(r)}</span><span class="l2">${esc(r.broker_label)} · ${esc(r.class_short)}</span></span></td>
          <td class="r" data-k>${units(r.units)}</td>
          <td class="r" data-k>${money(r.cost_usd)}</td>
          <td class="r c-value">${money(r.value_usd)}</td>
          <td class="r" data-k>${smoney(r.gain_usd)}</td>
          <td class="r ${tone(r.gain_pct)}" data-k>${spct(r.gain_pct)}</td>
          <td class="r" data-k>${pct(r.weight_pct)}</td>
          <td class="r" data-k>${entryCell(r)}</td>
          <td class="r" data-k>${r.dividends_gross_usd ? money(r.dividends_net_usd) : DASH}</td>
          <td class="c-line2">${units(r.units)} sh · cost ${money(r.cost_usd)} · <span class="${tone(r.gain_pct)}">${smoney(r.gain_usd)} (${spct(r.gain_pct)})</span> · ${pct(r.weight_pct)} · ${esc(entryText(r))}</td>
        </tr>`).join('')
      : `<tr class="empty-row"><td colspan="9">No holding matches these filters. <button type="button" class="button text" id="assets-clear">Clear filters</button></td></tr>`;
    const t = sumRows(rows);
    html += `<section class="panel"><div class="panel-head"><h2>Showing ${rows.length} of ${all.length}</h2><span class="panel-meta">${money(t.value)} value · <span class="${tone(t.gain)}">${smoney(t.gain)}</span> on cost</span></div>
      <div class="table-wrap"><table class="ledger cards"><caption class="sr-only">All positions, sortable</caption><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>
      <p class="panel-note">${esc(data.meta.framing.estimates)}</p></section>`;
    $('#view').innerHTML = html;

    bindSearch('#assets-q', (v) => { s.q = v; renderAssets(); focusEnd('#assets-q'); });
    $('#assets-broker').addEventListener('change', (e) => { s.broker = e.target.value; renderAssets(); $('#assets-broker').focus(); });
    $('#assets-cls').addEventListener('change', (e) => { s.cls = e.target.value; renderAssets(); $('#assets-cls').focus(); });
    $('#assets-sort').addEventListener('change', (e) => {
      if (!e.target.value) return;
      [s.sort, s.dir] = e.target.value.split(':');
      renderAssets();
      $('#assets-sort').focus();
    });
    $('#assets-clear')?.addEventListener('click', () => { Object.assign(s, { q: '', cls: '', broker: '' }); renderAssets(); $('#assets-q').focus(); });
    $$('.sort').forEach((b) => b.addEventListener('click', () => {
      const key = b.dataset.sort;
      if (s.sort === key) s.dir = s.dir === 'asc' ? 'desc' : 'asc';
      else { s.sort = key; s.dir = key === 'symbol' || key === 'entry_date' ? 'asc' : 'desc'; }
      renderAssets();
      $(`.sort[data-sort="${key}"]`).focus();
    }));
    bindRows();
  }

  // ---------- paths ----------
  function miniPath(p) {
    if (p.state !== 'ok' || p.indexed.length < 2) {
      const why = p.state === 'no-entry' ? 'No entry date, so no path.' : `No prices: ${esc(p.error || 'unavailable')}.`;
      return `<div class="mstate">${why}</div>`;
    }
    const v = p.indexed, w = 200, h = 56;
    const lo = Math.min(100, ...v), hi = Math.max(100, ...v), span = hi - lo || 1;
    const x = (i) => (i / (v.length - 1)) * w;
    const y = (val) => h - 2 - ((val - lo) / span) * (h - 4);
    const d = v.map((val, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(val).toFixed(1)}`).join('');
    return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="${esc(p.symbol)} since entry, ${esc(spct(p.change_pct))}">
      <line x1="0" x2="${w}" y1="${y(100).toFixed(1)}" y2="${y(100).toFixed(1)}" stroke="${cssVar('--axis-ink')}" stroke-width="1" stroke-dasharray="3 3" opacity=".6" vector-effect="non-scaling-stroke"/>
      <path d="${d}" fill="none" stroke="${cssVar('--chart-1')}" stroke-width="1.5" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
  }

  async function renderPaths() {
    const { data } = state;
    const s = state.paths;
    const brokers = data.desk.columns.map((c) => c.broker);
    if (!s.broker || !brokers.includes(s.broker)) s.broker = brokers[0] || '';
    const seg = data.desk.columns.map((c) => `<button type="button" data-broker="${esc(c.broker)}" aria-pressed="${c.broker === s.broker}">${esc(c.label)}</button>`).join('');
    const controls = `<div class="segmented" role="group" aria-label="Broker">${seg}</div>` + searchField('paths-q', s.q, 'Find a symbol', 'Find symbol');
    let html = titleRow('Price paths', 'Daily adjusted closes from each position\u2019s entry date, indexed to 100 at entry.', controls);
    html += `<section class="panel" id="path-main" aria-live="polite"><span class="skeleton" style="height:26px;width:160px"></span><span class="skeleton" style="height:300px;margin-top:16px"></span></section>`;
    html += `<section class="panel" style="margin-top:var(--gap)"><div class="panel-head"><h2 id="grid-title">${esc(brokerLabel(s.broker))} positions</h2><span class="grid-pager"><button type="button" class="button text" id="grid-prev" aria-label="Previous 12">\u2190 Prev</button><span class="panel-meta" id="grid-meta" aria-live="polite"></span><button type="button" class="button text" id="grid-next" aria-label="Next 12">Next \u2192</button></span></div><div class="multiples" id="multiples"></div><p class="grid-foot" id="grid-foot"></p></section>`;
    $('#view').innerHTML = html;
    $$('.segmented [data-broker]').forEach((b) => b.addEventListener('click', () => { s.broker = b.dataset.broker; s.symbol = ''; s.page = 0; renderPaths(); $(`.segmented [data-broker="${s.broker}"]`).focus(); }));
    bindSearch('#paths-q', (v) => { s.q = v; s.page = 0; drawGrid(); });
    $('#grid-prev').addEventListener('click', () => { s.page = Math.max(0, (s.page || 0) - 1); drawGrid(); });
    $('#grid-next').addEventListener('click', () => { s.page = (s.page || 0) + 1; drawGrid(); });

    let grid = state.grids[s.broker];
    if (!grid) {
      $('#multiples').innerHTML = Array.from({ length: 8 }, () => '<span class="skeleton" style="height:112px;border-radius:8px"></span>').join('');
      try { grid = state.grids[s.broker] = await getJSON(`/api/hub/prices?broker=${encodeURIComponent(s.broker)}`); }
      catch (err) { $('#multiples').innerHTML = `<div class="error span-2">Couldn\u2019t load price paths (${esc(err.message)}). <button type="button" class="button text" id="grid-retry">Retry</button></div>`; $('#grid-retry').onclick = renderPaths; $('#path-main').innerHTML = ''; return; }
      if (state.view !== 'paths') return;
    }
    const rows = data.assets.rows.filter((r) => r.broker === s.broker);
    if (!s.symbol || !rows.some((r) => r.symbol === s.symbol)) s.symbol = rows[0]?.symbol || '';
    drawGrid();
    drawMain();
  }

  const brokerLabel = (b) => state.data.desk.columns.find((c) => c.broker === b)?.label || b;

  function drawGrid() {
    const s = state.paths, grid = state.grids[s.broker];
    if (!grid || !$('#multiples')) return;
    const value = Object.fromEntries(state.data.assets.rows.filter((r) => r.broker === s.broker).map((r) => [r.symbol, r.value_usd]));
    const all = grid.paths.slice().sort((a, b) => (value[b.symbol] || 0) - (value[a.symbol] || 0));
    const hits = all.filter((p) => !s.q || p.symbol.toLowerCase().includes(s.q.toLowerCase()));
    const PER = 12, pages = Math.max(1, Math.ceil(hits.length / PER));
    s.page = Math.min(Math.max(0, s.page || 0), pages - 1);
    const shown = hits.slice(s.page * PER, (s.page + 1) * PER);
    $('#multiples').innerHTML = shown.length
      ? shown.map((p) => `<button type="button" class="multiple" data-symbol="${esc(p.symbol)}" aria-pressed="${p.symbol === s.symbol}">
          <span class="mtop"><span class="msym">${esc(p.symbol)}</span><span class="mchg ${tone(p.change_pct)}">${p.change_pct == null ? '\u2014' : spct(p.change_pct)}</span></span>
          <span class="msub">${p.entry_date ? `${esc(p.entry_source === 'buy_ticket' ? p.entry_date : monthLabel(p.entry_date))} \u00b7 ${esc(p.entry_source_label)}` : 'entry not recorded'}</span>
          ${miniPath(p)}</button>`).join('')
      : `<div class="empty" style="grid-column:1/-1">No ${esc(brokerLabel(s.broker))} symbol matches \u201c${esc(s.q)}\u201d.</div>`;
    const first = hits.length ? s.page * PER + 1 : 0, last = Math.min(hits.length, (s.page + 1) * PER);
    $('#grid-meta').textContent = s.q && hits.length !== all.length
      ? `${first}\u2013${last} of ${hits.length} matching (${all.length} total)`
      : `${first}\u2013${last} of ${all.length}`;
    const prev = $('#grid-prev'), next = $('#grid-next');
    if (prev) { prev.disabled = s.page === 0; prev.style.visibility = pages > 1 ? 'visible' : 'hidden'; }
    if (next) { next.disabled = s.page >= pages - 1; next.style.visibility = pages > 1 ? 'visible' : 'hidden'; }
    $('#grid-foot').textContent = `Largest by value first, 12 a page; Prev and Next slide through all ${all.length}, search jumps straight to a name. Each tile is indexed to 100 at entry; the dashed line is the entry level. ${grid.corporate_actions}`;
    $$('.multiple').forEach((b) => b.addEventListener('click', () => { s.symbol = b.dataset.symbol; $$('.multiple').forEach((m) => m.setAttribute('aria-pressed', String(m === b))); drawMain(); }));
  }

  async function drawMain() {
    const s = state.paths, el = $('#path-main');
    if (!el) return;
    if (!s.symbol) { el.innerHTML = '<div class="empty">No positions at this broker.</div>'; return; }
    const key = `${s.broker}/${s.symbol}`;
    let p = state.pathCache[key];
    if (!p) {
      el.innerHTML = '<span class="skeleton" style="height:26px;width:160px"></span><span class="skeleton" style="height:300px;margin-top:16px"></span>';
      try { p = state.pathCache[key] = await getJSON(`/api/hub/prices/${encodeURIComponent(s.symbol)}?broker=${encodeURIComponent(s.broker)}`); }
      catch (err) { el.innerHTML = `<div class="error">Couldn\u2019t load ${esc(s.symbol)} (${esc(err.message)}). <button type="button" class="button text" id="main-retry">Retry</button></div>`; $('#main-retry').onclick = drawMain; return; }
      if (`${s.broker}/${s.symbol}` !== key) return;
    }
    const row = state.data.assets.rows.find((r) => r.broker === s.broker && r.symbol === s.symbol);
    const modes = `<div class="segmented" role="group" aria-label="Scale"><button type="button" data-mode="index" aria-pressed="${s.mode === 'index'}">Indexed</button><button type="button" data-mode="price" aria-pressed="${s.mode === 'price'}">Price</button></div>`;
    const sourceWord = { yfinance: 'Yahoo Finance, fetched now', cache: 'Yahoo Finance, cached', 'cache-stale': 'Yahoo Finance, stale cache', synthetic: 'synthetic path', none: 'no source' }[p.source] || p.source;
    const lastClose = p.closes.length ? p.closes[p.closes.length - 1] : null;
    let html = `<div class="path-head"><div><h2 class="path-title">${esc(p.symbol)}</h2><p class="drawer-sub">${esc(row.broker_label)} \u00b7 ${esc(p.instrument_class)} \u00b7 ${p.entry_date ? `entry ${esc(p.entry_date)} (${esc(p.entry_source_label)})` : 'entry not recorded'}</p>
      <dl class="path-figs"><div><dt>Since entry</dt><dd class="${tone(p.change_pct)}">${spct(p.change_pct)}</dd></div><div><dt>Gain on cost</dt><dd class="${tone(row.gain_pct)}">${spct(row.gain_pct)}</dd></div><div><dt>Last close</dt><dd>${lastClose == null ? '\u2014' : money(lastClose)}</dd></div><div><dt>Closes</dt><dd>${p.closes.length}</dd></div></dl></div>${modes}</div>`;
    if (p.state === 'ok') html += '<div class="chart" id="main-chart"></div>';
    else if (p.state === 'no-entry') html += '<div class="empty">This position has no buy ticket and no statement lists it, so there is no entry date to start a path from.</div>';
    else html += `<div class="error">No prices for ${esc(p.symbol)}: ${esc(p.error || 'unavailable')}. <button type="button" class="button text" id="main-retry">Retry</button></div>`;
    const notes = [];
    if (p.entry_source === 'statement_first_seen') notes.push('This path starts at the first statement that lists the symbol; the real buy is earlier, so the path will not match the gain on cost.');
    if (p.split_note) notes.push(p.split_note);
    if (p.source === 'cache-stale') notes.push(`Showing the last cached closes because the fetch failed (${p.error}).`);
    notes.push(`Source: ${sourceWord}; closes are split- and dividend-adjusted.`);
    html += `<p class="panel-note">${esc(notes.join(' '))}</p>`;
    el.innerHTML = html;
    $$('#path-main [data-mode]').forEach((b) => b.addEventListener('click', () => { s.mode = b.dataset.mode; drawMain(); $(`#path-main [data-mode="${s.mode}"]`).focus(); }));
    $('#main-retry')?.addEventListener('click', () => { delete state.pathCache[key]; drawMain(); });
    if (p.state !== 'ok') return;
    const indexed = s.mode === 'index';
    const values = indexed ? p.indexed : p.closes;
    const ref = indexed ? 100 : p.closes[0];
    Charts.line($('#main-chart'), {
      labels: p.dates.map(dayLabel),
      series: [{ name: indexed ? `${p.symbol}, entry = 100` : `${p.symbol} close`, values, colour: cssVar('--hue') }],
      format: indexed ? Charts.fmt.dec(1) : (v) => money(v),
      tickFormat: indexed ? Charts.fmt.int : (v) => '$' + Charts.fmt.int(v),
      min: Math.min(ref, ...values),
      reference: { value: ref, label: indexed ? 'Entry = 100' : `Entry ${money(ref)}` },
      height: () => (window.innerWidth <= 640 ? 200 : 300),
    });
  }

  // ---------- income ----------
  function renderIncome() {
    const { data } = state;
    const inc = data.income;
    let html = titleRow('Income', 'Dividends received, gross and after withholding.');
    html += strip([
      { label: 'Net received', value: money(inc.totals.net_usd), lead: true },
      { label: 'Gross', value: money(inc.totals.gross_usd) },
      { label: 'Withheld', value: money(inc.totals.withheld_usd), sub: 'United States non-resident tax' },
      { label: 'Payments', value: String(inc.totals.events), sub: inc.unattributed_usd ? `${money(inc.unattributed_usd)} not matched to a symbol` : 'all matched to a symbol' },
    ]);
    html += `<div class="grid-2 stretch"><section class="panel"><div class="panel-head"><h2>Net by month</h2><span class="panel-meta">${inc.by_month.length ? `${esc(monthLabel(inc.by_month[0].month))} to ${esc(monthLabel(inc.by_month[inc.by_month.length - 1].month))}` : ''}</span></div><div class="chart" id="income-chart"></div><p class="panel-note">${esc(data.meta.framing.withholding)}</p></section>`;
    const ui = state.income;
    const top = ui.holdingsAll ? inc.by_asset : inc.by_asset.slice(0, 8);
    const withheldCell = (r) => (r.has_withholding_line ? money(r.withheld_usd) : DASH);
    const withheldText = (r) => (r.has_withholding_line ? `withheld ${money(r.withheld_usd)}` : 'no withholding line');
    html += `<section class="panel"><div class="panel-head"><h2>By holding</h2><span class="panel-meta">${top.length} of ${inc.by_asset.length} by gross</span></div>`;
    html += top.length
      ? `<table class="ledger cards"><thead><tr><th scope="col">Symbol</th><th scope="col" class="r">Payments</th><th scope="col" class="r">Gross</th><th scope="col" class="r">Withheld</th><th scope="col" class="r">Net</th></tr></thead><tbody>${top.map((r) => `<tr class="row" tabindex="0" data-key="${esc(r.broker)}/${esc(r.symbol)}"><td class="c-main"><span class="two"><span class="sym">${esc(r.symbol)}</span><span class="l2">${esc(brokerLabel(r.broker))} · ${esc(r.class_short)}</span></span></td><td class="r" data-k>${r.events}</td><td class="r" data-k>${money(r.gross_usd)}</td><td class="r" data-k>${withheldCell(r)}</td><td class="r c-value">${money(r.net_usd)}</td><td class="c-line2">${r.events} payments · gross ${money(r.gross_usd)} · ${withheldText(r)}</td></tr>`).join('')}</tbody></table>${inc.by_asset.length > 8 ? `<div class="panel-foot"><button type="button" class="button text" id="inc-holdings-all" aria-expanded="${ui.holdingsAll}">${ui.holdingsAll ? 'Show the top 8' : `Show all ${inc.by_asset.length}`}</button></div>` : ''}`
      : '<div class="empty">No dividend has been recorded yet.</div>';
    html += '</section></div>';
    html += incomeLines(inc);
    $('#view').innerHTML = html;
    $('#inc-holdings-all')?.addEventListener('click', () => { ui.holdingsAll = !ui.holdingsAll; renderIncome(); $('#inc-holdings-all')?.focus(); });
    $('#inc-symbol')?.addEventListener('change', (e) => { ui.symbol = e.target.value; ui.showAll = false; renderIncome(); $('#inc-symbol')?.focus(); });
    $('#inc-lines-all')?.addEventListener('click', () => { ui.showAll = !ui.showAll; renderIncome(); $('#inc-lines-all')?.focus(); });
    if (inc.by_month.length) {
      Charts.bars($('#income-chart'), {
        labels: inc.by_month.map((m) => `${MONTHS[+m.month.slice(5, 7) - 1]} ${m.month.slice(2, 4)}`),
        values: inc.by_month.map((m) => Math.max(0, m.net_usd)),
        format: (v) => money(v),
        tickFormat: (v) => '$' + Charts.fmt.int(v),
        colour: cssVar('--hue'),
        height: 240,
      });
    } else $('#income-chart').innerHTML = '<div class="empty">No dividend has been recorded yet.</div>';
    bindRows();
  }

  const perShare = (v) => (v == null ? DASH : '$' + nf4.format(v));
  const LINE_CAP = 12;

  function lineRow(r, l) {
    const withheld = l.withheld_usd == null ? DASH : money(l.withheld_usd);
    const rate = l.withheld_rate_pct == null ? DASH : pct(l.withheld_rate_pct);
    const line2 = `${l.per_share_usd == null ? 'per share not stated' : `${perShare(l.per_share_usd)} a share`} · gross ${money(l.gross_usd)} · ${l.withheld_usd == null ? 'no withholding line' : `withheld ${money(l.withheld_usd)} (${pct(l.withheld_rate_pct)})`}`;
    return `<tr class="crow"><td class="c-main"><span class="two"><span>${esc(dayLabel(l.date))}</span><span class="l2">${esc(r ? `${r.symbol} · ${brokerLabel(r.broker)}` : '')}</span></span></td><td class="r" data-k>${perShare(l.per_share_usd)}</td><td class="r" data-k>${money(l.gross_usd)}</td><td class="r" data-k>${withheld}</td><td class="r" data-k>${rate}</td><td class="r c-value">${money(l.net_usd)}</td><td class="c-line2">${line2}</td></tr>`;
  }

  function incomeLines(inc) {
    const ui = state.income;
    const paying = inc.by_asset.filter((r) => r.lines?.length);
    const keyOf = (r) => `${r.broker}/${r.symbol}`;
    const chosen = ui.symbol ? paying.filter((r) => keyOf(r) === ui.symbol) : paying;
    const all = chosen.flatMap((r) => r.lines.map((l) => ({ r, l }))).sort((a, b) => (a.l.date < b.l.date ? 1 : a.l.date > b.l.date ? -1 : 0));
    const shown = ui.showAll ? all : all.slice(0, LINE_CAP);
    const opts = paying.map((r) => `<option value="${esc(keyOf(r))}"${keyOf(r) === ui.symbol ? ' selected' : ''}>${esc(r.symbol)} · ${esc(brokerLabel(r.broker))}</option>`).join('');
    const noPay = inc.positions_without_dividend || 0;
    let html = `<section class="panel" style="margin-top:var(--gap)"><div class="panel-head"><h2>Payment lines</h2><label class="panel-control"><span class="sr-only">Holding</span><select class="select" id="inc-symbol"><option value="">All holdings</option>${opts}</select></label></div>`;
    if (!all.length) return html + '<div class="empty">No dividend line has been parsed from a statement yet.</div></section>';
    html += `<table class="ledger cards lines"><thead><tr><th scope="col">Paid</th><th scope="col" class="r">Per share</th><th scope="col" class="r">Gross</th><th scope="col" class="r">Withheld</th><th scope="col" class="r">Rate</th><th scope="col" class="r">Net</th></tr></thead><tbody>${shown.map(({ r, l }) => lineRow(r, l)).join('')}</tbody></table>`;
    if (all.length > LINE_CAP) html += `<div class="panel-foot"><span class="panel-meta">${shown.length} of ${all.length} lines</span><button type="button" class="button text" id="inc-lines-all" aria-expanded="${ui.showAll}">${ui.showAll ? `Show the latest ${LINE_CAP}` : `Show all ${all.length}`}</button></div>`;
    html += `<p class="panel-note">Lines are payments the statements list. A withholding line sits beside a Alder payment; Cedar reports one amount, so its withheld column is a dash and net is the amount as reported. ${noPay ? `${noPay} held position${noPay === 1 ? ' has' : 's have'} no dividend recorded.` : ''} No future payment is projected.</p></section>`;
    return html;
  }

  // ---------- risk ----------
  function rankList(items, fmtValue) {
    const max = Math.max(...items.map((i) => i.value), 0) || 1;
    return `<ol class="rank">${items.map((it, k) => `<li><span>${esc(it.label)}${it.sub ? ` <span class="l2">${esc(it.sub)}</span>` : ''}</span><span class="r">${fmtValue(it.value)}</span><span class="bar${k === 0 ? ' lead' : ''}" style="width:${(it.value / max) * 100}%"></span></li>`).join('')}</ol>`;
  }

  const CAL = 'proposed threshold, not calibrated';
  const CAP_STATE = { within: 'within', over: 'over the line', amber: 'amber', red: 'red', below: 'below the floor' };
  function capPill(state) {
    const cls = state === 'within' ? 'ok' : state === 'amber' ? 'warn' : 'breach';
    return `<span class="pill ${cls}">${esc(CAP_STATE[state] || state)}</span>`;
  }

  function stageDial(st) {
    const span = 30;
    const bounds = [0, ...st.lines.map((l) => -l.line_pct), span];
    const names = ['normal', ...st.lines.map((l) => l.name)];
    const segs = names.map((n, i) => ({ stage: i, name: n, from: bounds[i], to: bounds[i + 1] }));
    const fall = st.measured ? Math.max(0, -st.drawdown_pct) : null;
    const x = fall == null ? null : Math.min(fall, span) / span * 100;
    const edge = x == null ? '' : x < 12 ? ' start' : x > 88 ? ' end' : '';
    const label = st.measured ? `Stage ${st.value} of 3, ${st.name}: the book is ${pct(-fall)} from its high` : 'Stage not measured';
    return `<div class="dial" role="img" aria-label="${esc(label)}">
      <div class="dial-track">${x == null ? '' : `<span class="dial-mark${edge}" style="left:${x}%"><span>${fall ? pct(-fall) : 'at the high'}</span></span>`}${segs.map((s) => `<span class="dial-seg${s.stage === st.value ? ' on' : ''}" style="flex:${s.to - s.from}"></span>`).join('')}</div>
      <div class="dial-labels">${segs.map((s) => `<span style="flex:${s.to - s.from}" class="${s.stage === st.value ? 'on' : ''}"><b>${s.stage} ${esc(s.name)}</b>${s.stage === 0 ? `above ${MINUS}${segs[1].from}%` : `from ${MINUS}${s.from}%`}</span>`).join('')}</div>
    </div>`;
  }

  function stagePanel(m) {
    const st = m.stage;
    const figs = st.measured
      ? `<dl class="path-figs" style="margin:16px 0 0"><div><dt>From the book high</dt><dd>${pct(st.drawdown_pct)}</dd></div><div><dt>High on</dt><dd>${esc(dayLabel(st.high_date))}</dd></div><div><dt>Daily closes</dt><dd>${st.n_days}</dd></div></dl>`
      : '<div class="empty">Too few daily closes to place the book on a stage.</div>';
    return `<section class="panel"><div class="panel-head"><h2>Drawdown stage</h2><span class="panel-meta">${CAL}</span></div>${stageDial(st)}${figs}<p class="panel-note">At stage ${st.value} the agent does this: ${esc(st.does.charAt(0).toLowerCase() + st.does.slice(1))} ${esc(st.note)}</p></section>`;
  }

  function capsPanel(m) {
    return `<section class="panel"><div class="panel-head"><h2>Caps and floor</h2><span class="panel-meta">${CAL}</span></div>
      <table class="ledger cards caps"><thead><tr><th scope="col">Line</th><th scope="col" class="r">Threshold</th><th scope="col" class="r">Book now</th><th scope="col" class="r">State</th></tr></thead><tbody>
      ${m.caps.map((c) => `<tr class="crow"><td class="c-main"><span class="two"><span>${esc(c.label)}</span><span class="l2">${esc(c.subject)}</span></span></td><td class="r" data-k><span class="two"><span>${esc(c.line)}</span><span class="l2">not calibrated</span></span></td><td class="r c-value">${pct(c.measured_pct)}</td><td class="r" data-k>${capPill(c.state)}</td><td class="c-line2">${esc(c.line)} · ${esc(CAP_STATE[c.state] || c.state)}</td></tr>`).join('')}
      </tbody></table><p class="panel-note">${m.caps.map((c) => c.detail).filter((t) => t && t.endsWith('.')).map(esc).join(' ')} Hard rules: ${m.hard_rules.map(esc).join(', ').toLowerCase()}.</p></section>`;
  }

  function renderRisk() {
    const { data } = state;
    const risk = data.risk;
    let html = titleRow('Risk', esc(risk.note));
    html += '<div class="grid-2" id="risk-monitors"><section class="panel"><span class="skeleton" style="height:180px"></span></section><section class="panel"><span class="skeleton" style="height:180px"></span></section></div>';
    const themes = risk.theme_shares.map((r) => ({ label: r.label, sub: `${r.positions}`, value: r.share_pct }));
    const shownThemes = state.themeShowAll ? themes : themes.slice(0, 6);
    html += `<div class="grid-2" style="margin-top:var(--gap)"><section class="panel"><div class="panel-head"><h2>By instrument class</h2><span class="panel-meta">share of book value</span></div>${rankList(risk.class_shares.map((c) => ({ label: c.class, sub: `${c.positions}`, value: c.share_pct })), pct)}</section>`;
    html += `<section class="panel"><div class="panel-head"><h2>Theme lens</h2><span class="panel-meta">a judgement about exposure, not what the instrument is</span></div>${rankList(shownThemes, pct)}${themes.length > 6 ? `<div class="panel-foot"><button type="button" class="button text" id="theme-all" aria-expanded="${state.themeShowAll}">${state.themeShowAll ? 'Show the largest 6' : `Show all ${themes.length}`}</button></div>` : ''}<p class="panel-note">The AI-capex line counts tickers only; fund look-through is pending (experiment P2).</p></section></div>`;
    $('#view').innerHTML = html;
    $('#theme-all')?.addEventListener('click', () => { state.themeShowAll = !state.themeShowAll; renderRisk(); $('#theme-all')?.focus(); });
    const draw = () => { const el = $('#risk-monitors'); if (el) el.innerHTML = stagePanel(state.monitors) + capsPanel(state.monitors); };
    const fail = () => { const el = $('#risk-monitors'); if (el) el.outerHTML = `<div class="error" id="risk-monitors">Couldn\u2019t compute the monitors (${esc(state.monitorsError)}). <button type="button" class="button text" data-retry>Retry</button></div>`; $('[data-retry]')?.addEventListener('click', () => { state.monitorsError = null; renderRisk(); }); };
    if (state.monitors) draw();
    else if (state.monitorsError) fail();
    else getJSON('/api/hub/monitors').then((m) => { state.monitors = m; if (state.view === 'risk') draw(); }).catch((err) => { state.monitorsError = err.message; if (state.view === 'risk') fail(); });
  }

  // ---------- today's plan (decisions) ----------
  // App-screen: one headline, actionable cards only, Watching compact, gate detail in Why?.
  const ACTION_ORDER = ['exit_review', 'trim_review', 'add_tranche', 'thesis_check', 'hold', 'do_nothing'];
  const NEED_YOU = ['exit_review', 'trim_review', 'add_tranche', 'thesis_check'];
  const PLAIN_ACTION = {
    exit_review: 'Exit', trim_review: 'Trim', add_tranche: 'Add', thesis_check: 'Review thesis',
    hold: 'Watching: add blocked', do_nothing: 'Holding: no action',
  };
  const ICON_PASS = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="m2.5 6.25 2.25 2.25L9.5 3.75"/></svg>';
  const ICON_FAIL = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="m3 3 6 6M9 3 3 9"/></svg>';
  const utcStamp = (iso) => (iso ? `${dayLabel(iso.slice(0, 10))}, ${iso.slice(11, 16)} UTC` : '\u2014');

  function whyDetails(p) {
    const items = Object.entries(p.checks || {}).sort((a, b) => Number(a[1].pass) - Number(b[1].pass));
    if (!items.length) return '';
    const rows = items.map(([k, c]) => {
      const measure = c.measured == null || c.measured === '' ? '' : (
        c.unit === '%' ? pct(c.measured) : c.unit === 'stage' ? `stage ${c.measured}` : String(c.measured)
      );
      return `<li data-pass="${c.pass}">${c.pass ? ICON_PASS : ICON_FAIL}<span>${esc(c.label)}</span>${measure ? `<span class="cm">${measure}</span>` : ''}</li>`;
    }).join('');
    return `<details class="why"><summary>Why?</summary><ul class="checks">${rows}</ul><p class="p-meta">${esc((p.policy_refs || []).join('; '))} · ${esc(dCalNote(p))}</p></details>`;
  }

  function dCalNote(p) {
    return `${CAL}; written ${utcStamp(p.created)}, expires ${utcStamp(p.expires)}`;
  }

  function planSize(p) {
    if (p.action === 'add_tranche' && p.size_usd) return `${money(p.size_usd)} · about one tranche`;
    if (p.action === 'thesis_check') return 'no trade · write a rule';
    if (p.action === 'exit_review' || p.action === 'trim_review') return 'size to decide by hand';
    return '';
  }

  function decisionCell(p) {
    const what = `${p.symbol} ${PLAIN_ACTION[p.action] || p.action_label}`;
    if (p.status === 'proposed' && NEED_YOU.includes(p.action)) {
      const approveWord = p.action === 'thesis_check' ? 'Done' : 'Approve';
      return `<div class="p-do"><button type="button" class="button" data-decide="approve">${approveWord}<span class="sr-only"> ${esc(what)}</span></button><button type="button" class="button ghost" data-decide="deny">Deny<span class="sr-only"> ${esc(what)}</span></button></div>`;
    }
    if (p.status === 'proposed') return '<div class="p-do"></div>';
    const head = p.status === 'approved' ? 'Approved' : p.status === 'denied' ? 'Denied' : 'Expired';
    const sub = p.status === 'approved' ? 'paper only · execute by hand' : p.status === 'denied' ? 'in the ledger' : 'no answer; treated as deny';
    return `<div class="p-do"><p class="p-stamp" tabindex="-1"><span>${head}</span><span class="l2">${p.decided_at ? esc(utcStamp(p.decided_at)) + ' · ' : ''}${sub}</span></p></div>`;
  }

  function planCard(p) {
    const decided = p.status !== 'proposed';
    const verb = PLAIN_ACTION[p.action] || p.action_label;
    return `<li class="proposal plan-card${decided ? ' decided' : ''}" data-id="${esc(p.id)}" data-status="${esc(p.status)}">
      <div class="p-id"><span class="two"><span class="sym">${esc(p.symbol)}</span><span class="l2">${esc(p.broker_label)}</span></span></div>
      <div class="p-act"><span class="two"><span class="act">${esc(verb)}</span><span class="l2">${esc(planSize(p))}</span></span></div>
      <div class="p-body"><p class="reason">${esc(p.reason)}</p>${whyDetails(p)}<p class="p-error" role="alert" hidden></p></div>
      ${decisionCell(p)}
    </li>`;
  }

  function watchingRow(p) {
    const short = (p.reason || '').split('.')[0] + '.';
    return `<li><span class="two"><span class="sym">${esc(p.symbol)}</span><span class="l2">${esc(PLAIN_ACTION[p.action] || p.action_label)} · ${esc(p.broker_label)}</span></span><span class="qr">${esc(short)}</span></li>`;
  }

  function decisionsSummary(d) {
    const need = d.proposals.filter((p) => p.status === 'proposed' && NEED_YOU.includes(p.action)).length;
    if (need === 0) {
      const mp = d.monthly_plan;
      return mp && mp.cash_build_usd > 0 ? 'Nothing needs an answer. This month\u2019s money goes to cash first.' : 'Nothing needs an answer.';
    }
    return `${need} thing${need === 1 ? '' : 's'} need you.`;
  }

  function renderDecisions() {
    let html = titleRow("Today's plan", state.decisions ? esc(decisionsSummary(state.decisions)) : 'Reading today\u2019s book\u2026');
    html += `<p class="frame">${esc(PAPER_FRAME)}</p><div id="dec-body">`;
    html += state.decisions ? '' : '<span class="skeleton" style="height:76px"></span><span class="skeleton" style="height:240px;margin-top:var(--gap)"></span>';
    html += '</div>';
    $('#view').innerHTML = html;
    if (state.decisions) drawDecisions();
    if (state.decisionsError) { decisionsError(); return; }
    getJSON('/api/hub/decisions').then((d) => {
      state.decisions = d;
      if (state.view !== 'decisions') return;
      $('.title-sub').innerHTML = esc(decisionsSummary(d));
      drawDecisions();
    }).catch((err) => { state.decisionsError = err.message; if (state.view === 'decisions') decisionsError(); });
  }

  function decisionsError() {
    $('#dec-body').innerHTML = `<div class="error">Couldn\u2019t read the plan (${esc(state.decisionsError)}). <button type="button" class="button text" data-retry>Retry</button></div>`;
    $('[data-retry]').addEventListener('click', () => { state.decisionsError = null; renderDecisions(); });
  }

  function drawDecisions() {
    const d = state.decisions;
    const need = d.proposals
      .filter((p) => NEED_YOU.includes(p.action))
      .sort((a, b) => ACTION_ORDER.indexOf(a.action) - ACTION_ORDER.indexOf(b.action) || a.symbol.localeCompare(b.symbol));
    const openNeed = need.filter((p) => p.status === 'proposed');
    const watching = d.proposals
      .filter((p) => p.action === 'hold' || p.action === 'do_nothing')
      .sort((a, b) => a.symbol.localeCompare(b.symbol));
    const watchShown = state.decShowAll ? watching : watching.slice(0, 8);

    let html = `<p class="plan-lead" role="status">${esc(decisionsSummary(d))}</p>`;
    const mp = d.monthly_plan;
    if (mp && mp.sentence) {
      html += `<section class="panel"><div class="panel-head"><h2>This month's $${Number(mp.budget_usd).toFixed(0)}</h2><span class="panel-meta">paper split · ${mp.frozen ? `frozen ${esc(dayLabel((mp.frozen_at || '').slice(0, 10)))}` : 'not yet frozen'} · ${esc(mp.policy_version || '')}</span></div>`;
      html += `<p class="reason" style="margin:0">${esc(mp.sentence)}</p>`;
      if ((mp.lines || []).length) {
        html += `<ul class="quiet-list" style="margin-top:12px">${mp.lines.map((l) => {
          const cash = l.kind === 'cash_build';
          const who = cash ? `Cash${l.broker_label ? ` · ${esc(l.broker_label)}` : ''}` : `${esc(l.symbol)}${l.broker_label ? ` · ${esc(l.broker_label)}` : ''}`;
          const detail = cash ? `${money(l.usd)} · ${l.action === 'hold' ? 'hold' : 'deposit'}` : l.units != null ? `${money(l.usd)} · ~${l.units} units` : money(l.usd);
          return `<li><span class="two"><span class="sym">${who}</span><span class="l2">${esc(l.reason)}</span></span><span class="qr">${detail}</span></li>`;
        }).join('')}</ul>`;
      }
      html += `<p class="panel-note">${esc([mp.floor_note, mp.stage_note, mp.note].filter(Boolean).join(' '))}</p></section>`;
    }
    if (openNeed.length) {
      html += `<section class="panel"><div class="panel-head"><h2>Needs your answer</h2><span class="panel-meta">${openNeed.length} · expires in ${d.policy.ttl_hours} h if unanswered</span></div><ol class="proposals">${need.map(planCard).join('')}</ol></section>`;
    } else if (need.length) {
      html += `<section class="panel"><div class="panel-head"><h2>Already answered</h2><span class="panel-meta">${need.length} this run</span></div><ol class="proposals">${need.map(planCard).join('')}</ol></section>`;
    } else {
      html += '<section class="panel"><div class="empty">No buys, trims or exits to decide. The book is being watched against the written rules.</div></section>';
    }

    html += `<section class="panel" style="margin-top:var(--gap)"><div class="panel-head"><h2>Watching</h2><span class="panel-meta">${watching.length} name${watching.length === 1 ? '' : 's'} · no button needed</span></div>`;
    html += watching.length
      ? `<ul class="quiet-list">${watchShown.map(watchingRow).join('')}</ul>${watching.length > 8 ? `<div class="panel-foot"><button type="button" class="button text" id="dec-quiet-all" aria-expanded="${state.decShowAll}">${state.decShowAll ? 'Show fewer' : `Show all ${watching.length}`}</button></div>` : ''}`
      : '<div class="empty">Every name has something on the plan above.</div>';
    html += `<p class="panel-note">Policy ${esc(d.policy.version)}. ${esc(PAPER_FRAME)}</p></section>`;

    $('#dec-body').innerHTML = html;
    $('#dec-quiet-all')?.addEventListener('click', () => { state.decShowAll = !state.decShowAll; drawDecisions(); $('#dec-quiet-all')?.focus(); });
    $$('#dec-body [data-decide]').forEach((b) => b.addEventListener('click', () => decide(b)));
  }

  async function decide(button) {
    const li = button.closest('.proposal');
    const id = li.dataset.id;
    const decision = button.dataset.decide;
    const buttons = $$('[data-decide]', li);
    buttons.forEach((b) => { b.disabled = true; });
    li.setAttribute('aria-busy', 'true');
    const err = $('.p-error', li);
    err.hidden = true;
    try {
      const res = await fetch(`/api/hub/decisions/${encodeURIComponent(id)}`, { method: 'POST', headers: { 'content-type': 'application/json', accept: 'application/json' }, body: JSON.stringify({ decision }) });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(body.detail || `${res.status} ${res.statusText}`);
      const p = state.decisions.proposals.find((x) => x.id === id);
      Object.assign(p, { status: body.status, decision: body.decision, decided_at: body.decided_at });
      if (state.view !== 'decisions') return;
      drawDecisions();
      $('#live').textContent = `${p.symbol} ${decision === 'approve' ? 'approved' : 'denied'}. ${body.note || ''}`;
      $(`.proposal[data-id="${CSS.escape(id)}"] .p-stamp`)?.focus({ preventScroll: true });
      $('.title-sub').innerHTML = esc(decisionsSummary(state.decisions));
    } catch (e) {
      buttons.forEach((b) => { b.disabled = false; });
      li.removeAttribute('aria-busy');
      err.textContent = `Couldn\u2019t record the decision (${e.message}).`;
      err.hidden = false;
    }
  }

  // ---------- analysis ----------
  function renderAnalysis() {
    const { data } = state;
    const b = data.basic;
    const c = b.concentration;
    let html = titleRow('Analysis', 'How concentrated the book is, how it has moved, and how it was built. Analysis, not advice.');
    html += strip([
      { label: 'Effective positions', value: c.effective_n == null ? '\u2014' : nf1.format(c.effective_n), lead: true, sub: `HHI ${c.hhi == null ? '\u2014' : c.hhi.toFixed(4)} across ${c.positions} names` },
      { label: 'Top three, share of winners\u2019 gain', value: pct(c.top3_gain.share_pct), sub: esc(c.top3_gain.symbols.join(', ')) },
      { label: 'Below cost', value: `${c.below_cost.count} <span class="unit">of ${c.positions}</span>`, sub: `${pct(c.below_cost.share_pct)} of positions` },
      { label: 'Largest weight', value: c.top_weight.length ? pct(c.top_weight[0].weight_pct) : '\u2014', sub: c.top_weight.length ? `${esc(c.top_weight[0].symbol)}, ${esc(brokerLabel(c.top_weight[0].broker))}` : '' },
    ]);
    html += `<div class="grid-2"><section class="panel"><div class="panel-head"><h2>Where the weight sits</h2><span class="panel-meta">share of book value</span></div>
      <div class="grid-2"><div><h3 class="fig-label" style="margin:0 0 4px">Broker</h3>${rankList(c.broker_shares.map((s) => ({ label: s.label, value: s.share_pct })), pct)}</div><div><h3 class="fig-label" style="margin:0 0 4px">Class</h3>${rankList(c.class_shares.map((s) => ({ label: s.label, value: s.share_pct })), pct)}</div></div></section>
      <section class="panel"><div class="panel-head"><h2>Biggest losers</h2><span class="panel-meta">${c.below_cost.count} below cost</span></div>
      ${c.losers.length ? `<table class="ledger"><thead><tr><th scope="col">Symbol</th><th scope="col" class="r">Value</th><th scope="col" class="r">Loss</th><th scope="col" class="r">On cost</th></tr></thead><tbody>${c.losers.map((l) => `<tr class="row" tabindex="0" data-key="${esc(l.broker)}/${esc(l.symbol)}"><td><span class="two"><span class="sym">${esc(l.symbol)}</span><span class="l2">${esc(brokerLabel(l.broker))}</span></span></td><td class="r">${money(l.value_usd)}</td><td class="r">${smoney(l.gain_usd)}</td><td class="r neg">${spct(l.gain_pct)}</td></tr>`).join('')}</tbody></table>` : '<div class="empty">No position is below cost.</div>'}
      </section></div>`;
    const sr = b.statement_risk;
    html += `<div class="grid-2 stretch" style="margin-top:var(--gap)"><section class="panel"><div class="panel-head"><h2>Alder account, month by month</h2><span class="panel-meta">${sr.n} statements, ${esc(sr.method || 'net of funding journals')}</span></div>
      <dl class="path-figs" style="margin:0 0 12px"><div><dt>Volatility, annualised</dt><dd>${pct(sr.vol_annual_pct)}</dd></div><div><dt>Max drawdown</dt><dd class="${sr.max_drawdown_pct ? 'neg' : ''}">${pct(sr.max_drawdown_pct)}</dd></div></dl>
      <div class="chart" id="month-chart"></div><p class="panel-note">Each month is (ending \u2212 beginning \u2212 funding) \u00f7 beginning from its own statement, where funding is stated deposits and withdrawals plus Alder JNLC journals; months without a statement are skipped.</p></section>
      <section class="panel" id="backcast"><div class="panel-head"><h2>Today\u2019s book on daily closes</h2><span class="panel-meta" id="backcast-meta"></span></div><div id="backcast-body"><span class="skeleton" style="height:48px;width:60%"></span><span class="skeleton" style="height:180px;margin-top:12px"></span></div></section></div>`;
    html += `<div class="grid-2 stretch" style="margin-top:var(--gap)"><section class="panel" id="corr"><div class="panel-head"><h2>Correlation, ten largest single names</h2><span class="panel-meta" id="corr-meta"></span></div><div id="corr-body"><span class="skeleton" style="height:260px"></span></div></section>
      <section class="panel"><div class="panel-head"><h2>Behaviour</h2><span class="panel-meta">analysis, not advice</span></div><ul class="notes">${b.behaviour.map((n) => `<li><span class="nt">${esc(n.title)}${n.status === 'breach' ? '<span class="pill breach">below floor</span>' : n.status === 'warn' ? '<span class="pill warn">watch</span>' : ''}</span><span class="nf">${esc(n.figure)}<span class="l2">${esc(n.figure_label)}</span></span><p>${esc(n.sentence)}</p></li>`).join('')}</ul></section></div>`;
    $('#view').innerHTML = html;
    bindRows();

    if (sr.months.length) {
      Charts.diverging($('#month-chart'), {
        labels: sr.months.map((m) => `${MONTHS[+m.month.slice(5, 7) - 1]} ${m.month.slice(2, 4)}`),
        up: sr.months.map((m) => Math.max(0, m.return_pct)),
        down: sr.months.map((m) => Math.max(0, -m.return_pct)),
        above: 'Up month', below: 'Down month',
        format: (v) => nf1.format(v) + '%',
        height: 200,
      });
    } else $('#month-chart').innerHTML = '<div class="empty">No statement has a beginning value, so no monthly return can be computed.</div>';

    if (state.analysis) drawPriceAnalysis();
    else if (state.analysisError) analysisError();
    else getJSON('/api/hub/analysis').then((a) => { state.analysis = a; if (state.view === 'analysis') drawPriceAnalysis(); }).catch((err) => { state.analysisError = err.message; if (state.view === 'analysis') analysisError(); });
  }

  function analysisError() {
    const msg = `<div class="error">Couldn\u2019t compute price figures (${esc(state.analysisError)}). <button type="button" class="button text" data-retry>Retry</button></div>`;
    $('#backcast-body').innerHTML = msg; $('#corr-body').innerHTML = msg;
    $$('[data-retry]').forEach((b) => b.addEventListener('click', () => { state.analysisError = null; renderAnalysis(); }));
  }

  function heatColour(v) {
    if (v == null) return 'var(--raised)';
    const t = Math.max(0, Math.min(1, v));
    return `color-mix(in srgb, var(--hue) ${Math.round(t * 85)}%, #f5f7fa)`;
  }

  function drawPriceAnalysis() {
    const a = state.analysis;
    const bc = a.book_backcast;
    $('#backcast-meta').textContent = bc.n_days ? `${bc.n_days} days, ${bc.start} to ${bc.end}` : '';
    if (!bc.n_days) $('#backcast-body').innerHTML = '<div class="empty">Not enough daily closes to replay the book.</div>';
    else {
      $('#backcast-body').innerHTML = `<dl class="path-figs" style="margin:0 0 12px"><div><dt>Volatility, annualised</dt><dd>${pct(bc.vol_annual_pct)}</dd></div><div><dt>Max drawdown</dt><dd class="${bc.max_drawdown_pct ? 'neg' : ''}">${pct(bc.max_drawdown_pct)}</dd></div><div><dt>Book covered</dt><dd>${pct(bc.coverage_pct)}</dd></div></dl><div class="chart" id="backcast-chart"></div><p class="panel-note">${esc(a.note)}</p>`;
      Charts.line($('#backcast-chart'), {
        labels: bc.index.map((p) => dayLabel(p.date)),
        series: [{ name: 'Book, start = 100', values: bc.index.map((p) => p.value), colour: cssVar('--hue') }],
        format: Charts.fmt.dec(1), tickFormat: Charts.fmt.int,
        min: Math.min(100, ...bc.index.map((p) => p.value)),
        reference: { value: 100, label: 'Start = 100' },
        height: 200,
      });
    }
    const cr = a.correlation;
    $('#corr-meta').textContent = cr.n_days ? `${cr.n_days} common days to ${cr.end}` : '';
    if (!cr.matrix.length) { $('#corr-body').innerHTML = '<div class="empty">Fewer than two single names have enough common closes to correlate.</div>'; return; }
    const n = cr.symbols.length;
    let grid = `<div class="heat" role="table" aria-label="Pairwise correlation of daily returns" style="grid-template-columns:52px repeat(${n}, minmax(0, 1fr))"><span role="columnheader"></span>`;
    grid += cr.symbols.map((s) => `<span class="ht" role="columnheader">${esc(s)}</span>`).join('');
    cr.matrix.forEach((row, i) => {
      grid += `<span class="hl" role="rowheader">${esc(cr.symbols[i])}</span>`;
      grid += row.map((v, j) => {
        const strong = v != null && v >= 0.55;
        return `<span class="hc" role="cell" title="${esc(cr.symbols[i])} with ${esc(cr.symbols[j])}: ${v == null ? 'n/a' : v.toFixed(2)}" style="background:${i === j ? 'var(--raised)' : heatColour(v)};color:${strong && i !== j ? '#fff' : 'var(--ink)'}">${i === j ? '' : v == null ? '\u2014' : v.toFixed(2).replace('-', MINUS)}</span>`;
      }).join('');
    });
    grid += '</div>';
    const key = [0, 0.25, 0.5, 0.75, 1].map((v) => `<span style="display:inline-block;width:18px;height:10px;border-radius:2px;background:${heatColour(v)}"></span>`).join('');
    const clusterBit = cr.cluster_mean_pair == null
      ? ''
      : ` \u00b7 AI cluster ${cr.cluster_mean_pair.toFixed(2)} (${(cr.cluster_symbols || []).length} names)`;
    $('#corr-body').innerHTML = grid + `<div class="heat-key"><span>0</span>${key}<span>1</span><span>\u00b7 mean pair ${cr.mean_pair == null ? '\u2014' : cr.mean_pair.toFixed(2)}${clusterBit}</span></div><p class="panel-note">Daily returns on adjusted closes over the window the ten names share. The overall mean mixes the AI cluster with unrelated names; the cluster mean is the figure that supports the theme-cap policy.</p>`;
  }

  // ---------- rows & drawer ----------
  function bindRows() {
    $$('#view tr.row').forEach((tr) => {
      tr.addEventListener('click', () => openDrawer(tr.dataset.key, tr));
      tr.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openDrawer(tr.dataset.key, tr); }
        else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
          e.preventDefault();
          const rows = $$('tr.row', tr.closest('table'));
          const next = rows[rows.indexOf(tr) + (e.key === 'ArrowDown' ? 1 : -1)];
          next?.focus();
          if (next && !$('#drawer').hidden) openDrawer(next.dataset.key, next, false);
        }
      });
    });
  }

  function stepDrawer(dir) {
    const from = state.lastFocus;
    if (!from || !from.matches?.('tr.row') || !document.body.contains(from)) return;
    const rows = $$('tr.row', from.closest('table'));
    const next = rows[rows.indexOf(from) + dir];
    if (!next) return;
    next.scrollIntoView({ block: 'nearest' });
    openDrawer(next.dataset.key, next);
  }

  function openDrawer(key, trigger, takeFocus = true) {
    const [broker, symbol] = key.split('/');
    const r = state.data.assets.rows.find((x) => x.broker === broker && x.symbol === symbol);
    if (!r) return;
    state.lastFocus = trigger || document.activeElement;
    $$('tr.row[aria-selected="true"]').forEach((x) => x.setAttribute('aria-selected', 'false'));
    trigger?.setAttribute('aria-selected', 'true');
    $('#drawer-title').textContent = r.symbol;
    $('#drawer-sub').textContent = `${r.broker_label} \u00b7 ${r.instrument_class}`;
    const unitsSource = r.units_estimated ? `estimated (${r.units_source})` : `from ${r.units_source}`;
    const entrySource = { buy_ticket: 'source: buy ticket', statement_first_seen: 'source: statement first-seen; the real buy is earlier', unknown: 'no buy ticket and no statement lists it' }[r.entry_source];
    const incRow = state.data.income.by_asset.find((x) => x.broker === r.broker && x.symbol === r.symbol);
    const divs = (incRow?.lines || []).slice(0, 6);
    $('#drawer-body').innerHTML = `
      <dl class="kv">
        <dt>Units</dt><dd>${units(r.units)}<span class="l2">${esc(unitsSource)}</span></dd>
        <dt>Cost</dt><dd>${money(r.cost_usd)}</dd>
        <dt>Value</dt><dd>${money(r.value_usd)}<span class="l2">as of ${esc(r.as_of || '\u2014')}</span></dd>
        <dt>Gain on cost</dt><dd>${smoney(r.gain_usd)}<span class="l2 ${tone(r.gain_pct)}">${spct(r.gain_pct)}</span></dd>
        <dt>Weight in book</dt><dd>${pct(r.weight_pct)}</dd>
        <dt>Entry</dt><dd>${r.entry_date ? esc(r.entry_source === 'buy_ticket' ? r.entry_date : r.entry_label) : DASH}<span class="l2">${esc(entrySource)}</span></dd>
        <dt>Buy tickets</dt><dd>${r.buy_tickets}</dd>
        <dt>Dividends, net</dt><dd>${r.dividends_gross_usd ? money(r.dividends_net_usd) : DASH}${r.dividends_gross_usd ? `<span class="l2">gross ${money(r.dividends_gross_usd)}, withheld ${money(r.dividends_withheld_usd)}</span>` : ''}</dd>
      </dl>
      <section><h3>Since entry, indexed to 100</h3><div class="chart" id="drawer-chart"><span class="skeleton" style="height:160px"></span></div></section>
      <section><h3>Evidence</h3><div id="drawer-evidence"><span class="skeleton" style="height:120px"></span></div></section>
      <section><h3>Recent dividends</h3>${divs.length ? `<table class="ledger"><thead><tr><th scope="col">Paid</th><th scope="col" class="r">Gross</th><th scope="col" class="r">Withheld</th><th scope="col" class="r">Net</th></tr></thead><tbody>${divs.map((l) => `<tr><td><span class="two"><span>${esc(l.date)}</span><span class="l2">${l.per_share_usd == null ? 'per share not stated' : `${perShare(l.per_share_usd)} a share`}</span></span></td><td class="r">${money(l.gross_usd)}</td><td class="r">${l.withheld_usd == null ? DASH : money(l.withheld_usd)}</td><td class="r">${money(l.net_usd)}</td></tr>`).join('')}</tbody></table>${incRow && !incRow.has_withholding_line ? '<p class="panel-note">This broker reports one amount, so withheld is a dash and net is the amount as reported.</p>' : ''}` : '<div class="empty">No dividend recorded for this holding.</div>'}</section>`;
    const drawer = $('#drawer');
    drawer.hidden = false;
    if (takeFocus) $('#drawer-close').focus();
    const pkey = `${r.broker}/${r.symbol}`;
    const draw = (p) => {
      const el = $('#drawer-chart');
      if (!el || $('#drawer-title').textContent !== r.symbol) return;
      if (p.state !== 'ok') { el.innerHTML = `<div class="empty">${p.state === 'no-entry' ? 'No entry date, so no path.' : `No prices: ${esc(p.error || 'unavailable')}.`}</div>`; return; }
      Charts.line(el, { labels: p.dates.map(dayLabel), series: [{ name: `${p.symbol}, entry = 100`, values: p.indexed, colour: cssVar('--hue') }], format: Charts.fmt.dec(1), tickFormat: Charts.fmt.int, min: Math.min(100, ...p.indexed), reference: { value: 100, label: 'Entry = 100' }, height: 160 });
    };
    if (state.pathCache[pkey]) draw(state.pathCache[pkey]);
    else getJSON(`/api/hub/prices/${encodeURIComponent(r.symbol)}?broker=${encodeURIComponent(r.broker)}`).then((p) => { state.pathCache[pkey] = p; draw(p); }).catch((err) => { const el = $('#drawer-chart'); if (el) el.innerHTML = `<div class="error">Couldn\u2019t load prices (${esc(err.message)}).</div>`; });
    const showEvidence = (card) => {
      const el = $('#drawer-evidence');
      if (el && $('#drawer-title').textContent === r.symbol) el.innerHTML = evidenceList(card);
    };
    if (state.evidence[pkey]) showEvidence(state.evidence[pkey]);
    else getJSON(`/api/hub/evidence/${encodeURIComponent(r.broker)}/${encodeURIComponent(r.symbol)}`).then((c) => { state.evidence[pkey] = c; showEvidence(c); }).catch((err) => { const el = $('#drawer-evidence'); if (el) el.innerHTML = `<div class="error">Couldn\u2019t build the evidence card (${esc(err.message)}).</div>`; });
  }

  function evidenceList(c) {
    const p = c.price;
    const priced = p.state === 'ok';
    const lt = c.last_tranche;
    const res = c.research;
    const before = (w) => `${pct(w.before_pct)} \u2192 ${pct(w.after_pct)}`;
    const researchCell = res
      ? `Tier ${esc(res.tier ?? '\u2014')}<span class="l2">${esc([res.bucket, (res.flags || []).join(', ')].filter(Boolean).join('; ') || 'no bucket or flags')}${res.note ? ` \u00b7 ${esc(res.note)}` : ''}</span>`
      : `${DASH}<span class="l2">no research card for this symbol</span>`;
    return `<dl class="kv">
      <dt>Under its ${esc(priced && p.full_year ? '52-week high' : 'high')}</dt><dd>${priced ? pct(p.under_high_pct) : DASH}<span class="l2">${priced ? `${esc(p.window_label)}: ${money(p.high)} on ${esc(p.high_date)}` : esc(p.error || 'no closes')}</span></dd>
      <dt>Volatility, annualised</dt><dd>${priced ? pct(p.vol_annual_pct) : DASH}<span class="l2">${priced ? `${p.window_closes} daily closes to ${esc(p.last_close_date)}` : ''}</span></dd>
      <dt>From entry</dt><dd>${spct(c.from_entry_pct)}<span class="l2">${c.drawdown_from_entry_pct ? `${pct(c.drawdown_from_entry_pct)} below cost` : 'value at or above cost'}</span></dd>
      <dt>Last tranche</dt><dd>${lt.date ? esc(lt.date) : DASH}<span class="l2">${lt.days_since == null ? esc(lt.source || 'not recorded') : `${lt.days_since} days ago \u00b7 ${esc(lt.source)}`}</span></dd>
      <dt>Class weight, +${money(c.tranche_usd)}</dt><dd>${before(c.class_weight)}<span class="l2">${esc(c.class_weight.label)}</span></dd>
      <dt>Theme weight, +${money(c.tranche_usd)}</dt><dd>${before(c.theme_weight)}<span class="l2">${esc(c.theme_weight.label)}; ticker bucket, look-through pending</span></dd>
      <dt>Position weight, +${money(c.tranche_usd)}</dt><dd>${pct(c.weight_pct)} \u2192 ${pct(c.position_after_pct)}</dd>
      <dt>Research</dt><dd>${researchCell}</dd>
      <dt>Exit trigger</dt><dd>${c.thesis.break ? esc(c.thesis.reason) : 'none written'}${c.thesis.written ? `<span class="l2">written ${esc(c.thesis.written)}</span>` : ''}</dd>
    </dl><p class="panel-note">Evidence as of ${esc(c.as_of || '\u2014')}${c.current ? '' : ', older than the policy allows for an add'}. A card describes the holding; it is not a recommendation. <a href="#decisions">Today\u2019s proposals</a></p>`;
  }

  function closeDrawer() {
    const drawer = $('#drawer');
    if (drawer.hidden) return;
    drawer.hidden = true;
    $$('tr.row[aria-selected="true"]').forEach((x) => x.setAttribute('aria-selected', 'false'));
    const back = state.lastFocus;
    if (back && document.body.contains(back)) back.focus();
    else if (back?.dataset?.key) $(`tr.row[data-key="${CSS.escape(back.dataset.key)}"]`)?.focus();
  }

  // ---------- helpers ----------
  function bindSearch(sel, onChange) {
    const input = $(sel);
    let t = null;
    input.addEventListener('input', () => { clearTimeout(t); t = setTimeout(() => onChange(input.value.trim()), 120); });
    input.addEventListener('keydown', (e) => { if (e.key === 'Escape' && input.value) { e.stopPropagation(); input.value = ''; onChange(''); } });
  }
  function focusEnd(sel) { const el = $(sel); if (!el) return; el.focus(); const n = el.value.length; el.setSelectionRange(n, n); }

  function render() {
    if (!state.data) return;
    const run = { desk: renderDesk, assets: renderAssets, paths: renderPaths, income: renderIncome, risk: renderRisk, analysis: renderAnalysis, decisions: renderDecisions }[state.view];
    run();
  }

  function renderMeta() {
    const m = state.data.meta;
    const brokers = state.data.desk.columns.map((c) => c.label).join(' + ') || 'no broker';
    $('#scope-line').textContent = `${m.synthetic ? 'Synthetic book' : 'Private book'} \u00b7 ${brokers}`;
    $('#stamp').textContent = m.as_of ? `Snapshot ${m.as_of} \u00b7 ${m.position_count} positions` : 'No snapshot loaded';
    $('#footer-note').textContent = m.framing.footer;
  }

  async function boot() {
    $('#menu-button').addEventListener('click', () => {
      const open = !$('#sidebar').classList.contains('open');
      $('#sidebar').classList.toggle('open', open);
      $('#menu-button').setAttribute('aria-expanded', String(open));
      if (open) $('.nav-item[aria-current="page"]')?.focus();
    });
    $('#drawer-close').addEventListener('click', closeDrawer);
    $('.skip')?.addEventListener('click', (e) => { e.preventDefault(); $('#view').focus(); });
    $('#drawer').addEventListener('keydown', (e) => {
      if ((e.key !== 'ArrowDown' && e.key !== 'ArrowUp') || e.target.closest('#drawer-body')) return;
      e.preventDefault();
      stepDrawer(e.key === 'ArrowDown' ? 1 : -1);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (!$('#drawer').hidden) { closeDrawer(); return; }
      if ($('#sidebar').classList.contains('open')) { closeSheet(); $('#menu-button').focus(); }
    });
    window.addEventListener('hashchange', () => { closeDrawer(); setView(location.hash.slice(1)); $('#view').focus({ preventScroll: true }); });
    try {
      state.data = await getJSON('/api/hub');
    } catch (err) {
      $('#view').innerHTML = `<div class="title-row"><div><h1>Assets hub</h1><p class="title-sub">The dataset could not be read.</p></div></div><div class="error">Couldn\u2019t load /api/hub (${esc(err.message)}). <button type="button" class="button text" onclick="location.reload()">Retry</button></div>`;
      $('#stamp').textContent = 'Dataset not loaded';
      return;
    }
    renderMeta();
    setView(location.hash.slice(1) || 'desk');
  }

  boot();
})();
