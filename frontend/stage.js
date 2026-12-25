/* Önizleme sahnesi (sağ panel).
   Kare : ayarlara göre tek kare (isteğe bağlı otomatik yenileme).
   Klip : N sn'lik önizleme render edilir, bitince döngüde oynar.
   Her şey RAM'de: backend kareleri VFS sanal dosyası olarak verir (res://preview/…), diske yazılmaz.
   <video> kullanılmaz; klip kareleri canvas'a çizilir (codec / özel şema desteğine bağlı değil). Önizlemede ses yoktur. */
const Stage = (() => {
  let R = null, cmd = null, frameTimer = null, probeTimer = null, sheet = null, holder = null, ctlTimer = null;
  const P = { mode: 'frame', showing: null, t: 0, dur: 0, aspect: 16 / 9, seq: Date.now(), inflight: 0, render: null, clip: null, stale: false, fs: false, probeKey: '' };
  const fmtT = (s) => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
  const hasStart = () => !!(S.params[cmd] && 'start' in S.params[cmd]);
  const getT = () => (hasStart() ? Number(S.params[cmd].start) || 0 : P.t);
  const prefs = () => S.settings;
  /** Önizleme çağrıları beklenen durumları hata fırlatmadan `{ok:false, code, message, data}` döndürür (dev hata penceresi açılmasın). */
  async function pcall(method, params, opts) {
    const r = await Bridge.call(method, params, opts);
    if (r && r.ok === false) { const e = new Error(r.message || 'Hata'); e.code = r.code; e.data = r.data; throw e; }
    return r;
  }
  const sec = () => prefs().preview_sec || 5;
  const frameW = () => 1400;                               // tek genişlik: tam ekrana geçerken yeniden render gerekmez (RAM önbelleği aynı kalır)
  const clipW = () => (P.fs ? 1280 : 960);

  function setT(v, fromForm) {
    v = Math.max(0, P.dur > 0 ? Math.min(v, Math.max(0, P.dur - 0.5)) : v);
    if (hasStart()) {
      S.params[cmd].start = Math.round(v * 10) / 10;
      if (!fromForm && S.form && S.form.ctrls.start) S.form.ctrls.start.set(S.params[cmd].start);
      if (!fromForm) schedulePreview();
    } else P.t = v;
    paintTime();
  }

  // ── Görsel durum ──────────────────────────────────────────────────────────────────
  function overlay(o) {
    const ov = R.ov; ov.hidden = !o;
    if (!o) return;
    ov.className = 'vp-overlay ' + (o.kind || '');
    ov.querySelector('.vp-ov-ic').innerHTML = o.kind === 'error' ? icon('error') : o.kind === 'busy' ? '<i class="spin"></i>' : icon(o.icon || 'info');
    ov.querySelector('p').textContent = o.text || '';
    const pr = ov.querySelector('.progress'); pr.hidden = o.percent == null; pr.firstElementChild.style.width = (o.percent || 0) + '%';
    const act = ov.querySelector('.btn'); act.hidden = !o.action; act.textContent = o.action ? o.action.label : ''; act.onclick = o.action ? o.action.fn : null;
  }
  function loading(on) { P.inflight = Math.max(0, P.inflight + (on ? 1 : -1)); if (R) R.bar.classList.toggle('on', P.inflight > 0); }
  function showMedia(kind) {            // 'canvas' | null  (kare ve klip AYNI canvas'a çizilir: <img> src değişimindeki yanıp sönme yok)
    P.showing = kind;
    R.cv.classList.toggle('on', kind === 'canvas');
    R.empty.hidden = !!kind;
  }
  function drawImg(im) {
    const cv = R.cv;
    if (cv.width !== im.naturalWidth || cv.height !== im.naturalHeight) { cv.width = im.naturalWidth; cv.height = im.naturalHeight; }
    cv.getContext('2d').drawImage(im, 0, 0);
    showMedia('canvas');
  }
  /** Klip/akış durunca: son kareyi (varsa) geri çiz, yoksa boş göster. */
  function restoreStill() { if (P.still) drawImg(P.still); else showMedia(null); }
  function setAspect(a) { if (a > 0.2 && a < 6) { P.aspect = a; R.vp.style.setProperty('--ar', a); } }

  // ── Zaman çubuğu / oynat-duraklat ─────────────────────────────────────────────────
  function paintTime(liveT) {
    const t = liveT != null ? liveT : getT();
    R.scrub.disabled = !(P.dur > 0);
    R.scrub.max = P.dur > 0 ? P.dur : 1;
    R.scrub.value = Math.min(t, P.dur || 1);
    R.scrub.style.setProperty('--pct', P.dur > 0 ? (Math.min(t, P.dur) / P.dur * 100) + '%' : '0%');
    R.tl.textContent = `${fmtT(t)} / ${P.dur > 0 ? fmtT(P.dur) : '—'}`;
  }
  function paintPP() {
    const playing = !!P.clip && !P.clip.paused;
    R.pp.innerHTML = icon(playing ? 'pause' : 'play'); R.pp.title = playing ? 'Duraklat (Boşluk)' : (P.clip ? 'Oynat (Boşluk)' : `${sec()} sn önizleme render et`);
  }
  function scheduleProbe() {
    clearTimeout(probeTimer);
    probeTimer = setTimeout(async () => {
      const p = S.params[cmd], src = (p && p.source || '').trim(), key = src + '|' + prefs().quality + '|' + prefs().cookies;
      if (!src || key === P.probeKey) return;
      P.probeKey = key;
      try {
        const r = await pcall('preview_probe', { command: cmd, params: p, settings: S.settings }, { timeout: 90000 });
        if (R) { P.dur = r.duration || 0; setAspect(r.aspect); paintTime(); }
      } catch (_) { if (R) { P.dur = 0; paintTime(); } }
    }, 650);
  }

  // ── Kare ──────────────────────────────────────────────────────────────────────────
  function errText(e) {
    const d = e && e.data;
    if (d && typeof d === 'object') { const k = Object.keys(d)[0]; return k === 'source' ? '' : d[k]; }
    return (e && e.message) || 'Üretilemedi';
  }
  const canFrame = () => !!R && S.ui.stageOpen && !P.render && !P.clip;
  async function refreshFrame(manual, retried) {
    if (!R || !S.ui.stageOpen || P.render) return;
    if (manual && P.clip) { discardClip(); }
    if (!canFrame()) return;
    const src = ((S.params[cmd] || {}).source || '').trim();
    if (!src) { P.still = null; showMedia(null); overlay(manual ? { kind: 'error', text: 'Önce bir kaynak seç' } : null); return; }
    const seq = ++P.seq; loading(true);
    try {
      const r = await pcall('preview_frame', { command: cmd, params: S.params[cmd], settings: S.settings, t: getT(), seq, width: frameW(), force: !!manual }, { timeout: 90000 });
      if (!R || seq !== P.seq || !canFrame()) return;
      await new Promise((res, rej) => { const im = new Image(); im.onload = res; im.onerror = () => rej(new Error('Kare yüklenemedi')); im.src = r.url; R.pending = im; });
      if (!R || seq !== P.seq || !canFrame()) return;
      P.still = R.pending; drawImg(P.still); overlay(null); P.stale = false;
      R.meta.textContent = `${r.cols}×${r.rows} hücre · ${r.cached ? 'önbellekten (RAM)' : r.ms + ' ms'}`;
    } catch (e) {
      if (!R || seq !== P.seq) return;
      if (e && e.code === 1006) {                                  // en güncel istek 'eski' sayıldıysa sessizce siyah kalma: yeni numarayla bir kez daha dene
        if (!retried) { P.seq = Math.max(P.seq, Date.now()); return await refreshFrame(manual, true); }
        return overlay({ kind: 'error', text: 'Kare üretilemedi, tekrar deneyin' });
      }
      const t = errText(e);
      if (t || manual) overlay({ kind: 'error', text: t || 'Kare üretilemedi' }); else if (!P.still) { showMedia(null); overlay(null); }
    } finally { loading(false); }
  }
  function scheduleFrame(delay = 420) {
    clearTimeout(frameTimer);
    if (!canFrame() || !prefs().preview_auto) return;
    frameTimer = setTimeout(() => refreshFrame(false), delay);
  }

  // ── Klip: render → döngüde oynat ──────────────────────────────────────────────────
  async function renderClip(force) {
    await discardClip(true);
    clearTimeout(frameTimer);
    overlay({ kind: 'busy', text: `${sec()} sn önizleme hazırlanıyor…`, percent: 0 });
    try {
      const r = await pcall('preview_clip', { command: cmd, params: S.params[cmd], settings: S.settings, t: getT(), seconds: sec(), fps: 15, width: clipW(), force: !!force }, { timeout: 90000 });
      if (!R) return;
      if (r.cached) { startClipPlayback(r.ready, true); return; }          // aynı ayar RAM'de: yeniden render yok
      P.render = { session: r.session }; paintActions(); paintPP();
    } catch (e) { if (!R) return; P.render = null; overlay({ kind: 'error', text: errText(e) || e.message }); paintActions(); }
  }
  function onProgress(p) { if (R && P.render && p.session === P.render.session) overlay({ kind: 'busy', text: `${sec()} sn önizleme render ediliyor… ${Math.round(p.percent)}%`, percent: p.percent }); }
  function startClipPlayback(g, cached) {
    P.render = null; P.stale = false;
    P.clip = { frames: g.frames, fps: g.fps, t0: g.t0, idx: 0, acc: 0, last: 0, paused: false, imgs: new Map(), raf: 0 };
    overlay(null); R.meta.textContent = `${g.w}×${g.h}px · ${g.frames.length} kare · ${(g.frames.length / g.fps).toFixed(1)} sn döngü${cached ? ' · önbellekten (RAM)' : ''}`;
    P.clip.raf = requestAnimationFrame(tick); paintActions(); paintPP();
  }
  function onClipReady(g) { if (R && P.render && g.session === P.render.session) startClipPlayback(g, false); }
  function onClipError(g) { if (R && P.render && g.session === P.render.session) { P.render = null; overlay({ kind: 'error', text: g.message || 'Klip üretilemedi' }); paintActions(); paintPP(); } }
  /** Sayfaya dönüşte: bu ayarlarla daha önce render edilmiş klip RAM'deyse render etmeden oynat. */
  async function restoreClip() {
    const src = ((S.params[cmd] || {}).source || '').trim();
    if (!src || !R) return false;
    try {
      const g = await Bridge.call('preview_clip_lookup', { command: cmd, params: S.params[cmd], settings: S.settings, t: getT(), seconds: sec(), fps: 15, width: clipW() });
      if (g && R && !P.clip && !P.render && P.mode === 'clip') { startClipPlayback(g, true); return true; }
    } catch (_) { /* önbellekte yok */ }
    return false;
  }
  function ensure(c, i) {
    if (c.imgs.has(i)) return c.imgs.get(i);
    const e = { img: new Image(), ok: false, bad: false };
    e.img.onload = () => { e.ok = true; }; e.img.onerror = () => { e.bad = true; };
    e.img.src = c.frames[i].url; c.imgs.set(i, e); return e;
  }
  function tick(now) {
    const c = P.clip; if (!c) return;
    c.raf = requestAnimationFrame(tick);
    const dt = c.last ? Math.min(0.25, (now - c.last) / 1000) : 0; c.last = now;
    const n = c.frames.length, win = new Set();
    for (let k = 0; k < 8; k++) win.add((c.idx + k) % n);               // önden yükle; geride kalanları serbest bırak (bellek)
    win.forEach((i) => ensure(c, i));
    for (const k of [...c.imgs.keys()]) if (!win.has(k)) c.imgs.delete(k);
    if (c.paused) return;
    const cur = c.imgs.get(c.idx);
    if (cur && !cur.ok && !cur.bad) return;                             // kare gelmeden saat ilerlemesin
    if (cur && cur.ok && c.drawn !== c.idx) draw(c, cur);
    c.acc += dt * c.fps;
    if (c.acc >= 1) { const step = Math.floor(c.acc); c.acc -= step; c.idx = (c.idx + step) % n; const e = ensure(c, c.idx); if (e.ok) draw(c, e); }
  }
  function draw(c, e) {
    const cv = R.cv, im = e.img;
    if (cv.width !== im.naturalWidth || cv.height !== im.naturalHeight) { cv.width = im.naturalWidth; cv.height = im.naturalHeight; }
    cv.getContext('2d').drawImage(im, 0, 0); c.drawn = c.idx;
    if (P.showing !== 'canvas') showMedia('canvas');
    const tt = c.t0 + c.idx / c.fps, k = Math.floor(tt * 2);
    if (k !== c.pk) { c.pk = k; paintTime(tt); }               // her karede yerleşimi yeniden hesaplatma
  }
  function discardClip(keepOverlay) {
    let pr = Promise.resolve();
    const hadClip = !!P.clip;
    if (P.clip) { cancelAnimationFrame(P.clip.raf); P.clip = null; }
    if (P.render) pr = Bridge.call('preview_stop').catch(() => {});
    P.render = null;
    if (R) { if (hadClip) restoreStill(); if (!keepOverlay) overlay(null); paintActions(); paintPP(); }
    return pr;
  }
  function stopAll() { clearTimeout(frameTimer); return discardClip(); }

  function shift(delta) {
    const base = P.clip ? P.clip.t0 + P.clip.idx / P.clip.fps : getT();
    setT(base + delta);
    if (P.clip) { P.stale = true; paintActions(); } else if (P.mode === 'frame') scheduleFrame(0);
  }
  function onPlayPause() {
    if (P.clip) { P.clip.paused = !P.clip.paused; P.clip.last = 0; paintPP(); return; }
    if (P.render) return;
    if (P.mode !== 'clip') setMode('clip', true);
    renderClip(false);
  }

  // ── Tam ekran ─────────────────────────────────────────────────────────────────────
  function fsControls() { R.player.classList.add('show-ctl'); clearTimeout(ctlTimer); ctlTimer = setTimeout(() => P.fs && R.player.classList.remove('show-ctl'), 2600); }
  function setFs(on) {
    if (!R || on === P.fs) return;
    P.fs = on;
    if (on) { holder = document.createComment('player'); R.player.before(holder); document.body.append(R.player); fsControls(); }
    else { clearTimeout(ctlTimer); if (holder) { holder.replaceWith(R.player); holder = null; } R.player.classList.remove('show-ctl'); }
    R.player.classList.toggle('fs', on); R.fsBtn.innerHTML = icon(on ? 'fullscreen_exit' : 'fullscreen');
    Bridge.call('window.fullscreen', { on }).catch(() => {});          // pencereyi de tam ekran yap
  }
  function onKey(e) {
    if (!R) return;
    const tag = (e.target && e.target.tagName) || '';
    if (/INPUT|TEXTAREA|SELECT/.test(tag) && e.target.type !== 'range') return;
    if (e.key === 'Escape' && P.fs) { e.preventDefault(); return setFs(false); }
    if (!P.fs && !P.clip) return;
    if (e.key === ' ') { e.preventDefault(); onPlayPause(); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); shift(-5); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); shift(5); }
    else if (e.key === 'f' || e.key === 'F') { e.preventDefault(); setFs(!P.fs); }
    if (P.fs) fsControls();
  }

  function init() {
    Bridge.on('preview:progress', (p) => onProgress(p));
    Bridge.on('preview:clip-ready', (g) => onClipReady(g));
    Bridge.on('preview:clip-error', (g) => onClipError(g));
    document.addEventListener('keydown', onKey);
  }

  // ── Arayüz ────────────────────────────────────────────────────────────────────────
  function setMode(m, silent) {
    if (P.mode === m) return;
    stopAll(); P.mode = m; (S.ui.pvMode = S.ui.pvMode || {})[cmd] = m; saveUi(); overlay(null);
    R.modes.querySelectorAll('.seg-btn').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.v === m)));
    restoreStill();
    paintActions();
    if (!silent && m === 'frame') refreshFrame(false);
  }
  function paintActions() {
    const a = R.actions, m = P.mode;
    a.replaceChildren();
    if (m === 'frame') {
      a.append(h('button', { class: 'btn tonal small', type: 'button', onclick: () => refreshFrame(true), html: icon('image') + '<span>Kareyi render et</span>' }),
        h('label', { class: 'mini-switch' }, h('input', { type: 'checkbox', checked: prefs().preview_auto ? '' : null, onchange: (e) => { S.settings.preview_auto = e.target.checked; saveSettings(); if (e.target.checked) scheduleFrame(0); } }),
          h('span', { class: 'track' }, h('span', { class: 'thumb' })), h('span', {}, 'Otomatik')));
    } else {
      const busy = !!P.render;
      a.append(h('button', { class: 'btn tonal small', type: 'button', onclick: busy ? () => discardClip() : () => renderClip(!!P.clip && !P.stale),
        html: icon(busy ? 'stop' : 'movie') + `<span>${busy ? 'İptal' : P.clip ? 'Yeniden render et' : `${sec()} sn önizleme render et`}</span>` }),
        h('span', { class: 'hint' }, P.stale ? 'Ayarlar veya zaman değişti — yeniden render et' : P.clip ? 'Döngüde oynuyor · ses yok' : 'Render sonrası döngüde oynar · ses yok'));
    }
  }

  function build(cmdId) {
    cmd = cmdId; S.ui.pvMode = S.ui.pvMode || {};
    const spec = S.schema.commands[cmd];
    P.mode = S.ui.pvMode[cmd] === 'clip' || S.ui.pvMode[cmd] === 'live' ? 'clip' : 'frame';
    Object.assign(P, { showing: null, probeKey: '', dur: 0, render: null, clip: null, stale: false, fs: false, inflight: 0, still: null });
    const cv = h('canvas', { class: 'vp-canvas', width: 16, height: 9 });
    const bar = h('div', { class: 'vp-bar' });
    const ov = h('div', { class: 'vp-overlay', hidden: true }, h('div', { class: 'vp-ov-ic' }), h('p'), h('div', { class: 'progress' }, h('i')), h('button', { class: 'btn tonal small', type: 'button', hidden: true }));
    const empty = h('div', { class: 'vp-empty' }, h('span', { html: icon('image') }), h('p', {}, 'Kaynak seçtiğinde önizleme burada görünür'));
    const vp = h('div', { class: 'viewport' }, cv, bar, ov, empty);
    vp.style.setProperty('--ar', P.aspect);
    vp.addEventListener('dblclick', () => setFs(!P.fs));
    vp.addEventListener('mousemove', () => { if (P.fs) fsControls(); });
    const scrub = h('input', { type: 'range', class: 'scrub', min: 0, max: 1, step: 0.1, value: 0, 'aria-label': 'Kaynak zamanı' });
    const tl = h('span', { class: 'tl' }, '0:00 / —');
    const ib = (ic, title, fn) => h('button', { class: 'icon-btn small', type: 'button', title, html: icon(ic), onclick: fn });
    const back = ib('rewind', '5 sn geri (←)', () => shift(-5)), fwd = ib('forward', '5 sn ileri (→)', () => shift(5));
    const pp = ib('play', 'Önizleme', onPlayPause);
    const fsBtn = ib('fullscreen', 'Tam ekran (F)', () => setFs(!P.fs));
    const meta = h('span', { class: 'st-meta' });
    const modes = h('div', { class: 'seg mini', role: 'radiogroup', 'aria-label': 'Önizleme türü' }, [['frame', 'Kare'], ['clip', 'Klip']].map(([v, l]) =>
      h('button', { class: 'seg-btn', type: 'button', role: 'radio', 'data-v': v, 'aria-checked': String(P.mode === v), onclick: () => setMode(v) }, l)));
    const actions = h('div', { class: 'st-actions' });
    const toggle = h('button', { class: 'icon-btn st-toggle', type: 'button', title: 'Önizlemeyi aç / kapat', html: icon('chevron'),
      onclick: () => { S.ui.stageOpen = !S.ui.stageOpen; saveUi(); apply(); if (S.ui.stageOpen) refreshFrame(false); else stopAll(); } });
    const closed = h('div', { class: 'st-closed' }, h('span', { html: icon('image') }), h('p', {}, 'Önizleme kapalı'),
      h('button', { class: 'btn tonal small', type: 'button', onclick: () => toggle.click() }, 'Önizlemeyi aç'));
    const player = h('div', { class: 'player' }, vp, h('div', { class: 'transport' }, back, pp, fwd, scrub, tl, fsBtn));
    const body = h('div', { class: 'st-body' }, player, actions);

    const keysHint = spec.engine === 'play' ? h('p', { class: 'keys-hint' }, S.schema.player_keys.map((k) => `${k.k.replace(/\s+/g, ' ')} ${k.d.toLowerCase()}`).join(' · ')) : null;
    const dock = h('div', { class: 'run-dock' },
      h('div', { class: 'dock-row' }, h('button', { class: 'btn filled run', id: 'run-btn', type: 'button', onclick: onRun }),
        h('button', { class: 'icon-btn tall', type: 'button', title: 'Eşdeğer komutu kopyala', html: icon('copy'), onclick: () => copyText(S.res.text) }),
        h('button', { class: 'icon-btn tall', type: 'button', title: 'Günlük', html: icon('terminal'), onclick: () => openLogSheet() })),
      keysHint,
      h('section', { class: 'job', id: 'job-box', hidden: true },
        h('div', { class: 'job-head' }, h('b', { class: 'job-title' }), h('span', { class: 'job-file' })),
        h('div', { class: 'progress' }, h('i')), h('div', { class: 'job-stats' }), h('div', { class: 'job-result', hidden: true })));

    const pane = h('aside', { class: 'pane stage-pane' }, h('header', { class: 'st-head' }, toggle, h('b', {}, 'Önizleme'), modes, meta), closed, body, dock);
    R = { pane, vp, cv, bar, ov, empty, scrub, tl, pp, fsBtn, meta, modes, actions, player };
    scrub.addEventListener('input', () => setT(Number(scrub.value), false));
    scrub.addEventListener('change', () => { if (P.clip) { P.stale = true; paintActions(); } else scheduleFrame(0); });
    apply(); paintActions(); paintTime(); paintPP(); scheduleProbe();
    if (S.ui.stageOpen) { if (P.mode === 'clip') restoreClip().then((ok) => { if (!ok && R) scheduleFrame(0); }); else scheduleFrame(120); }
    return pane;
  }
  function apply() { R.pane.classList.toggle('closed', !S.ui.stageOpen); }

  function openLogSheet() {
    if (sheet) { sheet.remove(); sheet = null; return; }
    const log = h('div', { class: 'log', tabindex: '0' });
    sheet = h('div', { class: 'sheet' }, h('div', { class: 'sheet-head' }, h('b', {}, 'Günlük'),
      h('button', { class: 'icon-btn small', type: 'button', title: 'Temizle', html: icon('close'), onclick: () => { S.logs = []; resetLogs(); } }),
      h('button', { class: 'btn text small', type: 'button', onclick: () => { sheet.remove(); sheet = null; } }, 'Kapat')), log);
    R.pane.append(sheet); renderLogsInto(log);
  }

  function dispose() {
    clearTimeout(frameTimer); clearTimeout(probeTimer); clearTimeout(ctlTimer);
    if (R) { if (P.fs) setFs(false); stopAll(); if (R.player.parentNode === document.body) R.player.remove(); }
    R = null; sheet = null; holder = null;
  }
  return { init, build, dispose, openLogSheet, stopAll,
           onParams() { if (!R) return; scheduleProbe(); if (P.clip) { P.stale = true; paintActions(); } else scheduleFrame(); }, get active() { return !!R; } };
})();
