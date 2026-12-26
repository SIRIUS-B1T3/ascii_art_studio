"""GitHub Releases tabanlı otomatik güncelleme servisi (SIRIUS-B1T3/ascii_art_studio).

Özellikler:
- En son GitHub Release bilgisini çeker ve mevcut sürümle semver karşılaştırması yapar.
- Platform + mimariye uygun arşivi (linux-x64.tar.gz, windows-x64.zip, macos-arm64.tar.gz…) seçer.
- İptal edilebilir akışlı indirme + canlı ilerleme olayları (`update:progress`, `update:ready`,
  `update:cancelled`, `update:error`).
- Paketli (frozen) sürümde güvenli çıkarma + süreç kapandıktan sonra kendi kendini güncelleyip
  yeniden başlatma. Geliştirme (dev) modunda kaynak kodun üzerine yazmaz; indirilen klasörü açar.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

try:
    from backend import studio
except ImportError:
    try:
        from . import studio
    except ImportError:
        import studio

REPO = "SIRIUS-B1T3/ascii_art_studio"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
CHUNK_SIZE = 64 * 1024


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.3' veya '1.2.3-rc1' -> (1, 2, 3)."""
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums[:4]) if nums else (0,)


def is_newer(remote: str, local: str) -> bool:
    r, l = parse_version(remote), parse_version(local)
    n = max(len(r), len(l))
    r = r + (0,) * (n - len(r))
    l = l + (0,) * (n - len(l))
    return r > l


def _platform_tokens() -> tuple[str, list[str]]:
    sys_name = platform.system().lower()
    os_tok = "windows" if sys_name == "windows" else "macos" if sys_name == "darwin" else "linux"
    mach = platform.machine().lower()
    if mach in ("arm64", "aarch64"):
        arch_toks = ["arm64", "aarch64"]
    elif mach in ("x86_64", "amd64", "x64"):
        arch_toks = ["x64", "x86_64", "amd64"]
    else:
        arch_toks = [mach]
    return os_tok, arch_toks


def select_asset(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    os_tok, arch_toks = _platform_tokens()
    exts = (".zip",) if os_tok == "windows" else (".tar.gz", ".tgz", ".zip")

    def ok_ext(name: str) -> bool:
        low = name.lower()
        return any(low.endswith(e) for e in exts)

    os_matches = [a for a in assets if os_tok in a.get("name", "").lower() and ok_ext(a.get("name", ""))]
    for a in os_matches:
        low = a["name"].lower()
        if any(at in low for at in arch_toks):
            return {"name": a["name"], "url": a["browser_download_url"], "size": int(a.get("size") or 0)}
    if os_matches:
        a = os_matches[0]
        return {"name": a["name"], "url": a["browser_download_url"], "size": int(a.get("size") or 0)}
    return None


def _real_executable() -> Path:
    env = os.environ.get("FW_EXE_PATH")
    if env and os.path.isfile(env):
        return Path(env).resolve()
    if sys.platform.startswith("linux"):
        try:
            return Path(os.path.realpath("/proc/self/exe"))
        except OSError:
            pass
    if sys.argv and sys.argv[0]:
        p = Path(sys.argv[0]).resolve()
        if p.is_file():
            return p
    return Path(sys.executable).resolve()


def _safe_extract(archive: Path, dest: Path) -> Path:
    """Arşivi güvenli biçimde çıkarır (path traversal korumalı) ve içindeki uygulama klasörünü döner."""
    dest.mkdir(parents=True, exist_ok=True)
    dest_real = dest.resolve()

    if archive.name.lower().endswith(".zip"):
        with zipfile.ZipFile(archive, "r") as zf:
            for member in zf.infolist():
                target = (dest_real / member.filename).resolve()
                if not str(target).startswith(str(dest_real)):
                    raise RuntimeError(f"Güvenli olmayan arşiv yolu: {member.filename}")
            zf.extractall(dest_real)
    else:
        with tarfile.open(archive, "r:*") as tf:
            for member in tf.getmembers():
                target = (dest_real / member.name).resolve()
                if not str(target).startswith(str(dest_real)):
                    raise RuntimeError(f"Güvenli olmayan arşiv yolu: {member.name}")
            try:
                tf.extractall(dest_real, filter="data")
            except TypeError:
                tf.extractall(dest_real)

    # Arşiv tek bir kök klasör (ör. ASCIIStudio/) içeriyorsa onu döndür
    entries = [p for p in dest_real.iterdir() if not p.name.startswith(".")]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest_real


class UpdateService:
    def __init__(self, current_version: str, data_dir: Path, emit: Callable[[str, Any], None]):
        self.current_version = current_version or "0.0.0"
        self.data_dir = Path(data_dir)
        self.emit = emit
        self._lock = threading.Lock()
        self._cancel_ev = threading.Event()
        self._active_resp: Any = None
        self._busy = False
        self._ready: dict[str, Any] | None = None

    @property
    def busy(self) -> bool:
        return self._busy

    def check(self) -> dict[str, Any]:
        req = urllib.request.Request(
            LATEST_API,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"ASCIIStudio/{self.current_version}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {
                    "current": self.current_version,
                    "latest": self.current_version,
                    "tag": f"v{self.current_version}",
                    "has_update": False,
                    "title": "",
                    "notes": "",
                    "html_url": f"https://github.com/{REPO}/releases",
                    "published_at": "",
                    "asset": None,
                    "frozen": studio.is_frozen(),
                }
            raise RuntimeError(f"GitHub API hatası (HTTP {e.code})") from e
        except Exception as e:
            raise RuntimeError(f"Güncelleme denetlenemedi: {e}") from e

        tag = str(data.get("tag_name") or "").strip()
        latest = tag.lstrip("vV") or self.current_version
        asset = select_asset(data.get("assets") or [])
        return {
            "current": self.current_version,
            "latest": latest,
            "tag": tag or f"v{latest}",
            "has_update": is_newer(latest, self.current_version),
            "title": str(data.get("name") or tag),
            "notes": str(data.get("body") or ""),
            "html_url": str(data.get("html_url") or f"https://github.com/{REPO}/releases"),
            "published_at": str(data.get("published_at") or ""),
            "asset": asset,
            "frozen": studio.is_frozen(),
        }

    def start_download(self, url: str, name: str, tag: str, size: int = 0) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                raise RuntimeError("Zaten devam eden bir güncelleme indirmesi var")
            self._busy = True
            self._ready = None
            self._cancel_ev.clear()

        threading.Thread(
            target=self._download_worker,
            args=(url, name, tag, int(size or 0)),
            daemon=True,
            name="fw-updater",
        ).start()
        return {"started": True, "tag": tag}

    def cancel(self) -> bool:
        self._cancel_ev.set()
        resp = self._active_resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        return True

    def _updates_dir(self) -> Path:
        d = self.data_dir / "updates"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _download_worker(self, url: str, name: str, tag: str, expected_size: int) -> None:
        safe_tag = re.sub(r"[^A-Za-z0-9._-]", "_", tag or "latest")
        base = self._updates_dir()
        archive_path = base / f"{safe_tag}_{os.path.basename(name)}"
        extract_root = base / f"staging_{safe_tag}"
        try:
            if extract_root.exists():
                shutil.rmtree(extract_root, ignore_errors=True)
            if archive_path.exists():
                archive_path.unlink(missing_ok=True)

            req = urllib.request.Request(
                url,
                headers={"User-Agent": f"ASCIIStudio/{self.current_version}"},
            )
            downloaded = 0
            last_emit = 0.0
            self.emit("update:progress", {"tag": tag, "phase": "download", "percent": 0.0, "downloaded": 0, "total": expected_size})

            with urllib.request.urlopen(req, timeout=30) as resp:
                self._active_resp = resp
                total = int(resp.headers.get("Content-Length") or expected_size or 0)
                with open(archive_path, "wb") as out:
                    while True:
                        if self._cancel_ev.is_set():
                            raise InterruptedError("cancelled")
                        chunk = resp.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        out.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.12 or (total and downloaded >= total):
                            last_emit = now
                            pct = min(99.0, downloaded * 100.0 / total) if total > 0 else 0.0
                            self.emit("update:progress", {
                                "tag": tag, "phase": "download", "percent": round(pct, 1),
                                "downloaded": downloaded, "total": total,
                            })
            self._active_resp = None

            if self._cancel_ev.is_set():
                raise InterruptedError("cancelled")

            self.emit("update:progress", {"tag": tag, "phase": "extract", "percent": 100.0, "downloaded": downloaded, "total": downloaded})
            payload_dir = _safe_extract(archive_path, extract_root)
            try:
                archive_path.unlink(missing_ok=True)
            except OSError:
                pass

            if self._cancel_ev.is_set():
                raise InterruptedError("cancelled")

            info = {
                "tag": tag,
                "payload_dir": str(payload_dir),
                "extract_root": str(extract_root),
                "frozen": studio.is_frozen(),
            }
            with self._lock:
                self._ready = info
            self.emit("update:ready", info)

        except InterruptedError:
            self._cleanup_paths(archive_path, extract_root)
            self.emit("update:cancelled", {"tag": tag})
        except Exception as e:
            self._cleanup_paths(archive_path, extract_root)
            if self._cancel_ev.is_set():
                self.emit("update:cancelled", {"tag": tag})
            else:
                self.emit("update:error", {"tag": tag, "message": str(e) or "İndirme başarısız"})
        finally:
            self._active_resp = None
            with self._lock:
                self._busy = False

    @staticmethod
    def _cleanup_paths(*paths: Path) -> None:
        for p in paths:
            try:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                elif p.exists():
                    p.unlink(missing_ok=True)
            except OSError:
                pass

    def apply(self, quit_cb: Callable[[], None]) -> dict[str, Any]:
        """İndirilen güncellemeyi uygular. Paketli sürümde uygulamayı kapatıp yeni sürümü başlatır."""
        with self._lock:
            ready = self._ready
        if not ready:
            raise RuntimeError("Uygulanacak hazır güncelleme bulunamadı")

        payload_dir = Path(ready["payload_dir"])
        extract_root = Path(ready["extract_root"])
        if not payload_dir.is_dir():
            raise RuntimeError("Hazırlanan güncelleme klasörü bulunamadı")

        if not studio.is_frozen():
            studio.reveal(str(payload_dir))
            return {
                "restarting": False,
                "mode": "dev",
                "path": str(payload_dir),
                "message": "Geliştirme modunda mevcut kaynak kodun üzerine yazılmaz; indirilen klasör açıldı.",
            }

        exe = _real_executable()
        install_dir = exe.parent
        pid = os.getpid()

        if studio.IS_WIN:
            script = Path(tempfile.gettempdir()) / f"asciistudio_update_{pid}.bat"
            bat = (
                "@echo off\r\n"
                "setlocal\r\n"
                f":wait\r\n"
                f"tasklist /FI \"PID eq {pid}\" 2>NUL | find /I \"{pid}\" >NUL && (timeout /t 1 /nobreak >NUL & goto wait)\r\n"
                f"robocopy \"{payload_dir}\" \"{install_dir}\" /E /IS /IT /R:5 /W:1 >NUL\r\n"
                f"start \"\" \"{exe}\"\r\n"
                f"rmdir /S /Q \"{extract_root}\" >NUL 2>&1\r\n"
                "del \"%~f0\" >NUL 2>&1\r\n"
            )
            script.write_text(bat, encoding="utf-8")
            subprocess.Popen(
                ["cmd", "/c", str(script)],
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
                close_fds=True,
            )
        else:
            script = Path(tempfile.gettempdir()) / f"asciistudio_update_{pid}.sh"
            q = lambda s: "'" + str(s).replace("'", "'\"'\"'") + "'"
            sh = (
                "#!/bin/sh\n"
                f"PID={pid}\n"
                "i=0\n"
                "while kill -0 \"$PID\" 2>/dev/null && [ $i -lt 60 ]; do sleep 0.25; i=$((i+1)); done\n"
                f"cp -a {q(payload_dir)}/. {q(install_dir)}/\n"
                f"chmod +x {q(exe)} 2>/dev/null || true\n"
                f"rm -rf {q(extract_root)}\n"
                f"nohup {q(exe)} >/dev/null 2>&1 &\n"
                f"rm -f {q(script)}\n"
            )
            script.write_text(sh, encoding="utf-8")
            os.chmod(script, 0o755)
            subprocess.Popen(["/bin/sh", str(script)], start_new_session=True, close_fds=True)

        # RPC yanıtının frontend'e ulaşması için kısa gecikmeyle kapat
        threading.Timer(0.25, quit_cb).start()
        return {"restarting": True, "mode": "prod", "tag": ready["tag"]}
