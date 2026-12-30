import { esc, grid, icon, num, plural } from './util.js';

const $ = (s, root = document) => root.querySelector(s);

/* ---------- a picture for each type of join ---------- */
// Which parts of the two circles are kept: left only, both, right only.
const KEEPS = { inner: [0, 1, 0], left: [1, 1, 0], right: [0, 1, 1], full: [1, 1, 1], semi: [0, 1, 0], anti: [1, 0, 0] };
let ids = 0;
export function venn(how) {
  const open = '<svg class="venn" viewBox="0 0 72 44" aria-hidden="true">';
  if (how === 'cross') {
    const ys = [8, 22, 36];
    return `${open}${ys.flatMap((a) => ys.map((b) => `<path class="ln" d="M20 ${a}L52 ${b}"/>`)).join('')}${ys.map((y) => `<circle class="on" cx="18" cy="${y}" r="4"/><circle class="on" cx="54" cy="${y}" r="4"/>`).join('')}</svg>`;
  }
  if (how === 'union') return `${open}<rect class="on" x="16" y="4" width="40" height="16" rx="4"/><rect class="on" x="16" y="24" width="40" height="16" rx="4"/></svg>`;
  if (how === 'asof') return `${open}<path class="ln" d="M8 12h56M8 32h56M26 32V12M50 32V12"/>${[14, 26, 50].map((x) => `<circle class="on" cx="${x}" cy="12" r="4"/>`).join('')}${[30, 54].map((x) => `<circle class="on" cx="${x}" cy="32" r="4"/>`).join('')}</svg>`;
  if (how === 'self') return `${open}<circle class="on" cx="36" cy="26" r="14"/><path class="ln" d="M28 13a11 9 0 1 1 16 0m0 0l1-6m-1 6l-6-1"/></svg>`;
  const [l, both, r] = KEEPS[how], id = `v${ids++}`, on = (x) => (x ? 'on' : 'off');
  return `${open}<defs><clipPath id="${id}"><circle cx="27" cy="22" r="17"/></clipPath></defs>
    <circle class="${on(l)}" cx="27" cy="22" r="17"/><circle class="${on(r)}" cx="45" cy="22" r="17"/><circle class="${on(both)} mid" cx="45" cy="22" r="17" clip-path="url(#${id})"/>
    <circle class="ring" cx="27" cy="22" r="17"/><circle class="ring" cx="45" cy="22" r="17"/></svg>`;
}
const NAME = { inner: 'inner join', left: 'left join', right: 'right join', full: 'full join', semi: 'semi join', anti: 'anti join', cross: 'cross join', asof: 'as-of join', union: 'union', self: 'self join' };

const cards = (j) => `<div class="joins">${j.options.map((o) => `<button type="button" class="join" data-how="${o.how}" aria-expanded="false" ${o.how === j.how ? 'aria-current="true"' : ''}>${venn(o.how)}<b>${esc(o.name)}</b><strong>${plural(o.rows, 'row')}</strong><span>${esc(o.keeps)}</span><i class="open-hint">${icon('chevron')}See the rows</i></button>`).join('')}</div>`;
const notes = (list) => (list.length ? `<ul class="join-notes">${list.map((n) => `<li class="${n.startsWith('Careful') ? 'warn' : ''}">${icon(n.startsWith('Careful') ? 'alert' : 'check')}<span>${esc(n)}</span></li>`).join('')}</ul>` : '');

/** What the chat is asked when a type is picked. It runs at once, without a model. */
export function joinRequest(j, how, saveAs = '') {
  const pairs = ['cross', 'union'].includes(how) ? [] : j.pairs;
  const question = `${NAME[how][0].toUpperCase()}${NAME[how].slice(1)} ${j.left}${how === 'self' ? ' with itself' : ` with ${j.right}`}${pairs.length ? ` on ${j.on}` : ''}${saveAs ? `, and save it as ${saveAs}` : ''}`;
  return { question, tool: 'join_tables', args: { purpose: question, left: j.left, right: how === 'self' ? '' : j.right, how, on: pairs, ignore_case: !!j.loose, save_as: saveAs } };
}

/* ---------- looking inside a join ---------- */
const STATE = (j) => ({ both: 'Matched', left: `Only in ${j.left}`, right: `Only in ${j.right}` });
/** Where the rows meet, with search. `look` asks the server; `run`, if given, joins the tables for real. */
function explorer(j, how, look, run, close) {
  const el = document.createElement('section'), names = STATE(j);
  const ask = { left: j.left, right: j.right, how, on: ['cross', 'union'].includes(how) ? [] : j.pairs, ignore_case: !!j.loose };
  let search = '', show = '', limit = 50, asked = 0, timer;
  el.className = 'peek';
  el.setAttribute('aria-label', `Inside the ${NAME[how]}`);
  el.innerHTML = `<header><div><b>Inside the ${NAME[how]}</b><small>${['cross', 'union', 'asof', 'self'].includes(how) ? 'The rows it gives' : `Where rows meet on ${esc(j.on)}. Open one to see its rows.`}</small></div>
    ${run ? `<button type="button" class="btn small primary" data-run>Run this join</button>` : ''}<button type="button" class="icon-btn" data-close aria-label="Close" title="Close">${icon('x')}</button></header>
    <label class="peek-find">${icon('search')}<input type="search" placeholder="Search any value, like a name or an ID" aria-label="Search inside the ${NAME[how]}" autocomplete="off" spellcheck="false" maxlength="100"></label>
    <div class="peek-kinds" role="group" aria-label="Which matches to show"></div><p class="peek-count" role="status"></p><div class="peek-list"></div>`;
  const list = $('.peek-list', el), kinds = $('.peek-kinds', el), count = $('.peek-count', el);
  const load = async () => {
    const mine = ++asked;
    list.setAttribute('aria-busy', 'true');
    let r, problem;
    try { r = await look({ ...ask, search, show, limit }); } catch (e) { problem = e.message; }
    if (mine !== asked) return;
    list.removeAttribute('aria-busy');
    if (problem) { list.innerHTML = `<p class="join-problem">${icon('alert')}<span>${esc(problem)}</span></p>`; count.textContent = ''; return; }
    const shown = (r.groups ?? r.rows).length, what = r.groups ? 'value' : 'row', states = Object.entries(r.states ?? {});
    kinds.innerHTML = states.length > 1 ? [['', { values: states.reduce((n, [, s]) => n + s.values, 0) }], ...states].map(([s, n]) => `<button type="button" data-show="${s}" aria-pressed="${s === show}">${esc(names[s] ?? 'All')}<i>${num(n.values)}</i></button>`).join('') : '';
    const rows = r.groups && (show ? r.states[show].rows : states.reduce((n, [, s]) => n + s.rows, 0));
    count.textContent = !shown ? '' : `${r.more ? 'More than ' : ''}${plural(r.total, what)}${r.groups ? `, giving ${plural(rows, 'joined row')}` : ''}${search ? ` for “${search}”` : ''}${shown < r.total ? `. Showing the first ${num(shown)}.` : ''}`;
    list.innerHTML = !shown ? `<p class="peek-none">${search ? `Nothing in this join contains “${esc(search)}”.` : 'This join gives no rows.'}</p>` : r.groups
      ? r.groups.map((g) => `<details data-state="${g.state}" data-key="${esc(JSON.stringify(g.key))}"><summary>${icon('chevron')}<b>${g.key.map((k) => (k === null ? '<em>empty</em>' : esc(k))).join(' · ')}</b><span class="about">${esc(g.about)}</span>
          <span class="meet ${g.state}" title="${esc(names[g.state])}"><i>${num(g.left)}<small>${esc(j.left)}</small></i><u></u><i>${num(g.right)}<small>${esc(j.right)}</small></i></span></summary><div class="peek-rows"></div></details>`).join('')
      : grid(r.columns, r.rows);
    if (shown < r.total && limit < 500) list.insertAdjacentHTML('beforeend', '<button type="button" class="btn small" data-more>Show more</button>');
    else if (shown < r.total) list.insertAdjacentHTML('beforeend', '<p class="peek-none">Search to find the others.</p>');
  };
  // One value was opened: the rows of both tables that meet there.
  list.addEventListener('toggle', async (e) => {
    const d = e.target, box = $('.peek-rows', d);
    if (!d.open || box.childElementCount) return;
    box.innerHTML = '<span class="spin"></span>';
    try {
      const { sides } = await look({ ...ask, key: JSON.parse(d.dataset.key), state: d.dataset.state });
      const missing = { left: j.right, right: j.left }[d.dataset.state];
      box.innerHTML = sides.map((s) => `<div><h4>${esc(s.table)}<small>${s.more ? `first ${s.rows.length} rows` : plural(s.rows.length, 'row')}</small></h4>${grid(s.columns, s.rows)}</div>`).join('') + (missing ? `<p class="peek-none">No row of ${esc(missing)} matches it.</p>` : '');
    } catch (x) { box.innerHTML = `<p class="join-problem">${icon('alert')}<span>${esc(x.message)}</span></p>`; }
  }, true);
  $('input', el).addEventListener('input', (e) => { search = e.target.value.trim(); limit = 50; clearTimeout(timer); timer = setTimeout(load, 250); });
  // Inside a form, Enter would start the join instead of searching.
  $('input', el).addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer); load(); } });
  el.addEventListener('change', (e) => e.stopPropagation());
  el.addEventListener('click', (e) => {
    e.stopPropagation();
    const b = e.target.closest('button');
    if (!b) return;
    if ('close' in b.dataset) return close();
    if ('run' in b.dataset) return run(joinRequest(j, how));
    if ('more' in b.dataset) limit = Math.min(500, limit + 150); else if ('show' in b.dataset) { show = b.dataset.show; limit = 50; } else return;
    load();
  });
  load();
  return el;
}
/** Opens or closes what is inside a type of join, right below its card. */
function toggle(root, card, j, look, run) {
  const was = card.getAttribute('aria-expanded') === 'true';
  root.querySelector('.peek')?.remove();
  root.querySelectorAll('[data-how]').forEach((b) => b.setAttribute('aria-expanded', 'false'));
  if (was) return;
  card.setAttribute('aria-expanded', 'true');
  const el = explorer(j, card.dataset.how, look, run, () => { toggle(root, card, j, look, run); card.focus(); });
  card.after(el);
  el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

/** The result of a join, or the comparison of every type, inside an answer. */
export function joinCard(view, run, look) {
  const j = view.join, el = document.createElement('section');
  el.className = 'join-card';
  el.innerHTML = `<header><span class="pill">${esc(j.left)}</span>${j.how === 'self' ? '' : `<i>${icon('link')}</i><span class="pill">${esc(j.right)}</span>`}<small>${j.on ? `matched on ${esc(j.on)}` : 'no matching column needed'}</small></header>
    <p>${j.how === 'compare' ? 'Open a type to see where the rows meet, search it, or run it.' : 'Open a type to see where the rows meet, search it, or switch to it.'}</p>${cards(j)}`;
  el.addEventListener('click', (e) => { const b = e.target.closest('[data-how]'); if (b) toggle(el, b, j, look, run); });
  return el;
}

/* ---------- the picker ---------- */
export async function openJoins(app, ws, run, look) {
  const { api, dialog, openDialog, dlgHead } = app, names = Object.keys(ws.tables), path = `/workspaces/${ws.id}/joins`;
  const { links } = await api(path, { method: 'POST', json: {} });
  let left = links[0]?.table ?? names[0], right = links[0]?.to ?? names[1] ?? names[0], pair = '', loose = false, found = null, how = '', asked = 0;
  const pick = (id, label, value) => `<label for="${id}">${label}<select class="field" id="${id}">${names.map((n) => `<option ${n === value ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label>`;
  openDialog(`${dlgHead('Join tables')}<p>Choose two tables to see what each type of join would give, counted on your data. Or type it in the chat, like “left join orders with customers”.</p>
    <form><div class="join-pick">${pick('jl', 'First table', left)}<button type="button" class="icon-btn" data-swap aria-label="Swap the tables" title="Swap the tables">${icon('swap')}</button>${pick('jr', 'Second table', right)}</div>
    <div class="join-on"></div><div class="join-out" aria-live="polite"></div>
    <div class="dlg-foot"><label class="save-as" for="js">Save as a table (optional)<input class="field" id="js" maxlength="56" placeholder="orders_with_customers" autocomplete="off" spellcheck="false"></label><button class="btn primary" disabled>Join</button></div></form>`, true);
  const out = $('.join-out', dialog), on = $('.join-on', dialog), go = $('.btn.primary', dialog);
  const columns = (t, value) => ws.tables[t].columns.map((c) => `<option ${c.name === value ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
  const choose = (h) => {
    how = h;
    out.querySelectorAll('.join').forEach((b) => b.setAttribute('aria-pressed', b.dataset.how === h));
    go.disabled = !h;
    go.textContent = h ? `Run the ${NAME[h]}` : 'Join';
  };
  const check = async () => {
    const mine = ++asked;
    out.setAttribute('aria-busy', 'true');
    let next, problem = '';
    try { next = await api(path, { method: 'POST', json: { left, right: right === left ? '' : right, on: pair ? [pair] : [], ignore_case: loose } }); } catch (e) { problem = e.message; }
    if (mine !== asked || !dialog.open) return;
    out.removeAttribute('aria-busy');
    found = next && { ...next, loose };
    const [a = '', b = ''] = (found?.pairs[0] ?? pair).split(' = ');
    on.innerHTML = `<span>Rows match when</span><select class="field" id="ja" aria-label="Column of ${esc(left)}"><option value="">choose a column</option>${columns(left, a)}</select><span>equals</span><select class="field" id="jb" aria-label="Column of ${esc(right)}"><option value="">choose a column</option>${columns(right, b)}</select>
      <label class="tick"><input type="checkbox" id="jc" ${loose ? 'checked' : ''}><span>Ignore capitals and spaces</span></label>`;
    out.innerHTML = problem ? `<p class="join-problem">${icon('alert')}<span>${esc(problem)}</span></p>` : cards({ ...found, how: '' }) + notes(found.notes);
    choose(found?.options.some((o) => o.how === how) ? how : found?.options.find((o) => o.how === 'left')?.how ?? found?.options[0]?.how ?? '');
  };
  dialog.onchange = (e) => {
    const { id, value } = e.target;
    if (id === 'jl' || id === 'jr') { if (id === 'jl') left = value; else right = value; pair = ''; } else if (id === 'ja' || id === 'jb') {
      const a = $('#ja', dialog).value, b = $('#jb', dialog).value;
      if (!a || !b) return;
      pair = `${a} = ${b}`;
    } else if (id === 'jc') loose = e.target.checked; else return;
    check();
  };
  $('[data-swap]', dialog).onclick = () => { [left, right] = [right, left]; pair = pair.split(' = ').reverse().join(' = '); $('#jl', dialog).value = left; $('#jr', dialog).value = right; check(); };
  out.onclick = (e) => { const b = e.target.closest('[data-how]'); if (b) { choose(b.dataset.how); toggle(out, b, found, look); } };
  dialog.addEventListener('close', () => { dialog.onchange = null; }, { once: true });
  $('form', dialog).onsubmit = (e) => {
    e.preventDefault();
    if (!found || !how) return;
    const request = joinRequest(found, how, $('#js', dialog).value.trim());
    dialog.close();
    run(request);
  };
  await check();
}

/* ---------- a complete analysis ---------- */
const LEVEL = { bad: ['alert', 'Fix this'], warn: ['alert', 'Check this'], info: ['check', 'Good to know'] };
/** The tables as boxes with lines between the columns that link them. */
function map(a) {
  const W = 200, H = 62, GX = 70, GY = 22, on = new Set(a.links.flatMap((k) => [k.table, k.to]));
  if (!a.links.length) return '';
  // Tables that point at others stand left, the ones pointed at stand to the right of them.
  const level = new Map([...on].map((n) => [n, 0]));
  for (let i = 0; i < on.size; i++) a.links.forEach((k) => { if (k.table !== k.to && level.get(k.to) <= level.get(k.table) && level.get(k.table) < on.size - 1) level.set(k.to, level.get(k.table) + 1); });
  const steps = [...new Set(level.values())].sort((x, y) => x - y), cols = steps.map((s) => a.tables.filter((t) => level.get(t.name) === s));
  const tall = Math.max(...cols.map((c) => c.length)), h = tall * H + (tall - 1) * GY, at = new Map();
  cols.forEach((c, i) => c.forEach((t, j) => at.set(t.name, [i * (W + GX), (h - c.length * H - (c.length - 1) * GY) / 2 + j * (H + GY)])));
  const w = cols.length * W + (cols.length - 1) * GX, short = (s, n) => esc(s.length > n ? s.slice(0, n - 1) + '…' : s);
  const lines = a.links.filter((k) => at.has(k.table) && at.has(k.to)).map((k) => {
    const i = a.links.indexOf(k);
    const [x1, y1] = at.get(k.table), [x2, y2] = at.get(k.to), a1 = [x1 + W, y1 + H / 2], b1 = [x2, y2 + H / 2], mid = (a1[0] + b1[0]) / 2;
    return `<g class="tie" data-wire="${i}"><path class="near" d="M${a1}C${mid} ${a1[1]} ${mid} ${b1[1]} ${b1}"/><path class="wire ${k.lost ? 'lost' : ''}" d="M${a1}C${mid} ${a1[1]} ${mid} ${b1[1]} ${b1}"><title>${esc(`${k.table}.${k.column} = ${k.to}.${k.to_column}: ${num(k.matched)} of ${num(k.rows)} rows match`)}</title></path><circle class="end" cx="${b1[0]}" cy="${b1[1]}" r="4"/></g>`;
  }).join('');
  return `<div class="map"><svg viewBox="-4 -4 ${w + 8} ${h + 8}" style="max-width:${w + 8}px;min-width:${Math.min(w + 8, 520)}px" role="img" aria-label="How the tables connect: ${esc(a.links.map((k) => `${k.table} to ${k.to}`).join(', '))}">${lines}${a.tables.filter((t) => at.has(t.name)).map((t) => {
    const [x, y] = at.get(t.name);
    return `<g data-table-name="${esc(t.name)}"><rect x="${x}" y="${y}" width="${W}" height="${H}" rx="12"/><text class="big" x="${x + 16}" y="${y + 26}">${short(t.name, 20)}</text><text x="${x + 16}" y="${y + 45}">${plural(t.rows, 'row')}, ${plural(t.columns, 'column')}</text></g>`;
  }).join('')}</svg></div>`;
}
/** Every link between the tables as a list to search and open. */
function linkList(a, look, run) {
  const el = document.createElement('div'), many = a.links.length > 1;
  el.className = 'jlinks';
  el.innerHTML = `${many ? `<label class="peek-find">${icon('search')}<input type="search" placeholder="Find a join by table or column" aria-label="Find a join by table or column" autocomplete="off" spellcheck="false"></label>` : ''}
    ${a.links.map((k, i) => `<div class="jlink" data-find="${esc(`${k.table} ${k.column} ${k.to} ${k.to_column}`.toLowerCase())}"><button type="button" data-link="${i}" aria-expanded="false">${icon('chevron')}<b>${esc(k.table)}</b><i>${icon('link')}</i><b>${esc(k.to)}</b><span>on ${esc(k.column === k.to_column ? k.column : `${k.column} = ${k.to_column}`)}</span><small>${num(k.matched)} of ${num(k.rows)} rows match</small></button></div>`).join('')}<p class="peek-none" hidden>No join has that table or column.</p>`;
  const open = (i) => {
    const b = $(`[data-link="${i}"]`, el), box = b.parentElement, k = a.links[i], old = $('.peek', box);
    b.setAttribute('aria-expanded', !old);
    if (old) return old.remove();
    const pair = `${k.column} = ${k.to_column}`, j = { left: k.table, right: k.to, on: k.column === k.to_column ? k.column : pair, pairs: [pair], options: [] };
    box.append(explorer(j, 'full', look, run, () => { open(i); b.focus(); }));
    box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  };
  el.addEventListener('click', (e) => { const b = e.target.closest('[data-link]'); if (b) open(+b.dataset.link); });
  if (many) $('input', el).addEventListener('input', (e) => {
    if (e.target.closest('.peek')) return;
    const words = e.target.value.toLowerCase().split(/\s+/).filter(Boolean), rows = [...el.querySelectorAll('.jlink')];
    rows.forEach((r) => { r.hidden = !words.every((w) => r.dataset.find.includes(w)); });
    $(':scope > .peek-none', el).hidden = rows.some((r) => !r.hidden);
  });
  return { el, open };
}
export function analysisView(a, look, run) {
  const el = document.createElement('section'), f = (v) => v.toLocaleString('en-US', { maximumFractionDigits: Math.abs(v) >= 1000 ? 0 : 2 });
  el.className = 'analysis';
  const where = (i) => `${i.table}${i.column ? '.' + i.column : ''}`;
  const issue = (i) => `<li class="${i.level}">${icon(LEVEL[i.level][0])}<div><b>${esc(where(i))}</b><span>${esc(i.text)}</span></div><small>${LEVEL[i.level][1]}</small></li>`;
  const more = a.issues.length - 6;
  el.innerHTML = `${a.kpis.length ? `<div class="an-kpis">${a.kpis.map((k) => `<div><span>${esc(k.label)}</span><b>${esc(k.value)}</b></div>`).join('')}</div>${a.period ? `<p class="an-note">Headline numbers cover the ${esc(a.period)}.</p>` : ''}` : ''}
    ${a.links.length ? `<h3>How the tables connect</h3>${map(a)}<div data-links></div>` : ''}
    <h3>Tables</h3><div class="grid"><table><thead><tr><th>Table</th><th class="num">Rows</th><th class="num">Columns</th><th>Key</th><th class="num">Missing</th><th>Dates</th></tr></thead><tbody>${a.tables.map((t) => `<tr><td><b>${esc(t.name)}</b></td><td class="num">${num(t.rows)}</td><td class="num">${t.columns}</td><td>${esc(t.key || 'none')}</td><td class="num">${t.missing}%</td><td>${t.from ? `${t.from} to ${t.to}` : ''}</td></tr>`).join('')}</tbody></table></div>
    <h3>Data checks</h3>${a.issues.length ? `<ul class="an-issues">${a.issues.slice(0, 6).map(issue).join('')}</ul>${more > 0 ? `<details><summary>Show ${plural(more, 'more note')}</summary><ul class="an-issues">${a.issues.slice(6).map(issue).join('')}</ul></details>` : ''}` : '<p class="an-note">Nothing wrong was found.</p>'}
    ${a.numbers.length ? `<details><summary>Every number column</summary><div class="grid"><table><thead><tr><th>Column</th><th class="num">Lowest</th><th class="num">Median</th><th class="num">Average</th><th class="num">Highest</th><th class="num">Far outside</th></tr></thead><tbody>${a.numbers.map((n) => `<tr><td>${esc(where(n))}</td>${[n.min, n.median, n.mean, n.max].map((v) => `<td class="num">${f(v)}</td>`).join('')}<td class="num">${num(n.far)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}`;
  if (a.links.length) {
    const { el: list, open } = linkList(a, look, run);
    $('[data-links]', el).replaceWith(list);
    $('.map', el).addEventListener('click', (e) => { const w = e.target.closest('[data-wire]'); if (w) open(+w.dataset.wire); });
  }
  return el;
}
