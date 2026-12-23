/* The look of a built dashboard: colours, fonts and background. Every palette was checked for colour blindness,
   once on a light card and once on a dark one. */
export const PALETTES = {
  standard: ['Standard', ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'], ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']],
  ocean: ['Ocean', ['#0078a3', '#31bba3', '#464bc6', '#b47e09', '#a91b14', '#01b856', '#b935a2', '#dd8952'], ['#007aa6', '#15aa9c', '#6c83d9', '#af8223', '#ab422e', '#2dab69', '#994196', '#c37019']],
  sunset: ['Sunset', ['#e98972', '#8d3381', '#a97303', '#5540b1', '#ec4551', '#34b9bb', '#34722a', '#61a1e2'], ['#9f4c20', '#c44db7', '#b47f1b', '#8e82e1', '#ec3f4f', '#0aa8b2', '#22770f', '#1274ea']],
  forest: ['Forest', ['#178043', '#db9e2e', '#2db6dc', '#933e12', '#90a73e', '#7f50c1', '#34c1af', '#ae1062'], ['#367536', '#bd8712', '#00a4ca', '#b53415', '#999630', '#7a55b7', '#00a9a2', '#a0406e']],
  berry: ['Berry', ['#ca79a2', '#5744bb', '#54addf', '#c5312f', '#25bfc1', '#905c05', '#6cb75b', '#cd69ec'], ['#9d3581', '#7b5ae3', '#2d9bc3', '#ad3c3c', '#15a497', '#8f5e00', '#51a664', '#845599']],
};
export const FONTS = {
  app: ['Instrument Sans', '"Instrument Sans",system-ui,"Segoe UI",sans-serif'], segoe: ['Segoe UI', '"Segoe UI",system-ui,sans-serif'], arial: ['Arial', 'Arial,Helvetica,sans-serif'],
  verdana: ['Verdana', 'Verdana,Geneva,sans-serif'], trebuchet: ['Trebuchet MS', '"Trebuchet MS",Tahoma,sans-serif'], bahnschrift: ['Bahnschrift', 'Bahnschrift,"DIN Alternate","Arial Narrow",sans-serif'],
  georgia: ['Georgia', 'Georgia,"Times New Roman",serif'], times: ['Times New Roman', '"Times New Roman",Times,serif'], palatino: ['Palatino', '"Palatino Linotype",Palatino,"Book Antiqua",serif'], consolas: ['Consolas', 'Consolas,Menlo,"Courier New",monospace'],
};
const LIGHT = { 'color-scheme': 'light', '--page': '#f1f5fa', '--surface': '#fff', '--sunken': '#f5f8fc', '--hover': '#e6edf5', '--ink': '#0f1c2b', '--ink-2': '#4b5b6b', '--ink-3': '#5b6b7b', '--line': '#dde5ee', '--line-strong': '#b6c4d2', '--brand': '#1a5fd0', '--brand-2': '#1450b4', '--brand-ink': '#fff', '--focus': '#257de0', '--sql': '#1f63b5', '--sql-bg': '#e4effb', '--chart': '#a8481a', '--chart-bg': '#fdebe1', '--grid': '#e7e7e7', '--axis': '#c2c2c2', '--shadow': '0 1px 2px rgb(15 40 70/.05),0 6px 20px rgb(15 40 70/.06)' };
const DARK = { 'color-scheme': 'dark', '--page': '#0b1118', '--surface': '#151d27', '--sunken': '#111922', '--hover': '#212c39', '--ink': '#edf2f7', '--ink-2': '#a9b7c5', '--ink-3': '#8e9dac', '--line': '#253140', '--line-strong': '#43525f', '--brand': '#5aa2f7', '--brand-2': '#7bb6fa', '--brand-ink': '#06131f', '--focus': '#6aabf1', '--sql': '#84b9f3', '--sql-bg': '#18293b', '--chart': '#f39a6c', '--chart-bg': '#38231a', '--grid': '#2d343a', '--axis': '#48525b', '--shadow': '0 1px 2px rgb(0 0 0/.3),0 6px 20px rgb(0 0 0/.24)' };
export const LOOKS = {
  app: ['Same as the app', null], light: ['Light', LIGHT], white: ['White', { ...LIGHT, '--page': '#fff' }],
  paper: ['Paper', { ...LIGHT, '--page': '#f4eee1', '--surface': '#fffdf8', '--sunken': '#f9f4e9', '--hover': '#efe7d6', '--line': '#e5dac4', '--line-strong': '#c9b994', '--ink-2': '#5a5346', '--ink-3': '#665e50', '--grid': '#ebe4d5', '--axis': '#cbbfa6' }],
  dark: ['Dark', DARK], navy: ['Navy', { ...DARK, '--page': '#0a1730', '--surface': '#122345', '--sunken': '#0e1c39', '--hover': '#1d335d', '--line': '#21386a', '--line-strong': '#48639b', '--grid': '#243a66', '--axis': '#48639b', '--ink-2': '#b0bfd8', '--ink-3': '#98a9c6' }],
};
const pair = (s) => { const p = PALETTES[s.palette]; return s.palette === 'custom' && s.colors?.length === 8 ? [s.colors, s.colors] : p ? [p[1], p[2]] : null; };
export const swatches = (s, dark) => (pair(s) ?? [PALETTES.standard[1], PALETTES.standard[2]])[dark ? 1 : 0];
export const isDark = (s, app) => (s.look && s.look !== 'app' ? ['dark', 'navy'].includes(s.look) : app);
const family = (id) => FONTS[id]?.[1] ?? FONTS.app[1];

const put = (el, vars) => Object.entries(vars).forEach(([k, v]) => el.style.setProperty(k, v));
/* Puts the look on part of the page. Only colours for the tooltip and dialogs, which keep the app's own background. */
export function dress(el, s, coloursOnly) {
  el.removeAttribute('style');
  const p = pair(s);
  if (p) p[0].forEach((c, i) => el.style.setProperty(`--s${i + 1}`, `light-dark(${c},${p[1][i]})`));
  if (coloursOnly) return;
  put(el, LOOKS[s.look]?.[1] ?? {});
  put(el, { '--sans': family(s.font), '--head': family(s.head || s.font), 'font-family': 'var(--sans)', background: 'var(--page)', color: 'var(--ink)' });
}
/* The same look as plain values, for files. A file has no app around it, so "same as the app" means light. */
export function fixed(s) {
  const { 'color-scheme': scheme, ...vars } = LOOKS[s.look]?.[1] ?? LIGHT;
  swatches(s, scheme === 'dark').forEach((c, i) => { vars[`--s${i + 1}`] = c; });
  return { vars, scheme, font: family(s.font), head: family(s.head || s.font), ownFont: [s.font, s.head || s.font].some((f) => !f || f === 'app') };
}
export const fontOf = (s) => family(s.font);
