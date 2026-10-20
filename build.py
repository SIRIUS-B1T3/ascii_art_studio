"""Derleme yaşam döngüsü kancaları (framework build)."""
import subprocess
import time


def before_build(ctx):
    # 1. Versiyon ve revizyon bilgisi
    try:
        rev = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ctx.root,
            text=True,
            stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        rev = "nogit"

    ctx.add_virtual_asset(
        "build-info.json",
        {"rev": rev, "time": int(time.time())}.__repr__().replace("'", '"')
    )
    ctx.log("before_build ok, rev =", rev)

    # 2. Nuitka derleyicisi için yt-dlp baypası ve bellek koruması
    # Eğer ctx nesnesi nuitka bayraklarını dışarı açıyorsa ekle:
    for flag_attr in ("nuitka_flags", "extra_flags", "compiler_flags"):
        if hasattr(ctx, flag_attr):
            flags = getattr(ctx, flag_attr)
            if isinstance(flags, list):
                flags.extend([
                    "--nofollow-import-to=yt_dlp",
                    "--low-memory"
                ])
                ctx.log(f"Nuitka bayrakları güncellendi ({flag_attr}): yt-dlp hariç tutuldu.")
                break


def after_build(ctx):
    ctx.log("Paket hazır:", ctx.output)
    # Burada gerekirse dist-app çıktısı arşivlenebilir veya izinleri ayarlanabilir
