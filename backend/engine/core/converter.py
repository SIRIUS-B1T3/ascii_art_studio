import numpy as np
from backend.engine.core.constants import (
    CHAR_CODE_PRESETS, BRAILLE_MAP, BRAILLE_BASE, BRAILLE_THRESHOLD, BRAILLE_THRESHOLD_NORM,
    MATRIX_FG,
)
from backend.engine.core.tone import ToneMapper


def rgb_to_xterm256(arr):
    """(...,3) uint8 → xterm-256 renk indeksi (...,) — 6x6x6 küp + gri rampası, vektörel."""
    a = arr.astype(np.int32)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    cube = 16 + 36 * ((r * 5 + 127) // 255) + 6 * ((g * 5 + 127) // 255) + ((b * 5 + 127) // 255)
    gray_lvl = (r + g + b) // 3
    gray_idx = 232 + np.clip((gray_lvl - 8) // 10, 0, 23)
    near_gray = (a.max(axis=-1) - a.min(axis=-1)) < 12
    return np.where(near_gray & (gray_lvl > 4) & (gray_lvl < 244), gray_idx, cube).astype(np.int32)


class FrameConverter:
    """RGB kare → mod'a özel ASCII verisi.

    Dönüş sözlüğü SÖZLEŞMESİ (renderer ve player bunu bekler):
      type == "char" | "braille" : {"type", "char_codes" (H,W int32), "colors" (H,W,3 uint8)}
      type == "block"            : {"type", "top_colors", "bot_colors"} (H,W,3 uint8)
    """

    @staticmethod
    def rgb_to_gray(rgb_frame):
        r = rgb_frame[:, :, 0].astype(np.uint16)
        g = rgb_frame[:, :, 1].astype(np.uint16)
        b = rgb_frame[:, :, 2].astype(np.uint16)
        return ((r * 77 + g * 150 + b * 29) >> 8).astype(np.uint8)

    @classmethod
    def to_ascii_data(cls, rgb_frame, mode="block", tone=None):
        tone = tone if tone is not None else None
        if tone is not None:
            rgb_gray, rgb_color = tone.process(rgb_frame, mode)
            invert, dither = tone.invert, tone.dither
        else:
            rgb_gray = rgb_color = rgb_frame
            invert = dither = False

        # 1. Karakter rampası modları
        if mode in CHAR_CODE_PRESETS:
            code_map = CHAR_CODE_PRESETS[mode]
            n = len(code_map)
            gray = cls.rgb_to_gray(rgb_gray)
            g = (255 - gray) if invert else gray
            if dither:
                h, w = g.shape
                step = 255.0 / (n - 1)
                gf = g.astype(np.float32) + (ToneMapper.bayer_map(h, w) - 0.5) * step
                idx = np.clip((gf * (n - 1) / 255.0 + 0.5).astype(np.int32), 0, n - 1)
            else:
                idx = (g.astype(np.uint16) * (n - 1)) // 255
            return {"type": "char", "char_codes": code_map[idx], "colors": rgb_color, "gray": gray}

        # 2. Braille (vektörel)
        if mode == "braille":
            th, tw, _ = rgb_frame.shape
            lines, cols = th // 4, tw // 2
            gray = cls.rgb_to_gray(rgb_gray)[: lines * 4, : cols * 2]
            g = (255 - gray) if invert else gray
            auto = tone is not None and tone.auto
            thr = BRAILLE_THRESHOLD_NORM if auto else BRAILLE_THRESHOLD
            if dither:
                thr_map = thr + (ToneMapper.bayer_map(lines * 4, cols * 2) - 0.5) * 255.0 * 0.9
                dots = (g.astype(np.float32) > thr_map).reshape(lines, 4, cols, 2)
            else:
                dots = (g > thr).reshape(lines, 4, cols, 2)
            codes = BRAILLE_BASE + (dots * BRAILLE_MAP[None, :, None, :]).sum(axis=(1, 3), dtype=np.int32)
            rgb = rgb_color[: lines * 4, : cols * 2].reshape(lines, 4, cols, 2, 3)
            colors = rgb.mean(axis=(1, 3)).astype(np.uint8)
            return {"type": "braille", "char_codes": codes.astype(np.int32), "colors": colors}

        # 3. Yarım blok
        if mode == "block":
            n = (rgb_frame.shape[0] // 2) * 2
            src = rgb_gray
            return {"type": "block", "top_colors": src[0:n:2], "bot_colors": src[1:n:2]}

        raise ValueError(f"Bilinmeyen mod: '{mode}'")

    # ───────────────────────── ANSI (terminal) çıktısı ─────────────────────────
    @classmethod
    def to_ansi_string(cls, rgb_frame, mode="block", tone=None):
        return cls.ansi_from_data(cls.to_ascii_data(rgb_frame, mode, tone), mode)

    @staticmethod
    def ansi_from_data(data, mode):
        """True-color ANSI dizisi. Renk yalnızca değiştiğinde yazılır."""
        lines = []
        if data["type"] == "block":
            top = data["top_colors"].tolist()
            bot = data["bot_colors"].tolist()
            for trow, brow in zip(top, bot):
                out, prev = [], None
                for t, b in zip(trow, brow):
                    key = (t[0], t[1], t[2], b[0], b[1], b[2])
                    if key != prev:
                        out.append(f"\033[38;2;{t[0]};{t[1]};{t[2]};48;2;{b[0]};{b[1]};{b[2]}m")
                        prev = key
                    out.append("▀")
                lines.append("".join(out))
        else:
            codes = data["char_codes"].tolist()
            is_matrix = mode == "matrix"
            colors = None if is_matrix else data["colors"].tolist()
            mr, mg, mb = MATRIX_FG
            for y, crow in enumerate(codes):
                out, prev = [], None
                if is_matrix:
                    out.append(f"\033[38;2;{mr};{mg};{mb}m")
                    out.append("".join(map(chr, crow)))
                else:
                    for x, cp in enumerate(crow):
                        c = colors[y][x]
                        key = (c[0], c[1], c[2])
                        if key != prev:
                            out.append(f"\033[38;2;{c[0]};{c[1]};{c[2]}m")
                            prev = key
                        out.append(chr(cp))
                lines.append("".join(out))
        return "\033[0m\n".join(lines) + "\033[0m"
