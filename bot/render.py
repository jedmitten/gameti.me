"""Draw a Grid as a PNG for Discord, in the style of the original graphic:
pastel cells, faded past dates, dashed borders for inferred answers."""
import io
import textwrap
from datetime import date as _date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from bot.grid import Grid

SCALE = 2  # draw at 2x so text stays sharp on high-DPI screens

BG = (255, 255, 255)
INK = (40, 40, 40)
MUTED = (140, 140, 140)
FOOTER_BG = (243, 243, 243)

# status -> (fill, text, label)
STYLES = {
    "yes": ((226, 240, 226), (46, 107, 52), "Yes"),
    "maybe": ((252, 241, 220), (138, 97, 22), "Maybe"),
    "no": ((248, 223, 223), (163, 45, 45), "No"),
    None: ((240, 240, 240), (150, 150, 150), "–"),
}
INFERRED_BORDER = (120, 190, 120)
EXPLICIT_BORDER = (90, 90, 90)

NAME_W, CELL_W, CELL_H, GAP, PAD, HEAD_H = 170, 100, 44, 6, 24, 52

_FONT_CANDIDATES = {
    False: ["/System/Library/Fonts/Supplemental/Arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
    True: ["/System/Library/Fonts/Supplemental/Arial Bold.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
}


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in _FONT_CANDIDATES[bold]:
        if Path(path).exists():
            return ImageFont.truetype(path, size * SCALE)
    return ImageFont.load_default(size * SCALE)


def _fade(rgb: tuple[int, int, int], amount: float = 0.55) -> tuple[int, int, int]:
    return tuple(round(c + (255 - c) * amount) for c in rgb)


def _dashed_rect(draw: ImageDraw.ImageDraw, box, color, dash=6, width=2):
    x0, y0, x1, y1 = box
    dash, width = dash * SCALE, width * SCALE
    for x in range(x0, x1, dash * 2):
        draw.line([(x, y0), (min(x + dash, x1), y0)], fill=color, width=width)
        draw.line([(x, y1), (min(x + dash, x1), y1)], fill=color, width=width)
    for y in range(y0, y1, dash * 2):
        draw.line([(x0, y), (x0, min(y + dash, y1))], fill=color, width=width)
        draw.line([(x1, y), (x1, min(y + dash, y1))], fill=color, width=width)


def render_png(grid: Grid) -> bytes:
    s = SCALE
    body, bold, small = _font(14), _font(14, bold=True), _font(12)

    footer_lines = textwrap.wrap(grid.footer, 110) if grid.footer else []
    legend = [(status, "Didn't say" if status is None else STYLES[status][2])
              for status in ("yes", "maybe", "no", None)]
    inferred, faded = "Inferred from someone else", "Faded = date passed"

    def label_w(label: str) -> int:   # swatch + gap + label + spacing
        return 20 + int(small.getlength(label) / s) + 18
    legend_w = sum(label_w(lbl) for _, lbl in legend) + label_w(inferred) \
        + int(small.getlength(faded) / s)
    # Never narrower than the legend, so it isn't cut off with few dates.
    width = max(PAD * 2 + NAME_W + len(grid.dates) * (CELL_W + GAP), PAD * 2 + legend_w, 560)
    rows_h = len(grid.people) * (CELL_H + GAP)
    legend_h = 34
    footer_h = (len(footer_lines) * 20 + 22) if footer_lines else 0
    height = PAD + HEAD_H + rows_h + legend_h + footer_h + PAD

    img = Image.new("RGB", (width * s, height * s), BG)
    draw = ImageDraw.Draw(img)

    def text(xy, value, font, fill, anchor="la"):
        draw.text((xy[0] * s, xy[1] * s), value, font=font, fill=fill, anchor=anchor)

    # Header: "Jan 8" / "Fri"; past dates greyed.
    for i, day in enumerate(grid.dates):
        d = _date.fromisoformat(day)
        cx = PAD + NAME_W + i * (CELL_W + GAP) + CELL_W // 2
        past = grid.is_past(day)
        text((cx, PAD + 4), f"{d:%b} {d.day}", body if past else bold,
             MUTED if past else INK, "ma")
        text((cx, PAD + 24), f"{d:%a}", body, MUTED if past else INK, "ma")

    # Rows.
    for r, person in enumerate(grid.people):
        y = PAD + HEAD_H + r * (CELL_H + GAP)
        text((PAD, y + CELL_H // 2), person, body, INK, "lm")
        for c, day in enumerate(grid.dates):
            x = PAD + NAME_W + c * (CELL_W + GAP)
            cell = grid.cell(person, day)
            fill, ink, label = STYLES[cell.status]
            if grid.is_past(day):
                fill, ink = _fade(fill), _fade(ink, 0.35)
            box = (x * s, y * s, (x + CELL_W) * s, (y + CELL_H) * s)
            draw.rounded_rectangle(box, radius=8 * s, fill=fill)
            if cell.inferred:
                inset = (box[0] + 3 * s, box[1] + 3 * s, box[2] - 3 * s, box[3] - 3 * s)
                _dashed_rect(draw, inset, INFERRED_BORDER, dash=4, width=1)
            elif cell.explicit:
                draw.rounded_rectangle(box, radius=8 * s, outline=EXPLICIT_BORDER, width=s)
            text((x + CELL_W // 2, y + CELL_H // 2), label,
                 bold if cell.status else body, ink, "mm")

    # Legend.
    y = PAD + HEAD_H + rows_h + 10
    x = PAD
    for status, label in legend:
        draw.rounded_rectangle((x * s, (y + 2) * s, (x + 14) * s, (y + 16) * s),
                               radius=3 * s, fill=STYLES[status][0])
        text((x + 20, y + 9), label, small, MUTED, "lm")
        x += label_w(label)
    _dashed_rect(draw, (x * s, (y + 2) * s, (x + 14) * s, (y + 16) * s),
                 INFERRED_BORDER, dash=2, width=1)
    text((x + 20, y + 9), inferred, small, MUTED, "lm")
    text((x + label_w(inferred), y + 9), faded, small, MUTED, "lm")

    # Footer note.
    if footer_lines:
        fy = PAD + HEAD_H + rows_h + legend_h
        draw.rounded_rectangle((PAD * s, fy * s, (width - PAD) * s,
                                (fy + footer_h - 4) * s), radius=8 * s, fill=FOOTER_BG)
        for i, line in enumerate(footer_lines):
            text((PAD + 12, fy + 10 + i * 20), line, body, (90, 90, 90))

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
