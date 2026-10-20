/* ASCII Studio — ana uygulama. Giriş animasyonu (splash.js) aynen korunur; bittiğinde çalışma alanı bağlanır. */
const LS_KEY = 'studio.params.v1';
const NAV = [
  { id: 'play', label: 'Oynat', icon: 'play' },
  { id: 'snapshot', label: 'Görüntü', icon: 'image' },
  { id: 'render', label: 'Video', icon: 'movie' },
  { id: 'tools', label: 'Araçlar', icon: 'build' },
];
const LOG_MAX = 1500;

const S = {
  schema: null, bootError: null, page: 'play',
  params: {}, touched: {}, attempted: {}, res: { errors: {}, warnings: {}, text: '' },
  form: null, job: null, logs: [], sys: null, enc: null, encBusy: false, root: null,
};
let bootPromise = null, saveTimer = null, prevTimer = null, prevSeq = 0, toastTimer = null;

// ── Pencere kontrolleri ─────────────────────────────────────────────────────────────────
function setupWindowControls() {
  const bind = (id, m) => { const b = document.getElementById(id); if (b) b.addEventListener('click', () => Bridge.notify(m)); };
  bind('btn-min', 'window.minimize'); bind('btn-max', 'window.toggleMaximize'); bind('btn-close', 'window.close');
}

// ── Kalıcılık ───────────────────────────────────────────────────────────────────────────
function loadSaved() { try { return JSON.parse(localStorage.getItem(LS_KEY) || '{}'); } catch (_) { return {}; } }
function persist() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => { try { localStorage.setItem(LS_KEY, JSON.stringify({ params: S.params, page: S.page })); } catch (_) { /* yok */ } }, 300);
}
function initParams() {
  const saved = loadSaved();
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
  toast('Panoya kopyalandı', 1800);
}
const fmtSec = (s) => (s >= 60 ? `${Math.floor(s / 60)} dk ${Math.round(s % 60)} sn` : `${s} sn`);
const errMsg = (e) => (e && e.message) || String(e);
const nErr = () => Object.keys(S.res.errors).length;

// ── Önizleme / doğrulama ────────────────────────────────────────────────────────────────
function schedulePreview() { clearTimeout(prevTimer); prevTimer = setTimeout(refreshPreview, 110); persist(); }
async function refreshPreview() {
  const cmd = S.page, seq = ++prevSeq;
  if (!S.schema.commands[cmd]) return;
  try {
    const r = await Bridge.call('preview', { command: cmd, params: S.params[cmd] });
    if (seq !== prevSeq || cmd !== S.page) return;
    S.res = r; paintPreview();
  } catch (e) { toast('Önizleme alınamadı: ' + errMsg(e)); }
}
const showErr = (k) => S.attempted[S.page] || !!S.touched[S.page][k];
function paintPreview() {
  if (S.form) S.form.refresh(S.params[S.page], S.res, showErr);
  const code = document.getElementById('cmd-text'); if (code) code.textContent = S.res.text;
  const chip = document.getElementById('issue-chip');
  if (chip) {
    const e = Object.keys(S.res.errors).filter(showErr).length, w = Object.keys(S.res.warnings).length;
    chip.hidden = !e && !w; chip.className = 'status-chip ' + (e ? 'err' : 'warn');
    chip.innerHTML = icon(e ? 'error' : 'warn') + `<span>${e ? e + ' hata' : w + ' uyarı'}</span>`;
  }
  paintJob();
}

// ── İş yürütme ──────────────────────────────────────────────────────────────────────────
const jobBusy = () => !!(S.job && S.job.running);
async function onRun() {
  const cmd = S.page;
  if (jobBusy()) { Bridge.call('cancel_job', { force: false }).catch((e) => toast(errMsg(e))); toast('Durduruluyor…', 2000); return; }
  S.attempted[cmd] = true; await refreshPreview();
  if (nErr()) {
    toast('Önce işaretli alanları düzeltin');
    const k = Object.keys(S.res.errors).find((x) => S.form.ctrls[x]);
    if (k) { S.form.ctrls[k].wrap.scrollIntoView({ block: 'center', behavior: 'smooth' }); S.form.ctrls[k].focus && S.form.ctrls[k].focus(); }
    return;
  }
  try {
    const r = await Bridge.call('start_job', { command: cmd, params: S.params[cmd] });
    if (r.mode === 'terminal') toast(`Oynatıcı ${r.terminal} içinde açıldı`);
  } catch (e) {
    if (e.data && typeof e.data === 'object') { S.attempted[cmd] = true; await refreshPreview(); }
    toast(errMsg(e));
  }
}
function onJobEvents() {
  Bridge.on('job:start', (p) => { S.logs = []; S.job = { id: p.id, command: p.label, running: true, progress: null, done: null }; resetLogs(); paintJob(); });
  Bridge.on('job:log', (p) => { if (S.job && p.id === S.job.id) pushLogs(p.lines); });
  Bridge.on('job:progress', (p) => { if (S.job && p.id === S.job.id) { S.job.progress = p; paintJob(); } });
  Bridge.on('job:done', (p) => {
    if (!S.job || p.id !== S.job.id) return;
    S.job.running = false; S.job.done = p; paintJob();
    if (S.job.command === 'update-ytdlp') { if (p.ok) toast('yt-dlp güncellendi'); loadSystem(true); }
    else toast(p.cancelled ? 'İş durduruldu' : p.ok ? 'Tamamlandı' : 'İş hata ile bitti — günlüğe bakın', 3500);
  });
}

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

/** Çalışan işin tüm görünümlerini (buton, ilerleme, sonuç) günceller. */
function paintJob() {
  const j = S.job, cmd = S.page, own = j && j.command === cmd;
  const rp = document.querySelector('.run-pane'); if (rp) rp.classList.toggle('has-job', !!(own && j));
  const run = document.getElementById('run-btn');
  if (run) {
    const busyOther = jobBusy() && !own, stopping = jobBusy() && own;
    const key = `${busyOther}|${stopping}|${cmd}`;
    run.disabled = busyOther;
    run.classList.toggle('stop', stopping);
    if (run.dataset.k !== key) {          // her ilerleme olayında yeniden yazmak tıklamayı düşürür
      run.dataset.k = key;
      const spec = S.schema.commands[cmd];
      run.innerHTML = stopping ? icon('stop') + '<span>Durdur</span>' : icon(cmd === 'play' ? 'terminal' : 'play') + `<span>${busyOther ? 'Başka iş çalışıyor' : spec.run_label}</span>`;
    }
  }
  const box = document.getElementById('job-box');
  if (box) {
    box.hidden = !(own && j);
    if (own && j) {
      const p = j.progress, bar = box.querySelector('.progress'), fill = bar.firstElementChild;
      bar.classList.toggle('indet', j.running && !p);
      bar.classList.toggle('done', !!j.done);
      fill.style.width = (j.done ? (j.done.ok ? 100 : (p ? p.percent : 0)) : (p ? p.percent : 0)) + '%';
      box.querySelector('.job-title').textContent = j.running ? (p ? `${p.percent.toFixed(1)}%` : 'Hazırlanıyor…') :
        j.done.cancelled ? 'Durduruldu' : j.done.ok ? 'Tamamlandı' : 'Hata ile bitti';
      box.querySelector('.job-stats').innerHTML = p ? [['FPS', p.fps.toFixed(1)], ['Hız', 'x' + p.speed.toFixed(2)], ['Kare', `${p.frames}/${p.total_frames}`],
        ['Süre', `${p.pos}/${p.total}`], ['Kalan', p.eta]].map(([k, v]) => `<span><em>${k}</em>${v}</span>`).join('') : '';
      const res = box.querySelector('.job-result');
      res.hidden = !j.done;
      if (j.done && res.dataset.k !== String(j.id)) {
        res.dataset.k = String(j.id);
        const d = j.done, first = d.outputs[0], single = d.outputs.length === 1;
        res.className = 'job-result ' + (d.ok ? 'ok' : d.cancelled ? 'warn' : 'err');
        res.replaceChildren(...[
          h('span', { html: icon(d.ok ? 'check' : d.cancelled ? 'warn' : 'error') }),
          h('div', { class: 'jr-text' }, h('b', {}, d.ok ? (single ? first.split(/[\\/]/).pop() : 'Tüm dosyalar hazır') : d.cancelled ? 'Kullanıcı durdurdu' : 'İş başarısız'),
            h('small', {}, `${fmtSec(d.elapsed)}${d.outputs.length > 1 ? ` · ${d.outputs.length} dosya` : ''}`)),
          d.outputs.length || d.ok ? h('button', { class: 'btn tonal small', type: 'button', onclick: () => Bridge.call('reveal', { path: first || d.cwd }), html: icon('folder') + '<span>Klasörde göster</span>' }) : null,
          single && d.ok ? h('button', { class: 'btn text small', type: 'button', onclick: () => Bridge.call('open_path', { path: first }), html: icon('open') + '<span>Aç</span>' }) : null].filter(Boolean));
      }
    }
  }
  // Araçlar sayfası: yt-dlp kartı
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
    schema: S.schema, toast,
    onChange: (k, v) => { S.params[cmd][k] = v; S.touched[cmd][k] = true; schedulePreview(); },
    onTouch: (k) => { S.touched[cmd][k] = true; paintPreview(); },
    pick: (f, action, current) => {
      const kind = action;
      const filters = f.kind === 'path_font' ? [{ name: 'Fontlar', exts: ['ttf', 'otf', 'ttc'] }] :
        kind === 'open' ? [{ name: 'Video ve görüntüler', exts: ['mp4', 'mkv', 'avi', 'mov', 'gif', 'webm', 'png', 'jpg', 'jpeg', 'bmp', 'webp'] }, { name: 'Liste', exts: ['txt'] }] :
        kind === 'save' ? (cmd === 'render' ? [{ name: 'Video', exts: ['mp4', 'gif'] }] : [{ name: 'Görüntü / metin', exts: ['png', 'jpg', 'webp', 'bmp', 'txt', 'ansi', 'html'] }]) : [];
      const titles = { open: 'Kaynak seç', folder: 'Klasör seç', save: 'Çıktıyı kaydet' };
      return Bridge.call('pick_path', { kind, title: f.kind === 'path_font' ? 'Font seç' : titles[kind], filters, default: current || '' });
    },
  };
  S.form = Form.build(spec, ctx);
  S.form.setAll(S.params[cmd]);

  const keys = cmd === 'play' ? h('section', { class: 'run-card keys' },
    h('div', { class: 'rc-title', html: icon('keyboard') + '<span>Oynatıcı tuşları</span>' }),
    h('div', { class: 'keys-grid' }, S.schema.player_keys.flatMap((k) => [h('kbd', {}, k.k), h('span', {}, k.d)]))) : null;
  const jobBox = cmd === 'play' ? null : h('section', { class: 'run-card job', id: 'job-box', hidden: true },
    h('div', { class: 'job-head' }, h('b', { class: 'job-title' })),
    h('div', { class: 'progress' }, h('i')), h('div', { class: 'job-stats' }), h('div', { class: 'job-result', hidden: true }));
  const logBox = cmd === 'play' ? null : h('section', { class: 'run-card logcard' },
    h('div', { class: 'rc-title' }, h('span', { html: icon('terminal') }), h('span', {}, 'Günlük'),
      h('button', { class: 'icon-btn small', type: 'button', title: 'Günlüğü temizle', html: icon('close'), onclick: () => { S.logs = []; resetLogs(); } })),
    h('div', { class: 'log', tabindex: '0' }));

  const run = h('aside', { class: 'pane run-pane' },
    h('section', { class: 'run-card cmd' },
      h('div', { class: 'rc-title' }, h('span', { html: icon('terminal') }), h('span', {}, 'Komut'), h('span', { id: 'issue-chip', class: 'status-chip', hidden: true }),
        h('button', { class: 'icon-btn small', type: 'button', title: 'Komutu kopyala', html: icon('copy'), onclick: () => copyText(S.res.text) })),
      h('pre', { class: 'cmd-text' }, h('code', { id: 'cmd-text' }, S.res.text || '…'))),
    h('button', { class: 'btn filled run', id: 'run-btn', type: 'button', onclick: onRun }),
    keys, jobBox, logBox);

  const page = h('div', { class: 'page cmd-page' },
    h('div', { class: 'pane form-pane' },
      h('header', { class: 'page-head' }, h('h1', {}, spec.title), h('p', {}, spec.subtitle)), S.form.root), run);
  const logEl = page.querySelector('.log'); if (logEl) renderLogsInto(logEl);
  return page;
}

// ── Sayfa: araçlar ──────────────────────────────────────────────────────────────────────
async function loadSystem(force) {
  if (S.sys && !force) return;
  try { S.sys = await Bridge.call('system_info'); } catch (e) { toast(errMsg(e)); }
  if (S.page === 'tools') renderToolsBody();
}
async function loadEncoders(refresh) {
  S.encBusy = true; renderToolsBody();
  try { S.enc = await Bridge.call('list_encoders', { refresh: !!refresh }, { timeout: 120000 }); } catch (e) { toast(errMsg(e)); }
  S.encBusy = false; if (S.page === 'tools') renderToolsBody();
}
function toolCard(ic, title, sub, body, actions) {
  return h('section', { class: 'card static' },
    h('div', { class: 'card-head static' }, h('span', { class: 'card-ic', html: icon(ic) }),
      h('div', { class: 'ch-text' }, h('h3', {}, title), sub ? h('small', {}, sub) : null), actions || null),
    h('div', { class: 'card-pad' }, body));
}
function renderToolsBody() {
  const host = document.getElementById('tools-body'); if (!host) return;
  const sys = S.sys, enc = S.enc;
  const sysBody = !sys ? h('p', { class: 'muted' }, 'Denetleniyor…') : h('div', { class: 'rows' },
    sys.tools.map((t) => h('div', { class: 'row' },
      h('span', { class: 'dot ' + (t.ok ? 'ok' : 'err'), html: icon(t.ok ? 'check' : 'close') }),
      h('div', { class: 'row-text' }, h('b', {}, t.name), h('small', {}, t.ok ? (t.version || t.path) : (t.name === 'yt-dlp' ? 'Kurulu değil — pip install yt-dlp' : 'Bulunamadı — PATH\'e ekleyin'))))),
    h('div', { class: 'row' }, h('span', { class: 'dot info', html: icon('file') }),
      h('div', { class: 'row-text' }, h('b', {}, 'Sistem monospace fontu'), h('small', {}, sys.font.name + (sys.font.path ? ' · ' + sys.font.path : '')))),
    h('div', { class: 'row' }, h('span', { class: 'dot info', html: icon('info') }),
      h('div', { class: 'row-text' }, h('b', {}, sys.os), h('small', {}, 'Python ' + sys.python + (sys.frozen ? ' · paketli sürüm' : '')))));
  const encBody = S.encBusy ? h('div', { class: 'busy' }, h('div', { class: 'progress indet' }, h('i')), h('small', { class: 'muted' }, 'Kodlayıcılar test ediliyor…')) :
    !enc ? h('p', { class: 'muted' }, 'Henüz algılanmadı. GPU/CPU kodlayıcıları denemek birkaç saniye sürer.') :
      h('div', { class: 'rows' }, enc.items.map((i) => h('div', { class: 'row' },
        h('span', { class: 'dot ' + (i.available ? 'ok' : 'off'), html: icon(i.available ? 'check' : 'close') }),
        h('div', { class: 'row-text' }, h('b', {}, i.name), h('small', {}, `${i.key} · ${i.codec}`)),
        i.key === enc.best ? h('span', { class: 'status-chip ok' }, 'Önerilen') : null)));
  host.replaceChildren(
    toolCard('build', 'Sistem durumu', 'ffmpeg, ffprobe, ffplay ve yt-dlp', sysBody,
      h('button', { class: 'btn text small', type: 'button', onclick: () => loadSystem(true), html: icon('replay') + '<span>Yenile</span>' })),
    toolCard('memory', 'Kodlayıcılar', 'Donanım ve CPU video kodlayıcıları', encBody,
      h('button', { class: 'btn tonal small', type: 'button', disabled: S.encBusy, onclick: () => loadEncoders(!!enc), html: icon('memory') + `<span>${enc ? 'Yeniden algıla' : 'Algıla'}</span>` })),
    toolCard('download', 'yt-dlp', 'YouTube çözümleme bozulursa ilk çare', h('div', { class: 'stack' },
      h('p', { class: 'muted' }, 'En güncel sürümü kurar. Paketli sürümde güncelleme uygulama güncellemesiyle gelir.'),
      h('div', { class: 'log small', tabindex: '0' })),
      h('button', { class: 'btn tonal small', id: 'ytdlp-btn', type: 'button', onclick: () => Bridge.call('update_ytdlp').catch((e) => toast(errMsg(e))) })));
  const lg = host.querySelector('.log'); if (lg && S.job && S.job.command === 'update-ytdlp') renderLogsInto(lg);
  paintJob();
}
function renderToolsPage() {
  const page = h('div', { class: 'page single' }, h('div', { class: 'pane scroll' },
    h('header', { class: 'page-head' }, h('h1', {}, 'Araçlar'), h('p', {}, 'Bağımlılıklar, kodlayıcılar ve bakım.')),
    h('div', { id: 'tools-body', class: 'tools' })));
  queueMicrotask(() => { renderToolsBody(); loadSystem(false); });
  return page;
}

// ── Sayfa: ayarlar ──────────────────────────────────────────────────────────────────────
function renderSettingsPage() {
  const p = Theme.prefs;
  const modes = [['auto', 'Sistem'], ['light', 'Açık'], ['dark', 'Koyu']];
  const seg = h('div', { class: 'seg', role: 'radiogroup' }, modes.map(([v, l]) => h('button', {
    class: 'seg-btn', type: 'button', role: 'radio', 'aria-checked': String(p.mode === v),
    onclick: () => { Theme.set({ mode: v }); renderStage(); }, 'data-v': v,
  }, h('span', { class: 'seg-check', html: icon('check') }), l)));
  const sw = h('div', { class: 'swatches' }, Theme.SEEDS.map((s) => h('button', {
    class: 'sw-dot', type: 'button', title: s.name, 'aria-pressed': String(p.hue === s.hue),
    style: `--c:${Theme.swatch(s.hue)}`, onclick: () => { Theme.set({ hue: s.hue }); renderStage(); },
  }, h('span', { html: icon('check') }))));
  return h('div', { class: 'page single' }, h('div', { class: 'pane scroll' },
    h('header', { class: 'page-head' }, h('h1', {}, 'Ayarlar'), h('p', {}, 'Görünüm ve uygulama bilgisi.')),
    h('div', { class: 'tools' },
      toolCard('palette', 'Tema', 'Material You renkleri tohum renkten üretilir', h('div', { class: 'stack' },
        h('div', { class: 'field-label' }, 'Mod'), seg, h('div', { class: 'field-label' }, 'Vurgu rengi'), sw)),
      toolCard('replay', 'Giriş animasyonu', 'Açılış sahnesini yeniden izle', h('button', {
        class: 'btn tonal', id: 'btn-replay-splash', type: 'button', 'data-py-no-drag': true, onclick: replaySplash, html: icon('replay') + '<span>Animasyonu tekrar oynat</span>' })),
      toolCard('info', 'Hakkında', 'ASCII Studio', h('p', { class: 'muted' },
        'Terminal tabanlı ASCII oynatıcı ve render motorunun masaüstü arayüzü. Komut satırı bayraklarının tamamı arayüzde karşılık bulur; her sayfadaki “Komut” kartı eşdeğer CLI çağrısını gösterir.')))));
}

// ── Kabuk / sahne ───────────────────────────────────────────────────────────────────────
function renderRail() {
  const item = (n) => h('button', { class: 'rail-item', type: 'button', 'aria-current': String(S.page === n.id), onclick: () => go(n.id) },
    h('span', { class: 'pill', html: icon(n.icon) }), h('span', { class: 'rail-label' }, n.label));
  const rail = document.getElementById('rail');
  rail.replaceChildren(h('div', { class: 'rail-top' }, NAV.map(item)), h('div', { class: 'rail-bottom' }, item({ id: 'settings', label: 'Ayarlar', icon: 'settings' })));
}
function renderStage() {
  const stage = document.getElementById('stage'); if (!stage) return;
  renderRail(); S.form = null;
  if (S.bootError) {
    stage.replaceChildren(h('div', { class: 'page single' }, h('div', { class: 'pane scroll' }, h('div', { class: 'boot-error' },
      h('span', { html: icon('error') }), h('h2', {}, 'Backend\'e bağlanılamadı'), h('p', {}, S.bootError),
      h('button', { class: 'btn filled', type: 'button', onclick: () => location.reload() }, 'Yeniden dene'))))); return;
  }
  const pg = S.page === 'tools' ? renderToolsPage() : S.page === 'settings' ? renderSettingsPage() : renderCommandPage(S.page);
  stage.replaceChildren(pg);
  if (S.schema.commands[S.page]) { S.res = { errors: {}, warnings: {}, text: '' }; refreshPreview(); paintJob(); }
}
function go(id) { if (id === S.page) return; S.page = id; persist(); renderStage(); }

function mountStudioWorkspace() {
  const viewport = document.getElementById('app-viewport');
  const scene = h('section', { id: 'studio-scene', class: 'scene studio-workspace', style: 'opacity:0;transition:opacity .3s ease' },
    h('nav', { id: 'rail', class: 'rail', 'aria-label': 'Ana gezinme' }), h('main', { id: 'stage', class: 'stage' }),
    h('div', { id: 'snackbar', class: 'snackbar', role: 'status', 'aria-live': 'polite' }));
  viewport.append(scene);
  bootPromise.then(() => { renderStage(); requestAnimationFrame(() => { scene.style.opacity = '1'; }); })
    .then(() => Bridge.emit('ui-ready', { status: 'workspace-mounted' }));
}
function replaySplash() {
  const scene = document.getElementById('studio-scene'); if (!scene) return startSplashFlow();
  scene.style.opacity = '0';
  setTimeout(() => { scene.remove(); startSplashFlow(); }, 200);
}
function startSplashFlow() { new SplashScene(() => mountStudioWorkspace()).mount(); }

async function boot() {
  try {
    const r = await Bridge.call('get_bootstrap');
    S.schema = r.schema; initParams(); onJobEvents();
  } catch (e) { S.bootError = errMsg(e); }
}

document.addEventListener('DOMContentLoaded', () => {
  Theme.load(); setupWindowControls();
  bootPromise = boot();            // backend şemasını animasyon sürerken yükle
  startSplashFlow();
});
