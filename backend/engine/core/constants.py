"""Projedeki TÜM sabitlerin tek kaynağı.

Başka hiçbir dosyada karakter rampası, renk, eşik, geometri veya FPS gibi
değer hardcoded tutulmaz; hepsi buradan okunur.
"""
import numpy as np

# ─────────────────────────────────────────────────────────────────────────────
# 1) Karakter yoğunluk rampaları (koyu → parlak)  —  TEK MERKEZİ HARİTA
#    Yeni mod eklemek için sadece buraya bir satır eklemek yeterli:
#    dönüştürücü, atlas (glif haritası) ve oynatıcı otomatik olarak uyum sağlar.
# ─────────────────────────────────────────────────────────────────────────────
CHAR_PRESET_STRINGS = {
    # Mevcutlar
    "ascii": " .'`^\",:;Il!i><~+_-?][}{1)(|\\/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$",
    "dither": " ░▒▓█",
    "matrix": " .:+=*ﾘｸﾊﾐﾋｰｳｼﾅﾓﾆｻﾜﾂｵﾘｱﾎﾃﾏｹﾒｴｶｷﾑﾕﾗｾﾈｽﾀﾇﾍ#%@",
    "simple": " .:-=+*#%@",
    "blocks_gradual": "  ▂▃▄▅▆▇█",
    "L": " .ıIlL",

    # Yeni Eklenenler
    "blocks_quadrant": " ▖▗▘▙▚▛▜▟█",
    "blocks_horizontal": " ▏▎▍▌▋▊▉█",
    "crosshatch": " .-\\/|X#",
    "binary": " .01#█",
    "minimal": " .oO0@",
    "geometric": " ·•▪■█",
    "dense": " .:*I$VFNMWQ&@#█"
}

# Türetilmiş görünümler (elle düzenlenmez)
CHAR_PRESETS = {k: np.array(list(v)) for k, v in CHAR_PRESET_STRINGS.items()}
CHAR_CODE_PRESETS = {
    k: np.array([ord(c) for c in v], dtype=np.int32)
    for k, v in CHAR_PRESET_STRINGS.items()
}

# Karakter matrisi yerine özel hesaplama gerektiren modlar
SPECIAL_MODES = ["block", "braille"]

# ─────────────────────────────────────────────────────────────────────────────
# 2) Mod geometrisi: bir terminal hücresi kaç kaynak pikselini temsil eder?
#    (yatay, dikey). Boyut hesabı renderer ve player'da AYNI tablodan yapılır.
# ─────────────────────────────────────────────────────────────────────────────
MODE_GEOMETRY = {
    "block": (1, 2),     # yarım blok: hücre başına 2 dikey piksel
    "braille": (2, 4),   # braille: 2x4 nokta
}
DEFAULT_GEOMETRY = (1, 1)


def get_geometry(mode):
    return MODE_GEOMETRY.get(mode, DEFAULT_GEOMETRY)


# ─────────────────────────────────────────────────────────────────────────────
# 3) Braille
# ─────────────────────────────────────────────────────────────────────────────
BRAILLE_BASE = 0x2800
# 2 sütun x 4 satır nokta → bit değeri (Unicode braille standardı)
BRAILLE_MAP = np.array([
    [0x01, 0x08],
    [0x02, 0x10],
    [0x04, 0x20],
    [0x40, 0x80],
], dtype=np.uint16)
BRAILLE_THRESHOLD = 100   # gri eşik (0-255)

# ─────────────────────────────────────────────────────────────────────────────
# 4) Renkler
# ─────────────────────────────────────────────────────────────────────────────
BG_COLOR = (24, 25, 28)
MATRIX_FG = (0, 255, 70)

# ─────────────────────────────────────────────────────────────────────────────
# 5) Delta (değişen hücre) motoru
# ─────────────────────────────────────────────────────────────────────────────
DELTA_TOL_BLOCK = 14            # blok modunda renk toleransı
DELTA_TOL_CHAR = 12             # karakter/braille modunda renk toleransı
DELTA_FULL_REDRAW_RATIO = 0.60  # hücrelerin bu oranından fazlası değiştiyse tam çiz
COMPOSE_CHUNK_CELLS = 2048      # tek seferde birleştirilen hücre sayısı (RAM sınırı)

# ─────────────────────────────────────────────────────────────────────────────
# 6) Video / GIF / Görüntü çıktısı
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_FPS = 30.0
GIF_MAX_FPS = 15
GIF_PALETTE_COLORS = 128
SCALE_FLAGS = "area"            # büyük→küçük ölçeklemede en iyi ortalama (ASCII için ideal)
PIPE_QUEUE_DEPTH = 8            # okuma/yazma kuyruğu derinliği (kare)
PROGRESS_EVERY_FRAMES = 8
MIN_FONT_SIZE = 6
JPEG_QUALITY = 95

# Kalite varsayılanları: (crisp, compact)
DEFAULT_QUALITY = {
    "nvenc": (22, 28),
    "qsv": (22, 28),
    "amf": (22, 28),
    "vaapi": (22, 28),
    "videotoolbox": (65, 50),   # q:v ölçeği (yüksek = iyi)
    "cpu": (20, 26),
}

# ─────────────────────────────────────────────────────────────────────────────
# 7) Terminal oynatıcı
# ─────────────────────────────────────────────────────────────────────────────
TERMINAL_RESERVED_LINES = 2
DEFAULT_CELL_ASPECT = 0.5       # terminal hücresi en/boy (piksel bilgisi alınamazsa)
MIN_TERMINAL_ROWS = 4

PLAYER_MAX_FPS = 30.0              # terminal bunun üstünü zaten gösteremez
PLAYER_QUEUE_DEPTH = 6             # decode ile çizim arasındaki kare tamponu
PLAYER_LATE_FRAMES = 1.5           # kare bu kadar kare-süresi geç kaldıysa atla
PLAYER_MAX_CONSECUTIVE_DROPS = 4   # üst üste en fazla bu kadar atla (ekran donmasın)
PLAYER_AUDIO_STALE = 0.6           # ses saati bu kadar sn güncellenmezse "bayat" say
PLAYER_AUDIO_WAIT_TIMEOUT = 6.0    # ses başlamasını en fazla bu kadar bekle (sn)
PLAYER_SEEK_STEP = 5.0             # ←/→ ile atlama (sn)
PLAYER_OFFSET_STEP_MS = 50         # [ ve ] ile ses/görüntü ince ayarı
PLAYER_STATUS_INTERVAL = 0.25      # durum çubuğu yenileme aralığı (sn)
PLAYER_RUN_MERGE_GAP = 4           # değişen hücre aralarındaki ≤ bu kadar boşluk birleştirilir
PLAYER_RESIZE_CHECK_INTERVAL = 0.3
PLAYER_ENHANCE_FILTER = "unsharp=5:5:1.2:5:5:0.0,eq=contrast=1.20:saturation=1.40:brightness=0.02"
# Ağ akışları için (YouTube boru dolunca bağlantıyı keser)
RECONNECT_ARGS = ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]

# ─────────────────────────────────────────────────────────────────────────────
# 8) Fontlar
# ─────────────────────────────────────────────────────────────────────────────
FONT_FALLBACKS = [
    "DejaVuSansMono.ttf", "NotoSansMono-Regular.ttf", "UbuntuMono-R.ttf",
    "Consolas.ttf", "Courier New.ttf", "Courier",
]
# Glif eksikse (ör. yarım genişlik katakana) denenecek geniş kapsamlı fontlar
GLYPH_FALLBACK_FONTS = [
    "NotoSansMonoCJKjp-Regular.otf", "NotoSansCJK-Regular.ttc",
    "NotoSansJP-Regular.ttf", "DroidSansFallbackFull.ttf", "unifont.ttf",
]


def get_available_modes():
    """Kayıtlı tüm modları dinamik liste olarak döndürür."""
    return SPECIAL_MODES + list(CHAR_PRESETS.keys())


def is_valid_mode(mode):
    return mode in SPECIAL_MODES or mode in CHAR_PRESETS


# ─────────────────────────────────────────────────────────────────────────────
# 9) Ton / kontrast (core/tone.py)
# ─────────────────────────────────────────────────────────────────────────────
TONE_LO_PCT = 2                 # otomatik seviye: alt yüzdelik
TONE_HI_PCT = 98                # otomatik seviye: üst yüzdelik
TONE_SMOOTH = 0.12              # video: seviye geçişi (EMA); küçük = daha az titreme
TONE_SCENE_CUT = 45             # seviye bu kadar sıçrarsa sahne değişimi say, yumuşatma yapma
TONE_MIN_RANGE = 24             # dinamik aralık bundan darsa (fade/boş kare) seviyeyi dondur
COLOR_BOOST_DEFAULT = 0.5       # karakter/braille renk parlaklığı (0 = kapalı, 1 = tam parlak)
BRAILLE_THRESHOLD_NORM = 128    # ton normalizasyonu açıkken braille eşiği
INVERT_BG_COLOR = (245, 245, 242)   # --invert: açık zemin, koyu mürekkep
BAYER_4 = (np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
                    dtype=np.float32) + 0.5) / 16.0   # sıralı dither matrisi (0..1)

# ─────────────────────────────────────────────────────────────────────────────
# 10) Çıktı çözünürlüğü / kodlayıcı sınırları
# ─────────────────────────────────────────────────────────────────────────────
RESOLUTION_PRESETS = {
    "480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080), "fhd": (1920, 1080),
    "2k": (2560, 1440), "1440p": (2560, 1440), "4k": (3840, 2160), "2160p": (3840, 2160),
    "8k": (7680, 4320),
}
DEFAULT_VIDEO_RES = "1080p"
DEFAULT_GIF_RES = "720p"
MAX_H264_DIM = 4096             # donanım H.264 kodlayıcıların genişlik/yükseklik sınırı → aşılırsa HEVC
GIF_DEFAULT_PALETTE = "frame"   # "frame" (kare başı palet) | "global"
SHEET_MARGIN = 24               # kontak sayfası kenar boşluğu (px)

# ─────────────────────────────────────────────────────────────────────────────
# 11) YouTube çözümleme: sırayla denenecek yt-dlp ayarları
# ─────────────────────────────────────────────────────────────────────────────
YTDLP_ATTEMPTS = [
    {},
    {"extractor_args": {"youtube": {"player_client": ["android", "web"]}}},
    {"extractor_args": {"youtube": {"player_client": ["ios", "tv"]}}},
]
