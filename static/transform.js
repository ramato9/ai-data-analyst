// Turn any file into clean tables: drop it in, look at the result, then keep or download it.
import { esc, icon, num, plural, grid, download } from './util.js';

const KINDS = [['PDF', 'reports, scans'], ['Photos', 'of tables, screenshots'], ['Office', 'Word, PowerPoint, Excel'], ['Web', 'HTML, XML, JSON'],
  ['Text', 'logs, notes, Markdown'], ['Packed', 'ZIP, email, calendar']];
const AS = [['xlsx', 'Excel'], ['csv', 'CSV'], ['json', 'JSON'], ['parquet', 'Parquet']];

// `app` has api, toast, openDialog, dlgHead, dialog, guard, current() and kept(result).
export function openTransform(app, files) {
  const { dialog } = app, $ = (s) => dialog.querySelector(s);
  let draft = null, open = true, reading = false, at = 0;
  const picked = new Set();
  const forget = (id) => app.api('/workspaces/' + id, { method: 'DELETE' }).catch(() => {});
  const done = () => { open = false; dialog.ondragover = dialog.ondrop = null; dialog.take = null; if (draft) forget(draft.id); };

  function start(problem = '') {
    app.openDialog(`${app.dlgHead('Transform a file')}<p>Add almost any file. The tables inside are found, cleaned and shown to you before anything is saved.</p>
      ${problem ? `<div class="tf-warn" role="alert">${icon('alert')}<span>${esc(problem)}</span></div>` : ''}
      <button class="dropzone" data-pick autofocus><span class="tile">${icon('wand')}</span><div><b>Drop files here, or choose them</b><span>Up to 300 MB each. Several files become one dataset.</span></div></button>
      <ul class="tf-kinds">${KINDS.map(([a, b]) => `<li><b>${a}</b><span>${b}</span></li>`).join('')}</ul>
      <p class="note">Everything happens on this computer, and your original file is never changed.</p><input type="file" multiple hidden>`, true);
    $('[data-pick]').onclick = () => $('input[type=file]').click();
    $('input[type=file]').onchange = (e) => read([...e.target.files]);
  }

  async function read(list) {
    if (!list.length || reading) return;
    reading = true;
    if (draft) { forget(draft.id); draft = null; }
    const label = list.length === 1 ? list[0].name : `${list.length} files`;
    app.openDialog(`${app.dlgHead('Transform a file')}<div class="tf-work" role="status"><div class="tf-art" aria-hidden="true"><span class="sheet"><i></i><i></i><i></i><i></i></span>${icon('chevron')}<span class="cells">${'<i></i>'.repeat(12)}</span></div>
      <b>Reading ${esc(label)}</b><p>Finding tables and cleaning the values. Scans and photos take longer.</p></div>`, true);
    const form = new FormData();
    list.forEach((f) => form.append('files', f));
    try {
      const made = await app.api('/transform', { method: 'POST', body: form });
      if (!open) return forget(made.id);
      draft = made;
      at = 0;
      picked.clear();
      made.tables.forEach((t) => picked.add(t.name));
      result();
    } catch (e) { if (open) start(e.message); } finally { reading = false; }
  }

  function result() {
    const now = app.current(), many = draft.tables.length > 1;
    app.openDialog(`${app.dlgHead(`${plural(draft.tables.length, 'clean table')} from ${draft.name}`)}
      <div class="tf-notes">${draft.notes.length ? `<ul class="tf-done">${draft.notes.map((n) => `<li>${icon('check')}<span>${esc(n)}</span></li>`).join('')}</ul>` : ''}
      ${draft.warnings.map((n) => `<div class="tf-warn">${icon('alert')}<span>${esc(n)}</span></div>`).join('')}</div>
      ${many ? `<div class="tf-tabs" role="group" aria-label="Tables">${draft.tables.map((t, i) => `<div class="tf-tab"><input type="checkbox" data-keep="${i}" checked aria-label="Include ${esc(t.name)}"><button data-show="${i}"><b>${esc(t.name)}</b><span>${plural(t.rows, 'row')}</span></button></div>`).join('')}</div>` : ''}
      <div class="tf-view"></div>
      <div class="dlg-foot tf-foot"><button class="btn" data-again>${icon('swap')}Another file</button><span class="grow"></span>
        <label class="tf-as"><span>Download as</span><select>${AS.map(([k, n]) => `<option value="${k}">${n}</option>`).join('')}</select></label>
        <button class="btn icon-only" data-save aria-label="Download" title="Download">${icon('down')}</button>
        ${now ? `<button class="btn" data-into title="Add to ${esc(now.name)}">Add to open dataset</button>` : ''}
        <button class="btn primary" data-new>${icon('spark')}Open as new dataset</button></div>`, true);
    const names = () => draft.tables.map((t) => t.name).filter((n) => picked.has(n));
    const busy = (fn) => app.guard(async (e) => {
      const all = [...dialog.querySelectorAll('.tf-foot button')];
      all.forEach((b) => { b.disabled = true; });
      try { await fn(e); } finally { all.forEach((b) => { b.disabled = !b.matches('[data-again]') && !picked.size; }); }
    });
    const keep = (into) => busy(async () => {
      const kept = await app.api(`/transform/${draft.id}/keep`, { method: 'POST', json: { tables: names(), into } });
      draft = null;
      dialog.close();
      await app.kept(kept);
    });
    $('[data-new]').onclick = keep(null);
    if (now) $('[data-into]').onclick = keep(now.id);
    $('[data-again]').onclick = () => { forget(draft.id); draft = null; start(); };
    $('[data-save]').onclick = busy(async () => {
      const r = await app.api(`/transform/${draft.id}/download`, { method: 'POST', raw: true, json: { tables: names(), kind: $('.tf-as select').value } });
      const file = `${draft.name.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'tables'}.${r.headers.get('X-Extension')}`;
      download(file, await r.blob());
      app.toast(`Downloaded ${file}`);
    });
    dialog.querySelectorAll('[data-show]').forEach((b) => { b.onclick = () => view(+b.dataset.show); });
    dialog.querySelectorAll('[data-keep]').forEach((b) => { b.onchange = () => {
      const { name } = draft.tables[b.dataset.keep];
      b.checked ? picked.add(name) : picked.delete(name);
      dialog.querySelectorAll('.tf-foot .btn:not([data-again])').forEach((x) => { x.disabled = !picked.size; });
    }; });
    view(at);
  }

  function view(i) {
    at = i;
    const t = draft.tables[i];
    dialog.querySelectorAll('[data-show]').forEach((b, n) => b.setAttribute('aria-pressed', n === i));
    $('.tf-view').innerHTML = `${grid(t.preview.columns, t.preview.rows)}<p class="note">${t.rows > t.preview.rows.length ? `First ${t.preview.rows.length} of ${num(t.rows)} rows` : plural(t.rows, 'row')}, ${plural(t.columns.length, 'column')}</p>`;
  }

  dialog.addEventListener('close', done, { once: true });
  dialog.take = (list) => { if (reading) return app.toast('Wait until the current file is read.'); read([...list]); };
  files?.length ? read([...files]) : start();
}
