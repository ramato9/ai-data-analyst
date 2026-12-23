import { esc, grid, icon, toCsv, download } from './util.js';

const SVG = 'http://www.w3.org/2000/svg';
const color = (i) => `var(--s${(i % 8) + 1})`;
const ISO = /^\d{4}(-\d{2}){0,2}([ T]\d{2}:\d{2}(:\d{2})?.*)?$/;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/* ---------- numbers and dates ---------- */
function withUnit(text, unit) {
  if (!unit) return text;
  if (/^[$€£¥]$/.test(unit)) return text.startsWith('-') ? `-${unit}${text.slice(1)}` : unit + text;
  return unit === '%' ? text + '%' : `${text} ${unit}`;
}
export function full(v, unit) {
  if (v === null || v === undefined) return 'no value';
  const a = Math.abs(v);
  const digits = Number.isInteger(v) ? 0 : /^[$€£]$/.test(unit) ? 2 : a >= 100 ? 1 : a >= 1 ? 2 : 4;
  return withUnit(v.toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: /^[$€£]$/.test(unit) && digits ? 2 : 0 }), unit);
}
export function short(v, unit, top = Math.abs(v)) {
  const [div, suffix] = top >= 1e9 ? [1e9, 'B'] : top >= 1e6 ? [1e6, 'M'] : top >= 1e4 ? [1e3, 'K'] : [1, ''];
  const n = v / div;
  const text = n.toLocaleString('en-US', { maximumFractionDigits: Math.abs(n) >= 100 ? 0 : Math.abs(n) >= 1 ? 1 : 3 }) + (v ? suffix : '');
  return withUnit(text, unit.length <= 1 ? unit : '');
}
const toTime = (s) => {
  const [y, m = 1, d = 1, h = 0, min = 0, sec = 0] = String(s).split(/[-T :.+Z]/).filter(Boolean).map(Number);
  return Date.UTC(y, m - 1, d, h, min, sec);
};
function dateLabel(value, spanDays) {
  const d = new Date(typeof value === 'number' ? value : toTime(value));
  const mon = MONTHS[d.getUTCMonth()];
  if (spanDays > 365 * 6) return String(d.getUTCFullYear());
  if (spanDays > 90) return `${mon} ${d.getUTCFullYear()}`;
  if (spanDays > 2) return `${d.getUTCDate()} ${mon}`;
  return `${d.getUTCDate()} ${mon} ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')}`;
}
// A date as a person would write it, at the size of the step it stands for.
export function moment(value, grain) {
  const d = new Date(toTime(value));
  if (grain === 'year') return String(d.getUTCFullYear());
  return d.toLocaleDateString('en-GB', { ...(grain === 'month' ? {} : { day: 'numeric' }), month: 'long', year: 'numeric', timeZone: 'UTC' });
}
export function ticks(lo, hi, count) {
  const step0 = (hi - lo || Math.abs(hi) || 1) / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0 * 0.999);
  const out = [];
  for (let i = Math.floor(lo / step + 1e-9); i <= Math.ceil(hi / step - 1e-9); i++) out.push(+(i * step).toPrecision(12));
  return out;
}

/* ---------- reshape ---------- */
function shape(c) {
  const xs = [], seen = new Map(), series = new Map();
  const put = (name, xi, v) => {
    if (!series.has(name)) series.set(name, { name, values: [] });
    series.get(name).values[xi] = typeof v === 'number' ? v : null;
  };
  for (const row of c.rows) {
    const x = row[0], key = String(x);
    if (!seen.has(key)) { seen.set(key, xs.length); xs.push(x); }
    const xi = seen.get(key);
    if (c.series) put(row[c.columns.length - 1] ?? 'empty', xi, row[1]);
    else c.y.forEach((y, i) => put(y, xi, row[i + 1]));
  }
  let list = [...series.values()];
  let times = null;
  if (xs.length > 1 && xs.every((x) => ISO.test(String(x)))) {
    const order = xs.map((x, i) => [toTime(x), i]).sort((a, b) => a[0] - b[0]);
    times = order.map((o) => o[0]);
    list = list.map((s) => ({ ...s, values: order.map(([, i]) => s.values[i] ?? null) }));
    return { xs: order.map(([, i]) => xs[i]), times, series: list, points: c.rows };
  }
  list.forEach((s) => { for (let i = 0; i < xs.length; i++) s.values[i] ??= null; });
  return { xs, times, series: list, points: c.rows };
}
const nice = (s) => { const t = String(s).replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };

/* ---------- drawing ---------- */
let ruler, face = '"Instrument Sans", system-ui, sans-serif';
export const useFont = (f) => { face = f ?? '"Instrument Sans", system-ui, sans-serif'; }; // labels are measured in the font they are drawn in
export function measure(text, bold) {
  ruler ??= document.createElement('canvas').getContext('2d');
  ruler.font = `${bold ? 600 : 400} 12px ${face}`;
  return ruler.measureText(text).width;
}
export function clip(text, max) {
  text = String(text);
  if (measure(text) <= max) return text;
  while (text.length > 1 && measure(text + '…') > max) text = text.slice(0, -1);
  return text.trimEnd() + '…';
}
// A bar with rounded corners only at the end that carries the value.
export function bar(x, y, w, h, dir) {
  const r = Math.min(4, w / 2, h / 2);
  if (h <= 0 || w <= 0) return '';
  if (dir === 'up') return `M${x} ${y + h}V${y + r}q0 ${-r} ${r} ${-r}H${x + w - r}q${r} 0 ${r} ${r}V${y + h}z`;
  if (dir === 'down') return `M${x} ${y}V${y + h - r}q0 ${r} ${r} ${r}H${x + w - r}q${r} 0 ${r} ${-r}V${y}z`;
  if (dir === 'right') return `M${x} ${y}H${x + w - r}q${r} 0 ${r} ${r}V${y + h - r}q0 ${r} ${-r} ${r}H${x}z`;
  if (dir === 'left') return `M${x + w} ${y}H${x + r}q${-r} 0 ${-r} ${r}V${y + h - r}q0 ${r} ${r} ${r}H${x + w}z`;
  return `M${x} ${y}h${w}v${h}h${-w}z`;
}

let fades = 0;
function draw(c, data, W) {
  const { xs, times, series } = data;
  const parts = [], hits = [];
  const P = (s) => parts.push(s);
  const isH = c.type === 'horizontal_bar', stacked = c.type === 'stacked_bar', scatter = c.type === 'scatter';
  const isBar = isH || stacked || c.type === 'bar';
  const span = times ? (times.at(-1) - times[0]) / 864e5 : 0;
  const xName = (i) => (times ? dateLabel(times[i], span) : xs[i] === null ? 'empty' : String(xs[i]));
  const all = scatter ? c.rows.flatMap((r) => (typeof r[1] === 'number' ? [r[1]] : [])) : series.flatMap((s) => s.values.filter((v) => v !== null));
  let lo = Math.min(...all), hi = Math.max(...all);
  if (stacked) {
    const sums = xs.map((_, i) => series.reduce((a, s) => { const v = s.values[i] ?? 0; a[v < 0 ? 0 : 1] += v; return a; }, [0, 0]));
    lo = Math.min(...sums.map((s) => s[0])); hi = Math.max(...sums.map((s) => s[1]));
  }
  // Bars and areas must start at zero. Lines may zoom in when zero would flatten them.
  if (isBar || c.type === 'area' || (lo >= 0 && lo < hi * 0.6)) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
  if (lo === hi) { lo -= 1; hi += 1; }

  if (isH) {
    const thick = series.length > 1 ? Math.max(8, Math.min(16, 44 / series.length)) : 22;
    const band = thick * series.length + 2 * (series.length - 1) + 14;
    const left = Math.min(W * 0.38, Math.max(...xs.map((_, i) => measure(xName(i)))) + 12);
    const labels = series.length === 1;
    const room = labels ? Math.max(...all.map((v) => measure(short(v, c.unit), true))) + 10 : 8;
    const ts = ticks(lo, hi, Math.max(2, Math.floor((W - left) / 110)));
    const a = lo < 0 ? ts[0] : 0, b = labels ? hi : ts.at(-1);
    const H = xs.length * band + (labels ? 8 : 28);
    const X = (v) => left + ((v - a) / (b - a)) * (W - left - room - (lo < 0 && labels ? room : 0)) + (lo < 0 && labels ? room : 0);
    if (!labels) ts.forEach((t) => { P(`<line x1="${X(t)}" x2="${X(t)}" y1="0" y2="${H - 24}" stroke="var(--grid)"/><text x="${X(t)}" y="${H - 6}" text-anchor="middle">${esc(short(t, c.unit, Math.max(Math.abs(a), b)))}</text>`); });
    xs.forEach((_, i) => {
      const y0 = i * band + 7;
      P(`<text x="${left - 10}" y="${y0 + (band - 14) / 2}" dy=".35em" text-anchor="end">${esc(clip(xName(i), left - 12))}</text>`);
      P(`<g class="mark" data-i="${i}">`);
      series.forEach((s, k) => {
        const v = s.values[i];
        if (v === null) return;
        const y = y0 + k * (thick + 2);
        P(`<path class="bh" style="--i:${i}" d="${bar(Math.min(X(0), X(v)), y, Math.max(1, Math.abs(X(v) - X(0))), thick, v < 0 ? 'left' : 'right')}" fill="${color(k)}"/>`);
        if (labels) P(`<text class="val" x="${X(v) + (v < 0 ? -6 : 6)}" y="${y + thick / 2}" dy=".35em" text-anchor="${v < 0 ? 'end' : 'start'}">${esc(short(v, c.unit))}</text>`);
      });
      P('</g>');
      hits.push(`<rect class="hit" data-i="${i}" x="0" y="${i * band}" width="${W}" height="${band}"/>`);
    });
    P(`<line x1="${X(0)}" x2="${X(0)}" y1="0" y2="${xs.length * band}" stroke="var(--axis)"/>`);
    return { H, body: parts.join('') + hits.join(''), xName };
  }

  const H = Math.round(Math.min(340, Math.max(230, W * 0.42)));
  const ts = ticks(lo, hi, 5), y0 = ts[0], y1 = ts.at(-1), top = Math.max(Math.abs(y0), Math.abs(y1));
  const left = Math.max(...ts.map((t) => measure(short(t, c.unit, top)))) + 12;
  const bottom = scatter ? 44 : 28, right = 10, head = 12;
  const Y = (v) => head + (1 - (v - y0) / (y1 - y0)) * (H - head - bottom);
  ts.forEach((t) => P(`<line x1="${left}" x2="${W - right}" y1="${Y(t)}" y2="${Y(t)}" stroke="${t === 0 ? 'var(--axis)' : 'var(--grid)'}"/><text x="${left - 8}" y="${Y(t)}" dy=".35em" text-anchor="end">${esc(short(t, c.unit, top))}</text>`));
  const plotW = W - left - right;

  if (scatter) {
    const pts = c.rows.filter((r) => typeof r[0] === 'number' && typeof r[1] === 'number');
    let a = Math.min(...pts.map((p) => p[0])), b = Math.max(...pts.map((p) => p[0]));
    if (a >= 0 && a < b * 0.4) a = 0;
    const tx = ticks(a, b, Math.max(3, Math.floor(plotW / 90)));
    const X = (v) => left + 6 + ((v - tx[0]) / (tx.at(-1) - tx[0])) * (plotW - 12);
    tx.forEach((t) => P(`<text x="${X(t)}" y="${H - 26}" text-anchor="middle">${esc(short(t, '', Math.max(Math.abs(tx[0]), Math.abs(tx.at(-1)))))}</text>`));
    P(`<text x="${left + plotW / 2}" y="${H - 6}" text-anchor="middle">${esc(nice(c.x))}</text>`);
    const names = series.map((s) => s.name);
    pts.forEach((r, i) => {
      const k = c.series ? names.indexOf(r[c.columns.length - 1] ?? 'empty') : 0;
      P(`<circle cx="${X(r[0])}" cy="${Y(r[1])}" r="4" fill="${color(k)}" fill-opacity="${pts.length > 250 ? 0.35 : 0.75}"${pts.length > 250 ? '' : ' stroke="var(--surface)" stroke-width="1"'}/>`);
    });
    return { H, body: parts.join('') + `<rect class="hit" data-free x="${left}" y="0" width="${plotW}" height="${H - bottom}"/>`, xName, pts: pts.map((r) => ({ x: X(r[0]), y: Y(r[1]), r })) };
  }

  if (isBar) {
    const band = plotW / xs.length;
    const k = stacked ? 1 : series.length;
    const w = Math.max(1.5, Math.min(34, (band * 0.66 - 2 * (k - 1)) / k));
    const labelW = Math.max(...xs.map((_, i) => measure(xName(i))));
    const every = times ? Math.max(1, Math.ceil((labelW + 12) / band)) : 1;
    const showValues = k === 1 && !stacked && xs.length <= 14 && Math.max(...all.map((v) => measure(short(v, c.unit), true))) < band - 2;
    const tilt = !times && labelW > band - 6 && band < 56;
    xs.forEach((_, i) => {
      const mid = left + band * (i + 0.5);
      if (i % every === 0) P(tilt
        ? `<text transform="translate(${mid + 4} ${H - bottom + 14}) rotate(-35)" text-anchor="end">${esc(clip(xName(i), 90))}</text>`
        : `<text x="${mid}" y="${H - 8}" text-anchor="middle">${esc(times ? xName(i) : clip(xName(i), band - 6))}</text>`);
      P(`<g class="mark" data-i="${i}">`);
      if (stacked) {
        let up = 0, down = 0;
        const parts2 = series.map((s, n) => [s.values[i], n]).filter(([v]) => v);
        const lastUp = parts2.findLast(([v]) => v > 0)?.[1];
        parts2.forEach(([v, n]) => {
          const from = v > 0 ? up : down, to = from + v;
          if (v > 0) up = to; else down = to;
          const yTop = Y(Math.max(from, to)), h = Math.abs(Y(from) - Y(to));
          const gap = from !== 0 && h > 3 ? 2 : 0;
          P(`<path class="bv" style="--i:${i}" d="${bar(mid - w / 2, yTop, w, h - gap, n === lastUp ? 'up' : '')}" fill="${color(n)}"/>`);
        });
      } else {
        const total = k * w + 2 * (k - 1);
        series.forEach((s, n) => {
          const v = s.values[i];
          if (v === null) return;
          P(`<path class="bv" style="--i:${i}" d="${bar(mid - total / 2 + n * (w + 2), Math.min(Y(v), Y(0)), w, Math.max(1, Math.abs(Y(v) - Y(0))), v < 0 ? 'down' : 'up')}" fill="${color(n)}"/>`);
          if (showValues) P(`<text class="val" x="${mid}" y="${v < 0 ? Y(v) + 14 : Y(v) - 6}" text-anchor="middle">${esc(short(v, c.unit))}</text>`);
        });
      }
      P('</g>');
      hits.push(`<rect class="hit" data-i="${i}" x="${left + band * i}" y="0" width="${band}" height="${H - bottom}"/>`);
    });
    return { H: tilt ? H + 44 : H, body: parts.join('') + hits.join(''), xName };
  }

  // line and area
  const X = times
    ? (i) => left + 6 + ((times[i] - times[0]) / (times.at(-1) - times[0])) * (plotW - 12)
    : (i) => left + 6 + (xs.length === 1 ? 0.5 : i / (xs.length - 1)) * (plotW - 12);
  const labelW = Math.max(...xs.map((_, i) => measure(xName(i)))) + 18;
  let lastX = -1e9;
  const lastEdge = W - right;
  xs.forEach((_, i) => {
    const x = X(i), wide = measure(xName(i));
    if (x - lastX < labelW) return;
    const at = Math.min(Math.max(x, left + wide / 2 - 6), lastEdge - wide / 2);
    P(`<text x="${at}" y="${H - 8}" text-anchor="middle">${esc(xName(i))}</text>`);
    lastX = x;
  });
  series.forEach((s, k) => {
    let d = '', open = false, runStart = 0, area = '';
    const close = (end) => { if (open) area += `L${X(end)} ${Y(Math.max(y0, 0))}L${X(runStart)} ${Y(Math.max(y0, 0))}z`; };
    s.values.forEach((v, i) => {
      if (v === null) { close(i - 1); open = false; return; }
      if (!open) runStart = i;
      const seg = `${open ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`;
      d += seg; area += seg; open = true;
    });
    close(s.values.length - 1);
    if (c.type === 'area') {
      const id = `fade${++fades}`;
      P(`<linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color(k)}" stop-opacity="${series.length > 1 ? 0.12 : 0.26}"/><stop offset="1" stop-color="${color(k)}" stop-opacity="0.02"/></linearGradient><path class="ar" d="${area}" fill="url(#${id})"/>`);
    }
    P(`<path class="ln" pathLength="1" d="${d}" fill="none" stroke="${color(k)}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`);
    // A lone point between two gaps draws no line, so give it a dot.
    s.values.forEach((v, i) => { if (v !== null && (s.values[i - 1] ?? null) === null && (s.values[i + 1] ?? null) === null) P(`<circle cx="${X(i)}" cy="${Y(v)}" r="4" fill="${color(k)}"/>`); });
  });
  return { H, body: parts.join('') + `<g class="cross"></g><rect class="hit" data-line x="${left}" y="0" width="${plotW}" height="${H - bottom}"/>`, xName, X, Y, plotH: H - bottom };
}

/* ---------- the card ---------- */
const tip = () => document.getElementById('tip');
export const hideTip = () => { tip().hidden = true; };
export function showTip(e, title, items) {
  const t = tip();
  t.innerHTML = `<b>${esc(title)}</b>` + items.map(([c, n, v]) => `<div>${c ? `<i style="background:${c}"></i>` : ''}<span>${esc(n)}</span><em>${esc(v)}</em></div>`).join('');
  t.hidden = false;
  const r = t.getBoundingClientRect();
  t.style.left = Math.max(8, e.clientX + 16 + r.width > innerWidth - 8 ? e.clientX - r.width - 16 : e.clientX + 16) + 'px';
  t.style.top = Math.max(8, Math.min(innerHeight - r.height - 8, e.clientY - r.height - 12)) + 'px';
}

export function chartCard(c, extra = '', { onPick, picked } = {}) {
  const el = document.createElement('figure');
  el.className = `chart draw${onPick ? ' pickable' : ''}`;
  setTimeout(() => el.classList.remove('draw'), 1600); // drawn once: a resize must not play it again
  const data = shape(c);
  const labels = names(c, data);
  el.innerHTML = `<div class="chart-head"><h3>${esc(c.title)}</h3><div class="chart-tools">
      <button class="icon-btn" data-do="table" aria-pressed="false" title="Show as table" aria-label="Show as table">${icon('table')}</button>
      <button class="icon-btn" data-do="png" title="Download image" aria-label="Download image">${icon('image')}</button>
      <button class="icon-btn" data-do="csv" title="Download data" aria-label="Download data">${icon('down')}</button>${extra}</div></div>
    ${labels.length > 1 ? `<div class="legend">${labels.map((n, i) => `<span><i style="background:${color(i)}"></i>${esc(n)}</span>`).join('')}</div>` : ''}
    <div class="plot"></div><div class="as-table" hidden>${grid(c.columns, c.rows.slice(0, 500))}</div>`;
  const plot = el.querySelector('.plot');
  let geo, width = 0;

  const render = () => {
    const w = Math.round(plot.clientWidth);
    if (!w || w === width) return;
    width = w;
    geo = draw(c, data, w);
    plot.innerHTML = `<svg xmlns="${SVG}" viewBox="0 0 ${w} ${geo.H}" height="${geo.H}" role="img" aria-label="${esc(c.title)}. Use Show as table for the values.">${geo.body}</svg>`;
    if (picked !== undefined) data.xs.forEach((x, i) => plot.querySelector(`.mark[data-i="${i}"]`)?.classList.toggle('faded', String(x) !== picked));
  };
  new ResizeObserver(render).observe(plot);

  const clear = () => {
    tip().hidden = true;
    const svg = plot.querySelector('svg');
    svg?.classList.remove('hovering');
    svg?.querySelectorAll('.on').forEach((m) => m.classList.remove('on'));
    const cross = svg?.querySelector('.cross');
    if (cross) cross.innerHTML = '';
  };
  const rowsAt = (i) => data.series.map((s, k) => [color(k), labels[k], full(s.values[i], c.unit)]);
  plot.addEventListener('pointerleave', clear);
  plot.addEventListener('pointermove', (e) => {
    const hit = e.target.closest?.('.hit');
    if (!hit) return clear();
    const svg = plot.querySelector('svg'), box = svg.getBoundingClientRect(), mx = e.clientX - box.left, my = e.clientY - box.top;
    if ('i' in hit.dataset) {
      clear();
      svg.classList.add('hovering');
      svg.querySelector(`.mark[data-i="${hit.dataset.i}"]`)?.classList.add('on');
      const i = +hit.dataset.i, items = rowsAt(i);
      if (c.type === 'stacked_bar') items.push(['', 'Total', full(data.series.reduce((a, s) => a + (s.values[i] ?? 0), 0), c.unit)]);
      showTip(e, geo.xName(i), items);
    } else if ('line' in hit.dataset) {
      let best = 0;
      data.xs.forEach((_, i) => { if (Math.abs(geo.X(i) - mx) < Math.abs(geo.X(best) - mx)) best = i; });
      svg.querySelector('.cross').innerHTML = `<line x1="${geo.X(best)}" x2="${geo.X(best)}" y1="0" y2="${geo.plotH}" stroke="var(--axis)"/>` +
        data.series.map((s, k) => (s.values[best] === null ? '' : `<circle cx="${geo.X(best)}" cy="${geo.Y(s.values[best])}" r="5" fill="${color(k)}" stroke="var(--surface)" stroke-width="2"/>`)).join('');
      showTip(e, geo.xName(best), rowsAt(best));
    } else {
      let best = null, d = 24 * 24;
      for (const p of geo.pts) { const q = (p.x - mx) ** 2 + (p.y - my) ** 2; if (q < d) { d = q; best = p; } }
      if (!best) return clear();
      showTip(e, c.series ? String(best.r[c.columns.length - 1]) : 'Point', [['', nice(c.x), full(best.r[0], '')], ['', nice(c.y[0]), full(best.r[1], c.unit)]]);
    }
  });

  el.addEventListener('click', async (e) => {
    const hit = onPick && e.target.closest?.('.hit[data-i]');
    if (hit) { clear(); return onPick(data.xs[hit.dataset.i]); }
    const b = e.target.closest('[data-do]');
    if (!b) return;
    const file = c.title.replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '').slice(0, 60) || 'chart';
    if (b.dataset.do === 'csv') download(`${file}.csv`, toCsv(c.columns, c.rows), 'text/csv');
    if (b.dataset.do === 'png') download(`${file}.png`, new Blob([Uint8Array.from(atob((await chartPng(c)).split(',')[1]), (ch) => ch.charCodeAt(0))], { type: 'image/png' }));
    if (b.dataset.do === 'table') {
      const on = b.getAttribute('aria-pressed') !== 'true';
      b.setAttribute('aria-pressed', on);
      plot.hidden = on;
      el.querySelector('.as-table').hidden = !on;
      const legend = el.querySelector('.legend');
      if (legend) legend.hidden = on;
    }
  });
  return el;
}

export const LIGHT = {
  '--surface': '#fff', '--ink': '#14202b', '--ink-2': '#51606d', '--ink-3': '#5b6b7b', '--grid': '#e7e7e7', '--axis': '#c2c2c2', '--s1': '#257de0', '--s2': '#f47230', '--s3': '#00b894', '--s4': '#f2a600', '--s5': '#ee7fac', '--s6': '#008a17', '--s7': '#6a4ce2', '--s8': '#ec4647',
};
// Reports and exports are always light, whatever theme the app is in.
const names = (c, data) => data.series.map((s) => (c.series ? String(s.name) : nice(s.name)));
export function chartParts(c, w) {
  const data = shape(c), geo = draw(c, data, w), list = names(c, data);
  const body = geo.body.replace(/<g class="cross"><\/g>|<rect class="hit"[^>]*\/>/g, '');
  return {
    svg: `<svg xmlns="${SVG}" viewBox="0 0 ${w} ${geo.H}" role="img" aria-label="${esc(c.title)}">${body}</svg>`,
    legend: list.length > 1 ? `<div class="legend">${list.map((n, i) => `<span><i style="background:${color(i)}"></i>${esc(n)}</span>`).join('')}</div>` : '',
    body, H: geo.H, list,
  };
}
export async function chartPng(c, title = c.title, w = 860) {
  const { body, H: h, list } = chartParts(c, w), pad = 24;
  let lx = 0, ly = 30;
  const legend = list.length > 1 ? list.map((n, i) => {
    const wide = measure(n) + 34;
    if (lx && lx + wide > w) { lx = 0; ly += 20; }
    const s = `<rect x="${lx}" y="${ly}" width="10" height="10" rx="3" fill="${color(i)}"/><text x="${lx + 16}" y="${ly + 9}">${esc(n)}</text>`;
    lx += wide;
    return s;
  }).join('') : '';
  const head = legend ? ly + 28 : 36, W = w + pad * 2, H = h + head + pad * 2;
  return toUrl(`<g transform="translate(${pad} ${pad})"><text class="title" y="14">${esc(title)}</text>${legend}<g transform="translate(0 ${head})">${body}</g></g>`, W, H);
}
async function toCanvas(inner, W, H, page, look) {
  const vars = look?.vars ?? LIGHT, font = (look?.font ?? 'system-ui,"Segoe UI",sans-serif').replaceAll('"', "'"), head = (look?.head ?? font).replaceAll('"', "'");
  const markup = `<svg xmlns="${SVG}" width="${W}" height="${H}"><style>text{font:12px ${font};fill:var(--ink-2)}.val,.cell,.big,.huge,.title{fill:var(--ink)}.val,.big,.huge,.title{font-weight:600}.title{font-size:15px}.big{font-size:22px}.huge{font-size:26px}.big,.huge,.title{font-family:${head}}.hit,.spot,.near{display:none}.faded{opacity:.28}</style>
    <rect width="100%" height="100%" fill="${page}"/>${inner}</svg>`
    .replace(/var\((--[\w-]+)\)/g, (_, n) => vars[n]).replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, '');
  const img = new Image();
  img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(markup);
  await img.decode();
  const canvas = Object.assign(document.createElement('canvas'), { width: W * 2, height: H * 2 });
  const ctx = canvas.getContext('2d');
  ctx.scale(2, 2);
  ctx.drawImage(img, 0, 0);
  return canvas;
}
const toUrl = async (inner, W, H) => (await toCanvas(inner, W, H, 'var(--surface)')).toDataURL('image/png');
export const svgPng = async (inner, W, H, page = 'var(--surface)', look) => { const canvas = await toCanvas(inner, W, H, page, look); return new Promise((done) => canvas.toBlob(done, 'image/png')); };
