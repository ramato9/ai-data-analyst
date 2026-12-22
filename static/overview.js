import { esc, icon, num, plural } from './util.js';
import { chartCard, full, short, moment, showTip, hideTip } from './charts.js';

/* The overview builds itself from the data: no model is involved. The server picks the queries, this file draws them. */
const still = matchMedia('(prefers-reduced-motion:reduce)');
const say = (v, unit) => (v === null || v === undefined ? 'none' : Math.abs(v) >= 1e4 ? short(v, unit) : unit === '%' ? `${v.toFixed(1)}%` : full(Number.isInteger(v) ? v : +v.toFixed(2), unit));
const day = (iso) => new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

/* ---------- headline numbers ---------- */
function spark(values) {
  const known = values.filter((v) => v !== null);
  if (known.length < 3) return '';
  const lo = Math.min(...known), hi = Math.max(...known), W = 120, H = 34;
  const pts = values.map((v, i) => [i * (W / (values.length - 1)), v === null ? null : 3 + (1 - (v - lo) / (hi - lo || 1)) * (H - 6)]).filter((p) => p[1] !== null);
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join('');
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><path class="ar" d="${line}L${W} ${H}L0 ${H}z"/><path class="ln" pathLength="1" d="${line}"/></svg>`;
}
function change(k) {
  if (k.before === null || k.before === undefined || k.value === null || !k.before) return '';
  const p = (k.value - k.before) / Math.abs(k.before) * 100;
  const flat = Math.abs(p) < 0.05;
  return `<span class="delta ${flat ? '' : p > 0 ? 'up' : 'down'}" title="Period before: ${esc(say(k.before, k.unit))}">${flat ? '' : icon(p > 0 ? 'rise' : 'fall')}${flat ? 'No change' : `${Math.abs(p) >= 1000 ? 'over 1,000' : Math.abs(p).toFixed(1)}%`}</span>`;
}
const kpi = (k, on) => `<button class="kpi" data-measure="${esc(k.id)}" aria-pressed="${on}" title="Show ${esc(k.label.toLowerCase())} in the charts below">
  <span class="kpi-name">${esc(k.label)}</span><span class="kpi-row"><b data-count="${k.value ?? ''}" data-unit="${esc(k.unit)}">${esc(say(k.value, k.unit))}</b>${change(k)}</span>${spark(k.line)}</button>`;

function countUp(root) {
  if (still.matches || document.hidden) return;
  root.querySelectorAll('[data-count]').forEach((el) => {
    const end = +el.dataset.count, unit = el.dataset.unit, done = el.textContent, from = performance.now();
    if (!el.dataset.count || !end) return;
    const tick = (now) => {
      const t = Math.min(1, (now - from) / 750), v = end * (1 - (1 - t) ** 4);
      el.textContent = t < 1 ? say(Number.isInteger(end) ? Math.round(v) : v, unit) : done;
      if (t < 1 && el.isConnected) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}

/* ---------- findings ---------- */
function finding(n, o) {
  const what = o.name.toLowerCase(), u = o.unit;
  const at = (d) => (n.grain === 'week' ? `the week of ${moment(d, 'day')}` : moment(d, n.grain));
  const [glyph, text, question] = {
    move: () => [n.diff > 0 ? 'rise' : 'fall', `<b>${esc(n.name)}</b> changed the most by ${esc(n.by.toLowerCase())}: ${n.diff > 0 ? 'up' : 'down'} <b>${esc(say(Math.abs(n.diff), u))}</b> (${Math.abs(n.percent).toFixed(0)}%) on the period before.`,
      `Why did ${what} for ${n.name} go ${n.diff > 0 ? 'up' : 'down'} compared with the period before?`],
    peak: () => ['peak', `<b>${esc(at(n.at))}</b> was the highest ${esc(n.grain)}, at <b>${esc(say(n.value, u))}</b>. The lowest was ${esc(at(n.low_at))}, at ${esc(say(n.low, u))}.`,
      `Why was ${what} highest in ${at(n.at)}?`],
    share: () => ['share_of', `<b>${esc(n.name)}</b> leads by ${esc(n.by.toLowerCase())} with <b>${n.share.toFixed(0)}%</b> of the total, ${esc(say(n.value, u))}.`,
      `What makes ${n.name} the leading ${n.by.toLowerCase()} for ${what}?`],
  }[n.kind]();
  return `<div class="finding ${n.kind}"><span class="finding-mark">${icon(glyph)}</span><p>${text}</p><button class="link" data-ask="${esc(question)}">Ask why${icon('chevron')}</button></div>`;
}

/* ---------- parts of a whole ---------- */
function donut(card, o, pin) {
  const el = document.createElement('figure');
  el.className = 'chart donut-card';
  const { rows, title } = card.chart, picked = o.filter?.dim === card.dim ? o.filter.value : null;
  const list = [...rows], rest = card.total - rows.reduce((a, r) => a + r[1], 0);
  if (card.groups > rows.length) list.push(['Everything else', rest]);
  // Colour follows the name, so a filter never repaints the others.
  const names = rows.map((r) => String(r[0])).sort(), tint = (n, i) => (i >= rows.length ? 'var(--ink-3)' : `var(--s${names.indexOf(String(n)) % 8 + 1})`);
  const R = 70, C = 2 * Math.PI * R, gap = list.length > 1 ? 3 : 0;
  let at = 0;
  const arcs = list.map(([n, v], i) => {
    const len = v / card.total * C, s = `<circle class="arc" data-n="${i}" r="${R}" cx="90" cy="90" fill="none" stroke="${tint(n, i)}" stroke-width="22" stroke-dasharray="${Math.max(0.5, len - gap)} ${C}" stroke-dashoffset="${-at}" style="--i:${i}"/>`;
    at += len;
    return s;
  }).join('');
  el.innerHTML = `<div class="chart-head"><h3>${esc(title)}</h3><div class="chart-tools">${pin}</div></div>
    <div class="donut"><div class="ring"><svg viewBox="0 0 180 180" role="img" aria-label="${esc(title)}. The list beside it has the values."><g transform="rotate(-90 90 90)">${arcs}</g></svg><div class="ring-mid"><b>${esc(say(card.total, o.unit))}</b><span>${esc(o.name)}</span></div></div>
    <div class="parts">${list.map(([n, v], i) => {
      const inside = `<i style="background:${tint(n, i)}"></i><span class="grow">${esc(n)}</span><b>${esc(say(v, o.unit))}</b><em>${(v / card.total * 100).toFixed(0)}%</em>`;
      return i < rows.length ? `<button data-n="${i}" data-pick="${esc(n)}" data-dim="${esc(card.dim)}" aria-pressed="${picked === String(n)}" title="Show only ${esc(n)}">${inside}</button>` : `<div data-n="${i}">${inside}</div>`;
    }).join('')}</div></div>`;
  const focus = (n) => { el.classList.toggle('focusing', n !== undefined); el.querySelectorAll('[data-n]').forEach((x) => x.classList.toggle('on', x.dataset.n === n)); };
  el.addEventListener('pointerover', (e) => focus(e.target.closest('[data-n]')?.dataset.n));
  el.addEventListener('pointerleave', () => focus());
  if (picked) el.querySelectorAll(`.arc`).forEach((a) => a.classList.toggle('faded', String(list[a.dataset.n][0]) !== picked));
  el.addEventListener('click', (e) => { const a = e.target.closest('.arc'); if (a) el.querySelector(`button[data-n="${a.dataset.n}"]`)?.click(); });
  return el;
}

/* ---------- every day of the last year ---------- */
function heatmap(h) {
  const el = document.createElement('figure');
  el.className = 'chart wide heat';
  const map = new Map(h.rows), DAY = 864e5, end = Date.parse(h.last), first = Date.parse(h.rows[0][0]);
  const row = (t) => (new Date(t).getUTCDay() + 6) % 7, start = Math.max(first, end - 370 * DAY), from = start - row(start) * DAY;
  const weeks = Math.floor((end - from) / DAY / 7) + 1, size = 14, step = 17, left = 34;
  const values = h.rows.map((r) => r[1]).filter((v) => v !== null).sort((a, b) => a - b), cut = [.2, .4, .6, .8].map((q) => values[Math.floor(q * (values.length - 1))]);
  const level = (v) => (v === undefined || v === null || v === 0 ? 0 : 1 + cut.filter((c) => v > c).length);
  let cells = '', months = '', last = -9;
  for (let t = from; t <= end; t += DAY) {
    const w = Math.floor((t - from) / DAY / 7), d = new Date(t), iso = d.toISOString().slice(0, 10);
    if (d.getUTCDate() === 1 && w - last > 2) { months += `<text x="${left + w * step}" y="10">${d.toLocaleDateString('en-GB', { month: 'short', timeZone: 'UTC' })}</text>`; last = w; }
    if (t >= start) cells += `<rect class="day l${level(map.get(iso))}" x="${left + w * step}" y="${18 + row(t) * step}" width="${size}" height="${size}" rx="3.5" data-day="${iso}" style="--i:${w}"/>`;
  }
  const W = left + weeks * step, top = h.rows.reduce((a, r) => (r[1] > a[1] ? r : a));
  el.innerHTML = `<div class="chart-head"><h3>${esc(h.title)}</h3><div class="heat-key" aria-hidden="true">Low ${[1, 2, 3, 4, 5].map((l) => `<i class="l${l}"></i>`).join('')} High</div></div>
    <div class="heat-scroll" tabindex="0"><svg viewBox="0 0 ${W} ${20 + 7 * step}" style="min-width:${Math.min(W, 820)}px" role="img" aria-label="${esc(h.title)}. The highest day was ${esc(day(top[0]))}, at ${esc(say(top[1], h.unit))}.">${months}${['Mon', '', 'Wed', '', 'Fri', '', 'Sun'].map((n, i) => (n ? `<text x="0" y="${29 + i * step}">${n}</text>` : '')).join('')}${cells}</svg></div>`;
  el.addEventListener('pointermove', (e) => {
    const d = e.target.dataset?.day;
    if (!d) return hideTip();
    showTip(e, new Date(d).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }), [['', h.name, map.has(d) ? full(map.get(d), h.unit) : 'nothing recorded']]);
  });
  el.addEventListener('pointerleave', hideTip);
  requestAnimationFrame(() => { const s = el.querySelector('.heat-scroll'); s.scrollLeft = s.scrollWidth; });
  return el;
}

/* ---------- the page ---------- */
export const skeleton = () => `<div class="ov-lane" aria-busy="true"><div class="kpis">${'<div class="kpi ghost"></div>'.repeat(4)}</div><div class="board"><div class="chart wide ghost tall"></div><div class="chart ghost tall"></div><div class="chart ghost tall"></div></div><span class="sr" role="status">Building the overview</span></div>`;

export function overviewView(o, { pinButton, first }) {
  const el = document.createElement('div');
  el.className = 'ov-lane' + (first ? ' enter' : '');
  const pick = (id, label, list, at) => `<label class="pick"><span>${label}</span><select id="${id}">${list.map((x) => `<option value="${esc(x.id)}" ${x.id === at ? 'selected' : ''}>${esc(x.label)}</option>`).join('')}</select></label>`;
  el.innerHTML = `<div class="ov-bar"><div class="grow"><h2>${esc(o.table.charAt(0).toUpperCase() + o.table.slice(1).replace(/_/g, ' '))} at a glance</h2>
      <p>${o.from ? `${esc(day(o.from))} to ${esc(day(o.to))}${o.compared ? ', compared with the period before' : ''}` : plural(o.rows, 'row')}${o.partial ? '. Only part of the file was copied, so totals are incomplete.' : ''}</p></div>
    ${o.periods.length > 1 ? `<div class="seg" role="group" aria-label="Period">${o.periods.map((p) => `<button data-period="${p.id}" aria-pressed="${p.id === o.period}">${esc(p.label)}</button>`).join('')}</div>` : ''}</div>
    <div class="kpis">${o.kpis.map((k) => kpi(k, k.id === o.measure)).join('')}</div>
    <div class="ov-tools">${pick('measure', 'Show', o.measures, o.measure)}${o.splits.length ? pick('split', 'by', o.splits, o.split) : ''}
      ${o.filter ? `<button class="chip" data-unfilter title="Show everything again">${esc(o.filter.label)}: ${esc(o.filter.value)}${icon('x')}</button>` : o.cards.some((c) => c.dim) ? '<span class="tip-line">Click a bar or a slice to filter the page</span>' : ''}</div>
    ${o.notes.length ? `<div class="findings">${o.notes.map((n) => finding(n, o)).join('')}</div>` : ''}<div class="board"></div>`;
  const board = el.querySelector('.board');
  for (const c of o.cards) {
    const pin = pinButton('overview', { id: c.step });
    let card;
    if (c.key === 'second' && c.total && c.chart.rows.length <= 6) card = donut(c, o, pin);
    else {
      const picked = c.dim && o.filter?.dim === c.dim ? o.filter.value : undefined;
      card = chartCard(c.chart, pin, { picked, onPick: c.dim && ((v) => el.dispatchEvent(new CustomEvent('pick', { detail: { dim: c.dim, value: String(v) } }))) });
      if (c.groups > c.chart.rows.length) card.insertAdjacentHTML('beforeend', `<p class="note">Top ${c.chart.rows.length} of ${num(c.groups)}</p>`);
    }
    if (c.wide || o.cards.length === 2) card.classList.add('wide');
    board.append(card);
  }
  if (o.heat) board.append(heatmap(o.heat));
  if (first) {
    [...el.querySelectorAll('.kpi,.finding,.board>*')].forEach((x, i) => x.style.setProperty('--n', Math.min(i, 9)));
    countUp(el);
  }
  return el;
}
