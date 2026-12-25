/* Spectra köprüsü adaptörü. Tüm Python çağrıları buradan geçer:
     Bridge.call('preview', {command, params})   → @app.bind fonksiyonu (Promise)
     Bridge.on('job:progress', cb)               → app.emit(...) olayları (abonelik iptal fonksiyonu döner)
   Spectra penceresi dışında (tarayıcıda önizleme) window.__STUDIO_MOCK__ varsa onu kullanır. */
const Bridge = (() => {
  const fw = window.__spectra__ || window.__framework__;
  const mock = window.__STUDIO_MOCK__ || null;
  return {
    native: !!fw,
    call(method, params, opts) {
      if (fw) return fw.invoke(method, params || {}, opts);
      if (mock) return mock.call(method, params || {});
      return Promise.reject(new Error('Backend köprüsü yok: uygulama Spectra penceresi dışında çalışıyor.'));
    },
    on(name, cb) { return fw ? fw.listen(name, cb) : (mock ? mock.on(name, cb) : () => {}); },
    notify(method, params) { if (fw) fw.notify(method, params); else if (mock && mock.notify) mock.notify(method, params); },
    emit(name, payload) { if (fw) fw.emit(name, payload); },
  };
})();
