# ASCII Studio

[![Latest Release](https://img.shields.io/github/v/release/SIRIUS-B1T3/ascii_art_studio?style=flat-square&label=Release)](https://github.com/SIRIUS-B1T3/ascii_art_studio/releases/latest)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg?style=flat-square)](LICENSE)
[![Powered by Spectra](https://img.shields.io/badge/Framework-Spectra-8b5cf6?style=flat-square)](https://github.com/SIRIUS-B1T3/spectra)
[![Platforms](https://img.shields.io/badge/Platform-Linux%20%7C%20Windows%20%7C%20macOS-2ea44f?style=flat-square)](https://github.com/SIRIUS-B1T3/ascii_art_studio/releases)

Videoları, görüntüleri ve çevrimiçi akışları (YouTube vb.) gerçek zamanlı olarak **ASCII / Braille / Blok sanatına** dönüştüren, donanım hızlandırmalı masaüstü stüdyosu ve terminal oynatıcısı.

[Spectra](https://github.com/SIRIUS-B1T3/spectra) üzerine kuruludur — **Chromium gömmez**, işletim sisteminin yerel webview motorunu kullanarak hafif ve hızlı çalışır.

---

## Öne Çıkan Özellikler

- **15 Görsel Stil & Karakter Rampası**
  - **Özel modlar:** `block` (1×2 yarım blok), `braille` (2×4 yüksek çözünürlüklü Unicode nokta matrisi)
  - **Karakter rampaları:** `ascii`, `dither`, `matrix`, `simple`, `blocks_gradual`, `blocks_quadrant`, `blocks_horizontal`, `crosshatch`, `binary`, `minimal`, `geometric`, `dense`, `L`
- **Uygulama İçi RAM Önizleme**
  - Ayar değiştikçe diske dosya yazmadan RAM (VFS) üzerinden anlık **tek kare** ve döngülü **kısa klip** önizleme, zaman çubuğu ve tam ekran oynatıcı.
- **Donanım Hızlandırmalı Video & GIF Render**
  - **NVIDIA NVENC**, **Apple VideoToolbox**, **Intel QSV**, **AMD AMF**, **Linux VAAPI** ve çok çekirdekli **CPU (`libx264` / `libx265`)** otomatik algılama.
  - `crisp` (H.264) ve `compact` (HEVC) kalite profilleri, 480p'den **4K / 8K**'ya kadar çözünürlük presetleri ve kare-başına/tek-palet GIF çıktısı.
- **Yüksek Çözünürlüklü Görüntü & Metin Çıktısı (`Snapshot`)**
  - `PNG`, `JPG`, `WEBP`, `BMP` görsellerin yanı sıra `TXT`, renkli `ANSI` ve `HTML` çıktıları.
  - Şeffaf arka plan (`--transparent`), özel arka plan rengi (`--bg #RRGGBB`) ve çoklu kare kontak sayfası (`--sheet`).
- **Canlı Terminal Oynatıcı (`Play`)**
  - Ses senkronizasyonlu gerçek zamanlı oynatma; yerel dosya, klasör, glob, `.txt` çalma listesi ve URL/YouTube akış desteği.
  - Klavye kontrolleri: `Space` (duraklat/devam), `← / →` (±5 sn), `n / p` (sonraki/önceki), `[ / ]` (ses-görüntü senkron ince ayarı), `q` (çıkış).
- **Gelişmiş Ton & Kontrast Motoru**
  - EMA yumuşatmalı otomatik kontrast, gamma, kontrast, parlaklık, renk parlaklığı (`color_boost`), açık zemin (`invert`) ve sıralı 4×4 Bayer dither.
- **Modern Arayüz & Otomatik Bakım**
  - Material You dinamik tema (açık/koyu/sistem + vurgu renkleri) ve genel ayarlar / işe özel ezme ("Bu işe özel").
  - **Otomatik Güncelleme:** GitHub Releases üzerinden yeni sürümleri otomatik denetler; kullanıcı güncellemeyi indirebilir, iptal edebilir, ilgili sürümü atlayabilir veya Ayarlar'dan yönetebilir.
  - **Yeniden Derlemeden `yt-dlp` Güncelleme:** `yt-dlp` harici paket (`pylibs`) olarak taşınır ve uygulama içinden tek tıkla güncellenebilir.

---

## İndirme ve Kurulum

### Hazır Masaüstü Paketleri (Önerilen)
İşletim sisteminize uygun en son paketi [**Releases**](https://github.com/SIRIUS-B1T3/ascii_art_studio/releases/latest) sayfasından indirip arşivi açın ve çalıştırın:
- **Linux:** `ASCIIStudio-<sürüm>-linux-x64.tar.gz` → `./ASCIIStudio`
- **Windows:** `ASCIIStudio-<sürüm>-windows-x64.zip` → `ASCIIStudio.exe`
- **macOS:** `ASCIIStudio-<sürüm>-macos-arm64.tar.gz` → `./ASCIIStudio`

### Sistem Gereksinimleri
Video/ses işleme ve oynatma için `ffmpeg`, `ffprobe` ve `ffplay` araçlarının `PATH` üzerinde kurulu olması gerekir:

```bash
# Ubuntu / Debian
sudo apt install ffmpeg

# Arch Linux
sudo pacman -S ffmpeg

# macOS (Homebrew)
brew install ffmpeg

# Windows (winget)
winget install Gyan.FFmpeg
```

*(Linux'ta masaüstü arayüzü için `gtk3` ve `webkit2gtk-4.1` kütüphaneleri gerekir.)*

---

## Geliştirme ve Derleme

Projeyi kaynaktan çalıştırmak veya paketlemek için [**Spectra**](https://github.com/SIRIUS-B1T3/spectra) CLI'ını kurun:

```bash
# 1. Spectra CLI kurulumu (Linux / macOS)
curl -fsSL https://github.com/SIRIUS-B1T3/spectra/releases/latest/download/install.sh | sh
export PATH="$HOME/.spectra/bin:$PATH"

# 2. Repoyu klonlayın
git clone https://github.com/SIRIUS-B1T3/ascii_art_studio.git
cd ascii_art_studio

# 3. Geliştirme modunda başlatın (hot-reload)
spectra dev

# Prism DevKit (IPC / VFS / bellek izleme) ile başlatmak için:
spectra dev --inspect

# 4. Bağımsız (standalone) üretim paketi derleyin
spectra build --archive
```

---

## Komut Satırı (CLI) Kullanımı

Çekirdek motor doğrudan komut satırından da kullanılabilir:

```bash
# Canlı terminal oynatıcı
python backend/engine/engine_cli.py play video.mp4 -m ascii
python backend/engine/engine_cli.py play "https://youtube.com/watch?v=..." -m block

# Yüksek çözünürlüklü görüntü / duvar kağıdı / kontak sayfası
python backend/engine/engine_cli.py snapshot video.mp4 -o duvar.png -s 21 --res 4k -m braille
python backend/engine/engine_cli.py snapshot video.mp4 -o sheet.png --every 10 --count 6 --sheet 3

# Donanım hızlandırmalı MP4 veya GIF render
python backend/engine/engine_cli.py render video.mp4 -o cikti.mp4 --res 1080p -m ascii -p crisp
python backend/engine/engine_cli.py render video.mp4 -o klip.gif --start 10 --duration 5 --res 720p

# Donanım kodlayıcıları ve sistem bilgisi
python backend/engine/engine_cli.py --list-encoders
python backend/engine/engine_cli.py --info
```

---

## Proje Yapısı

```text
ascii_art_studio/
├── spectra.config.json          # Spectra uygulama, pencere, Nuitka ve harici paket ayarları
├── build.py                     # Derleme yaşam döngüsü kancaları (before_build / after_build)
├── pyproject.toml               # Python bağımlılıkları (numpy, Pillow, yt-dlp)
├── backend/
│   ├── main.py                  # Spectra App giriş noktası ve JSON-RPC uçları
│   ├── studio.py                # UI şeması, parametre doğrulama, JobRunner ve terminal başlatıcı
│   ├── preview.py               # RAM (VFS) tabanlı tek kare ve klip önizleme servisi
│   ├── updater.py               # GitHub Releases otomatik güncelleme servisi
│   ├── dialogs.py               # Yedek yerel dosya/klasör seçiciler
│   └── engine/                  # Bağımsız ASCII motoru
│       ├── engine_cli.py        # CLI / --fw-engine worker giriş noktası
│       ├── core/                # constants, tone, converter, hardware
│       ├── io_handlers/         # source_resolver (ffprobe + yt-dlp)
│       ├── players/             # terminal_player (ses senkronlu TTY oynatıcı)
│       └── renderers/           # file_renderer (MP4/GIF/PNG) ve text_exporter (TXT/ANSI/HTML)
├── frontend/
│   ├── index.html               # Çerçevesiz masaüstü kabuğu
│   ├── bridge.js                # window.__spectra__ IPC adaptörü
│   ├── app.js                   # Sayfa yönetimi, ayarlar, iş takibi ve güncelleme arayüzü
│   ├── form.js                  # Şema tabanlı dinamik form üretici
│   ├── stage.js                 # Canlı canvas önizleme sahnesi ve tam ekran oynatıcı
│   ├── theme.js                 # Material You dinamik renk şeması üreticisi
│   ├── splash.js                # Açılış ASCII uzay animasyonu
│   ├── icons.js & style.css     # SVG ikonlar ve arayüz stilleri
└── .github/workflows/build.yml  # Linux, Windows ve macOS otomatik derleme + GitHub Release CI
```

---

## Yenilikler (`v1.0.3`)

- **Düşük RAM Tüketimi & Erken Tahliye:** Önizleme klip önbelleği optimize edildi (`clip: 1`, `still: 4`); yeni klip render'ına başlarken eski klip kareleri önceden temizlenerek tepe RAM sıçramaları giderildi.
- **Linux `glibc` Bellek İadesi (`malloc_trim`):** Klip tahliyesi ve temizlik sonrasında serbest bırakılan bellek blokları işletim sistemine anında iade edilir.
- **Hızlı Mod Geçişleri:** `FileRenderer` glif atlası ve font boyutu önbelleklenerek görsel mod değişimlerinde yeniden oluşturma maliyeti kaldırıldı.
- **Spectra `v0.6.8` Altyapısı:** En güncel masaüstü Spectra sürümüyle (Linux, Windows, macOS) derlenir.

---

## Lisans

Bu proje **GNU General Public License v3.0 (GPL-3.0)** ile lisanslanmıştır. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
