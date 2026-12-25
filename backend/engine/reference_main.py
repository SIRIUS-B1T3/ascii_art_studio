import os
import sys
import shutil
import struct
import platform
import subprocess
from pathlib import Path

# ==========================================
# 0. BOOTSTRAPPER (OTO-VENV)
# ==========================================
REQUIRED_PACKAGES = {"numpy": "numpy", "PIL": "Pillow", "yt_dlp": "yt-dlp"}

def ensure_environment():
    project_dir = Path(__file__).resolve().parent
    venv_dir = project_dir / ".venv"
    is_windows = (platform.system() == "Windows")
    venv_python = venv_dir / ("Scripts" if is_windows else "bin") / ("python.exe" if is_windows else "python")

    if sys.prefix != str(venv_dir):
        if not venv_python.exists():
            print("\033[93m[*] Sanal ortam (.venv) oluşturuluyor...\033[0m")
            subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], check=True)
        try:
            sys.exit(subprocess.call([str(venv_python)] + sys.argv))
        except KeyboardInterrupt:
            sys.exit(0)

    missing = [pip_n for mod_n, pip_n in REQUIRED_PACKAGES.items() if not _is_installed(mod_n)]
    if missing:
        print(f"\033[93m[*] Eksik bağımlılıklar kuruluyor: {', '.join(missing)}\033[0m")
        subprocess.run([sys.executable, "-m", "pip", "install"] + missing, check=True)

def _is_installed(name):
    try: __import__(name); return True
    except ImportError: return False

ensure_environment()

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ==========================================
# 1. ANA UYGULAMA & MODÜLLER
# ==========================================
import glob
import argparse
from backend.engine.core.constants import (
    get_available_modes, RESOLUTION_PRESETS, DEFAULT_VIDEO_RES, DEFAULT_GIF_RES,
    COLOR_BOOST_DEFAULT, SHEET_MARGIN,
)
from backend.engine.core.tone import ToneMapper
from backend.engine.core.hardware import HardwareAccelerator
from backend.engine.io_handlers.source_resolver import SourceResolver
from backend.engine.players.terminal_player import TerminalPlayer
from backend.engine.renderers.file_renderer import FileRenderer

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".gif"}

def parse_target_resolution(res_str):
    """'1080p', '4k', '1920x1080' → (w, h). 'native'/'none' → None. Geçersizse ValueError."""
    if not res_str:
        return None
    key = res_str.lower().strip()
    if key in ("native", "none", "source"):
        return None
    if key in RESOLUTION_PRESETS:
        return RESOLUTION_PRESETS[key]
    if "x" in key:
        try:
            w, h = key.split("x")
            if int(w) > 0 and int(h) > 0:
                return int(w), int(h)
        except ValueError:
            pass
    raise ValueError(f"Geçersiz çözünürlük '{res_str}'. Örn: 720p, 1080p, 4k, 3840x2160 veya native")


def parse_color(hex_str):
    if not hex_str:
        return None
    h = hex_str.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        if len(h) != 6:
            raise ValueError
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        raise ValueError(f"Geçersiz renk '{hex_str}'. Örn: #101010 veya 222")


def get_terminal_metrics():
    cols, lines = shutil.get_terminal_size((80, 24))
    cell_w, cell_h = 8, 16
    os_name = platform.system()

    if os_name == "Windows":
        try:
            import ctypes
            from ctypes import wintypes
            handle = ctypes.windll.kernel32.GetStdHandle(-11)
            class CONSOLE_FONT_INFOEX(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.ULONG),
                    ("nFont", wintypes.DWORD),
                    ("dwFontSize", wintypes.COORD),
                    ("FontFamily", wintypes.UINT),
                    ("FontWeight", wintypes.UINT),
                    ("FaceName", wintypes.WCHAR * 32)
                ]
            cfix = CONSOLE_FONT_INFOEX()
            cfix.cbSize = ctypes.sizeof(CONSOLE_FONT_INFOEX)
            if ctypes.windll.kernel32.GetCurrentConsoleFontEx(handle, False, ctypes.byref(cfix)):
                if cfix.dwFontSize.X > 0 and cfix.dwFontSize.Y > 0:
                    cell_w = cfix.dwFontSize.X
                    cell_h = cfix.dwFontSize.Y
        except Exception:
            pass
    else:
        try:
            import fcntl
            import termios
            res = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0))
            ws_row, ws_col, ws_xpixel, ws_ypixel = struct.unpack("HHHH", res)
            if ws_xpixel > 0 and ws_ypixel > 0 and ws_col > 0 and ws_row > 0:
                cell_w = ws_xpixel // ws_col
                cell_h = ws_ypixel // ws_row
        except Exception:
            pass

    return {
        "cols": cols,
        "lines": lines,
        "cell_w": cell_w,
        "cell_h": cell_h
    }

def detect_system_monospace_font():
    os_name = platform.system()

    if os_name == "Linux":
        try:
            res = subprocess.run(
                ["fc-match", "monospace", "-f", "%{file}:%{family}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = res.stdout.strip().split(":")
                font_path = parts[0]
                family_name = parts[1] if len(parts) > 1 else "Sistem Monospace"
                if os.path.exists(font_path):
                    return font_path, family_name
        except Exception:
            pass

    elif os_name == "Windows":
        try:
            import winreg
            font_candidates = ["Consolas", "Lucida Console", "Courier New"]
            reg_key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts")
            fonts_dir = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Fonts"

            for cand in font_candidates:
                try:
                    for i in range(winreg.QueryInfoKey(reg_key)[1]):
                        val_name, val_data, _ = winreg.EnumValue(reg_key, i)
                        if cand.lower() in val_name.lower():
                            f_path = fonts_dir / val_data if not os.path.isabs(val_data) else Path(val_data)
                            if f_path.exists():
                                return str(f_path), cand
                except Exception:
                    pass
        except Exception:
            pass

    elif os_name == "Darwin":
        mac_fonts = [
            ("/System/Library/Fonts/SFMono-Regular.otf", "SF Mono"),
            ("/System/Library/Fonts/Menlo.ttc", "Menlo"),
            ("/Library/Fonts/Courier New.ttf", "Courier New")
        ]
        for f_path, f_name in mac_fonts:
            if os.path.exists(f_path):
                return f_path, f_name

    return None, "Varsayılan (Dahili)"

def print_terminal_profile():
    metrics = get_terminal_metrics()
    font_path, font_name = detect_system_monospace_font()
    cols = metrics["cols"]
    lines = metrics["lines"]
    cell_w = metrics["cell_w"]
    cell_h = metrics["cell_h"]

    print("\n" + "=" * 65)
    print("        MEVCUT TERMİNAL DİNAMİK PROFİL RAPORU        ")
    print("=" * 65)
    print(f" İşletim Sistemi         : {platform.system()} ({platform.release()})")
    print(f" Izgara Boyutu (Grid)    : {cols} Sütun x {lines} Satır")
    print(f" Hücre Piksel Boyutu     : ~{cell_w}x{cell_h} piksel")
    print(f" Sistem Monospace Fontu  : {font_name}")
    print(f" Font Dosya Yolu         : {font_path if font_path else 'Standart Fallback'}")
    print(f" Önerilen Font Boyutu    : {cell_h}px")
    print("-" * 65)
    print(" RESMİ KOMUT STANDARTLARI:")
    print("-" * 65)
    print(f"\033[96m# 1. CANLI OYNATMA:\033[0m  python main.py play <URL/DOSYA>")
    print(f"\033[92m# 2. 4K DUVAR KAĞIDI:\033[0m python main.py snapshot <URL/DOSYA> -o snap.png -s 21 --res 4k -c 512")
    print(f"\033[93m# 3. VİDEO RENDER:\033[0m    python main.py render <URL/DOSYA> -o out.mp4 -p crisp")
    print("=" * 65 + "\n")

def list_hardware_encoders():
    print("\n" + "=" * 65)
    print(" SİSTEMDE KULLANILABİLİR KODLAYICILAR (GPU & CPU DETECT) ")
    print("=" * 65)
    print(f" {'ID':<15} | {'CODEC':<18} | {'DONANIM / PROFİL':<25}")
    print("-" * 65)

    detected = HardwareAccelerator.detect_available_encoders()
    for key, info in HardwareAccelerator.ENCODER_PROFILES.items():
        status = " [AKTİF/KULLANILABİLİR]" if key in detected else " [DESTEKLENMİYOR]"
        color = "\033[92m" if key in detected else "\033[90m"
        reset = "\033[0m"
        print(f"{color} {key:<15} | {info['codec']:<18} | {info['name']}{status}{reset}")

    best_key, best_info = HardwareAccelerator.get_best_encoder()
    print("=" * 65)
    print(f"\033[93mÖnerilen / Varsayılan Seçim: [{best_key.upper()}] - {best_info['name']}\033[0m\n")

def resolve_input_targets(source_pattern):
    if not source_pattern: return []
    if os.path.isfile(source_pattern) and source_pattern.endswith(".txt"):
        with open(source_pattern, "r", encoding="utf-8") as f:
            return [l.strip().strip('\'"') for l in f if l.strip() and not l.startswith("#")]
    if os.path.isdir(source_pattern):
        return [os.path.join(r, f) for r, _, fl in os.walk(source_pattern) for f in sorted(fl) if Path(f).suffix.lower() in (IMAGE_EXTENSIONS | VIDEO_EXTENSIONS)]
    matched = sorted(glob.glob(source_pattern))
    return matched if matched else [source_pattern]

def determine_output_path(source, output_arg, target_format):
    if not os.path.isdir(output_arg) and not output_arg.endswith(("/", "\\")):
        return output_arg
    out_dir = Path(output_arg)
    out_dir.mkdir(parents=True, exist_ok=True)
    base_name = "youtube_render" if source.startswith(("http://", "https://")) else Path(source).stem
    return str(out_dir / f"{base_name}_ascii.{target_format}")

def is_dir_like(path):
    return os.path.isdir(path) or path.endswith(("/", "\\"))


def add_tone_arguments(p):
    g = p.add_argument_group("Ton / kontrast")
    g.add_argument("--no-auto-contrast", action="store_true",
                   help="Otomatik seviye düzeltmeyi kapat (karakter/braille modlarında varsayılan AÇIK)")
    g.add_argument("--gamma", type=float, default=1.0, help="Gamma (>1 aydınlatır, örn 1.4)")
    g.add_argument("--contrast", type=float, default=1.0, help="Kontrast çarpanı (örn 1.2)")
    g.add_argument("--brightness", type=float, default=0.0, help="Parlaklık ofseti -1.0 .. 1.0")
    g.add_argument("--color-boost", type=float, default=COLOR_BOOST_DEFAULT,
                   help="Karakter/braille renk parlaklığı 0..1 (0 = kapalı)")
    g.add_argument("--invert", action="store_true", help="Açık zeminde koyu mürekkep (beyaz kağıt görünümü)")
    g.add_argument("--dither", action="store_true", help="Sıralı (Bayer) dither: ince tonlar için")


def build_tone(args):
    if args.gamma <= 0:
        raise ValueError("--gamma 0'dan büyük olmalı")
    return ToneMapper(auto=not args.no_auto_contrast, gamma=args.gamma, contrast=args.contrast,
                      brightness=args.brightness, color_boost=args.color_boost,
                      invert=args.invert, dither=args.dither)


def update_ytdlp():
    print("\033[93m[*] yt-dlp güncelleniyor...\033[0m")
    rc = subprocess.call([sys.executable, "-m", "pip", "install", "-U", "yt-dlp"])
    print("\033[92m[✓] yt-dlp güncel.\033[0m" if rc == 0 else "\033[91m[✗] Güncelleme başarısız.\033[0m")


def build_contact_sheet(paths, out_path, columns, bg):
    from PIL import Image
    imgs = [Image.open(p).convert("RGB") for p in paths]
    w = max(i.width for i in imgs)
    h = max(i.height for i in imgs)
    cols = max(1, min(columns, len(imgs)))
    rows = -(-len(imgs) // cols)
    m = SHEET_MARGIN
    sheet = Image.new("RGB", (cols * w + (cols + 1) * m, rows * h + (rows + 1) * m), tuple(bg))
    for k, im in enumerate(imgs):
        r, c = divmod(k, cols)
        sheet.paste(im, (m + c * (w + m), m + r * (h + m)))
    sheet.save(out_path)
    return out_path


IMAGE_OUT_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
TEXT_OUT_EXTS = (".txt", ".ansi", ".html")


def main():
    available_modes = get_available_modes()
    parser = argparse.ArgumentParser(
        description="Evrensel ASCII Oynatıcı & Donanım Hızlandırmalı Render/Snapshot Motoru",
        formatter_class=argparse.RawDescriptionHelpFormatter
    )

    parser.add_argument("--list-encoders", action="store_true", help="Kullanılabilir GPU/CPU kodlayıcıları listeler")
    parser.add_argument("--info", "--terminal-info", action="store_true", help="Terminal profilini raporlar")
    parser.add_argument("--update-ytdlp", action="store_true", help="yt-dlp'yi günceller (YouTube bozulursa ilk çare)")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cookies-from-browser", metavar="TARAYICI", default=None,
                        help="Giriş/yaş kısıtlı videolar için çerezleri tarayıcıdan al (firefox, chrome, brave...)")
    tone_parent = argparse.ArgumentParser(add_help=False)
    add_tone_arguments(tone_parent)

    subparsers = parser.add_subparsers(dest="command", help="Eylem Modu")

    # 1. PLAY
    p_play = subparsers.add_parser("play", parents=[common, tone_parent],
                                   help="Terminalde doğrudan canlı ASCII oynatıcıyı başlatır")
    p_play.add_argument("source", help="Kaynak dosya yolu, klasör, glob, .txt liste veya URL")
    p_play.add_argument("-m", "--mode", choices=available_modes, default="ascii", help="Görsel stil")
    p_play.add_argument("-q", "--quality", type=int, default=720,
                        help="YouTube giriş tavan kalitesi (terminal için 720 yeterli; düşük = daha az decode yükü)")
    p_play.add_argument("--no-enhance", action="store_true", help="Kontrast/doygunluk/keskinleştirme filtresini kapat")
    p_play.add_argument("--av-offset", type=int, default=0,
                        help="Görüntü gecikmesi ms (+ = görüntüyü geciktir). Oynatırken [ ve ] ile de ayarlanır")
    p_play.add_argument("--color", choices=["auto", "truecolor", "256"], default="auto",
                        help="Terminal renk derinliği (auto: COLORTERM'e bakar, yoksa 256)")
    p_play.add_argument("--loop", action="store_true", help="Liste bitince baştan başla")

    # 2. SNAPSHOT
    p_snap = subparsers.add_parser("snapshot", aliases=["snap", "image"], parents=[common, tone_parent],
                                   help="Videodan/akıştan yüksek çözünürlüklü ASCII ekran görüntüsü / duvar kağıdı çıkarır")
    p_snap.add_argument("source", help="Kaynak dosya yolu, klasör, glob, .txt liste veya URL")
    p_snap.add_argument("-o", "--output", default="renders/snapshot.png",
                        help="Çıktı: .png .jpg .webp (resim) | .txt .ansi .html (metin) | klasör (toplu işlemde)")
    p_snap.add_argument("-s", "--start", type=float, default=0.0, help="Hangi saniyeden yakalanacağı (örn: 21)")
    p_snap.add_argument("-c", "--cols", type=int, default=None, help="Yatay ızgara hücre sayısı (örn: 384, 512)")
    p_snap.add_argument("--res", "--resolution", type=str, default=None,
                        help="Hedef çözünürlük (720p, 1080p, 2k, 4k, 8k veya 3840x2160)")
    p_snap.add_argument("-m", "--mode", choices=available_modes, default="block", help="Görsel stil")
    p_snap.add_argument("--font", type=str, default=None, help="Özel TTF/OTF font")
    p_snap.add_argument("-q", "--quality", type=int, default=1080, help="Giriş akış çözünürlüğü (1080, 2160 vb.)")
    p_snap.add_argument("--every", type=float, default=None, metavar="SN", help="Her SN saniyede bir kare al (çoklu çıktı)")
    p_snap.add_argument("--count", type=int, default=6, help="--every ile alınacak kare sayısı (varsayılan 6)")
    p_snap.add_argument("--sheet", type=int, default=0, metavar="SÜTUN", help="Çoklu kareleri bu sütun sayısıyla tek kontak sayfasında birleştir")
    p_snap.add_argument("--transparent", action="store_true", help="Şeffaf arka plan (.png / .webp)")
    p_snap.add_argument("--bg", type=str, default=None, metavar="#RRGGBB", help="Arka plan rengi")

    # 3. RENDER
    p_ren = subparsers.add_parser("render", parents=[common, tone_parent],
                                  help="Donanım hızlandırmalı ASCII video (MP4) veya animasyonlu GIF üretir")
    p_ren.add_argument("source", help="Kaynak dosya yolu, klasör, glob veya URL")
    p_ren.add_argument("-o", "--output", default="renders/video.mp4", help="Çıktı video dosyası (.mp4 veya .gif)")
    p_ren.add_argument("-m", "--mode", choices=available_modes, default="ascii", help="Görsel stil")
    p_ren.add_argument("-p", "--profile", choices=["crisp", "compact"], default="crisp", help="Netlik profili")
    p_ren.add_argument("-s", "--start", type=float, default=0.0, help="Başlangıç saniyesi")
    p_ren.add_argument("-t", "--end", type=float, default=None, help="Bitiş saniyesi")
    p_ren.add_argument("-d", "--duration", type=float, default=None, help="İşlenecek süre (sn)")
    p_ren.add_argument("-c", "--cols", type=int, default=None, help="Yatay karakter sayısı")
    p_ren.add_argument("--res", "--resolution", type=str, default=None,
                       help=f"Çıkış çözünürlüğü (720p, 1080p, 4k, 1920x1080 | native). Varsayılan: "
                            f"{DEFAULT_VIDEO_RES} (GIF için {DEFAULT_GIF_RES})")
    p_ren.add_argument("-e", "--encoder", choices=["auto", "nvenc", "qsv", "amf", "vaapi", "videotoolbox", "cpu"], default="auto")
    p_ren.add_argument("--fps", type=int, default=30, help="FPS")
    p_ren.add_argument("-q", "--quality", type=int, default=1080, help="Giriş akış kalitesi")
    p_ren.add_argument("-cq", "--render-quality", type=int, default=None, help="CQ/CRF sıkıştırma değeri")
    p_ren.add_argument("--gif-palette", choices=["frame", "global"], default="frame",
                       help="GIF paleti: frame = kare başına (daha doğru renk), global = tek palet (daha küçük)")
    p_ren.add_argument("--font", type=str, default=None, help="Özel TTF/OTF font")
    p_ren.add_argument("--bg", type=str, default=None, metavar="#RRGGBB", help="Arka plan rengi")

    # Hızlı geriye uyumluluk: doğrudan link/dosya yazıldıysa
    known = ["play", "snapshot", "snap", "image", "render", "--info", "--terminal-info",
             "--list-encoders", "--update-ytdlp", "-h", "--help"]
    if len(sys.argv) > 1 and sys.argv[1] not in known:
        if "-r" in sys.argv or "--render" in sys.argv:
            sys.argv.insert(1, "render")
            sys.argv = [a for a in sys.argv if a not in ["-r", "--render"]]
        else:
            sys.argv.insert(1, "play")

    if "--info" in sys.argv or "--terminal-info" in sys.argv:
        print_terminal_profile()
        return
    if "--list-encoders" in sys.argv:
        list_hardware_encoders()
        return
    if "--update-ytdlp" in sys.argv:
        update_ytdlp()
        return

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    try:
        tone = build_tone(args)
        bg = parse_color(getattr(args, "bg", None))
    except ValueError as e:
        print(f"\033[91mHata: {e}\033[0m")
        return

    term_metrics = get_terminal_metrics()
    sys_font_path, _ = detect_system_monospace_font()
    cookies = args.cookies_from_browser

    # 1. EYLEM: PLAY  (n/p: liste içinde gez, --loop: baştan başla)
    if args.command == "play":
        targets = resolve_input_targets(args.source)
        i = 0
        while 0 <= i < len(targets):
            target = targets[i]
            print(f"\n[{i + 1}/{len(targets)}] Oynatılıyor: {target}")
            action = "end"
            try:
                info = SourceResolver(target, target_quality=args.quality, interactive=True,
                                      cookies_from_browser=cookies).resolve()
                player = TerminalPlayer(info, mode=args.mode, enhance=not args.no_enhance,
                                        av_offset_ms=args.av_offset, tone=tone, color=args.color)
                action = player.play()
            except KeyboardInterrupt:
                action = "quit"
                print("\nGeçildi...")
            except Exception as e:
                print(f"Hata: {target} oynatılamadı ({e})")
            if action == "quit":
                break
            i = max(0, i - 1) if action == "prev" else i + 1
            if i >= len(targets) and args.loop:
                i = 0
        return

    # 2. EYLEM: SNAPSHOT
    if args.command in ["snapshot", "snap", "image"]:
        cols = args.cols if args.cols is not None else term_metrics["cols"]
        try:
            target_res = parse_target_resolution(args.res)
        except ValueError as e:
            print(f"\033[91mHata: {e}\033[0m")
            return
        font_path = args.font if args.font else sys_font_path
        ext = Path(args.output).suffix.lower()
        if ext not in IMAGE_OUT_EXTS + TEXT_OUT_EXTS:
            ext = ".png"
        is_text = ext in TEXT_OUT_EXTS

        targets = resolve_input_targets(args.source)
        multi = len(targets) > 1
        for idx, target in enumerate(targets, 1):
            if len(targets) > 1:
                print(f"\n[{idx}/{len(targets)}] İşleniyor: {target}")
            try:
                if multi:
                    out_dir = args.output if is_dir_like(args.output) else (os.path.dirname(args.output) or "renders") + "/"
                    base_path = determine_output_path(target, out_dir, ext.lstrip("."))
                else:
                    base_path = determine_output_path(target, args.output, ext.lstrip("."))

                info = SourceResolver(target, target_quality=args.quality, interactive=False,
                                      cookies_from_browser=cookies).resolve()
                renderer = FileRenderer(info, mode=args.mode, font_size=term_metrics["cell_h"],
                                        font_path=font_path, tone=tone, bg=bg)

                times = [args.start]
                if args.every:
                    times = [args.start + k * args.every for k in range(max(1, args.count))]
                    if info.duration:
                        times = [t for t in times if t < info.duration] or [args.start]

                stem, suffix = os.path.splitext(base_path)
                outputs = []
                for k, t in enumerate(times, 1):
                    out_path = base_path if len(times) == 1 else f"{stem}_{k:03d}{suffix}"
                    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
                    ok = renderer.render_image(out_path, cols=cols, start=t,
                                               target_resolution=target_res, transparent=args.transparent)
                    if ok:
                        outputs.append(out_path)

                if args.sheet and len(outputs) > 1 and not is_text:
                    sheet_bg = tuple(int(v) for v in renderer.bg)
                    sheet_path = build_contact_sheet(outputs, f"{stem}_sheet{suffix}", args.sheet, sheet_bg)
                    print(f"\033[92m[✓] Kontak sayfası:\033[0m {sheet_path}\n")
            except Exception as e:
                print(f"\033[91mHata ({target}): {e}\033[0m")
        return

    # 3. EYLEM: RENDER (Video/GIF)
    if args.command == "render":
        cols = args.cols if args.cols is not None else term_metrics["cols"]
        duration = (args.end - args.start) if args.end is not None else args.duration
        out_fmt = "gif" if args.output.lower().endswith(".gif") else "mp4"
        try:
            target_res = parse_target_resolution(args.res or (DEFAULT_GIF_RES if out_fmt == "gif" else DEFAULT_VIDEO_RES))
        except ValueError as e:
            print(f"\033[91mHata: {e}\033[0m")
            return
        font_path = args.font if args.font else sys_font_path

        targets = resolve_input_targets(args.source)
        total = len(targets)
        for idx, target in enumerate(targets, 1):
            print(f"\n[{idx}/{total}] İşleniyor: {target}")
            try:
                if total > 1 and not is_dir_like(args.output):
                    out_path = determine_output_path(target, "renders/", out_fmt)
                else:
                    out_path = determine_output_path(target, args.output, out_fmt)
                Path(out_path).parent.mkdir(parents=True, exist_ok=True)

                info = SourceResolver(target, target_quality=args.quality, interactive=False,
                                      cookies_from_browser=cookies).resolve()
                renderer = FileRenderer(info, mode=args.mode, font_size=term_metrics["cell_h"],
                                        font_path=font_path, encoder=args.encoder, tone=tone, bg=bg)
                renderer.render_video(
                    out_path, cols=cols, fps=args.fps, start=args.start, duration=duration,
                    render_quality=args.render_quality,        # None → kodlayıcıya uygun varsayılan
                    profile=args.profile, target_resolution=target_res, gif_palette=args.gif_palette,
                )
            except Exception as e:
                print(f"\033[91mHata ({target}): {e}\033[0m")


if __name__ == "__main__":
    main()
