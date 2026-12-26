/* ASCII Studio — ana uygulama. Giriş animasyonu (splash.js) aynen korunur; bittiğinde çalışma alanı bağlanır. */
const LS = { params: 'studio.params.v1', settings: 'studio.settings.v1', ui: 'studio.ui.v1', updater: 'studio.updater.v1' };
const NAV = [
  { id: 'play', label: 'Oynat', icon: 'play' },
  { id: 'snapshot', label: 'Görüntü', icon: 'image' },
  { id: 'render', label: 'Video', icon: 'movie' },
  { id: 'tools', label: 'Araçlar', icon: 'build' },
];
const LOG_MAX = 1500;

const S = {
  schema: null, bootError: null, page: 'play', version: '', frozen: false,
  params: {}, touched: {}, attempted: {}, res: { errors: {}, warnings: {}, text: '' },
  settings: {}, ui: { stageOpen: true, pvMode: {} },
  updPrefs: { autoCheck: true, skippedTag: '' },
  upd: { checking: false, info: null, error: '', state: 'idle', progress: null, ready: null, dismissed: false },
  form: null, job: null, logs: [], sys: null, enc: null, encBusy: false,
};
let bootPromise = null, saveTimer = null, prevTimer = null, prevSeq = 0, toastTimer = null;

// ── Pencere kontrolleri ─────────────────────────────────────────────────────────────────
function setupWindowControls() {
  const bind = (id, m) => { const b = document.getElementById(id); if (b) b.addEventListener('click', () => Bridge.notify(m)); };
  bind('btn-min', 'window.minimize'); bind('btn-max', 'window.toggleMaximize'); bind('btn-close', 'window.close');
}

// ── Kalıcılık ───────────────────────────────────────────────────────────────────────────
const lsGet = (k) => { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch (_) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) { /* depolama yok */ } };
function persist() { clearTimeout(saveTimer); saveTimer = setTimeout(() => lsSet(LS.params, { params: S.params, page: S.page }), 300); }
function saveSettings() { lsSet(LS.settings, S.settings); }
function saveUi() { lsSet(LS.ui, S.ui); }
function saveUpdPrefs() { lsSet(LS.updater, S.updPrefs); }
function initState() {
  const saved = lsGet(LS.params) || {};
  S.settings = { ...S.schema.defaults, ...(lsGet(LS.settings) || {}) };
  const up = lsGet(LS.updater);
  S.updPrefs = { autoCheck: up ? up.autoCheck !== false : true, skippedTag: (up && up.skippedTag) || '' };
  const ui = lsGet(LS.ui);
  S.ui = { stageOpen: ui ? ui.stageOpen !== false : innerWidth >= 1010, pvMode: (ui && ui.pvMode) || {} };
  for (const cmd of S.schema.order) {
    const p = {};
    for (const sec of S.schema.commands[cmd].sections) for (const f of sec.fields) {
      const sv = saved.params && saved.params[cmd] && saved.params[cmd][f.key];
      p[f.key] = sv !== undefined ? sv : f.initial;
    }
    S.params[cmd] = p; S.touched[cmd] = {}; S.attempted[cmd] = false;
  }
  if (saved.page && (S.schema.order.includes(saved.page) || ['tools', 'settings'].includes(saved.page))) S.page = saved.page;
}

// ── Yardımcılar ─────────────────────────────────────────────────────────────────────────
function toast(msg, ms = 4200) {
  const el = document.getElementById('snackbar'); if (!el) return;
  el.textContent = msg; el.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove('show'), ms);
}
async function copyText(t) {
  try { await navigator.clipboard.writeText(t); }
  catch (_) { const ta = h('textarea', { style: 'position:fixed;opacity:0' }); ta.value = t; document.body.append(ta); ta.select(); document.execCommand('copy'); ta.remove(); }
  toast('Komut panoya kopyalandı', 1800);
}
const fmtSec = (s) => (s >= 60 ? `${Math.floor(s / 60)} dk ${Math.round(s % 60)} sn` : `${s} sn`);
const errMsg = (e) => (e && e.message) || String(e);
const baseName = (p) => String(p || '').split(/[\\/]/).filter(Boolean).pop() || '';
const nErr = () => Object.keys(S.res.errors).length;

/** Genel ayardan gelen değerin kullanıcıya gösterilen hali ("Genel ayar: …"). */
function inheritHelp(f) {
  const v = S.settings[f.inherit];
  const txt = f.inherit === 'encoder' ? ((S.schema.encoders.find((e) => e.value === v) || {}).label || v)
    : f.inherit === 'quality' ? v + 'p' : f.inherit === 'cookies' ? (v || 'kullanılmıyor')
    : f.inherit === 'font' ? (v ? baseName(v) : 'sistem fontu') : v;
  return `Boş = genel ayar (${txt})`;
}

/** Dosya/klasör seçici (komut sayfaları ve Ayarlar ortak). */
function pickPath(f, action, current, cmd) {
  const filters = f.kind === 'path_font' ? [{ name: 'Fontlar', exts: ['ttf', 'otf', 'ttc'] }] :
    action === 'open' ? [{ name: 'Video ve görüntüler', exts: ['mp4', 'mkv', 'avi', 'mov', 'gif', 'webm', 'png', 'jpg', 'jpeg', 'bmp', 'webp'] }, { name: 'Liste', exts: ['txt'] }] : [];
  const titles = { open: f.kind === 'path_font' ? 'Font seç' : 'Kaynak seç', folder: 'Klasör seç' };
  return Bridge.call('pick_path', { kind: action, title: titles[action], filters, default: current || '' });
}

// ── Önizleme / doğrulama ────────────────────────────────────────────────────────────────
function schedulePreview() { clearTimeout(prevTimer); prevTimer = setTimeout(refreshPreview, 110); persist(); Stage.onParams(); }
async function refreshPreview() {
  const cmd = S.page, seq = ++prevSeq;
  if (!S.schema.commands[cmd]) return;
  try {
    const r = await Bridge.call('preview', { command: cmd, params: S.params[cmd], settings: S.settings });
    if (seq !== prevSeq || cmd !== S.page) return;
    S.res = r; paintPreview();
  } catch (e) { toast('Doğrulama yapılamadı: ' + errMsg(e)); }
}
const showErr = (k) => S.attempted[S.page] || !!S.touched[S.page][k];
function paintPreview() {
  if (S.form) S.form.refresh(S.params[S.page], S.res, showErr);
  paintJob();
}

// ── İş yürütme ──────────────────────────────────────────────────────────────────────────
const jobBusy = () => !!(S.job && S.job.running);
async function validateOrFocus() {
  const cmd = S.page; S.attempted[cmd] = true; await refreshPreview();
  if (!nErr()) return true;
  toast('Önce işaretli alanları düzeltin');
  const k = Object.keys(S.res.errors).find((x) => S.form.ctrls[x]);
  if (k) { S.form.open && S.form.open((S.schema.commands[cmd].sections.find((s) => s.fields.some((f) => f.key === k)) || {}).id); S.form.ctrls[k].wrap.scrollIntoView({ block: 'center', behavior: 'smooth' }); S.form.ctrls[k].focus && S.form.ctrls[k].focus(); }
  return false;
}
async function onRun() {
  const cmd = S.page, spec = S.schema.commands[cmd];
  if (spec.engine === 'play') return onTerminal();
  if (jobBusy()) { Bridge.call('cancel_job', { force: false }).catch((e) => toast(errMsg(e))); toast('Durduruluyor…', 2000); return; }
  if (!(await validateOrFocus())) return;
  S.nextFile = '';
  try {
    const r = await Bridge.call('start_job', { command: cmd, params: S.params[cmd], settings: S.settings });
    S.nextFile = baseName(r.output);                           // RPC yanıtı job:start olayından önce de sonra da gelebilir
    if (S.job && S.job.running && !S.job.file) { S.job.file = S.nextFile; paintJob(); }
  } catch (e) {
    if (e.data && typeof e.data === 'object') { S.attempted[cmd] = true; await refreshPreview(); }
    toast(errMsg(e));
  }
}
async function onTerminal() {
  if (!(await validateOrFocus())) return;
  try { const r = await Bridge.call('start_job', { command: 'play', params: S.params.play, settings: S.settings, terminal: true }); toast(`Oynatıcı ${r.terminal} içinde açıldı`); }
  catch (e) { toast(errMsg(e)); }
}
function onJobEvents() {
  Bridge.on('job:start', (p) => { S.logs = []; S.job = { id: p.id, command: p.label, running: true, progress: null, done: null, file: S.nextFile || '' }; resetLogs(); paintJob(); });
  Bridge.on('job:log', (p) => { if (S.job && p.id === S.job.id) pushLogs(p.lines); });
  Bridge.on('job:progress', (p) => { if (S.job && p.id === S.job.id) { S.job.progress = p; paintJob(); } });
  Bridge.on('job:done', (p) => {
    if (!S.job || p.id !== S.job.id) return;
    S.job.running = false; S.job.done = p; S.nextFile = ''; paintJob();
    if (S.job.command === 'update-ytdlp') { if (p.ok) toast('yt-dlp güncellendi'); loadSystem(true); }
    else toast(p.cancelled ? 'İş durduruldu' : p.ok ? 'Tamamlandı' : 'İş hata ile bitti — günlüğe bakın', 3500);
  });
  Stage.init();
  Bridge.on('update:progress', (p) => {
    S.upd.state = p.phase === 'extract' ? 'extracting' : 'downloading';
    S.upd.progress = p; S.upd.error = ''; paintUpdater();
  });
  Bridge.on('update:ready', (r) => {
    S.upd.state = 'ready'; S.upd.ready = r; S.upd.progress = null; S.upd.error = '';
    toast(`Güncelleme (${r.tag}) kurulum için hazır`); paintUpdater();
  });
  Bridge.on('update:cancelled', () => {
    S.upd.state = 'idle'; S.upd.progress = null; S.upd.ready = null;
    toast('Güncelleme iptal edildi', 2400); paintUpdater();
  });
  Bridge.on('update:error', (e) => {
    S.upd.state = 'error'; S.upd.progress = null; S.upd.error = (e && e.message) || 'Güncelleme indirilemedi';
    toast('Güncelleme hatası: ' + S.upd.error); paintUpdater();
  });
}

// ── Otomatik Güncelleme (GitHub Releases) ───────────────────────────────────────────────
const fmtMB = (b) => (b ? (b / 1048576).toFixed(1) + ' MB' : '');
const updSkipped = () => !!(S.upd.info && S.upd.info.has_update && S.updPrefs.skippedTag === S.upd.info.tag);
const updNotify = () => !!(S.upd.info && S.upd.info.has_update && !updSkipped());

async function checkForUpdates(silent = false) {
  if (S.upd.checking) return;
  S.upd.checking = true; S.upd.error = ''; paintUpdater();
  try {
    const info = await Bridge.call('update_check', {}, { timeout: 25000 });
    S.upd.info = info;
    if (info.has_update) S.upd.dismissed = false;
    else if (!silent) toast(`Uygulama güncel (v${info.current})`, 2600);
  } catch (e) {
    S.upd.error = errMsg(e);
    if (!silent) toast('Güncelleme denetlenemedi: ' + S.upd.error);
  } finally {
    S.upd.checking = false; paintUpdater(); renderRail();
  }
}

async function startUpdateDownload() {
  const info = S.upd.info;
  if (!info || !info.asset) {
    if (info && info.html_url) Bridge.call('open_url', { url: info.html_url }).catch(() => {});
    else toast('Bu platform için hazır paket bulunamadı');
    return;
  }
  S.upd.state = 'downloading'; S.upd.error = ''; S.upd.progress = { percent: 0, downloaded: 0, total: info.asset.size || 0, phase: 'download' };
  S.upd.dismissed = false;
  if (S.updPrefs.skippedTag === info.tag) { S.updPrefs.skippedTag = ''; saveUpdPrefs(); }
  paintUpdater(); renderRail();
  try {
    await Bridge.call('update_download', { url: info.asset.url, name: info.asset.name, tag: info.tag, size: info.asset.size || 0 });
  } catch (e) {
    S.upd.state = 'error'; S.upd.error = errMsg(e); paintUpdater(); toast(S.upd.error);
  }
}

function cancelUpdate() {
  if (S.upd.state === 'downloading' || S.upd.state === 'extracting') {
    Bridge.call('update_cancel').catch(() => {});
  } else {
    S.upd.state = 'idle'; S.upd.ready = null; S.upd.progress = null; S.upd.dismissed = true; paintUpdater();
  }
}

function skipCurrentUpdate() {
  const info = S.upd.info;
  if (!info) return;
  S.updPrefs.skippedTag = info.tag; saveUpdPrefs();
  S.upd.dismissed = true;
  toast(`${info.tag} sürümü atlandı (Ayarlar'dan geri alabilirsin)`, 3400);
  paintUpdater(); renderRail();
}

function unskipUpdate() {
  S.updPrefs.skippedTag = ''; saveUpdPrefs();
  S.upd.dismissed = false;
  paintUpdater(); renderRail();
}

async function applyUpdate() {
  try {
    const r = await Bridge.call('update_apply');
    if (r && r.restarting) toast('Güncelleme uygulanıyor, uygulama yeniden başlatılıyor…', 5000);
    else if (r && r.message) toast(r.message, 4500);
  } catch (e) {
    toast('Güncelleme uygulanamadı: ' + errMsg(e));
  }
}

function paintUpdateBanner() {
  const host = document.getElementById('update-banner'); if (!host) return;
  const u = S.upd, info = u.info;
  const active = u.state === 'downloading' || u.state === 'extracting' || u.state === 'ready';
  const show = active || (updNotify() && !u.dismissed);
  host.hidden = !show;
  if (!show) { host.replaceChildren(); return; }

  const tag = (u.ready && u.ready.tag) || (info && info.tag) || '';
  const p = u.progress;
  const head = h('div', { class: 'upd-head' },
    h('span', { class: 'upd-ic', html: icon(u.state === 'ready' ? 'check' : 'download') }),
    h('div', { class: 'upd-title' },
      h('b', {}, u.state === 'ready' ? `Güncelleme hazır (${tag})` : u.state === 'extracting' ? `Paket açılıyor (${tag})…` : u.state === 'downloading' ? `İndiriliyor (${tag})…` : `Yeni sürüm mevcut: ${tag}`),
      h('small', {}, u.state === 'downloading' && p ? `${Math.round(p.percent || 0)}%${p.total ? ` · ${fmtMB(p.downloaded)} / ${fmtMB(p.total)}` : ''}`
        : u.state === 'ready' ? (S.frozen ? 'Uygulamak için yeniden başlatın.' : 'Geliştirme modu: klasörü açabilirsiniz.')
        : info && info.asset ? `Mevcut: v${info.current} · ${fmtMB(info.asset.size)}` : `Mevcut: v${S.version}`)),
    !active ? h('button', { class: 'icon-btn small', type: 'button', title: 'Daha sonra', html: icon('close'), onclick: () => { S.upd.dismissed = true; paintUpdateBanner(); } }) : null);

  const bar = (u.state === 'downloading' || u.state === 'extracting')
    ? h('div', { class: 'progress' + (u.state === 'extracting' || !(p && p.total) ? ' indet' : '') }, h('i', { style: `width:${p ? p.percent : 0}%` }))
    : null;

  const actions = h('div', { class: 'upd-actions' });
  if (u.state === 'downloading' || u.state === 'extracting') {
    actions.append(h('button', { class: 'btn tonal small', type: 'button', onclick: cancelUpdate, html: icon('close') + '<span>İptal</span>' }));
  } else if (u.state === 'ready') {
    actions.append(
      h('button', { class: 'btn filled small', type: 'button', onclick: applyUpdate, html: icon('replay') + `<span>${S.frozen ? 'Yeniden başlat ve güncelle' : 'Klasörü aç'}</span>` }),
      h('button', { class: 'btn text small', type: 'button', onclick: cancelUpdate }, 'İptal'));
  } else {
    actions.append(
      h('button', { class: 'btn filled small', type: 'button', onclick: startUpdateDownload, html: icon('download') + '<span>Güncelle</span>' }),
      h('button', { class: 'btn text small', type: 'button', onclick: skipCurrentUpdate }, 'Bu sürümü atla'));
  }
  host.replaceChildren(head, ...[bar, actions].filter(Boolean));
}

function paintSettingsUpdater() {
  const host = document.getElementById('settings-updater'); if (!host) return;
  const u = S.upd, info = u.info, p = u.progress, skipped = updSkipped();
  const busy = u.state === 'downloading' || u.state === 'extracting';

  let statusText = `Mevcut sürüm: v${S.version || '—'}`;
  let chip = null;
  if (u.checking) statusText += ' · GitHub Releases denetleniyor…';
  else if (u.error) chip = h('span', { class: 'status-chip err' }, u.error);
  else if (u.state === 'ready') chip = h('span', { class: 'status-chip ok' }, `${u.ready.tag} kuruluma hazır`);
  else if (info && info.has_update) chip = h('span', { class: 'status-chip ' + (skipped ? 'warn' : 'ok') }, skipped ? `${info.tag} atlandı` : `Yeni sürüm: ${info.tag}`);
  else if (info) chip = h('span', { class: 'status-chip ok' }, 'Güncel');

  const autoSw = h('label', { class: 'switch-row', for: 'f-upd-auto' },
    h('span', { class: 'sw-text' }, h('b', {}, 'Açılışta güncellemeleri otomatik denetle'), h('small', {}, 'Yeni sürüm çıktığında uygulama içinde bildirim gösterir.')),
    h('span', { class: 'switch' }, h('input', { type: 'checkbox', id: 'f-upd-auto', role: 'switch', checked: S.updPrefs.autoCheck ? '' : null,
      onchange: (e) => { S.updPrefs.autoCheck = e.target.checked; saveUpdPrefs(); } }),
      h('span', { class: 'track' }, h('span', { class: 'thumb', html: icon('check') }))));

  const bar = busy ? h('div', { class: 'busy' },
    h('div', { class: 'progress' + (u.state === 'extracting' || !(p && p.total) ? ' indet' : '') }, h('i', { style: `width:${p ? p.percent : 0}%` })),
    h('small', { class: 'muted' }, u.state === 'extracting' ? 'Paket açılıyor…' : `${Math.round((p && p.percent) || 0)}%${p && p.total ? ` · ${fmtMB(p.downloaded)} / ${fmtMB(p.total)}` : ''}`)) : null;

  const btns = h('div', { class: 'upd-actions' });
  if (busy) {
    btns.append(h('button', { class: 'btn tonal small', type: 'button', onclick: cancelUpdate, html: icon('close') + '<span>İndirmeyi iptal et</span>' }));
  } else if (u.state === 'ready') {
    btns.append(
      h('button', { class: 'btn filled small', type: 'button', onclick: applyUpdate, html: icon('replay') + `<span>${S.frozen ? 'Yeniden başlat ve güncelle' : 'İndirilen klasörü aç'}</span>` }),
      h('button', { class: 'btn text small', type: 'button', onclick: cancelUpdate }, 'İptal'));
  } else {
    btns.append(h('button', { class: 'btn tonal small', type: 'button', disabled: u.checking, onclick: () => checkForUpdates(false),
      html: icon('replay') + `<span>${u.checking ? 'Denetleniyor…' : 'Güncellemeleri denetle'}</span>` }));
    if (info && info.has_update) {
      btns.append(h('button', { class: 'btn filled small', type: 'button', onclick: startUpdateDownload,
        html: icon('download') + `<span>${info.tag} sürümünü indir${info.asset ? ' (' + fmtMB(info.asset.size) + ')' : ''}</span>` }));
      if (skipped) btns.append(h('button', { class: 'btn text small', type: 'button', onclick: unskipUpdate }, 'Atlamayı kaldır'));
      else btns.append(h('button', { class: 'btn text small', type: 'button', onclick: skipCurrentUpdate }, 'Bu sürümü atla'));
    }
    if (info && info.html_url) {
      btns.append(h('button', { class: 'btn text small', type: 'button', onclick: () => Bridge.call('open_url', { url: info.html_url }).catch(() => {}),
        html: icon('open') + '<span>Sürüm notları</span>' }));
    }
  }

  host.replaceChildren(
    h('div', { class: 'upd-status-row' }, h('span', { class: 'muted' }, statusText), chip),
    ...[bar, btns, autoSw].filter(Boolean));
}

function paintUpdater() { paintUpdateBanner(); paintSettingsUpdater(); }

// ── Günlük (log) görünümü ───────────────────────────────────────────────────────────────
function logEls() { return [...document.querySelectorAll('.log')]; }
function lineEl(l) { return h('div', { class: 'll' + (l.lv ? ' lv-' + l.lv : '') }, l.t); }
function resetLogs() { logEls().forEach((el) => el.replaceChildren()); }
function renderLogsInto(el) { el.replaceChildren(...S.logs.map(lineEl)); el.scrollTop = el.scrollHeight; }
function pushLogs(lines) {
  S.logs.push(...lines);
  if (S.logs.length > LOG_MAX) S.logs.splice(0, S.logs.length - LOG_MAX);
  for (const el of logEls()) {
    const stick = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    el.append(...lines.map(lineEl));
    while (el.childElementCount > LOG_MAX) el.firstChild.remove();
    if (stick) el.scrollTop = el.scrollHeight;
  }
}

/** Çalışan işin tüm görünümlerini (buton, ilerleme, sonuç) günceller. Yalnız durum değişince DOM yazar. */
function paintJob() {
  const j = S.job, cmd = S.page, spec = S.schema.commands[cmd] || {}, own = j && j.command === cmd;
  const run = document.getElementById('run-btn');
  if (run) {
    const busyOther = spec.engine !== 'play' && jobBusy() && !own, stopping = spec.engine !== 'play' && jobBusy() && own;
    const key = `${busyOther}|${stopping}|${cmd}`;
    run.disabled = busyOther; run.classList.toggle('stop', stopping);
    if (run.dataset.k !== key) {          // her ilerleme olayında yeniden yazmak tıklamayı düşürür
      run.dataset.k = key;
      run.innerHTML = stopping ? icon('stop') + '<span>Durdur</span>' : icon(spec.engine === 'play' ? 'terminal' : 'play') + `<span>${busyOther ? 'Başka iş çalışıyor' : spec.run_label}</span>`;
    }
  }
  const box = document.getElementById('job-box');
  if (box) {
    box.hidden = !(own && j && spec.engine !== 'play');
    if (!box.hidden) {
      const p = j.progress, bar = box.querySelector('.progress'), fill = bar.firstElementChild;
      bar.classList.toggle('indet', j.running && !p); bar.classList.toggle('done', !!j.done);
      fill.style.width = (j.done ? (j.done.ok ? 100 : (p ? p.percent : 0)) : (p ? p.percent : 0)) + '%';
      box.querySelector('.job-title').textContent = j.running ? (p ? `${p.percent.toFixed(1)}%` : 'Hazırlanıyor…') : j.done.cancelled ? 'Durduruldu' : j.done.ok ? 'Tamamlandı' : 'Hata ile bitti';
      box.querySelector('.job-file').textContent = j.file || '';
      box.querySelector('.job-stats').innerHTML = p && j.running ? [['FPS', p.fps.toFixed(1)], ['Hız', 'x' + p.speed.toFixed(2)], ['Süre', `${p.pos}/${p.total}`], ['Kalan', p.eta]].map(([k, v]) => `<span><em>${k}</em>${v}</span>`).join('') : '';
      const res = box.querySelector('.job-result');
      res.hidden = !j.done;
      if (j.done && res.dataset.k !== String(j.id)) {
        res.dataset.k = String(j.id);
        const d = j.done, first = d.outputs[0], single = d.outputs.length === 1;
        res.className = 'job-result ' + (d.ok ? 'ok' : d.cancelled ? 'warn' : 'err');
        res.replaceChildren(...[
          h('span', { html: icon(d.ok ? 'check' : d.cancelled ? 'warn' : 'error') }),
          h('div', { class: 'jr-text' }, h('b', {}, d.ok ? (single ? baseName(first) : 'Tüm dosyalar hazır') : d.cancelled ? 'Kullanıcı durdurdu' : 'İş başarısız'),
            h('small', {}, `${fmtSec(d.elapsed)}${d.outputs.length > 1 ? ` · ${d.outputs.length} dosya` : ''}`)),
          d.outputs.length || d.ok ? h('button', { class: 'btn tonal small', type: 'button', onclick: () => Bridge.call('reveal', { path: first || d.cwd }), html: icon('folder') + '<span>Klasörde göster</span>' }) : null,
          single && d.ok ? h('button', { class: 'btn text small', type: 'button', onclick: () => Bridge.call('open_path', { path: first }), html: icon('open') + '<span>Aç</span>' }) : null,
          !d.ok && !d.cancelled ? h('button', { class: 'btn text small', type: 'button', onclick: () => Stage.openLogSheet(), html: icon('terminal') + '<span>Günlük</span>' }) : null,
        ].filter(Boolean));
      }
    }
  }
  const yt = document.getElementById('ytdlp-btn');
  if (yt) {
    const upd = jobBusy() && j.command === 'update-ytdlp';
    yt.disabled = jobBusy() && !upd; yt.innerHTML = icon('download') + `<span>${upd ? 'Güncelleniyor…' : 'yt-dlp güncelle'}</span>`;
  }
}

// ── Sayfa: komutlar ─────────────────────────────────────────────────────────────────────
function renderCommandPage(cmd) {
  const spec = S.schema.commands[cmd];
  const ctx = {
    schema: S.schema, toast, inheritHelp,
    onChange: (k, v) => { S.params[cmd][k] = v; S.touched[cmd][k] = true; schedulePreview(); },
    onTouch: (k) => { S.touched[cmd][k] = true; paintPreview(); },
    pick: (f, action, current) => pickPath(f, action, current, cmd),
  };
  S.form = Form.build(spec, ctx);
  S.form.setAll(S.params[cmd]);
  const stage = Stage.build(cmd);
  return h('div', { class: 'page cmd-page' },
    h('div', { class: 'pane form-pane' }, h('header', { class: 'page-head' }, h('h1', {}, spec.title), h('p', {}, spec.subtitle)), S.form.root), stage);
}

// ── Sayfa: araçlar ──────────────────────────────────────────────────────────────────────
async function loadSystem(force) {
  if (S.sys && !force) return;
  try { S.sys = await Bridge.call('system_info'); } catch (e) { toast(errMsg(e)); }
  if (S.page === 'tools') renderToolsBody();
}
async function loadEncoders(refresh) {
  S.encBusy = true; paintEncoders();
  try { S.enc = await Bridge.call('list_encoders', { refresh: !!refresh }, { timeout: 120000 }); } catch (e) { toast(errMsg(e)); }
  S.encBusy = false; paintEncoders();
}
/** Ayarlar > Kodlama: seçenek listesi ve algılama sonuçlarını YERİNDE günceller (sayfa yeniden kurulmaz, hover/kaydırma bozulmaz). */
function paintEncoders() {
  const host = document.getElementById('enc-detect'); if (!host) return;
  const sel = document.getElementById('f-encoder');
  if (sel) { sel.replaceChildren(...encoderOptions().map((o) => h('option', { value: o.value, disabled: o.disabled ? '' : null }, o.label))); sel.value = S.settings.encoder; }
  const rows = S.encBusy ? h('div', { class: 'busy' }, h('div', { class: 'progress indet' }, h('i')), h('small', { class: 'muted' }, 'Kodlayıcılar test ediliyor…'))
    : !S.enc ? h('p', { class: 'muted' }, 'Henüz algılanmadı.')
    : h('div', { class: 'rows' }, S.enc.items.map((i) => h('div', { class: 'row' },
      h('span', { class: 'dot ' + (i.available ? 'ok' : 'off'), html: icon(i.available ? 'check' : 'close') }),
      h('div', { class: 'row-text' }, h('b', {}, i.name), h('small', {}, `${i.key} · ${i.codec}`)),
      i.key === S.enc.best ? h('span', { class: 'status-chip ok' }, 'Önerilen') : null)));
  host.replaceChildren(rows, h('button', { class: 'btn tonal small', type: 'button', disabled: S.encBusy, style: 'justify-self:start', onclick: () => loadEncoders(!!S.enc), html: icon('memory') + `<span>${S.enc ? 'Yeniden algıla' : 'Kodlayıcıları algıla'}</span>` }));
}
function toolCard(ic, title, sub, body, actions) {
  return h('section', { class: 'card static' },
    h('div', { class: 'card-head static' }, h('span', { class: 'card-ic', html: icon(ic) }),
      h('div', { class: 'ch-text' }, h('h3', {}, title), sub ? h('small', {}, sub) : null), actions || null),
    h('div', { class: 'card-pad' }, body));
}
function renderToolsBody() {
  const host = document.getElementById('tools-body'); if (!host) return;
  const sys = S.sys;
  const sysBody = !sys ? h('p', { class: 'muted' }, 'Denetleniyor…') : h('div', { class: 'rows' },
    sys.tools.map((t) => h('div', { class: 'row' },
      h('span', { class: 'dot ' + (t.ok ? 'ok' : 'err'), html: icon(t.ok ? 'check' : 'close') }),
      h('div', { class: 'row-text' }, h('b', {}, t.name), h('small', {}, t.ok ? (t.version || t.path) : (t.name === 'yt-dlp' ? 'Kurulu değil — pip install yt-dlp' : 'Bulunamadı — PATH\'e ekleyin'))))),
    h('div', { class: 'row' }, h('span', { class: 'dot info', html: icon('file') }),
      h('div', { class: 'row-text' }, h('b', {}, 'Sistem monospace fontu'), h('small', {}, sys.font.name + (sys.font.path ? ' · ' + sys.font.path : '')))),
    h('div', { class: 'row' }, h('span', { class: 'dot info', html: icon('info') }),
      h('div', { class: 'row-text' }, h('b', {}, sys.os), h('small', {}, 'Python ' + sys.python + (sys.frozen ? ' · paketli sürüm' : '')))));
  host.replaceChildren(
    toolCard('build', 'Sistem durumu', 'ffmpeg, ffprobe, ffplay ve yt-dlp', sysBody,
      h('button', { class: 'btn text small', type: 'button', onclick: () => loadSystem(true), html: icon('replay') + '<span>Yenile</span>' })),
    toolCard('download', 'yt-dlp', 'YouTube çözümleme bozulursa ilk çare', h('div', { class: 'stack' },
      h('p', { class: 'muted' }, 'En güncel sürümü kurar. Paketli sürümde güncelleme uygulama güncellemesiyle gelir.'),
      h('div', { class: 'log small', tabindex: '0' })),
      h('button', { class: 'btn tonal small', id: 'ytdlp-btn', type: 'button', onclick: () => Bridge.call('update_ytdlp').catch((e) => toast(errMsg(e))) })));
  const lg = host.querySelector('.log'); if (lg && S.job && S.job.command === 'update-ytdlp') renderLogsInto(lg);
  paintJob();
}
function renderToolsPage() {
  const page = h('div', { class: 'page single' }, h('div', { class: 'pane scroll' },
    h('header', { class: 'page-head' }, h('h1', {}, 'Araçlar'), h('p', {}, 'Bağımlılık durumu ve bakım.')),
    h('div', { id: 'tools-body', class: 'tools' })));
  queueMicrotask(() => { renderToolsBody(); loadSystem(false); });
  return page;
}

// ── Sayfa: ayarlar (genel varsayılanlar) ────────────────────────────────────────────────
function encoderOptions() {
  const avail = S.enc ? Object.fromEntries(S.enc.items.map((i) => [i.key, i.available])) : null;
  return S.schema.encoders.map((e) => {
    if (e.value === 'auto') return { value: 'auto', label: 'Otomatik' + (S.enc ? ` — önerilen: ${(S.enc.items.find((i) => i.key === S.enc.best) || {}).name || S.enc.best}` : '') };
    const off = avail && !avail[e.value];
    return { value: e.value, label: e.label + (off ? ' — bu cihazda yok' : ''), disabled: !!off };
  });
}
function renderSettingsPage() {
  const p = Theme.prefs, sc = S.schema;
  const spec = { sections: [
    { id: 'rec', title: 'Kayıt', icon: 'folder', desc: 'Üretilen görüntü ve videolar varsayılan olarak buraya yazılır. İstediğin işte “Bu işe özel” bölümünden ezebilirsin.', fields: [
      { key: 'out_dir', kind: 'path_dir', label: 'Kayıt klasörü', span: 2, help: 'Klasör yoksa ilk kayıtta oluşturulur.' }] },
    { id: 'enc', title: 'Kodlama', icon: 'memory', desc: 'Video render’da kullanılacak kodlayıcı. “Otomatik” bu cihazdaki en iyisini seçer.', fields: [
      { key: 'encoder', kind: 'choice', label: 'Video kodlayıcı', span: 2, options: encoderOptions() }] },
    { id: 'src', title: 'Kaynak ve ağ', icon: 'person', fields: [
      { key: 'quality', kind: 'choice', cast: 'int', label: 'YouTube giriş akışı', options: [360, 480, 720, 1080, 1440, 2160].map((v) => ({ value: v, label: v + 'p' })), help: 'Oynatma için en fazla 720p kullanılır.' },
      { key: 'cookies', kind: 'choice', label: 'Tarayıcı çerezleri', options: [{ value: '', label: 'Kullanma' }, ...sc.browsers.map((b) => ({ value: b, label: b[0].toUpperCase() + b.slice(1) }))], help: 'Giriş / yaş kısıtlı videolar için.' },
      { key: 'font', kind: 'path_font', label: 'Özel font (TTF/OTF)', span: 2, help: 'Boş = sistem monospace fontu.' }] },
    { id: 'pv', title: 'Önizleme', icon: 'image', fields: [
      { key: 'preview_sec', kind: 'segmented', label: 'Klip önizleme süresi', span: 2, options: [3, 5, 10, 15].map((v) => ({ value: v, label: v + ' sn' })) },
      { key: 'preview_auto', kind: 'switch', label: 'Kare önizleme otomatik yenilensin', help: 'Ayar değiştikçe sağdaki kare RAM’de yeniden üretilir.', span: 2 }] },
  ] };
  const ctx = { schema: sc, toast, onChange: (k, v) => { S.settings[k] = v; saveSettings(); if (k === 'quality' || k === 'cookies') Stage.onParams(); }, onTouch() {},
    pick: (f, action, cur) => pickPath(f, action, cur) };
  const form = Form.build(spec, ctx);
  form.setAll(S.settings); form.refresh(S.settings, { errors: {}, warnings: {} }, () => false);
  Object.values(form.ctrls).forEach((c) => c.wrap.classList.remove('span-2'));          // ayarlarda tek sütun
  form.root.querySelectorAll('.grid').forEach((g) => { g.style.gridTemplateColumns = 'minmax(0,1fr)'; });
  form.root.querySelector('[data-sec=rec] .grid').append(h('button', { class: 'btn text small', type: 'button', style: 'justify-self:start', onclick: () => Bridge.call('reveal', { path: S.settings.out_dir }), html: icon('folder') + '<span>Klasörü aç</span>' }));

  const encHost = h('div', { class: 'enc-detect', id: 'enc-detect' });
  form.root.querySelector('[data-sec=enc] .grid').append(encHost);
  queueMicrotask(paintEncoders);
  if (!S.enc && !S.encBusy) setTimeout(() => loadEncoders(false), 50);

  const syncTheme = () => {                      // yerinde güncelle: sayfa yeniden kurulmaz, buton kayması / titreme olmaz
    const cur = Theme.prefs;
    seg.querySelectorAll('.seg-btn').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.v === cur.mode)));
    sw.querySelectorAll('.sw-dot').forEach((d) => { d.setAttribute('aria-pressed', String(Number(d.dataset.hue) === cur.hue)); d.style.setProperty('--c', Theme.swatch(Number(d.dataset.hue))); });
  };
  const seg = h('div', { class: 'seg', role: 'radiogroup' }, [['auto', 'Sistem'], ['light', 'Açık'], ['dark', 'Koyu']].map(([v, l]) => h('button', {
    class: 'seg-btn', type: 'button', role: 'radio', 'aria-checked': String(p.mode === v), onclick: () => { Theme.set({ mode: v }); syncTheme(); }, 'data-v': v }, l)));
  const sw = h('div', { class: 'swatches' }, Theme.SEEDS.map((sd) => h('button', {
    class: 'sw-dot', type: 'button', title: sd.name, 'data-hue': sd.hue, 'aria-pressed': String(p.hue === sd.hue), style: `--c:${Theme.swatch(sd.hue)}`,
    onclick: () => { Theme.set({ hue: sd.hue }); syncTheme(); } }, h('span', { html: icon('check') }))));
  const reduce = h('label', { class: 'switch-row', for: 'f-reduce' },
    h('span', { class: 'sw-text' }, h('b', {}, 'Animasyonları azalt'), h('small', {}, 'Geçiş efektlerini kapatır (varsayılan: açık). Efektleri görmek istersen kapat; hover’da titreme olursa tekrar aç.')),
    h('span', { class: 'switch' }, h('input', { type: 'checkbox', id: 'f-reduce', role: 'switch', checked: p.reduce ? '' : null, onchange: (e) => Theme.set({ reduce: e.target.checked }) }),
      h('span', { class: 'track' }, h('span', { class: 'thumb', html: icon('check') }))));
  const updHost = h('div', { class: 'stack', id: 'settings-updater' });
  queueMicrotask(paintSettingsUpdater);
  return h('div', { class: 'page single' }, h('div', { class: 'pane scroll' },
    h('header', { class: 'page-head' }, h('h1', {}, 'Ayarlar'), h('p', {}, 'Genel varsayılanlar. Her işte “Bu işe özel” bölümünden tek tek ezilebilir.')),
    h('div', { class: 'tools' }, form.root,
      toolCard('download', 'Güncellemeler', 'GitHub Releases üzerinden otomatik sürüm denetimi ve kurulum', updHost),
      toolCard('palette', 'Tema', 'Material You renkleri tohum renkten üretilir', h('div', { class: 'stack' }, h('div', { class: 'field-label' }, 'Mod'), seg, h('div', { class: 'field-label' }, 'Vurgu rengi'), sw, reduce)),
      toolCard('info', 'Hakkında', `ASCII Studio${S.version ? ' · v' + S.version : ''}`, h('p', { class: 'muted' }, 'Terminal tabanlı ASCII motorunun masaüstü arayüzü. Önizleme kareleri RAM’de üretilir ve diske yazılmaz; “Komutu kopyala” düğmesi eşdeğer CLI çağrısını panoya alır.')))));
}

// ── Kabuk / sahne ───────────────────────────────────────────────────────────────────────
function renderRail() {
  const item = (n) => h('button', { class: 'rail-item' + (n.badge ? ' has-badge' : ''), type: 'button', 'aria-current': String(S.page === n.id), onclick: () => go(n.id) },
    h('span', { class: 'pill', html: icon(n.icon) }), h('span', { class: 'rail-label' }, n.label));
  document.getElementById('rail').replaceChildren(h('div', { class: 'rail-top' }, NAV.map(item)), h('div', { class: 'rail-bottom' }, item({ id: 'settings', label: 'Ayarlar', icon: 'settings', badge: updNotify() })));
}
function renderPage(animate = true) {
  const stage = document.getElementById('stage'); if (!stage) return;
  Stage.dispose(); renderRail(); S.form = null;
  if (S.bootError) {
    stage.replaceChildren(h('div', { class: 'page single' }, h('div', { class: 'pane scroll' }, h('div', { class: 'boot-error' },
      h('span', { html: icon('error') }), h('h2', {}, 'Backend\'e bağlanılamadı'), h('p', {}, S.bootError),
      h('button', { class: 'btn filled', type: 'button', onclick: () => location.reload() }, 'Yeniden dene'))))); return;
  }
  const pg = S.page === 'tools' ? renderToolsPage() : S.page === 'settings' ? renderSettingsPage() : renderCommandPage(S.page);
  if (animate) pg.classList.add('enter');
  stage.replaceChildren(pg);
  if (S.schema.commands[S.page]) { S.res = { errors: {}, warnings: {}, text: '' }; refreshPreview(); paintJob(); }
}
function go(id) { if (id === S.page) return; S.page = id; persist(); renderPage(); }

function mountStudioWorkspace() {
  const viewport = document.getElementById('app-viewport');
  const scene = h('section', { id: 'studio-scene', class: 'scene studio-workspace', style: 'opacity:0;transition:opacity .3s ease' },
    h('nav', { id: 'rail', class: 'rail', 'aria-label': 'Ana gezinme' }), h('main', { id: 'stage', class: 'stage' }),
    h('aside', { id: 'update-banner', class: 'upd-banner', hidden: true, role: 'region', 'aria-label': 'Uygulama güncellemesi' }),
    h('div', { id: 'snackbar', class: 'snackbar', role: 'status', 'aria-live': 'polite' }));
  viewport.append(scene);
  bootPromise.then(() => {
    renderPage();
    requestAnimationFrame(() => { scene.style.opacity = '1'; });
    if (!S.bootError && S.updPrefs.autoCheck) setTimeout(() => checkForUpdates(true), 1500);
  })
    .then(() => Bridge.emit('ui-ready', { status: 'workspace-mounted' }));
}
function startSplashFlow() {
  // splash.js bitince onComplete çağırır; ama kapanış `transitionend` bekler. Herhangi bir sebeple gelmezse arayüz boş kalmasın:
  let done = false;
  const mount = () => { if (done) return; done = true; clearTimeout(guard); const sp = document.getElementById('splash-scene'); if (sp) sp.remove(); mountStudioWorkspace(); };
  const guard = setTimeout(mount, 7000);                       // animasyon ~4,7 sn sürer
  new SplashScene(mount).mount();
}

async function boot() {
  try {
    const r = await Bridge.call('get_bootstrap');
    S.schema = r.schema; S.version = r.version || ''; S.frozen = !!r.frozen; initState(); onJobEvents();
  } catch (e) { S.bootError = errMsg(e); }
}

document.addEventListener('DOMContentLoaded', () => {
  Theme.load(); setupWindowControls();
  bootPromise = boot();            // backend şemasını animasyon sürerken yükle
  startSplashFlow();
});
