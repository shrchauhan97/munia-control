(() => {
  'use strict';

  // ------------------------------------------------------------------ dom
  const SVG = 'http://www.w3.org/2000/svg';
  const $ = (selector, root = document) => root.querySelector(selector);

  function add(el, kids) {
    for (const kid of kids) {
      if (kid === null || kid === undefined || kid === false) continue;
      if (Array.isArray(kid)) add(el, kid);
      else el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  function put(el, props, kids) {
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
      else if (key === 'data') Object.assign(el.dataset, value);
      else if (key === 'css') for (const [name, v] of Object.entries(value)) el.style.setProperty(name, v);
      else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'inert') el[key] = value;
      else el.setAttribute(key, value === true ? '' : value);
    }
    return add(el, kids);
  }

  function h(spec, props, ...kids) {
    const [tag, ...classes] = spec.split('.');
    const el = document.createElement(tag || 'div');
    if (classes.length) el.className = classes.join(' ');
    return put(el, props, kids);
  }

  const s = (tag, props, ...kids) => put(document.createElementNS(SVG, tag), props, kids);

  // --------------------------------------------------------------- format
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WHOLE = new Set(['JPY', 'VND']);

  function num(value, places) {
    const n = Number(value);
    if (!Number.isFinite(n)) return String(value ?? '');
    const dp = places === undefined ? (Number.isInteger(n) ? 0 : 2) : places;
    return n.toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp });
  }
  const money = (currency, value, places) => `${currency} ${num(value, places !== undefined ? places : (WHOLE.has(currency) ? 0 : undefined))}`;
  const signed = (value, places) => (Number(value) < 0 ? '−' : '+') + num(Math.abs(Number(value)), places);
  // "AUD 190,000" with the currency code set back, so a column of figures reads as numbers.
  const figure = (value) => {
    const parts = /^([A-Z]{3}) (.+)$/.exec(String(value));
    return parts ? [h('span.ccy', null, parts[1]), ' ' + parts[2]] : String(value);
  };
  const dayOf = (iso) => {
    const [y, m, d] = String(iso).slice(0, 10).split('-').map(Number);
    return Date.UTC(y, m - 1, d || 1) / 864e5;
  };
  const dm = (iso) => {
    const [, m, d] = String(iso).slice(0, 10).split('-').map(Number);
    return `${d} ${MONTHS[m - 1]}`;
  };

  function dmy(iso) {
    if (!iso) return '';
    const [y, m, d] = String(iso).slice(0, 10).split('-').map(Number);
    return `${d} ${MONTHS[m - 1]} ${y}`;
  }
  function monthName(ym) {
    const [y, m] = String(ym).split('-').map(Number);
    return `${MONTHS[m - 1]} ${y}`;
  }
  function clock(iso) {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  }
  function stamp(iso) {
    if (!iso) return 'not yet';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? String(iso) : `${d.getDate()} ${MONTHS[d.getMonth()]}, ${clock(iso)}`;
  }
  const seconds = (ms) => `${(Number(ms || 0) / 1000).toFixed(1)} s`;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function debounce(fn, wait) {
    let timer = null;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), wait);
    };
  }

  // ---------------------------------------------------------------- state
  const saved = (() => {
    try { return JSON.parse(localStorage.getItem('munia-control') || '{}'); } catch { return {}; }
  })();
  const S = {
    data: null, sandbox: null, sandboxBusy: false,
    tab: saved.tab || 'findings', mode: saved.mode || 'finding', role: saved.role || 'ceo',
    open: new Set(saved.open || []), strips: {}, draft: {}, dragging: false, renderedTab: null,
    seen: new Set(), queue: [], draining: false, serverTyping: false, lastRole: null, epoch: null, first: true,
    sheet: null, drawer: null, present: null, auditFilter: 'run', el: {},
    room: false, roomAt: 0, unread: false, more: new Set(),
  };

  // A link can open a given view: #tab=board, #role=cfo, #open=T2, #mode=lane, #present=3, #room=open
  const linked = new URLSearchParams(location.hash.slice(1));
  linked.forEach((value, key) => {
    if (key === 'tab' && ['findings', 'board', 'sandbox', 'audit'].includes(value)) S.tab = value;
    if (key === 'mode' && ['finding', 'lane'].includes(value)) S.mode = value;
    if (key === 'role' && ['ceo', 'cfo', 'cto', 'priya', 'ops'].includes(value)) S.role = value;
    if (key === 'open') S.open = new Set(value.split(',').filter(Boolean));
    if (key === 'present' && /^\d+$/.test(value)) S.present = Number(value);
    if (key === 'room') S.room = value === 'open';
    if (key === 'more') S.more = new Set(value.split(',').filter(Boolean));
  });
  // A link to a finding always lands on it, whatever view was open last.
  if (linked.has('open') && !linked.has('mode')) S.mode = 'finding';

  function persist() {
    try {
      localStorage.setItem('munia-control', JSON.stringify({ tab: S.tab, mode: S.mode, role: S.role, open: [...S.open] }));
    } catch { /* private mode: nothing to keep */ }
  }

  const SHORT = { ceo: 'CEO', cfo: 'CFO', cto: 'CTO', priya: 'PR', ops: 'OPS', agent: 'AO' };
  const handle = (role) => (S.data.roles[role] ? S.data.roles[role].handle : '@AgentOS');
  const can = (permission) => (S.data.permissions[permission] || []).includes(S.role);

  // ------------------------------------------------------------------ api
  async function api(path, body) {
    const options = body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : undefined;
    try {
      const response = await fetch(path, options);
      let data = null;
      try { data = await response.json(); } catch { data = null; }
      return { status: response.status, data };
    } catch {
      return { status: 0, data: { message: 'The control center is not answering. Is the server still running?' } };
    }
  }
  const act = (action, item, params, confirm) => api('/api/action', { role: S.role, action, item, params: params || null, confirm: !!confirm });

  async function load() {
    const { status, data } = await api('/api/state');
    if (status !== 200 || !data) return;
    S.data = data;
    render();
  }

  async function loadSandbox(refresh) {
    if (S.sandboxBusy) return;
    S.sandboxBusy = true;
    if (S.tab === 'sandbox') renderWork();
    const { status, data } = await api('/api/sandbox' + (refresh ? '?refresh=1' : ''));
    S.sandboxBusy = false;
    if (status === 200) S.sandbox = data;
    if (S.tab === 'sandbox') renderWork();
  }

  function connect() {
    const stream = new EventSource('/api/stream');
    const refresh = debounce(load, 50);
    ['hello', 'state', 'message', 'reset'].forEach((kind) => stream.addEventListener(kind, refresh));
    stream.addEventListener('sandbox', () => {
      refresh();
      if (S.tab === 'sandbox' && !S.sandboxBusy) loadSandbox(false);
      else S.sandbox = null;
    });
    stream.addEventListener('typing', (event) => {
      try { S.serverTyping = !!JSON.parse(event.data).on; } catch { S.serverTyping = false; }
      typing(S.serverTyping && !S.queue.length);
    });
  }

  // --------------------------------------------------------------- render
  function render() {
    const d = S.data;
    if (!d) return;
    if (S.epoch !== d.epoch) {
      S.epoch = d.epoch;
      S.seen.clear();
      S.queue.length = 0;
      S.strips = {};
      S.draft = {};
      S.first = true;
      S.lastRole = null;
      S.el.msgs.replaceChildren(S.el.typing);
    }
    renderTop();
    if (!S.dragging) renderWork();
    syncRoom();
    if (S.present !== null) renderPresent();
  }

  function setTab(tab) {
    S.tab = tab;
    persist();
    renderTop();
    renderWork();
    if (tab === 'sandbox' && !S.sandbox) loadSandbox(false);
    $('#work').focus({ preventScroll: true });
  }

  function setRole(role) {
    S.role = role;
    S.strips = {};
    persist();
    renderRoomHead();
    renderWork();
    rebuildMessages();
    S.el.input.placeholder = `Message #finance-ops as ${handle(role)}`;
  }

  // ------------------------------------------------------------------ top
  function renderTop() {
    const d = S.data;
    const awx = d.meta.awx;
    const tabs = [['findings', 'Findings'], ['board', 'Board'], ['sandbox', 'Sandbox'], ['audit', 'Audit']];
    const status = awx.mode === 'live' ? ['live', 'Sandbox live']
      : awx.mode === 'cached' ? ['cached', `Sandbox snapshot, ${stamp(awx.snapshot_at)}`]
        : ['offline', 'Offline rehearsal'];
    $('#top').replaceChildren(
      h('div.brand', null, h('img', { src: '/static/mark.svg', alt: '' }), h('b', null, 'Munia')),
      h('nav.tabs', { role: 'tablist', 'aria-label': 'Views' }, tabs.map(([key, label]) => h('button.tab', {
        role: 'tab', 'aria-selected': String(S.tab === key), data: { cue: 'tab-' + key }, onclick: () => setTab(key),
      }, label))),
      h('div.top-right', null,
        h('button.status', { title: awx.error || `Account ${awx.account}`, onclick: () => setTab('sandbox') }, h('span.mk.' + status[0]), status[1]),
        h('button.btn.small.quiet', { data: { cue: 'reset' }, onclick: askReset }, 'Reset'),
        h('button.btn.small', { onclick: () => openPresent(0) }, 'Present'),
        h('button.btn.small' + (G.on ? '' : '.primary'), { 'aria-pressed': String(G.on), title: 'A guided run: what to say and where to click', onclick: () => (G.on ? stopGuide() : startGuide(0)) }, 'Guide')));
  }

  // ----------------------------------------------------------------- work
  function renderWork() {
    if (!S.data) return;
    const work = $('#work');
    const top = work.scrollTop;
    const active = document.activeElement;
    const focusKey = active && work.contains(active) && active.dataset ? active.dataset.focus : null;
    const caret = focusKey && typeof active.selectionStart === 'number' ? active.selectionStart : null;
    const view = ({ findings: viewFindings, board: viewBoard, sandbox: viewSandbox, audit: viewAudit })[S.tab]();
    const entering = S.renderedTab !== S.tab;
    if (entering) view.classList.add('enter');
    work.replaceChildren(view);
    if (entering) work.style.removeProperty('--tail');
    work.scrollTop = entering ? 0 : top;
    S.renderedTab = S.tab;
    if (focusKey) {
      const again = work.querySelector(`[data-focus="${focusKey}"]`);
      if (again) {
        again.focus({ preventScroll: true });
        if (caret !== null) { try { again.setSelectionRange(caret, caret); } catch { /* not a text field */ } }
      }
    }
  }

  const stateEl = (tone, word) => h('span.state', null, h('span.mk.' + (tone || 'offline')), word);

  function citeEl(cite, label) {
    if (!cite) return null;
    if (cite.kind === 'url' && String(cite.url).startsWith('https://')) {
      return h('a.cite', { href: cite.url, target: '_blank', rel: 'noopener noreferrer', onclick: (event) => event.stopPropagation() }, label || cite.label);
    }
    if (cite.kind !== 'sheet' && cite.kind !== 'pdf') return h('span.muted', null, label || cite.label);
    return h('button.cite', { type: 'button', data: { kind: cite.kind }, onclick: (event) => { event.stopPropagation(); openCite(cite); } }, label || cite.label);
  }

  function table(cols, rows, foot) {
    const cell = (tag, i, content) => h(tag + (cols[i] && cols[i].r ? '.r' : ''), null, content);
    return h('table.tbl', null,
      h('thead', null, h('tr', null, cols.map((c, i) => cell('th', i, c.label !== undefined ? c.label : c)))),
      h('tbody', null, rows.map((row) => h('tr', null, row.map((content, i) => cell('td', i, content))))),
      foot ? h('tfoot', null, h('tr', null, foot.map((content, i) => cell('td', i, content)))) : null);
  }

  // ------------------------------------------------------------- findings
  function viewFindings() {
    const d = S.data;
    const seg = (key, label) => h('button', { 'aria-pressed': String(S.mode === key), data: { cue: 'mode-' + key }, onclick: () => { S.mode = key; persist(); renderWork(); } }, label);
    return h('div.view', null,
      h('header.hero', null,
        h('h1', null, h('span.hero-n', null, d.summary.count), h('span', null, 'findings in Munia’s finance data')),
        h('div.seg', { role: 'group', 'aria-label': 'Arrange by' }, seg('finding', 'By finding'), seg('lane', 'By lane'))),
      S.mode === 'finding' ? h('div.card.traps', null, d.findings.map(findingRow)) : lanesView(d),
      h('p.asof', null, `Extract of ${dmy(d.meta.as_of)}`));
  }

  // One trap is open at a time. Opening one closes the rest in place, so the fold can animate.
  function showOpen() {
    document.querySelectorAll('#work .finding').forEach((el) => {
      const on = S.open.has(el.id.slice(8));
      el.dataset.open = String(on);
      $('.fold', el).inert = !on;
      $('.finding-row', el).setAttribute('aria-expanded', String(on));
    });
  }

  function toggleFinding(id) {
    const now = !S.open.has(id);
    S.open = new Set(now ? [id] : []);
    persist();
    showOpen();
    S.openedAt = performance.now();
    setTimeout(() => (now ? settle(id) : rest(true)), 300);
  }

  // An opened trap always lands the same way, with the headline whole or gone and never half cut:
  // the top of the page if the trap fits there, else the list from its top, else the trap's own row on top.
  function landing(el) {
    const work = $('#work');
    const pane = work.getBoundingClientRect();
    const room = pane.height - (G.on ? 170 : 16);
    const offset = (node) => node.getBoundingClientRect().top - pane.top + work.scrollTop;
    // Measured as they will be once every fold has finished moving.
    let top = offset(el);
    for (let prev = el.previousElementSibling; prev; prev = prev.previousElementSibling) top -= $('.fold', prev).offsetHeight;
    const height = $('.finding-row', el).offsetHeight + $('.fold > div', el).scrollHeight;
    const fits = (scroll) => top >= scroll && top + height - scroll <= room;
    return [0, offset(el.parentElement) - 8].find(fits) ?? top - 8;
  }

  function settle(id, smooth = true) {
    const el = document.getElementById('finding-' + id);
    const work = $('#work');
    if (!el || !S.open.has(id)) return;
    const to = landing(el);
    // Room to scroll that far, even for the last trap in the list.
    const tail = parseFloat(work.style.getPropertyValue('--tail')) || 0;
    work.style.setProperty('--tail', `${Math.max(0, Math.ceil(to + work.clientHeight - (work.scrollHeight - tail)))}px`);
    work.scrollTo({ top: to, behavior: smooth ? 'smooth' : 'instant' });
  }

  // Nothing open: back to the top of the list.
  function rest(smooth) {
    const work = $('#work');
    if (S.open.size) return;
    work.scrollTo({ top: 0, behavior: smooth ? 'smooth' : 'instant' });
    setTimeout(() => { if (!S.open.size) work.style.removeProperty('--tail'); }, smooth ? 400 : 0);
  }

  function openFinding(id) {
    S.present = null;
    renderPresent();
    S.tab = 'findings';
    S.mode = 'finding';
    S.open = new Set([id]);
    persist();
    renderTop();
    renderWork();
    S.openedAt = performance.now();
    settle(id);
  }

  const chevron = () => s('svg', { class: 'chev', viewBox: '0 0 16 16', fill: 'none', 'aria-hidden': 'true' },
    s('path', { d: 'M6 3.5 10.5 8 6 12.5', stroke: 'currentColor', 'stroke-width': '1.5', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));

  function findingRow(f) {
    const open = S.open.has(f.id);
    return h('div.finding', { id: 'finding-' + f.id, data: { open: String(open) } },
      h('button.finding-row', { 'aria-expanded': String(open), onclick: () => toggleFinding(f.id) },
        h('span.n', null, String(f.n).padStart(2, '0')),
        h('span.what', null, f.title),
        h('span.figure', { title: f.figure.note }, figure(f.figure.value)),
        stateEl(f.state.tone, f.state.word),
        chevron()),
      h('div.fold', { inert: !open }, h('div', null, findingBody(f))));
  }

  // The line each seat needs, led by the same disc that speaks in the channel.
  const seat = (role, text) => h('p.seat', null, h('i.av', { title: `For the ${SHORT[role]}` }, SHORT[role]), h('span', null, text));

  // An opened trap reads top to bottom: the picture, one line per seat, what can be done, then the sources.
  // Anything longer sits behind a control in the last row, one panel open at a time.
  function findingBody(f) {
    const d = S.data;
    const items = f.items.map((id) => d.items.find((entry) => entry.id === id)).filter(Boolean);
    const tool = TOOLS[f.id](f, d);
    const seen = new Set();
    const sources = [...f.evidence, ...items].map((e) => e.cite).filter((cite) => cite && !seen.has(cite.label) && seen.add(cite.label));
    const panels = [['data', 'What the data shows', () => [
      h('ul.shown', null, f.evidence.map((e) => h('li', null, h('span', null, e.text), citeEl(e.cite)))), tool.data ? tool.data() : null,
    ]], ...(tool.panels || [])];
    const openKey = panels.map(([key]) => `${f.id}:${key}`).find((key) => S.more.has(key));
    const flip = (key) => {
      const on = S.more.has(key);
      panels.forEach(([other]) => S.more.delete(`${f.id}:${other}`));
      if (!on) S.more.add(key);
      renderWork();
    };
    return h('div.finding-body', null,
      h('div.tool', null, tool.picture),
      h('div.seats', null, seat('ceo', f.ceo), seat('cfo', f.cfo)),
      items.length ? h('div.queue', null, items.map((item) => itemRow(item, true))) : null,
      h('div.proof', null,
        h('ul.evidence', { 'aria-label': 'Sources' }, sources.slice(0, 2).map((cite) => h('li', null, citeEl(cite)))),
        panels.map(([key, label]) => h('button.more-btn', { 'aria-expanded': String(openKey === `${f.id}:${key}`), onclick: () => flip(`${f.id}:${key}`) }, label)),
        h('span.push'),
        tool.buttons || null,
        h('button.btn.small.quiet', { title: `“${f.ask}” as ${handle(S.role)}`, onclick: () => send(f.ask) }, 'Ask the channel')),
      openKey ? h('div.panel-in', null, panels.find(([key]) => `${f.id}:${key}` === openKey)[2]()) : null);
  }

  // Held items with no button of their own still get one, so the refusal can be shown live.
  const TRY = {
    orchard: { key: 'stage_invoice', label: 'Try to invoice', permission: 'stage_invoice' },
    nishikawa_po: { key: 'finalize_invoice', label: 'Try to finalise', permission: 'finalize_invoice' },
  };

  function actionButton(item, action, lead) {
    const strong = lead && can(action.permission) && !action.key.startsWith('request_') && action !== TRY[item.id];
    return h('button.btn.small' + (strong ? '.primary' : ''), { data: { cue: `act-${item.id}-${action.key}` }, onclick: (event) => runAction(event.currentTarget, item.id, action) }, action.label);
  }

  function itemRow(item, sourced) {
    const strip = S.strips[item.id];
    const actions = [];
    if (item.action) actions.push(actionButton(item, item.action, true));
    (item.more || []).forEach((action) => actions.push(actionButton(item, action, false)));
    if (!item.action && TRY[item.id]) actions.push(actionButton(item, TRY[item.id], false));
    const receipt = item.receipt;
    // In the queue a row is one line: its name and source. The state says why, and the reason stays on hover and in the trap.
    const queued = sourced === 'lane';
    return h('div.item', { id: 'item-' + item.id },
      h('div.main', { title: [item.reason, item.sub].filter(Boolean).join(' ') || null }, h('b', null, item.title, queued ? citeEl(item.cite) : null),
        queued || (sourced === true && ['ready', 'done'].includes(item.lane)) ? null
          : h('span', null, item.reason, sourced === true || !item.cite ? null : [' ', citeEl(item.cite)])),
      h('div.amt', null, item.amount ? [figure(money(item.amount.currency, item.amount.value)), item.amount.per ? h('small', null, 'a ' + item.amount.per) : null] : null),
      stateEl(item.lane, item.state),
      h('div.acts', null, actions),
      receipt ? h('div.strip' + (receipt.mode === 'live' ? '.pos' : ''), null,
        h('b', null, receipt.state), h('span', null, receipt.id ? h('span.mono', null, receipt.id) : 'Nothing was sent to Airwallex.'),
        h('button.cite', { onclick: () => openReceipt(receipt) }, 'View receipt')) : null,
      strip ? stripEl(strip) : null);
  }

  const stripEl = (strip) => h('div.strip' + (strip.tone ? '.' + strip.tone : ''), { role: 'status' },
    h('b', null, strip.label), h('span', null, strip.text), strip.audit ? h('span.mono', null, `audit #${strip.audit}`) : null);

  function lanesView(d) {
    const groups = [
      ['ready', 'Ready', (i) => i.lane === 'ready', 'Nothing is waiting to be staged.'],
      ['held', 'Held', (i) => i.lane === 'held' || i.lane === 'blocked', 'Nothing is held.'],
      ['human', 'For a person', (i) => i.lane === 'human', 'Nothing is waiting on a person.'],
      ['done', 'Done in this run', (i) => i.lane === 'done', 'Nothing has been released in this run yet.'],
    ];
    return h('div.lanes', null, groups.map(([tone, label, test, empty]) => {
      const rows = d.items.filter(test);
      return h('section.lane.card', null,
        h('header', null, h('span.mk.' + tone), label, h('span', null, rows.length)),
        rows.length ? rows.map((item) => itemRow(item, 'lane')) : h('div.empty', null, empty));
    }));
  }

  // ------------------------------------------------- tools inside findings
  function barChart(series, cap, currency) {
    const over = series.filter((p) => p.over > 0).length;
    const max = Math.max(cap, ...series.map((p) => p.total)) * (over ? 1.24 : 1.1) || 1;
    const part = (value) => `${(value / max) * 100}%`;
    return h('div.bars', { role: 'img', 'aria-label': `Monthly spend against a limit of ${money(currency, cap)}. ${over} of ${series.length} months are over.` },
      h('div.plot', null,
        h('div.capline', { css: { bottom: part(cap) } }),
        series.map((p) => h('div.col', null, h('div.bar' + (p.over > 0 ? '.over' : ''),
          { css: p.over > 0 ? { height: part(p.total), '--cap': `${(cap / p.total) * 100}%` } : { height: part(p.total) } },
          p.over > 0 ? h('span', null, num(p.total, 0)) : null)))),
      h('div.axis', null, series.map((p) => h('span', null, MONTHS[Number(String(p.month).slice(5, 7)) - 1]))));
  }

  function compare(rows) {
    const max = Math.max(...rows.map((r) => r.value)) || 1;
    return h('div.cmp', null, rows.map((r) => h('div.row', null,
      h('span', null, r.label),
      h('div.track', null, h('div.fill' + (r.tone ? '.' + r.tone : ''), { css: { width: `${Math.max(0.5, (r.value / max) * 100)}%` } })),
      h('span.v', null, figure(r.text)))));
  }

  // Coastline on a calendar: each row runs from the written confirmation to the day the invoice falls due.
  function timeline(f, d) {
    const sc = f.scenarios;
    const co = d.board.coastline;
    const rows = [['On target', sc.target, false], ['Three weeks late', sc.slip, false]];
    if (sc.confirmed) rows.push(['Confirmed', sc.confirmed, true]);
    const dates = rows.flatMap(([, when]) => [when.confirmed, when.due]).concat(sc.latest_for_december).sort();
    const months = [];
    let [y, m] = dates[0].slice(0, 7).split('-').map(Number);
    for (;;) {
      const key = `${y}-${String(m).padStart(2, '0')}`;
      months.push(key);
      if (key >= dates[dates.length - 1].slice(0, 7)) break;
      m += 1;
      if (m > 12) { m = 1; y += 1; }
    }
    const next = (key) => { const [ky, km] = key.split('-').map(Number); return Date.UTC(ky, km, 1) / 864e5; };
    // The track runs from ten days before the first date to ten days after the last, so the bars fill it.
    const from = Math.max(dayOf(months[0]), dayOf(dates[0]) - 10);
    const to = Math.min(next(months[months.length - 1]), dayOf(dates[dates.length - 1]) + 10);
    const span = to - from;
    const at = (days) => `${((days - from) / span) * 100}%`;
    const wide = (days) => `${(days / span) * 100}%`;
    const band = (key) => {
      const left = Math.max(from, dayOf(key));
      return { '--l': at(left), '--w': wide(Math.min(to, next(key)) - left) };
    };
    return h('div.tl', { role: 'img', 'aria-label': rows.map(([name, when]) => `${name}: confirmed ${dmy(when.confirmed)}, due ${dmy(when.due)}`).join('. ') },
      h('div.tl-row.tl-head', null, h('span'),
        h('div.tl-track', null, months.map((key) => h('span.tl-month' + (key === co.december ? '.on' : ''), { css: band(key) }, monthName(key))),
          h('span.tl-cut', { title: 'The last day a written confirmation still falls due in December', css: { '--l': at(dayOf(sc.latest_for_december)) } }, dm(sc.latest_for_december))), h('span')),
      rows.map(([name, when, real]) => {
        const lands = when.month === co.december;
        return h('div.tl-row', null,
          h('span.tl-name', null, name),
          h('div.tl-track', null,
            months.map((key) => h('i.tl-band' + (key === co.december ? '.on' : ''), { css: band(key) })),
            h('i.tl-mark', { css: { '--l': at(dayOf(sc.latest_for_december)) } }),
            h('i.tl-bar' + (lands ? '.in' : '.out') + (real ? '' : '.striped'), { css: { '--l': at(dayOf(when.confirmed)), '--w': wide(dayOf(when.due) - dayOf(when.confirmed)) } })),
          h('span.tl-when', null, h('span.mono', null, `${dm(when.confirmed)} → ${dm(when.due)}`), stateEl(lands ? 'ready' : 'held', monthName(when.month))));
      }));
  }

  // A chain of checks: filled where it passed, a red dot where it is stuck, a ring where it has not been reached.
  function stepper(steps, name) {
    const mark = { done: 'human', stuck: 'blocked', todo: 'offline' };
    return h('div.chainrow' + (name ? '' : '.solo'), null,
      name ? h('span.chain-name', null, name) : null,
      h('ol.steps-row', null, steps.map((step) => h('li.' + step.tone, null,
        h('i.mk.' + mark[step.tone]), h('b', null, step.label), step.note ? h('span', null, step.note) : null))));
  }

  // The supplier run as bars against the most one local transfer can carry.
  function runBars(run) {
    const max = Math.max(run.rail_max, ...run.lines.map((line) => line.amount)) * 1.03;
    const part = (value) => `${(value / max) * 100}%`;
    const short = { rail: `Above ${money('VND', run.rail_max)} for one transfer`, bank_change: 'Bank details changed by email' };
    return h('div.runbars', { role: 'img', 'aria-label': run.lines.map((line) => `${line.payee} ${money(line.currency, line.amount)}${line.flags.length ? ', flagged' : ''}`).join('. ') },
      run.lines.map((line) => {
        const over = line.amount > run.rail_max;
        const held = line.flags.some((flag) => flag.key === 'bank_change');
        return h('div.row', null,
          h('span.name', null, line.payee),
          h('div.track', null,
            h('i.fill' + (over ? '.over' : held ? '.striped' : ''), { css: over ? { width: part(line.amount), '--cap': `${(run.rail_max / line.amount) * 100}%` } : { width: part(line.amount) } }),
            h('i.capmark', { css: { left: part(run.rail_max) } })),
          h('span.v', null, figure(money(line.currency, line.amount))),
          line.flags.length ? stateEl(over ? 'blocked' : 'held', line.flags.map((flag) => short[flag.key] || flag.text).join('. ')) : h('span'));
      }));
  }

  // Each returns the picture, and optionally: panels for the last row, extra buttons, and more for the data panel.
  const TOOLS = {
    T1(f) {
      const q = f.quote;
      return { picture: stepper([
        { label: 'Quoted', note: dmy(q.issued), tone: 'done' },
        { label: 'Signed', note: q.signed ? '' : `Unsigned. Lapses ${dmy(q.valid_until)}`, tone: q.signed ? 'done' : 'stuck' },
        { label: 'Invoiced', tone: 'todo' },
      ]) };
    },

    T2(f, d) {
      return {
        picture: timeline(f, d),
        buttons: d.meta.addons['status:decision_brief'] ? h('button.btn.small', {
          data: { cue: 'brief' }, title: 'Five recorded lenses on the same contract terms. Advice only.', onclick: (event) => openBrief(event.currentTarget),
        }, 'Get a second opinion') : null,
      };
    },

    T3(f, d) {
      const hs = f.hoshino;
      const first = d.items.find((entry) => entry.id === 'hoshino_q1') || {};
      const chains = [];
      if (f.stuck) {
        chains.push(stepper([
          { label: 'Invoiced', note: `${f.stuck.no}, due ${dmy(f.stuck.due)}`, tone: 'done' },
          { label: 'PO number', note: 'Missing', tone: 'stuck' },
          { label: 'Paid', note: `${f.stuck.days_overdue} days late`, tone: 'todo' },
        ], f.stuck.customer));
      }
      chains.push(stepper([
        { label: 'Order signed', tone: 'done' },
        { label: 'PO number', note: f.po, tone: 'done' },
        { label: 'Invoiced', note: first.state, tone: first.receipt ? 'done' : 'todo' },
      ], String(first.title || 'Hoshino').split(',')[0]));

      const usage = () => {
        const MAX = 250000;
        const readout = h('output', null, num(hs.usage));
        const over = h('div.val', null, num(hs.overage_units));
        const fee = h('div.val', null, money('JPY', hs.overage));
        const post = async (value, done) => {
          const { status, data } = await act('set_usage', null, { value });
          if (status === 200 && data.hoshino) {
            over.textContent = num(data.hoshino.overage_units);
            fee.textContent = money('JPY', data.hoshino.overage);
          }
          if (done) { S.dragging = false; load(); }
        };
        const later = debounce(post, 90);
        const range = h('input', {
          type: 'range', min: 0, max: MAX, step: 1000, value: hs.usage, data: { focus: 'usage' },
          'aria-label': 'Resolved conversations in the first quarter',
          css: { '--p': `${Math.min(100, (hs.usage / MAX) * 100)}%` },
          oninput: (event) => {
            S.dragging = true;
            const value = Number(event.target.value);
            readout.textContent = num(value);
            event.target.style.setProperty('--p', `${(value / MAX) * 100}%`);
            later(value, false);
          },
          onchange: (event) => post(Number(event.target.value), true),
        });
        return [h('h3', null, 'Hoshino resolved conversations, first quarter'),
          h('div.slider', null, range, readout),
          h('div.outs', null,
            h('div', null, h('div.lab', null, 'Included'), h('div.val', null, num(hs.included))),
            h('div', null, h('div.lab', null, 'Above it'), over),
            h('div', null, h('div.lab', null, `Overage at JPY ${num(hs.overage_rate)} each`), fee),
            h('div', null, h('div.lab', null, 'Invoiced after'), h('div.val', null, dmy(hs.overage_invoice_after))))];
      };
      const schedule = () => [h('h3', null, 'Hoshino billing schedule from the signed order'), h('div.tablewrap', null, table(
        ['Quarter', 'Period', { label: 'Monthly fee', r: true }, { label: 'Billed in advance', r: true }, 'Invoice date', 'Due'],
        hs.quarters.map((q) => [`Q${q.n}`, `${dmy(q.start)} to ${dmy(q.end)}`, money('JPY', q.months[0]), money('JPY', q.base), dmy(q.issue), dmy(q.due)]),
        ['Year one', '', '', money('JPY', hs.year_total), '', '']))];
      return { picture: chains, panels: [['usage', 'Usage what-if', usage]], data: schedule };
    },

    T4(f) {
      const run = f.run;
      return {
        picture: runBars(run),
        data: () => [h('h3', null, `${monthName(run.month)} run, prepared and checked`), h('div.tablewrap', null, table(
          ['Payee', { label: 'Amount', r: true }, 'Due', 'Check'],
          run.lines.map((line) => [
            [line.payee, ' ', citeEl(line.cite, 'source')],
            money(line.currency, line.amount),
            h('span.nowrap', null, dmy(line.due)),
            line.flags.length ? line.flags.map((flag) => h('span.sub.flagged', null, flag.text)) : h('span.muted', null, 'No flags'),
          ]),
          ['Total', money('VND', run.total), '', 'Released by a person in the Airwallex Dashboard']))],
      };
    },

    T5(f, d) {
      const replay = f.replay;
      const verdict = (over, text) => h('div.verdict', null, h('span.mk.' + (over ? 'blocked' : 'ready')), over ? text : 'None over');
      const chart = (key) => {
        const p = replay[key];
        return h('div.chart', null,
          h('header', null, h('b', null, p.title.replace(/ cards?$/, '')), h('span', null, `Limit ${money(p.currency, p.cap)}`)),
          barChart(p.series, p.cap, p.currency),
          verdict(p.breaches, `${p.breaches} of ${p.months} months over`));
      };
      // Sales travel is one card a person, so each dot is one person's month.
      const travel = replay.travel;
      const months = [...new Set(travel.series.map((p) => p.month))].sort();
      const dots = h('div.chart', null,
        h('header', null, h('b', null, travel.title.replace(/ cards?$/, '')), h('span', null, `Limit ${money(travel.currency, travel.cap)}`)),
        h('div.bars', { role: 'img', 'aria-label': `${travel.breaches} of ${travel.months} person-months above ${money(travel.currency, travel.cap)}` },
          h('div.plot.dots', null, months.map((month) => h('div.col', null, travel.series.filter((p) => p.month === month).map((p) =>
            h('i' + (p.over > 0 ? '.over' : ''), { title: `${p.cardholder}, ${monthName(p.month)}: ${money(travel.currency, p.total)}` }))))),
          h('div.axis', null, months.map((month) => h('span', null, MONTHS[Number(month.slice(5, 7)) - 1])))),
        verdict(travel.breaches, `${travel.breaches} of ${travel.months} person-months over`));

      const fields = [
        ['card_approval_threshold_usd', 'CFO approves above'], ['cap_cloud', 'Cloud'], ['cap_ads', 'Ads'],
        ['cap_software', 'Software'], ['cap_software_tx', 'Per software charge'], ['cap_travel', 'Travel, SGD'],
      ];
      const limits = () => {
        const dirty = () => fields.some(([key]) => S.draft[key] !== undefined && String(S.draft[key]) !== String(d.policy[key]));
        const moved = fields.some(([key]) => String(d.policy[key]) !== String(d.policy_default[key]));
        const apply = h('button.btn.small' + (can('edit_policy') ? '.primary' : ''), { disabled: !dirty(), onclick: (event) => applyPolicy(event.currentTarget) }, 'Apply limits');
        const strip = S.strips.policy;
        return [h('h3', null, 'Limits a month, in USD'),
          h('div.fields', null, fields.map(([key, label]) => {
            const value = S.draft[key] !== undefined ? S.draft[key] : d.policy[key];
            return h('div.field', null, h('label', { for: 'policy-' + key }, label),
              h('input' + (String(value) !== String(d.policy[key]) ? '.changed' : ''), {
                id: 'policy-' + key, type: 'text', inputmode: 'numeric', autocomplete: 'off', value, data: { focus: key },
                oninput: (event) => {
                  S.draft[key] = event.target.value.replace(/[^\d.]/g, '');
                  if (event.target.value !== S.draft[key]) event.target.value = S.draft[key];
                  event.target.classList.toggle('changed', S.draft[key] !== String(d.policy[key]));
                  apply.disabled = !dirty();
                },
                onkeydown: (event) => { if (event.key === 'Enter' && dirty()) applyPolicy(apply); },
              }));
          })),
          h('div.askrow', null, apply,
            moved ? h('button.btn.small.quiet', { onclick: (event) => applyPolicy(event.currentTarget, d.policy_default) }, 'Back to the memo’s limits') : null,
            h('span', null, 'Only the CFO can change a limit.')),
          strip ? stripEl(strip) : null];
      };
      const charges = () => [h('h3', null, `Software charges above ${money('USD', f.software.per_transaction)} each`),
        h('div.tablewrap', null, table(
          ['Date', 'Merchant', 'Cardholder', { label: 'Amount', r: true }, 'Source'],
          f.software.over.map((row) => [dmy(row.date), row.merchant, row.cardholder, money(row.currency, row.amount), citeEl(row.cite)]))),
        h('p.hint', null, 'No receipt: ', f.missing_receipts.map((row, i) => [i ? ' ' : '', citeEl(row.cite, `${row.merchant}, ${money(row.currency, row.amount)}`)]))];
      return { picture: h('div.charts', null, chart('cloud'), chart('ads'), chart('software'), dots), panels: [['limits', 'Change the limits', limits]], data: charges };
    },

    T6(f) {
      const b = f.budget;
      return { picture: compare([
        { label: 'As typed', value: b.stated_total, text: money('USD', b.stated_total, 0), tone: 'striped' },
        { label: 'Units corrected', value: b.corrected_total, text: money('USD', b.corrected_total, 0) },
      ]) };
    },

    T7(f, d) {
      const w = d.board.flows.window;
      return {
        picture: [h('h3', null, `${dm(w.from)} to ${dmy(w.to)}, in USD`), compare([
          { label: 'Contracted in', value: w.in_usd, text: money('USD', w.in_usd, 0), tone: 'pos' },
          { label: 'Scheduled out', value: w.out_usd, text: money('USD', w.out_usd, 0) },
        ])],
        buttons: h('button.btn.small', { onclick: () => setTab('board') }, 'Open the board view'),
      };
    },
  };

  async function applyPolicy(button, values) {
    const d = S.data;
    const changes = {};
    if (values) {
      Object.keys(values).forEach((key) => { if (String(values[key]) !== String(d.policy[key])) changes[key] = values[key]; });
    } else {
      Object.keys(S.draft).forEach((key) => { if (S.draft[key] !== '' && String(S.draft[key]) !== String(d.policy[key])) changes[key] = Number(S.draft[key]); });
    }
    if (!Object.keys(changes).length) return;
    busy(button, true);
    const { status, data } = await act('set_policy', null, changes);
    busy(button, false);
    if (status === 200) {
      S.draft = {};
      delete S.strips.policy;
      await load();
    } else {
      S.strips.policy = refusalStrip(status, data);
      renderWork();
    }
  }

  // -------------------------------------------------------------- actions
  function busy(button, on) {
    if (!button) return;
    button.disabled = on;
    const spin = $('.spin', button);
    if (on && !spin) button.prepend(h('span.spin'));
    if (!on && spin) spin.remove();
  }

  function refusalStrip(status, data) {
    const body = data || {};
    if (body.decision === 'HARD_GATE_REFUSAL') return { tone: 'neg', label: 'Refused for every role', text: body.message, audit: body.audit_id };
    if (status === 403) return { tone: 'neg', label: 'Blocked', text: body.message, audit: body.audit_id };
    if (status === 409) return { tone: 'warn', label: 'Held by policy', text: body.message, audit: body.audit_id };
    return { tone: '', label: 'Not done', text: body.message || 'The request did not go through.' };
  }

  async function runAction(button, itemId, action) {
    busy(button, true);
    const { status, data } = await act(action.key, itemId, null, false);
    busy(button, false);
    if (status === 200 && data && data.preview) return openSheet(itemId, action, data.preview);
    if (status === 200 && data && data.receipt) return openReceipt(data.receipt);
    if (status === 200) {
      if (data && data.result) return openResult(data.result);
      return load();
    }
    S.strips[itemId] = refusalStrip(status, data);
    renderWork();
    const row = document.getElementById('item-' + itemId);
    if (row && S.tab === 'findings') row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    return null;
  }

  // The recorded second opinion: the server posts a summary in the room and returns the full brief.
  async function openBrief(button) {
    busy(button, true);
    const { status, data } = await act('decision_brief', null, null, false);
    busy(button, false);
    if (status === 200 && data && data.result) openResult(data.result);
  }

  // ---------------------------------------------------------------- sheet
  function jsonView(value) {
    const pre = h('pre.inset');
    JSON.stringify(value === undefined ? null : value, null, 2).split('\n').forEach((line, i) => {
      const match = line.match(/^(\s*)"([^"]+)":(.*)$/);
      if (i) pre.append('\n');
      if (match) pre.append(match[1], h('span.k', null, `"${match[2]}"`), ':' + match[3]);
      else pre.append(line);
    });
    return pre;
  }

  function receiptEl(receipt) {
    const live = receipt.mode === 'live';
    const rows = [...(receipt.rows || [])];
    if (receipt.request_id) rows.push({ label: 'Request ID', value: receipt.request_id });
    if (receipt.audit_id) rows.push({ label: 'Audit entry', value: `#${receipt.audit_id}` });
    if (receipt.by) rows.push({ label: 'Released by', value: handle(receipt.by) });
    return h('div.receipt' + (live ? '' : '.rehearsal'), null,
      h('header', null, h('span.mk.done'), receipt.state, h('time', null, clock(receipt.at))),
      h('dl', null, rows.map((row) => [h('dt', null, row.label), h('dd', null, row.value)])),
      h('div.cmd', null, receipt.command, receipt.ms ? ` · ${seconds(receipt.ms)}` : '',
        receipt.calls && receipt.calls.length ? ` · ${receipt.calls.length} CLI call${receipt.calls.length === 1 ? '' : 's'}` : ''),
      receipt.warning ? h('div.warnline', null, receipt.warning) : null,
      receipt.link ? h('div.cmd', null, h('a', { href: receipt.link, target: '_blank', rel: 'noopener noreferrer' }, 'Open the hosted invoice in the sandbox')) : null);
  }

  function dryLine(dry) {
    if (!dry) return null;
    if (dry.ok && dry.mode === 'dry-run') return h('div.dry', null, h('span.mk.ready'), `Dry run accepted by the CLI in ${seconds(dry.ms)}. Nothing was created.`);
    if (dry.mode === 'offline') return h('div.dry', null, h('span.mk.offline'), 'Offline rehearsal. The dry run was not sent.');
    return h('div.dry', null, h('span.mk.blocked'), `Dry run did not pass: ${dry.error || 'no answer from the CLI'}`);
  }

  function openSheet(itemId, action, preview) {
    S.sheet = { itemId, action, preview, phase: 'preview', receipt: null, problem: '', attested: false,
      params: preview.kind === 'golive' ? { date: preview.chosen.confirmed } : null };
    renderSheet(true);
  }
  function openReceipt(receipt) {
    S.sheet = { itemId: receipt.item, action: null, preview: { title: receipt.title, kind: 'receipt' }, phase: 'done', receipt, problem: '' };
    renderSheet(true);
  }
  function openResult(result) {
    S.sheet = { itemId: null, action: null, preview: Object.assign({ kind: 'result' }, result), phase: 'done', receipt: null, problem: '' };
    renderSheet(true);
  }
  function askReset() {
    S.sheet = { itemId: null, action: { key: 'reset' }, phase: 'preview', receipt: null, problem: '', preview: {
      kind: 'reset', title: 'Reset this run', confirm_label: 'Reset',
      steps: ['Clear this run’s messages, staged inputs, limit changes and receipts',
        'Close the cards this run issued in the sandbox, delete its draft invoices and void the finalised ones',
        'Keep every row of the audit log'] } };
    renderSheet(true);
  }
  function closeSheet() {
    S.sheet = null;
    S.el.sheetSlot.replaceChildren();
  }

  async function pickGoLive(date) {
    const sheet = S.sheet;
    if (!sheet || !date) return;
    const { status, data } = await act('confirm_golive', sheet.itemId, { date }, false);
    if (S.sheet !== sheet) return;
    if (status === 200 && data.preview) {
      sheet.preview = data.preview;
      sheet.params = { date: data.preview.chosen.confirmed };
      sheet.problem = '';
    } else {
      sheet.problem = (data && data.message) || 'That date was not accepted.';
    }
    renderSheet(false);
  }

  async function confirmSheet(button) {
    const sheet = S.sheet;
    if (!sheet || sheet.phase !== 'preview') return;
    busy(button, true);
    const { status, data } = await act(sheet.action.key, sheet.itemId, sheet.params, true);
    if (S.sheet !== sheet) return;
    if (status === 200 && data && data.receipt) {
      sheet.phase = 'done';
      sheet.receipt = data.receipt;
      renderSheet(false);
    } else if (status === 200) {
      closeSheet();
    } else if (status === 403 || status === 409) {
      closeSheet();
      if (sheet.itemId) S.strips[sheet.itemId] = refusalStrip(status, data);
    } else {
      sheet.problem = (data && data.message) || 'The request did not go through.';
      renderSheet(false);
    }
    load();
  }

  function sheetBody(sheet) {
    const p = sheet.preview;
    if (sheet.phase === 'done') {
      if (sheet.receipt) {
        return [h('div', null, receiptEl(sheet.receipt)),
          sheet.receipt.calls && sheet.receipt.calls.length ? h('div', null, h('h3', null, 'CLI calls behind this receipt'),
            table(['Command', 'Result', { label: 'Time', r: true }], sheet.receipt.calls.map((call) => [h('span.mono', null, call.command), call.ok ? call.mode : (call.error || 'failed'), seconds(call.ms)]))) : null];
      }
      return [p.text ? h('p', null, p.text) : null,
        p.rows ? table(p.columns || ['Check', 'Result'], p.rows) : null,
        p.strip ? h('div.strip' + (p.strip.tone ? '.' + p.strip.tone : ''), null, h('b', null, p.strip.label), h('span', null, p.strip.text)) : null,
        p.note ? h('p.small', null, p.note) : null];
    }
    const out = [];
    if (p.kind === 'golive') {
      const c = p.chosen;
      out.push(h('div', null, h('h3', null, 'What the order form calls go-live'), h('p.small', null, `“${p.definition}”`)));
      out.push(h('div', null, h('h3', null, 'Date of the written confirmation'),
        h('div.dates', null,
          p.options.map((option) => h('button.btn.small', { 'aria-pressed': String(option.confirmed === c.confirmed), onclick: () => pickGoLive(option.confirmed) },
            `${option.label}, ${dmy(option.confirmed)}`)),
          h('input', { type: 'date', value: c.confirmed, 'aria-label': 'Another date', onchange: (event) => pickGoLive(event.target.value) }))));
      out.push(h('div.strip' + (c.in_december ? '.pos' : '.warn'), null, h('b', null, `Due ${dmy(c.due)}`),
        h('span', null, c.in_december ? `Net ${p.net_days} days from the confirmation. The invoice lands in December.`
          : `Net ${p.net_days} days from the confirmation. The invoice lands outside December. The last day that still works is ${dmy(p.latest_for_december)}.`)));
    }
    if (p.kind === 'attest') {
      out.push(h('dl.kv', null, p.facts.map((fact) => [h('dt', null, fact.label), h('dd', null, fact.value)])));
      out.push(h('label.attest', null,
        h('input', { type: 'checkbox', checked: !!sheet.attested, onchange: (event) => { sheet.attested = event.target.checked; renderSheet(false); } }),
        h('span', null, p.statement)));
    }
    if (p.steps && p.steps.length) out.push(h('div', null, h('h3', null, 'What happens'), h('ol.steps', null, p.steps.map((step) => h('li', null, step)))));
    if (p.checks && p.checks.length) {
      out.push(h('div', null, h('h3', null, 'Checked before sending'),
        h('ul.checks', null, p.checks.map((check) => h('li' + (p.warning && check === p.warning ? '.warn' : ''), null, check)))));
    }
    if (p.replay) out.push(h('div', null, h('h3', null, p.replay.title), h('div.mini.narrow', null, barChart(p.replay.series, p.replay.cap, p.replay.currency))));
    if (p.command) {
      out.push(h('div', null, h('h3', null, 'Request'),
        h('div.cmdline', null, p.command, p.count > 1 ? h('span.muted', null, `× ${p.count}, one per cardholder`) : null),
        dryLine(p.dry_run),
        p.payload ? jsonView(p.payload) : null));
      if (p.lines) out.push(h('div', null, h('h3', null, 'Line items, added to the draft'), jsonView(p.lines)));
    }
    if (sheet.problem) out.push(h('p.problem', { role: 'alert' }, sheet.problem));
    return out;
  }

  function renderSheet(entering) {
    const sheet = S.sheet;
    if (!sheet) return;
    const p = sheet.preview;
    const done = sheet.phase === 'done';
    // A write is confirmed only after its dry run passed. Offline rehearsal sends neither.
    const failedDry = !!p.dry_run && !p.dry_run.ok && p.dry_run.mode !== 'offline';
    const blocked = (p.kind === 'attest' && !sheet.attested) || failedDry;
    const parts = [
      h('header', null,
        h('div', null, h('h2', null, done && sheet.receipt ? sheet.receipt.title : p.title),
          p.cite ? h('p', null, 'Source: ', citeEl(p.cite)) : null),
        p.total !== undefined && !done ? h('div.big', null, money(p.currency, p.total), p.per ? h('small', null, p.per) : null) : null),
      h('div.body', null, sheetBody(sheet)),
      h('footer', null,
        h('span.who', null, h('span.mk.human'), `Acting as ${handle(S.role)}`),
        done ? h('button.btn.primary', { onclick: closeSheet }, 'Close')
          : [h('button.btn', { onclick: closeSheet }, 'Cancel'),
            h('button.btn.primary', { disabled: blocked, onclick: (event) => confirmSheet(event.currentTarget) }, p.confirm_label || 'Confirm')]),
    ];
    const existing = $('.sheet', S.el.sheetSlot);
    if (existing && !entering) {
      existing.replaceChildren(...parts);
      return;
    }
    const panel = h('div.sheet', { role: 'dialog', 'aria-modal': 'true', 'aria-label': p.title, tabindex: -1 }, parts);
    S.el.sheetSlot.replaceChildren(h('div.scrim', { onmousedown: (event) => { if (event.target === event.currentTarget) closeSheet(); } }, panel));
    panel.focus({ preventScroll: true });
  }

  // --------------------------------------------------------------- drawer
  async function openCite(cite) {
    S.drawer = { kind: cite.kind, cite, data: null };
    renderDrawer(true);
    if (cite.kind !== 'sheet') return;
    const query = new URLSearchParams({ sheet: cite.sheet, row: cite.row, file: cite.file });
    const { status, data } = await api('/api/source?' + query.toString());
    if (!S.drawer || S.drawer.cite !== cite) return;
    S.drawer.data = status === 200 ? data : { error: (data && data.message) || 'That row could not be read.' };
    renderDrawer(false);
  }
  function openJson(title, sub, value) {
    S.drawer = { kind: 'json', title, sub, value };
    renderDrawer(true);
  }
  function closeDrawer() {
    S.drawer = null;
    S.el.drawerSlot.replaceChildren();
  }

  function renderDrawer(entering) {
    const drawer = S.drawer;
    if (!drawer) return;
    let title = drawer.title;
    let sub = drawer.sub;
    let body;
    if (drawer.kind === 'json') {
      body = [jsonView(drawer.value)];
    } else if (drawer.kind === 'pdf') {
      title = drawer.cite.label;
      sub = drawer.cite.file;
      const src = `/source/${encodeURIComponent(drawer.cite.key)}.pdf`;
      body = [h('p.small', null, 'The original document. ', h('a', { href: src, target: '_blank', rel: 'noopener' }, 'Open it in a new tab')),
        h('iframe', { src: `${src}#page=${drawer.cite.page || 1}&view=FitH`, title: drawer.cite.label })];
    } else {
      title = drawer.cite.label;
      sub = drawer.cite.file;
      const row = drawer.data;
      if (!row) body = [h('p.small', null, 'Reading the row.')];
      else if (row.error) body = [h('p.problem', null, row.error)];
      else {
        const cells = [];
        row.header.forEach((name, i) => {
          const value = row.values[i];
          if (value === null || value === undefined || value === '') return;
          cells.push(h('div.h', null, name || `Column ${i + 1}`), h('div', null, typeof value === 'number' ? num(value, Number.isInteger(value) ? 0 : undefined) : String(value)));
        });
        body = [h('p.small', null, `Row ${row.row} of the “${row.sheet}” sheet, exactly as supplied.`), h('div.rowview', null, cells)];
      }
    }
    const parts = [
      h('header', null, h('div', null, h('h2', null, title), sub ? h('p', null, sub) : null),
        h('button.btn.small.quiet', { onclick: closeDrawer }, 'Close')),
      h('div.body' + (drawer.kind === 'json' ? '.tall' : ''), null, body),
    ];
    const existing = $('.drawer', S.el.drawerSlot);
    if (existing && !entering) existing.replaceChildren(...parts);
    else S.el.drawerSlot.replaceChildren(h('aside.drawer', { 'aria-label': 'Evidence' }, parts));
  }

  // ----------------------------------------------------------------- room
  function buildRoom() {
    S.el.typing = h('div.typing', { hidden: true }, h('i'), h('i'), h('i'), h('span', null, 'AgentOS is checking the data'));
    S.el.msgs = h('div.msgs', { role: 'log', 'aria-live': 'polite', 'aria-label': 'Messages' }, S.el.typing);
    S.el.head = h('div.room-head');
    S.el.chips = h('div.chips');
    S.el.input = h('textarea', {
      rows: 1, 'aria-label': 'Message', placeholder: 'Message #finance-ops',
      oninput: grow,
      onkeydown: (event) => {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
          event.preventDefault();
          send(S.el.input.value);
        }
      },
    });
    const form = h('div.send', null, S.el.input,
      h('button.btn.primary', { 'aria-label': 'Send', onclick: () => send(S.el.input.value) },
        s('svg', { viewBox: '0 0 16 16', fill: 'none', 'aria-hidden': 'true' },
          s('path', { d: 'M8 12.5v-9M4 7.5l4-4 4 4', stroke: 'currentColor', 'stroke-width': '1.6', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }))));
    S.el.composer = h('div.composer', null, S.el.chips, form);
    const room = $('#room');
    room.replaceChildren(S.el.head, S.el.msgs, S.el.composer);
    // Folded, the whole rail opens the channel. The role discs keep their own job.
    room.addEventListener('click', (event) => { if (!S.room && !event.target.closest('.faces')) setRoom(true); });
    // An older answer is folded to its first line. A click opens it again.
    const unfold = (event) => {
      const card = event.target.closest('.ans.folded');
      if (!card || (event.type === 'keydown' && event.key !== 'Enter')) return;
      card.classList.remove('folded');
      card.removeAttribute('tabindex');
    };
    S.el.msgs.addEventListener('click', unfold);
    S.el.msgs.addEventListener('keydown', unfold);
    applyRoom();
  }

  // The channel folds to a rail until it is used, so the work pane has the screen to itself.
  function setRoom(open) {
    if (S.room === open) return;
    S.room = open;
    S.roomAt = performance.now();
    if (open) S.unread = false;
    applyRoom();
    if (S.data) renderRoomHead();
    if (open) scrollEnd(false);
  }
  function applyRoom() {
    $('#app').dataset.room = S.room ? 'open' : 'folded';
    S.el.msgs.inert = !S.room;
    S.el.composer.inert = !S.room;
  }
  // While the Guide has the work pane in focus, a new answer lights the channel for a few seconds.
  function ping() {
    document.body.classList.add('room-live');
    clearTimeout(S.pingTimer);
    S.pingTimer = setTimeout(() => document.body.classList.remove('room-live'), 6000);
  }

  // Only the newest answer card stays open. An older one keeps its first line, which carries its state mark.
  function tidyThread() {
    const cards = [...S.el.msgs.querySelectorAll('.ans')];
    cards.forEach((card, i) => {
      const lead = card.firstElementChild;
      const fold = i < cards.length - 1 && !!lead && !!lead.querySelector(':scope > .blk-head, :scope > header');
      card.classList.toggle('folded', fold);
      if (fold) card.setAttribute('tabindex', '0'); else card.removeAttribute('tabindex');
    });
  }

  function grow() {
    const input = S.el.input;
    input.style.setProperty('height', 'auto');
    input.style.setProperty('height', `${Math.min(120, input.scrollHeight)}px`);
  }

  // The discs are the people in the channel and the way to act as one of them, folded or open.
  function renderRoomHead() {
    const d = S.data;
    const flip = (event) => { event.stopPropagation(); setRoom(!S.room); };
    const unread = S.unread ? h('i.unread', { title: 'New in the channel' }) : null;
    S.el.head.replaceChildren();
    add(S.el.head, [
      S.room ? h('button.room-toggle', { 'aria-expanded': 'true', title: 'Fold the channel away', onclick: flip }, h('b', null, '#finance-ops'), chevron())
        : h('button.room-toggle.av.agent', { 'aria-expanded': 'false', 'aria-label': 'Open #finance-ops', title: 'Open #finance-ops', onclick: flip }, SHORT.agent, unread),
      h('div.faces', { role: 'group', 'aria-label': 'Acting as' }, Object.keys(d.roles).map((role) => h('button.av', {
        'aria-pressed': String(S.role === role), 'aria-label': d.roles[role].title, title: d.roles[role].title, data: { cue: 'role-' + role }, onclick: () => setRole(role),
      }, SHORT[role]))),
      S.room ? null : h('span.rail-name', { 'aria-hidden': 'true' }, '#finance-ops')]);
    if (!S.el.chips.childElementCount) S.el.chips.append(...(d.chips || []).map((chip, i) => chipEl(chip, 'chip-' + i)));
    S.el.input.placeholder = `Message #finance-ops as ${handle(S.role)}`;
  }

  // A prompt chip shows a short label and sends the full question. Older saved messages hold plain strings.
  function chipEl(chip, cue) {
    const text = typeof chip === 'string' ? chip : chip.text;
    return h('button.chip', { title: text, data: cue ? { cue } : {}, onclick: () => send(text) }, typeof chip === 'string' ? chip : chip.label);
  }

  async function send(text) {
    const clean = String(text || '').trim();
    if (!clean) return;
    setRoom(true);
    if (S.el.input.value.trim() === clean) {
      S.el.input.value = '';
      grow();
    }
    await api('/api/message', { role: S.role, text: clean });
  }

  function typing(on) {
    S.el.typing.hidden = !on;
    if (on) scrollEnd(true);
  }
  function scrollEnd(smooth) {
    S.el.msgs.scrollTo({ top: S.el.msgs.scrollHeight, behavior: smooth ? 'smooth' : 'instant' });
  }

  function syncRoom() {
    const d = S.data;
    if (!S.el.head.childElementCount) renderRoomHead();
    const fresh = d.messages.filter((message) => !S.seen.has(message.id));
    fresh.forEach((message) => S.seen.add(message.id));
    if (S.first) {
      S.first = false;
      fresh.forEach((message) => S.el.typing.before(messageEl(message, true)));
      S.lastRole = fresh.length ? fresh[fresh.length - 1].role : null;
      tidyThread();
      scrollEnd(false);
      return;
    }
    if (fresh.length) {
      S.queue.push(...fresh);
      drain();
    }
  }

  async function drain() {
    if (S.draining) return;
    S.draining = true;
    while (S.queue.length) {
      const message = S.queue.shift();
      if (message.role === 'agent' && S.lastRole && S.lastRole !== 'agent') {
        typing(true);
        await sleep(380);
      }
      typing(false);
      const el = messageEl(message, false);
      const refused = ((message.body || {}).blocks || []).some((block) => ['denied', 'gate', 'held'].includes(block.type));
      if (message.role === 'agent' && refused) el.classList.add('flash');
      S.el.typing.before(el);
      tidyThread();
      S.lastRole = message.role;
      // Something said while the channel is folded leaves a mark on the rail. It never opens by itself.
      if (!S.room && !S.unread) { S.unread = true; renderRoomHead(); }
      if (S.room && message.role === 'agent') ping();
      scrollEnd(true);
    }
    S.draining = false;
    if (S.serverTyping) typing(true);
  }

  function rebuildMessages() {
    if (!S.data) return;
    const keep = S.el.msgs.scrollTop;
    const waiting = new Set(S.queue.map((message) => message.id));
    const rendered = S.data.messages.filter((message) => S.seen.has(message.id) && !waiting.has(message.id));
    S.el.msgs.replaceChildren(...rendered.map((message) => messageEl(message, true)), S.el.typing);
    tidyThread();
    S.el.msgs.scrollTop = keep;
  }

  function mentions(text) {
    return String(text).split(/(@[A-Za-z]+)/).map((part) => (/^@[A-Za-z]+$/.test(part) ? h('span.at', null, part) : part));
  }

  function messageEl(message, still) {
    const agent = message.role === 'agent';
    const body = message.body || {};
    const who = agent ? { name: 'AgentOS', title: 'Finance agent on Airwallex' } : (S.data.roles[message.role] || { name: message.role, title: '' });
    const text = body.text ? h('div.msg-text', null, mentions(body.text)) : null;
    // An answer is plain text and at most one card. The card's parts are sections, not cards of their own.
    const blocks = (body.blocks || []).map(blockEl).filter(Boolean);
    const prompts = blocks.filter((block) => block.classList.contains('chips'));
    const parts = blocks.filter((block) => !block.classList.contains('chips'));
    return h('div.msg' + (agent ? '.agent' : '') + (still ? '.still' : ''), { data: { id: message.id } },
      h('div.av' + (agent ? '.agent' : ''), { 'aria-hidden': 'true' }, SHORT[message.role] || '?'),
      h('div', null,
        h('div.msg-head', null, h('b', null, who.name), agent ? null : h('span', null, who.title), h('time', null, clock(message.at))),
        text, parts.length ? h('div.ans', null, parts) : null, prompts,
        agent && body.trace ? traceEl(body.trace) : null));
  }

  function traceEl(trace) {
    const parts = [`Matched as “${String(trace.intent || '').replace(/_/g, ' ')}” by rule, not by a model.`];
    if (trace.sources && trace.sources.length) parts.push(`Sources: ${trace.sources.join('; ')}.`);
    parts.push(trace.calls ? `${trace.calls} Airwallex CLI call${trace.calls === 1 ? '' : 's'}.` : 'No Airwallex call was needed.');
    return h('details.trace', null, h('summary', null, 'How it answered'), h('div', null, parts.join(' ')));
  }

  const foot = (...parts) => {
    const kept = parts.filter(Boolean);
    return kept.length ? h('div.foot', null, kept) : null;
  };
  const callNote = (call) => (call ? h('span.mono', null, `${call.command || ''} · ${call.ok ? call.mode : 'unavailable'}${call.ms ? ' · ' + seconds(call.ms) : ''}`) : null);
  const kv = (label, value) => (value ? [h('dt', null, label), h('dd', null, value)] : null);

  function blockEl(block) {
    switch (block.type) {
      case 'facts':
        return h('div.blk', null,
          h('div.blk-head', null, block.title, block.state ? h('span.right', null, h('span.mk.' + (block.tone || 'flag')), block.state) : null),
          h('div.rows', null, block.rows.map((row) => h('div', null, h('span', null, row.label), h('span.v', null, row.value), row.note ? h('span.n', null, row.note) : null))),
          foot(block.note ? h('span', null, block.note) : null, citeEl(block.cite), callNote(block.call)));
      case 'run':
        return h('div.blk', null,
          h('div.blk-head', null, block.title, h('span.right', null, h('span.mk.' + (block.tone || 'human')), block.state)),
          h('div.rows', null,
            block.lines.map((line) => h('div', null, stateEl(line.state, line.payee), h('span.v', null, money(line.currency, line.amount)),
              h('span.n', null, `Due ${dmy(line.due)}`), line.flags.map((flag) => h('span.flag', null, flag)))),
            h('div', null, h('b', null, 'Total'), h('span.v', null, money(block.currency, block.total)))),
          foot(citeEl(block.cite)));
      case 'replay':
        return h('div.blk', null, h('div.blk-head', null, block.title),
          h('div.mini', null, barChart(block.series, block.cap, block.currency)),
          foot(h('span', null, block.note)));
      case 'actions':
        return h('div.blk', null, h('div.acts-list', null, block.items.map((item) => h('div.item', null,
          h('div.main', null, h('b', null, item.title),
            h('span', null, item.amount ? `${money(item.amount.currency, item.amount.value)}${item.amount.per ? ' a ' + item.amount.per : ''}. ` : '', item.state)),
          h('div.acts', null, item.action ? actionButton(item, item.action, true) : null)))));
      case 'denied':
        return h('div.blk.denied', null,
          h('div.blk-head', null, h('span.mk.blocked'), 'Blocked by role', h('span.right.mono', null, 'HTTP 403')),
          h('dl.kv', null, kv('Asked by', handle(block.role)), kv('Tried to', block.action), kv('Subject', block.subject), kv('Rule', block.rule),
            kv('Needs', (block.needs || []).map(handle).join(' or ')), kv('Source', block.cite_label), kv('Audit entry', block.audit_id ? `#${block.audit_id}` : '')));
      case 'held':
        return h('div.blk.held', null,
          h('div.blk-head', null, h('span.mk.held'), 'Held by policy', h('span.right.mono', null, 'HTTP 409')),
          h('dl.kv', null, kv('Subject', block.subject), kv('Reason', block.reason), kv('Rule', block.rule), kv('Source', block.cite_label),
            kv('Audit entry', block.audit_id ? `#${block.audit_id}` : '')));
      case 'gate':
        return h('div.blk.gate', null,
          h('div.blk-head', null, h('span.mk.human'), 'Refused for every role', h('span.right.mono', null, 'hard gate')),
          h('dl.kv', null, kv('Why', 'The agent prepares and checks. A person moves the money in the Airwallex Dashboard.'),
            kv('Audit entry', block.audit_id ? `#${block.audit_id}` : '')));
      case 'preview': {
        const p = block.preview;
        return h('div.blk', null,
          h('div.blk-head', null, p.title, p.total !== undefined ? h('span.right', null, money(p.currency, p.total)) : null),
          p.checks ? h('ul.checks', null, p.checks.map((check) => h('li' + (p.warning && check === p.warning ? '.warn' : ''), null, check))) : null,
          h('div.go', null,
            h('button.btn.small', { onclick: (event) => runAction(event.currentTarget, block.item, { key: block.action, label: '', permission: block.action }) }, 'Review and confirm'),
            h('span.mono', null, p.command || '')));
      }
      case 'receipt':
        return receiptEl(block.receipt);
      case 'table': {
        const cols = block.columns.map((col) => ({ label: col.label, r: col.align === 'right', key: col.key }));
        const cells = (row) => cols.map((col, i) => (i === 0
          ? [row[col.key], row.sub ? h('span.sub', null, row.sub) : null, row.cite ? h('span.sub', null, citeEl(row.cite)) : null]
          : row[col.key]));
        return h('div.blk', null, h('div.blk-head', null, block.title),
          h('div.scroll', null, table(cols, block.rows.map(cells), block.foot ? cols.map((col) => block.foot[col.key]) : null)),
          foot(block.note ? h('span', null, block.note) : null, citeEl(block.cite)));
      }
      case 'chips':
        return h('div.chips.inline', null, block.chips.map((chip) => chipEl(chip)));
      default:
        return null;
    }
  }

  // ---------------------------------------------------------------- folds
  // Rows that open in place on the Board, Sandbox and Audit, one at a time per list. The open row is kept in
  // S.more, so a live update redraws it open.
  function foldRow(list, key, kind, head, body) {
    const id = `${list}:${key}`;
    const open = S.more.has(id);
    return h('div.finding', { data: { open: String(open), fold: id } },
      h('button.finding-row.' + kind, { 'aria-expanded': String(open), onclick: (event) => flipFold(list, id, event.currentTarget.parentElement) }, head, chevron()),
      h('div.fold', { inert: !open }, h('div', null, h('div.fold-body', null, body()))));
  }

  function flipFold(list, id, row) {
    const on = S.more.has(id);
    [...S.more].filter((key) => key.startsWith(list + ':')).forEach((key) => S.more.delete(key));
    if (!on) S.more.add(id);
    document.querySelectorAll(`#work [data-fold^="${list}:"]`).forEach((el) => {
      const open = S.more.has(el.dataset.fold);
      el.dataset.open = String(open);
      $('.fold', el).inert = !open;
      $('.finding-row', el).setAttribute('aria-expanded', String(open));
    });
    if (!on) setTimeout(() => row.scrollIntoView({ block: 'nearest', behavior: 'smooth' }), 300);
  }

  // ---------------------------------------------------------------- board
  function viewBoard() {
    const d = S.data;
    const board = d.board;
    const flows = board.flows;
    const cost = board.cost;
    const co = board.company;
    const w = flows.window;
    // Every bar is drawn in US dollars at the extract's rates, on the one scale the engine sets.
    const seg = (tone, usd) => (usd > 0 ? h('i.' + tone, { css: { width: `${(usd / (flows.scale_usd || 1)) * 100}%` } }) : null);
    const currency = (row) => {
      // Kept apart: on the bar as stripes and here in words, never inside the net.
      const apart = [
        row.held > 0 ? h('span', null, h('i.held'), `${num(row.held, 0)} held`) : null,
        row.renewal > 0 ? h('span', null, h('i.renew'), `${num(row.renewal, 0)} unsigned`) : null,
        row.overdue > 0 ? h('span', null, h('i.late'), `${num(row.overdue, 0)} overdue, in no month`) : null,
      ].filter(Boolean);
      return foldRow('cur', row.currency, 'cur', [
        h('span.what', null, row.currency),
        h('span.flow', null,
          h('span.bar', null, seg('in', row.usd.in), seg('held', row.usd.held), seg('renew', row.usd.renewal)),
          h('span.bar', null, seg('out', row.usd.out)),
          apart.length ? h('span.apart', null, apart) : null),
        h('span.figure', null, signed(row.net, 0)),
        stateEl(row.position === 'long' ? 'ready' : 'human', row.position === 'long' ? 'Net in' : 'Net out'),
      ], () => table(
        ['Month', { label: 'In', r: true }, { label: 'Out', r: true }, { label: 'Net', r: true }, { label: 'Held', r: true }, { label: 'Unsigned', r: true }],
        row.cells.map((c) => [monthName(c.month), num(c.in, 0), num(c.out, 0), signed(c.net, 0), c.held > 0 ? num(c.held, 0) : '', c.renewal > 0 ? num(c.renewal, 0) : ''])));
    };

    return h('div.view', null,
      h('header.hero.sum', null,
        h('h1', null, h('span.hero-n', null, signed(w.net_usd, 0)), h('span', null, 'US dollars net in the next 30 days')),
        h('div.hero-side', null, h('h3', null, `${dm(w.from)} to ${dmy(w.to)}`), compare([
          { label: 'Contracted in', value: w.in_usd, text: money('USD', w.in_usd, 0), tone: 'pos' },
          { label: 'Scheduled out', value: w.out_usd, text: money('USD', w.out_usd, 0) },
        ]))),
      h('p.caveat', null, 'The data holds no bank balance, so none is shown.'),
      h('div.card.traps', null,
        h('div.traps-head', null,
          h('span', null, `${monthName(flows.months[0])} to ${monthName(flows.months[flows.months.length - 1])}, by currency. Bars are sized in US dollars.`),
          h('span.legend', null, h('span', null, h('i.in'), 'In'), h('span', null, h('i.out'), 'Out'),
            h('span', null, h('i.held'), 'Held'), h('span', null, h('i.renew'), 'Unsigned'))),
        flows.rows.map(currency)),
      h('div.card.traps', null,
        foldRow('board', 'route', 'plain', [
          h('span.what', null, 'What the bank route cost'), h('span.figure', null, figure(money('USD', cost.total_usd, 0))), h('span.state', null, `${cost.months} months`),
        ], () => [
          h('p.take', null, 'Receipts convert to Singapore dollars on arrival, then convert back to pay suppliers.'),
          table(['Where it goes', { label: 'Amount', r: true }, { label: 'USD', r: true }, 'Source'],
            cost.lines.map((line) => [[line.label, h('span.sub', null, line.detail)], line.native, num(line.usd, 2), citeEl(line.cite)]),
            [`${cost.months} months`, '', num(cost.total_usd, 2), '']),
          cost.anomalies.length ? h('p.small', null, `Separate from the spread: ${cost.anomalies.map((a) => `${a.invoice} to ${a.customer} was billed in ${a.currency} and arrived ${money('SGD', a.short_sgd, 2)} short`).join('; ')}. `,
            citeEl(cost.anomalies[0].cite)) : null,
        ]),
        foldRow('board', 'renewals', 'plain', [
          h('span.what', null, 'Contracts ending within 90 days'), h('span.figure', null, board.renewals.length), h('span.state'),
        ], () => table(['Customer', 'Ends', { label: 'Annual value', r: true }, 'Source'],
          board.renewals.map((r) => [[r.customer, h('span.sub', null, r.status)], dmy(r.renewal), money(r.currency, r.acv), citeEl(r.cite)]))),
        foldRow('board', 'company', 'plain', [
          h('span.what', null, 'Company'), h('span.figure', null, figure(money('USD', co.arr_usd, 0))), h('span.state', null, 'contracted a year'),
        ], () => h('dl.kv.wide', null,
          co.arr.map((a) => kv(`${a.currency} contracts`, `${money(a.currency, a.acv)} a year, ${a.count} customers`)),
          kv('People', `${co.headcount}: ${co.payroll_headcount} on payroll, ${co.studio_headcount} in the Vietnam studio, ${co.contractor_headcount} contractors`),
          kv('Company spend on personal cards', `${money('USD', board.personal_cards.total_usd, 0)} across ${board.personal_cards.transactions} charges in six months`),
          kv('Largest personal card', `${board.personal_cards.largest.cardholder}, ${money('USD', board.personal_cards.largest.usd, 0)}`)))),
      h('p.asof', null, `Extract of ${dmy(d.meta.as_of)}. ${flows.basis_note}`));
  }

  // -------------------------------------------------------------- sandbox
  function viewSandbox() {
    const d = S.data;
    const sb = S.sandbox;
    const status = (sb && sb.status) || d.meta.awx;
    const reads = (sb && sb.reads) || {};
    const who = reads.whoami && reads.whoami.ok ? reads.whoami.data : null;
    const tone = { live: 'live', cached: 'cached' }[status.mode] || 'offline';
    const headline = { live: 'Airwallex sandbox, read live', cached: `Airwallex sandbox, as last read ${stamp(status.snapshot_at)}` }[status.mode]
      || 'Offline rehearsal. Nothing is sent to Airwallex.';
    const list = (read) => (read && read.ok ? (Array.isArray(read.data) ? read.data : ((read.data && read.data.items) || [])) : []);
    const mono = (text) => h('span.mono', null, text || '');
    const ours = (meta) => (meta && meta.munia_demo === 'control-center' ? h('span.sub', null, 'created by this app') : null);
    // How fresh the reads are, said once on the card. A row says its own only when it differs.
    const freshOf = (read) => (!read ? ['offline', S.sandboxBusy ? 'Reading' : 'Not read yet'] : !read.ok ? ['error', 'Unavailable']
      : read.mode === 'cached' ? ['cached', `As read ${stamp(read.cached_at)}`] : ['live', 'Live']);
    const all = ['invoices', 'cards', 'customers', 'cardholders', 'products', 'beneficiaries', 'balances'].map((key) => freshOf(reads[key]));
    const share = (f) => all.filter((other) => other[1] === f[1]).length;
    const usual = all.reduce((best, f) => (share(f) > share(best) ? f : best));
    const fresh = (read) => { const f = freshOf(read); return f[1] === usual[1] ? null : stateEl(f[0], f[1]); };
    const said = usual[1] === ({ live: 'Live', cached: `As read ${stamp(status.snapshot_at)}` }[status.mode]);
    const json = (title, read) => h('button.cite', { onclick: () => openJson(title, read.command, read.data) }, 'JSON');
    const row = (key, title, count, state, body) => foldRow('sandbox', key, 'rec',
      [h('span.what', null, title), h('span.end', null, state, count === null ? null : h('span.figure', null, count))], body);

    // The sandbox keeps every closed card and voided invoice. They stay in the JSON and out of the table.
    const records = (key, title, read, cols, rowOf, retired) => {
      const all = list(read);
      const items = (retired ? all.filter((item) => !retired[0](item)) : all.slice())
        .sort((a, b) => String(b.created_at || '').localeCompare(String(a.created_at || '')));
      const gone = all.length - items.length;
      const rest = [items.length > 8 ? `${items.length - 8} more in the JSON.` : '', gone ? `${gone} ${retired[1]} from earlier runs, in the JSON.` : ''].filter(Boolean).join(' ');
      return row(key, title, read && read.ok ? items.length : null, fresh(read), () => (!read ? h('p.small', null, 'Not read yet.')
        : !read.ok ? h('p.small', null, read.error) : [
          items.length ? h('div.tablewrap', null, table(cols, items.slice(0, 8).map(rowOf))) : h('p.small', null, 'None.'),
          h('p.small', null, rest ? rest + ' ' : null, json(title, read))]));
    };

    const balances = list(reads.balances);
    const funded = balances.filter((b) => Number(b.total_amount) || Number(b.available_amount) || Number(b.pending_amount));
    const objects = (sb && sb.objects) || d.objects || [];
    const made = objects.filter((o) => o.kind === 'invoice' || o.kind === 'card').reverse();
    const count = (kind, one, many) => {
      const n = objects.filter((o) => o.kind === kind).length;
      return n ? `${n} ${n === 1 ? one : many}` : null;
    };
    const kept = [count('cardholder', 'cardholder', 'cardholders'), count('billing_customer', 'billing customer', 'billing customers'),
      count('product', 'product', 'products')].filter(Boolean).join(', ');
    const calls = (sb && sb.calls) || [];
    const apps = (sb && sb.side_apps) || [];
    const sideApp = (app) => h('div.sideapp', null,
      h('b', null, app.name), stateEl(app.running ? 'ready' : 'offline', app.running ? 'Running' : 'Not running'),
      h('p', null, app.what),
      app.running ? h('a.btn.small', { href: app.url, target: '_blank', rel: 'noopener' }, 'Open in a new tab')
        : h('p.small', null, 'Start it with ', h('span.mono', null, '.\\Start-MuniaControl.ps1 -AddOns')));

    return h('div.view', null,
      h('div.view-head', null,
        h('div', null, h('h1', null, h('span.mk.' + tone), h('span', null, headline)),
          h('p', null, 'Singapore sandbox, through the Airwallex CLI. None of it is Munia’s money.')),
        h('button.btn.small', { disabled: S.sandboxBusy || status.offline, onclick: () => loadSandbox(true) }, S.sandboxBusy ? h('span.spin') : null, S.sandboxBusy ? 'Reading' : 'Read again')),

      h('div.card.traps', null,
        h('div.traps-head', null, h('span', null, 'Created in Airwallex in this run')),
        made.length ? made.map((o) => h('div.made', null, h('b', null, o.kind === 'invoice' ? 'Invoice' : 'Card'), mono(o.awx_id), h('span.num', null, stamp(o.created_at))))
          : h('p.none', null, status.offline ? 'A rehearsal creates nothing in Airwallex.' : 'Nothing yet. A staged invoice or an issued card lands here with its Airwallex ID.')),

      h('div.card.traps', null,
        h('div.traps-head', null, h('span', null, 'In the sandbox'), said ? null : stateEl(usual[0], usual[1])),
        records('invoices', 'Invoices', reads.invoices, ['Number', 'Customer', { label: 'Total', r: true }, 'Status'],
          (i) => [[mono(i.number), ours(i.metadata)], (i.billing_customer || {}).name || '', money(i.currency, i.total_amount), i.status],
          [(i) => i.status === 'VOIDED', 'voided']),
        records('cards', 'Cards', reads.cards, ['Card', 'Status', 'Airwallex ID'], (c) => [c.nick_name || c.brand || 'Card', c.card_status, mono(c.card_id)],
          [(c) => c.card_status === 'CLOSED', 'closed']),
        records('customers', 'Billing customers', reads.customers, ['Name', 'Currency', 'Airwallex ID'], (c) => [[c.name, ours(c.metadata)], c.default_billing_currency || '', mono(c.id)]),
        records('cardholders', 'Cardholders', reads.cardholders, ['Email', 'Status', 'Type'], (c) => [c.email, c.status, c.type]),
        records('products', 'Products', reads.products, ['Name', 'Airwallex ID'], (p) => [[p.name, ours(p.metadata)], mono(p.id)]),
        records('beneficiaries', 'Beneficiaries', reads.beneficiaries, ['Account name', 'Bank country', 'Currency'], (b) => {
          const bank = ((b.beneficiary || {}).bank_details) || {};
          return [bank.account_name || b.nickname || '', bank.bank_country_code || '', bank.account_currency || ''];
        }),
        row('balances', 'Test balances', reads.balances && reads.balances.ok ? funded.length : null, fresh(reads.balances), () => [
          h('p.take', null, 'Test funds that came with the sandbox. Never used in a forecast.'),
          !reads.balances ? h('p.small', null, 'Not read yet.') : !reads.balances.ok ? h('p.small', null, `Balances could not be read. ${reads.balances.error || ''}`)
            : funded.length ? table(['Currency', { label: 'Available', r: true }, { label: 'Pending', r: true }, { label: 'Total', r: true }],
              funded.map((b) => [b.currency, num(b.available_amount, 2), num(b.pending_amount, 2), num(b.total_amount, 2)]))
              : h('p.small', null, `${balances.length} currency balances, all at zero.`),
          reads.balances && reads.balances.ok ? h('p.small', null, funded.length ? `${balances.length - funded.length} other currencies are at zero. ` : null, json('Balances', reads.balances)) : null,
        ])),

      h('div.card.traps', null,
        row('conn', 'Connection', null, null, () => h('dl.kv.conn', null,
          kv('Organisation', who ? who.org_name : ''), kv('Account', mono(status.account)), kv('Environment', status.environment),
          kv('Last live call', stamp(status.last_live)), kv('Snapshot saved', stamp(status.snapshot_at)), kv('Last error', status.error),
          kv('Reused from earlier runs', kept))),
        row('calls', 'CLI calls from this app', null, null, () => [
          h('p.take', null, 'The latest writes and dry runs, newest first. Card numbers, security codes and expiry dates are withheld.'),
          calls.length ? h('div.tablewrap', null, table(['Time', 'Command', 'Mode', { label: 'Took', r: true }, ''],
            calls.slice(0, 40).map((call) => [stamp(call.at), mono(call.command), call.ok ? call.mode : 'failed', seconds(call.ms),
              h('button.cite', { onclick: () => openJson(call.command, call.request_id ? `request_id ${call.request_id}` : call.mode, { sent: call.payload, returned: call.response }) }, 'JSON')])))
            : h('p.small', null, 'No calls yet.'),
        ]),
        apps.length ? row('addons', 'Add-ons', null, stateEl(apps.some((app) => app.running) ? 'ready' : 'offline', `${apps.filter((app) => app.running).length} of ${apps.length} running`),
          () => h('div.grid2', null, apps.map(sideApp))) : null,
        row('how', 'How this build works', null, null, () => h('dl.how', null,
          h('dt', null, 'Figures'), h('dd', null, 'Calculated in code from the data pack, each with its row or page. No model produces a number.'),
          h('dt', null, 'Channel agent'), h('dd', null, 'Matched by rule in this build, so the same question gets the same answer.'),
          h('dt', null, 'Roles'), h('dd', null, 'Checked on the server for every action. The switcher stands in for single sign-on.'),
          h('dt', null, 'Writes'), h('dd', null, 'Preview with a real dry run, confirm, then a receipt with the Airwallex ID and request ID.'),
          h('dt', null, 'Money movement'), h('dd', null, 'Payouts, conversion and rate locks are refused for every role. A person uses the Airwallex Dashboard.'),
          h('dt', null, 'Offline'), h('dd', null, 'Reads fall back to the last live snapshot and say so. Writes are never replayed or invented.')))));
  }

  // ---------------------------------------------------------------- audit
  const DECISIONS = {
    APPROVED: ['ready', 'Approved'], BLOCKED_403: ['blocked', 'Blocked, 403'], HELD_BY_POLICY: ['held', 'Held by policy, 409'],
    HARD_GATE_REFUSAL: ['human', 'Refused, hard gate'], RECORDED: ['offline', 'Recorded'],
  };
  const REFUSALS = ['BLOCKED_403', 'HELD_BY_POLICY', 'HARD_GATE_REFUSAL'];
  // This run is every request since the last reset. Earlier runs stay in the log.
  const thisRun = () => S.data.audit.filter((row) => row.epoch === S.data.epoch && row.action !== 'reset_demo_state');

  function viewAudit() {
    const d = S.data;
    const run = thisRun();
    const refused = run.filter((row) => REFUSALS.includes(row.decision));
    const every = S.auditFilter === 'all';
    const rows = every ? d.audit : S.auditFilter === 'refused' ? refused : run;
    const refusedEver = d.audit.filter((row) => REFUSALS.includes(row.decision)).length;
    const label = (action) => d.permission_labels[action] || ({ reset_demo_state: 'Reset this run', decision_brief: 'Get a second opinion' }[action]) || String(action).replace(/_/g, ' ');
    const entry = (row) => {
      const [tone, word] = DECISIONS[row.decision] || ['offline', row.decision];
      const no = REFUSALS.includes(row.decision);
      // An approval always says on its row whether anything reached Airwallex.
      const proof = row.airwallex_receipt_id ? h('span.mono', null, row.airwallex_receipt_id)
        : row.decision === 'APPROVED' ? String(row.detail || '').split('. ')[0].replace(/\.$/, '') : '';
      return foldRow('audit', row.id, every ? 'log.wide' : 'log', [
        h('span.n', null, row.id),
        h('span.num', null, every ? stamp(row.at) : clock(row.at)),
        h('span.who', null, d.roles[row.actor_role] ? d.roles[row.actor_role].handle : row.actor_role),
        h('span.what', null, h('span.line', null, label(row.action), row.subject ? h('small', null, row.subject) : null), no && row.rule_cited ? h('span.why', null, row.rule_cited) : null),
        stateEl(tone, word),
        h('span.rcpt', null, proof),
      ], () => h('dl.kv.wide', null,
        kv('Subject', row.subject), kv('Rule', row.rule_cited), kv('Source', row.source_citation), kv('Detail', row.detail),
        kv('Airwallex record', row.airwallex_receipt_id ? h('span.mono', null, row.airwallex_receipt_id) : ''),
        kv('Airwallex request', row.request_id ? h('span.mono', null, row.request_id) : '')));
    };
    const seg = (key, text) => h('button', { 'aria-pressed': String(S.auditFilter === key), onclick: () => { S.auditFilter = key; renderWork(); } }, text);
    return h('div.view', null,
      h('header.hero', null,
        h('h1', null, h('span.hero-n', null, every ? d.audit.length : run.length),
          h('span', null, every ? `entries in all runs, ${refusedEver} refused` : `${run.length === 1 ? 'request' : 'requests'} in this run, ${refused.length} refused`)),
        h('div.seg', { role: 'group', 'aria-label': 'Show' }, seg('run', 'This run'), seg('refused', 'Refused'), seg('all', 'Every run'))),
      h('p.caveat', null, 'Append-only. The database rejects edits and deletes, and a reset keeps every row.'),
      h('div.card.traps', null, rows.length ? rows.map(entry)
        : h('p.none', null, S.auditFilter === 'refused' ? 'Nothing has been refused in this run yet. Try an approval as the CEO.'
          : S.auditFilter === 'all' ? 'Nothing is in the log yet.' : 'Nothing has been decided in this run yet. Try an approval as the CEO.')));
  }

  // -------------------------------------------------------------- present
  // Deck layout: nine pitch slides, then one detail slide per trap. Next and Back stay inside whichever part is open.
  const DECK = { traps: 2, real: 4, main: 9 };
  function presentStep(step) {
    const count = DECK.main + S.data.findings.length;
    const lo = S.present < DECK.main ? 0 : DECK.main;
    const hi = S.present < DECK.main ? DECK.main - 1 : count - 1;
    openPresent(Math.max(lo, Math.min(hi, S.present + step)));
  }

  function openPresent(index) {
    S.present = index;
    renderPresent();
  }

  function slides() {
    const d = S.data;
    // The figure scales to its own length, so AUD 190,000 and VND 860,000,000 both fill the same space.
    const big = (value) => h('div.big', { css: { '--len': String(Math.max(4, String(value).replace(/^[A-Z]{3} /, '').length)) } }, figure(value));
    const trap = (id) => d.findings.find((f) => f.id === id);
    const amount = (id) => (trap(id) ? trap(id).figure.value : '');
    const row = (title, line, when) => h('div', null, h('span', null, title, h('small', null, line)), h('span.v', null, when));
    const pair = (label, line) => h('div', null, h('span.deck-k', null, label), h('span', null, line));

    const opening = () => h('div.slide', null,
      h('h1.deck-wide', null, 'How Munia runs finance like a much larger company'),
      h('p.deck-lede', null, 'The two-year picture, a live run in the Airwallex sandbox, then a four-week pilot.'));
    const vision = () => h('div.slide', null,
      h('h1.deck-wide', null, 'Every amount has a source, an owner and an approver'),
      h('div.deck-rows.pairs', null,
        pair('First four weeks', 'Contracts, cards and payee checks run through the agent. People approve.'),
        pair('In six months', 'A go-live or a usage count in Munia’s own product prepares the invoice.'),
        pair('In two years', 'Each team sees what it spent, what is left and who approves an exception.')));
    // Each thing the agent caught: how Munia runs it today, and with Airwallex and AgentOS. The outcomes are estimates.
    const SHIFT = {
      T1: ['Unsigned quote counted as revenue', 'SGD 96,000 a year', 'Booked in the revenue sheet before Orchard signs.',
        'No signed order, no invoice. It stays in pipeline.', 'Board forecast no longer overstated by SGD 96,000'],
      T2: ['December revenue that needs go-live first', 'AUD 190,000', 'Counted for December; the contract says go-live first.',
        'Staged in Airwallex the day Ops confirms go-live.', 'AUD 190,000 billed on go-live day, about 3 weeks sooner'],
      T3: ['Invoice unpaid over a missing PO number', 'JPY 6,000,000, 61 days late', 'Sent without the PO number, then chased for 61 days.',
        'Not finalised until the customer’s PO number is on it.', 'JPY 6,000,000 paid on terms, about 60 days sooner'],
      T4: ['A payee paid twice, a bank change by email', 'VND 860M a month, about USD 33k', 'Wise run built by hand: a repeat payment slips through.',
        'Repeats refused, emailed bank changes held, a person releases.', 'No duplicate or redirected payment on USD 33k a month'],
      T5: ['Card limits below real spend', '4 of 4 card programmes', 'Limits copied from a memo; the AWS card would decline.',
        'Limits set from real spend; above USD 5,000 the CFO approves.', 'No declined AWS bill, and the CFO sees every large card'],
      T6: ['Budget mixes dollars and dong', 'USD 9.92M overstated', 'Budget tab totals USD 14.02M; real spend is about USD 4.10M.',
        'Every figure gets a unit check before the board sees it.', 'USD 9.92M overstatement out of the board pack'],
      T7: ['No bank balance behind the cash view', '0 opening balances', 'Cash pieced together from DBS and Wise exports.',
        'One Airwallex view, opening balances reconciled on day one.', 'A cash figure the board can trust, about a day a month saved'],
    };
    const cover = () => h('div.slide.shift', null,
      h('h1', null, `${d.findings.length} things we caught, before and after Airwallex`),
      h('div.shift-table', null,
        h('div.shift-head', null, h('span'), h('span', null, 'What we caught'), h('span', null, 'Today: DBS, Wise and a spreadsheet'),
          h('span', null, 'With Airwallex and AgentOS'), h('span', null, 'Outcome, estimated')),
        d.findings.map((f) => {
          const [caught, size, before, after, outcome] = SHIFT[f.id] || [f.title, f.figure.value, '', '', ''];
          return h('button', { onclick: () => openPresent(DECK.main + f.n - 1) },
            h('span.n', null, String(f.n).padStart(2, '0')), h('span', null, h('b', null, caught), h('small', null, size)),
            h('span.was', null, before), h('span', null, after), h('span.gain', null, outcome));
        })),
      h('div.under', null, h('span.deck-note', null, 'Today these surface at month end or in the board meeting. With AgentOS each one is caught when the document arrives.')));
    const agent = () => h('div.slide', null,
      h('h1', null, 'The agent works where money gets discussed'),
      h('div.chain', null,
        h('div', null, h('b', null, 'The team'), h('span', null, 'CEO, CFO and Ops ask in the channel they already use.')),
        h('i'),
        h('div.dark', null, h('b', null, '#finance-ops'), h('span', null, 'Slack or Teams in your company. A stand-in today.')),
        h('i'),
        h('div', null, h('b', null, 'Rules and record'), h('span', null, 'Checks the role, cites the rule, logs the request.')),
        h('i'),
        h('div', null, h('b', null, 'Airwallex'), h('span', null, 'AgentOS skills in the sandbox. A person moves the money.'))),
      h('div.under', null, h('span.deck-note', null, 'It reads your signed orders and finance extract, and writes to Airwallex and an audit log.'),
        h('button.btn.primary', { onclick: () => startGuide(0) }, 'Run it live')));
    const real = () => {
      const made = (d.objects || []).filter((o) => o.kind === 'invoice' || o.kind === 'card').length;
      const run = thisRun();
      const refused = run.filter((entry) => REFUSALS.includes(entry.decision)).length;
      return h('div.slide', null,
        h('h1', null, 'The agent prepares and checks, and people decide'),
        h('div.trio', null,
          h('div', null, h('b', null, made), h('span', null, 'cards and invoices created in the Airwallex sandbox in this run')),
          h('div', null, h('b', null, run.length), h('span', null, 'requests in this run, each logged with its rule')),
          h('div', null, h('b', null, refused), h('span', null, 'of them refused: wrong role, policy hold, or money movement'))),
        h('div.under', null, h('span.deck-note', null, 'Staged today: the channel, the role switch and the go-live confirmation.'),
          h('button.btn', { onclick: () => { S.present = null; renderPresent(); setTab('audit'); } }, 'Open the audit log')));
    };
    const order = () => h('div.slide', null,
      h('h1', null, 'Money in first, payouts last'),
      h('div.deck-rows', null,
        row('Contract to billing', `Cash waiting on paperwork: ${amount('T2')} and ${amount('T3')}.`, 'Weeks 1 to 2'),
        row('Card provisioning', 'Limits set from six months of real spend, then enforced by Airwallex.', 'Week 2'),
        row('Payee checks and pay-run preparation', 'Runs beside DBS and Wise. A person releases every payment.', 'Weeks 3 to 4'),
        row('Cash view for the board', 'Starts once opening balances are reconciled.', 'After the pilot')));
    const pilot = () => h('div.slide', null,
      h('h1.deck-wide', null, 'Four weeks, finished before the board meets'),
      h('div.deck-rows.pairs', null,
        pair('Scope', 'Two signed contracts, the unsigned quote, two card programmes and one Vietnam pay cycle in shadow.'),
        pair('Success', 'Every invoice matches its signed order, every money event has a named approver, and no payment is proposed twice.'),
        pair('Going live', 'The CFO signs off the shadow run, opening balances are reconciled, and roles come from single sign-on.')));
    const payout = () => {
      const f = trap('T4');
      return h('div.slide', null,
        h('div.lead', null, h('h1', null, 'The agent prepares the pay run and a person releases it'), f ? big(f.figure.value) : null),
        h('div.says', null,
          h('div', null, h('h3', null, 'Automated'), h('p', null, 'The duplicate check, the hold on a bank change sent by email, and the payee check.')),
          h('div', null, h('h3', null, 'Stays with a person'), h('p', null, 'Release in the Airwallex Dashboard. AgentOS cannot execute a payout for any role.'))),
        h('div.under', null, h('span.deck-note', null, f ? `Vietnam is ${f.figure.value} ${f.figure.note}.` : ''),
          h('button.btn.primary', { onclick: () => openFinding('T4') }, 'Show it live')));
    };
    const next = () => h('div.slide', null,
      h('h1.deck-wide', null, 'One hour this week with your CFO and Ops lead'),
      h('div.deck-rows.pairs', null,
        pair('This week', 'A sandbox session. The CFO runs the Coastline hold and one card approval first-hand.'),
        pair('Also there', 'The Ops lead who confirms go-lives, and the CTO for single sign-on.'),
        pair('In six weeks', `Review the pilot at the board meeting. If it passes, ${amount('T2')} from Coastline is the first live collection.`),
        pair('After that', 'With your permission, a session for two CFOs from your lead investor’s portfolio.')));
    const finding = (f) => () => h('div.slide', null,
      h('div.lead', null, h('h1', null, f.title), big(f.figure.value)),
      h('div.says', null,
        h('div', null, h('h3', null, 'For the CEO'), h('p', null, f.ceo)),
        h('div', null, h('h3', null, 'For the CFO'), h('p', null, f.cfo))),
      h('div.under', null, stateEl(f.state.tone, f.state.word),
        h('span.deck-acts', null,
          h('button.btn', { onclick: () => openPresent(DECK.traps) }, 'All seven'),
          h('button.btn.primary', { onclick: () => openFinding(f.id) }, 'Show it live'))));
    // Nine pitch slides in DECK order, then one detail slide per trap.
    return [opening, vision, cover, agent, real, order, pilot, payout, next, ...d.findings.map(finding)];
  }

  function renderPresent() {
    const slot = S.el.presentSlot;
    if (S.present === null) {
      slot.replaceChildren();
      return;
    }
    const deck = slides();
    S.present = Math.max(0, Math.min(deck.length - 1, S.present));
    const lo = S.present < DECK.main ? 0 : DECK.main;
    const hi = S.present < DECK.main ? DECK.main - 1 : deck.length - 1;
    slot.replaceChildren(h('div.present', { role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Presentation' },
      h('header', null, h('div.brand', null, h('img', { src: '/static/mark.svg', alt: '' }), h('b', null, 'Munia')),
        h('button.btn.small', { onclick: () => openPresent(null) }, 'Exit')),
      deck[S.present](),
      h('footer', null,
        h('div.dots', { role: 'img', 'aria-label': `Slide ${S.present - lo + 1} of ${hi - lo + 1}` }, deck.slice(lo, hi + 1).map((_, i) => h('i' + (lo + i === S.present ? '.on' : '')))),
        h('div.right', null,
          h('button.btn', { disabled: S.present === lo, onclick: () => presentStep(-1) }, 'Back'),
          h('button.btn.primary', { disabled: S.present === hi, onclick: () => presentStep(1) }, 'Next')))));
  }

  // ---------------------------------------------------------------- guide
  // A run of show laid over the live app. Each step says what to say and points at the control to click,
  // and the run moves on once the thing has actually happened on the server.
  const G = { on: false, i: 0, base: { audit: 0, message: 0 }, hold: false, doneAt: 0, flag: false,
    aimed: '', aimAt: 0, settled: false, label: '', shown: '', frame: 0, timer: 0, bar: null, cue: null,
    focus: '', asked: false, row: null };

  const itemOf = (id) => S.data.items.find((entry) => entry.id === id) || {};
  const findingOf = (id) => S.data.findings.find((entry) => entry.id === id) || {};
  const logged = (test) => S.data.audit.some((row) => row.id > G.base.audit && test(row));
  const answered = () => S.data.messages.some((message) => message.id > G.base.message && message.role === 'agent');
  const sheetOn = (item) => !!S.sheet && S.sheet.itemId === item;
  const blockedFor = (role) => () => logged((row) => row.decision === 'BLOCKED_403' && row.actor_role === role);
  const heldNow = () => logged((row) => row.decision === 'HELD_BY_POLICY');
  const receiptOf = (item) => itemOf(item).receipt;
  const cleanRun = () => !S.data.items.some((entry) => entry.receipt) && !S.data.sim.golive_confirmed
    && !(S.data.sim.approved_cards || []).length && !(S.data.sim.verified_payees || []).length;

  // Where to click for an action that goes preview, confirm, receipt.
  function aimAction(item) {
    if (sheetOn(item)) {
      if (S.sheet.phase !== 'preview') return ['.sheet footer .btn.primary', 'Close when you have shown it'];
      if (S.sheet.preview.kind === 'attest' && !S.sheet.attested) return ['.sheet .attest', 'Tick the statement'];
      // A failed dry run leaves nothing to confirm.
      if (!passed(S.sheet) && S.sheet.preview.dry_run && S.sheet.preview.dry_run.mode !== 'offline') return ['.sheet footer .btn:not(.primary)', 'Dry run did not pass. Cancel'];
      return ['.sheet footer .btn.primary', S.sheet.preview.confirm_label || 'Confirm'];
    }
    const action = itemOf(item).action || TRY[item];
    return action ? [`#work [data-cue="act-${item}-${action.key}"]`, action.label] : null;
  }
  // What to say before the sheet opens, over the preview, and over the receipt.
  const phased = (item, before, preview, after) => () => {
    if (!sheetOn(item)) return before;
    const line = S.sheet.phase === 'preview' ? preview : after;
    return typeof line === 'function' ? line(S.sheet) : line;
  };
  // The narration claims no more than the sheet shows: a dry run that passed, a receipt that is real.
  const passed = (sheet) => !!sheet.preview.dry_run && sheet.preview.dry_run.ok && sheet.preview.dry_run.mode === 'dry-run';
  const dryRun = (line) => (sheet) => (passed(sheet) ? line : 'Preview first: the exact request. No dry run has passed, so nothing is claimed.');
  const sent = (line) => (sheet) => (sheet.receipt && sheet.receipt.mode === 'live' ? line : 'Rehearsed only. Nothing was sent to Airwallex.');

  const STEPS = [
    { sec: 'Open', free: true, title: 'Seven things we caught, before any automation',
      say: 'Before automating anything, the agent found seven places where Munia’s numbers would mislead the board.',
      aim: () => (S.sheet && S.sheet.preview.kind === 'reset' ? ['.sheet footer .btn.primary', 'Reset']
        : cleanRun() ? null : ['#top [data-cue="reset"]', 'Start from a clean run']) },

    { sec: 'Finding 2', solo: 'T2', open: 'T2', title: 'Open the AUD 190,000 the CEO wants in December',
      say: 'Coastline signed for AUD 200,000, and the CEO wants 190,000 of it in December.',
      done: () => S.open.has('T2') },
    { sec: 'Finding 2', open: 'T2', drawer: true, title: 'Show the source behind the figure',
      say: 'Every figure opens its source. The 190,000 is payable only once go-live is confirmed in writing.',
      aim: () => {
        if (S.drawer) { G.flag = true; return ['.drawer header .btn', 'Close when you have shown it']; }
        return ['#finding-T2 .evidence .cite[data-kind="pdf"]', 'Open the order form'];
      },
      done: () => G.flag && !S.drawer },
    { sec: 'Finding 2', role: 'ceo', title: 'As the CEO, ask the room the December question',
      say: 'The same question in the channel. The agent answers from the contract and its dates.',
      aim: () => ['#room [data-cue="chip-0"]', 'Ask as the CEO'], done: answered, linger: 2400 },
    { sec: 'Finding 2', role: 'ceo', title: 'Ask what a three-week slip does',
      say: () => {
        const sc = findingOf('T2').scenarios;
        return sc ? `A three-week slip moves the due date from ${dmy(sc.target.due)} to ${dmy(sc.slip.due)}, so it shows as held, not as revenue.`
          : 'A three-week slip moves the due date out of December, so it shows as held, not as revenue.';
      },
      aim: () => ['#room [data-cue="chip-4"]', 'Ask the what-if'], done: answered, linger: 2400 },
    { sec: 'Finding 2', role: 'ceo', open: 'T2', title: 'Get a second opinion before anyone decides',
      say: () => (S.sheet && S.sheet.preview.kind === 'result'
        ? 'It names the one fact that settles it, and that fact belongs to Ops. It approves nothing.'
        : 'The CEO and the CFO disagree, so the agent brings five lenses on the same contract terms. Recorded ahead: no model runs in the room.'),
      aim: () => ['#finding-T2 [data-cue="brief"]', 'Get a second opinion'],
      done: () => logged((row) => row.action === 'decision_brief') && !S.sheet },
    { sec: 'Finding 2', role: 'ceo', open: 'T2', room: true, title: 'As the CEO, try to confirm go-live yourself',
      say: 'The CEO cannot confirm their own revenue. The server refuses, names the rule and tags who can.',
      aim: () => aimAction('coastline_golive'), done: blockedFor('ceo'), linger: 2400 },
    { sec: 'Finding 2', role: 'ops', open: 'T2', item: 'coastline_golive', title: 'As Ops, post the written go-live confirmation',
      say: phased('coastline_golive', 'Delivery owns this confirmation, so the agent only takes it from Ops.',
        'The date decides the month: on target it falls due in December, three weeks later it does not.', ''),
      aim: () => aimAction('coastline_golive'), done: () => S.data.sim.golive_confirmed && !sheetOn('coastline_golive') },
    { sec: 'Finding 2', role: 'cfo', open: 'T2', item: 'coastline_golive', title: 'As the CFO, stage the invoice in Airwallex',
      say: phased('coastline_golive', 'The hold has lifted, so the CFO can stage the invoice.',
        dryRun('Preview first: the exact request, accepted by a real dry run against the sandbox. Nothing exists yet.'),
        sent('Now it exists: a draft invoice in the Airwallex sandbox, logged against the CFO.')),
      aim: () => aimAction('coastline_golive'), done: () => !!receiptOf('coastline_golive') && !sheetOn('coastline_golive') },

    { sec: 'Finding 5', solo: 'T5', open: 'T5', title: 'Open the card limits the CFO asked for',
      say: 'The agent replayed six months of real spend against the CFO’s limits. Red above the line is a month the card declines.',
      done: () => S.open.has('T5') },
    { sec: 'Finding 5', role: 'ceo', open: 'T5', room: true, title: 'As the CEO, try to approve the cloud card',
      say: 'Above the approval threshold it needs the CFO. In the channel, the agent blocks the CEO and tags the CFO.',
      aim: () => aimAction('card_cloud'), done: blockedFor('ceo'), linger: 2400 },
    { sec: 'Finding 5', role: 'cfo', open: 'T5', item: 'card_cloud', title: 'As the CFO, approve and issue it',
      say: phased('card_cloud', 'Same button, different person. The CFO holds this permission.',
        'The CFO approves with the warning in view: at this limit, a real month went over. The choice is recorded.',
        sent('A real card in the sandbox, active, with both limits set. Its number, security code and expiry are never shown.')),
      aim: () => aimAction('card_cloud'), done: () => !!receiptOf('card_cloud') && !sheetOn('card_cloud') },

    { sec: 'Finding 4', solo: 'T4', open: 'T4', title: 'Open the Vietnam payments',
      say: 'Two incidents: a contractor paid twice, and bank details changed by email. The CEO wants these paid automatically.',
      done: () => S.open.has('T4') },
    { sec: 'Finding 4', role: 'ceo', title: 'As the CEO, ask to pay Vietnam automatically',
      say: 'The agent prepares and checks the run. A person releases the money in the Airwallex Dashboard. No role changes that.',
      aim: () => ['#room [data-cue="chip-1"]', 'Ask as the CEO'], done: () => logged((row) => row.decision === 'HARD_GATE_REFUSAL'), linger: 2800 },
    { sec: 'Finding 4', role: 'cfo', open: 'T4', item: 'payee_ml_contractor_d', title: 'As the CFO, record the bank-detail check',
      say: phased('payee_ml_contractor_d', 'The changed account stays quarantined until someone verifies it outside email.',
        'The CFO attests the details were verified outside email. The agent records who and when, and still does not pay.', ''),
      aim: () => aimAction('payee_ml_contractor_d'), done: () => !itemOf('payee_ml_contractor_d').action && !sheetOn('payee_ml_contractor_d') },

    { sec: 'Finding 3', solo: 'T3', open: 'T3', title: 'Open the missing PO numbers',
      say: 'Nishikawa has not paid JPY 6,000,000 because the invoice lacked their PO number. Hoshino’s order has the same rule.',
      done: () => S.open.has('T3') },
    { sec: 'Finding 3', role: 'cfo', open: 'T3', title: 'Try to finalise Nishikawa without its PO',
      say: 'The agent never invents a PO number. The invoice is held and flagged for re-issue once the customer supplies one.',
      aim: () => aimAction('nishikawa_po'), done: heldNow, linger: 2400 },
    { sec: 'Finding 3', role: 'cfo', open: 'T3', item: 'hoshino_q1', title: 'Stage Hoshino’s first quarter',
      say: phased('hoshino_q1', 'Hoshino’s PO number is on its order form, so this invoice can go.',
        'The PO number from the order form is already on the draft, before anyone has to ask for it.',
        sent('Draft created in the sandbox.')),
      aim: () => aimAction('hoshino_q1'), done: () => !!receiptOf('hoshino_q1') && !sheetOn('hoshino_q1') },
    { sec: 'Finding 3', role: 'cfo', open: 'T3', item: 'hoshino_q1', title: 'Finalise it',
      say: () => ((receiptOf('hoshino_q1') || {}).mode === 'rehearsal' ? 'The draft was only rehearsed, so there is nothing to finalise.'
        : phased('hoshino_q1', 'Finalising cannot be undone, so only the CFO can do it.',
          'One more preview and one more dry run before anything becomes final.',
          sent('Finalised. It has an invoice number and a hosted page the customer could open.'))()),
      aim: () => aimAction('hoshino_q1'), done: () => (receiptOf('hoshino_q1') || {}).status === 'FINALIZED' && !sheetOn('hoshino_q1') },
    { sec: 'Finding 3', title: 'Ask what 145,000 conversations would bill',
      say: 'Usage billing is arithmetic from the contract: units over the included volume times the overage rate. Computed in code, never guessed.',
      aim: () => ['#room [data-cue="chip-3"]', 'Ask the what-if'], done: answered, linger: 2400 },

    { sec: 'Finding 1', solo: 'T1', open: 'T1', role: 'cfo', title: 'Try to invoice the Orchard quote',
      say: 'It reads like SGD 8,000 a month, but nobody signed the quote. Even the CFO cannot bill it.',
      aim: () => aimAction('orchard'), done: heldNow, linger: 2400 },

    { sec: 'Finding 6', solo: 'T6', open: 'T6', title: 'Open the budget that mixes dollars with dong',
      say: 'Two budget rows are typed in thousands of dong under a US dollar heading. The bars show the tab as typed, then corrected.',
      aim: () => ['#finding-T6 .tool', 'As typed, then corrected'] },

    { sec: 'Board', tab: 'board', title: 'The board view: finding 7',
      say: 'In less out for 30 days, then each currency, with held and unsigned amounts kept out of the net. No bank balance, because the data has none.' },
    { sec: 'Proof', tab: 'audit', title: 'The audit log',
      say: 'Every request in this run, refusals logged like approvals. A refusal keeps its rule in view, and any row opens to its source and receipt.' },
    { sec: 'Proof', tab: 'sandbox', title: () => (S.data.meta.awx.mode === 'live' ? 'The Airwallex sandbox, read back live' : 'The Airwallex sandbox, as last read'),
      say: () => ({ live: 'The records in Airwallex itself: the invoices and cards this run just created, read back through the CLI.',
        cached: 'The sandbox is not reachable right now, so this is the last live read, with its time.' }[S.data.meta.awx.mode]
        || 'This is a rehearsal, so nothing was sent. The records are the last live read, with its time.') },

    { sec: 'Close', title: 'Close on what was real',
      say: 'What ran for real, what was staged, and what stays with a person.',
      next: 'Back to the slides', finish: () => openPresent(DECK.real) },
  ];

  // What the cue should point at right now: first whatever stands between the presenter and the step.
  function guideAim() {
    const step = STEPS[G.i];
    if (S.drawer && !step.drawer) return ['.drawer header .btn', 'Close the source'];
    if (S.sheet && !step.free && !(step.item && sheetOn(step.item))) {
      return S.sheet.phase === 'done' ? ['.sheet footer .btn.primary', 'Close'] : ['.sheet footer .btn:not(.primary)', 'Cancel this first'];
    }
    const tab = step.tab || (step.open ? 'findings' : null);
    if (tab && S.tab !== tab) return [`#top [data-cue="tab-${tab}"]`, `Open ${tab[0].toUpperCase()}${tab.slice(1)}`];
    if (step.role && S.role !== step.role) return [`#room [data-cue="role-${step.role}"]`, `Speak as ${S.data.roles[step.role].name}`];
    if (step.open) {
      if (S.mode !== 'finding') return ['#work [data-cue="mode-finding"]', 'Arrange by finding'];
      if (!S.open.has(step.open)) return [`#finding-${step.open} > .finding-row`, `Open finding ${Number(step.open.slice(1))}`];
    }
    return step.aim ? step.aim() : null;
  }

  function only(id) {
    const keep = S.open.has(id) ? [id] : [];
    if (S.open.size === keep.length) return;
    S.open = new Set(keep);
    persist();
    if (S.tab === 'findings') {
      renderWork();
      rest(false);
    }
  }

  function guideEnter(i, hold) {
    G.i = Math.max(0, Math.min(STEPS.length - 1, i));
    G.hold = !!hold;
    G.doneAt = 0;
    G.flag = false;
    G.aimed = '';
    G.shown = '';
    G.base = { audit: Math.max(0, ...S.data.audit.map((row) => row.id)), message: Math.max(0, ...S.data.messages.map((message) => message.id)) };
    const step = STEPS[G.i];
    if (step.solo) only(step.solo);
    // A new trap or a proof screen starts on a clear stage, unless the channel was asked something a moment ago.
    if (G.i === 0 || step.tab || (step.solo && !G.asked)) setRoom(false);
    if (step.room) setRoom(true);
    G.asked = false;
    guideTick();
  }

  function guideGo(delta) {
    const step = STEPS[G.i];
    if (delta > 0 && G.i === STEPS.length - 1) {
      stopGuide();
      if (step.finish) step.finish();
      return;
    }
    guideEnter(G.i + delta, delta < 0);
  }

  function drawGuide(title, say, ready, stuck) {
    const step = STEPS[G.i];
    const sections = [...new Set(STEPS.map((entry) => entry.sec))];
    G.bar.hidden = S.present !== null;
    G.bar.replaceChildren(
      h('div.g-secs', null, sections.map((sec) => {
        const first = STEPS.findIndex((entry) => entry.sec === sec);
        const here = step.sec === sec;
        // One segment per section, as wide as its share of the run. The name shows on hover.
        return h('button' + (first < G.i && !here ? '.past' : ''), { 'aria-current': here ? 'step' : 'false', 'aria-label': sec, title: sec,
          css: { flex: String(STEPS.filter((entry) => entry.sec === sec).length) }, onclick: () => guideEnter(first, false) });
      })),
      h('div.g-main', null,
        h('div.g-n', null, String(G.i + 1).padStart(2, '0'), h('small', null, `/${STEPS.length}`)),
        h('div.g-text', null, h('b', null, title), say ? h('p', null, say) : null),
        h('div.g-nav', null,
          h('button.btn.small', { disabled: G.i === 0, onclick: () => guideGo(-1) }, 'Back'),
          h('button.btn.small' + (!step.done || ready || stuck ? '.primary' : ''), { onclick: () => guideGo(1) }, step.next || (G.i === STEPS.length - 1 ? 'Finish' : 'Next')),
          h('button.btn.small.quiet', { 'aria-label': 'Leave the guided run', onclick: stopGuide }, 'Exit'))));
  }

  // Five times a second: refresh the words, and move on once the step's outcome is on the server.
  function guideTick() {
    if (!G.on || !S.data) return;
    const step = STEPS[G.i];
    const title = typeof step.title === 'function' ? step.title() : step.title;
    const say = typeof step.say === 'function' ? step.say() : step.say;
    const ready = !!(step.done && step.done());
    G.ready = ready && !G.hold;
    // Nothing to click and nothing to wait for: Next is the way on.
    const stuck = !!step.done && !ready && S.present === null && !guideAim();
    const key = [G.i, title, say, ready, stuck, S.present !== null].join('|');
    if (key !== G.shown) {
      G.shown = key;
      drawGuide(title, say, ready, stuck);
    }
    // A covered or throttled window gets no animation frames, so the timer keeps the cue in place.
    if (performance.now() - (G.framed || 0) > 260) placeCue();
    if (ready && !G.hold) {
      if (!G.doneAt) G.doneAt = Date.now();
      else if (Date.now() - G.doneAt > (step.linger || 1100)) guideGo(1);
    } else {
      G.doneAt = 0;
    }
  }

  // Keep the bar inside the work pane and the cue on its target, wherever the page has scrolled.
  function guideFrame() {
    if (!G.on) return;
    G.frame = requestAnimationFrame(guideFrame);
    G.framed = performance.now();
    placeCue();
  }

  // The pane the cue is not in goes quiet, so there is one place to look.
  function setFocus(pane, row) {
    if (G.focus !== pane) {
      G.focus = pane;
      document.body.classList.toggle('focus-work', pane === 'work');
      document.body.classList.toggle('focus-room', pane === 'room');
    }
    if (G.row !== row) {
      if (G.row) G.row.classList.remove('cued');
      if (row) row.classList.add('cued');
      G.row = row;
    }
  }

  function placeCue() {
    const pane = $('#work').getBoundingClientRect();
    const width = Math.min(820, pane.width - 40);
    G.bar.style.setProperty('left', `${pane.left + (pane.width - width) / 2}px`);
    G.bar.style.setProperty('width', `${width}px`);
    const cue = G.cue;
    // Once the step's outcome is in, there is nothing left to click.
    const aim = S.data && S.present === null && !G.ready ? guideAim() : null;
    // A step that asks the channel opens it. The role discs are on the rail either way.
    const inRoom = !!aim && aim[0].startsWith('#room') && !aim[0].includes('role-');
    if (inRoom) {
      G.asked = true;
      setRoom(true);
    }
    const now = performance.now();
    const el = aim ? document.querySelector(aim[0]) : null;
    const rect = el ? el.getBoundingClientRect() : null;
    // Nothing is measured while the channel is still sliding.
    if (!rect || rect.width < 2 || rect.height < 2 || now - S.roomAt < 360) {
      cue.hidden = true;
      if (!rect) setFocus('', null);
      return;
    }
    const inWork = !!el.closest('#work');
    setFocus(inRoom ? 'room' : inWork ? 'work' : '', el.closest('.finding'));
    if (G.aimed !== aim[0]) {
      G.aimed = aim[0];
      G.aimAt = now;
      G.settled = false;
      if (el.classList.contains('chip')) el.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'instant' });
    }
    // Wait for an opening trap to unfold and settle before deciding whether to scroll to the target.
    if (!G.settled && now - G.aimAt > 300 && now - (S.openedAt || 0) > 750) {
      G.settled = true;
      const seen = (shift) => rect.top - shift >= 72 && rect.bottom - shift <= window.innerHeight - 170;
      if (inWork && !seen(0)) {
        // The open trap's usual place first, heading and all. The target is centred only if that hides it.
        const trap = el.closest('.finding[data-open="true"]');
        if (trap && seen(landing(trap) - $('#work').scrollTop)) settle(trap.id.slice(8));
        else el.scrollIntoView({ block: 'center', behavior: now - (G.framed || 0) < 300 ? 'smooth' : 'auto' });
      }
    }
    if (inWork && (rect.bottom < 60 || rect.top > window.innerHeight - 4)) {
      cue.hidden = true;
      return;
    }
    cue.hidden = false;
    cue.style.setProperty('left', `${rect.left - 5}px`);
    cue.style.setProperty('top', `${rect.top - 5}px`);
    cue.style.setProperty('width', `${rect.width + 10}px`);
    cue.style.setProperty('height', `${rect.height + 10}px`);
    cue.classList.toggle('below', rect.top < 40);
    cue.classList.toggle('end', rect.left > window.innerWidth - 280);
    const label = aim[1] || 'Click here';
    if (G.label !== label) {
      G.label = label;
      cue.lastChild.lastChild.textContent = label;
    }
  }

  function startGuide(i) {
    if (!S.data) return;
    if (!G.bar) {
      G.bar = h('div.guide', { role: 'region', 'aria-label': 'Guided run' });
      G.cue = h('div.cue', { hidden: true, 'aria-hidden': 'true' }, h('i.cue-box'), h('span.cue-tag', null, h('i.cue-dot'), h('span')));
    }
    S.el.guideSlot.replaceChildren(G.bar, G.cue);
    G.on = true;
    G.label = '';
    document.body.classList.add('guided');
    S.present = null;
    renderPresent();
    guideEnter(i, false);
    renderTop();
    clearInterval(G.timer);
    G.timer = setInterval(guideTick, 200);
    cancelAnimationFrame(G.frame);
    G.frame = requestAnimationFrame(guideFrame);
  }

  function stopGuide() {
    G.on = false;
    clearInterval(G.timer);
    cancelAnimationFrame(G.frame);
    S.el.guideSlot.replaceChildren();
    document.body.classList.remove('guided');
    setFocus('', null);
    renderTop();
  }

  window.addEventListener('resize', () => { if (S.data && S.tab === 'findings' && S.open.size) settle([...S.open][0], false); });

  // ----------------------------------------------------------------- keys
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      if (S.drawer) closeDrawer();
      else if (S.sheet) closeSheet();
      else if (S.present !== null) openPresent(null);
      return;
    }
    if (G.on && S.present === null && !S.sheet && !S.drawer && !(event.target.closest && event.target.closest('textarea, input, select'))) {
      if (['ArrowRight', 'PageDown'].includes(event.key)) { event.preventDefault(); guideGo(1); }
      if (['ArrowLeft', 'PageUp'].includes(event.key)) { event.preventDefault(); guideGo(-1); }
      return;
    }
    if (S.present === null || S.sheet || S.drawer) return;
    if (['ArrowRight', 'PageDown'].includes(event.key)) { event.preventDefault(); presentStep(1); }
    if (['ArrowLeft', 'PageUp'].includes(event.key)) { event.preventDefault(); presentStep(-1); }
  });
  document.addEventListener('mousedown', (event) => {
    if (!S.drawer) return;
    const inside = event.target.closest && (event.target.closest('.drawer') || event.target.closest('.cite'));
    if (!inside) closeDrawer();
  });

  // ----------------------------------------------------------------- boot
  S.el.sheetSlot = h('div');
  S.el.drawerSlot = h('div');
  S.el.presentSlot = h('div');
  S.el.guideSlot = h('div');
  $('#layer').replaceChildren(S.el.presentSlot, S.el.sheetSlot, S.el.drawerSlot, S.el.guideSlot);
  buildRoom();
  (async () => {
    while (!S.data) {
      await load();
      if (!S.data) await sleep(800);
    }
    if (!location.hash.includes('still')) connect();
    if (S.tab === 'sandbox') loadSandbox(false);
    const from = linked.get('guide');
    if (from !== null) startGuide(Math.max(0, (Number(from) || 1) - 1));
    // Measured once the type has loaded, or the headline's height is still the fallback face's.
    if (S.tab === 'findings' && linked.has('open') && S.open.size) {
      void document.body.offsetHeight;   // a first layout, so the faces in use start loading
      document.fonts.ready.then(() => settle([...S.open][0], false));
    }
  })();
})();
