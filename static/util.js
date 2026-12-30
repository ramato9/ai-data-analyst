export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const PATHS = {
  plus: 'M12 5v14M5 12h14', edit: 'M4 20l1-4.5L16 4.5l3.5 3.5-11 11zM13.5 7l3.5 3.5', chevron: 'm9 6 6 6-6 6', x: 'M6 6l12 12M18 6 6 18', send: 'M12 19V5M6 11l6-6 6 6',
  stop: 'M7 7h10v10H7z', menu: 'M4 7h16M4 12h16M4 17h16', more: 'M5 12h.01M12 12h.01M19 12h.01',
  table: 'M4 5h16v14H4zM4 10h16M10 10v9', db: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  code: 'm8 7-5 5 5 5M16 7l5 5-5 5', chart: 'M5 20V11M12 20V4M19 20v-6', plan: 'M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01',
  check: 'm5 12.5 4.5 4.5L19 7.5', alert: 'M12 8v5M12 16.5h.01M12 3 2.5 20h19z', loop: 'M20 11a8 8 0 0 0-14-4L4 9M4 4v5h5M4 13a8 8 0 0 0 14 4l2-2M20 20v-5h-5',
  copy: 'M9 9h11v11H9zM5 15H4V4h11v1', down: 'M12 4v11M7 11l5 5 5-5M5 20h14', image: 'M4 5h16v14H4zM4 16l5-5 4 4 2-2 5 5M15 9h.01',
  upload: 'M12 16V5M7 9l5-5 5 5M5 20h14', sun: 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5',
  moon: 'M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z', trash: 'M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13', pin: 'M8.5 4h7l-1 6.5 3 3h-11l3-3zM12 13.5V20', share: 'M12 15V4M8 7.5 12 3.5l4 4M6 11H5v9h14v-9h-1', mail: 'M3.5 6h17v12.5h-17zM4 6.5l8 6.5 8-6.5',
  eye: 'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z', hide: 'M4 4l16 16M9.5 5.8A9 9 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-3 3.7M6.200 7.500A17 17 0 0 0 2.500 12S6 18.500 12 18.500a9 9 0 0 0 4-.9', move: 'M12 3v18M3 12h18M9.500 5.500 12 3l2.500 2.500M9.500 18.500 12 21l2.500-2.500M5.500 9.500 3 12l2.500 2.500M18.500 9.500 21 12l-2.500 2.500', palette: 'M12 3a9 9 0 1 0 0 18c1.500 0 2-1 1.500-2.200-.6-1.500.3-2.800 2-2.800H18a3 3 0 0 0 3-3c0-5.500-4-10-9-10zM7.500 11.500h.01M10.500 7.500h.01M15 8h.01', undo: 'M9 6 4.500 10.500 9 15M5 10.500h9a5 5 0 0 1 0 10h-3', left: 'M19 12H5M11 6l-6 6 6 6', right: 'M5 12h14M13 6l6 6-6 6', wider: 'M3 12h18M7 8l-4 4 4 4M17 8l4 4-4 4', narrower: 'M2 12h7M22 12h-7M6 8.500 9.500 12 6 15.500M18 8.500 14.500 12l3.500 3.500', taller: 'M12 3v18M8 7l4-4 4 4M8 17l4 4 4-4', shorter: 'M12 2v7M12 22v-7M8.500 6 12 9.500 15.500 6M8.500 18l3.500-3.500 3.500 3.500',
  link: 'M10 14a4 4 0 0 0 6 .4l3-3a4 4 0 0 0-5.700-5.700l-1.300 1.300M14 10a4 4 0 0 0-6-.4l-3 3a4 4 0 0 0 5.700 5.700l1.300-1.300', gauge2: 'M4 19h16M6 15l4-5 3 3 5-7', keepq: 'M6 4h12v16l-6-4-6 4z',
  wand: 'M4 20 15 9M13 7l4 4M17 3v4M15 5h4M20 12v3M18.5 13.5h3M8 4v3M6.5 5.5h3', chat: 'M4 5h16v11H11l-4.5 4V16H4z', swap: 'M4 8h15l-4-4M20 16H5l4 4', rise: 'M4 17l6-6 4 4 6-8M14 7h6v6', fall: 'M4 7l6 6 4-4 6 8M14 17h6v-6', peak: 'M3 19 9 9l4 6 3-5 5 9z', share_of: 'M12 3v9l7.5 4.5M12 3a9 9 0 1 0 7.5 13.5A9 9 0 0 0 12 3z', gauge: 'M4 5h7v5H4zM13 5h7v9h-7zM4 12h7v7H4zM13 16h7v3h-7z', search: 'M11 4.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM16 16l4.5 4.5', spark: 'M12 3.5l2 6.5 6.5 2-6.5 2-2 6.5-2-6.5-6.5-2 6.5-2z', expand: 'M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5', formula: 'M17 5H7l6 7-6 7h10', broom: 'M4 12a8 8 0 1 0 3-6.2M4 4v4h4',
};
export const icon = (n) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[n]}"/></svg>`;

export const num = (n) => Number(n).toLocaleString('en-US');
export const plural = (n, one, many = one + 's') => `${num(n)} ${n === 1 ? one : many}`;
export function duration(ms) {
  const s = ms / 1000;
  return s < 10 ? `${s.toFixed(1)} s` : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

/* ---------- table ---------- */
export function cell(v) {
  if (v === null || v === undefined) return '<span class="null">empty</span>';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : String(+v.toFixed(4));
  return esc(v);
}
export function grid(columns, rows) {
  const isNum = columns.map((_, i) => rows.some((r) => typeof r[i] === 'number') && rows.every((r) => r[i] === null || typeof r[i] === 'number'));
  const cls = (i) => (isNum[i] ? ' class="num"' : '');
  return `<div class="grid" tabindex="0"><table><thead><tr>${columns.map((c, i) => `<th${cls(i)}>${esc(c)}</th>`).join('')}</tr></thead><tbody>${
    rows.map((r) => `<tr>${r.map((v, i) => `<td${cls(i)}>${cell(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}
export function toCsv(columns, rows) {
  // A leading = + - @ in text would run as a formula in Excel.
  const q = (v) => {
    if (v === null || v === undefined) return '';
    let s = String(v);
    if (typeof v === 'string' && /^[=+\-@\t\r]/.test(s)) s = "'" + s;
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return '\ufeff' + [columns, ...rows].map((r) => r.map(q).join(',')).join('\r\n');
}
export function download(name, content, type) {
  const url = content instanceof Blob ? URL.createObjectURL(content) : URL.createObjectURL(new Blob([content], { type }));
  const a = Object.assign(document.createElement('a'), { href: url, download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

/* ---------- code colouring ---------- */
const SQL_WORDS = 'select|from|where|group|by|order|limit|join|left|right|inner|full|outer|cross|on|using|as|with|and|or|not|in|is|null|case|when|then|else|end|distinct|having|union|all|between|like|ilike|over|partition|desc|asc|filter|cast|interval|qualify|sample|exists|true|false|rows|range|preceding|following|current|row|nulls|last|first';
const PY_WORDS = 'import|from|as|def|return|if|elif|else|for|while|in|not|and|or|is|None|True|False|lambda|with|try|except|finally|raise|class|pass|break|continue|yield|print';
export function highlight(source, lang) {
  const comment = lang === 'sql' ? '--[^\\n]*|/\\*[\\s\\S]*?\\*/' : '#[^\\n]*';
  const string = lang === 'sql' ? "'(?:[^']|'')*'" : `"""[\\s\\S]*?"""|'''[\\s\\S]*?'''|"(?:\\\\.|[^"\\\\\\n])*"|'(?:\\\\.|[^'\\\\\\n])*'`;
  const re = new RegExp(`(${comment})|(${string})|\\b(${lang === 'sql' ? SQL_WORDS : PY_WORDS})\\b|\\b(\\d+(?:\\.\\d+)?)\\b`, lang === 'sql' ? 'gi' : 'g');
  let out = '', at = 0;
  for (const m of source.matchAll(re)) {
    out += esc(source.slice(at, m.index));
    out += `<span class="${m[1] ? 'c' : m[2] ? 's' : m[3] ? 'k' : 'd'}">${esc(m[0])}</span>`;
    at = m.index + m[0].length;
  }
  return out + esc(source.slice(at));
}

/* ---------- small, safe Markdown: everything is escaped first ---------- */
function inline(text) {
  const codes = [];
  return esc(text)
    .replace(/`([^`]+)`/g, (_, c) => `\u0001${codes.push(c) - 1}\u0001`)
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1') // no links or images from model output
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[\s(])\*([^*\s][^*]*)\*(?=[\s).,;:!?]|$)/g, '$1<em>$2</em>')
    .replace(/\u0001(\d+)\u0001/g, (_, i) => `<code>${codes[i]}</code>`);
}
export function markdown(src) {
  const lines = src.replace(/\r/g, '').split('\n');
  const out = [];
  const splitRow = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    let m;
    if (!line.trim()) continue;
    if (line.startsWith('```')) {
      const body = [];
      while (++i < lines.length && !lines[i].startsWith('```')) body.push(lines[i]);
      out.push(`<div class="code"><pre>${esc(body.join('\n'))}</pre></div>`);
    } else if ((m = line.match(/^(#{1,4})\s+(.*)/))) {
      out.push(`<h3>${inline(m[2])}</h3>`);
    } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      continue;
    } else if (line.includes('|') && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] ?? '')) {
      const head = splitRow(line), rows = [];
      i++;
      while (lines[i + 1]?.includes('|')) rows.push(splitRow(lines[++i]));
      const isNum = head.map((_, c) => rows.length && rows.every((r) => /^[*\s]*[-+−]?[$€£]?\d[\d.,\s]*(%|[kKMB]|\s?\w{1,5})?[*\s]*$/.test(r[c] ?? '')));
      const cls = (c) => (isNum[c] ? ' class="num"' : '');
      out.push(`<div class="tw"><table><thead><tr>${head.map((h, c) => `<th${cls(c)}>${inline(h)}</th>`).join('')}</tr></thead><tbody>${
        rows.map((r) => `<tr>${head.map((_, c) => `<td${cls(c)}>${inline(r[c] ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
    } else if ((m = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+/))) {
      const tag = m[1] ? 'ol' : 'ul', items = [];
      for (; i < lines.length; i++) {
        const li = lines[i].match(/^(\s*)(?:[-*•]|\d+[.)])\s+(.*)/);
        if (li) items.push(li[2]);
        else if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && items.length) items[items.length - 1] += ' ' + lines[i].trim();
        else if (lines[i].trim() || !/^\s*(?:[-*•]|\d+[.)])\s+/.test(lines[i + 1] ?? '')) break;
      }
      i--;
      out.push(`<${tag}>${items.map((t) => `<li>${inline(t)}</li>`).join('')}</${tag}>`);
    } else if (line.startsWith('>')) {
      out.push(`<blockquote>${inline(line.replace(/^>\s?/, ''))}</blockquote>`);
    } else {
      const para = [line];
      while (lines[i + 1]?.trim() && !/^(\s*([-*•]|\d+[.)])\s|#{1,4}\s|```|>|\|)/.test(lines[i + 1])) para.push(lines[++i]);
      out.push(`<p>${inline(para.join(' '))}</p>`);
    }
  }
  return out.join('');
}
