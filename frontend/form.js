/* Şema → Material 3 form. Backend'in verdiği alan tanımlarından (studio.py SCHEMA) bileşen üretir.
   Her alan bir "kontrolcü" döndürür: { wrap, set(value), msg({error,warn,help}), show(bool) } */
const Form = (() => {
  const fmtNum = (v, digits) => (v == null || v === '' ? '' : String(Number(Number(v).toFixed(digits))));

  /** show_if kuralı: {key, truthy} | {key, endswith:[...]} | {key, in:[...]} */
  function visible(f, params) {
    const r = f.show_if;
    if (!r) return true;
    const v = params[r.key];
    if (r.truthy) return !!v && v !== 0 && v !== '';
    if (r.endswith) return typeof v === 'string' && r.endswith.some((e) => v.toLowerCase().endsWith(e));
    if (r.in) return r.in.includes(v);
    return true;
  }

  function msgBox() { return h('div', { class: 'tf-msg' }); }
  function setMsg(box, wrap, m) {
    const text = m.error || m.warn || m.help || '';
    if (box._t !== text) { box._t = text; box.textContent = text; }   // gereksiz DOM yazımı titreme yapar
    wrap.classList.toggle('has-error', !!m.error);
    wrap.classList.toggle('has-warn', !m.error && !!m.warn);
    if (box.hidden !== !text) box.hidden = !text;
  }

  // ── Metin / sayı / yol / renk / çözünürlük ────────────────────────────────────────────
  function textField(f, ctx) {
    const num = f.kind === 'int' || f.kind === 'float';
    const input = h('input', {
      type: num ? 'number' : 'text', id: 'f-' + f.key, placeholder: ' ', autocomplete: 'off', spellcheck: 'false',
      min: f.min, max: f.max, step: f.step || (f.kind === 'int' ? 1 : 'any'),
    });
    const actions = h('div', { class: 'tf-actions' });
    const wrap = h('div', { class: 'tf', 'data-key': f.key });
    const box = msgBox();
    const parse = () => (num ? (input.value === '' ? null : Number(input.value)) : input.value);
    const emit = () => ctx.onChange(f.key, parse());
    input.addEventListener('input', emit);
    input.addEventListener('blur', () => ctx.onTouch(f.key));

    const btn = (ic, title, fn) => h('button', { class: 'icon-btn', type: 'button', title, html: icon(ic), onclick: fn });
    const pick = (action) => async () => {
      try {
        const p = await ctx.pick(f, action, input.value);
        if (p) { input.value = p; emit(); ctx.onTouch(f.key); }
      } catch (e) { ctx.toast(e.message || 'Seçici açılamadı'); }
    };
    if (f.kind === 'path_in') actions.append(btn('file', 'Dosya seç', pick('open')), btn('folder', 'Klasör seç', pick('folder')));
    if (f.kind === 'path_out') actions.append(btn('save', 'Kaydedilecek dosyayı seç', pick('save')), btn('folder', 'Klasör seç', pick('folder')));
    if (f.kind === 'path_font') actions.append(btn('file', 'Font seç', pick('open')));
    if (f.kind === 'path_dir') actions.append(btn('folder', 'Klasör seç', pick('folder')));

    let swatch;
    if (f.kind === 'color') {
      const picker = h('input', { type: 'color', class: 'color-native', tabindex: '-1', 'aria-hidden': 'true' });
      swatch = h('button', { class: 'swatch', type: 'button', title: 'Renk seç', onclick: () => picker.click() });
      picker.addEventListener('input', () => { input.value = picker.value; emit(); ctx.onTouch(f.key); });
      actions.append(swatch, picker);
      input.addEventListener('input', () => paintSwatch());
    }
    const paintSwatch = () => {
      if (!swatch) return;
      const ok = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i.test(input.value.trim());
      swatch.style.setProperty('--c', ok ? (input.value.trim().startsWith('#') ? input.value.trim() : '#' + input.value.trim()) : 'transparent');
      swatch.classList.toggle('empty', !ok);
    };

    wrap.append(h('div', { class: 'tf-box' + (actions.children.length ? ' has-actions' : '') },
      input, h('label', { for: input.id }, f.label), actions), box);

    if (f.kind === 'res') {
      const row = h('div', { class: 'chip-row' });
      ctx.schema.resolutions.forEach((r) => row.append(h('button', {
        class: 'chip small', type: 'button', 'data-v': r, onclick: () => { input.value = input.value === r ? '' : r; emit(); syncChips(); },
      }, r)));
      const syncChips = () => row.querySelectorAll('.chip').forEach((c) => c.setAttribute('aria-pressed', c.dataset.v === input.value.trim().toLowerCase()));
      input.addEventListener('input', syncChips);
      wrap.append(row);
      wrap._sync = syncChips;
    }
    return {
      wrap,
      set(v) { input.value = v == null ? '' : v; paintSwatch(); wrap._sync && wrap._sync(); },
      msg: (m) => setMsg(box, wrap, m),
      focus: () => input.focus(),
    };
  }

  // ── Kaydırıcı ─────────────────────────────────────────────────────────────────────────
  function slider(f, ctx) {
    const digits = f.digits ?? (f.step < 1 ? 2 : 0);
    const range = h('input', { type: 'range', min: f.min, max: f.max, step: f.step, id: 'f-' + f.key });
    const out = h('output', { for: range.id });
    const reset = h('button', { class: 'icon-btn small', type: 'button', title: 'Başlangıç değerine dön', html: icon('undo') });
    const box = msgBox();
    const wrap = h('div', { class: 'slider', 'data-key': f.key },
      h('div', { class: 'slider-head' }, h('label', { for: range.id }, f.label), out, reset), range, box);
    const paint = () => {
      const v = Number(range.value);
      range.style.setProperty('--pct', ((v - f.min) / (f.max - f.min) * 100) + '%');
      out.textContent = fmtNum(v, digits) + (f.unit ? ' ' + f.unit : '');
      reset.hidden = Math.abs(v - f.initial) < 1e-9;
    };
    range.addEventListener('input', () => { paint(); ctx.onChange(f.key, Number(range.value)); });
    reset.addEventListener('click', () => { range.value = f.initial; paint(); ctx.onChange(f.key, f.initial); });
    return { wrap, set(v) { range.value = v ?? f.initial; paint(); }, msg: (m) => setMsg(box, wrap, { ...m, help: m.help }) };
  }

  // ── Anahtar ───────────────────────────────────────────────────────────────────────────
  function switchRow(f, ctx) {
    const cb = h('input', { type: 'checkbox', id: 'f-' + f.key, role: 'switch' });
    const box = msgBox();
    const wrap = h('div', { class: 'switch-wrap', 'data-key': f.key },
      h('label', { class: 'switch-row', for: cb.id },
        h('span', { class: 'sw-text' }, h('b', {}, f.label), f.help ? h('small', {}, f.help) : null),
        h('span', { class: 'switch' }, cb, h('span', { class: 'track' }, h('span', { class: 'thumb', html: icon('check') })))), box);
    cb.addEventListener('change', () => ctx.onChange(f.key, cb.checked));
    return { wrap, set(v) { cb.checked = !!v; }, msg: (m) => setMsg(box, wrap, { error: m.error, warn: m.warn }) };
  }

  // ── Segmentli buton ───────────────────────────────────────────────────────────────────
  function segmented(f, ctx) {
    const box = msgBox();
    const group = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': f.label });
    f.options.forEach((o) => group.append(h('button', {
      class: 'seg-btn', type: 'button', role: 'radio', 'data-v': o.value,
      onclick: () => { ctx.onChange(f.key, o.value); paint(o.value); },
    }, h('span', { class: 'seg-check', html: icon('check') }), o.label)));
    const paint = (v) => group.querySelectorAll('.seg-btn').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.v === String(v))));
    const wrap = h('div', { class: 'field-seg', 'data-key': f.key }, h('div', { class: 'field-label' }, f.label), group, box);
    return { wrap, set: paint, msg: (m) => setMsg(box, wrap, m) };
  }

  // ── Mod çipleri + karakter rampası önizlemesi ─────────────────────────────────────────
  function modeChips(f, ctx) {
    const box = msgBox();
    const row = h('div', { class: 'chip-row wrap' });
    const ramp = h('code', { class: 'ramp-text' });
    const hint = h('span', { class: 'ramp-hint' });
    ctx.schema.modes.forEach((m) => row.append(h('button', {
      class: 'chip', type: 'button', 'data-v': m.key, onclick: () => { ctx.onChange(f.key, m.key); paint(m.key); },
    }, h('span', { class: 'chip-check', html: icon('check') }), m.label)));
    const paint = (v) => {
      row.querySelectorAll('.chip').forEach((c) => c.setAttribute('aria-pressed', String(c.dataset.v === v)));
      const m = ctx.schema.modes.find((x) => x.key === v);
      ramp.textContent = m ? m.ramp : ''; hint.textContent = m ? m.hint : '';
    };
    const wrap = h('div', { class: 'field-chips', 'data-key': f.key },
      h('div', { class: 'field-label' }, f.label), row,
      h('div', { class: 'ramp' }, ramp, hint), box);
    return { wrap, set: paint, msg: (m) => setMsg(box, wrap, m) };
  }

  // ── Açılır seçim ──────────────────────────────────────────────────────────────────────
  function choice(f, ctx) {
    const sel = h('select', { id: 'f-' + f.key }, ...f.options.map((o) => h('option', { value: o.value, disabled: o.disabled ? '' : null }, o.label)));
    const box = msgBox();
    const wrap = h('div', { class: 'tf select', 'data-key': f.key },
      h('div', { class: 'tf-box' }, sel, h('label', { for: sel.id }, f.label), h('span', { class: 'sel-chev', html: icon('expand') })), box);
    sel.addEventListener('change', () => ctx.onChange(f.key, f.cast === 'int' && sel.value !== '' ? Number(sel.value) : sel.value));
    return { wrap, set(v) { sel.value = String(v ?? ''); }, msg: (m) => setMsg(box, wrap, m) };
  }

  const MAKERS = { slider, switch: switchRow, segmented, chips: modeChips, choice };

  // ── Bölümler (kartlar) ────────────────────────────────────────────────────────────────
  function build(spec, ctx) {
    const root = h('div', { class: 'form' });
    const ctrls = {}, fields = {}, cards = {};
    for (const sec of spec.sections) {
      const grid = h('div', { class: 'grid' });
      for (const f of sec.fields) {
        const c = (MAKERS[f.kind] || textField)(f, ctx);
        c.wrap.classList.add('field');
        if (f.span === 2) c.wrap.classList.add('span-2');
        c.wrap.dataset.field = f.key;
        ctrls[f.key] = c; fields[f.key] = f;
        c.helpText = (f.inherit && ctx.inheritHelp) ? ctx.inheritHelp(f) : (f.help || '');
        grid.append(c.wrap);
      }
      const card = h('section', { class: 'card' + (sec.collapsed ? ' collapsed' : ''), 'data-sec': sec.id },
        h('button', { class: 'card-head', type: 'button', onclick: () => card.classList.toggle('collapsed') },
          h('span', { class: 'card-ic', html: icon(sec.icon) }), h('h3', {}, sec.title), h('span', { class: 'chev', html: icon('expand') })),
        h('div', { class: 'card-body' }, h('div', { class: 'card-inner' }, sec.desc ? h('p', { class: 'card-desc' }, sec.desc) : null, grid)));
      cards[sec.id] = card;
      root.append(card);
    }
    return {
      root, ctrls, fields,
      setAll(params) { for (const k in ctrls) ctrls[k].set(params[k]); },
      /** Görünürlük + mesajlar. showErr: o alan için hatayı göster (dokunulmuş / deneme yapılmış). */
      refresh(params, res, showErr) {
        for (const k in ctrls) {
          const f = fields[k], vis = visible(f, params);
          ctrls[k].wrap.hidden = !vis;
          const err = vis && showErr(k) ? res.errors[k] : '';
          ctrls[k].msg({ error: err, warn: vis ? res.warnings[k] : '', help: ctrls[k].helpText });
        }
      },
      open(secId) { cards[secId] && cards[secId].classList.remove('collapsed'); },
    };
  }

  return { build, visible };
})();
