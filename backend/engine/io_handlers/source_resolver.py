import os
import subprocess
from pathlib import Path

from backend.engine.core.constants import YTDLP_ATTEMPTS


class SourceInfo:
    def __init__(self, video_url, audio_url=None, aspect_ratio=16 / 9, duration=None,
                 http_headers=None, title="", is_local=False, fps=None, audio_http_headers=None,
                 is_live=False):
        self.video_url = video_url
        self.audio_url = audio_url
        self.aspect_ratio = aspect_ratio
        self.duration = duration
        self.http_headers = http_headers
        self.audio_http_headers = audio_http_headers
        self.title = title
        self.is_local = is_local
        self.fps = fps
        self.is_live = is_live


def _headers_to_ffmpeg(http_h):
    return "".join(f"{k}: {v}\r\n" for k, v in http_h.items()) if http_h else None


def _parse_rate(text):
    """'24000/1001' → 23.976 ; geçersizse None."""
    try:
        num, _, den = text.partition("/")
        val = float(num) / float(den) if den else float(num)
        return val if 0 < val < 1000 else None
    except (ValueError, ZeroDivisionError):
        return None


class SourceResolver:
    def __init__(self, target, target_quality=None, interactive=False, cookies_from_browser=None):
        self.target = target
        self.cookies_from_browser = cookies_from_browser
        self.target_quality = target_quality
        self.interactive = interactive

    def resolve(self):
        # 1. Yerel dosya
        if os.path.exists(self.target):
            return self._resolve_local_file(self.target)

        # 2. URL / YouTube
        if self.target.startswith(("http://", "https://")):
            return self._resolve_stream(self.target)

        raise FileNotFoundError(f"Geçersiz kaynak veya dosya bulunamadı: {self.target}")

    def _resolve_local_file(self, file_path):
        cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height,duration,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1",
            file_path,
        ]
        duration, aspect, fps = 0.0, 16 / 9, None
        try:
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            w, h, rotation = 1920, 1080, 0
            for line in res.stdout.splitlines():
                k, _, v = line.partition("=")
                v = v.strip()
                if k == "width":
                    w = int(v)
                elif k == "height":
                    h = int(v)
                elif k == "avg_frame_rate" and fps is None:
                    fps = _parse_rate(v)
                elif k in ("rotate", "rotation"):
                    try:
                        rotation = int(float(v))
                    except ValueError:
                        pass
                elif k == "duration" and duration == 0.0:
                    try:
                        duration = float(v)
                    except ValueError:
                        pass
            # Telefon videoları: 90/270° döndürülmüşse en-boy oranı tersine çevrilir
            if abs(rotation) % 180 == 90:
                w, h = h, w
            if h > 0:
                aspect = w / h
        except Exception:
            pass

        return SourceInfo(
            video_url=file_path,
            audio_url=file_path,
            aspect_ratio=aspect,
            duration=duration,
            title=Path(file_path).stem,
            is_local=True,
            fps=fps,
        )

    @staticmethod
    def _has_usable_formats(info):
        if not info:
            return False
        if info.get("url"):
            return True
        return any(f.get("url") and f.get("vcodec") != "none" for f in info.get("formats", []))

    def _extract_info(self, yt_dlp, url):
        """YouTube sık değiştiği için farklı istemci ayarlarını sırayla dene."""
        last_err = None
        for extra in YTDLP_ATTEMPTS:
            opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "noplaylist": True,          # liste linkinde tüm listeyi çözmeye çalışma
                **extra,
            }
            if self.cookies_from_browser:
                opts["cookiesfrombrowser"] = (self.cookies_from_browser,)
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
            except Exception as e:           # yt_dlp hata türleri sürüme göre değişir
                last_err = e
                continue
            if self._has_usable_formats(info):
                return info
            last_err = RuntimeError("Çözülen akışta kullanılabilir video formatı yok")
        raise RuntimeError(
            f"Akış çözülemedi: {last_err}\n"
            "  İpucu: yt-dlp'yi güncelleyin → python main.py --update-ytdlp\n"
            "  Giriş/yaş kısıtı için        → --cookies-from-browser firefox (veya chrome, brave...)"
        )

    def _resolve_stream(self, url):
        try:
            import importlib; yt_dlp = importlib.import_module("yt_dlp")
        except ImportError:
            raise RuntimeError("URL çözmek için 'yt-dlp' kütüphanesi gereklidir.")

        info = self._extract_info(yt_dlp, url)

        formats = info.get("formats", [])
        if not formats:
            return SourceInfo(video_url=url, audio_url=url, title=info.get("title", "Stream"),
                              duration=info.get("duration"), is_local=False)

        # 1. Video akışı: sesten bağımsız en iyi video (vcodec bilinmiyorsa da aday)
        video_candidates = [f for f in formats if f.get("vcodec") not in (None, "none") and f.get("url")]
        video_candidates = video_candidates or [f for f in formats if f.get("vcodec") != "none" and f.get("url")]

        def codec_rank(f):
            # Aynı çözünürlükte yazılım dekodu en ucuz olan öncelikli: H.264 > VP9 > AV1.
            # (AV1/VP9'u yazılımda çözmek gerçek zamanlıdan yavaş kalıp görüntüyü sesten geri bırakır.)
            vc = (f.get("vcodec") or "").lower()
            return 2 if vc.startswith(("avc", "h264")) else 1 if vc.startswith(("vp9", "vp09")) else 0

        def vkey(f):
            return (f.get("height") or 0, codec_rank(f), f.get("tbr") or 0)

        selected_video = None
        if self.target_quality:
            matched = [f for f in video_candidates if f.get("height") and f["height"] <= self.target_quality]
            if matched:
                selected_video = max(matched, key=vkey)
        if not selected_video and video_candidates:
            selected_video = max(video_candidates, key=vkey)

        # 2. Ses akışı: ÖNCE yalnızca-ses formatları (video+ses karışık akışı indirip
        #    sadece sesini kullanmak bant genişliği israfı), yoksa karışık olanlar.
        def akey(f):
            return (f.get("abr") or 0, f.get("tbr") or 0)

        audio_only = [f for f in formats if f.get("acodec") not in (None, "none")
                      and f.get("vcodec") in (None, "none") and f.get("url")]
        audio_any = [f for f in formats if f.get("acodec") not in (None, "none") and f.get("url")]
        pool = audio_only or audio_any
        selected_audio = max(pool, key=akey) if pool else None

        video_url = selected_video["url"] if selected_video else url
        audio_url = selected_audio["url"] if selected_audio else None

        w = selected_video.get("width") if selected_video else 1920
        h = selected_video.get("height") if selected_video else 1080
        aspect = (w / h) if (w and h and h > 0) else (16 / 9)
        duration = info.get("duration") or 0.0
        fps = selected_video.get("fps") if selected_video else None

        # Her akışın KENDİ başlıkları (eskiden ses de videonun başlıklarını kullanıyordu)
        video_h = _headers_to_ffmpeg((selected_video or {}).get("http_headers") or info.get("http_headers"))
        audio_h = _headers_to_ffmpeg((selected_audio or {}).get("http_headers") or info.get("http_headers"))

        v_res = f"{selected_video.get('height')}p" if selected_video and selected_video.get("height") else "Bilinmiyor"
        v_fps = f"{selected_video.get('fps')}fps" if selected_video and selected_video.get("fps") else ""
        if selected_audio and selected_audio.get("abr"):
            a_bitrate = f"{int(selected_audio['abr'])}kbps"
        else:
            a_bitrate = f"{selected_audio.get('acodec')}" if selected_audio else "Ses Yok"

        print(f"\033[96m[Akış Çözüldü]\033[0m Video: \033[92m{v_res} {v_fps}\033[0m | Ses: \033[93m{a_bitrate}\033[0m")

        return SourceInfo(
            video_url=video_url,
            audio_url=audio_url,
            aspect_ratio=aspect,
            duration=duration,
            http_headers=video_h,
            audio_http_headers=audio_h,
            title=info.get("title", "Stream"),
            is_local=False,
            fps=fps,
            is_live=bool(info.get("is_live")),
        )
