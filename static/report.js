import { esc, grid, highlight, markdown } from './util.js';
import { chartParts, LIGHT } from './charts.js';

/* A report is one HTML file with everything inside: no scripts, no links to this app. */
const VARS = Object.entries(LIGHT).map(([k, v]) => `${k}:${v}`).join(';');
const CSS = `:root{color-scheme:light;${VARS}}
*{box-sizing:border-box}body{margin:0;font:16px/1.6 "Instrument Sans",system-ui,"Segoe UI",sans-serif;color:var(--ink);background:#fff}
main{max-width:860px;margin:0 auto;padding:56px 32px 72px}header{margin-bottom:40px;padding-bottom:24px;border-bottom:1px solid #d9e1e7}
h1{margin:0;font-size:34px;line-height:1.15;letter-spacing:-.02em;font-weight:600}header p{margin:10px 0 0;color:var(--ink-2)}
section+section{margin-top:52px;padding-top:40px;border-top:1px solid #d9e1e7}h2{margin:0 0 14px;font-size:22px;line-height:1.3;font-weight:600;letter-spacing:-.01em}
h3{font-size:17px;font-weight:600;margin:1.4em 0 .4em}p{margin:.7em 0}ul,ol{padding-left:1.3em}
figure{margin:26px 0;padding:18px 20px 14px;border:1px solid #d9e1e7;border-radius:12px;break-inside:avoid}figcaption{font-weight:600;margin-bottom:8px}
svg{display:block;width:100%;height:auto;overflow:visible}svg text{font:12px "Instrument Sans",system-ui,sans-serif;fill:var(--ink-2)}svg text.val{fill:var(--ink);font-weight:600}.hit{fill:none}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;margin-bottom:8px;font-size:13px;color:var(--ink-2)}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.board{display:grid;grid-template-columns:1fr 1fr;gap:18px}.board figure{margin:0}.board .wide{grid-column:1/-1}main.is-board{max-width:1180px}
table{border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}th,td{padding:6px 16px 6px 0;text-align:left;border-bottom:1px solid #d9e1e7}th{color:var(--ink-2);font-weight:600}.num{text-align:right}
.metrics{display:flex;flex-wrap:wrap;gap:12px 36px}.metrics b{display:block;font-size:30px;line-height:1.2;font-weight:600;letter-spacing:-.02em}.metrics span{color:var(--ink-2);font-size:14px}
details{margin-top:18px}summary{cursor:pointer;color:var(--ink-2)}pre{margin:8px 0 18px;padding:14px;border:1px solid #d9e1e7;border-radius:8px;background:#f5f8fa;font:12.5px/1.6 Consolas,ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.k{color:#1f63b5;font-weight:600}.s{color:#006c10}.c{color:#647280}.d{color:#a8481a}.null{color:#647280}
@media(max-width:700px){.board{grid-template-columns:1fr}main{padding:28px 18px}}@media print{main{padding:0;max-width:none!important}@page{margin:16mm}h2,figcaption,summary,details>p{break-after:avoid}summary{list-style:none}}`;

let fontData;
export async function font() {
  fontData ??= fetch('/static/fonts/instrument-sans-latin-wght-normal.woff2').then((r) => r.blob()).then((b) => new Promise((done) => {
    const f = new FileReader();
    f.onload = () => done(f.result);
    f.readAsDataURL(b);
  })).catch(() => '');
  const url = await fontData;
  return url ? `@font-face{font-family:"Instrument Sans";src:url(${url}) format("woff2");font-weight:400 700}` : '';
}

const figure = (title, body, wide) => `<figure class="${wide ? 'wide' : ''}"><figcaption>${esc(title)}</figcaption>${body}</figure>`;
function chartFigure(chart, title, wide, width) {
  const { svg, legend } = chartParts(chart, width);
  return figure(title, legend + svg, wide);
}

export function metrics(view) {
  const say = (v) => (typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: Math.abs(v) >= 1000 ? 0 : 2 }) : String(v ?? 'none'));
  const name = (c) => { const t = c.replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };
  return `<div class="metrics">${view.columns.map((c, i) => `<div><b>${esc(say(view.rows[0][i]))}</b><span>${esc(name(c))}</span></div>`).join('')}</div>`;
}
export const isMetrics = (view) => view.rows?.length === 1 && view.columns.length <= 6;

export async function report({ title, turns, cards, code, open }) {
  let body;
  if (cards) {
    body = `<div class="board">${cards.map((c) => (c.view.chart ? chartFigure(c.view.chart, c.title, c.wide, c.wide ? 1080 : 510)
      : figure(c.title, isMetrics(c.view) ? metrics(c.view) : `<div>${grid(c.view.columns, c.view.rows.slice(0, 30))}</div>`, c.wide))).join('')}</div>`;
  } else {
    body = turns.map((t) => {
      const steps = t.steps.filter((s) => s.ok && (s.args.sql || s.args.code));
      return `<section>${turns.length === 1 && t.question === title ? '' : `<h2>${esc(t.question)}</h2>`}${markdown(t.answer)}${t.steps.filter((s) => s.ok && s.view.chart).map((s) => chartFigure(s.view.chart, s.view.chart.title, true, 760)).join('')}
        ${code && steps.length ? `<details${open ? ' open' : ''}><summary>How it was worked out</summary>${steps.map((s) => `<p>${esc(s.args.purpose ?? '')}</p><pre>${highlight(String(s.args.sql ?? s.args.code), s.args.sql ? 'sql' : 'python')}</pre>`).join('')}</details>` : ''}</section>`;
    }).join('');
  }
  const day = new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';font-src data:;img-src data:"><title>${esc(title)}</title><style>${await font()}${CSS}</style></head>
<body><main class="${cards ? 'is-board' : ''}"><header><h1>${esc(title)}</h1><p>${day}</p></header>${body}</main></body></html>`;
}
