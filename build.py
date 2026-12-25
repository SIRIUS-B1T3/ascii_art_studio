"""Derleme yaşam döngüsü kancaları (spectra build)."""
import json
import subprocess
import time

def before_build(ctx):
    try:
        rev = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ctx.root,
            text=True,
            stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        rev = "nogit"

    info = {
        "rev": rev,
        "time": int(time.time())
    }
    ctx.add_virtual_asset("build-info.json", json.dumps(info))
    ctx.log(f"before_build tamamlandı, rev = {rev}")

def after_build(ctx):
    # Kopyalama kaldırıldı; Nuitka backend'i zaten C binary'si içine derledi
    ctx.log(f"Paket hazır: {ctx.output}")
