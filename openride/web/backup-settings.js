// Rider tab → Backup & restore: download everything as one .zip, restore one (preview first),
// and the automatic weekly backups. The work is done by openride/backup.py.

const esc = (t) => String(t ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function describe(c) {
  const out = [];
  for (const k of ['activities', 'routes', 'workouts']) if (c[k]) out.push(`${c[k]} ${k}`);
  if (c.models) out.push('your rider model');
  for (const [k, name] of [['settings', 'settings'], ['plan', 'training plan'], ['goals', 'goals & achievements'],
    ['ftp_history', 'FTP history'], ['profiles', 'rider profiles']]) if (c[k]) out.push(name);
  if (c.tokens) out.push('API keys and tokens');
  return out.join(', ') || 'nothing';
}

export function initBackupSettings({ toast }) {
  const box = document.querySelector('#backup-panel');
  const state = { status: null, preview: null, busy: false };
  if (!box) return state;

  async function api(method, path, body, raw = false) {
    const r = await fetch(path, { method, body: raw ? body : body ? JSON.stringify(body) : undefined,
      headers: raw ? { 'Content-Type': 'application/zip' } : body ? { 'Content-Type': 'application/json' } : {} });
    const out = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(out.error || `${r.status}`);
    return out;
  }

  function render() {
    const s = state.status || { auto: {} };
    const p = state.preview;
    const last = s.auto.last ? new Date(s.auto.last * 1000).toLocaleString() : 'none yet';
    // the file picker survives re-renders (the status refreshes whenever the tab opens): a
    // new one would drop a file being picked, and anything holding on to the element
    const picker = box.querySelector('#bk-file');
    box.innerHTML = `<h3>Backup &amp; restore</h3>
      <p class="hint">One .zip file with your settings, rides, routes, workouts, training plan, goals and look.
        Map and terrain caches are left out: openride downloads them again.</p>
      <div class="bk-row">
        <button id="bk-download" class="primary">Download backup</button>
        <label class="bk-choice"><input type="checkbox" id="bk-secrets"> Include API keys and tokens</label>
      </div>
      <p class="bk-warn hidden" id="bk-secrets-warn">Anyone with this file can use your Strava, intervals.icu, Mapillary and
        Cesium keys and your sign-ins. Keep it private.</p>
      <h4>Restore</h4>
      <div class="bk-row"><input type="file" id="bk-file" accept=".zip,application/zip">
        ${s.riding ? '<span class="bk-warn">Finish your ride first.</span>' : ''}</div>
      ${p ? `<div class="bk-preview" id="bk-preview">
          <p>Backup of ${esc(p.created ? new Date(p.created).toLocaleString() : '?')}: <b>${esc(describe(p.counts))}</b></p>
          <p class="hint">Here now: ${esc(describe(p.current))}</p>
          <label class="bk-choice"><input type="radio" name="bk-mode" value="merge" checked>
            <span>Merge: keep what is here and add what is new (${p.new} new, ${p.conflicts} different here)</span></label>
          <label class="bk-choice"><input type="radio" name="bk-mode" value="replace">
            <span>Replace: your current data is first moved to a dated folder, nothing is deleted</span></label>
          ${p.conflicts ? `<div class="bk-row"><select id="bk-conflicts">
              <option value="newer">Different on both sides: keep the newer</option>
              <option value="both">Different on both sides: keep both</option></select></div>` : ''}
          <div class="bk-row"><button id="bk-restore" class="primary" ${s.riding ? 'disabled' : ''}>Restore</button>
            <button id="bk-cancel">Cancel</button></div>
        </div>` : ''}
      <h4>Automatic backups</h4>
      <p class="hint">Once a week, into a folder of your choice (another disk or a synced folder). Never with API keys.</p>
      <div class="bk-row">
        <input type="text" id="bk-dir" placeholder="Full path of a folder (empty = off)" value="${esc(s.auto.dir || '')}">
        <label class="bk-choice">Keep <input type="number" id="bk-keep" min="1" max="52" value="${esc(s.auto.keep || 4)}"></label>
        <button id="bk-auto-save">Save</button>
      </div>
      ${s.auto.dir ? `<p class="hint">Last: ${esc(last)}</p>` : ''}
      ${s.auto.error ? `<p class="bk-warn">${esc(s.auto.error)}</p>` : ''}`;
    const $ = (sel) => box.querySelector(sel);
    if (picker) $('#bk-file').replaceWith(picker);
    $('#bk-secrets').onchange = (e) => $('#bk-secrets-warn').classList.toggle('hidden', !e.target.checked);
    $('#bk-download').onclick = () => act(download);
    $('#bk-file').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) act(() => upload(f)); };   // (the same file can be picked again)
    $('#bk-auto-save').onclick = () => act(async () => {
      await api('PUT', '/api/settings', { auto_backup_dir: $('#bk-dir').value.trim(),
        auto_backup_keep: Math.max(1, Math.min(52, parseInt($('#bk-keep').value, 10) || 4)) });
      toast('Saved'); await refresh();
    });
    if (p) {
      $('#bk-cancel').onclick = () => act(async () => { await api('POST', '/api/restore/cancel'); state.preview = null; render(); });
      $('#bk-restore').onclick = () => act(restore);
    }
  }

  async function download() {
    const secrets = box.querySelector('#bk-secrets').checked;
    const r = await fetch(`/api/backup${secrets ? '?secrets=1' : ''}`);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `${r.status}`);
    const name = (/filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || 'openride-backup.zip';
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement('a');
    a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    state.downloaded = name;
  }

  async function upload(file) {
    state.preview = null;
    state.preview = await api('POST', '/api/restore/preview', file, true);
    render();
  }

  async function restore() {
    const mode = box.querySelector('input[name=bk-mode]:checked').value;
    const conflicts = box.querySelector('#bk-conflicts')?.value || 'newer';
    if (mode === 'replace' && !confirm('Replace your data with the backup? The current data is moved to a dated folder in the openride folder.')) return;
    state.result = await api('POST', '/api/restore', { token: state.preview.token, mode, conflicts });
    state.preview = null;
    toast('Restored. Reloading…');
    setTimeout(() => location.reload(), 1200);
  }

  async function act(fn) {
    if (state.busy) return;
    state.busy = true;
    try { await fn(); } catch (e) { toast(`Backup: ${e.message}`, 6000); render(); } finally { state.busy = false; }
  }

  async function refresh() {
    try { state.status = await api('GET', '/api/backup/status'); } catch (e) { return; }
    if (!state.preview) render();
  }

  document.querySelector('nav button[data-tab=settings]')?.addEventListener('click', refresh);
  render();
  refresh();
  state.refresh = refresh;
  return state;
}
