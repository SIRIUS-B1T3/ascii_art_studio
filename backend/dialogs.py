"""Yerel dosya/klasör seçiciler. Ek GUI kütüphanesi gerektirmez:
Windows → PowerShell (WinForms) · macOS → osascript · Linux → zenity / kdialog (yoksa tkinter)."""
from __future__ import annotations

import platform
import shutil
import subprocess
from pathlib import Path

SYS = platform.system()


def _run(cmd: list[str]) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


def _norm_filters(filters):
    """[{"name": "Video", "exts": ["mp4", "mkv"]}, ...] → temiz liste"""
    res = []
    for f in filters or []:
        exts = [e.lstrip(".*").lower() for e in f.get("exts", []) if e]
        if exts:
            res.append((f.get("name", "Dosyalar"), exts))
    return res


def pick(kind: str, title: str = "", filters=None, default: str = "") -> str | None:
    """kind: open | folder | save. İptalde None. Desteklenmiyorsa RuntimeError."""
    filters = _norm_filters(filters)
    start = Path(default).expanduser() if default else None
    start_dir = str(start if start and start.is_dir() else (start.parent if start else Path.home()))
    start_name = start.name if start and not start.is_dir() else ""
    if SYS == "Windows":
        return _win(kind, title, filters, start_dir, start_name)
    if SYS == "Darwin":
        return _mac(kind, title, start_dir)
    return _linux(kind, title, filters, start_dir, start_name)


def _win(kind, title, filters, start_dir, start_name):
    flt = "|".join(f"{n} ({';'.join('*.' + e for e in x)})|{';'.join('*.' + e for e in x)}" for n, x in filters)
    flt = (flt + "|" if flt else "") + "Tüm dosyalar (*.*)|*.*"
    q = lambda s: s.replace("'", "''")
    pre = "Add-Type -AssemblyName System.Windows.Forms; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
    if kind == "folder":
        body = (f"$d=New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description='{q(title)}'; $d.SelectedPath='{q(start_dir)}'; "
                "if($d.ShowDialog() -eq 'OK'){$d.SelectedPath}")
    else:
        cls = "SaveFileDialog" if kind == "save" else "OpenFileDialog"
        body = (f"$d=New-Object System.Windows.Forms.{cls}; $d.Title='{q(title)}'; $d.Filter='{q(flt)}'; "
                f"$d.InitialDirectory='{q(start_dir)}'; $d.FileName='{q(start_name)}'; "
                "if($d.ShowDialog() -eq 'OK'){$d.FileName}")
    return _run(["powershell", "-NoProfile", "-STA", "-Command", pre + body])


def _mac(kind, title, start_dir):
    what = {"open": "choose file", "folder": "choose folder", "save": "choose file name"}[kind]
    script = f'POSIX path of ({what} with prompt "{title}" default location POSIX file "{start_dir}")'
    out = _run(["osascript", "-e", script])
    return out.rstrip("/") if out and kind == "folder" and len(out) > 1 else out


def _linux(kind, title, filters, start_dir, start_name):
    start = str(Path(start_dir) / start_name) if start_name else start_dir + "/"
    if shutil.which("zenity"):
        cmd = ["zenity", "--file-selection", f"--title={title or 'Seç'}", f"--filename={start}"]
        if kind == "folder":
            cmd.append("--directory")
        elif kind == "save":
            cmd += ["--save", "--confirm-overwrite"]
        for n, x in filters:
            cmd.append(f"--file-filter={n} | " + " ".join(f"*.{e} *.{e.upper()}" for e in x))
        return _run(cmd)
    if shutil.which("kdialog"):
        flt = "\n".join(f"{' '.join('*.' + e for e in x)}|{n}" for n, x in filters)
        mode = {"open": "--getopenfilename", "folder": "--getexistingdirectory", "save": "--getsavefilename"}[kind]
        cmd = ["kdialog", "--title", title or "Seç", mode, start]
        if kind != "folder" and flt:
            cmd.append(flt)
        return _run(cmd)
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception:
        raise RuntimeError("Dosya seçici bulunamadı (zenity, kdialog veya tkinter kurun). Yolu elle yazabilirsiniz.")
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    ft = [(n, " ".join("*." + e for e in x)) for n, x in filters] + [("Tüm dosyalar", "*.*")]
    try:
        if kind == "folder":
            res = filedialog.askdirectory(title=title, initialdir=start_dir)
        elif kind == "save":
            res = filedialog.asksaveasfilename(title=title, initialdir=start_dir, initialfile=start_name, filetypes=ft)
        else:
            res = filedialog.askopenfilename(title=title, initialdir=start_dir, filetypes=ft)
    finally:
        root.destroy()
    return res or None
