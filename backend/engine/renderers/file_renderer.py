import os
import sys
import time
import queue
import shutil
import tempfile
import threading
import functools
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from backend.engine.core.constants import (
    CHAR_PRESET_STRINGS, BRAILLE_MAP, BRAILLE_BASE, BG_COLOR, MATRIX_FG,
    DELTA_TOL_BLOCK, DELTA_TOL_CHAR, DELTA_FULL_REDRAW_RATIO, COMPOSE_CHUNK_CELLS,
    GIF_MAX_FPS, GIF_PALETTE_COLORS, SCALE_FLAGS, PIPE_QUEUE_DEPTH,
    PROGRESS_EVERY_FRAMES, MIN_FONT_SIZE, JPEG_QUALITY, FONT_FALLBACKS,
    GLYPH_FALLBACK_FONTS, get_geometry, is_valid_mode, get_available_modes,
    INVERT_BG_COLOR, MAX_H264_DIM, GIF_DEFAULT_PALETTE,
)
from backend.engine.core.converter import FrameConverter
from backend.engine.core.hardware import HardwareAccelerator
from backend.engine.renderers.text_exporter import export_text, is_text_output

_MATRIX_FG = np.array(MATRIX_FG, dtype=np.uint8)


def _put(q, item, abort_event):
    """Kuyruğa koy; karşı taraf öldüyse (abort_event) sonsuza dek bloklanma."""
    while True:
        try:
            q.put(item, timeout=0.2)
            return True
        except queue.Full:
            if abort_event.is_set():
                return False


class FileRenderer:
    def __init__(self, source_info, mode="block", font_size=16, font_path=None, encoder="auto",
                 tone=None, bg=None):
        if not is_valid_mode(mode):
            raise ValueError(f"Bilinmeyen mod '{mode}'. Geçerli modlar: {', '.join(get_available_modes())}")

        self.source = source_info
        self.mode = mode
        self.tone = tone
        default_bg = INVERT_BG_COLOR if (tone is not None and tone.invert) else BG_COLOR
        self.bg = np.array(bg if bg is not None else default_bg, dtype=np.uint8)
        self.font_size = font_size
        self.encoder_choice = encoder
        self.font_path = font_path

        self.atlas_tensor = None
        self.lookup_table = None
        self._atlas_dirty = True
        self._load_font(self.font_size)

        # Delta motoru önbelleği
        self._reset_delta_state()

    def _reset_delta_state(self):
        self.canvas_cache = None
        self.prev_codes = None
        self.prev_colors = None
        self.prev_top = None
        self.prev_bot = None

    # ───────────────────────────── Font ─────────────────────────────
    @staticmethod
    @functools.lru_cache(maxsize=None)
    def _fc_match(pattern):
        """fontconfig'ten dosya yolu (Linux). Yoksa None."""
        if not shutil.which("fc-match"):
            return None
        try:
            out = subprocess.run(["fc-match", "-f", "%{file}", pattern],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, timeout=3).stdout.strip()
            return out or None
        except Exception:
            return None

    @staticmethod
    def _try_font(path_or_name, size):
        try:
            return ImageFont.truetype(path_or_name, size)
        except (IOError, OSError):
            return None

    def _load_font(self, size):
        self.font_size = size
        self.font = None
        self.loaded_font_name = "Default"

        if self.font_path and os.path.exists(self.font_path):
            self.font = self._try_font(self.font_path, size)
            if self.font:
                self.loaded_font_name = os.path.basename(self.font_path)

        if self.font is None:
            candidates = list(FONT_FALLBACKS)
            fc = self._fc_match("monospace")
            if fc:
                candidates.insert(0, fc)
            for fb in candidates:
                self.font = self._try_font(fb, size)
                if self.font:
                    self.loaded_font_name = os.path.basename(fb)
                    break

        if self.font is None:
            self.font = ImageFont.load_default()
            self.loaded_font_name = "PIL.ImageFont.load_default"

        # Eksik glifler için yedek font zinciri (birincil font başta)
        self.fonts = [self.font]
        extra = list(GLYPH_FALLBACK_FONTS)
        fc_ja = self._fc_match("monospace:lang=ja")
        if fc_ja:
            extra.insert(0, fc_ja)
        for name in extra:
            f = self._try_font(name, size)
            if f and all(getattr(f, "path", None) != getattr(g, "path", None) for g in self.fonts):
                self.fonts.append(f)

        # Hücre ölçüleri: 'W' bbox'ı değil gerçek ilerleme (advance) genişliği
        try:
            ascent, descent = self.font.getmetrics()
            self.char_h = max(2, ascent + descent)
        except AttributeError:
            bbox = self.font.getbbox("M")
            self.char_h = max(2, bbox[3] - bbox[1] + 4)
        try:
            self.char_w = max(2, int(round(self.font.getlength("M"))))
        except AttributeError:
            bb = self.font.getbbox("M")
            self.char_w = max(2, bb[2] - bb[0])

        # yuv420p kodlama için çift boyut şart (aksi halde ffmpeg "not divisible by 2" ile düşer)
        self.char_w += self.char_w & 1
        self.char_h += self.char_h & 1
        self.font_aspect = self.char_w / self.char_h
        self._atlas_dirty = True

    # ───────────────────────── Glif atlası ─────────────────────────
    def _charset(self):
        chars = set(" ")
        for s in CHAR_PRESET_STRINGS.values():      # hardcoded liste yok; rampalardan türer
            chars.update(s)
        return [" "] + sorted(chars - {" "})        # boşluk her zaman index 0

    def _procedural_glyph(self, cp):
        """Blok elemanlarını font'a bağlı kalmadan, hücreyi boşluksuz doldurarak çiz."""
        w, h = self.char_w, self.char_h
        m = np.zeros((h, w), dtype=np.uint8)
        if 0x2581 <= cp <= 0x2588:                  # ▁▂▃▄▅▆▇█ (alttan n/8)
            rows = int(round((cp - 0x2580) / 8 * h))
            m[h - rows:, :] = 255
            return m
        if cp == 0x2580:                            # ▀
            m[: h // 2, :] = 255
            return m
        if cp in (0x2591, 0x2592, 0x2593):          # ░ ▒ ▓  (25/50/75%)
            m[:, :] = {0x2591: 64, 0x2592: 128, 0x2593: 192}[cp]
            return m
        return None

    def _font_glyph(self, ch):
        w, h = self.char_w, self.char_h
        if ch == " ":
            return np.zeros((h, w), dtype=np.uint8)
        first = None
        for f, notdef in zip(self.fonts, self._notdefs):
            im = Image.new("L", (w, h), color=0)
            ImageDraw.Draw(im).text((0, 0), ch, font=f, fill=255)
            arr = np.array(im, dtype=np.uint8)
            if first is None:
                first = arr
            if not arr.any():
                continue                            # font bu glifi çizemedi
            if notdef is not None and np.array_equal(arr, notdef):
                continue                            # "tofu" kutusu
            return arr
        return first

    def _braille_dot_masks(self):
        """8 nokta maskesini 4x süper-örnekleme ile (kenar yumuşatmalı) bir kez çiz."""
        w, h, ss = self.char_w, self.char_h, 4
        radius = max(1.0, min(w / 2, h / 4) * 0.42)
        masks = {}
        for r in range(4):
            for c in range(2):
                im = Image.new("L", (w * ss, h * ss), 0)
                cx = (2 * c + 1) / 4 * w * ss
                cy = (2 * r + 1) / 8 * h * ss
                rr = radius * ss
                ImageDraw.Draw(im).ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=255)
                im = im.resize((w, h), Image.LANCZOS)
                masks[(r, c)] = np.array(im, dtype=np.uint8)
        return masks

    def _build_fast_lookup_atlas(self):
        self.lookup_table = np.zeros(65536, dtype=np.int32)
        w, h = self.char_w, self.char_h

        # Birincil fontta .notdef ("tofu") glifinin görüntüsü
        self._notdefs = []
        for f in self.fonts:
            im = Image.new("L", (w, h), color=0)
            ImageDraw.Draw(im).text((0, 0), "\uffff", font=f, fill=255)
            arr = np.array(im, dtype=np.uint8)
            self._notdefs.append(arr if arr.any() else None)

        atlas = []
        for idx, ch in enumerate(self._charset()):
            mask = self._procedural_glyph(ord(ch))
            if mask is None:
                mask = self._font_glyph(ch)
            atlas.append(mask)
            self.lookup_table[ord(ch)] = idx

        # Braille 0x2800..0x28FF: 8 taban nokta maskesinin birleşimi
        dot_masks = self._braille_dot_masks()
        base_idx = len(atlas)
        for offset in range(256):
            m = np.zeros((h, w), dtype=np.uint8)
            for r in range(4):
                for c in range(2):
                    if offset & int(BRAILLE_MAP[r, c]):
                        m = np.maximum(m, dot_masks[(r, c)])
            atlas.append(m)
            self.lookup_table[BRAILLE_BASE + offset] = base_idx + offset

        self.atlas_tensor = np.stack(atlas).astype(np.uint8)
        self._atlas_dirty = False

    def _ensure_atlas(self):
        if self.mode != "block" and (self._atlas_dirty or self.atlas_tensor is None):
            self._build_fast_lookup_atlas()

    # ───────────────────────── Boyut hesabı ─────────────────────────
    def _calculate_dimensions(self, cols):
        aspect = self.source.aspect_ratio if (self.source.aspect_ratio and self.source.aspect_ratio > 0) else (16 / 9)
        px_x, px_y = get_geometry(self.mode)

        # Hücre fiziksel olarak char_w x char_h; mod ne olursa olsun satır sayısı budur.
        # (Eski kod blok modunda ×2 çarpıp görüntüyü dikeyde 2 kat uzatıyordu.)
        out_cols = max(2, cols)
        out_rows = max(2, int(round((out_cols / aspect) * self.font_aspect)))
        in_cols = out_cols * px_x
        in_rows = out_rows * px_y
        return max(4, in_cols), max(4, in_rows), out_cols, out_rows

    def _fit_font_to_resolution(self, cols, req_w, req_h):
        """Izgara (cols sütun) hedef çözünürlüğe SIĞACAK en büyük font boyutunu bul."""
        size = max(MIN_FONT_SIZE, self.font_size)
        for _ in range(8):
            self._load_font(size)
            _, _, oc, orr = self._calculate_dimensions(cols)
            w, h = oc * self.char_w, orr * self.char_h
            scale = min(req_w / w, req_h / h)
            new_size = max(MIN_FONT_SIZE, int(round(size * scale)))
            if new_size == size:
                break
            size = new_size
        # Taşma garantisi: hedefi aşıyorsa küçült
        while size > MIN_FONT_SIZE:
            self._load_font(size)
            _, _, oc, orr = self._calculate_dimensions(cols)
            if oc * self.char_w <= req_w and orr * self.char_h <= req_h:
                break
            size -= 1
        self._load_font(size)

    # ───────────────────────── Hücre birleştirme ─────────────────────────
    def _compose_cells(self, canvas, ys, xs, codes, colors, is_matrix):
        """Seçilen hücrelerin glif+renk karışımını canvas'a vektörel yaz (Python döngüsü yok)."""
        rows, cols = canvas.shape[0] // self.char_h, canvas.shape[1] // self.char_w
        view = canvas.reshape(rows, self.char_h, cols, self.char_w, 3)
        bg16 = self.bg.astype(np.uint16)

        for s in range(0, len(ys), COMPOSE_CHUNK_CELLS):
            cy, cx = ys[s:s + COMPOSE_CHUNK_CELLS], xs[s:s + COMPOSE_CHUNK_CELLS]
            cc = codes[cy, cx]
            safe = np.where((cc >= 0) & (cc < 65536), cc, 32)
            alpha = self.atlas_tensor[self.lookup_table[safe]].astype(np.uint16)[..., None]   # (n,h,w,1)
            if is_matrix:
                fg = np.broadcast_to(_MATRIX_FG.astype(np.uint16), (len(cy), 3))
            else:
                fg = colors[cy, cx].astype(np.uint16)                                          # (n,3)
            # alfa karışımı: (fg*a + bg*(255-a)) / 255  — uint16'da taşmaz (maks 65025)
            tile = (fg[:, None, None, :] * alpha + bg16 * (255 - alpha) + 127) // 255
            view[cy, :, cx, :, :] = tile.astype(np.uint8)

    def _fill_block_cells(self, canvas, top_c, bot_c, ys=None, xs=None):
        rows, cols = canvas.shape[0] // self.char_h, canvas.shape[1] // self.char_w
        view = canvas.reshape(rows, self.char_h, cols, self.char_w, 3)
        half = self.char_h // 2
        if ys is None:
            view[:, :half] = top_c[:, None, :, None, :]
            view[:, half:] = bot_c[:, None, :, None, :]
        else:
            view[ys, :half, xs] = top_c[ys, xs][:, None, None, :]
            view[ys, half:, xs] = bot_c[ys, xs][:, None, None, :]

    # ───────────────────────── Tam kare ─────────────────────────
    def _render_full_frame(self, ascii_data):
        dtype = ascii_data["type"]

        if dtype == "block":
            top_c, bot_c = ascii_data["top_colors"], ascii_data["bot_colors"]
            rows, cols = top_c.shape[:2]
            canvas = np.empty((rows * self.char_h, cols * self.char_w, 3), dtype=np.uint8)
            self._fill_block_cells(canvas, top_c, bot_c)
            return canvas

        codes, colors = ascii_data["char_codes"], ascii_data["colors"]
        rows, cols = codes.shape[:2]
        canvas = np.empty((rows * self.char_h, cols * self.char_w, 3), dtype=np.uint8)
        ys, xs = np.divmod(np.arange(rows * cols), cols)
        self._compose_cells(canvas, ys, xs, codes, colors, self.mode == "matrix")
        return canvas

    # ───────────────────────── Delta kare ─────────────────────────
    def _render_delta_frame(self, ascii_data):
        dtype = ascii_data["type"]
        is_block = dtype == "block"
        is_matrix = self.mode == "matrix"

        if self.canvas_cache is None:
            self.canvas_cache = self._render_full_frame(ascii_data)
            self._store_prev(ascii_data, None)
            return self.canvas_cache

        if is_block:
            top_c, bot_c = ascii_data["top_colors"], ascii_data["bot_colors"]
            d_top = np.abs(top_c.astype(np.int16) - self.prev_top.astype(np.int16)).max(axis=-1) > DELTA_TOL_BLOCK
            d_bot = np.abs(bot_c.astype(np.int16) - self.prev_bot.astype(np.int16)).max(axis=-1) > DELTA_TOL_BLOCK
            changes = d_top | d_bot
        else:
            codes, colors = ascii_data["char_codes"], ascii_data["colors"]
            changes = codes != self.prev_codes
            if not is_matrix:   # matrix modunda renk sabit yeşil → renk farkı anlamsız
                d_col = np.abs(colors.astype(np.int16) - self.prev_colors.astype(np.int16)).max(axis=-1) > DELTA_TOL_CHAR
                changes |= d_col

        if changes.mean() > DELTA_FULL_REDRAW_RATIO:
            self.canvas_cache = self._render_full_frame(ascii_data)
            self._store_prev(ascii_data, None)
            return self.canvas_cache

        ys, xs = np.nonzero(changes)
        if len(ys) == 0:
            return self.canvas_cache

        if is_block:
            self._fill_block_cells(self.canvas_cache, top_c, bot_c, ys, xs)
        else:
            self._compose_cells(self.canvas_cache, ys, xs, codes, colors, is_matrix)

        # KRİTİK: önbelleği yalnızca DEĞİŞEN hücreler için güncelle.
        # (Eski kod tüm kareyi kaydediyordu → eşik altı değişimler sessizce birikip
        #  görüntüde kalıcı renk kayması / hayalet kalıntı bırakıyordu.)
        self._store_prev(ascii_data, changes)
        return self.canvas_cache

    def _store_prev(self, data, mask):
        if data["type"] == "block":
            if mask is None:
                self.prev_top, self.prev_bot = data["top_colors"].copy(), data["bot_colors"].copy()
            else:
                self.prev_top[mask] = data["top_colors"][mask]
                self.prev_bot[mask] = data["bot_colors"][mask]
        else:
            if mask is None:
                self.prev_codes, self.prev_colors = data["char_codes"].copy(), data["colors"].copy()
            else:
                self.prev_codes[mask] = data["char_codes"][mask]
                self.prev_colors[mask] = data["colors"][mask]

    # ───────────────────────── Resim ─────────────────────────
    def _grab_frame(self, start, in_cols, in_rows):
        expected = in_cols * in_rows * 3

        def fetch(fast_seek):
            cmd = ["ffmpeg"]
            if fast_seek and start > 0.0:
                cmd.extend(["-ss", f"{start:.2f}"])
            if self.source.http_headers:
                cmd.extend(["-headers", self.source.http_headers])
            cmd.extend(["-i", self.source.video_url])
            if not fast_seek and start > 0.0:
                cmd.extend(["-ss", f"{start:.2f}"])
            cmd.extend(["-an", "-vframes", "1",
                        "-vf", f"scale={in_cols}:{in_rows}:flags={SCALE_FLAGS}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-loglevel", "error", "-"])
            return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout

        raw = fetch(True)
        if not raw or len(raw) < expected:
            sys.stdout.write("\033[93m[*] Hızlı atlama akışı boş döndü, hassas tarama yapılıyor...\033[0m\n")
            sys.stdout.flush()
            raw = fetch(False)
        if not raw or len(raw) < expected:
            return None
        return np.frombuffer(raw[:expected], dtype=np.uint8).reshape((in_rows, in_cols, 3))

    @staticmethod
    def _pad_to(canvas, out_w, out_h, fill):
        """Tuvali (out_h,out_w) içine ortala; kalan alan `fill` (kanal sayısı kadar değer); taşarsa ortadan kırp."""
        ch, cw = canvas.shape[:2]
        padded = np.empty((out_h, out_w, canvas.shape[2]), dtype=canvas.dtype)
        padded[:] = np.asarray(fill, dtype=canvas.dtype)
        oy, ox = max(0, (out_h - ch) // 2), max(0, (out_w - cw) // 2)
        cy, cx = max(0, (ch - out_h) // 2), max(0, (cw - out_w) // 2)
        hh, ww = min(ch, out_h), min(cw, out_w)
        padded[oy:oy + hh, ox:ox + ww] = canvas[cy:cy + hh, cx:cx + ww]
        return padded

    def _render_rgba(self, ascii_data):
        """Şeffaf arka plan: aynı kareyi siyah ve beyaz zeminde çiz, alfayı kesin hesapla.
        (siyah: a·fg   beyaz: a·fg + (1-a)·255   →   a = 1 - (beyaz-siyah)/255,  fg = siyah/a)"""
        saved = self.bg
        try:
            self.bg = np.array((0, 0, 0), dtype=np.uint8)
            cb = self._render_full_frame(ascii_data).astype(np.float32)
            if ascii_data["type"] == "block":                  # blok modu zaten tam opak
                return np.dstack([cb, np.full(cb.shape[:2], 255.0, np.float32)]).astype(np.uint8)
            self.bg = np.array((255, 255, 255), dtype=np.uint8)
            cw = self._render_full_frame(ascii_data).astype(np.float32)
        finally:
            self.bg = saved
        a = np.clip(1.0 - (cw - cb).mean(axis=-1) / 255.0, 0.0, 1.0)
        rgb = np.clip(cb / np.maximum(a[..., None], 1e-3), 0, 255)
        rgb[a < 0.004] = 0
        return np.dstack([rgb, a * 255.0]).astype(np.uint8)

    def render_image(self, output_file, cols=120, start=0.0, target_resolution=None, transparent=False):
        text_out = is_text_output(output_file)
        if transparent and not output_file.lower().endswith((".png", ".webp")):
            raise ValueError("--transparent yalnızca .png veya .webp çıktıyla kullanılabilir.")
        if target_resolution and not text_out:
            req_w, req_h = target_resolution
            self._fit_font_to_resolution(cols, req_w, req_h)

        in_cols, in_rows, out_cols, out_rows = self._calculate_dimensions(cols)
        final_w = out_cols * self.char_w
        final_h = out_rows * self.char_h
        out_w, out_h = (target_resolution if (target_resolution and not text_out) else (final_w, final_h))

        print("\n" + "=" * 70)
        print("          ASCII RESİM MOTORU (SNAPSHOT) BAŞLATILIYOR           ")
        print("=" * 70)
        print(f" Hedef Dosya        : {output_file}")
        print(f" Mod                : {self.mode.upper()}")
        print(f" Yakalanan Zaman    : {start:.2f}. saniye")
        print(f" Karakter Izgarası  : {out_cols} Sütun x {out_rows} Satır")
        if not text_out:
            print(f" Aktif Font         : {self.loaded_font_name} (Hücre: {self.char_w}x{self.char_h} px)")
            print(f" Çıktı Çözünürlüğü  : {out_w}x{out_h} piksel" + (" (şeffaf)" if transparent else ""))
        print(f" Giriş Piksel Ölçeği: {in_cols}x{in_rows}")
        print("=" * 70 + "\n")

        t0 = time.time()
        frame = self._grab_frame(start, in_cols, in_rows)
        if frame is None:
            print("\033[91mHata: İstenen kareden görüntü alınamadı.\033[0m")
            return False

        if self.tone is not None:
            self.tone.reset()
        ascii_data = FrameConverter.to_ascii_data(frame, self.mode, self.tone)

        if text_out:
            export_text(output_file, ascii_data, self.mode, tuple(int(v) for v in self.bg))
            print(f"\033[92m[✓] Tamamlandı!\033[0m Süre: {time.time() - t0:.2f} sn | Çıktı: {output_file} "
                  f"(\033[93m{os.path.getsize(output_file) / 1024:.1f} KB\033[0m)\n")
            return True

        self._ensure_atlas()
        if transparent:
            arr = self._render_rgba(ascii_data)
            if target_resolution:
                arr = self._pad_to(arr, out_w, out_h, (0, 0, 0, 0))
            img = Image.fromarray(arr, "RGBA")
        else:
            arr = self._render_full_frame(ascii_data)
            if target_resolution:
                arr = self._pad_to(arr, out_w, out_h, self.bg)
            img = Image.fromarray(arr)

        low = output_file.lower()
        if low.endswith(".png"):
            img.save(output_file, format="PNG", optimize=True)
        elif low.endswith(".webp"):
            img.save(output_file, format="WEBP", quality=95, method=4)
        else:
            img.convert("RGB").save(output_file, quality=JPEG_QUALITY, subsampling=0)

        elapsed = time.time() - t0
        size_kb = os.path.getsize(output_file) / 1024
        res_h, res_w = arr.shape[:2]
        print(f"\033[92m[✓] Tamamlandı!\033[0m Süre: {elapsed:.2f} sn | Çözünürlük: {res_w}x{res_h} px | "
              f"Çıktı: {output_file} (\033[93m{size_kb:.1f} KB\033[0m)\n")
        return True

    # ───────────────────────── Video / GIF ─────────────────────────
    def _build_write_cmd(self, output_file, final_w, final_h, fps, start, duration,
                         is_gif, enc_key, profile, render_quality, target=None,
                         gif_palette=GIF_DEFAULT_PALETTE):
        use_audio = (not is_gif) and bool(self.source.audio_url)

        # Hedef çözünürlük: içerik sığmıyorsa küçült, sonra ortalayıp arka planla doldur
        pre = []
        inner_w, inner_h = final_w, final_h
        out_w, out_h = final_w, final_h
        if target:
            out_w, out_h = target
            if final_w > out_w or final_h > out_h:
                k = min(out_w / final_w, out_h / final_h)
                inner_w, inner_h = max(2, int(final_w * k) // 2 * 2), max(2, int(final_h * k) // 2 * 2)
                pre.append(f"scale={inner_w}:{inner_h}:flags={SCALE_FLAGS}")
            if (inner_w, inner_h) != (out_w, out_h):
                bgx = "%02x%02x%02x" % tuple(int(v) for v in self.bg)
                pre.append(f"pad={out_w}:{out_h}:{(out_w - inner_w) // 2}:{(out_h - inner_h) // 2}:color=0x{bgx}")
        pre_chain = ",".join(pre)

        init_args, vf, enc_args = ([], None, [])
        if not is_gif:
            init_args, vf, enc_args = HardwareAccelerator.build_video_args(
                enc_key, profile, render_quality, fps, out_w, out_h)
            if pre_chain:
                vf = pre_chain + "," + vf

        cmd = ["ffmpeg", "-y", "-loglevel", "error", *init_args,
               "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{final_w}x{final_h}", "-r", str(fps), "-i", "-"]

        if use_audio:
            if start > 0.0:
                cmd += ["-ss", f"{start:.2f}"]
            hdr = getattr(self.source, "audio_http_headers", None) or self.source.http_headers
            if hdr and not self.source.is_local:
                cmd += ["-headers", hdr]
            if duration:
                cmd += ["-t", f"{duration:.2f}"]
            cmd += ["-i", self.source.audio_url]
            cmd += ["-map", "0:v:0", "-map", "1:a:0?"]

        if is_gif:
            # Düz renkli ASCII'de dither gürültü + boyut ekler → yalnızca blok (fotoğrafik) modda kullan
            dither = "bayer:bayer_scale=3" if self.mode == "block" else "none"
            if gif_palette == "global":
                pal = f"palettegen=max_colors={GIF_PALETTE_COLORS}:stats_mode=diff"
                use = f"paletteuse=dither={dither}:diff_mode=rectangle"
            else:
                pal = f"palettegen=max_colors={GIF_PALETTE_COLORS}:stats_mode=single"
                use = f"paletteuse=new=1:dither={dither}:diff_mode=rectangle"
            chain = (pre_chain + "," if pre_chain else "") + f"split[s0][s1];[s0]{pal}[p];[s1][p]{use}"
            cmd += ["-vf", chain, "-loop", "0"]
        else:
            cmd += ["-vf", vf, *enc_args]
            if use_audio:
                cmd += ["-c:a", "aac", "-b:a", "128k", "-shortest"]
            if output_file.lower().endswith((".mp4", ".mov", ".m4v")):
                cmd += ["-movflags", "+faststart"]

        cmd.append(output_file)
        return cmd

    def _progress_line(self, frame_count, total_frames, total_sec, fps, start_time, last_time, last_count):
        now = time.time()
        elapsed = max(0.001, now - start_time)
        interval = max(0.001, now - last_time)
        instant_fps = (frame_count - last_count) / interval
        avg_fps = frame_count / elapsed
        speed = avg_fps / fps
        cur_sec = int(frame_count / fps)
        cur_str = f"{cur_sec // 60:02d}:{cur_sec % 60:02d}"
        bar_len = 25

        if total_frames > 0:
            frac = min(1.0, frame_count / total_frames)
            bar = "█" * int(bar_len * frac) + "░" * (bar_len - int(bar_len * frac))
            tot = int(total_sec)
            rem = int(max(0, total_frames - frame_count) / max(0.1, avg_fps))
            line = (
                f"\r\033[K[\033[92m{bar}\033[0m] {frac * 100:5.1f}% | "
                f"\033[93m{cur_str}/{tot // 60:02d}:{tot % 60:02d}\033[0m ({frame_count}/{total_frames} f) | "
                f"\033[96m{instant_fps:4.1f} FPS\033[0m (x{speed:.2f}) | "
                f"ETA: \033[95m{rem // 60:02d}:{rem % 60:02d}\033[0m"
            )
        else:
            line = f"\r\033[Kİşlenen: {cur_str} ({frame_count} f) | {instant_fps:4.1f} FPS (x{speed:.2f})"
        return line, now

    def render_video(self, output_file, cols=120, fps=30, start=0.0, duration=None, render_quality=None,
                     profile="crisp", target_resolution=None, gif_palette=GIF_DEFAULT_PALETTE):
        is_gif = output_file.lower().endswith(".gif")
        if is_gif and fps > GIF_MAX_FPS:
            fps = GIF_MAX_FPS

        target = None
        if target_resolution:
            target = (target_resolution[0] // 2 * 2, target_resolution[1] // 2 * 2)
            self._fit_font_to_resolution(cols, *target)

        in_cols, in_rows, out_cols, out_rows = self._calculate_dimensions(cols)
        frame_bytes = in_cols * in_rows * 3
        final_w = out_cols * self.char_w
        final_h = out_rows * self.char_h
        shown_w, shown_h = target if target else (final_w, final_h)

        total_sec = duration if duration else (self.source.duration - start if self.source.duration else 0.0)
        total_frames = int(total_sec * fps) if total_sec > 0 else 0

        if is_gif:
            enc_key, enc_info = "gif", {"name": "GIF (palettegen/paletteuse)"}
        elif self.encoder_choice == "auto":
            enc_key, enc_info = HardwareAccelerator.get_best_encoder()
        else:
            enc_key = self.encoder_choice
            enc_info = HardwareAccelerator.ENCODER_PROFILES.get(enc_key, HardwareAccelerator.ENCODER_PROFILES["cpu"])

        prof_label = "JİLET KESKİN (Crisp)" if profile == "crisp" else "KOMPAKT BOYUT (Compact)"

        print("\n" + "=" * 70)
        print("          DELTA-ACCELERATED RENDER MOTORU BAŞLATILIYOR          ")
        print("=" * 70)
        print(f" Hedef Dosya        : {output_file}")
        print(f" Profil / Netlik    : {prof_label}")
        print(f" Video Çözünürlüğü  : {shown_w}x{shown_h} @ {fps} FPS" + (f" (içerik {final_w}x{final_h})" if target and (final_w, final_h) != target else ""))
        print(f" Aktif Font         : {self.loaded_font_name} ({self.char_w}x{self.char_h} px)")
        print(f" Izgara Yoğunluğu   : {out_cols} Sütun x {out_rows} Satır (~{out_cols * out_rows:,} karakter/kare)")
        print(f" Donanım Kodlayıcı  : [{enc_key.upper()}] -> {enc_info['name']}")
        print(f" Toplam İşlenecek   : {total_sec:.1f} saniye ({total_frames:,} kare)")
        print("=" * 70 + "\n")

        if enc_key not in ("cpu", "gif") and max(shown_w, shown_h) > MAX_H264_DIM:
            print(f"\033[93m[!] {shown_w}x{shown_h} donanım H.264 sınırını ({MAX_H264_DIM}) aşıyor → HEVC kullanılacak.\033[0m")
        if target is None and max(final_w, final_h) > 4096 and not is_gif:
            print("\033[93m[!] Çözünürlük çok yüksek; --res 1080p / 4k ile sınırlamanız önerilir.\033[0m")

        self._ensure_atlas()
        if self.tone is not None:
            self.tone.reset()

        # fps filtresi ölçeklemeden ÖNCE: atılacak kareler hiç ölçeklenmez
        read_cmd = ["ffmpeg"]
        if start > 0.0:
            read_cmd += ["-ss", f"{start:.2f}"]
        if self.source.http_headers:
            read_cmd += ["-headers", self.source.http_headers]
        read_cmd += ["-i", self.source.video_url, "-an",
                     "-vf", f"fps={fps},scale={in_cols}:{in_rows}:flags={SCALE_FLAGS}",
                     "-f", "rawvideo", "-pix_fmt", "rgb24"]
        if duration:
            read_cmd += ["-t", f"{duration:.2f}"]
        read_cmd += ["-loglevel", "error", "-"]

        write_cmd = self._build_write_cmd(output_file, final_w, final_h, fps, start, duration,
                                          is_gif, enc_key, profile, render_quality, target, gif_palette)

        err_file = tempfile.TemporaryFile()   # PIPE doldurup kilitlenmesin; hata varsa sonda gösteririz
        in_proc = subprocess.Popen(read_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        out_proc = subprocess.Popen(write_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err_file)

        self._reset_delta_state()

        # Okuma ve yazma ayrı iş parçacıklarında: decode / numpy / encode üst üste biner
        read_q = queue.Queue(maxsize=PIPE_QUEUE_DEPTH)
        write_q = queue.Queue(maxsize=PIPE_QUEUE_DEPTH)
        stop = threading.Event()
        write_failed = threading.Event()

        def reader():
            try:
                while not stop.is_set():
                    data = in_proc.stdout.read(frame_bytes)
                    if not data or len(data) < frame_bytes:
                        break
                    if not _put(read_q, data, stop):
                        return
            finally:
                _put(read_q, None, stop)

        def writer():
            try:
                while True:
                    item = write_q.get()
                    if item is None:
                        break
                    out_proc.stdin.write(item)
            except (BrokenPipeError, OSError):
                write_failed.set()
            finally:
                try:
                    out_proc.stdin.close()
                except Exception:
                    pass

        t_read = threading.Thread(target=reader, daemon=True)
        t_write = threading.Thread(target=writer, daemon=True)
        t_read.start()
        t_write.start()

        frame_count = 0
        start_time = time.time()
        last_time, last_count = start_time, 0

        try:
            while not write_failed.is_set():
                raw_data = read_q.get()
                if raw_data is None:
                    break

                rgb_frame = np.frombuffer(raw_data, dtype=np.uint8).reshape((in_rows, in_cols, 3))
                ascii_data = FrameConverter.to_ascii_data(rgb_frame, self.mode, self.tone)
                canvas = self._render_delta_frame(ascii_data)

                # tobytes() kopya alır → önbellek bir sonraki karede güvenle değiştirilebilir
                if not _put(write_q, canvas.tobytes(), write_failed):
                    break
                frame_count += 1

                if frame_count % PROGRESS_EVERY_FRAMES == 0 or frame_count == total_frames:
                    line, last_time = self._progress_line(
                        frame_count, total_frames, total_sec, fps, start_time, last_time, last_count)
                    last_count = frame_count
                    sys.stdout.write(line)
                    sys.stdout.flush()

        except KeyboardInterrupt:
            print("\n\n\033[93m[!] Render durduruldu! Son kareler kaydediliyor...\033[0m")
        finally:
            stop.set()
            try:
                in_proc.terminate()
                in_proc.wait(timeout=2.0)
            except Exception:
                try:
                    in_proc.kill()
                except Exception:
                    pass
            _put(write_q, None, write_failed)       # yazıcıya bitiş işareti
            t_write.join(timeout=60)
            sys.stdout.write("\r\033[K\033[93m[*] Video ve ses paketleniyor (Muxing)...\033[0m\n")
            sys.stdout.flush()
            rc = out_proc.wait()

        total_elapsed = max(0.001, time.time() - start_time)
        if rc != 0 or write_failed.is_set():
            err_file.seek(0)
            tail = err_file.read().decode("utf-8", "replace").strip().splitlines()[-8:]
            print("\033[91m[✗] Kodlayıcı (ffmpeg) hata verdi:\033[0m")
            for ln in tail:
                print("    " + ln)
            print("    İpucu: --encoder cpu ile tekrar deneyin.\n")
        err_file.close()

        file_size_mb = os.path.getsize(output_file) / (1024 * 1024) if os.path.exists(output_file) else 0.0
        print(f"\n\033[92m[✓] Tamamlandı!\033[0m Toplam: {frame_count} kare | Süre: {total_elapsed:.1f} sn | Ort. Hız: {frame_count / total_elapsed:.1f} FPS")
        print(f"\033[96m[>] Çıktı Dosyası:\033[0m {output_file} (\033[93m{file_size_mb:.2f} MB\033[0m)\n")
