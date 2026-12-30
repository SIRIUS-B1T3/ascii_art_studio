"""Uygulama içi önizleme servisi — her şey RAM'de, diske yazılmaz.

* frame : ayarlara göre TEK kare (bellek içi; ayar değiştikçe canlı güncellenir).
* clip  : N sn'lik kısa önizleme: kareler render edilir, JPEG baytları bellekte tutulur.
Kareler framework VFS'ine `add_virtual` ile eklenir → `res://preview/…` (diskte dosya YOK). Yeni kare/klip gelince
eskileri bellekten atılır. <video> kullanılmaz: kare dizisi arayüzde canvas'a çizilir (codec / özel şema bağımsız).
"""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image

try:
    from backend import studio
    from backend.studio import eng
except ImportError:
    try:
        from . import studio
        from .studio import eng
    except ImportError:
        import studio
        from studio import eng

try:
    from backend.engine.core.constants import SCALE_FLAGS
    from backend.engine.core.converter import FrameConverter
    from backend.engine.core.tone import ToneMapper
    from backend.engine.io_handlers.source_resolver import SourceResolver
    from backend.engine.renderers.file_renderer import FileRenderer
except ImportError:
    try:
        from .engine.core.constants import SCALE_FLAGS
        from .engine.core.converter import FrameConverter
        from .engine.core.tone import ToneMapper
        from .engine.io_handlers.source_resolver import SourceResolver
        from .engine.renderers.file_renderer import FileRenderer
    except ImportError:
        from core.constants import SCALE_FLAGS
        from core.converter import FrameConverter
        from core.tone import ToneMapper
        from io_handlers.source_resolver import SourceResolver
        from renderers.file_renderer import FileRenderer

_NOWIN = {"creationflags": subprocess.CREATE_NO_WINDOW} if studio.IS_WIN else {}
_LIBC = None


def _malloc_trim() -> None:
    """Linux glibc malloc arenalarındaki boş blokları işletim sistemine iade eder (RSS düşürür)."""
    if not sys.platform.startswith("linux"):
        return
    global _LIBC
    try:
        if _LIBC is None:
            _LIBC = ctypes.CDLL("libc.so.6")
        _LIBC.malloc_trim(0)
    except Exception:
        pass


def _expiry(url: str) -> float | None:
    """googlevideo vb. imzalı linklerdeki `expire=<unix>` değeri (yoksa None)."""
    try:
        q = parse_qs(urlparse(url or "").query)
        return float(q["expire"][0]) if "expire" in q else None
    except (ValueError, KeyError, IndexError):
        return None


class Stale(Exception):
    """Daha yeni bir istek geldi; bu kare artık gerekmiyor."""


class PreviewService:
    def __init__(self, vfs, emit: Callable[[str, object], None]):
        self.vfs = vfs
        self.emit = emit
        self._infos: dict[tuple, tuple[float, object]] = {}
        self._info_lock = threading.Lock()
        self._rc: tuple | None = None
        self._lock = threading.Lock()
        self._seq = 0                       # yalnızca KARE istekleri (eski istekleri ayıklamak için)
        self._cid = 0                       # klip oturum numaraları (kare sayacından ayrı!)
        self._n = 0
        self._clip: dict | None = None
        self._cache: OrderedDict[str, dict] = OrderedDict()      # içerik anahtarı → {kind, names, payload}
        self._clock = threading.RLock()

    # ── RAM deposu (VFS sanal dosyaları) ─────────────────────────────────────────────
    def url(self, name: str) -> str:
        return f"res://preview/{name}"

    def _name(self, prefix: str, ext: str) -> str:
        self._n += 1
        return f"{prefix}_{os.getpid()}_{self._n}.{ext}"

    def _put(self, name: str, data: bytes) -> None:
        self.vfs.add_virtual("res", f"preview/{name}", data, "image/jpeg")

    def _drop(self, names: list[str]) -> None:
        for n in names:
            self.vfs._virtual.pop(f"res/preview/{n}", None)
        names.clear()

    @staticmethod
    def _jpeg(arr, quality: int) -> bytes:
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, "JPEG", quality=quality)
        return buf.getvalue()

    LIMITS = {"still": 4, "clip": 1}                      # önbellekte tutulacak en fazla kare / klip sayısı

    def cleanup(self) -> None:
        self.stop_clip()
        with self._clock:
            for k in list(self._cache):
                self._cdel(k)
        _malloc_trim()

    def _evict_kind(self, kind: str, keep: int = 0) -> None:
        """Yeni klip üretilmeden önce eski klip karelerini önceden tahliye eder (tepe RAM sıçramasını önler)."""
        evicted = False
        with self._clock:
            same = [k for k, e in self._cache.items() if e["kind"] == kind]
            while len(same) > keep:
                self._cdel(same.pop(0))
                evicted = True
        if evicted:
            _malloc_trim()

    def _cget(self, key: str):
        with self._clock:
            e = self._cache.get(key)
            if not e:
                return None
            if not all(f"res/preview/{n}" in self.vfs._virtual for n in e["names"]):
                self._cdel(key)
                return None
            self._cache.move_to_end(key)
            return e

    def _cput(self, key: str, kind: str, names: list[str], payload: dict) -> None:
        with self._clock:
            if key in self._cache:
                self._cdel(key)
            self._cache[key] = {"kind": kind, "names": list(names), "payload": payload}
            same = [k for k, e in self._cache.items() if e["kind"] == kind]
            while len(same) > self.LIMITS[kind]:
                self._cdel(same.pop(0))

    def _cdel(self, key: str) -> None:
        with self._clock:
            e = self._cache.pop(key, None)
            if e:
                had_many = len(e["names"]) > 4
                self._drop(list(e["names"]))
                if had_many:
                    _malloc_trim()

    @staticmethod
    def _pq(v: dict) -> int:
        """Önizleme için yeterli en düşük akış kalitesi: küçük, hızlı çözülür; tüm sekmeler aynı akışı paylaşır."""
        cols = int(v.get("cols") or 120)
        return min(480 if cols <= 160 else 720 if cols <= 320 else 1080, int(v.get("quality") or 1080))

    @classmethod
    def _key(cls, kind: str, v: dict, src: str, t: float, width: int, extra=()) -> str:
        d = {"k": kind, "src": src, "t": round(float(t or 0), 1), "w": int(width), "pq": cls._pq(v), "ck": v.get("cookies_from_browser") or "",
             "cols": int(v.get("cols") or 120), "x": list(extra)}
        for f in ("mode", "bg", "font", "no_auto_contrast", "gamma", "contrast", "brightness", "color_boost", "invert", "dither"):
            d[f] = v.get(f)
        return hashlib.sha1(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()

    def _info(self, source: str, quality: int, cookies: str, fresh: bool = False):
        """Akış çözümleme (yt-dlp yavaş). Link `expire=` süresine göre önbelleklenir; fresh=True önbelleği atlar."""
        key = (source, quality, cookies)
        with self._info_lock:                       # aynı kaynak aynı anda iki kez çözümlenmesin
            hit = self._infos.get(key)
            if hit and not fresh and time.time() < hit[0]:
                return hit[1]
            info = SourceResolver(source.strip(), target_quality=quality or 1080, interactive=False,
                                  cookies_from_browser=cookies or None).resolve()
            now = time.time()
            exp = _expiry(getattr(info, "video_url", "") or "")
            ttl = 600.0 if not exp else max(60.0, min(exp - now - 300.0, 3600.0))   # bitişten 5 dk önce yenile
            self._infos = {k: v for k, v in self._infos.items() if now < v[0]}
            self._infos[key] = (now + ttl, info)
            return info

    def _first_source(self, src: str) -> str:
        """Klasör/glob/liste verilmişse önizleme ilk dosyayla yapılır."""
        if studio.is_multi(src):
            targets = eng.resolve_input_targets(src)
            if not targets:
                raise RuntimeError("Kaynakta dosya bulunamadı")
            return targets[0]
        return src

    def _prepare(self, command: str, params: dict, settings: dict, fresh: bool = False):
        v = studio.effective(command, params, settings)
        src = self._first_source((v.get("source") or "").strip())
        info = self._info(src, self._pq(v), v.get("cookies_from_browser") or "", fresh)
        return v, src, info

    @staticmethod
    def _tone(v: dict) -> ToneMapper:
        return ToneMapper(auto=bool(v.get("no_auto_contrast", True)), gamma=v.get("gamma") or 1.0, contrast=v.get("contrast") or 1.0,
                          brightness=v.get("brightness") or 0.0, color_boost=v.get("color_boost") if v.get("color_boost") is not None else 0.5,
                          invert=bool(v.get("invert")), dither=bool(v.get("dither")))

    @staticmethod
    def _renderer(info, v: dict, tone: ToneMapper) -> FileRenderer:
        bg = eng.parse_color(v["bg"]) if v.get("bg") else None
        font = v.get("font") or eng.detect_system_monospace_font()[0]
        return FileRenderer(info, mode=v.get("mode") or "ascii", font_size=16, font_path=font, tone=tone, bg=bg)

    @staticmethod
    def _grab(src_info, t: float, in_cols: int, in_rows: int):
        """Tek kare (motorun _grab_frame'inin sessiz, stdin'e dokunmayan sürümü)."""
        expected = in_cols * in_rows * 3

        def fetch(fast):
            cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
            if fast and t > 0:
                cmd += ["-ss", f"{t:.2f}"]
            if src_info.http_headers:
                cmd += ["-headers", src_info.http_headers]
            cmd += ["-i", src_info.video_url]
            if not fast and t > 0:
                cmd += ["-ss", f"{t:.2f}"]
            cmd += ["-an", "-vframes", "1", "-vf", f"scale={in_cols}:{in_rows}:flags={SCALE_FLAGS}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
            return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **_NOWIN).stdout

        raw = fetch(True)
        if not raw or len(raw) < expected:
            raw = fetch(False)
        if not raw or len(raw) < expected:
            return None
        return np.frombuffer(raw[:expected], dtype=np.uint8).reshape((in_rows, in_cols, 3))

    # ── bilgi ────────────────────────────────────────────────────────────────────────
    def probe(self, command: str, params: dict, settings: dict) -> dict:
        v, src, info = self._prepare(command, params, settings)
        return {"duration": float(info.duration or 0), "aspect": float(info.aspect_ratio or 16 / 9),
                "title": info.title or Path(src).name, "live": bool(info.is_live), "fps": float(info.fps or 0), "source": src}

    # ── tek kare ─────────────────────────────────────────────────────────────────────
    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def frame(self, command: str, params: dict, settings: dict, t: float, seq: int | None = None, width: int = 1100,
              force: bool = False) -> dict:
        seq = seq if seq is not None else self.next_seq()
        self._seq = max(self._seq, seq)
        if seq < self._seq:
            raise Stale()
        v = studio.effective(command, params, settings)
        src = self._first_source((v.get("source") or "").strip())
        key = self._key("still", v, src, t, width)
        if not force:                                          # aynı ayar + aynı zaman: yeniden render etme, RAM'den ver
            hit = self._cget(key)
            if hit:
                return {**hit["payload"], "ms": 0, "seq": seq, "cached": True}
        pq, ck = self._pq(v), v.get("cookies_from_browser") or ""
        info = self._info(src, pq, ck)
        if info.duration:
            t = max(0.0, min(float(t), max(0.0, float(info.duration) - 0.2)))
        t0 = time.time()
        with self._lock:
            if seq < self._seq:
                raise Stale()
            tone = self._tone(v)
            bg = v.get("bg") or ""
            font = v.get("font") or ""
            mode = v.get("mode") or "ascii"
            # Atlas tüm karakter + braille gliflerini içerdiği için mod değişiminde FileRenderer yeniden kurulmaz
            rkey = (src, font, bg, tone.invert)
            if not self._rc or self._rc[0] != rkey:
                self._rc = (rkey, self._renderer(info, v, tone))
            r = self._rc[1]
            r.mode = mode
            r.tone = tone
            cols = int(v.get("cols") or 120)
            aspect = float(info.aspect_ratio or 16 / 9)
            fit_key = (cols, width, round(aspect, 4))
            if getattr(r, "_pv_fit_key", None) != fit_key:
                r._fit_font_to_resolution(cols, width, max(2, int(width / aspect)))
                r._pv_fit_key = fit_key
            in_cols, in_rows, _, _ = r._calculate_dimensions(cols)
            frame = self._grab(info, t, in_cols, in_rows)
            if frame is None:                                  # akış linki süresi dolmuş / geçersiz olabilir → yeniden çözümle, bir kez daha dene
                info = self._info(src, pq, ck, fresh=True)
                frame = self._grab(info, t, in_cols, in_rows)
            if frame is None:
                raise RuntimeError("Bu zamandan kare alınamadı")
            if seq < self._seq:
                raise Stale()
            tone.reset()
            data = FrameConverter.to_ascii_data(frame, r.mode, tone)
            r._ensure_atlas()
            arr = r._render_full_frame(data)
            name = self._name("frame", "jpg")
            self._put(name, self._jpeg(arr, 88))
        h, w = arr.shape[:2]
        payload = {"url": self.url(name), "w": int(w), "h": int(h), "t": t, "cols": cols, "rows": int(h // r.char_h)}
        self._cput(key, "still", [name], payload)
        return {**payload, "ms": int((time.time() - t0) * 1000), "seq": seq, "cached": False}

    # ── 5 sn önizleme (klip) ─────────────────────────────────────────────────────────
    def _clip_key(self, v: dict, src: str, t: float, seconds: float, fps: int, width: int) -> str:
        return self._key("clip", v, src, t, width, (round(float(seconds), 1), int(fps)))

    def clip_lookup(self, command: str, params: dict, settings: dict, t: float, seconds: float, fps: int, width: int) -> dict | None:
        """Bu ayarlarla daha önce render edilmiş klip RAM'de varsa döndürür (render etmez)."""
        v = studio.effective(command, params, settings)
        src = self._first_source((v.get("source") or "").strip())
        hit = self._cget(self._clip_key(v, src, t, seconds, fps, width))
        return hit["payload"] if hit else None

    def clip_start(self, command: str, params: dict, settings: dict, t: float, seconds: float = 5.0,
                   fps: int = 15, width: int = 960, force: bool = False) -> dict:
        """Kareleri render eder (RAM). Aynı ayar daha önce render edildiyse anında RAM'den döner.
        İlerleme: preview:progress · bitiş: preview:clip-ready · hata: preview:clip-error."""
        self.stop_clip()
        fps = max(5, min(int(fps), 30))
        v = studio.effective(command, params, settings)
        src = self._first_source((v.get("source") or "").strip())
        key = self._clip_key(v, src, t, seconds, fps, width)
        if not force:
            hit = self._cget(key)
            if hit:
                return {"session": 0, "cached": True, "ready": hit["payload"], "fps": fps, "seconds": float(seconds)}
        else:
            self._cdel(key)
        # Yeni klip başlamadan önce mevcut klip önbelleğini temizle (aynı anda birden fazla klip RAM'de birikmesin)
        self._evict_kind("clip", keep=0)
        info = self._info(src, self._pq(v), v.get("cookies_from_browser") or "")
        if info.duration:
            t = max(0.0, min(float(t), max(0.0, float(info.duration) - 0.5)))
        self._cid += 1
        sid = self._cid
        st = {"id": sid, "stop": False, "proc": None}
        self._clip = st
        threading.Thread(target=self._clip_loop, args=(st, v, src, info, t, max(1.0, float(seconds)), fps, int(width), key),
                         daemon=True, name="fw-clip").start()
        return {"session": sid, "cached": False, "fps": fps, "seconds": float(seconds)}

    def stop_clip(self) -> None:
        """Çalışan klip render'ını iptal eder (önbellekteki hazır klipler korunur)."""
        st, self._clip = self._clip, None
        if not st:
            return
        st["stop"] = True
        p = st.get("proc")
        if p and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

    def _clip_loop(self, st: dict, v: dict, src: str, info, t: float, seconds: float, fps: int, width: int, key: str) -> None:
        sid, proc, names = st["id"], None, []
        total = max(1, int(round(seconds * fps)))
        try:
            tone = self._tone(v)
            r = self._renderer(info, v, tone)                    # klibe özel örnek: kare önizlemeyle çakışmaz
            cols = int(v.get("cols") or 120)
            aspect = float(info.aspect_ratio or 16 / 9)
            r._fit_font_to_resolution(cols, width, max(2, int(width / aspect)))
            in_cols, in_rows, _, _ = r._calculate_dimensions(cols)
            r._ensure_atlas()
            fb = in_cols * in_rows * 3
            frames, last_prog, w, h = [], 0.0, 0, 0
            for attempt in (0, 1):                               # 2. deneme: akış linki süresi dolmuşsa yeniden çözümlenmiş link
                tone.reset()
                cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
                if t > 0:
                    cmd += ["-ss", f"{t:.2f}"]
                if info.http_headers:
                    cmd += ["-headers", info.http_headers]
                cmd += ["-i", info.video_url, "-an", "-vf", f"fps={fps},scale={in_cols}:{in_rows}:flags={SCALE_FLAGS}",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-t", f"{seconds:.2f}", "-"]
                proc = st["proc"] = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, **_NOWIN)
                while not st["stop"]:
                    data = proc.stdout.read(fb)
                    if not data or len(data) < fb:
                        break
                    arr = r._render_full_frame(FrameConverter.to_ascii_data(np.frombuffer(data, np.uint8).reshape((in_rows, in_cols, 3)), r.mode, tone))
                    name = self._name(f"clip{sid}_{len(frames):04d}", "jpg")
                    self._put(name, self._jpeg(arr, 80))
                    names.append(name)
                    h, w = arr.shape[:2]
                    frames.append({"n": len(frames), "url": self.url(name)})
                    now = time.time()
                    if now - last_prog > 0.12:
                        last_prog = now
                        self.emit("preview:progress", {"session": sid, "percent": min(99.0, len(frames) * 100.0 / total)})
                if st["stop"] or frames:
                    break
                if attempt == 0:
                    info = self._info(src, self._pq(v), v.get("cookies_from_browser") or "", fresh=True)
            if st["stop"]:
                self._drop(names)
                return
            if not frames:
                raise RuntimeError("Bu zamandan kare alınamadı")
            payload = {"frames": frames, "fps": fps, "t0": t, "w": int(w), "h": int(h)}
            self._cput(key, "clip", names, payload)
            self.emit("preview:clip-ready", {"session": sid, **payload})
        except Exception as e:  # noqa: BLE001
            self._drop(names)
            if not st["stop"]:
                self.emit("preview:clip-error", {"session": sid, "message": str(e) or "Klip üretilemedi"})
        finally:
            if proc and proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
