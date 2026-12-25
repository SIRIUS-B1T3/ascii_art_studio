"""ASCII Studio — motor (engine) köprüsü.

- SCHEMA      : motorun komut/parametreleri (main.py argparse'ının birebir karşılığı). UI bu şemadan çizilir.
- validate    : motorun kendi ayrıştırıcılarıyla (çözünürlük, renk) + aralık kontrolleri.
- build_argv  : form değerlerinden motor argv'si (yalnızca varsayılandan farklı olanlar).
- JobRunner   : motoru alt süreç olarak çalıştırır; çıktıyı ayrıştırıp ilerleme/log olayları üretir.
"""
from __future__ import annotations

import codecs
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ENGINE_DIR = HERE / "engine"
for _p in [str(HERE), str(ENGINE_DIR), str(ENGINE_DIR / "core")]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from backend.engine import engine_cli as eng
except ImportError:
    try:
        from .engine import engine_cli as eng
    except ImportError:
        import engine_cli as eng

try:
    from backend.engine.core.constants import (
        CHAR_PRESET_STRINGS, COLOR_BOOST_DEFAULT, DEFAULT_GIF_RES, DEFAULT_VIDEO_RES,
        RESOLUTION_PRESETS, get_available_modes,
    )
except ImportError:
    try:
        from .engine.core.constants import (
            CHAR_PRESET_STRINGS, COLOR_BOOST_DEFAULT, DEFAULT_GIF_RES, DEFAULT_VIDEO_RES,
            RESOLUTION_PRESETS, get_available_modes,
        )
    except ImportError:
        from core.constants import (
            CHAR_PRESET_STRINGS, COLOR_BOOST_DEFAULT, DEFAULT_GIF_RES, DEFAULT_VIDEO_RES,
            RESOLUTION_PRESETS, get_available_modes,
        )

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
URL_RE = re.compile(r"^https?://", re.I)
GLOB_CHARS = set("*?[")


def default_dir() -> Path:
    return Path.home() / "ASCII Studio"


def is_frozen() -> bool:
    """Nuitka/PyInstaller paketli ikili ortamını doğrular."""
    if bool(getattr(sys, "frozen", False)):
        return True
    if "__compiled__" in globals():
        return True
    if hasattr(sys, "__nuitka_version__"):
        return True
    # Standalone binary çalışırken sys.executable adı 'python' veya 'python3' değildir
    exe_name = Path(sys.executable).name.lower()
    return not exe_name.startswith("python")


def engine_cmd(args: list[str]) -> list[str]:
    """Motoru çalıştıran komut. Paketli sürümde uygulamanın kendisi `--fw-engine` ile motor olur."""
    if is_frozen():
        exe = os.environ.get("FW_EXE_PATH") or sys.executable
        return [exe, "--fw-engine", *args]
    return [sys.executable, str(ENGINE_DIR / "engine_cli.py"), *args]

# ─────────────────────────────────────────────────────────────────────────────
# GENEL AYARLAR + ŞEMA
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_SETTINGS = {
    "out_dir": str(default_dir()),   # kayıt klasörü
    "encoder": "auto",               # video kodlayıcı
    "quality": 1080,                 # YouTube giriş akışı tavanı
    "font": "",                      # özel font (boş = sistem monospace)
    "cookies": "",                   # tarayıcı çerezleri (boş = yok)
    "preview_sec": 5,                # klip önizleme süresi
    "preview_auto": True,            # ayar değişince kare önizlemeyi otomatik yenile
}
ENCODER_OPTS = [("auto", "Otomatik"), ("nvenc", "NVIDIA NVENC"), ("qsv", "Intel QSV"), ("amf", "AMD AMF"),
                ("vaapi", "VAAPI"), ("videotoolbox", "VideoToolbox"), ("cpu", "CPU (libx264)")]
BROWSERS = ("firefox", "chrome", "chromium", "brave", "edge", "opera", "vivaldi", "safari")
IMG_FORMATS = [("png", "PNG"), ("jpg", "JPG"), ("webp", "WEBP"), ("bmp", "BMP"), ("txt", "TXT (metin)"), ("ansi", "ANSI (renkli metin)"), ("html", "HTML")]


def F(key, flag, kind, label, default=None, **kw):
    """Alan tanımı. default = CLI varsayılanı (argv'den çıkarılır), initial = UI başlangıç değeri.
    inherit = boşsa genel ayardaki (Ayarlar sayfası) bu anahtarın değeri kullanılır."""
    d = {"key": key, "flag": flag, "kind": kind, "label": label, "default": default}
    d["initial"] = kw.pop("initial", default)
    d.update(kw)
    return d


def _modes_meta():
    hints = {"block": "Yarım blok · hücre başına 1×2 piksel", "braille": "Braille · hücre başına 2×4 nokta"}
    ramps = {"block": "▀▄█▌▐", "braille": "⠁⠃⠇⡇⣇⣧⣷⣿"}
    out = []
    for m in get_available_modes():
        ramp = ramps.get(m) or CHAR_PRESET_STRINGS.get(m, "")
        out.append({"key": m, "label": m, "ramp": ramp.strip() or ramp,
                    "hint": hints.get(m, f"Karakter rampası · {len(CHAR_PRESET_STRINGS.get(m, ''))} seviye")})
    return out


def _tone_section():
    return {"id": "tone", "title": "Ton ve kontrast", "icon": "tune", "fields": [
        F("no_auto_contrast", "--no-auto-contrast", "switch", "Otomatik kontrast", default=False, initial=True,
          negate=True, help="Karakter ve braille modlarında seviyeleri otomatik düzeltir.", span=2),
        F("gamma", "--gamma", "slider", "Gamma", default=1.0, min=0.2, max=3.0, step=0.05, help="1'den büyük değerler aydınlatır."),
        F("contrast", "--contrast", "slider", "Kontrast", default=1.0, min=0.2, max=3.0, step=0.05),
        F("brightness", "--brightness", "slider", "Parlaklık", default=0.0, min=-1.0, max=1.0, step=0.05),
        F("color_boost", "--color-boost", "slider", "Renk parlaklığı", default=COLOR_BOOST_DEFAULT, min=0.0, max=1.0,
          step=0.05, help="Karakter/braille renkleri. 0 = kapalı."),
        F("invert", "--invert", "switch", "Açık zemin", default=False, help="Beyaz kağıt üzerinde koyu mürekkep."),
        F("dither", "--dither", "switch", "Dither", default=False, help="Sıralı (Bayer) dither: ince tonlar için."),
    ]}


def _source_section(help_text):
    return {"id": "source", "title": "Kaynak", "icon": "folder", "fields": [
        F("source", None, "path_in", "Dosya, klasör, glob, .txt liste veya URL", default="", required=True,
          positional=True, help=help_text, span=2)]}


def _quality_opts(vals, inherit=True):
    o = [{"value": v, "label": f"{v}p"} for v in vals]
    return ([{"value": "", "label": "Genel ayar"}] if inherit else []) + o


def _override_section(*names, quality_default=1080):
    """Genel ayarı yalnızca bu iş için ezen alanlar. Boş bırakılırsa Ayarlar sayfasındaki değer geçerlidir."""
    pool = {
        "out_dir": F("out_dir", None, "path_dir", "Kayıt klasörü", default="", inherit="out_dir", span=2),
        "encoder": F("encoder", "--encoder", "choice", "Kodlayıcı", default="auto", inherit="encoder",
                     options=[{"value": "", "label": "Genel ayar"}] + [{"value": v, "label": l} for v, l in ENCODER_OPTS]),
        "quality": F("quality", "--quality", "choice", "Giriş akışı", default=quality_default, cast="int", inherit="quality",
                     options=_quality_opts([360, 480, 720, 1080, 1440, 2160])),
        "render_quality": F("render_quality", "--render-quality", "int", "Sıkıştırma (CQ/CRF)", default=None, min=0, max=100, step=1,
                            help="Boş = kodlayıcıya uygun varsayılan. Düşük = daha iyi kalite."),
        "font": F("font", "--font", "path_font", "Özel font (TTF/OTF)", default="", inherit="font", span=2),
        "cookies": F("cookies_from_browser", "--cookies-from-browser", "choice", "Tarayıcı çerezleri", default="", inherit="cookies",
                     options=[{"value": "", "label": "Genel ayar"}] + [{"value": b, "label": b.capitalize()} for b in BROWSERS]),
    }
    for f in pool.values():
        if f.get("inherit"):
            f["initial"] = ""            # boş = genel ayarı kullan
    return {"id": "override", "title": "Bu işe özel", "icon": "tune", "collapsed": True,
            "desc": "Boş bıraktığın alanlar Ayarlar'daki genel değeri kullanır; doldurursan yalnızca bu işte onu ezer.",
            "fields": [pool[n] for n in names]}


def _style_fields(default_mode, profile=True):
    f = [F("mode", "--mode", "chips", "Görsel stil", default=default_mode, span=2)]
    if profile:
        f.append(F("profile", "--profile", "segmented", "Netlik profili", default="crisp",
                   options=[{"value": "crisp", "label": "Crisp"}, {"value": "compact", "label": "Compact"}], span=2))
    f.append(F("bg", "--bg", "color", "Arka plan rengi", default="", help="Boş = motor varsayılanı (#RRGGBB)."))
    return f


def build_schema() -> dict:
    snap = {
        "title": "Görüntü yakala", "icon": "image", "run_label": "Yakala", "engine": "snapshot", "preview": True,
        "subtitle": "Videodan veya akıştan yüksek çözünürlüklü ASCII görüntü ya da duvar kağıdı üretir.",
        "sections": [
            _source_section("Birden fazla dosya (klasör, glob, liste) verirsen hepsi sırayla işlenir."),
            {"id": "style", "title": "Görünüm", "icon": "palette", "fields": _style_fields("block", profile=False) + [
                F("transparent", "--transparent", "switch", "Şeffaf arka plan", default=False,
                  help="Yalnızca PNG ve WEBP.", show_if={"key": "format", "in": ["png", "webp"]})]},
            {"id": "output", "title": "Çıktı", "icon": "image", "fields": [
                F("format", None, "choice", "Biçim", default="png", options=[{"value": v, "label": l} for v, l in IMG_FORMATS]),
                F("name", None, "text", "Dosya adı", default="", help="Boş = kaynak adı + _ascii"),
                F("cols", "--cols", "int", "Izgara (sütun)", default=None, initial=160, min=10, max=2000, step=1, help="Yatay hücre sayısı."),
                F("res", "--res", "res", "Hedef çözünürlük", default="", span=2, help="Listeden seç veya 3840x2160 gibi yaz. Boş = kaynak boyutuna göre."),
            ]},
            {"id": "capture", "title": "Yakalama", "icon": "schedule", "fields": [
                F("start", "--start", "float", "Başlangıç (sn)", default=0.0, min=0, step=0.5),
                F("every", "--every", "float", "Her N saniyede bir kare", default=None, min=0.1, step=0.5, help="Boş = tek kare."),
                F("count", "--count", "int", "Kare sayısı", default=6, min=1, max=500, show_if={"key": "every", "truthy": True}),
                F("sheet", "--sheet", "int", "Kontak sayfası sütunu", default=0, min=0, max=50,
                  show_if={"key": "every", "truthy": True}, help="0 = birleştirme yok."),
            ]},
            _tone_section(), _override_section("out_dir", "quality", "font", "cookies"),
        ],
    }
    render = {
        "title": "Video oluştur", "icon": "movie", "run_label": "Render başlat", "engine": "render", "preview": True,
        "subtitle": "Donanım hızlandırmalı ASCII video (MP4) veya animasyonlu GIF üretir.",
        "sections": [
            _source_section("Klasör, glob veya liste verirsen her dosya sırayla işlenir."),
            {"id": "style", "title": "Görünüm", "icon": "palette", "fields": _style_fields("ascii")},
            {"id": "output", "title": "Çıktı", "icon": "movie", "fields": [
                F("format", None, "segmented", "Biçim", default="mp4", options=[{"value": "mp4", "label": "MP4 video"}, {"value": "gif", "label": "GIF animasyon"}], span=2),
                F("name", None, "text", "Dosya adı", default="", span=2, help="Boş = kaynak adı + _ascii"),
                F("res", "--res", "res", "Çıkış çözünürlüğü", default="", span=2,
                  help=f"Boş = {DEFAULT_VIDEO_RES} (GIF için {DEFAULT_GIF_RES}). 'native' = kaynak boyutu."),
                F("cols", "--cols", "int", "Karakter sütunu", default=None, initial=120, min=10, max=2000, step=1),
                F("fps", "--fps", "int", "FPS", default=30, min=1, max=120, step=1),
                F("gif_palette", "--gif-palette", "segmented", "GIF paleti", default="frame",
                  options=[{"value": "frame", "label": "Kare başına"}, {"value": "global", "label": "Tek palet"}],
                  show_if={"key": "format", "in": ["gif"]}, help="Kare başına: doğru renk · Tek palet: küçük dosya.", span=2),
            ]},
            {"id": "time", "title": "Zaman aralığı", "icon": "schedule", "fields": [
                F("start", "--start", "float", "Başlangıç (sn)", default=0.0, min=0, step=0.5),
                F("end", "--end", "float", "Bitiş (sn)", default=None, min=0, step=0.5, help="Boş = sonuna kadar."),
                F("duration", "--duration", "float", "Süre (sn)", default=None, min=0.1, step=0.5, help="Bitiş doluysa yok sayılır.", span=2),
            ]},
            _tone_section(), _override_section("out_dir", "encoder", "render_quality", "quality", "font", "cookies"),
        ],
    }
    play = {
        "title": "Terminalde oynat", "icon": "play", "run_label": "Terminalde oynat", "engine": "play", "preview": True,
        "subtitle": "Kaynağı ayrı bir terminal penceresinde ses ve klavye kontrolüyle canlı ASCII olarak oynatır. Sağdaki önizleme görünümü denemek içindir.",
        "sections": [
            _source_section("Klasör, glob veya .txt listesi verirsen n / p ile içinde gezebilirsin."),
            {"id": "style", "title": "Görünüm", "icon": "palette", "fields": [F("mode", "--mode", "chips", "Görsel stil", default="ascii", span=2)]},
            {"id": "terminal", "title": "Oynatıcı", "icon": "terminal", "fields": [
                F("color", "--color", "segmented", "Renk derinliği", default="auto",
                  options=[{"value": "auto", "label": "Otomatik"}, {"value": "truecolor", "label": "Truecolor"}, {"value": "256", "label": "256 renk"}], span=2),
                F("no_enhance", "--no-enhance", "switch", "Görüntü iyileştirme", default=False, initial=True, negate=True,
                  help="Kontrast, doygunluk ve keskinleştirme filtresi.", span=2),
                F("av_offset", "--av-offset", "slider", "Görüntü gecikmesi (ms)", default=0, min=-500, max=500, step=10, unit="ms", digits=0,
                  help="+ görüntüyü geciktirir. Oynatırken [ ve ] ile de ayarlanır."),
                F("loop", "--loop", "switch", "Döngü", default=False, help="Liste bitince baştan başla."),
            ]},
            _tone_section(), _override_section("quality", "cookies", quality_default=720),
        ],
    }
    keys = [{"k": "Space", "d": "Duraklat / devam"}, {"k": "← →", "d": "±5 sn atla"}, {"k": "n  p", "d": "Sonraki / önceki"},
            {"k": "[  ]", "d": "Ses-görüntü ince ayar"}, {"k": "q", "d": "Çık"}]
    return {
        "commands": {"play": play, "snapshot": snap, "render": render},
        "order": ["play", "snapshot", "render"],
        "modes": _modes_meta(),
        "resolutions": [r for r in ("480p", "720p", "1080p", "2k", "4k", "8k") if r in RESOLUTION_PRESETS] + ["native"],
        "encoders": [{"value": v, "label": l} for v, l in ENCODER_OPTS],
        "browsers": list(BROWSERS),
        "player_keys": keys,
        "defaults": DEFAULT_SETTINGS,
    }


SCHEMA = build_schema()


def _fields(command):
    for sec in SCHEMA["commands"][command]["sections"]:
        for f in sec["fields"]:
            yield f


# ─────────────────────────────────────────────────────────────────────────────
# DEĞER ÇÖZÜMLEME / DOĞRULAMA / ARGV / ÇIKTI YOLU
# ─────────────────────────────────────────────────────────────────────────────
def _blank(v):
    return v is None or (isinstance(v, str) and not v.strip())


def _coerce(f, v):
    """JSON'dan gelen değeri alan tipine çevirir. Geçersizse ValueError."""
    k = f["kind"]
    if k == "switch":
        return bool(v)
    if _blank(v):
        return None
    if k == "int" or (k == "choice" and f.get("cast") == "int"):
        return int(round(float(v)))
    if k in ("float", "slider"):
        return float(v)
    return str(v).strip()


def _same(a, b):
    if a is None or b is None:
        return a is b
    if isinstance(a, float) or isinstance(b, float):
        return abs(float(a) - float(b)) < 1e-9
    return a == b


def _num_fmt(v):
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _eff(command, f, params, settings):
    """Alanın etkin değeri: form değeri → boşsa genel ayar (inherit)."""
    v = _coerce(f, params.get(f["key"], f["initial"]))
    inh = f.get("inherit")
    if v is None and inh:
        sv = (settings or {}).get(inh, DEFAULT_SETTINGS.get(inh))
        if not _blank(sv):
            v = _coerce(f, sv)
            if command == "play" and f["key"] == "quality" and v:
                v = min(v, 720)           # terminal/canlı oynatma için 720 yeter
    return v


def effective(command: str, params: dict, settings: dict | None = None) -> dict:
    """Tüm alanların etkin değerleri (anahtar → değer). Hatalı sayılar None olur."""
    out = {}
    for f in _fields(command):
        try:
            out[f["key"]] = _eff(command, f, params, settings)
        except (TypeError, ValueError):
            out[f["key"]] = None
    return out


def is_multi(src: str) -> bool:
    return bool(src) and not URL_RE.match(src) and (bool(GLOB_CHARS & set(src)) or os.path.isdir(src) or src.lower().endswith(".txt"))


def compose_output(command: str, params: dict, settings: dict | None = None) -> str:
    """Genel klasör + biçim + ad → motorun --output değeri."""
    settings = {**DEFAULT_SETTINGS, **(settings or {})}
    d = Path(os.path.expanduser((params.get("out_dir") or "").strip() or settings["out_dir"] or DEFAULT_SETTINGS["out_dir"]))
    fmt = (params.get("format") or ("mp4" if command == "render" else "png")).lower().lstrip(".")
    src = (params.get("source") or "").strip()
    name = (params.get("name") or "").strip()
    if is_multi(src):
        return str(d) + os.sep if command == "render" else str(d / f"batch.{fmt}")
    base = "youtube" if URL_RE.match(src) else (Path(src).stem or "ascii")
    return str(d / f"{name or base + '_ascii'}.{fmt}")


def validate(command: str, params: dict, settings: dict | None = None) -> dict:
    errors, warnings = {}, {}
    if command not in SCHEMA["commands"]:
        return {"errors": {"_": f"Bilinmeyen komut: {command}"}, "warnings": {}}
    vals = {}
    for f in _fields(command):
        try:
            vals[f["key"]] = _eff(command, f, params, settings)
        except (TypeError, ValueError):
            errors[f["key"]] = "Geçerli bir sayı girin"
    g = vals.get

    src = g("source")
    if not src:
        errors["source"] = "Kaynak gerekli"
    elif not URL_RE.match(src) and not (GLOB_CHARS & set(src)) and not os.path.exists(src):
        errors["source"] = "Dosya veya klasör bulunamadı"
    if g("res"):
        try:
            eng.parse_target_resolution(g("res"))
        except ValueError:
            errors["res"] = "720p, 1080p, 4k, 3840x2160 veya native"
    if g("bg"):
        try:
            eng.parse_color(g("bg"))
        except ValueError:
            errors["bg"] = "#RRGGBB veya 3 haneli hex (örn. #101010)"
    if g("font") and not os.path.isfile(g("font")):
        errors["font"] = "Font dosyası bulunamadı"
    if g("name") and re.search(r'[\\/:*?"<>|]', g("name")):
        errors["name"] = 'Dosya adında \\ / : * ? " < > | olamaz'

    for f in _fields(command):
        k, v = f["key"], g(f["key"])
        if k in errors or v is None or f["kind"] not in ("int", "float", "slider"):
            continue
        if "min" in f and v < f["min"]:
            errors[k] = f"En az {_num_fmt(f['min'])}"
        elif "max" in f and v > f["max"]:
            errors[k] = f"En fazla {_num_fmt(f['max'])}"

    fmt = (g("format") or "").lower()
    multi = is_multi(src or "")
    if command == "snapshot":
        if fmt == "txt" and (g("mode") or "block") == "block":
            errors["mode"] = "block modu .txt'ye yazılamaz (renk bilgisidir). Karakter modu seçin veya ANSI / HTML kullanın"
        if g("transparent") and fmt not in ("png", "webp"):
            warnings["transparent"] = "Şeffaflık yalnızca PNG / WEBP için geçerli"
    if command == "render":
        if multi and fmt == "gif":
            errors["format"] = "Toplu işlemde GIF desteklenmez; tek dosya verin veya MP4 seçin"
        if g("end") is not None and g("end") <= (g("start") or 0):
            errors["end"] = "Başlangıçtan büyük olmalı"
        if g("end") is not None and g("duration") is not None:
            warnings["duration"] = "Bitiş dolu olduğu için süre yok sayılır"
    return {"errors": errors, "warnings": warnings}


def build_argv(command: str, params: dict, settings: dict | None = None) -> list[str]:
    """Etkin değerlerden (form + genel ayar) motor argv'si: yalnızca varsayılandan farklı olanlar."""
    argv = [command]
    for f in _fields(command):
        k = f["key"]
        try:
            v = _eff(command, f, params, settings)
        except (TypeError, ValueError):
            continue                    # yazım sırasındaki geçersiz değer: önizlemeden çıkar (validate bildirir)
        if f.get("positional"):
            if v:
                argv.append(v)
            continue
        if not f.get("flag"):
            continue
        if f["kind"] == "switch":
            if (v is False) if f.get("negate") else (v is True):
                argv.append(f["flag"])
            continue
        if v is None or _same(v, f["default"]):
            continue
        argv += [f["flag"], _num_fmt(v) if isinstance(v, (int, float)) else str(v)]
    if command in ("snapshot", "render"):
        argv += ["--output", compose_output(command, params, settings)]
    return argv


_PREVIEW_SKIP = {"source", "name", "format", "out_dir", "res", "fps", "start", "end", "duration", "gif_palette", "render_quality",
                 "every", "count", "sheet", "transparent"}


def preview_argv(command: str, params: dict, settings: dict | None, out: str, start: float, duration: float,
                 res: str = "960x540", fps: int = 24) -> list[str]:
    """Aktif sekmenin ayarlarından KÜÇÜK bir `render` argv'si (klip / canlı önizleme). Gerçek render hattını kullanır."""
    p = dict(params)
    if command == "play":                      # play'de olmayan alan adları render'daki karşılıklarıyla eşlenir
        p.setdefault("cols", 110)
    argv = ["render", (params.get("source") or "").strip()]
    for f in _fields("render"):
        if f["key"] in _PREVIEW_SKIP or not f.get("flag") or f.get("positional"):
            continue
        try:
            v = _eff("render", f, p, settings)
        except (TypeError, ValueError):
            continue
        if f["kind"] == "switch":
            if (v is False) if f.get("negate") else (v is True):
                argv.append(f["flag"])
        elif v is not None and not _same(v, f["default"]):
            argv += [f["flag"], _num_fmt(v) if isinstance(v, (int, float)) else str(v)]
    argv += ["--output", out, "--start", _num_fmt(round(start, 2)), "--duration", _num_fmt(duration), "--res", res, "--fps", str(fps)]
    return argv


def preview_text(argv: list[str]) -> str:
    quote = subprocess.list2cmdline if IS_WIN else (lambda a: " ".join(_shq(x) for x in a))
    return "python main.py " + quote(argv)


def _shq(s: str) -> str:
    return s if re.fullmatch(r"[\w@%+=:,./\-]+", s) else "'" + s.replace("'", "'\"'\"'") + "'"


# ─────────────────────────────────────────────────────────────────────────────
# İŞ YÜRÜTÜCÜ
# ─────────────────────────────────────────────────────────────────────────────
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PROG_RE = re.compile(r"(\d+(?:\.\d+)?)%\s*\|\s*(\d+:\d\d)/(\d+:\d\d)\s*\((\d+)/(\d+) f\)\s*\|\s*([\d.]+) FPS \(x([\d.]+)\)\s*\|\s*ETA:\s*(\d+:\d\d)")
OUT_RE = re.compile(r"(?:Çıktı Dosyası:|Çıktı:|Kontak sayfası:)\s*(.+?)\s*(?:\(\d[\d.,]*\s*[KMG]?B\)|$)")


def _level(line: str) -> str:
    if "[✓]" in line:
        return "ok"
    if "[✗]" in line or line.startswith("Hata") or "Traceback" in line or line.startswith("FFmpeg Hatası"):
        return "err"
    if "[!]" in line or "[*]" in line:
        return "warn"
    if "[>]" in line or "[Akış" in line:
        return "info"
    return ""


class JobRunner:
    def __init__(self, emit: Callable[[str, Any], None], prefix: str = "job"):
        self._emit, self.prefix = emit, prefix
        self.emit = lambda name, payload: self._emit(name.replace("job:", prefix + ":", 1), payload)
        self.proc: subprocess.Popen | None = None
        self.job: dict | None = None
        self._lock = threading.Lock()
        self._seq = 0
        self._cancel = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, label: str, args: list[str], cwd: Path | None = None) -> dict:
        with self._lock:
            if self.running:
                raise RuntimeError("Zaten çalışan bir iş var")
            self._seq += 1
            jid = self._seq
            cwd = cwd or default_dir()
            cwd.mkdir(parents=True, exist_ok=True)
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
            kw: dict[str, Any] = {}
            if IS_WIN:
                kw["creationflags"] = subprocess.CREATE_NO_WINDOW
            self.proc = subprocess.Popen(engine_cmd(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, cwd=str(cwd), env=env, **kw)
            self._cancel = False
            self.job = {"id": jid, "label": label, "args": args}
        self.emit("job:start", {"id": jid, "label": label})
        threading.Thread(target=self._pump, args=(self.proc, jid), daemon=True, name=f"fw-job-{jid}").start()
        return {"id": jid}

    def cancel(self, force: bool = False) -> bool:
        p = self.proc
        if not p or p.poll() is not None:
            return False
        self._cancel = True
        try:
            if force or IS_WIN:
                p.kill() if force else p.terminate()
            else:
                p.send_signal(signal.SIGINT)      # render: motor son kareleri kaydedip düzgün kapanır
                threading.Timer(8.0, lambda: p.poll() is None and p.kill()).start()
        except Exception:
            pass
        return True

    def _pump(self, proc: subprocess.Popen, jid: int) -> None:
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        buf, batch, outputs = "", [], []
        saw_err = saw_ok = False
        t0 = last_flush = last_prog = time.time()

        def flush(force=False):
            nonlocal batch, last_flush
            if batch and (force or time.time() - last_flush > 0.08):
                self.emit("job:log", {"id": jid, "lines": batch})
                batch, last_flush = [], time.time()

        def progress(m):
            nonlocal last_prog
            now = time.time()
            if now - last_prog < 0.1 and float(m.group(1)) < 100:
                return
            last_prog = now
            self.emit("job:progress", {"id": jid, "percent": float(m.group(1)), "pos": m.group(2), "total": m.group(3),
                                       "frames": int(m.group(4)), "total_frames": int(m.group(5)),
                                       "fps": float(m.group(6)), "speed": float(m.group(7)), "eta": m.group(8)})

        def handle(seg: str):
            nonlocal saw_err, saw_ok
            line = ANSI_RE.sub("", seg).rstrip()
            if not line.strip() or re.fullmatch(r"=+", line.strip()):
                return True
            m = PROG_RE.search(line)
            if m:
                progress(m)
                return True
            lv = _level(line)
            saw_err |= lv == "err"
            saw_ok |= lv == "ok"
            om = OUT_RE.search(line)
            if om and "Hedef Dosya" not in line:
                outputs.append(om.group(1))
            batch.append({"t": line, "lv": lv})
            return True

        while True:
            chunk = proc.stdout.read1(4096)
            if not chunk:
                break
            buf += dec.decode(chunk)
            parts = re.split(r"[\r\n]+", buf)
            buf = parts.pop()
            for seg in parts:
                handle(seg)
            if buf and PROG_RE.search(ANSI_RE.sub("", buf)):      # \r ile biten son ilerleme satırı bekletilmesin
                handle(buf)
                buf = ""
            flush()
        if buf.strip():
            handle(buf)
        flush(True)
        rc = proc.wait()
        cancelled = self._cancel
        ok = rc == 0 and not saw_err and not cancelled
        self.emit("job:done", {"id": jid, "ok": ok, "code": rc, "cancelled": cancelled, "saw_ok": saw_ok,
                               "elapsed": round(time.time() - t0, 1), "outputs": outputs[-50:],
                               "cwd": str(default_dir())})


# ─────────────────────────────────────────────────────────────────────────────
# SİSTEM / KODLAYICILAR / PENCERE DIŞI İŞLEMLER
# ─────────────────────────────────────────────────────────────────────────────
_enc_cache: dict | None = None


def list_encoders(refresh: bool = False) -> dict:
    global _enc_cache
    if _enc_cache is None or refresh:
        H = eng.HardwareAccelerator
        if refresh:
            H._detect_cache = None
        found = H.detect_available_encoders()
        best, _ = H.get_best_encoder()
        _enc_cache = {"best": best, "items": [
            {"key": k, "codec": i["codec"], "name": i["name"], "available": k in found}
            for k, i in H.ENCODER_PROFILES.items()]}
    return _enc_cache


def _tool_version(name: str) -> dict:
    path = shutil.which(name)
    if not path:
        return {"name": name, "ok": False, "version": "", "path": ""}
    ver = ""
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=6).stdout.splitlines()
        ver = (out[0] if out else "").replace(f"{name} version", "").strip().split(" Copyright")[0]
    except Exception:
        pass
    return {"name": name, "ok": True, "version": ver, "path": path}


def system_info() -> dict:
    tools = [_tool_version(n) for n in ("ffmpeg", "ffprobe", "ffplay")]
    try:
        import yt_dlp.version as yv
        yt = {"name": "yt-dlp", "ok": True, "version": yv.__version__, "path": ""}
    except Exception:
        yt = {"name": "yt-dlp", "ok": False, "version": "", "path": ""}
    font_path, font_name = eng.detect_system_monospace_font()
    return {"tools": tools + [yt], "os": f"{platform.system()} {platform.release()}", "python": platform.python_version(),
            "font": {"name": font_name, "path": font_path or ""}, "frozen": is_frozen()}


def reveal(path: str) -> bool:
    p = Path(path).expanduser()
    if not p.exists():
        p = p.parent if p.parent.exists() else default_dir()
    try:
        if IS_WIN:
            subprocess.Popen(["explorer", f"/select,{p}"] if p.is_file() else ["explorer", str(p)])
        elif IS_MAC:
            subprocess.Popen(["open", "-R", str(p)] if p.is_file() else ["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])
        return True
    except Exception:
        return False


def open_path(path: str) -> bool:
    p = Path(path).expanduser()
    if not p.exists():
        return False
    try:
        if IS_WIN:
            os.startfile(str(p))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if IS_MAC else "xdg-open", str(p)])
        return True
    except Exception:
        return False


def launch_in_terminal(args: list[str], cwd: Path | None = None) -> str:
    """Oynatıcı gerçek TTY ister → ayrı bir terminal penceresinde başlatılır. Dönen: kullanılan terminal."""
    cwd = cwd or default_dir()
    cwd.mkdir(parents=True, exist_ok=True)
    cmd = engine_cmd(args)

    if IS_WIN:
        subprocess.Popen(cmd, cwd=str(cwd), creationflags=subprocess.CREATE_NEW_CONSOLE)
        return "Konsol"

    inner = " ".join(_shq(c) for c in cmd)
    # 3 sn'den kısa sürede kapanırsa (hata) pencere Enter'a kadar açık kalsın
    script = (
        f'cd {_shq(str(cwd))}; s=$(date +%s); {inner}; e=$(date +%s); '
        f'[ $((e-s)) -lt 3 ] && {{ echo; read -r -p "Kapatmak için Enter..." _; }}; true'
    )

    if IS_MAC:
        esc = script.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.Popen([
            "osascript",
            "-e", 'tell application "Terminal" to activate',
            "-e", f'tell application "Terminal" to do script "{esc}"'
        ])
        return "Terminal"

    # Linux terminal emülatörleri
    candidates = [
        ("x-terminal-emulator", ["-e"]),
        ("gnome-terminal", ["--"]),
        ("konsole", ["-e"]),
        ("xfce4-terminal", ["-x"]),
        ("kitty", []),
        ("alacritty", ["-e"]),
        ("xterm", ["-e"]),
    ]

    for name, pre in candidates:
        if shutil.which(name):
            subprocess.Popen([name, *pre, "sh", "-c", script])
            return name

    raise RuntimeError("Terminal uygulaması bulunamadı (x-terminal-emulator, gnome-terminal, konsole, xterm...)")
