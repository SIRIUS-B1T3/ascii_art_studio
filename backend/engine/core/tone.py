import numpy as np
from backend.engine.core.constants import (
    TONE_LO_PCT, TONE_HI_PCT, TONE_SMOOTH, TONE_SCENE_CUT, TONE_MIN_RANGE,
    COLOR_BOOST_DEFAULT, BAYER_4,
)


class ToneMapper:
    """Kare başına ton düzeltmesi.

    Karakter/braille modlarında koyu sahneler "çamurlaşır" (az karakter, sönük renk).
    Bu sınıf:
      • otomatik seviye (2-98 yüzdelik) — videoda EMA ile yumuşatılır, titremez
      • gamma / kontrast / parlaklık
      • renk parlaklaştırma (karakter zaten tonu taşıdığı için renk tam parlak olabilir)
      • invert (açık zeminde koyu mürekkep) ve sıralı dither seçeneklerini taşır.
    Blok modunda otomatik seviye ve renk boost'u uygulanmaz (görüntü olduğu gibi kalır);
    yalnızca kullanıcı gamma/kontrast/parlaklık verdiyse uygulanır.
    """

    def __init__(self, auto=True, gamma=1.0, contrast=1.0, brightness=0.0,
                 color_boost=COLOR_BOOST_DEFAULT, invert=False, dither=False,
                 smooth=TONE_SMOOTH):
        self.auto = auto
        self.gamma = gamma
        self.contrast = contrast
        self.brightness = brightness
        self.color_boost = max(0.0, min(1.0, color_boost))
        self.invert = invert
        self.dither = dither
        self.smooth = smooth
        self._lo = None
        self._hi = None

    def reset(self):
        """Sahne/seek değişiminde yumuşatma durumunu sıfırla."""
        self._lo = self._hi = None

    @property
    def manual(self):
        return self.gamma != 1.0 or self.contrast != 1.0 or self.brightness != 0.0

    # ───────────────────────── seviyeler ─────────────────────────
    def _levels(self, rgb):
        gray = ((rgb[:, :, 0].astype(np.uint16) * 77 + rgb[:, :, 1].astype(np.uint16) * 150 +
                 rgb[:, :, 2].astype(np.uint16) * 29) >> 8).astype(np.uint8)
        cdf = np.cumsum(np.bincount(gray.ravel(), minlength=256)) / gray.size
        lo = float(np.searchsorted(cdf, TONE_LO_PCT / 100.0))
        hi = float(np.searchsorted(cdf, TONE_HI_PCT / 100.0))

        if hi - lo < TONE_MIN_RANGE:                      # boş/fade kare: aralığı dondur
            if self._lo is not None:
                return self._lo, self._hi
            return 0.0, 255.0

        if self._lo is None or abs(lo - self._lo) > TONE_SCENE_CUT or abs(hi - self._hi) > TONE_SCENE_CUT:
            self._lo, self._hi = lo, hi                   # ilk kare / sahne değişimi
        else:
            a = self.smooth
            self._lo += (lo - self._lo) * a
            self._hi += (hi - self._hi) * a
        return self._lo, self._hi

    def _lut(self, lo, hi):
        x = (np.arange(256, dtype=np.float32) - lo) / max(1.0, hi - lo)
        x = np.clip(x, 0.0, 1.0)
        if self.gamma != 1.0:
            x = x ** (1.0 / self.gamma)
        if self.contrast != 1.0:
            x = (x - 0.5) * self.contrast + 0.5
        if self.brightness != 0.0:
            x = x + self.brightness
        return (np.clip(x, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)

    # ───────────────────────── ana işlem ─────────────────────────
    def process(self, rgb, mode):
        """(gri_kaynağı, renk_kaynağı) döndürür; ikisi de (H,W,3) uint8."""
        is_block = mode == "block"
        use_auto = self.auto and not is_block

        graded = rgb
        if use_auto or self.manual:
            lo, hi = self._levels(rgb) if use_auto else (0.0, 255.0)
            graded = self._lut(lo, hi)[rgb]

        color_src = graded
        if not is_block and self.color_boost > 0.0 and not self.invert:
            m = graded.max(axis=-1, keepdims=True).astype(np.float32)
            scaled = graded.astype(np.float32) * (255.0 / np.maximum(m, 1.0))
            mixed = graded.astype(np.float32) * (1.0 - self.color_boost) + scaled * self.color_boost
            color_src = np.clip(mixed + 0.5, 0, 255).astype(np.uint8)
        return graded, color_src

    # ───────────────────────── dither ─────────────────────────
    @staticmethod
    def bayer_map(h, w):
        """(h,w) sıralı dither eşik haritası, 0..1."""
        return np.tile(BAYER_4, (h // 4 + 1, w // 4 + 1))[:h, :w]
