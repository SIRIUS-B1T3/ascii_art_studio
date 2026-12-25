import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from backend.engine.core.constants import DEFAULT_QUALITY, MAX_H264_DIM

# RGB → YUV dönüşümünü AÇIKÇA bt709/tv aralığında yap (metadata etiketiyle uyumlu olsun).
_COLOR_CONV = "scale=out_color_matrix=bt709:out_range=tv"
_COLOR_FLAGS = [
    "-colorspace", "bt709", "-color_primaries", "bt709",
    "-color_trc", "bt709", "-color_range", "tv",
]


class HardwareAccelerator:
    # Donanım kodlayıcı profilleri
    #   codec / extra_args : yalnızca algılama testi için
    #   hevc               : "compact" profilinde tercih edilen codec
    #   init_args          : -i'den ÖNCE gereken global argümanlar
    #   hw_upload          : filtre zincirinin sonuna eklenecek aktarım filtresi
    ENCODER_PROFILES = {
        "nvenc": {
            "name": "NVIDIA NVENC (Donanım Hızlandırma)",
            "codec": "h264_nvenc", "hevc": "hevc_nvenc",
            "extra_args": ["-preset", "p2"],
            "init_args": [], "pix_fmt": "yuv420p", "hw_upload": None,
            "priority": 10,
        },
        "videotoolbox": {
            "name": "Apple Silicon VideoToolbox (Metal/GPU)",
            "codec": "h264_videotoolbox", "hevc": "hevc_videotoolbox",
            "extra_args": ["-realtime", "true"],
            "init_args": [], "pix_fmt": "yuv420p", "hw_upload": None,
            "priority": 9,
        },
        "qsv": {
            "name": "Intel Quick Sync Video (QSV)",
            "codec": "h264_qsv", "hevc": "hevc_qsv",
            "extra_args": ["-preset", "veryfast"],
            "init_args": [], "pix_fmt": "nv12", "hw_upload": None,
            "priority": 8,
        },
        "amf": {
            "name": "AMD Advanced Media Framework (AMF)",
            "codec": "h264_amf", "hevc": "hevc_amf",
            "extra_args": ["-quality", "speed"],
            "init_args": [], "pix_fmt": "yuv420p", "hw_upload": None,
            "priority": 7,
        },
        "vaapi": {
            "name": "Linux Standart GPU Hızlandırma (VAAPI)",
            "codec": "h264_vaapi", "hevc": "hevc_vaapi",
            "extra_args": [],
            "init_args": ["-vaapi_device", "/dev/dri/renderD128"],
            "pix_fmt": None,                       # hwupload kendi formatını üretir
            "hw_upload": "format=nv12,hwupload",
            "priority": 6,
        },
        "cpu": {
            "name": "Standart Çok Çekirdekli CPU (libx264)",
            "codec": "libx264", "hevc": "libx265",
            "extra_args": ["-preset", "ultrafast"],
            "init_args": [], "pix_fmt": "yuv420p", "hw_upload": None,
            "priority": 1,
        },
    }

    _encoder_names_cache = None
    _detect_cache = None

    # ───────────────────────────── Algılama ─────────────────────────────
    @classmethod
    def _installed_encoders(cls):
        """ffmpeg'in derlenmiş kodlayıcı adları (tek sorgu, önbellekli)."""
        if cls._encoder_names_cache is None:
            names = set()
            try:
                out = subprocess.run(
                    ["ffmpeg", "-hide_banner", "-encoders"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=10,
                ).stdout
                for line in out.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[0].startswith("V"):
                        names.add(parts[1])
            except Exception:
                pass
            cls._encoder_names_cache = names
        return cls._encoder_names_cache

    @classmethod
    def test_encoder(cls, codec_name, extra_args, init_args=(), vf=None):
        if not shutil.which("ffmpeg"):
            return False
        if codec_name not in cls._installed_encoders():
            return False  # derlenmemiş kodlayıcıyı test etmeye gerek yok

        # NVENC minimum çözünürlük limitine takılmamak için 256x256
        cmd = ["ffmpeg", "-y", "-loglevel", "error", *init_args,
               "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.04"]
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-c:v", codec_name, *extra_args, "-f", "null", "-"]
        try:
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8.0)
            return res.returncode == 0
        except Exception:
            return False

    @classmethod
    def detect_available_encoders(cls):
        if cls._detect_cache is not None:
            return cls._detect_cache

        def probe(item):
            key, info = item
            vf = info["hw_upload"]
            return key, cls.test_encoder(info["codec"], info["extra_args"], info["init_args"], vf)

        with ThreadPoolExecutor(max_workers=len(cls.ENCODER_PROFILES)) as pool:
            results = list(pool.map(probe, cls.ENCODER_PROFILES.items()))

        cls._detect_cache = {k: cls.ENCODER_PROFILES[k] for k, ok in results if ok}
        return cls._detect_cache

    @classmethod
    def get_best_encoder(cls):
        detected = cls.detect_available_encoders()
        if not detected:
            return "cpu", cls.ENCODER_PROFILES["cpu"]
        best_key = max(detected.keys(), key=lambda k: detected[k]["priority"])
        return best_key, detected[best_key]

    # ─────────────────────── Tek merkezli argüman üretici ───────────────────────
    @classmethod
    def build_video_args(cls, enc_key, profile, quality, fps, width, height=None):
        """(init_args, video_filter, encoder_args) döndürür.

        profile: "crisp" (H.264, yüksek kalite) | "compact" (HEVC, küçük boyut)
        """
        info = cls.ENCODER_PROFILES.get(enc_key) or cls.ENCODER_PROFILES["cpu"]
        enc_key = enc_key if enc_key in cls.ENCODER_PROFILES else "cpu"
        crisp = profile == "crisp"

        q_default = DEFAULT_QUALITY[enc_key][0 if crisp else 1]
        q = str(quality) if quality else str(q_default)

        codec = info["codec"]
        # compact her zaman HEVC; donanım H.264 kodlayıcıları 4096 üstünü kabul etmez → HEVC'e geç
        too_big = enc_key != "cpu" and max(width, height or 0) > MAX_H264_DIM
        if (not crisp or too_big) and info["hevc"] in cls._installed_encoders():
            codec = info["hevc"]
        is_hevc = codec == info["hevc"]
        gop = str(int(fps) if crisp else int(fps) * 2)

        if enc_key == "nvenc":
            args = ["-c:v", codec, "-preset", "p5" if crisp else "p4", "-tune", "hq",
                    "-rc", "vbr", "-cq", q, "-spatial-aq", "1", "-g", gop, "-forced-idr", "1"]
            if crisp:
                args += ["-b:v", "0", "-aq-strength", "15"]
            else:
                hi = width >= 1900
                target, peak = ("1800k", "2500k") if hi else ("1000k", "1500k")
                args += ["-b:v", target, "-maxrate", peak, "-bufsize", f"{int(peak[:-1]) * 2}k"]
        elif enc_key == "qsv":
            args = ["-c:v", codec, "-global_quality", q, "-preset", "veryfast", "-g", gop]
        elif enc_key == "amf":
            args = ["-c:v", codec, "-quality", "quality" if crisp else "balanced",
                    "-rc", "cqp", "-qp_i", q, "-qp_p", q, "-g", gop]
        elif enc_key == "vaapi":
            args = ["-c:v", codec, "-qp", q, "-g", gop]
        elif enc_key == "videotoolbox":
            args = ["-c:v", codec, "-q:v", q, "-g", gop]
        else:  # cpu
            args = ["-c:v", codec, "-crf", q, "-preset", "veryfast", "-g", gop]
            if is_hevc:
                args += ["-x265-params", "log-level=error"]

        if is_hevc:
            args += ["-tag:v", "hvc1"]           # Apple/tarayıcı uyumluluğu

        # Filtre zinciri: açık renk matrisi + piksel formatı (+ gerekirse GPU'ya yükleme)
        vf = _COLOR_CONV
        if info["hw_upload"]:
            vf += "," + info["hw_upload"]
        else:
            vf += f",format={info['pix_fmt']}"
        args += _COLOR_FLAGS
        return list(info["init_args"]), vf, args
