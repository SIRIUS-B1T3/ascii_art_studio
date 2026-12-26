import sys
from pathlib import Path

# ── Import yollarını tanımla ──────────────────────────────────────────────────
_HERE = Path(__file__).resolve().parent
for _p in [str(_HERE), str(_HERE / "engine"), str(_HERE / "engine" / "core")]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

# ── Motor (worker) modu: paketli sürümde uygulamanın kendisi motor olarak çalışır ─────────────
if len(sys.argv) > 1 and sys.argv[1] == "--fw-engine":
    sys.argv = [sys.argv[0], *sys.argv[2:]]
    try:
        from backend.engine import engine_cli
    except ImportError:
        try:
            from .engine import engine_cli
        except ImportError:
            import engine_cli
    engine_cli.main()
    raise SystemExit(0)

from spectra import App, RpcError

import asyncio
from concurrent.futures import ThreadPoolExecutor

try:
    from backend import dialogs, studio
    from backend import preview as pvmod
    from backend import updater as updmod
except ImportError:
    try:
        from . import dialogs, studio
        from . import preview as pvmod
        from . import updater as updmod
    except ImportError:
        import dialogs, studio
        import preview as pvmod
        import updater as updmod

app = App()
jobs = studio.JobRunner(app.emit)
previews = pvmod.PreviewService(app.vfs, app.emit)       # kareler RAM'de (VFS sanal dosya) → res://preview/… ; diske yazılmaz
updater = updmod.UpdateService(app.config.get("app.version") or "0.0.0", app.data_dir, app.emit)
# Önizleme işleri ayrı havuzda: ağır kare üretimi / yt-dlp çözümleme RPC havuzunu (start_job, preview…) tıkamasın
PV_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="fw-preview")


async def _pv(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(PV_POOL, lambda: fn(*args))


@app.on_bootstrap
def bootstrap(ctx):
    """Webview render edilmeden ÖNCE: tek örnek kilidi."""
    if not ctx.single_instance():
        ctx.abort("uygulama zaten çalışıyor")
    ctx.data_dir.mkdir(parents=True, exist_ok=True)


@app.on_shutdown
def shutdown():
    jobs.cancel(force=True)
    previews.cleanup()
    updater.cancel()


# ── Şema / doğrulama ─────────────────────────────────────────────────────────────────────
@app.bind
def get_bootstrap() -> dict:
    """UI'nın çizeceği komut şeması (modlar, çözünürlükler, alanlar) + varsayılan genel ayarlar."""
    return {
        "schema": studio.SCHEMA,
        "platform": sys.platform,
        "frozen": studio.is_frozen(),
        "version": updater.current_version,
    }


@app.bind
def preview(command: str, params: dict, settings: dict | None = None) -> dict:
    """Eşdeğer komut metni (kopyalamak için) + doğrulama sonucu."""
    v = studio.validate(command, params, settings)
    argv = studio.build_argv(command, params, settings)
    return {"text": studio.preview_text(argv), "errors": v["errors"], "warnings": v["warnings"]}


# ── İşler ────────────────────────────────────────────────────────────────────────────────
@app.bind
def start_job(command: str, params: dict, settings: dict | None = None, terminal: bool = False) -> dict:
    """snapshot/render → arka plan işi (job:* olayları). play + terminal=True → ayrı terminal penceresi."""
    v = studio.validate(command, params, settings)
    if v["errors"]:
        raise RpcError("Parametrelerde hata var", code=1002, data=v["errors"])
    argv = studio.build_argv(command, params, settings)
    try:
        if command == "play":
            return {"mode": "terminal", "terminal": studio.launch_in_terminal(argv)}
        return {"mode": "job", **jobs.start(command, argv), "output": studio.compose_output(command, params, settings)}
    except RuntimeError as e:
        raise RpcError(str(e), code=1003)

@app.bind
def update_ytdlp() -> dict:
    """yt-dlp'yi framework mekanizmasıyla (yoksa motor CLI ile) günceller ve arayüze log/ilerleme basar."""
    if not hasattr(app, "packages"):
        try:
            return {"mode": "job", **jobs.start("update-ytdlp", ["--update-ytdlp"])}
        except RuntimeError as e:
            raise RpcError(str(e), code=1003)

    jid = 9999  # Güncelleme için sanal bir iş ID'si
    app.emit("job:start", {"id": jid, "label": "update-ytdlp"})
    app.emit("job:log", {"id": jid, "lines": [{"t": "PyPI üzerinden en güncel yt-dlp sürümü denetleniyor...", "lv": "info"}]})

    try:
        # Framework'ün güvenli PyPI güncelleyicisi
        res = app.packages.update("yt-dlp")

        # Dönen sonuca göre arayüze log bas
        # res yapısı: {"updated": bool, "old_version": "...", "version": "...", ...}
        updated = res.get("updated", False) if isinstance(res, dict) else bool(res)
        new_ver = res.get("version", "Bilinmiyor") if isinstance(res, dict) else ""

        if updated:
            app.emit("job:log", {"id": jid, "lines": [{"t": f"[✓] yt-dlp başarıyla güncellendi -> Sürüm: {new_ver}", "lv": "ok"}]})
        else:
            app.emit("job:log", {"id": jid, "lines": [{"t": f"[✓] yt-dlp zaten en güncel sürümde ({new_ver}).", "lv": "ok"}]})

        app.emit("job:done", {
            "id": jid,
            "ok": True,
            "code": 0,
            "cancelled": False,
            "saw_ok": True,
            "elapsed": 1.0,
            "outputs": []
        })
        return {"mode": "job", "id": jid, "ok": True, "result": res}

    except Exception as e:
        app.emit("job:log", {"id": jid, "lines": [{"t": f"[✗] Güncelleme hatası: {e}", "lv": "err"}]})
        app.emit("job:done", {
            "id": jid,
            "ok": False,
            "code": 1,
            "cancelled": False,
            "saw_ok": False,
            "elapsed": 1.0,
            "outputs": []
        })
        raise RpcError(f"Güncelleme başarısız: {e}", code=1003)

@app.bind
def cancel_job(force: bool = False) -> bool:
    return jobs.cancel(force)


# ── Önizleme (uygulama içi) ──────────────────────────────────────────────────────────────
def _fail(code: int, message: str, data=None) -> dict:
    """Beklenen durumlar (stale, geçersiz ayar, kare alınamadı…) HATA olarak fırlatılmaz: dev penceresi her hata yanıtını
    gösterir. Normal sonuç olarak döner; arayüz `ok: false` görünce kendi mantığıyla ele alır."""
    return {"ok": False, "code": code, "message": message, "data": data}


def _pv_errors(command, params, settings):
    e = studio.validate(command, params, settings)["errors"]
    e = {k: m for k, m in e.items() if k in ("source", "mode", "res", "bg", "font", "cols", "gamma", "contrast", "brightness", "color_boost")}
    return _fail(1002, "Önizleme için ayarlar geçersiz", e) if e else None


@app.bind
async def preview_probe(command: str, params: dict, settings: dict | None = None) -> dict:
    """Kaynak süresi / en-boy oranı (zaman çubuğu için)."""
    try:
        return await _pv(previews.probe, command, params, settings or {})
    except Exception as e:  # noqa: BLE001
        return _fail(1005, str(e) or "Kaynak okunamadı")


@app.bind
async def preview_frame(command: str, params: dict, settings: dict | None = None, t: float = 0.0, seq: int = 0, width: int = 1400,
                        force: bool = False) -> dict:
    """Ayarlarla tek kare (RAM). Daha yeni istek gelmişse {ok:false, code:1006} döner; UI sessizce yok sayar."""
    bad = _pv_errors(command, params, settings)
    if bad:
        return bad
    try:
        return await _pv(previews.frame, command, params, settings or {}, t, seq or None, width, force)
    except pvmod.Stale:
        return _fail(1006, "stale")
    except Exception as e:  # noqa: BLE001
        return _fail(1005, str(e) or "Kare üretilemedi")


@app.bind
async def preview_clip(command: str, params: dict, settings: dict | None = None, t: float = 0.0,
                       seconds: float = 5.0, fps: int = 15, width: int = 960, force: bool = False) -> dict:
    """Kısa önizleme: kareler RAM'de render edilir; aynı ayar önbellekteyse anında döner (cached=True, ready=…).
    Olaylar: preview:progress · preview:clip-ready · preview:clip-error."""
    bad = _pv_errors(command, params, settings)
    if bad:
        return bad
    try:
        return await _pv(previews.clip_start, command, params, settings or {}, t, max(1.0, min(float(seconds), 20.0)), fps, width, force)
    except Exception as e:  # noqa: BLE001
        return _fail(1005, str(e) or "Önizleme başlatılamadı")


@app.bind
async def preview_clip_lookup(command: str, params: dict, settings: dict | None = None, t: float = 0.0,
                              seconds: float = 5.0, fps: int = 15, width: int = 960) -> dict | None:
    """Bu ayarlarla önceden render edilmiş klip RAM'de varsa döndürür (render ETMEZ); yoksa None."""
    try:
        return await _pv(previews.clip_lookup, command, params, settings or {}, t, max(1.0, min(float(seconds), 20.0)), fps, width)
    except Exception:  # noqa: BLE001
        return None


@app.bind
def preview_stop() -> bool:
    """Çalışan klip render'ını iptal eder (RAM'deki hazır klipler korunur)."""
    previews.stop_clip()
    return True


# ── Araçlar ──────────────────────────────────────────────────────────────────────────────
@app.bind
def system_info() -> dict:
    return studio.system_info()


@app.bind
def list_encoders(refresh: bool = False) -> dict:
    return studio.list_encoders(refresh)


@app.bind
def pick_path(kind: str, title: str = "", filters: list | None = None, default: str = "") -> str | None:
    """kind: open | folder | save. İptalde None. Önce Spectra app.system, yoksa yerel dialogs modülü."""
    try:
        sys_mod = getattr(app, "system", None)
        if sys_mod is not None:
            if kind == "folder":
                return sys_mod.pick_folder(title=title, default=default or None)
            if kind == "save":
                return sys_mod.save_file(title=title, filters=filters, default=default or None)
            return sys_mod.pick_file(title=title, filters=filters, default=default or None)
        return dialogs.pick(kind, title, filters, default)
    except Exception as e:
        raise RpcError(str(e), code=1004)


@app.bind
def reveal(path: str) -> bool:
    sys_mod = getattr(app, "system", None)
    if sys_mod is not None:
        try:
            sys_mod.reveal(path)
            return True
        except Exception:
            pass
    return studio.reveal(path)


@app.bind
def open_path(path: str) -> bool:
    sys_mod = getattr(app, "system", None)
    if sys_mod is not None:
        try:
            sys_mod.open_path(path)
            return True
        except Exception:
            pass
    return studio.open_path(path)


@app.bind
def open_url(url: str) -> bool:
    sys_mod = getattr(app, "system", None)
    if sys_mod is not None:
        try:
            sys_mod.open_url(url)
            return True
        except Exception:
            pass
    import webbrowser
    return bool(webbrowser.open(url))


# ── Uygulama Güncelleme (GitHub Releases) ───────────────────────────────────────────────
@app.bind
def update_check() -> dict:
    """En son GitHub Release sürümünü denetler."""
    try:
        return updater.check()
    except Exception as e:
        raise RpcError(str(e), code=1010)


@app.bind
def update_download(url: str, name: str, tag: str, size: int = 0) -> dict:
    """Release arşivini arka planda indirip açar (update:progress | update:ready | update:cancelled | update:error)."""
    try:
        return updater.start_download(url, name, tag, size)
    except Exception as e:
        raise RpcError(str(e), code=1011)


@app.bind
def update_cancel() -> bool:
    """Devam eden güncelleme indirmesini iptal eder."""
    return updater.cancel()


@app.bind
def update_apply() -> dict:
    """İndirilmiş güncellemeyi uygular (paketli sürümde yeniden başlatır)."""
    try:
        return updater.apply(app.quit)
    except Exception as e:
        raise RpcError(str(e), code=1012)


@app.on("ui-ready")
def ui_ready(payload):
    print("UI hazır:", payload)


if __name__ == "__main__":
    raise SystemExit(app.run())
