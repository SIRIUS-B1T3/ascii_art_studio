import html
from backend.engine.core.converter import FrameConverter
from backend.engine.core.constants import MATRIX_FG

TEXT_EXTS = (".txt", ".ansi", ".html")


def is_text_output(path):
    return path.lower().endswith(TEXT_EXTS)


def _hex(c):
    return "#%02x%02x%02x" % (int(c[0]), int(c[1]), int(c[2]))


def _html_page(data, mode, bg):
    lines = []
    if data["type"] == "block":
        top, bot = data["top_colors"].tolist(), data["bot_colors"].tolist()
        for trow, brow in zip(top, bot):
            spans, run, key = [], 0, None
            for t, b in zip(trow, brow):
                k = (_hex(t), _hex(b))
                if k != key and run:
                    spans.append(f'<span style="color:{key[0]};background:{key[1]}">{"▀" * run}</span>')
                    run = 0
                key, run = k, run + 1
            if run:
                spans.append(f'<span style="color:{key[0]};background:{key[1]}">{"▀" * run}</span>')
            lines.append("".join(spans))
    else:
        codes = data["char_codes"].tolist()
        colors = None if mode == "matrix" else data["colors"].tolist()
        fixed = _hex(MATRIX_FG)
        for y, row in enumerate(codes):
            spans, buf, key = [], [], None
            for x, cp in enumerate(row):
                k = fixed if colors is None else _hex(colors[y][x])
                if k != key and buf:
                    spans.append(f'<span style="color:{key}">{html.escape("".join(buf))}</span>')
                    buf = []
                key = k
                buf.append(chr(cp))
            if buf:
                spans.append(f'<span style="color:{key}">{html.escape("".join(buf))}</span>')
            lines.append("".join(spans))
    return (
        '<!doctype html><meta charset="utf-8"><title>ASCII Media Center</title>'
        f'<body style="margin:0;background:{_hex(bg)}">'
        '<pre style="margin:0;padding:16px;font-family:\'DejaVu Sans Mono\',\'Noto Sans Mono\',monospace;'
        'font-size:10px;line-height:1.0;letter-spacing:0;color:#ddd">'
        + "\n".join(lines) + "</pre></body>"
    )


def export_text(path, data, mode, bg=(24, 25, 28)):
    ext = path.lower().rsplit(".", 1)[-1]
    if ext == "txt":
        if data["type"] == "block":
            raise ValueError(".txt çıktısı için ascii/dither/simple/matrix/braille gibi bir karakter modu seçin "
                             "(block modu renk bilgisidir; .ansi veya .html kullanın).")
        rows = ["".join(map(chr, r)).rstrip(" ") for r in data["char_codes"].tolist()]
        text = "\n".join(rows) + "\n"
    elif ext == "ansi":
        text = FrameConverter.ansi_from_data(data, mode) + "\n"
    else:
        text = _html_page(data, mode, bg)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
