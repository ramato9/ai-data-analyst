import { esc, icon, num, plural, grid, toCsv, download } from './util.js';
import { bar, clip, full, hideTip, measure, moment, short, showTip, svgPng, ticks } from './charts.js';

/* The dashboard builder. The server picks the first set of charts and works out every number; this file draws them,
   lets one chart filter the others, and lets people add, change, move and remove charts. */
export const KINDS = {
  bar: ['Bars', 'Compare groups', 'M5 20V11M12 20V4M19 20v-6'], donut: ['Donut', 'Parts of a whole', 'M12 3v9l7.5 4.5M12 3a9 9 0 1 0 7.5 13.5A9 9 0 0 0 12 3z'],
  hist: ['Histogram', 'How a number is spread', 'M3 20h18M5 20v-4M9 20V10M13 20V5M17 20v-7'], box: ['Box plot', 'Ranges side by side', 'M7 4v4M7 16v4M4 8h6v8H4zM4 12h6M17 6v3M17 15v3M14 9h6v6h-6z'],
  scatter: ['Scatter', 'How two numbers relate', 'M4 4v16h16M9 15h.01M12 11h.01M16 12h.01M15 7h.01M19 6h.01'], stacked: ['100% bars', 'The mix within groups', 'M4 5h16v4H4zM4 15h16v4H4zM11 5v4M15 15v4'],
  heat: ['Heatmap', 'Two categories at once', 'M4 4h16v16H4zM4 9.3h16M4 14.6h16M9.3 4v16M14.6 4v16'], radar: ['Radar', 'A profile of several numbers', 'M12 3l8.5 6.2-3.2 10H6.7l-3.2-10zM12 8l4 3-1.5 4.5h-5L8 11z'],
  meters: ['Ratios', 'Key shares as meters', 'M4 7h16M4 7h9M4 12h16M4 12h5M4 17h16M4 17h12'], table: ['Top 10', 'The highest or lowest rows', 'M4 6h.01M8 6h12M4 12h.01M8 12h9M4 18h.01M8 18h6'],
  trend: ['Trend', 'Change over time', 'M4 17l6-6 4 4 6-8M14 7h6v6'],
};
const glyph = (k) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${KINDS[k][2]}"/></svg>`;
const REST = 'var(--ink-3)', SPREAD = 'var(--s7)';
const tidy = (v, unit = '') => (v === null || v === undefined ? 'no value' : Math.abs(v) >= 1e4 ? short(v, unit) : unit === '%' ? `${(+v).toFixed(1)}%` : full(Number.isInteger(v) ? v : +v.toFixed(Math.abs(v) < 1 ? 3 : Math.abs(v) >= 100 ? 1 : 2), unit));
const line = (x1, y1, x2, y2, c = 'var(--grid)', more = '') => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${c}" ${more}/>`;
const words = (x, y, s, more = '') => `<text x="${x}" y="${y}" ${more}>${esc(s)}</text>`;
const mark = (i, inside, off, x, y, w, h) => `<g class="mark${off ? ' faded' : ''}" data-h="${i}">${inside}<rect class="hit" x="${x}" y="${y}" width="${Math.max(0, w)}" height="${Math.max(0, h)}"/></g>`;

/* Each chart returns its height, its drawing, and what to say and filter for every part that can be pointed at. */
const draw = {
  bar(t, W, c, more = 0) {
    const hits = t.rows.map(([n, v, rows]) => ({ title: c.show(t.dim, n), items: [['', t.columns[1], full(v, t.unit)], ['', 'Rows', num(rows)]], pick: [t.dim, n] }));
    const values = t.rows.map((r) => r[1]), out = [];
    if (t.upright) {
      const H = 300 + more, foot = 26, ts = ticks(Math.min(0, ...values), Math.max(0, ...values), 5), left = Math.max(...ts.map((v) => measure(short(v, t.unit)))) + 12;
      const Y = (v) => 16 + (1 - (v - ts[0]) / (ts.at(-1) - ts[0] || 1)) * (H - foot - 16), band = (W - left - 4) / t.rows.length, w = Math.min(46, band * .68);
      ts.forEach((v) => out.push(line(left, Y(v), W, Y(v), v ? undefined : 'var(--axis)'), words(left - 8, Y(v), short(v, t.unit), 'dy=".35em" text-anchor="end"')));
      t.rows.forEach(([n, v], i) => {
        const mid = left + band * (i + .5), label = short(v, t.unit);
        out.push(mark(i, `<path class="bv" style="--i:${i}" d="${bar(mid - w / 2, Math.min(Y(v), Y(0)), w, Math.max(1, Math.abs(Y(v) - Y(0))), v < 0 ? 'down' : 'up')}" fill="var(--s1)"/>`
          + (measure(label, true) < band - 2 ? words(mid, Y(v) - 6, label, 'class="val" text-anchor="middle"') : '') + words(mid, H - 7, clip(c.show(t.dim, n), band - 4), 'text-anchor="middle"'), c.off(t.dim, n), left + band * i, 0, band, H));
      });
      if (t.average !== undefined && t.average !== null) out.push(line(left, Y(t.average), W, Y(t.average), 'var(--ink-2)', 'stroke-dasharray="4 4"'));
      return { H, body: out.join(''), hits };
    }
    const band = t.rows.length > 12 ? 23 : 31, thick = band - 9, H = t.rows.length * band + (t.average != null ? 24 : 6), left = Math.min(W * .36, Math.max(...t.rows.map((r) => measure(c.show(t.dim, r[0])))) + 12);
    const lo = Math.min(0, ...values), hi = Math.max(0, ...values), room = Math.max(...values.map((v) => measure(short(v, t.unit), true))) + 10, X = (v) => left + (lo < 0 ? room : 0) + (v - lo) / (hi - lo || 1) * (W - left - room * (lo < 0 ? 2 : 1));
    t.rows.forEach(([n, v], i) => {
      const y = i * band + 4;
      out.push(mark(i, words(left - 10, y + thick / 2, clip(c.show(t.dim, n), left - 12), 'dy=".35em" text-anchor="end"') + `<path class="bh" style="--i:${i}" d="${bar(Math.min(X(0), X(v)), y, Math.max(1, Math.abs(X(v) - X(0))), thick, v < 0 ? 'left' : 'right')}" fill="var(--s1)"/>`
        + words(X(v) + (v < 0 ? -6 : 6), y + thick / 2, short(v, t.unit), `class="val" dy=".35em" text-anchor="${v < 0 ? 'end' : 'start'}"`), c.off(t.dim, n), 0, i * band, W, band));
    });
    if (t.average != null) {
      const x = X(t.average), base = t.rows.length * band, note = `Average ${short(t.average, t.unit)}`, half = measure(note) / 2;
      out.push(line(x, 0, x, base + 4, 'var(--ink-2)', 'stroke-dasharray="4 4" pointer-events="none"'), words(Math.min(W - half, Math.max(half, x)), base + 18, note, 'text-anchor="middle"'));
    }
    return { H, body: out.join(''), hits };
  },

  donut(t, W, c) {
    const wide = W > 390, R = 74, size = 196, C = 2 * Math.PI * R, H = wide ? Math.max(280, t.rows.length * 30 + 20) : size + 24 + t.rows.length * 30;
    const cx = wide ? size / 2 + 6 : W / 2, cy = wide ? H / 2 : size / 2 + 4, x0 = wide ? size + 34 : 4, y0 = wide ? (H - t.rows.length * 30) / 2 : size + 24, out = [], hits = [];
    let at = 0;
    t.rows.forEach(([n, v], i) => {
      const part = v / t.total, len = part * C, tint = c.tint(t.order, n), share = `${(part * 100).toFixed(part < .1 ? 1 : 0)}%`, y = y0 + i * 30, name = c.show(t.dim, n);
      const text = W - x0 - 8, gap = t.rows.length > 1 ? 3 : 0;
      hits.push({ title: name, items: [[tint, t.name, full(v, t.unit)], ['', 'Share', share]], pick: n === null ? null : [t.dim, n] });
      out.push(`<g class="mark${c.off(t.dim, n) ? ' faded' : ''}" data-h="${i}"><g transform="rotate(-90 ${cx} ${cy})"><circle class="arc" style="--i:${i}" r="${R}" cx="${cx}" cy="${cy}" fill="none" stroke="${tint}" stroke-width="28" stroke-dasharray="${Math.max(1, len - gap)} ${C}" stroke-dashoffset="${-at}"/></g>
        <rect x="${x0}" y="${y + 9}" width="11" height="11" rx="3" fill="${tint}"/>${words(x0 + 20, y + 15, clip(name, text - 120), 'dy=".35em"')}${words(W - 48, y + 15, short(v, t.unit), 'class="val" dy=".35em" text-anchor="end"')}${words(W - 2, y + 15, share, 'dy=".35em" text-anchor="end"')}<rect class="hit" x="${x0 - 4}" y="${y}" width="${W - x0 + 4}" height="30"/></g>`);
      at += len;
    });
    out.push(words(cx, cy - 2, short(t.total, t.unit), 'class="big" text-anchor="middle"'), words(cx, cy + 18, clip(t.name, 100), 'text-anchor="middle"'));
    return { H, body: out.join(''), hits };
  },

  hist(t, W, c, more = 0) {
    const H = 280 + more, foot = 40, top = Math.max(1, ...t.rows.map((r) => r[2])), ts = ticks(0, top, 4).filter(Number.isInteger), left = Math.max(...ts.map((v) => measure(short(v, '')))) + 12, band = (W - left - 4) / t.rows.length, out = [];
    const Y = (v) => 22 + (1 - v / ts.at(-1)) * (H - foot - 22), range = c.filters.ranges[t.col], total = t.rows.reduce((a, r) => a + r[2], 0) || 1, X = (v) => Math.min(W - 4, Math.max(left, left + (v - t.start) / t.step * band));
    ts.forEach((v) => out.push(line(left, Y(v), W, Y(v), v ? undefined : 'var(--axis)'), words(left - 8, Y(v), short(v, ''), 'dy=".35em" text-anchor="end"')));
    const every = Math.ceil(54 / band), hits = t.rows.map(([a, b, n]) => ({
      title: a === null ? `Below ${tidy(b, t.unit)}` : b === null ? `${tidy(a, t.unit)} and above` : t.whole && t.step === 1 ? tidy(a, t.unit) : `${tidy(a, t.unit)} to ${t.whole ? tidy(b - 1, t.unit) : `under ${tidy(b, t.unit)}`}`,
      items: [['', 'Rows', num(n)], ['', 'Share', `${(n / total * 100).toFixed(1)}%`]], from: a, to: b }));
    t.rows.forEach(([a, b, n], i) => {
      const x = left + band * i, off = range && !((range[0] === null || (b ?? Infinity) > range[0]) && (range[1] === null || (a ?? -Infinity) < range[1]));
      out.push(mark(i, n ? `<path class="bv" style="--i:${i}" d="${bar(x + 1, Y(n), Math.max(1, band - 2), Math.max(1, Y(0) - Y(n)), 'up')}" fill="${SPREAD}"/>` : '', off, x, 0, band, H - foot));
      if (i % every === 0) out.push(words(x, H - foot + 17, short(t.start + i * t.step, t.unit), 'text-anchor="middle"'));
    });
    if (t.median != null) { const x = X(t.median), note = `Median ${tidy(t.median, t.unit)}`; out.push(line(x, 14, x, Y(0), 'var(--ink-2)', 'stroke-dasharray="4 4" pointer-events="none"'), words(Math.min(W - measure(note, true), x + 6), 12, note, 'class="val"')); }
    out.push(words(left + (W - left) / 2, H - 5, t.name, 'text-anchor="middle"'));
    const [first, last] = [t.rows[0], t.rows.at(-1)], ends = [first[0] === null && `the first bar holds everything below ${tidy(first[1], t.unit)}`, last[1] === null && `the last bar holds everything from ${tidy(last[0], t.unit)} up`].filter(Boolean).join(', and ');
    return { H, body: out.join(''), hits, brush: t.col, note: ends && `To keep the chart readable, ${ends}.` };
  },

  box(t, W, c) {
    const band = t.rows.length > 12 ? 23 : 31, H = t.rows.length * band + 24, left = Math.min(W * .36, Math.max(...t.rows.map((r) => measure(c.show(t.dim, r[0])))) + 12), out = [];
    const lo = Math.min(...t.rows.map((r) => r[1])), hi = Math.max(...t.rows.map((r) => r[5])), ts = ticks(lo, hi, Math.max(3, Math.floor((W - left) / 80))), X = (v) => left + 4 + (v - ts[0]) / (ts.at(-1) - ts[0] || 1) * (W - left - 18);
    ts.forEach((v) => out.push(line(X(v), 0, X(v), H - 22), words(X(v), H - 5, short(v, t.unit, Math.max(Math.abs(lo), Math.abs(hi))), 'text-anchor="middle"')));
    const hits = t.rows.map((r) => ({ title: c.show(t.dim, r[0]), items: [['', '95% are below', tidy(r[5], t.unit)], ['', '75% are below', tidy(r[4], t.unit)], ['', 'Middle value', tidy(r[3], t.unit)], ['', '25% are below', tidy(r[2], t.unit)], ['', '5% are below', tidy(r[1], t.unit)], ['', 'Rows', num(r[6])]], pick: [t.dim, r[0]] }));
    t.rows.forEach(([n, p5, q1, mid, q3, p95], i) => {
      const y = i * band + band / 2, h = Math.min(15, band - 9);
      out.push(mark(i, words(left - 10, y, clip(c.show(t.dim, n), left - 12), 'dy=".35em" text-anchor="end"') + `<g class="bh" style="--i:${i}">${line(X(p5), y, X(p95), y, SPREAD, 'stroke-width="2"')}<rect x="${X(q1)}" y="${y - h / 2}" width="${Math.max(2, X(q3) - X(q1))}" height="${h}" rx="4" fill="var(--surface)"/><rect x="${X(q1)}" y="${y - h / 2}" width="${Math.max(2, X(q3) - X(q1))}" height="${h}" rx="4" fill="${SPREAD}" fill-opacity=".45" stroke="${SPREAD}"/>${line(X(mid), y - h / 2 - 1, X(mid), y + h / 2 + 1, 'var(--ink)', 'stroke-width="2.5"')}</g>`, c.off(t.dim, n), 0, i * band, W, band));
    });
    return { H, body: out.join(''), hits };
  },

  scatter(t, W, c, more = 0) {
    const H = 320 + more, foot = 40, tx = ticks(Math.min(...t.rows.map((r) => r[0])), Math.max(...t.rows.map((r) => r[0])), Math.max(3, Math.floor(W / 100))), ty = ticks(Math.min(...t.rows.map((r) => r[1])), Math.max(...t.rows.map((r) => r[1])), 5);
    const left = Math.max(...ty.map((v) => measure(short(v, t.units[1])))) + 12, X = (v) => left + 6 + (v - tx[0]) / (tx.at(-1) - tx[0] || 1) * (W - left - 14), Y = (v) => 24 + (1 - (v - ty[0]) / (ty.at(-1) - ty[0] || 1)) * (H - foot - 24), out = [];
    ty.forEach((v) => out.push(line(left, Y(v), W, Y(v)), words(left - 8, Y(v), short(v, t.units[1]), 'dy=".35em" text-anchor="end"')));
    tx.forEach((v) => out.push(words(X(v), H - foot + 17, short(v, t.units[0]), 'text-anchor="middle"')));
    out.push(words(left, 11, clip(t.names[1], W / 2)), words(left + (W - left) / 2, H - 5, t.names[0], 'text-anchor="middle"'));
    const rank = (r) => (t.dim ? t.order.indexOf(r[2]) : 0), rows = [...t.rows].sort((a, b) => rank(a) - rank(b)), points = rows.map((r) => ({ x: X(r[0]), y: Y(r[1]), title: r[3] ?? 'Point', items: [['', t.names[0], full(r[0], t.units[0])], ['', t.names[1], full(r[1], t.units[1])], ...(t.dim ? [[c.tint(t.order, r[2]), c.label(t.dim), c.show(t.dim, r[2])]] : [])] }));
    rows.forEach((r, i) => out.push(`<circle cx="${points[i].x.toFixed(1)}" cy="${points[i].y.toFixed(1)}" r="${rows.length > 400 ? 3.5 : 4.5}" fill="${t.dim ? c.tint(t.order, r[2]) : 'var(--s1)'}" fill-opacity="${rows.length > 250 ? .5 : .75}"/>`));
    if (t.line) {
      const [m, b] = t.line; let ends = [tx[0], tx.at(-1)];
      if (m) { const at = [(ty[0] - b) / m, (ty.at(-1) - b) / m].sort((p, q) => p - q); ends = [Math.max(ends[0], at[0]), Math.min(ends[1], at[1])]; }
      if (ends[0] < ends[1]) out.push(line(X(ends[0]), Y(m * ends[0] + b), X(ends[1]), Y(m * ends[1] + b), 'var(--ink)', 'stroke-width="2" stroke-dasharray="6 5" pointer-events="none"'));
    }
    out.push('<g class="near"></g>', `<rect class="hit" data-near="1" x="${left}" y="0" width="${W - left}" height="${H - foot}"/>`);
    return { H, body: out.join(''), hits: [], points, legend: t.dim && [...t.order, ...(t.rows.some((r) => r[2] === null) ? [null] : [])].map((n) => [c.tint(t.order, n), c.show(t.dim, n)]), note: t.count > t.rows.length ? `Showing ${num(t.rows.length)} of ${num(t.count)} points. The link is worked out from all of them.` : '' };
  },

  stacked(t, W, c) {
    const names = [...new Set(t.rows.map((r) => r[0]))], band = names.length > 12 ? 23 : 31, H = names.length * band + 24, left = Math.min(W * .36, Math.max(...names.map((n) => measure(c.show(t.dim, n)))) + 12), X = (v) => left + v / 100 * (W - left - 14), out = [], hits = [];
    [0, 25, 50, 75, 100].forEach((v) => out.push(line(X(v), 0, X(v), H - 22), words(X(v), H - 5, `${v}%`, 'text-anchor="middle"')));
    names.forEach((n, i) => {
      let at = 0; const y = i * band + 4, off = c.off(t.dim, n);
      out.push(`<g class="${off ? 'mark faded' : ''}">${words(left - 10, y + (band - 9) / 2, clip(c.show(t.dim, n), left - 12), 'dy=".35em" text-anchor="end"')}</g>`);
      t.rows.filter((r) => r[0] === n).forEach(([, k, count, share]) => {
        const x = X(at), w = X(at + share) - x, tint = c.tint(t.order, k);
        hits.push({ title: c.show(t.dim, n), items: [[tint, c.show(t.dim2, k), `${share.toFixed(1)}%`], ['', 'Rows', num(count)]], pick: [t.dim, n] });
        out.push(mark(hits.length - 1, `<rect class="bh" style="--i:${i}" x="${x}" y="${y}" width="${Math.max(1, w - 2)}" height="${band - 9}" rx="2" fill="${tint}"/>`, off || c.off(t.dim2, k), x, i * band, w, band));
        at += share;
      });
    });
    const used = new Set(t.rows.map((r) => r[1]));
    return { H, body: out.join(''), hits, legend: [...t.order, null].filter((k) => used.has(k)).map((k) => [c.tint(t.order, k), c.show(t.dim2, k)]) };
  },

  heat(t, W, c) {
    const xs = t.xs, ys = t.ys, left = Math.min(W * .3, Math.max(...ys.map((n) => measure(c.show(t.dim, n)))) + 12), cw = (W - left) / xs.length, ch = 25, H = ys.length * ch + 26, out = [], hits = [], v = t.rows.map((r) => r[2]), lo = t.rows.length ? Math.min(...v) : 0, hi = t.rows.length ? Math.max(...v) : 1;
    xs.forEach((n, i) => out.push(words(left + cw * (i + .5), 14, clip(c.show(t.dim2, n), cw - 4), 'text-anchor="middle"')));
    ys.forEach((n, i) => out.push(words(left - 10, 24 + ch * (i + .5), clip(c.show(t.dim, n), left - 12), 'dy=".35em" text-anchor="end"')));
    for (const [a, b, value, rows] of t.rows) {
      const x = left + xs.indexOf(b) * cw, y = 24 + ys.indexOf(a) * ch, text = short(value, t.unit);
      hits.push({ title: `${c.show(t.dim, a)}, ${c.show(t.dim2, b)}`, items: [['', t.name, full(value, t.unit)], ['', 'Rows', num(rows)]], pick: [t.dim, a], also: [t.dim2, b] });
      out.push(mark(hits.length - 1, `<rect x="${x + 1}" y="${y + 1}" width="${cw - 2}" height="${ch - 2}" rx="4" fill="var(--s1)" fill-opacity="${(.08 + (value - lo) / (hi - lo || 1) * .54).toFixed(3)}"/>${measure(text) < cw - 6 ? words(x + cw / 2, y + ch / 2, text, 'class="cell" dy=".35em" text-anchor="middle"') : ''}`, false, x, y, cw, ch));
    }
    return { H, body: out.join(''), hits, note: `Darker blue is higher: ${tidy(lo, t.unit)} to ${tidy(hi, t.unit)}. Empty squares have no rows.` };
  },

  radar(t, W, c, more = 0) {
    const H = 320 + more, cx = W / 2, cy = H / 2 + 2, R = Math.min(W / 2 - 74, 116 + more / 2), n = t.rows.length, top = ticks(0, Math.max(1e-9, ...t.rows.flatMap((r) => [r[1] ?? 0, r[2] ?? 0])), 4).at(-1), at = (i, v) => { const a = i / n * 2 * Math.PI - Math.PI / 2; return [cx + Math.cos(a) * R * v, cy + Math.sin(a) * R * v]; }, out = [];
    const ring = (f) => t.rows.map((r, i) => at(i, f(r)).map((p) => p.toFixed(1)).join(',')).join(' ');
    [.25, .5, .75, 1].forEach((k) => out.push(`<polygon points="${ring(() => k)}" fill="none" stroke="var(--grid)"/>`));
    t.rows.forEach((r, i) => { const [x, y] = at(i, 1); out.push(line(cx, cy, x, y)); });
    if (t.compared) out.push(`<polygon points="${ring((r) => Math.max(0, r[2] ?? 0) / top)}" fill="none" stroke="var(--ink-3)" stroke-width="2" stroke-dasharray="5 4"/>`);
    out.push(`<polygon class="web" points="${ring((r) => Math.max(0, r[1] ?? 0) / top)}" fill="var(--s3)" fill-opacity=".22" stroke="var(--s3)" stroke-width="2.5" stroke-linejoin="round"/>`);
    const hits = t.rows.map((r) => ({ title: r[0], items: [['var(--s3)', 'Average', tidy(r[1])], ...(t.compared ? [['var(--ink-3)', 'Average of all', tidy(r[2])]] : [])] }));
    t.rows.forEach((r, i) => {
      const [x, y] = at(i, Math.max(0, r[1] ?? 0) / top), [lx, ly] = at(i, 1 + 16 / R), side = Math.abs(lx - cx) < 8 ? 'middle' : lx > cx ? 'start' : 'end', up = ly < cy - 8 ? -8 : ly > cy + 8 ? 8 : 0, room = side === 'middle' ? 130 : side === 'start' ? W - lx : lx, cut = r[0].indexOf(' '), name = measure(r[0]) > room && cut > 0 ? [r[0].slice(0, cut), r[0].slice(cut + 1)] : [r[0]];
      out.push(mark(i, `<circle cx="${x}" cy="${y}" r="4.5" fill="var(--s3)" stroke="var(--surface)" stroke-width="2"/>${name.map((s, k) => words(lx, ly + up - 6 - 14 * (name.length - 1 - k), clip(s, room), `dy=".35em" text-anchor="${side}"`)).join('')}${words(lx, ly + up + 8, tidy(r[1]), `class="val" dy=".35em" text-anchor="${side}"`)}`, false, side === 'end' ? 0 : side === 'start' ? lx - 6 : lx - 50, ly + up - 16, side === 'middle' ? 100 : side === 'end' ? lx + 6 : W - lx + 6, 34));
    });
    return { H, body: out.join(''), hits, legend: t.compared && [['var(--s3)', 'Filtered'], ['var(--ink-3)', 'All']] };
  },

  meters(t, W, c) {
    const band = 48, H = Math.max(1, t.rows.length) * band, out = [], hits = [];
    t.rows.forEach(([dim, v, now, base], i) => {
      const y = i * band, share = now ?? 0, name = `${c.show(dim, v)}`, of = c.isFlag(dim) ? '' : c.label(dim);
      hits.push({ title: name, items: [['', 'Share', `${share.toFixed(1)}%`], ...(t.compared ? [['', 'Share of all', `${(base ?? 0).toFixed(1)}%`]] : [])], pick: [dim, v] });
      const label = clip(name, W * .5);
      out.push(mark(i, words(0, y + 14, label, 'class="val"') + (of ? words(measure(label, true) + 8, y + 14, clip(of, Math.max(20, W - measure(label, true) - 80))) : '') + words(W, y + 14, `${share.toFixed(1)}%`, 'class="val" text-anchor="end"')
        + `<rect x="0" y="${y + 22}" width="${W}" height="10" rx="5" fill="var(--s3)" fill-opacity=".18"/><rect class="bh" style="--i:${i}" x="0" y="${y + 22}" width="${Math.max(share ? 4 : 0, W * share / 100)}" height="10" rx="5" fill="var(--s3)"/>` + (t.compared ? `<rect x="${Math.min(W - 3, W * (base ?? 0) / 100)}" y="${y + 18}" width="3" height="18" rx="1.5" fill="var(--ink)"/>` : ''), false, 0, y, W, band));
    });
    return { H, body: out.join(''), hits };
  },

  table(t, W, c) {
    const band = 29, H = t.rows.length * band + 4, top = Math.max(1e-9, ...t.rows.map((r) => Math.abs(r[1]))), wide = W > 480 && t.dim, left = Math.min(W * .34, Math.max(60, ...t.rows.map((r) => measure(r[0] ?? 'no name', true))) + 40), right = (wide ? 130 : 0) + Math.max(...t.rows.map((r) => measure(tidy(r[1], t.unit), true))) + 14, out = [];
    const hits = t.rows.map((r) => ({ title: r[0] ?? 'no name', items: [['', t.columns[1], full(r[1], t.unit)], ...(t.dim ? [['', t.columns[2], c.show(t.dim, r[2])]] : [])], pick: t.dim ? [t.dim, r[2]] : null }));
    t.rows.forEach(([n, v, d], i) => {
      const y = i * band + band / 2, w = Math.max(2, Math.abs(v) / top * (W - left - right));
      out.push(mark(i, words(20, y, String(i + 1), 'dy=".35em" text-anchor="end"') + words(32, y, clip(n ?? 'no name', left - 40), 'class="val" dy=".35em"') + `<path class="bh" style="--i:${i}" d="${bar(left, y - 7, w, 14, 'right')}" fill="var(--s2)"/>${words(left + w + 8, y, tidy(v, t.unit), 'class="val" dy=".35em"')}${wide ? words(W, y, clip(c.show(t.dim, d), 118), 'dy=".35em" text-anchor="end"') : ''}`, false, 0, i * band, W, band));
    });
    return { H, body: out.join(''), hits };
  },

  trend(t, W, c, more = 0) {
    const H = 280 + more, xs = [...new Set(t.rows.map((r) => r[0]))].sort(), keys = t.dim ? [...t.order, null].filter((k) => t.rows.some((r) => r[2] === k)) : [null], at = new Map(t.rows.map((r) => [`${r[0]}|${r[2]}`, r[1]])), known = t.rows.map((r) => r[1]).filter((v) => v !== null), out = [];
    let lo = Math.min(...known), hi = Math.max(...known);
    if (t.adds || (lo >= 0 && lo < hi * .6)) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
    const ts = ticks(lo, hi, 5), left = Math.max(...ts.map((v) => measure(short(v, t.unit, hi)))) + 12, X = (i) => (xs.length > 1 ? left + 8 + i / (xs.length - 1) * (W - left - 22) : (W + left) / 2), Y = (v) => 14 + (1 - (v - ts[0]) / (ts.at(-1) - ts[0] || 1)) * (H - 42), tint = (k) => (t.dim ? c.tint(t.order, k) : 'var(--s1)');
    ts.forEach((v) => out.push(line(left, Y(v), W, Y(v), v ? undefined : 'var(--axis)'), words(left - 8, Y(v), short(v, t.unit, hi), 'dy=".35em" text-anchor="end"')));
    const when = (d) => new Date(d.slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-GB', { ...(t.grain === 'year' ? {} : { month: 'short' }), ...(['day', 'week'].includes(t.grain) ? { day: 'numeric' } : { year: 'numeric' }), timeZone: 'UTC' }), every = Math.max(1, Math.ceil(76 / ((W - left) / xs.length)));
    xs.forEach((d, i) => { if (i % every === 0) out.push(words(X(i), H - 6, when(d), `text-anchor="${i ? 'middle' : 'start'}"`)); });
    for (const k of keys) {
      const pts = xs.map((d, i) => [X(i), at.get(`${d}|${k}`)]).filter((p) => p[1] !== undefined && p[1] !== null).map(([x, v]) => `${x.toFixed(1)} ${Y(v).toFixed(1)}`);
      if (!t.dim && t.adds && pts.length > 1) out.push(`<path class="ar" d="M${pts.join('L')}L${pts.at(-1).split(' ')[0]} ${Y(0)}L${pts[0].split(' ')[0]} ${Y(0)}z" fill="var(--s1)" fill-opacity=".14"/>`);
      out.push(pts.length > 1 ? `<path class="ln" pathLength="1" d="M${pts.join('L')}" fill="none" stroke="${tint(k)}" stroke-width="2.5" stroke-linejoin="round"/>` : pts.length ? `<circle cx="${pts[0].split(' ')[0]}" cy="${pts[0].split(' ')[1]}" r="5" fill="${tint(k)}"/>` : '');
    }
    const step = (W - left) / xs.length, hits = xs.map((d) => ({ title: `${t.grain === 'week' ? 'Week of ' : ''}${moment(d.slice(0, 10), t.grain === 'week' ? 'day' : t.grain)}`, items: keys.map((k) => [t.dim ? tint(k) : '', t.dim ? c.show(t.dim, k) : t.name, full(at.get(`${d}|${k}`), t.unit)]) }));
    xs.forEach((d, i) => out.push(`<g class="spot" data-h="${i}">${line(X(i), 8, X(i), H - 28, 'var(--axis)')}${keys.map((k) => { const v = at.get(`${d}|${k}`); return v == null ? '' : `<circle cx="${X(i)}" cy="${Y(v)}" r="5" fill="${tint(k)}" stroke="var(--surface)" stroke-width="2"/>`; }).join('')}<rect class="hit" x="${X(i) - step / 2}" y="0" width="${step}" height="${H - 24}"/></g>`));
    return { H, body: out.join(''), hits, legend: t.dim && keys.map((k) => [tint(k), c.show(t.dim, k)]) };
  },
};

/* ---------- names, colours and what is switched off by a filter ---------- */
function context(fields, filters) {
  const dims = new Map(fields.dims.map((d) => [d.id, { ...d, names: new Map(d.values.map((v) => [v[0], v[1]])) }]));
  return {
    filters, label: (d) => dims.get(d)?.label ?? d, isFlag: (d) => dims.get(d)?.flag,
    show: (d, v) => (v === null ? 'Everything else' : dims.get(d)?.names.get(v) ?? (v === 'empty' ? 'None' : String(v))),
    tint: (order, v) => (v === null ? REST : `var(--s${order.indexOf(v) % 8 + 1})`), // the place in the full list, so a filter never repaints
    off: (d, v) => Boolean(filters.dims[d] && !filters.dims[d].includes(v)),
  };
}
const isEmpty = (t) => !t.rows?.length || (t.kind === 'hist' && t.rows.every((r) => !r[2])) || (t.kind === 'donut' && !t.total) || (t.kind === 'radar' && t.rows.every((r) => r[1] === null));
const rowsOf = (t, c) => (t.kind === 'meters' ? t.rows.map((r) => [c.label(r[0]), c.show(r[0], r[1]), r[2], r[3]]) : t.rows.map((r) => r.map((v, i) => (
  t.dim && (i === 0 && ['bar', 'donut', 'box', 'stacked', 'heat'].includes(t.kind) || i === 2 && ['scatter', 'table', 'trend'].includes(t.kind)) ? c.show(t.dim, v) : t.dim2 && i === 1 ? c.show(t.dim2, v) : v))));
const legendOf = (list) => (list ? `<div class="legend">${list.map(([tint, n]) => `<span><i style="background:${tint}"></i>${esc(n)}</span>`).join('')}</div>` : '');

const STRETCH = (t) => ['hist', 'scatter', 'trend', 'radar'].includes(t.kind) || t.upright;

/* ---------- one chart in its card ---------- */
function tileCard(t, c, { onPick, onRange, tools = '' } = {}) {
  const el = document.createElement('figure');
  el.className = `chart tile w${t.w} draw`;
  el.dataset.id = t.id;
  setTimeout(() => el.classList.remove('draw'), 1600);
  const blank = t.error || isEmpty(t);
  el.innerHTML = `<div class="chart-head"><h3>${esc(t.title)}</h3><div class="chart-tools">${blank ? '' : `<button class="icon-btn" data-do="table" aria-pressed="false" title="Show as table" aria-label="Show ${esc(t.title)} as table">${icon('table')}</button>
      <button class="icon-btn" data-do="png" title="Download image" aria-label="Download ${esc(t.title)} as image">${icon('image')}</button><button class="icon-btn" data-do="csv" title="Download data" aria-label="Download the data of ${esc(t.title)}">${icon('down')}</button>`}${tools}</div></div>
    ${blank ? `<p class="tile-none">${t.error ? `${icon('alert')}${esc(t.error)}` : 'Nothing matches these filters.'}</p>` : `<div class="legend-box"></div><div class="plot"></div><div class="as-table" hidden></div>${t.caption ? `<p class="caption">${esc(t.caption)}</p>` : ''}<p class="note" hidden></p>`}`;
  if (blank) return el;
  const plot = el.querySelector('.plot');
  let geo, width = 0, from = null;
  const paint = (w, more) => {
    geo = draw[t.kind](t, w, c, more);
    plot.innerHTML = `<svg viewBox="0 0 ${w} ${geo.H}" height="${geo.H}" role="img" aria-label="${esc(t.title)}. ${esc(t.caption)} Use Show as table for the values.">${geo.body}</svg>`;
    el.querySelector('.legend-box').innerHTML = legendOf(geo.legend);
    const extra = geo.note || (t.groups > t.rows.length && ['bar', 'box'].includes(t.kind) ? `The first ${t.rows.length} of ${num(t.groups)}` : '');
    el.querySelector('.note').textContent = extra; el.querySelector('.note').hidden = !extra;
    plot.classList.toggle('pickable', Boolean(onPick && (geo.brush || geo.hits.some((h) => h.pick))));
    plot.classList.toggle('brushable', Boolean(onRange && geo.brush));
  };
  new ResizeObserver(() => {
    const w = Math.round(plot.clientWidth);
    if (!w || w === width) return;
    width = w; paint(w);
    if (!STRETCH(t) || !onPick) return;
    // A taller neighbour in the same row leaves room below: use it for the chart.
    requestAnimationFrame(() => { const next = [...plot.parentNode.children].filter((x) => x.offsetHeight && x.offsetTop > plot.offsetTop)[0], spare = next ? next.offsetTop - plot.offsetTop - plot.offsetHeight : 0; if (width === w && spare > 14) paint(w, Math.min(320, spare)); });
  }).observe(plot);
  const at = (e) => { const g = e.target.closest?.('[data-h]'); return g ? +g.dataset.h : null; };
  const clear = () => { hideTip(); plot.querySelectorAll('.on').forEach((m) => m.classList.remove('on')); plot.firstElementChild?.classList.remove('hovering'); const near = plot.querySelector('.near'); if (near) near.innerHTML = ''; };
  plot.addEventListener('pointerleave', () => { clear(); from = null; });
  plot.addEventListener('pointermove', (e) => {
    const i = at(e);
    clear();
    if (i !== null) {
      const [a, b] = from === null ? [i, i] : [Math.min(from, i), Math.max(from, i)];
      for (let k = a; k <= b; k++) plot.querySelector(`[data-h="${k}"]`)?.classList.add('on');
      plot.firstElementChild.classList.add('hovering');
      showTip(e, geo.hits[i].title, geo.hits[i].items);
    } else if ('near' in (e.target.dataset ?? {})) {
      const box = plot.firstElementChild.getBoundingClientRect(), mx = e.clientX - box.left, my = e.clientY - box.top;
      let best = null, d = 24 * 24;
      for (const p of geo.points) { const q = (p.x - mx) ** 2 + (p.y - my) ** 2; if (q < d) { d = q; best = p; } }
      if (best) { plot.querySelector('.near').innerHTML = `<circle cx="${best.x}" cy="${best.y}" r="7" fill="none" stroke="var(--ink)" stroke-width="2"/>`; showTip(e, best.title, best.items); }
    }
  });
  plot.addEventListener('pointerdown', (e) => { if (onRange && geo.brush && e.button === 0) { from = at(e); if (from !== null && e.pointerType === 'mouse') e.preventDefault(); } });
  plot.addEventListener('pointerup', (e) => {
    const to = at(e);
    if (from !== null && to !== null) { const [a, b] = [Math.min(from, to), Math.max(from, to)]; clear(); onRange(geo.brush, geo.hits[a].from, geo.hits[b].to); }
    from = null;
  });
  el.addEventListener('click', async (e) => {
    const i = at(e), hit = i === null ? null : geo.hits[i];
    if (hit?.pick && onPick) { clear(); return onPick(hit.pick, e.ctrlKey || e.metaKey || e.shiftKey, hit.also); }
    const b = e.target.closest('[data-do]');
    if (!b) return;
    const file = t.title.replace(/[^\p{L}\p{N}]+/gu, '-').slice(0, 60) || 'chart';
    if (b.dataset.do === 'csv') download(`${file}.csv`, toCsv(t.columns, rowsOf(t, c)), 'text/csv');
    if (b.dataset.do === 'png') { const p = picture(t, c, t.w === 12 ? 1100 : 720); download(`${file}.png`, await svgPng(`<g transform="translate(24 24)">${p.body}</g>`, p.W + 48, p.H + 48)); }
    if (b.dataset.do === 'table') {
      const on = b.getAttribute('aria-pressed') !== 'true', table = el.querySelector('.as-table');
      if (on && !table.innerHTML) table.innerHTML = grid(t.columns, rowsOf(t, c).slice(0, 500));
      b.setAttribute('aria-pressed', on); plot.hidden = on; table.hidden = !on; el.querySelector('.legend-box').hidden = on;
    }
  });
  return el;
}

/* ---------- pictures ---------- */
function picture(t, c, W) {
  const title = words(0, 14, clip(t.title, W * .9), 'class="title"');
  if (t.error || isEmpty(t)) return { W, H: 60, body: title + words(0, 44, t.error || 'Nothing matches these filters.') };
  const geo = draw[t.kind](t, W, c);
  let x = 0, y = 32, legend = '';
  for (const [tint, n] of geo.legend || []) { const w = measure(n) + 34; if (x && x + w > W) { x = 0; y += 20; } legend += `<rect x="${x}" y="${y}" width="10" height="10" rx="3" fill="${tint}"/>${words(x + 16, y + 9, n)}`; x += w; }
  const top = legend ? y + 26 : 34;
  return { W, H: top + geo.H + (t.caption ? 28 : 0), body: `${title}${legend}<g transform="translate(0 ${top})">${geo.body}</g>${t.caption ? words(0, top + geo.H + 22, clip(t.caption, W)) : ''}` };
}
async function wholePicture(spec, data, c, chips) {
  const W = 1360, pad = 32, gap = 16, col = (W - pad * 2 - gap * 11) / 12, out = [words(pad, pad + 22, spec.title, 'class="huge"'), words(pad, pad + 46, [`${num(data.shown)} of ${num(data.rows)} rows`, ...chips].join('   '))];
  let y = pad + 66;
  const box = (x, top, w, h) => `<rect x="${x}" y="${top}" width="${w}" height="${h}" rx="14" fill="var(--surface)" stroke="var(--grid)"/>`;
  if (data.kpis.length) {
    const w = (W - pad * 2 - gap * (data.kpis.length - 1)) / data.kpis.length;
    data.kpis.forEach((k, i) => { const x = pad + i * (w + gap); out.push(box(x, y, w, 84), words(x + 18, y + 28, clip(k.label, w - 30)), words(x + 18, y + 62, tidy(k.value, k.unit), 'class="big"')); });
    y += 84 + gap;
  }
  let row = [], used = 0;
  const flush = () => { const h = Math.max(...row.map((r) => r.p.H)) + 36; row.forEach(({ x, w, p }) => out.push(box(x, y, w, h), `<g transform="translate(${x + 18} ${y + 18})">${p.body}</g>`)); y += h + gap; row = []; used = 0; };
  for (const t of data.tiles) {
    if (used + t.w > 12) flush();
    const w = col * t.w + gap * (t.w - 1);
    row.push({ x: pad + used * (col + gap), w, p: picture(t, c, w - 36) }); used += t.w;
  }
  if (row.length) flush();
  return svgPng(out.join(''), W, y + pad - gap, '#f1f5fa');
}

/* ---------- the page ---------- */
const spark = (values) => {
  const known = values.filter((v) => v !== null);
  if (known.length < 3) return '';
  const lo = Math.min(...known), hi = Math.max(...known), d = values.map((v, i) => [i * 120 / (values.length - 1), v]).filter((p) => p[1] !== null).map(([x, v], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${(3 + (1 - (v - lo) / (hi - lo || 1)) * 28).toFixed(1)}`).join('');
  return `<svg class="spark" viewBox="0 0 120 34" preserveAspectRatio="none" aria-hidden="true"><path class="ar" d="${d}L120 34L0 34z"/><path class="ln" d="${d}"/></svg>`;
};
function kpiCard(k) {
  let small = '';
  if (k.value !== null && k.base) {
    const points = k.unit === '%', p = points ? k.value - k.base : (k.value - k.base) / Math.abs(k.base) * 100, flat = Math.abs(p) < .05;
    small = k.against === 'all' && k.adds ? `<span class="delta">${(k.value / k.base * 100).toFixed(1)}% of all</span>`
      : `<span class="delta ${flat ? '' : p > 0 ? 'up' : 'down'}">${flat ? 'No change' : `${icon(p > 0 ? 'rise' : 'fall')}${Math.abs(p) >= 1000 ? 'over 1,000' : Math.abs(p).toFixed(1)}${points ? ' points' : '%'}`}</span><small>${k.against === 'all' ? 'all' : 'before'}: ${esc(tidy(k.base, k.unit))}</small>`;
  }
  return `<div class="kpi still"><span class="kpi-name">${esc(k.label)}</span><span class="kpi-row"><b>${esc(tidy(k.value, k.unit))}</b>${small}</span>${spark(k.line)}</div>`;
}

export async function openStudio(app, lane, ws, here) {
  const path = `/workspaces/${ws.id}/studio`, st = (ws.studio ??= { filters: { dims: {}, ranges: {}, period: '' } });
  let asked = 0, data, c;
  const load = await app.api(path);
  if (!here()) return;
  const { fields, auto, ...spec } = load;
  let isAuto = auto;
  const sizes = { 4: 'Small', 6: 'Half', 8: 'Large', 12: 'Full width' };

  const chips = () => [
    ...Object.entries(st.filters.dims).map(([d, v]) => ({ key: `d:${d}`, text: `${c.label(d)}: ${v.length > 2 ? `${v.length} chosen` : v.map((x) => c.show(d, x)).join(', ')}` })),
    ...Object.entries(st.filters.ranges).map(([k, [a, b]]) => { const n = fields.numbers.find((x) => x.id === k)?.label ?? k; return { key: `r:${k}`, text: `${n}: ${a === null ? `under ${tidy(b)}` : b === null ? `${tidy(a)} and above` : `${tidy(a)} to under ${tidy(b)}`}` }; }),
  ];
  const pick = ([dim, value], many, also) => {
    if (value === null) return;
    const f = st.filters.dims;
    const set = (d, v) => {
      const now = f[d] ?? [], has = now.includes(v), next = many ? (has ? now.filter((x) => x !== v) : [...now, v]) : has && now.length === 1 ? [] : [v];
      if (next.length) f[d] = next; else delete f[d];
    };
    if (also && !many && f[dim]?.length === 1 && f[dim][0] === value && f[also[0]]?.[0] === also[1]) { delete f[dim]; delete f[also[0]]; }
    else if (also && !many) { f[dim] = [value]; f[also[0]] = [also[1]]; } else set(dim, value);
    refresh();
  };
  const range = (col, a, b) => {
    const now = st.filters.ranges[col];
    if ((now && now[0] === a && now[1] === b) || (a === null && b === null)) delete st.filters.ranges[col]; else st.filters.ranges[col] = [a, b];
    refresh();
  };

  lane.innerHTML = `<div class="ov-bar"><div class="grow"><h2></h2><p class="st-sub" role="status"></p></div><div class="st-acts"><button class="btn primary" data-st="add">${icon('plus')}Add chart</button><button class="btn" data-st="setup">${icon('wand')}Rebuild</button><button class="btn" data-st="kpis">${icon('gauge')}Key numbers</button><button class="btn" data-st="png">${icon('image')}Save as image</button></div></div>
    <div class="st-filters"></div><div class="kpis st-kpis"></div><div class="st-board"></div>`;
  const $ = (s, root = lane) => root.querySelector(s);

  function drawFilters() {
    const open = $('.drop[open]')?.dataset.dim, top = $('.drop[open] .drop-list')?.scrollTop, bar_ = $('.st-filters'), f = st.filters;
    const at = document.activeElement, keep = bar_.contains(at) && at.matches('input') ? [at.dataset.dim, at.value] : null;
    bar_.innerHTML = `${fields.periods.length > 1 ? `<div class="seg" role="group" aria-label="Period">${fields.periods.map((p) => `<button data-period="${p.id}" aria-pressed="${p.id === data.period}">${esc(p.label)}</button>`).join('')}</div>` : ''}
      ${fields.dims.slice(0, 10).map((d) => { const on = f.dims[d.id] ?? []; return `<details class="drop" name="st-filter" data-dim="${esc(d.id)}" ${open === d.id ? 'open' : ''}><summary class="${on.length ? 'on' : ''}">${esc(d.label)}${on.length ? `<b>${on.length}</b>` : ''}${icon('chevron')}</summary><div class="drop-list">${d.values.map(([v, n, count]) => `<label><input type="checkbox" data-dim="${esc(d.id)}" value="${esc(v)}" ${on.includes(v) ? 'checked' : ''}><span>${esc(n)}</span><em>${num(count)}</em></label>`).join('')}</div></details>`; }).join('')}
      <div class="st-chips">${chips().map((x) => `<button class="chip" data-drop-filter="${esc(x.key)}" title="Remove this filter">${esc(x.text)}${icon('x')}</button>`).join('')}${chips().length ? '<button class="link" data-st="clear">Clear all</button>' : '<span class="tip-line">Click any part of a chart to filter the rest. Drag across a histogram to pick a range.</span>'}</div>`;
    if (top) $('.drop[open] .drop-list').scrollTop = top;
    if (keep) [...bar_.querySelectorAll('input')].find((x) => x.dataset.dim === keep[0] && x.value === keep[1])?.focus({ preventScroll: true });
  }
  const tools = (t) => `<button class="icon-btn" data-edit="${esc(t.id)}" title="Change this chart" aria-label="Change ${esc(t.title)}">${icon('edit')}</button>`;
  function drawAll(first) {
    c = context(fields, st.filters);
    $('h2').textContent = spec.title;
    const span = data.from ? `${moment(data.from, 'day')} to ${moment(data.to, 'day')}. ` : '';
    $('.st-sub').textContent = `${span}${chips().length ? `${num(data.shown)} of ${plural(data.rows, 'row')} match the filters.` : `${plural(data.shown, 'row')}.`}${fields.partial ? ' Only part of the file was copied, so totals are incomplete.' : ''}`;
    drawFilters();
    $('.st-kpis').hidden = !data.kpis.length;
    $('.st-kpis').innerHTML = data.kpis.map(kpiCard).join('');
    const cards = data.tiles.map((t) => { const el = tileCard(t, c, { onPick: pick, onRange: range, tools: tools(t) }); movable(el, t.id); if (!first) el.classList.remove('draw'); return el; });
    $('.st-board').replaceChildren(...cards);
    if (!cards.length) $('.st-board').innerHTML = `<p class="tile-none">No charts yet. Add one, or rebuild the dashboard.</p>`;
    if (first) [...lane.querySelectorAll('.kpi,.tile')].forEach((x, i) => x.style.setProperty('--n', Math.min(i, 9)));
    lane.classList.toggle('enter', Boolean(first));
    lane.removeAttribute('aria-busy');
  }
  const refresh = app.guard(async (first) => {
    const mine = ++asked;
    hideTip();
    lane.setAttribute('aria-busy', 'true');
    try {
      const got = await app.api(`${path}/data`, { method: 'POST', json: { tiles: spec.tiles, kpis: spec.kpis, filters: st.filters } });
      if (here() && mine === asked) { data = got; st.filters.period = got.period; const y = lane.parentElement.scrollTop; drawAll(first === true); lane.parentElement.scrollTop = y; }
    } finally { if (mine === asked) lane.removeAttribute('aria-busy'); }
  });
  async function keep(change) {
    Object.assign(spec, await app.api(path, { method: 'PUT', json: { ...spec, ...change } }));
    isAuto = false;
    await refresh();
  }
  const shift = (id, to) => { const list = [...spec.tiles], at = list.findIndex((t) => t.id === id), [t] = list.splice(at, 1); list.splice(to, 0, t); return keep({ tiles: list }); };
  function movable(el, id) {
    const head = $('.chart-head', el);
    head.draggable = true; head.title = 'Drag to move';
    head.ondragstart = (e) => { e.dataTransfer.setData('text/tile', id); e.dataTransfer.effectAllowed = 'move'; setTimeout(() => el.classList.add('moving')); };
    head.ondragend = () => { el.classList.remove('moving'); lane.querySelectorAll('.over').forEach((x) => x.classList.remove('over')); };
    el.ondragover = (e) => { if (e.dataTransfer.types.includes('text/tile')) { e.preventDefault(); el.classList.add('over'); } };
    el.ondragleave = () => el.classList.remove('over');
    el.ondrop = app.guard(async (e) => { const from = e.dataTransfer.getData('text/tile'); if (!from) return; e.preventDefault(); if (from !== id) await shift(from, spec.tiles.findIndex((t) => t.id === id)); });
  }

  /* ---------- choosing a calculation ---------- */
  const options = (list, at) => list.map(([id, name]) => `<option value="${esc(id)}" ${id === at ? 'selected' : ''}>${esc(name)}</option>`).join('');
  const nums = fields.numbers.map((n) => [n.id, n.label]), dims = fields.dims.map((d) => [d.id, d.label]);
  const CALC = [['rows', `Count of ${fields.count.toLowerCase()}`], ...(nums.length ? [['sum', 'Total'], ['avg', 'Average'], ['median', 'Median'], ['max', 'Highest'], ['min', 'Lowest']] : []), ...(fields.flags.length ? [['share', 'Share (%)']] : []), ...(nums.length > 1 ? [['ratio', 'Ratio of two numbers'], ['pct', 'One number as % of another']] : [])];
  function measureFields(key, adding) {
    const [calc, a, b] = String(key || 'rows').split(':'), list = adding ? CALC.filter((x) => ['rows', 'sum'].includes(x[0])) : CALC, at = list.some((x) => x[0] === calc) ? calc : 'rows';
    return `<span class="st-measure"><label>Show<select data-m="calc">${options(list, at)}</select></label>${at === 'rows' ? '' : `<label>${at === 'share' ? 'Of' : 'Of'}<select data-m="a">${options(at === 'share' ? fields.flags.map((x) => [x.id.slice(6), x.label]) : nums, a)}</select></label>`}${at === 'ratio' || at === 'pct' ? `<label>${at === 'pct' ? 'As % of' : 'To'}<select data-m="b">${options(nums, b && b !== a ? b : nums.find((n) => n[0] !== (a || nums[0][0]))[0])}</select></label>` : ''}</span>`;
  }
  const readMeasure = (root) => { const g = (k) => $(`[data-m="${k}"]`, root)?.value; return g('calc') === 'rows' ? 'rows' : [g('calc'), g('a'), g('b')].filter(Boolean).join(':'); };

  /* ---------- add or change a chart, with a live preview ---------- */
  function editTile(id) {
    const old = spec.tiles.find((t) => t.id === id), at = spec.tiles.indexOf(old), first = dims[0]?.[0], second = dims[1]?.[0], number = nums[0]?.[0];
    const usable = Object.keys(KINDS).filter((k) => ({ bar: first, donut: first, hist: number, box: number && first, scatter: nums.length > 1, stacked: second, heat: second, radar: nums.length > 2, meters: first, table: number && fields.named, trend: fields.date })[k]);
    let t = old ? { ...old } : { kind: usable[0], w: 6 }, turn = 0, timer;
    const base = data.tiles.find((x) => x.id === t.id)?.title;
    const want = () => ({ measure: 'rows', by: first, by2: dims.find((d) => d[0] !== (t.by ?? first))?.[0], col: number, x: number, y: nums.find((n) => n[0] !== (t.x ?? number))?.[0], cols: nums.slice(0, Math.min(6, nums.length)).map((n) => n[0]) });
    const sel = (key, name, list, none) => `<label>${name}<select data-k="${key}">${none ? `<option value="">${none}</option>` : ''}${options(list, t[key])}</select></label>`;
    const parts = { bar: ['measure', 'by'], donut: ['measure', 'by'], hist: ['col'], box: ['col', 'by'], scatter: ['x', 'y', 'color'], stacked: ['by', 'by2'], heat: ['measure', 'by', 'by2'], radar: ['cols'], meters: [], table: ['col', 'order'], trend: ['measure', 'by'] };
    const optional = (k) => k === 'color' || k === 'order' || (k === 'by' && t.kind === 'trend');
    function form() {
      const w = want();
      for (const k of parts[t.kind]) if (!t[k] && !optional(k)) t[k] = w[k];
      if (t.by2 && t.by2 === t.by) t.by2 = dims.find((d) => d[0] !== t.by)[0];
      if (t.kind === 'scatter' && t.x === t.y) t.y = nums.find((n) => n[0] !== t.x)[0];
      return parts[t.kind].map((k) => ({
        measure: () => measureFields(t.measure, t.kind === 'donut'), by: () => sel('by', { trend: 'Split by', stacked: 'One bar for each', heat: 'Rows' }[t.kind] ?? 'For each', dims, t.kind === 'trend' && 'Nothing'),
        by2: () => sel('by2', t.kind === 'heat' ? 'Columns' : 'Divided by', dims), col: () => sel('col', 'Number', nums), x: () => sel('x', 'Across', nums), y: () => sel('y', 'Up', nums), color: () => sel('color', 'Colour by', dims, 'Nothing'),
        order: () => `<label>Order<select data-k="order">${options([['desc', 'Highest first'], ['asc', 'Lowest first']], t.order ?? 'desc')}</select></label>`,
        cols: () => `<fieldset><legend>Numbers on one scale (3 to 8)</legend>${nums.map(([v, n]) => `<label class="tick"><input type="checkbox" data-col value="${esc(v)}" ${t.cols.includes(v) ? 'checked' : ''}><span>${esc(n)}</span></label>`).join('')}</fieldset>`,
      })[k]()).join('');
    }
    app.openDialog(`${app.dlgHead(old ? 'Change chart' : 'Add a chart')}<form class="st-edit"><div><div class="st-kinds" role="group" aria-label="Kind of chart">${usable.map((k) => `<button type="button" data-kind="${k}" title="${KINDS[k][1]}">${glyph(k)}${KINDS[k][0]}</button>`).join('')}</div>
      <div class="st-fields"></div><label>Title<input class="field" data-title maxlength="120" placeholder="Made for you if left empty" value="${esc(old?.title ?? '')}"></label>
      <label>Width<select data-w>${options(Object.entries(sizes), String(t.w))}</select></label></div><div class="st-preview" aria-live="polite"></div>
      <div class="dlg-foot">${old ? `<button type="button" class="btn" data-go="remove">${icon('trash')}Remove</button><button type="button" class="btn" data-go="earlier" ${at ? '' : 'disabled'}>Move earlier</button><button type="button" class="btn" data-go="later" ${at < spec.tiles.length - 1 ? '' : 'disabled'}>Move later</button>` : ''}<span class="grow"></span><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">${old ? 'Save' : 'Add to dashboard'}</button></div></form>`, true);
    const dlg = app.dialog, box = $('.st-preview', dlg), save = $('.btn.primary', dlg);
    const show = () => { clearTimeout(timer); timer = setTimeout(preview, 150); };
    async function preview() {
      const mine = ++turn;
      if (!dlg.contains(box)) return;
      let got;
      try { got = (await app.api(`${path}/data`, { method: 'POST', json: { tiles: [t], kpis: [], filters: st.filters } })).tiles[0]; } catch (e) { got = { ...t, title: 'Chart', error: e.message }; }
      if (mine !== turn || !dlg.contains(box)) return;
      save.disabled = Boolean(got.error);
      box.replaceChildren(tileCard({ ...got, w: 12 }, c));
    }
    const redraw = () => { $('.st-fields', dlg).innerHTML = form(); dlg.querySelectorAll('[data-kind]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.kind === t.kind)); if (t.kind === 'donut') t.measure = readMeasure(dlg); show(); };
    dlg.querySelectorAll('[data-kind]').forEach((b) => { b.onclick = () => { t = { ...t, kind: b.dataset.kind }; redraw(); }; });
    $('form', dlg).onchange = (e) => {
      const el = e.target, k = el.dataset.k;
      if (el.dataset.m) { t.measure = readMeasure(dlg); $('.st-measure', dlg).outerHTML = measureFields(t.measure, t.kind === 'donut'); t.measure = readMeasure(dlg); $(`[data-m="${el.dataset.m}"]`, dlg)?.focus(); }
      else if (k) { if (el.value) t[k] = el.value; else delete t[k]; $('.st-fields', dlg).innerHTML = form(); $(`[data-k="${k}"]`, dlg)?.focus(); }
      else if ('col' in el.dataset) t.cols = [...dlg.querySelectorAll('[data-col]:checked')].map((x) => x.value);
      else if ('w' in el.dataset) { t.w = +el.value; return; } else return;
      show();
    };
    $('[data-title]', dlg).oninput = (e) => { t.title = e.target.value; $('.st-preview h3', dlg)?.replaceChildren(e.target.value || base || 'Title made for you'); };
    $('form', dlg).onsubmit = app.guard(async (e) => {
      e.preventDefault();
      const clean = Object.fromEntries(['id', 'kind', 'w', 'title', ...parts[t.kind]].filter((k) => t[k]).map((k) => [k, t[k]]));
      await keep({ tiles: old ? spec.tiles.map((x) => (x.id === id ? clean : x)) : [...spec.tiles, clean] });
      dlg.close();
      if (!old) $('.tile:last-child')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
    dlg.querySelectorAll('[data-go]').forEach((b) => { b.onclick = app.guard(async () => { dlg.close(); if (b.dataset.go === 'remove') await keep({ tiles: spec.tiles.filter((x) => x.id !== id) }); else await shift(id, at + (b.dataset.go === 'later' ? 1 : -1)); }); });
    redraw();
  }

  /* ---------- headline numbers ---------- */
  function editKpis() {
    let list = [...spec.kpis];
    const names = Object.fromEntries(data.kpis.map((k) => [k.id, k.label]));
    app.openDialog(`${app.dlgHead('Key numbers')}<p>The numbers across the top of the dashboard, up to eight.</p><form><label>Dashboard title<input class="field" data-title maxlength="120" value="${esc(spec.title)}"></label><ul class="st-list"></ul><div class="st-add">${measureFields('rows')}<button type="button" class="btn small" data-more>${icon('plus')}Add</button></div><p class="hint" role="status"></p>
      <div class="dlg-foot"><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">Save</button></div></form>`);
    const dlg = app.dialog, status = $('.hint', dlg);
    const paint = () => { $('.st-list', dlg).innerHTML = list.map((k, i) => `<li><span class="grow">${esc(names[k] ?? k)}</span><button type="button" class="icon-btn" data-cut="${i}" aria-label="Remove ${esc(names[k] ?? k)}" title="Remove">${icon('x')}</button></li>`).join(''); };
    $('form', dlg).onchange = (e) => { if (e.target.dataset.m) { const k = e.target.dataset.m; $('.st-measure', dlg).outerHTML = measureFields(readMeasure(dlg)); $(`[data-m="${k}"]`, dlg)?.focus(); } };
    $('.st-list', dlg).onclick = (e) => { const b = e.target.closest('[data-cut]'); if (b) { list.splice(+b.dataset.cut, 1); paint(); } };
    $('[data-more]', dlg).onclick = app.guard(async () => {
      const key = readMeasure(dlg);
      if (list.includes(key)) { status.textContent = 'That number is already there.'; return; }
      if (list.length >= 8) { status.textContent = 'Eight is the most. Remove one first.'; return; }
      const [k] = (await app.api(`${path}/data`, { method: 'POST', json: { tiles: [], kpis: [key], filters: st.filters } })).kpis;
      if (!k) { status.textContent = 'Choose two different numbers.'; return; }
      status.textContent = ''; names[key] = k.label; list.push(key); paint();
    });
    $('form', dlg).onsubmit = app.guard(async (e) => { e.preventDefault(); await keep({ kpis: list, title: $('[data-title]', dlg).value }); dlg.close(); });
    paint();
  }

  /* ---------- build it again around another number ---------- */
  function setup() {
    const kpi = spec.kpis.find((k) => k.includes(':')) ?? 'rows', by = spec.tiles.find((t) => t.by)?.by;
    app.openDialog(`${app.dlgHead('Rebuild the dashboard')}<p>Choose what matters most, and a full set of charts is made around it.</p><form>${measureFields(kpi)}${dims.length ? `<label>Compared by<select data-by>${options(dims, by)}</select></label>` : ''}
      ${isAuto ? '' : '<p class="hint">This replaces the charts you have now, including your own changes.</p>'}<div class="dlg-foot"><button type="button" class="btn" data-act="close">Cancel</button><button class="btn primary">${icon('spark')}Build it</button></div></form>`);
    const dlg = app.dialog;
    $('form', dlg).onchange = (e) => { if (e.target.dataset.m) { const k = e.target.dataset.m; $('.st-measure', dlg).outerHTML = measureFields(readMeasure(dlg)); $(`[data-m="${k}"]`, dlg)?.focus(); } };
    $('form', dlg).onsubmit = app.guard(async (e) => {
      e.preventDefault();
      const { fields: _f, auto: _a, ...next } = await app.api(`${path}?${new URLSearchParams({ measure: readMeasure(dlg), by: $('[data-by]', dlg)?.value ?? '' })}`);
      dlg.close();
      st.filters = { dims: {}, ranges: {}, period: st.filters.period };
      await keep({ ...next, title: spec.title });
    });
  }

  lane.addEventListener('click', app.guard(async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    const d = b.dataset;
    if (d.period) { st.filters.period = d.period; await refresh(); }
    else if (d.edit) editTile(d.edit);
    else if (d.dropFilter) { delete st.filters[d.dropFilter[0] === 'd' ? 'dims' : 'ranges'][d.dropFilter.slice(2)]; await refresh(); }
    else if (d.st === 'clear') { st.filters.dims = {}; st.filters.ranges = {}; await refresh(); }
    else if (d.st === 'add') editTile();
    else if (d.st === 'kpis') editKpis();
    else if (d.st === 'setup') setup();
    else if (d.st === 'png') { b.disabled = true; try { download(`${spec.title.replace(/[^\p{L}\p{N}]+/gu, '-')}.png`, await wholePicture(spec, data, c, chips().map((x) => x.text))); app.toast('Image saved'); } finally { b.disabled = false; } }
  }));
  lane.addEventListener('change', (e) => { const { dim } = e.target.dataset; if (dim && e.target.type === 'checkbox') pick([dim, e.target.value], true); });
  lane.addEventListener('focusout', (e) => { const d = e.target.closest?.('.drop'); if (d && e.relatedTarget && !d.contains(e.relatedTarget)) d.open = false; });
  lane.addEventListener('pointerdown', (e) => { const d = $('.drop[open]'); if (d && !d.contains(e.target)) d.open = false; });
  lane.addEventListener('keydown', (e) => { const d = $('.drop[open]'); if (e.key === 'Escape' && d) { d.open = false; $('summary', d).focus(); } });
  await refresh(true);
  if (!data && here()) throw new Error('The charts could not be made.');
}
