# ASCII Media Center

Terminalde canlı ASCII oynatıcı + yüksek çözünürlüklü resim / GIF / video render motoru.

```
python main.py play     <URL|dosya|klasör|liste.txt> [-m block|braille|ascii|dither|matrix|simple|blocks_gradual]
python main.py snapshot <kaynak> -o out.png -s 21 --res 4k -m braille [--every 10 --count 6 --sheet 3]
python main.py render   <kaynak> -o out.mp4 --res 1080p -m ascii [-p crisp|compact]   (.gif de olur)
python main.py --list-encoders | --info | --update-ytdlp
```

Oynatıcı tuşları: `Space` duraklat · `←/→` ±5 sn · `n/p` sonraki/önceki · `[ ]` ses-görüntü ince ayar · `q` çıkış

Ton: `--gamma --contrast --brightness --color-boost --invert --dither --no-auto-contrast`
Snapshot çıktıları: `.png .jpg .webp` · `.txt .ansi .html` · `--transparent` (.png/.webp) · `--bg #RRGGBB`
YouTube sorunlarında: `--update-ytdlp` ve `--cookies-from-browser firefox`

Testler: `python -m unittest discover -s tests -v`
