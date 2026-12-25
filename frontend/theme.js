/* Material You (Material 3) dinamik renk: tohum renk tonundan tonal palet üretir.
   Ton → OKLab L eşlemesi CIE L* ile uyumludur (nötr gri için L = ∛Y). Roller M3 baseline şemasını izler. */
const Theme = (() => {
  const SEEDS = [
    { name: 'Mor', hue: 292 }, { name: 'Mavi', hue: 255 }, { name: 'Camgöbeği', hue: 205 },
    { name: 'Yeşil', hue: 152 }, { name: 'Amber', hue: 75 }, { name: 'Gül', hue: 10 },
  ];
  const KEY = 'studio.prefs.v1';
  let prefs = { mode: 'dark', hue: 292, reduce: true };   // varsayılan: geçiş efektleri kapalı (WebKitGTK'de titreme yapabiliyor)
  const mq = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;

  const toneL = (t) => (t > 8 ? (t + 16) / 116 : Math.cbrt(t / 903.3));
  const lin2srgb = (x) => (x <= 0.0031308 ? 12.92 * x : 1.055 * Math.pow(x, 1 / 2.4) - 0.055);

  function oklch(L, C, hDeg) {
    const a = C * Math.cos(hDeg * Math.PI / 180), b = C * Math.sin(hDeg * Math.PI / 180);
    const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
    const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
    const s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
    return [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s];
  }

  /** Verilen ton (0-100) için sRGB gamutuna sığan en yüksek kroma ile hex döndürür. */
  function tone(hue, chroma, t) {
    if (t <= 0) return '#000000';
    if (t >= 100) return '#ffffff';
    const L = toneL(t);
    let c = chroma, rgb = oklch(L, c, hue);
    while (c > 0 && rgb.some((v) => v < -0.0005 || v > 1.0005)) { c -= 0.003; rgb = oklch(L, c, hue); }
    return '#' + rgb.map((v) => Math.round(Math.min(1, Math.max(0, lin2srgb(Math.max(0, v)))) * 255).toString(16).padStart(2, '0')).join('');
  }

  function scheme(hue, dark) {
    const P = (t) => tone(hue, 0.16, t), S = (t) => tone(hue, 0.045, t), T = (t) => tone(hue + 62, 0.09, t);
    const N = (t) => tone(hue, 0.012, t), NV = (t) => tone(hue, 0.022, t), E = (t) => tone(27, 0.2, t), G = (t) => tone(148, 0.13, t);
    const D = dark;
    return {
      'primary': P(D ? 80 : 40), 'on-primary': P(D ? 20 : 100), 'primary-container': P(D ? 30 : 90), 'on-primary-container': P(D ? 90 : 10),
      'secondary': S(D ? 80 : 40), 'on-secondary': S(D ? 20 : 100), 'secondary-container': S(D ? 30 : 90), 'on-secondary-container': S(D ? 90 : 10),
      'tertiary': T(D ? 80 : 40), 'on-tertiary': T(D ? 20 : 100), 'tertiary-container': T(D ? 30 : 90), 'on-tertiary-container': T(D ? 90 : 10),
      'error': E(D ? 80 : 40), 'on-error': E(D ? 20 : 100), 'error-container': E(D ? 30 : 90), 'on-error-container': E(D ? 90 : 10),
      'ok': G(D ? 80 : 40), 'ok-container': G(D ? 25 : 90), 'on-ok-container': G(D ? 90 : 10),
      'surface': N(D ? 6 : 98), 'surface-dim': N(D ? 6 : 87),
      'surface-container-lowest': N(D ? 4 : 100), 'surface-container-low': N(D ? 10 : 96), 'surface-container': N(D ? 12 : 94),
      'surface-container-high': N(D ? 17 : 92), 'surface-container-highest': N(D ? 22 : 90),
      'on-surface': N(D ? 90 : 10), 'on-surface-variant': NV(D ? 80 : 30),
      'outline': NV(D ? 60 : 50), 'outline-variant': NV(D ? 30 : 80),
      'inverse-surface': N(D ? 90 : 20), 'inverse-on-surface': N(D ? 20 : 95), 'inverse-primary': P(D ? 40 : 80),
    };
  }

  function isDark() { return prefs.mode === 'dark' || (prefs.mode === 'auto' && (!mq || mq.matches)); }

  function apply() {
    const dark = isDark(), root = document.documentElement, sc = scheme(prefs.hue, dark);
    root.classList.add('theme-switching');                         // tüm renk geçişleri aynı anda oynamasın
    root.classList.toggle('reduce-motion', !!prefs.reduce);
    setTimeout(() => root.classList.remove('theme-switching'), 80);
    for (const [k, v] of Object.entries(sc)) root.style.setProperty('--md-' + k, v);
    root.dataset.theme = dark ? 'dark' : 'light';
    root.style.colorScheme = dark ? 'dark' : 'light';
  }

  function load() {
    try { Object.assign(prefs, JSON.parse(localStorage.getItem(KEY) || '{}')); } catch (_) { /* ilk çalıştırma */ }
    apply();
    if (mq && mq.addEventListener) mq.addEventListener('change', () => prefs.mode === 'auto' && apply());
  }
  function set(patch) {
    Object.assign(prefs, patch);
    try { localStorage.setItem(KEY, JSON.stringify(prefs)); } catch (_) { /* depolama yok */ }
    apply();
  }
  return { SEEDS, load, set, get prefs() { return { ...prefs }; }, swatch: (hue) => tone(hue, 0.16, isDark() ? 80 : 40) };
})();
