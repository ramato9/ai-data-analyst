import { esc, icon, num, plural, duration, grid, toCsv, download, highlight, markdown } from './util.js';
import { chartCard } from './charts.js';
import { openExport } from './export.js';
import { isMetrics, metrics } from './report.js';

const $ = (s, root = document) => root.querySelector(s);
const S = { spaces: [], ws: null, status: null, live: null, open: new Set(), adding: '', view: 'chat', cards: null };
const main = $('#main'), sidebar = $('#sidebar'), dialog = $('#dialog'), fileInput = $('#file');

/* ---------- server ---------- */
async function api(path, options = {}) {
  const init = { ...options, headers: { 'X-Analyst': '1', ...(options.headers ?? {}) } };
  if (options.json !== undefined) { init.body = JSON.stringify(options.json); init.headers['Content-Type'] = 'application/json'; }
  let r;
  try { r = await fetch('/api' + path, init); } catch { throw new Error('The app is not responding. Is it still running in the terminal?'); }
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${r.status}).`);
  }
  return options.raw ? r : r.json();
}
function toast(text) {
  const t = Object.assign(document.createElement('div'), { className: 'toast', textContent: text });
  const old = [...$('#toasts').children];
  old.filter((x, i) => x.textContent === text || i < old.length - 1).forEach((x) => x.remove());
  $('#toasts').append(t);
  setTimeout(() => t.remove(), 6000);
}
const guard = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message); } };

/* ---------- sidebar ---------- */
const TYPE = (t) => (/INT|DOUBLE|FLOAT|DECIMAL|REAL/.test(t) ? 'number' : /DATE|TIME/.test(t) ? 'date' : t === 'BOOLEAN' ? 'yes/no' : 'text');
function modelName() {
  const s = S.status;
  if (!s?.provider) return null;
  return (s.provider === 'claude' ? s.claude_models : s.ollama_models).find((m) => m.id === s.model)?.label ?? s.model;
}
function drawSidebar() {
  const tables = Object.entries(S.ws?.tables ?? {});
  const list = (derived) => tables.filter(([, t]) => t.derived === derived).map(([name, t]) => {
    const open = S.open.has(name);
    return `<div class="table-group"><div class="row"><button class="twist" data-twist="${esc(name)}" aria-expanded="${open}" aria-label="Columns of ${esc(name)}">${icon('chevron')}</button>
      <button class="grow" data-table="${esc(name)}" title="Look inside ${esc(name)}">${esc(name)}</button><span class="n">${num(t.rows)}</span></div>
      ${open ? `<ul class="cols">${t.columns.map((c) => `<li><span title="${esc(c.name)}">${esc(c.name)}</span><span>${TYPE(c.type)}</span></li>`).join('')}</ul>` : ''}</div>`;
  }).join('');
  const made = list(true);
  const name = modelName();
  const top = $('.side-scroll', sidebar)?.scrollTop ?? 0;
  sidebar.innerHTML = `<div class="brand"><img src="/static/icon.svg" alt="">AI Data Analyst</div>
    <div class="side-scroll">
      <button class="row" data-act="new">${icon('plus')}<span class="grow">New dataset</span></button>
      ${S.spaces.length ? `<div class="side-head">Datasets</div>` : ''}
      ${S.spaces.map((w) => `<div class="ws"><button class="row ${w.id === S.ws?.id ? 'on' : ''}" data-ws="${w.id}" ${w.id === S.ws?.id ? 'aria-current="page"' : ''}>${icon('db')}<span class="grow">${esc(w.name)}</span></button>
        <button class="more" data-more="${w.id}" aria-label="Options for ${esc(w.name)}">${icon('more')}</button></div>`).join('')}
      ${S.ws ? `<div class="side-head">Tables<button data-act="add" aria-label="Add data" title="Add data">${icon('plus')}</button></div>${list(false) || '<p class="muted" style="padding:0 8px;font-size:14px">No tables yet</p>'}` : ''}
      ${made ? `<div class="side-head">Saved results</div>${made}` : ''}
      ${S.ws?.formulas?.length ? `<button class="row" data-act="formulas" style="margin-top:10px">${icon('formula')}<span class="grow">Report formulas</span><span class="n">${S.ws.formulas.length}</span></button>` : ''}
    </div>
    <div class="side-foot"><button class="row model" data-act="settings" title="Model settings"><i class="dot ${name ? 'ok' : 'off'}"></i><span class="grow">${esc(name ?? (S.status ? 'Choose a model' : 'Looking for a model…'))}</span></button>
      <button class="icon-btn" data-act="theme" aria-label="Switch light or dark theme" title="Switch theme">${icon(isDark() ? 'sun' : 'moon')}</button></div>`;
  $('.side-scroll', sidebar).scrollTop = top;
}
const isDark = () => (document.documentElement.dataset.theme ?? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')) === 'dark';
const closeNav = () => { $('#app').classList.remove('open'); $('#scrim').hidden = true; };

/* ---------- main area ---------- */
const topBar = (title, extra = '') => `<header class="top"><button class="icon-btn menu" data-act="nav" aria-label="Open menu">${icon('menu')}</button><h1 class="grow">${esc(title)}</h1>${extra}</header>`;
const addButtons = () => `<button class="dropzone" data-act="browse">${icon('upload')}<div><b>Drop files here, or choose them</b><span>CSV, Excel, Power BI, Tableau, Parquet, JSON, SQLite or DuckDB, up to 300 MB each</span></div></button>`;
const modelBanner = () => (modelName() || !S.status ? '' : `<div class="banner"><p>No AI model is set up yet, so questions can't be answered.</p><button class="btn small" data-act="settings">Set up a model</button></div>`);

function drawMain() {
  if (!S.ws || !Object.keys(S.ws.tables).length) {
    main.innerHTML = `${topBar(S.ws?.name ?? '')}<div class="scroll"><section class="welcome">
      <h1>Ask your data a question. See how it got the answer.</h1>
      <p>Add a file or a database and ask in plain words. The analyst writes the SQL and Python, draws the charts, and links each figure to the step it came from.</p>
      ${S.adding ? `<div class="busy-line" role="status"><span class="spin"></span>${esc(S.adding)}</div>` : `${addButtons()}
      <div class="alt"><button class="btn" data-act="sample">Try the sample coffee store</button><button class="btn" data-act="connect">Connect Postgres or MySQL</button></div>`}
      ${modelBanner()}</section></div>`;
    if (!S.ws) $('.top', main).style.borderBottomColor = 'transparent';
    return;
  }
  if (S.view === 'board') return void guard(drawBoard)();
  const chat = S.ws.chat;
  main.innerHTML = `${topBar(S.ws.name, tools())}
    <div class="scroll"><div class="lane"></div></div>
    <div class="composer"><form><textarea rows="1" aria-label="Your question" placeholder="Ask a question about your data"></textarea><button class="send" aria-label="Ask">${icon('send')}</button></form></div>`;
  const lane = $('.lane', main);
  if (!chat.length && !S.live) lane.innerHTML = startView();
  chat.forEach((t) => lane.append(turnView(t)));
  if (S.live) lane.append(S.live.el);
  drawComposer();
  if (chat.length) scrollDown(true);
  if (matchMedia('(min-width: 861px)').matches) $('textarea', main).focus({ preventScroll: true });
}
// Which buttons make sense depends on what there is to export or clear.
function tools() {
  const n = Object.keys(S.ws.pins).length, board = S.view === 'board';
  const some = board ? n : S.ws.chat.some((t) => t.status === 'done');
  return `<nav class="tabs" aria-label="View"><button data-act="chat" ${board ? '' : 'aria-current="page"'}>Chat</button><button data-act="board" ${board ? 'aria-current="page"' : ''}>Dashboard${n ? `<i>${n}</i>` : ''}</button></nav>
    <span class="top-tools">${some ? `<button class="btn small" data-act="export" aria-label="Export or share" title="Export or share">${icon('share')}<span>Export</span></button>` : ''}
    ${!board && (S.ws.chat.length || S.live) ? `<button class="icon-btn" data-act="clear" aria-label="Clear chat" title="Clear chat">${icon('trash')}</button>` : ''}</span>`;
}
function drawTools() {
  if (!S.ws || !$('.tabs', main)) return;
  $('.top-tools', main).remove();
  $('.tabs', main).outerHTML = tools();
}

/* ---------- dashboard ---------- */
const pinButton = (turn, step) => {
  const on = step.id in S.ws.pins, text = on ? 'Remove from dashboard' : 'Add to dashboard';
  return `<button class="icon-btn pin" data-pin="${esc(turn)}" data-step-id="${esc(step.id)}" aria-pressed="${on}" title="${text}" aria-label="${text}">${icon('pin')}</button>`;
};
const togglePin = async (b) => {
  const step = b.dataset.stepId, card = S.ws.pins[step], ws = S.ws;
  ws.pins = card ? await api(`/workspaces/${ws.id}/dashboard/${card}`, { method: 'DELETE' })
    : await api(`/workspaces/${ws.id}/dashboard`, { method: 'POST', json: { turn: b.dataset.pin, step } });
  if (S.ws !== ws) return;
  main.querySelectorAll(`[data-step-id="${CSS.escape(step)}"]`).forEach((x) => { x.outerHTML = pinButton(x.dataset.pin, { id: step }); });
  drawTools();
  toast(card ? 'Removed from the dashboard' : 'Added to the dashboard');
};
async function drawBoard() {
  const ws = S.ws;
  const here = () => S.ws === ws && S.view === 'board', path = `/workspaces/${ws.id}/dashboard`;
  main.innerHTML = `${topBar(ws.name, tools())}<div class="scroll"><div class="board-lane"></div></div>`;
  S.cards = null;
  // The last results appear at once; the queries then run again and only changed data is redrawn.
  const saved = await api(path + '?saved=true');
  if (!here()) return;
  drawCards(saved);
  if (!saved.length) return;
  const fresh = await api(path);
  if (here() && fresh.length === S.cards.length && JSON.stringify(fresh) !== JSON.stringify(S.cards)) drawCards(fresh);
}
function drawCards(cards) {
  S.cards = cards;
  const lane = $('.board-lane', main);
  if (!cards.length) {
    lane.innerHTML = `<section class="empty"><h2>Your dashboard is empty</h2><p>Ask a question, then use the ${icon('pin')} button on a chart or a query result to keep it here. Everything on the dashboard updates when the data does.</p><button class="btn primary" data-act="chat">Go to the chat</button></section>`;
    return;
  }
  lane.innerHTML = '<div class="board"></div>';
  cards.forEach((c) => lane.firstChild.append(cardView(c)));
}
function cardView(card) {
  const more = `<button class="icon-btn" data-card="${card.id}" title="Card options" aria-label="Options for ${esc(card.title)}">${icon('more')}</button>`;
  let el;
  if (card.view.chart) el = chartCard({ ...card.view.chart, title: card.title }, more);
  else {
    el = document.createElement('figure');
    el.className = 'chart';
    el.innerHTML = `<div class="chart-head"><h3>${esc(card.title)}</h3><div class="chart-tools">${more}</div></div>${isMetrics(card.view) ? metrics(card.view) : grid(card.view.columns, card.view.rows)}`;
  }
  if (card.wide) el.classList.add('wide');
  if (card.error) el.insertAdjacentHTML('beforeend', `<p class="stale" title="${esc(card.error)}">${icon('alert')}Showing the last result: the query no longer works with the current tables.</p>`);
  el.dataset.id = card.id;
  const head = $('.chart-head', el);
  head.draggable = true;
  head.title = 'Drag to move';
  head.ondragstart = (e) => { e.dataTransfer.setData('text/card', card.id); e.dataTransfer.effectAllowed = 'move'; setTimeout(() => el.classList.add('moving')); };
  head.ondragend = () => { el.classList.remove('moving'); main.querySelectorAll('.over').forEach((x) => x.classList.remove('over')); };
  el.ondragover = (e) => { if (e.dataTransfer.types.includes('text/card')) { e.preventDefault(); el.classList.add('over'); } };
  el.ondragleave = () => el.classList.remove('over');
  el.ondrop = guard(async (e) => {
    const id = e.dataTransfer.getData('text/card');
    if (!id) return;
    e.preventDefault();
    if (id !== card.id) await moveCard(id, S.cards.findIndex((c) => c.id === card.id));
  });
  return el;
}
const cardPath = (id) => `/workspaces/${S.ws.id}/dashboard/${id}`;
async function moveCard(id, position) {
  await api(cardPath(id), { method: 'PATCH', json: { position } });
  await drawBoard();
}
function openCard(id) {
  const at = S.cards.findIndex((c) => c.id === id), card = S.cards[at];
  openDialog(`${dlgHead('Card options')}<form><label for="title">Title</label><input class="field" id="title" value="${esc(card.title)}" maxlength="120" required>
    <label class="tick" style="margin-top:16px"><input type="checkbox" id="wide" ${card.wide ? 'checked' : ''}><span>Use the full width</span></label>
    <div class="alt"><button type="button" class="btn small" data-move="${at - 1}" ${at ? '' : 'disabled'}>Move earlier</button><button type="button" class="btn small" data-move="${at + 1}" ${at < S.cards.length - 1 ? '' : 'disabled'}>Move later</button></div>
    <div class="dlg-foot"><button type="button" class="btn" data-drop style="margin-right:auto">Remove</button><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">Save</button></div></form>`);
  $('form', dialog).onsubmit = guard(async (e) => {
    e.preventDefault();
    await api(cardPath(id), { method: 'PATCH', json: { title: $('#title', dialog).value, wide: $('#wide', dialog).checked } });
    dialog.close(); await drawBoard();
  });
  dialog.querySelectorAll('[data-move]').forEach((b) => { b.onclick = guard(async () => { dialog.close(); await moveCard(id, +b.dataset.move); }); });
  $('[data-drop]', dialog).onclick = guard(async () => { S.ws.pins = await api(cardPath(id), { method: 'DELETE' }); dialog.close(); await drawBoard(); });
}
const setView = (view) => {
  if (!S.ws || S.view === view) return;
  S.view = view;
  history.replaceState(null, '', '#' + S.ws.id + (view === 'board' ? '/dashboard' : ''));
  drawMain();
};
function startView() {
  const tables = Object.entries(S.ws.tables);
  return `<section class="start"><h2>What do you want to know?</h2>
    <p>${plural(tables.length, 'table')} ready, ${plural(tables.reduce((a, [, t]) => a + t.rows, 0), 'row')} in total.</p>${modelBanner()}
    ${S.adding ? `<div class="busy-line" role="status"><span class="spin"></span>${esc(S.adding)}</div>` : ''}
    <div class="cards">${tables.map(([n, t]) => `<button class="card" data-table="${esc(n)}"><b>${esc(n)}</b><span>${plural(t.rows, 'row')}, ${plural(t.columns.length, 'column')}</span></button>`).join('')}</div>
    <div class="asks"><h3>Try one of these</h3>${S.ws.suggestions.map((q) => `<button data-ask="${esc(q)}"><span>${esc(q)}</span>${icon('chevron')}</button>`).join('')}</div></section>`;
}
function drawComposer() {
  const form = $('.composer form', main);
  if (!form) return;
  const b = $('.send', form), box = $('textarea', form), live = !!S.live;
  b.innerHTML = icon(live ? 'stop' : 'send');
  b.setAttribute('aria-label', live ? 'Stop' : 'Ask');
  b.type = live ? 'button' : 'submit';
  b.dataset.act = live ? 'stop' : '';
  b.disabled = !live && !box.value.trim();
  box.placeholder = live ? 'You can type the next question while you wait' : S.ws.chat.length ? 'Ask a follow-up' : 'Ask a question about your data';
}
const pane = () => $('.scroll', main);
const nearEnd = () => { const p = pane(); return p && p.scrollHeight - p.scrollTop - p.clientHeight < 140; };
function scrollDown(now) {
  const p = pane();
  if (!p) return;
  if (now) p.style.scrollBehavior = 'auto';
  p.scrollTop = p.scrollHeight;
  if (now) p.style.scrollBehavior = '';
}

/* ---------- one step of the trace ---------- */
const TOOL = {
  make_plan: ['plan', 'Plan'], run_sql: ['table', 'Query'], run_python: ['code', 'Python'], create_chart: ['chart', 'Chart'],
};
function stepView(step, turn) {
  const [glyph, label] = TOOL[step.tool] ?? ['alert', step.tool];
  const { args = {}, view = {} } = step, running = step.ok === null;
  const li = document.createElement('li');
  li.className = `step ${step.tool in TOOL ? step.tool : ''} ${step.ok === false ? 'failed' : ''}`;
  li.id = 'step-' + step.id;
  if (step.tool === 'make_plan') {
    li.innerHTML = `<span class="node">${icon(glyph)}</span><div class="step-head"><span class="name">Plan</span></div><ol>${(view.steps ?? []).map((s) => `<li>${esc(s)}</li>`).join('')}</ol>`;
    return li;
  }
  const rows = view.chart?.rows ?? view.rows;
  const fact = running ? '' : step.ok === false ? 'failed' : [rows && plural(rows.length, 'row') + (view.truncated ? '+' : ''), duration((step.seconds ?? 0) * 1000)].filter(Boolean).join(', ');
  li.innerHTML = `<span class="node">${running ? '<span class="spin"></span>' : icon(step.ok === false ? 'alert' : glyph)}</span>
    <button class="step-head" aria-expanded="false" title="Show the ${label.toLowerCase()} and its result"><span class="name">${esc(args.purpose || label)}</span><span class="fact">${label}${fact ? ', ' + fact : ''}</span></button><div class="body" hidden></div>`;
  $('.step-head', li).onclick = () => toggleStep(li, step, undefined, turn);
  return li;
}
function toggleStep(li, step, open, turn) {
  const head = $('.step-head', li), body = $('.body', li);
  if (!body) return;
  open ??= body.hidden;
  if (open && !body.innerHTML) {
    const { args, view } = step, code = args.sql ?? args.code ?? '';
    body.innerHTML = `${code ? `<div class="code"><pre><code>${highlight(String(code), args.sql ? 'sql' : 'python')}</code></pre><button class="icon-btn copy" aria-label="Copy code" title="Copy code">${icon('copy')}</button></div>` : ''}
      ${view.error ? `<div class="err">${esc(view.error)}</div>` : ''}
      ${view.columns ? (view.rows.length ? grid(view.columns, view.rows) : '<p class="note">No rows</p>') : ''}
      ${view.truncated ? `<p class="note">Showing the first ${view.rows.length} rows</p>` : ''}
      ${turn && step.tool === 'run_sql' && view.rows?.length ? `<p class="keep">${pinButton(turn, step)}<span>Keep this result on the dashboard</span></p>` : ''}
      ${view.output?.trim() ? `<div class="out" tabindex="0">${esc(view.output.trim())}</div>` : ''}`;
    $('.copy', body)?.addEventListener('click', guard(async () => { await navigator.clipboard.writeText(String(code)); toast('Code copied'); }));
  }
  body.hidden = !open;
  head.setAttribute('aria-expanded', open);
}
function recheckView(figures) {
  const li = document.createElement('li');
  li.className = 'step recheck';
  li.innerHTML = `<span class="node">${icon('loop')}</span><div class="step-head"><span class="name">Checked the draft again: ${figures.length === 1 ? `the figure ${esc(figures[0])} was` : `${figures.length} figures (${esc(figures.slice(0, 5).join(', '))}${figures.length > 5 ? '…' : ''}) were`} not in any result</span></div>`;
  return li;
}

/* ---------- a finished turn ---------- */
function linkFigures(root, turn) {
  const home = new Map(turn.figures.map((f) => [f.text, f.step]));
  turn.unmatched.forEach((t) => home.set(t, null));
  if (!home.size) return;
  const keys = [...home.keys()].sort((a, b) => b.length - a.length).map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const re = new RegExp(`(?<![\\w.,])(?:${keys.join('|')})(?!\\w|[.,]\\d)`, 'g');
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), nodes = [];
  while (walker.nextNode()) if (!walker.currentNode.parentElement.closest('code,pre')) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const text = node.data, bits = [];
    let at = 0;
    for (const m of text.matchAll(re)) {
      bits.push(text.slice(at, m.index));
      const step = home.get(m[0]);
      const isStep = step && step !== 'data' && step !== 'question';
      const el = document.createElement(isStep ? 'button' : 'span');
      el.className = 'fig' + (step ? '' : ' lost');
      el.textContent = m[0];
      el.title = isStep ? 'Show where this figure comes from' : step === 'data' ? 'From the description of your data' : step === 'question' ? 'From your question' : 'Not found in any result. Check this one yourself.';
      if (isStep) el.dataset.step = step;
      const sign = bits.at(-1).match(/[$€£¥]$/);
      if (sign) { // keep "$" on the same line as its number
        bits[bits.length - 1] = bits.at(-1).slice(0, -1);
        const both = document.createElement('span');
        both.style.whiteSpace = 'nowrap';
        both.append(sign[0], el);
        bits.push(both);
      } else bits.push(el);
      at = m.index + m[0].length;
    }
    if (at) node.replaceWith(...bits, text.slice(at));
  }
}
function turnView(turn) {
  const el = document.createElement('article');
  el.className = 'turn';
  const work = turn.steps.filter((s) => s.tool !== 'make_plan').length;
  el.innerHTML = `<h2 class="q">${esc(turn.question)}</h2>`;
  if (turn.steps.length) {
    const toggle = document.createElement('button');
    toggle.className = 'trace-toggle';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.innerHTML = `${icon('chevron')}<span>How it was worked out: ${plural(work, 'step')} in ${duration(turn.ms)}</span>`;
    const list = document.createElement('ol');
    list.className = 'trace';
    list.hidden = true;
    turn.steps.forEach((s) => list.append(stepView(s, turn.id)));
    if (turn.rechecked?.length) list.append(recheckView(turn.rechecked));
    toggle.onclick = () => { list.hidden = !list.hidden; toggle.setAttribute('aria-expanded', !list.hidden); };
    el.append(toggle, list);
  }
  if (turn.answer && turn.status === 'done') {
    const a = document.createElement('div');
    a.className = 'answer';
    a.innerHTML = markdown(turn.answer);
    linkFigures(a, turn);
    a.addEventListener('click', (e) => {
      const id = e.target.closest('[data-step]')?.dataset.step;
      if (!id) return;
      const list = $('.trace', el), li = $('#step-' + id, el);
      list.hidden = false;
      $('.trace-toggle', el).setAttribute('aria-expanded', 'true');
      toggleStep(li, turn.steps.find((s) => s.id === id), true, turn.id);
      li.scrollIntoView({ block: 'center', behavior: 'smooth' });
      li.classList.remove('flash'); void li.offsetWidth; li.classList.add('flash');
    });
    el.append(a);
  }
  if (turn.status === 'done') turn.steps.filter((s) => s.view?.chart).forEach((s) => el.append(chartCard(s.view.chart, pinButton(turn.id, s))));
  if (turn.status === 'done') el.append(footView(turn));
  else {
    const p = document.createElement('div');
    p.className = 'problem' + (turn.status === 'stopped' ? ' quiet' : '');
    p.innerHTML = `<p>${esc(turn.status === 'stopped' ? 'You stopped this answer.' : turn.error || 'Something went wrong.')}</p><button class="btn small" data-ask="${esc(turn.question)}">Ask again</button>`;
    el.append(p);
  }
  return el;
}
function footView(turn) {
  const f = document.createElement('div');
  f.className = 'foot';
  const total = turn.figures.length + turn.unmatched.length;
  const badge = !total ? '' : turn.unmatched.length
    ? `<span class="badge warn" title="Figures marked with a wavy line were not found in any result. Check them yourself.">${icon('alert')}${turn.figures.length} of ${total} figures traced</span>`
    : `<span class="badge" title="Every figure in this answer was found in a query result. This does not prove the query was the right one: click a figure to see its source.">${icon('check')}${total === 1 ? 'Figure' : `All ${total} figures`} traced to results</span>`;
  f.innerHTML = `${badge}<button data-copy>${icon('copy')}Copy answer</button><span>${esc(turn.model)}, ${num(turn.tokens_in + turn.tokens_out)} tokens</span>`;
  $('[data-copy]', f).onclick = guard(async () => { await navigator.clipboard.writeText(turn.answer); toast('Answer copied'); });
  return f;
}

/* ---------- asking ---------- */
const PHASE = { plan: 'Reading your question', interpret: 'Looking at the results', check: 'Checking the figures' };
const WRITING = { make_plan: 'Making a plan', run_sql: 'Writing a query', run_python: 'Writing Python', create_chart: 'Preparing a chart' };

async function ask(question) {
  question = question.trim();
  if (!question || !S.ws) return;
  if (S.live) return toast('Wait for the current answer, or stop it.');
  await statusReady;
  if (!modelName()) return openSettings();
  if (S.live) return;
  const ws = S.ws, el = document.createElement('article');
  el.className = 'turn';
  el.innerHTML = `<h2 class="q">${esc(question)}</h2><ol class="trace"></ol><div class="answer" hidden></div><div class="live" role="status"><span class="spin"></span><span class="what">${PHASE.plan}</span></div><div class="thought"></div>`;
  const live = S.live = { el, ws: ws.id };
  if (!ws.chat.length) $('.lane', main).innerHTML = '';
  $('.lane', main).append(el);
  drawComposer();
  scrollDown();
  const list = $('.trace', el), answer = $('.answer', el), what = $('.what', el), thought = $('.thought', el);
  let text = '', thinking = '', turn = null, painting = false;
  const paint = () => {
    if (painting) return;
    painting = true;
    requestAnimationFrame(() => {
      painting = false;
      const follow = nearEnd();
      answer.hidden = !text.trim();
      answer.innerHTML = markdown(text);
      thought.innerHTML = '';
      if (!text.trim()) thought.append(Object.assign(document.createElement('div'), { textContent: thinking.slice(-600) }));
      if (follow) scrollDown(true);
    });
  };
  const on = {
    phase: (e) => { what.textContent = PHASE[e.phase]; thinking = ''; paint(); },
    text: (e) => { text += e.text; what.textContent = 'Writing the answer'; paint(); },
    thinking: (e) => { thinking += e.text; paint(); },
    writing: (e) => { what.textContent = WRITING[e.text] ?? 'Working'; },
    clear: () => { text = ''; paint(); },
    recheck: (e) => { text = ''; list.append(recheckView(e.figures)); paint(); },
    step: ({ step }) => {
      const old = $('#step-' + step.id, list), fresh = stepView(step);
      old ? old.replaceWith(fresh) : list.append(fresh);
      thinking = '';
      if (step.ok === null) what.textContent = step.tool === 'run_python' ? 'Running Python' : 'Running the query';
      paint();
    },
    tables: () => refresh(ws.id),
    done: (e) => { turn = e.turn; },
  };
  try {
    const r = await api(`/workspaces/${ws.id}/ask`, { method: 'POST', json: { question }, raw: true });
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const events = buffer.split('\n\n');
      buffer = events.pop();
      for (const block of events) if (block.startsWith('data: ')) { const e = JSON.parse(block.slice(6)); on[e.type]?.(e); }
    }
  } catch (e) {
    turn = { question, steps: [], answer: '', figures: [], unmatched: [], status: 'error', error: e.message || 'The connection was lost.' };
  }
  turn ??= { question, steps: [], answer: '', figures: [], unmatched: [], status: 'error', error: 'The connection was lost before the answer was finished.' };
  S.live = null;
  ws.chat.push(turn);
  const follow = el.isConnected && nearEnd();
  if (el.isConnected) {
    const done = turnView(turn);
    el.replaceWith(done);
    if (follow) done.querySelector('.answer, .problem')?.scrollIntoView({ block: 'nearest' });
  }
  drawTools();
  drawComposer();
}

/* ---------- datasets ---------- */
async function refresh(id) {
  const fresh = await api('/workspaces/' + id);
  if (S.ws?.id === id) { S.ws.tables = fresh.tables; S.ws.formulas = fresh.formulas; drawSidebar(); }
}
async function loadSpaces() { S.spaces = await api('/workspaces'); }
function show(ws, keep) {
  if (!keep) S.view = 'chat';
  S.ws = ws;
  S.open.clear();
  const url = ws ? '#' + ws.id + (S.view === 'board' ? '/dashboard' : '') : location.pathname;
  history.replaceState(null, '', url);
  drawSidebar(); drawMain(); closeNav();
}
const free = () => { if (S.live) { toast('Wait for the current answer, or stop it.'); return false; } return true; };
async function openSpace(id) { if (free()) show(await api('/workspaces/' + id)); }

async function addTo(label, work) {
  if (!free() || S.adding) return;
  S.adding = label;
  drawMain();
  try {
    const result = await work();
    S.adding = '';
    await loadSpaces();
    show(result.workspace);
    if (result.errors.length) toast(result.errors.join(' '));
    else toast(`Added ${result.added.join(', ')}`);
    return true;
  } finally { if (S.adding) { S.adding = ''; drawMain(); } }
}
const newSpace = (name) => api('/workspaces', { method: 'POST', json: { name } });
// A dataset is only kept if something was loaded into it.
async function inSpace(name, work) {
  const mine = S.ws ? null : await newSpace(name);
  const id = (S.ws ?? mine).id;
  try { return await work(id); } catch (e) { if (mine) await api('/workspaces/' + id, { method: 'DELETE' }).catch(() => {}); throw e; }
}
const upload = guard(async (files) => {
  files = [...files];
  if (!files.length) return;
  const label = files.length === 1 ? files[0].name : `${files.length} files`;
  await addTo(`Reading ${label}`, () => inSpace(files[0].name.replace(/\.[^.]+$/, ''), (id) => {
    const form = new FormData();
    files.forEach((f) => form.append('files', f));
    return api(`/workspaces/${id}/files`, { method: 'POST', body: form });
  }));
});

/* ---------- dialogs ---------- */
function openDialog(html, wide) {
  dialog.className = wide ? 'wide' : '';
  dialog.innerHTML = `<div class="dlg">${html}</div>`;
  if (!dialog.open) dialog.showModal();
}
const dlgHead = (title) => `<div class="dlg-head"><h2>${esc(title)}</h2><button class="icon-btn" data-act="close" aria-label="Close">${icon('x')}</button></div>`;

async function openSettings() {
  S.status = await api('/status');
  const s = S.status;
  const opt = (p, m, off) => `<label class="opt"><input type="radio" name="model" value="${p}|${esc(m.id)}" ${s.provider === p && s.model === m.id ? 'checked' : ''} ${off ? 'disabled' : ''}><b>${esc(m.label)}</b><span>${esc(m.note)}</span></label>`;
  openDialog(`${dlgHead('Model')}<p>The model decides which queries to run and writes the answer.</p>
    <form class="models"><h3>Claude, by Anthropic</h3>${s.claude_models.map((m) => opt('claude', m, !s.claude_ready)).join('')}
    <label for="key">${s.claude_ready ? 'Replace the API key' : 'Claude API key'}</label><input class="field" id="key" type="password" autocomplete="off" spellcheck="false" placeholder="sk-ant-…">
    <p class="hint">Kept in memory until you close the app. To keep it for good, put it in the .env file. With Claude, column details, results and your questions are sent to Anthropic.</p>
    <h3>On this computer, with Ollama</h3>${s.ollama_models.map((m) => opt('ollama', m)).join('') || '<p class="hint">No model that can use tools was found. Install Ollama, then run: <span class="mono">ollama pull qwen3:8b</span></p>'}
    ${s.ollama_models.length ? '<p class="hint">Free and private: nothing leaves this computer. Slower, and more likely to misread hard questions.</p>' : ''}
    <div class="dlg-foot"><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">Save</button></div></form>`);
  $('form', dialog).onsubmit = guard(async (e) => {
    e.preventDefault();
    const key = $('#key', dialog).value.trim(), picked = $('input[name=model]:checked', dialog)?.value;
    const json = {};
    if (key) json.key = key;
    if (key && (!picked || picked.startsWith('ollama')) && !s.claude_ready) { json.provider = 'claude'; json.model = s.claude_models[0].id; }
    else if (picked) { const i = picked.indexOf('|'); json.provider = picked.slice(0, i); json.model = picked.slice(i + 1); }
    S.status = await api('/settings', { method: 'POST', json });
    dialog.close();
    drawSidebar();
    if (!S.live) drawMain();
    if (modelName()) toast(`Using ${modelName()}`);
  });
}
function openConnect() {
  openDialog(`${dlgHead('Connect a database')}<p>Tables are copied to this computer, up to 1 million rows each. Your database is only read, never changed.</p>
    <form><label for="url">Database address</label><input class="field mono" id="url" type="password" autocomplete="off" spellcheck="false" required placeholder="postgresql://user:password@host:5432/database">
    <p class="hint">Works with postgresql:// and mysql://. The address is used once and not saved. For SQLite, add the file instead.</p>
    <div class="dlg-foot"><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">Connect</button></div></form>`);
  $('form', dialog).onsubmit = async (e) => {
    e.preventDefault();
    const url = $('#url', dialog).value.trim();
    let name = 'Database';
    try { name = new URL(url).pathname.slice(1) || name; } catch {}
    dialog.close();
    await guard(() => addTo('Copying tables from the database', () => inSpace(name, (id) => api(`/workspaces/${id}/connect`, { method: 'POST', json: { url } }))))();
  };
}
function openAdd() {
  openDialog(`${dlgHead('Add data')}<p>New tables join this dataset, so one question can use all of them.</p>${addButtons().replace('class="dropzone"', 'class="dropzone" style="margin-top:18px"')}<div class="alt"><button class="btn" data-act="connect">Connect Postgres or MySQL</button></div>`);
}
const openTable = guard(async (name) => {
  const t = await api(`/workspaces/${S.ws.id}/tables/${encodeURIComponent(name)}`);
  const fact = (p) => ('min' in p ? `${typeof p.min === 'number' ? num(+p.min.toFixed(2)) : p.min} to ${typeof p.max === 'number' ? num(+p.max.toFixed(2)) : p.max}`
    : p.role === 'category' && p.top?.length ? p.top.slice(0, 4).map(([v]) => v).join(', ') : `${num(p.distinct ?? 0)} different values`);
  openDialog(`${dlgHead(name)}<p>${plural(t.rows, 'row')} from ${esc(t.source)}${t.partial ? ' (only the first part was copied, so totals are incomplete)' : ''}</p>
    <div class="profile">${t.columns.map((c) => { const p = t.profile[c.name] ?? {}; return `<div class="prof"><b><span title="${esc(c.name)}">${esc(c.name)}</span><span>${TYPE(c.type)}</span></b><div class="muted" title="${esc(fact(p))}">${esc(fact(p))}</div>${p.nulls ? `<div class="miss">${num(p.nulls)} missing (${Math.max(1, Math.round((p.nulls / t.rows) * 100))}%)</div>` : ''}</div>`; }).join('')}</div>
    ${grid(t.preview.columns, t.preview.rows)}${t.preview.truncated ? '<p class="note">First 100 rows</p>' : ''}
    <div class="dlg-foot"><button class="btn" data-remove="${esc(name)}">Remove table</button>${t.derived ? '' : `<button class="btn" data-newer="${esc(name)}" title="Swap in a newer file. The dashboard updates by itself.">${icon('swap')}Update with a newer file</button>`}<span style="flex:1"></span><button class="btn" data-act="close">Close</button></div>`, true);
});
function openFormulas() {
  openDialog(`${dlgHead('Report formulas')}<p>Read from your Power BI and Tableau files. The analyst uses these definitions when a question mentions them.</p>
    ${S.ws.formulas.map((f) => `<div class="formula"><b>${esc(f.name)}</b><span class="muted">${esc(f.kind)}, ${esc(f.source)}</span><div class="code"><pre>${esc(f.formula)}</pre></div></div>`).join('')}`, true);
}
function confirmBox(title, text, action, run) {
  openDialog(`${dlgHead(title)}<p>${esc(text)}</p><div class="dlg-foot"><button class="btn" data-act="close">Cancel</button><button class="btn danger" data-yes>${esc(action)}</button></div>`);
  $('[data-yes]', dialog).onclick = guard(async () => { dialog.close(); await run(); });
}
function openMore(id) {
  const w = S.spaces.find((s) => s.id === id);
  openDialog(`${dlgHead('Dataset options')}<form><label for="name">Name</label><input class="field" id="name" value="${esc(w.name)}" maxlength="80" required>
    <div class="dlg-foot"><button type="button" class="btn" data-delete style="margin-right:auto">Delete dataset</button><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">Save</button></div></form>`);
  $('form', dialog).onsubmit = guard(async (e) => {
    e.preventDefault();
    const saved = await api('/workspaces/' + id, { method: 'PATCH', json: { name: $('#name', dialog).value } });
    w.name = saved.name;
    if (S.ws?.id === id) { S.ws.name = saved.name; $('.top h1', main).textContent = saved.name; }
    dialog.close(); drawSidebar();
  });
  $('[data-delete]', dialog).onclick = () => confirmBox('Delete this dataset?', `“${w.name}”, its tables and its chat will be deleted from this app. Your original files are not touched. This can't be undone.`, 'Delete', async () => {
    await api('/workspaces/' + id, { method: 'DELETE' });
    await loadSpaces();
    S.ws?.id === id ? show(null) : drawSidebar();
  });
}

/* ---------- events ---------- */
const exporter = { api, toast, openDialog, dlgHead, dialog, guard, status: (s) => (s ? (S.status = s) : S.status) };
const actions = {
  new: () => free() && show(null),
  nav: () => { $('#app').classList.add('open'); $('#scrim').hidden = false; },
  chat: () => setView('chat'), board: () => setView('board'), formulas: openFormulas,
  export: () => (S.view === 'chat' || S.cards) && openExport(exporter, { ws: S.ws, cards: S.view === 'board' ? S.cards : null }),
  add: openAdd, connect: openConnect, settings: openSettings,
  close: () => dialog.close(),
  browse: () => { if (dialog.open) dialog.close(); fileInput.click(); },
  sample: () => addTo('Creating the sample store', async () => ({ workspace: await api('/workspaces/sample', { method: 'POST' }), added: ['orders', 'customers', 'products'], errors: [] })),
  stop: () => S.live && api(`/workspaces/${S.live.ws}/stop`, { method: 'POST' }),
  clear: () => free() && confirmBox('Clear this chat?', 'All questions and answers for this dataset will be removed. Your tables stay.', 'Clear chat', async () => show(await api(`/workspaces/${S.ws.id}/chat`, { method: 'DELETE' }))),
  theme: () => {
    const t = isDark() ? 'light' : 'dark';
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem('theme', t); } catch {}
    drawSidebar();
  },
};
document.addEventListener('click', guard(async (e) => {
  const b = e.target.closest('button');
  if (!b) { if (e.target.id === 'scrim') closeNav(); if (e.target === dialog) dialog.close(); return; }
  const d = b.dataset;
  if (d.act) return await actions[d.act]?.();
  if (d.ws) return d.ws === S.ws?.id ? closeNav() : await openSpace(d.ws);
  if (d.more) return openMore(d.more);
  if (d.pin) return await togglePin(b);
  if (d.card) return openCard(d.card);
  if (d.newer) { newer.dataset.table = d.newer; return newer.click(); }
  if (d.table) return await openTable(d.table);
  if (d.ask) return await ask(d.ask);
  if (d.twist) { S.open.has(d.twist) ? S.open.delete(d.twist) : S.open.add(d.twist); drawSidebar(); $(`[data-twist="${CSS.escape(d.twist)}"]`)?.focus(); return; }
  if (d.remove) return free() && confirmBox(`Remove ${d.remove}?`, 'The table will be removed from this dataset. Your original file is not touched.', 'Remove', async () => {
    const ws = await api(`/workspaces/${S.ws.id}/tables/${encodeURIComponent(d.remove)}`, { method: 'DELETE' });
    await loadSpaces(); show(ws);
  });
}));
main.addEventListener('submit', (e) => {
  e.preventDefault();
  const box = $('textarea', e.target), q = box.value;
  if (S.live || !q.trim()) return;
  if (modelName() || !S.status) { box.value = ''; box.style.height = ''; }
  guard(ask)(q);
});
main.addEventListener('input', (e) => {
  if (e.target.tagName !== 'TEXTAREA') return;
  e.target.style.height = 'auto';
  e.target.style.height = e.target.scrollHeight + 'px';
  drawComposer();
});
main.addEventListener('keydown', (e) => {
  if (e.target.tagName === 'TEXTAREA' && e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!S.live) e.target.form.requestSubmit(); }
});
fileInput.onchange = () => { upload(fileInput.files); fileInput.value = ''; };
const newer = $('#newer');
newer.onchange = guard(async () => {
  const form = new FormData(), name = newer.dataset.table, view = S.view;
  form.append('file', newer.files[0]);
  newer.value = '';
  if (!free()) return;
  dialog.close();
  toast(`Updating ${name}`);
  const ws = await api(`/workspaces/${S.ws.id}/tables/${encodeURIComponent(name)}`, { method: 'PUT', body: form });
  S.view = view;
  await loadSpaces(); show(ws, true);
  toast(`${name} updated: ${plural(ws.tables[name].rows, 'row')}`);
});
let depth = 0;
const hasFiles = (e) => e.dataTransfer?.types.includes('Files');
addEventListener('dragenter', (e) => { if (hasFiles(e)) { depth++; $('#drop').hidden = false; } });
addEventListener('dragleave', (e) => { if (hasFiles(e) && --depth <= 0) { depth = 0; $('#drop').hidden = true; } });
addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
addEventListener('drop', (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; $('#drop').hidden = true; if (dialog.open) dialog.close(); upload(e.dataTransfer.files); });

/* ---------- start ---------- */
let statusReady = Promise.resolve();
guard(async () => {
  drawSidebar();
  // Finding local models can take a few seconds, so the page does not wait for it.
  statusReady = api('/status').then((s) => {
    S.status = s;
    drawSidebar();
    // On a busy computer Ollama can miss the first check, so look once more before giving up.
    if (!s.provider) return new Promise((r) => setTimeout(r, 4000)).then(() => api('/status')).then((again) => {
      S.status = again;
      drawSidebar();
      if (!again.provider && !S.live && !S.adding) drawMain();
    });
  }).catch((e) => toast(e.message));
  await loadSpaces();
  const [id, view] = location.hash.slice(1).split('/');
  const want = S.spaces.find((w) => w.id === id) ?? S.spaces[0];
  if (view === 'dashboard' && want?.id === id) S.view = 'board';
  show(want ? await api('/workspaces/' + want.id) : null, true);
})();
