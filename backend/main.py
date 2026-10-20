import sys
from pathlib import Path

# ── Motor (worker) modu: paketli sürümde uygulamanın kendisi motor olarak çalışır ─────────────
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "engine"))
if len(sys.argv) > 1 and sys.argv[1] == "--fw-engine":
    sys.argv = [sys.argv[0], *sys.argv[2:]]
    import engine_cli
    engine_cli.main()
    raise SystemExit(0)

from framework import App, RpcError

try:                                   # üretim (paket) / geliştirme (script) iki çalışma biçimi
    from backend import dialogs, studio
except ImportError:
    import dialogs, studio

app = App()
jobs = studio.JobRunner(app.emit)


@app.on_bootstrap
def bootstrap(ctx):
    """Webview render edilmeden ÖNCE: tek örnek kilidi."""
    if not ctx.single_instance():
        ctx.abort("uygulama zaten çalışıyor")
    ctx.data_dir.mkdir(parents=True, exist_ok=True)


@app.on_shutdown
def shutdown():
    jobs.cancel(force=True)


# ── Şema / doğrulama ─────────────────────────────────────────────────────────────────────
@app.bind
def get_bootstrap() -> dict:
    """UI'nın çizeceği komut şeması (modlar, çözünürlükler, alanlar) + ortam bilgisi."""
    return {"schema": studio.SCHEMA, "platform": sys.platform, "frozen": studio.is_frozen()}


@app.bind
def preview(command: str, params: dict) -> dict:
    """Canlı komut önizlemesi + doğrulama sonucu."""
    v = studio.validate(command, params)
    argv = studio.build_argv(command, params)
    return {"text": studio.preview_text(argv), "errors": v["errors"], "warnings": v["warnings"]}


# ── İşler ────────────────────────────────────────────────────────────────────────────────
@app.bind
def start_job(command: str, params: dict) -> dict:
    """snapshot/render → arka plan işi (olaylar: job:start|log|progress|done). play → ayrı terminal."""
    v = studio.validate(command, params)
    if v["errors"]:
        raise RpcError("Parametrelerde hata var", code=1002, data=v["errors"])
    argv = studio.build_argv(command, params)
    try:
        if command == "play":
            return {"mode": "terminal", "terminal": studio.launch_in_terminal(argv)}
        return {"mode": "job", **jobs.start(command, argv)}
    except RuntimeError as e:
        raise RpcError(str(e), code=1003)


@app.bind
def update_ytdlp() -> dict:
    """yt-dlp'yi günceller (YouTube bozulursa ilk çare). İlerleme job:* olaylarıyla gelir."""
    try:
        return {"mode": "job", **jobs.start("update-ytdlp", ["--update-ytdlp"])}
    except RuntimeError as e:
        raise RpcError(str(e), code=1003)


@app.bind
def cancel_job(force: bool = False) -> bool:
    return jobs.cancel(force)


# ── Araçlar ──────────────────────────────────────────────────────────────────────────────
@app.bind
def system_info() -> dict:
    return studio.system_info()


@app.bind
def list_encoders(refresh: bool = False) -> dict:
    return studio.list_encoders(refresh)


@app.bind
def pick_path(kind: str, title: str = "", filters: list | None = None, default: str = "") -> str | None:
    """kind: open | folder | save. İptalde None."""
    try:
        return dialogs.pick(kind, title, filters, default)
    except RuntimeError as e:
        raise RpcError(str(e), code=1004)


@app.bind
def reveal(path: str) -> bool:
    return studio.reveal(path)


@app.bind
def open_path(path: str) -> bool:
    return studio.open_path(path)


@app.on("ui-ready")
def ui_ready(payload):
    print("UI hazır:", payload)


if __name__ == "__main__":
    raise SystemExit(app.run())
