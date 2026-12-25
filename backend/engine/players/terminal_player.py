import os
import re
import sys
import time
import queue
import shutil
import signal
import select
import tempfile
import threading
import subprocess
import numpy as np

try:
    import termios
    import tty
    _HAS_TTY = True
except ImportError:          # Windows: tuş kontrolleri devre dışı, oynatma çalışır
    _HAS_TTY = False

from backend.engine.core.converter import FrameConverter, rgb_to_xterm256
from backend.engine.core.constants import (
    DEFAULT_FPS, TERMINAL_RESERVED_LINES, DEFAULT_CELL_ASPECT, MIN_TERMINAL_ROWS,
    SCALE_FLAGS, MATRIX_FG, DELTA_TOL_BLOCK, DELTA_TOL_CHAR, DELTA_FULL_REDRAW_RATIO,
    PLAYER_MAX_FPS, PLAYER_QUEUE_DEPTH, PLAYER_LATE_FRAMES, PLAYER_MAX_CONSECUTIVE_DROPS,
    PLAYER_AUDIO_STALE, PLAYER_AUDIO_WAIT_TIMEOUT, PLAYER_SEEK_STEP, PLAYER_OFFSET_STEP_MS,
    PLAYER_STATUS_INTERVAL, PLAYER_RUN_MERGE_GAP, PLAYER_RESIZE_CHECK_INTERVAL,
    PLAYER_ENHANCE_FILTER, RECONNECT_ARGS, get_geometry,
)


def get_cell_aspect():
    """Terminal hücresinin gerçek en/boy oranı (piksel bilgisi varsa), yoksa varsayılan."""
    try:
        import fcntl
        import struct
        rows, cols, xpix, ypix = struct.unpack(
            "HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\0" * 8))
        if rows and cols and xpix and ypix:
            return (xpix / cols) / (ypix / rows)
    except Exception:
        pass
    return DEFAULT_CELL_ASPECT


def detect_color_depth(forced=None):
    """24 (truecolor) veya 8 (xterm-256). COLORTERM yoksa güvenli tarafta kal: 256 renk."""
    f = (forced or "auto").lower()
    if f in ("truecolor", "24", "24bit"):
        return 24
    if f in ("256", "8"):
        return 8
    if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return 24
    if "direct" in os.environ.get("TERM", "").lower():
        return 24
    return 8


def _put(q, item, abort):
    while True:
        try:
            q.put(item, timeout=0.2)
            return True
        except queue.Full:
            if abort.is_set():
                return False


# ═════════════════════════════════════════════════════════════════════════════
# SES: ffplay + GERÇEK ses saati
#   ffplay durum satırı ("  12.34 M-A: ...") o an ÇALAN sesin konumunu verir
#   (aygıt tamponu gecikmesi dahil; -ss kullanılsa da başlangıca göre sayar).
#   Bunu ana saat yapıyoruz; görüntü sese uyar.
# ═════════════════════════════════════════════════════════════════════════════
class _AudioPlayer:
    _STAT_RE = re.compile(rb"^\s*(-?\d+(?:\.\d+)?)\s+(?:M-A|A-V|M-V|A-M)\s*:")

    def __init__(self, source):
        self.source = source
        self.proc = None
        self._lock = threading.Lock()
        self._pos = None
        self._t = 0.0

    @property
    def available(self):
        return bool(self.source.audio_url) and shutil.which("ffplay") is not None

    def start(self, seek):
        self.stop()
        with self._lock:
            self._pos, self._t = None, 0.0
        if not self.available:
            return False

        cmd = ["ffplay", "-hide_banner", "-nodisp", "-vn", "-autoexit", "-loglevel", "info"]
        if not self.source.is_local:
            hdr = getattr(self.source, "audio_http_headers", None) or self.source.http_headers
            if hdr:
                cmd += ["-headers", hdr]
            cmd += RECONNECT_ARGS
        if seek > 0.0:
            cmd += ["-ss", f"{seek:.2f}"]
        cmd.append(self.source.audio_url)

        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE)
        except Exception:
            return False
        self.proc = proc
        threading.Thread(target=self._read_stats, args=(proc,), daemon=True).start()
        return True

    def _read_stats(self, proc):
        buf = b""
        try:
            fd = proc.stderr.fileno()
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf += chunk
                parts = re.split(rb"[\r\n]", buf)
                buf = parts.pop()                       # tamamlanmamış parça
                for part in parts:
                    m = self._STAT_RE.match(part)
                    if m and proc is self.proc:         # eski (seek öncesi) süreç yazamaz
                        with self._lock:
                            self._pos, self._t = float(m.group(1)), time.time()
        except Exception:
            pass

    def clock(self, now):
        """Çalan sesin konumu (sn, başlatıldığı noktaya göre). Yoksa/bayatsa None."""
        with self._lock:
            pos, t = self._pos, self._t
        if pos is None or now - t > PLAYER_AUDIO_STALE:
            return None
        return pos + (now - t)

    def set_clock(self, pos, now):
        with self._lock:
            self._pos, self._t = pos, now

    def suspend(self):
        self._signal("SIGSTOP")

    def resume(self):
        self._signal("SIGCONT")

    def _signal(self, name):
        if self.proc and hasattr(signal, name):
            try:
                os.kill(self.proc.pid, getattr(signal, name))
            except Exception:
                pass

    def stop(self):
        proc, self.proc = self.proc, None
        if proc:
            if hasattr(signal, "SIGCONT"):
                try:
                    os.kill(proc.pid, signal.SIGCONT)   # duraklatılmışsa önce uyandır
                except Exception:
                    pass
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


# ═════════════════════════════════════════════════════════════════════════════
# GÖRÜNTÜ: ffmpeg → ayrı iş parçacığı → sınırlı kuyruk
# ═════════════════════════════════════════════════════════════════════════════
class _VideoStream:
    def __init__(self, cmd, frame_bytes):
        self.frame_bytes = frame_bytes
        self.err = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=self.err, bufsize=frame_bytes * 2)
        self.q = queue.Queue(maxsize=PLAYER_QUEUE_DEPTH)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        idx = 0
        try:
            while not self.stop.is_set():
                data = self.proc.stdout.read(self.frame_bytes)
                if len(data) < self.frame_bytes:
                    break
                if not _put(self.q, (idx, data), self.stop):
                    return
                idx += 1
        except Exception:
            pass
        finally:
            _put(self.q, None, self.stop)

    def error_text(self):
        try:
            self.err.seek(0)
            return self.err.read().decode("utf-8", "replace").strip()
        except Exception:
            return ""

    def close(self):
        self.stop.set()
        try:
            self.proc.terminate()
            self.proc.wait(timeout=0.5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        try:
            self.err.close()
        except Exception:
            pass


# ═════════════════════════════════════════════════════════════════════════════
# ÇİZİM: yalnızca DEĞİŞEN hücreleri yaz (eski ascii_player'ın asıl kazancı)
# ═════════════════════════════════════════════════════════════════════════════
class _AnsiDelta:
    def __init__(self, mode, pad_x, pad_y, depth=24):
        self.mode, self.pad_x, self.pad_y, self.depth = mode, pad_x, pad_y, depth
        self.reset()

    def reset(self):
        self.prev_a = None
        self.prev_b = None
        self.clear_next = True

    @staticmethod
    def _runs(ch):
        """Değişen hücreleri satır içi koşulara böl; küçük boşlukları birleştir
        (her imleç hareketi ~8 bayt; birkaç hücrelik boşluğu yeniden yazmak daha ucuz)."""
        runs = []
        for y in np.flatnonzero(ch.any(axis=1)).tolist():
            xs = np.flatnonzero(ch[y])
            brk = np.flatnonzero(np.diff(xs) > PLAYER_RUN_MERGE_GAP + 1) + 1
            for seg in np.split(xs, brk):
                x0, x1 = int(seg[0]), int(seg[-1])
                ch[y, x0:x1 + 1] = True            # birleşen boşluklar da yazılır → önbellek tutarlı kalır
                runs.append((y, x0, x1))
        return runs

    def frame(self, data):
        block = data["type"] == "block"
        is_matrix = self.mode == "matrix"
        a, b = (data["top_colors"], data["bot_colors"]) if block else (data["char_codes"], data["colors"])

        full = self.prev_a is None or self.prev_a.shape != a.shape
        if not full:
            if block:
                ch = (np.abs(a.astype(np.int16) - self.prev_a.astype(np.int16)).max(axis=-1) > DELTA_TOL_BLOCK) | \
                     (np.abs(b.astype(np.int16) - self.prev_b.astype(np.int16)).max(axis=-1) > DELTA_TOL_BLOCK)
            else:
                ch = a != self.prev_a
                if not is_matrix:
                    ch |= np.abs(b.astype(np.int16) - self.prev_b.astype(np.int16)).max(axis=-1) > DELTA_TOL_CHAR
            full = ch.mean() > DELTA_FULL_REDRAW_RATIO
        if full:
            ch = np.ones(a.shape[:2], dtype=bool)

        prefix = ""
        if self.clear_next:
            prefix, self.clear_next = "\033[2J", False

        runs = self._runs(ch)
        if not runs:
            return prefix

        out = [prefix]
        last = None
        d8 = self.depth == 8
        mr, mg, mb = MATRIX_FG
        if d8:
            m8 = int(rgb_to_xterm256(np.array([MATRIX_FG], dtype=np.uint8))[0])
            matrix_fg = f"\033[38;5;{m8}m"
            if block:
                a8, b8 = rgb_to_xterm256(a), rgb_to_xterm256(b)
            elif not is_matrix:
                b8 = rgb_to_xterm256(b)
        else:
            matrix_fg = f"\033[38;2;{mr};{mg};{mb}m"
        for y, x0, x1 in runs:
            out.append(f"\033[{self.pad_y + y + 1};{self.pad_x + x0 + 1}H")
            if block:
                if d8:
                    for t, bt in zip(a8[y, x0:x1 + 1].tolist(), b8[y, x0:x1 + 1].tolist()):
                        key = (t, bt)
                        if key != last:
                            out.append(f"\033[38;5;{t};48;5;{bt}m")
                            last = key
                        out.append("▀")
                else:
                    for t, bt in zip(a[y, x0:x1 + 1].tolist(), b[y, x0:x1 + 1].tolist()):
                        key = (t[0], t[1], t[2], bt[0], bt[1], bt[2])
                        if key != last:
                            out.append(f"\033[38;2;{t[0]};{t[1]};{t[2]};48;2;{bt[0]};{bt[1]};{bt[2]}m")
                            last = key
                        out.append("▀")
            elif is_matrix:
                if last != "m":
                    out.append(matrix_fg)
                    last = "m"
                out.append("".join(map(chr, a[y, x0:x1 + 1].tolist())))
            elif d8:
                for cp, c in zip(a[y, x0:x1 + 1].tolist(), b8[y, x0:x1 + 1].tolist()):
                    if c != last:
                        out.append(f"\033[38;5;{c}m")
                        last = c
                    out.append(chr(cp))
            else:
                for cp, c in zip(a[y, x0:x1 + 1].tolist(), b[y, x0:x1 + 1].tolist()):
                    key = (c[0], c[1], c[2])
                    if key != last:
                        out.append(f"\033[38;2;{c[0]};{c[1]};{c[2]}m")
                        last = key
                    out.append(chr(cp))
        out.append("\033[0m")

        # Önbelleği YALNIZCA yazılan hücreler için güncelle (eşik altı sapma birikmesin)
        if full:
            self.prev_a, self.prev_b = a.copy(), b.copy()
        else:
            self.prev_a[ch] = a[ch]
            self.prev_b[ch] = b[ch]
        return "".join(out)


# ═════════════════════════════════════════════════════════════════════════════
# OYNATICI
# ═════════════════════════════════════════════════════════════════════════════
class TerminalPlayer:
    def __init__(self, source_info, mode="ascii", enhance=True, av_offset_ms=0, tone=None, color="auto"):
        self.source = source_info
        self.mode = mode
        self.enhance = enhance
        self.av_offset_ms = int(av_offset_ms)    # + = görüntüyü geciktir, − = öne al
        self.tone = tone
        self.color_depth = detect_color_depth(color)

        self.audio = _AudioPlayer(source_info)
        self.stream = None
        self.delta = None

        # canlı istatistikler (durum çubuğu / test için)
        self.dropped = 0
        self.last_sync_ms = 0

    # ───────────────────────── Yerleşim ─────────────────────────
    def _compute_layout(self):
        term_cols, term_lines = shutil.get_terminal_size((80, 24))
        max_rows = max(MIN_TERMINAL_ROWS, term_lines - TERMINAL_RESERVED_LINES)
        aspect = self.source.aspect_ratio if (self.source.aspect_ratio and self.source.aspect_ratio > 0) else (16 / 9)
        cell_aspect = get_cell_aspect()

        out_cols = term_cols
        out_rows = max(2, int(round(out_cols / aspect * cell_aspect)))
        if out_rows > max_rows:
            out_rows = max_rows
            out_cols = max(2, int(round(out_rows * aspect / cell_aspect)))
        out_cols = min(out_cols, term_cols)

        px_x, px_y = get_geometry(self.mode)          # renderer ile AYNI tablo
        return {
            "term": (term_cols, term_lines),
            "in_cols": out_cols * px_x, "in_rows": out_rows * px_y,
            "pad_x": (term_cols - out_cols) // 2,
            "pad_y": (max_rows - out_rows) // 2,
            "status_y": max_rows + 1,
        }

    def _video_cmd(self, seek, lay, fps):
        flags = "lanczos" if self.enhance else SCALE_FLAGS
        vf = f"fps={fps},scale={lay['in_cols']}:{lay['in_rows']}:flags={flags}"
        if self.enhance:
            vf += "," + PLAYER_ENHANCE_FILTER

        cmd = ["ffmpeg", "-loglevel", "error"]
        if seek > 0.0:
            cmd += ["-ss", f"{seek:.2f}"]
        if not self.source.is_local:
            if self.source.http_headers:
                cmd += ["-headers", self.source.http_headers]
            cmd += RECONNECT_ARGS
        cmd += ["-i", self.source.video_url, "-an", "-vf", vf,
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        return cmd

    # ───────────────────────── Tuş okuma ─────────────────────────
    @staticmethod
    def _poll_keys(fd):
        if fd is None:
            return []
        keys = []
        while select.select([fd], [], [], 0)[0]:
            data = os.read(fd, 64)
            if not data:
                break
            i = 0
            while i < len(data):
                if data[i:i + 3] == b"\x1b[C":
                    keys.append("RIGHT")
                    i += 3
                elif data[i:i + 3] == b"\x1b[D":
                    keys.append("LEFT")
                    i += 3
                else:
                    keys.append(chr(data[i]))
                    i += 1
        return keys

    # ───────────────────────── Ana döngü ─────────────────────────
    def play(self):
        src = self.source
        is_live = bool(getattr(src, "is_live", False))
        fps = float(getattr(src, "fps", None) or DEFAULT_FPS)
        fps = max(1.0, min(fps, PLAYER_MAX_FPS))
        frame_dur = 1.0 / fps
        late_thr = PLAYER_LATE_FRAMES * frame_dur

        fd = sys.stdin.fileno() if (_HAS_TTY and sys.stdin.isatty()) else None
        old_tty = termios.tcgetattr(fd) if fd is not None else None

        lay = self._compute_layout()
        S = {                         # oynatma durumu tek yerde
            "audio_base": 0.0,        # ses akışının başladığı mutlak sn
            "video_base": 0.0,        # görüntü akışının başladığı mutlak sn
            "wall_base": None,        # ses saati yoksa duvar saati tabanı
            "last_clock": None,
            "wait_start": time.time(),
            "pending": None,          # (pts_rel, data)
            "drops_in_row": 0,
            "first_shown": False,
            "last_pts": 0.0,
            "paused": False,
            "paused_clock": None,
            "audio_on": False,
        }

        def clock(now):
            """Ana saat (sn, ses başlangıcına göre): önce GERÇEK ses saati, yoksa duvar saati."""
            if S["audio_on"]:
                c = self.audio.clock(now)
                if c is not None:
                    S["last_clock"], S["wall_base"] = c, None
                    return c
            if S["wall_base"] is not None:
                return now - S["wall_base"]
            # ses daha önce çalıştı ama sustu (bitti/koptu) → duvar saatiyle sürdür
            if S["audio_on"] and S["last_clock"] is not None:
                S["wall_base"] = now - S["last_clock"]
                return now - S["wall_base"]
            return None

        def abs_time(now):
            c = clock(now)
            return S["audio_base"] + (c if c is not None else S["last_pts"])

        def begin(video_seek, restart_audio):
            if self.stream:
                self.stream.close()
            if restart_audio:
                S["audio_base"] = video_seek
                S["audio_on"] = self.audio.start(video_seek)
                S["wall_base"], S["last_clock"] = None, None
                S["wait_start"] = time.time()
            S["video_base"] = video_seek
            S["pending"], S["drops_in_row"], S["first_shown"] = None, 0, False
            frame_bytes = lay["in_cols"] * lay["in_rows"] * 3
            self.stream = _VideoStream(self._video_cmd(video_seek, lay, fps), frame_bytes)
            self.delta = _AnsiDelta(self.mode, lay["pad_x"], lay["pad_y"], self.color_depth)
            if self.tone is not None:
                self.tone.reset()

        def to_frame(data):
            return FrameConverter.to_ascii_data(
                np.frombuffer(data, dtype=np.uint8).reshape((lay["in_rows"], lay["in_cols"], 3)), self.mode, self.tone)

        err_msg = None
        last_status = 0.0
        last_resize_check = 0.0

        try:
            if fd is not None:
                tty.setcbreak(fd)
            sys.stdout.write("\033[?1049h\033[?25l\033[2J")
            sys.stdout.flush()

            begin(0.0, restart_audio=True)

            while True:
                now = time.time()

                # ── Tuşlar ──
                for key in self._poll_keys(fd):
                    if key in ("q", "Q", "\x03"):
                        return "quit"
                    if key == "n":
                        return "next"
                    if key == "p":
                        return "prev"
                    if key == " ":
                        S["paused"] = not S["paused"]
                        if S["paused"]:
                            S["paused_clock"] = clock(now)
                            self.audio.suspend()
                        else:
                            pc = S["paused_clock"]
                            self.audio.resume()
                            if pc is not None:
                                if S["audio_on"]:
                                    self.audio.set_clock(pc, now)
                                if S["wall_base"] is not None:
                                    S["wall_base"] = now - pc
                    elif key in ("RIGHT", "LEFT") and not is_live and not S["paused"]:
                        step = PLAYER_SEEK_STEP if key == "RIGHT" else -PLAYER_SEEK_STEP
                        target = max(0.0, abs_time(now) + step)
                        if src.duration:
                            target = min(target, max(0.0, src.duration - 1.0))
                        begin(target, restart_audio=True)
                    elif key == "[":
                        self.av_offset_ms -= PLAYER_OFFSET_STEP_MS
                    elif key == "]":
                        self.av_offset_ms += PLAYER_OFFSET_STEP_MS

                if S["paused"]:
                    time.sleep(0.05)
                    continue

                # ── Terminal yeniden boyutlandı → yalnızca görüntü akışı yeniden başlar, ses kesilmez ──
                if now - last_resize_check > PLAYER_RESIZE_CHECK_INTERVAL:
                    last_resize_check = now
                    if shutil.get_terminal_size((80, 24)) != lay["term"]:
                        t_abs = abs_time(now)
                        lay.update(self._compute_layout())
                        begin(t_abs, restart_audio=False)

                # ── Sıradaki kare ──
                if S["pending"] is None:
                    try:
                        item = self.stream.q.get(timeout=0.02)
                    except queue.Empty:
                        continue
                    if item is None:                     # akış bitti
                        err_msg = self.stream.error_text()
                        return "end"
                    idx, data = item
                    pts = (S["video_base"] - S["audio_base"]) + idx * frame_dur
                    S["pending"] = (pts, data)

                pts, data = S["pending"]
                S["last_pts"] = pts
                now = time.time()
                c = clock(now)

                # Saat henüz yok: (a) ses başlamasını bekle, (b) ses yoksa duvar saatini başlat
                if c is None:
                    if not S["audio_on"] or now - S["wait_start"] > PLAYER_AUDIO_WAIT_TIMEOUT:
                        S["wall_base"] = now - pts
                        continue
                    if not S["first_shown"]:             # beklerken ilk kareyi göster
                        sys.stdout.write(self.delta.frame(to_frame(data)))
                        sys.stdout.flush()
                        S["first_shown"] = True
                    time.sleep(0.01)
                    continue

                lag = c - (pts + self.av_offset_ms / 1000.0)      # + = görüntü geride

                if lag > late_thr and S["drops_in_row"] < PLAYER_MAX_CONSECUTIVE_DROPS:
                    S["pending"] = None                  # geç kaldı: dönüştürmeden at
                    S["drops_in_row"] += 1
                    self.dropped += 1
                    continue
                if lag < -0.002:                         # henüz zamanı gelmedi
                    time.sleep(min(-lag, 0.05))
                    continue

                S["pending"] = None
                S["drops_in_row"] = 0
                S["first_shown"] = True
                payload = self.delta.frame(to_frame(data))
                self.last_sync_ms = int(lag * 1000)

                status = ""
                t_now = time.time()
                if t_now - last_status >= PLAYER_STATUS_INTERVAL:
                    last_status = t_now
                    cur = int(S["audio_base"] + c)
                    bar = (f" [{self.mode.upper()}] | {cur // 60:02d}:{cur % 60:02d} | "
                           f"SYNC: {self.last_sync_ms:+04d}ms | OFS: {self.av_offset_ms:+d}ms | "
                           f"ATLANAN: {self.dropped} | [←/→] 5sn | [Space] Duraklat | [N]/[P] Liste | "
                           f"[ [ ] ]: Görüntü ± | [Q] Çıkış ")
                    cols = lay["term"][0]
                    status = f"\033[{lay['status_y']};1H\033[0m\033[K" + bar[:cols].center(cols)

                if payload or status:
                    sys.stdout.write(payload + status)
                    sys.stdout.flush()

        except KeyboardInterrupt:
            return "quit"
        finally:
            if self.stream:
                self.stream.close()
            self.audio.stop()
            if old_tty is not None:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_tty)
            sys.stdout.write("\033[0m\033[?25h\033[?1049l")
            sys.stdout.flush()
            if err_msg:
                print(f"\nFFmpeg Hatası:\n{err_msg}")
