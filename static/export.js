import { esc, icon, download } from './util.js';
import { chartPng } from './charts.js';
import { report } from './report.js';

const FORMATS = [
  ['Documents', [['pdf', 'PDF', 'Ready to print or send'], ['docx', 'Word', 'Text and charts you can edit'], ['pptx', 'PowerPoint', 'Slides with editable charts'], ['html', 'Web page', 'One file, opens in any browser']]],
  ['Data', [['xlsx', 'Excel', 'Tables with real Excel charts'], ['csv', 'CSV', 'One file per result, zipped'], ['png', 'Images', 'Every chart as a PNG, zipped']]],
  ['Data visualization tools', [['pbip', 'Power BI', 'A project with the charts and data'], ['twbx', 'Tableau', 'A workbook with a dashboard']]],
];
const END = { pdf: '.pdf', docx: '.docx', pptx: '.pptx', html: '.html', xlsx: '.xlsx', csv: '-data.zip', png: '-charts.zip', pbip: '-power-bi.zip', twbx: '.twbx' };
const AFTER = { pbip: 'Unzip it, open the .pbip file in Power BI Desktop, then click Refresh once.', twbx: 'Open it in Tableau Desktop or Tableau Public.', ...(document.documentElement.dataset.site && { html: 'For a PDF, open it and print it to a PDF.' }) };
const OWN = { pdf: ['pdf', 'PDF', 'The dashboard, ready to print'], html: ['html', 'Web page', 'Same layout, values on hover'], docx: ['docx', 'Word', 'Every chart with its caption'], png: ['png', 'Image', 'The whole dashboard as one picture'], xlsx: ['xlsx', 'Excel', 'One sheet per chart, with real charts'], pbip: ['pbip', 'Power BI', 'Live report: click a chart to filter the others'], twbx: ['twbx', 'Tableau', 'Live dashboard: click a chart to filter the others'] };
const fileName = (t) => t.replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '').slice(0, 60) || 'report';
// Messages are plain text: no markdown marks, and table rows as "Italy, 1".
const plainText = (md) => md.replace(/^\s*\|?[\s:|-]*-{3}[\s:|-]*$\n?/gm, '')
  .replace(/^\s*\|(.+)\|\s*$/gm, (_, row) => row.split('|').map((c) => c.trim()).filter(Boolean).join(', '))
  .replace(/\*\*|`|^#+\s*/gm, '');
// A website does not start other programs for its visitors, so these two are left out there.
const SITE = !!document.documentElement.dataset.site;
if (SITE) FORMATS.forEach((f) => { f[1] = f[1].filter(([id]) => id !== 'pdf' && id !== 'twbx'); });
let last = SITE ? 'html' : 'pdf';

/* app: { api, toast, openDialog, dlgHead, dialog, guard, status } */
/* studio: the built dashboard, which makes its own files: { title, make(format, title), text() } */
export function openExport(app, { ws, cards, studio }) {
  const turns = studio ? [] : ws.chat.filter((t) => t.status === 'done');
  const $ = (s) => app.dialog.querySelector(s);
  app.openDialog(`${app.dlgHead(studio ? 'Export or share the dashboard' : cards ? 'Export saved charts' : 'Export answers')}<form>
    <label for="ex-title">Title</label><input class="field" id="ex-title" maxlength="120" value="${esc(studio ? studio.title : cards || turns.length > 1 ? ws.name : turns[0].question.slice(0, 120))}">
    ${!studio && !cards && turns.length > 1 ? `<fieldset class="picks"><legend>Include</legend>${turns.map((t) => `<label class="tick"><input type="checkbox" name="turn" value="${t.id}" checked><span>${esc(t.question)}</span></label>`).join('')}</fieldset>` : ''}
    ${FORMATS.map(([group, list]) => `<fieldset class="formats"><legend>${group}</legend>${list.map((f) => (studio && OWN[f[0]]) || f).map(([id, name, note]) => `<label class="fmt"><input type="radio" name="format" value="${id}" ${id === last ? 'checked' : ''}><b>${name}</b><span>${note}</span></label>`).join('')}</fieldset>`).join('')}
    ${cards || studio ? '' : '<label class="tick" id="ex-code"><input type="checkbox" name="code"><span>Include the SQL and Python</span></label>'}
    <p class="hint" id="ex-note" hidden></p>
    <div class="dlg-foot"><button type="button" class="btn" data-share>${icon('share')}Share</button><button class="btn primary">${icon('down')}Download</button></div></form>`, true);
  const form = $('form');
  const format = () => form.elements.format.value;
  const note = () => {
    $('#ex-note').hidden = !AFTER[format()];
    $('#ex-note').textContent = AFTER[format()] ?? '';
    if ($('#ex-code')) $('#ex-code').hidden = ['csv', 'png', 'pbip', 'twbx'].includes(format());
  };
  form.onchange = note;
  note();

  async function make() {
    last = format();
    const title = $('#ex-title').value.trim() || ws.name, code = !!form.elements.code?.checked;
    const boxes = [...form.querySelectorAll('[name=turn]')];
    const ids = boxes.filter((b) => b.checked).map((b) => b.value);
    if (boxes.length && !ids.length) throw new Error('Pick at least one answer.');
    const chosen = boxes.length ? turns.filter((t) => ids.includes(t.id)) : turns;
    if (studio) {
      const all = form.querySelectorAll('.dlg-foot button');
      all.forEach((b) => { b.disabled = true; }); app.dialog.setAttribute('aria-busy', 'true');
      try {
        const blob = await studio.make(last, title);
        return { file: new File([blob], fileName(title) + (last === 'png' ? '.png' : END[last]), { type: blob.type }), title, text: studio.text() };
      } finally { app.dialog.removeAttribute('aria-busy'); all.forEach((b) => { b.disabled = false; }); }
    }
    const buttons = form.querySelectorAll('.dlg-foot button');
    buttons.forEach((b) => { b.disabled = true; });
    app.dialog.setAttribute('aria-busy', 'true');
    try {
      let blob;
      const html = ['html', 'pdf'].includes(last) ? await report({ title, turns: chosen, cards, code, open: last === 'pdf' }) : '';
      if (last === 'html') blob = new Blob([html], { type: 'text/html' });
      else {
        const images = {};
        if (['docx', 'png'].includes(last)) {
          const all = cards ? cards.map((c) => [c.id, c.view.chart, c.title]) : chosen.flatMap((t) => t.steps.filter((s) => s.ok).map((s) => [s.id, s.view.chart, s.view.chart?.title]));
          for (const [id, chart, name] of all) if (chart) images[id] = await chartPng(chart, name);
        }
        const r = await app.api(`/workspaces/${ws.id}/export`, { method: 'POST', raw: true, json: { format: last, title, source: cards ? 'dashboard' : 'chat', ids: cards ? [] : chosen.map((t) => t.id), code, images, html } });
        blob = await r.blob();
      }
      const file = new File([blob], fileName(title) + END[last], { type: blob.type });
      const text = cards ? cards.map((c) => `- ${c.title}`).join('\n') : chosen.map((t) => (chosen.length > 1 ? `${t.question}\n` : '') + plainText(t.answer)).join('\n\n');
      return { file, title, text };
    } finally {
      app.dialog.removeAttribute('aria-busy');
      buttons.forEach((b) => { b.disabled = false; });
    }
  }
  form.onsubmit = app.guard(async (e) => {
    e.preventDefault();
    const { file } = await make();
    download(file.name, file);
    app.dialog.close();
    app.toast(`Saved ${file.name}. ${AFTER[last] ?? ''}`.trim());
  });
  $('[data-share]').onclick = app.guard(async () => openShare(app, await make()));
}

function openShare(app, { file, title, text }) {
  const canCopy = file.type === 'image/png' && !!navigator.clipboard?.write && !!window.ClipboardItem;
  const canSend = !!navigator.canShare?.({ files: [file] });
  const channel = app.status()?.channel;
  const $ = (s) => app.dialog.querySelector(s);
  app.openDialog(`${app.dlgHead('Share')}<p class="file-line">${icon('check')}<b>${esc(file.name)}</b> is ready.</p>
    <label for="sh-text">Message</label><textarea class="field" id="sh-text" rows="7">${esc(text.length > 1400 ? text.slice(0, 1400).trimEnd() + '…' : text)}</textarea>
    <label for="sh-to">To <span class="muted">(optional for email)</span></label><input class="field" id="sh-to" placeholder="name@company.com" autocomplete="off">
    <div class="ways">
      ${canSend ? `<button data-way="app">${icon('share')}<span><b>Send the file with an app</b><small>Opens your computer's share window: Teams, Outlook, WhatsApp and others</small></span></button>` : ''}
      ${canCopy ? `<button data-way="copy">${icon('copy')}<span><b>Copy the picture</b><small>Then paste it into Teams, an email, Word or PowerPoint</small></span></button>` : ''}
      <button data-way="mail">${icon('mail')}<span><b>Email</b><small>Saves the file and opens a new email for you to attach it to</small></span></button>
      <button data-way="teams">${icon('chat')}<span><b>Teams chat</b><small>Saves the file and opens a chat with the message written</small></span></button>
      ${SITE ? '' : `<button data-way="channel">${icon('send')}<span><b>${channel ? `Post to your ${esc(channel)} channel` : 'Post to a Teams or Slack channel'}</b><small>${channel ? 'Sends the message only, without the file' : 'Set up once with a webhook address'}</small></span></button>`}
    </div>`);
  const message = () => $('#sh-text').value.trim();
  const people = () => $('#sh-to').value.split(/[,;\s]+/).filter(Boolean);
  const open = (href) => Object.assign(document.createElement('a'), { href, target: '_blank', rel: 'noopener' }).click();
  const short = (max) => { const t = message(); return t.length > max ? t.slice(0, max) + '…' : t; }; // long links are cut off by mail apps
  const ways = {
    app: async () => {
      try { await navigator.share({ files: [file], title, text: message() }); app.dialog.close(); } catch (e) { if (e.name !== 'AbortError') throw new Error('The share window could not be opened. Use Email or Teams chat instead.'); }
    },
    copy: async () => {
      try { await navigator.clipboard.write([new ClipboardItem({ 'image/png': file })]); } catch { throw new Error('The browser did not allow copying. Download the image instead.'); }
      app.toast('Picture copied. Paste it where you need it.');
    },
    mail: () => {
      download(file.name, file);
      open(`mailto:${people().map(encodeURIComponent).join(',')}?subject=${encodeURIComponent(title)}&body=${encodeURIComponent(short(1200))}`);
      app.toast(`Attach ${file.name} from your Downloads folder.`);
    },
    teams: () => {
      if (!people().length) { $('#sh-to').focus(); throw new Error('Enter the email address of the person to chat with.'); }
      download(file.name, file);
      open(`https://teams.microsoft.com/l/chat/0/0?users=${people().map(encodeURIComponent).join(',')}&message=${encodeURIComponent(`${title}\n\n${short(1200)}`)}`);
      app.toast(`Attach ${file.name} from your Downloads folder.`);
    },
    channel: async () => {
      if (!channel) return openChannel(app, { file, title, text: message() });
      const { service } = await app.api('/share', { method: 'POST', json: { title, text: message() } });
      app.dialog.close();
      app.toast(`Posted to ${service}`);
    },
  };
  app.dialog.querySelectorAll('[data-way]').forEach((b) => { b.onclick = app.guard(ways[b.dataset.way]); });
}

function openChannel(app, back) {
  app.openDialog(`${app.dlgHead('Connect a channel')}<p>A webhook address lets this app post in one channel.</p>
    <ol class="how"><li><b>Teams:</b> on the channel, open the menu, choose Workflows, then “Send webhook alerts to a channel”, and copy the address.</li><li><b>Slack:</b> create an incoming webhook for the channel and copy its address.</li></ol>
    <form><label for="hook">Webhook address</label><input class="field" id="hook" type="password" autocomplete="off" spellcheck="false" required placeholder="https://…">
    <p class="hint">Kept in memory until you close the app. To keep it, add CHANNEL_WEBHOOK_URL to the .env file. Anyone with this address can post in the channel.</p>
    <div class="dlg-foot"><button type="button" class="btn" data-back>Back</button><button class="btn primary">Save</button></div></form>`);
  app.dialog.querySelector('[data-back]').onclick = () => openShare(app, back);
  app.dialog.querySelector('form').onsubmit = app.guard(async (e) => {
    e.preventDefault();
    app.status(await app.api('/settings', { method: 'POST', json: { channel: app.dialog.querySelector('#hook').value } }));
    openShare(app, back);
  });
}
