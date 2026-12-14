"""Turn the company's logo sheet into the assets the app uses.

The source is a screenshot of the artwork (a mark, the wordmark and the
two company lines on a white background). This script cuts it into the
pieces the app needs, makes the white transparent and resamples them.

    python scripts/make_logo_assets.py "path/to/the sheet.png"

It writes into static/img/:

    bawazir-mark.png          the cube alone (512 px, transparent)
    bawazir-mark-print.png    the cube alone, small (256 px) for the PDF
    bawazir-wordmark.png      the cube with the wordmark
    bawazir-lockup.png        the whole sheet, for the login page
"""
from __future__ import annotations

import pathlib
import sys

from PIL import Image

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "static" / "img"


def white_to_alpha(image: Image.Image) -> Image.Image:
    """Turn the white paper into transparency.

    The artwork is drawn on white and carries no alpha channel. Only
    the paper is keyed out: a pixel counts as paper when it is very
    nearly white, and the edge between paper and ink is softened so the
    antialiasing survives.

    The colours are left alone — the wordmark is grey, and a key that
    treats every shade as a shade of black would turn it transparent
    and pale. The half-transparent pixels at the edge are pulled back
    out of their white so they do not leave a light fringe on a dark
    background.
    """
    image = image.convert("RGBA")
    pixels = []
    for r, g, b, _ in image.getdata():
        lightest = min(r, g, b)
        if lightest >= 250:
            pixels.append((r, g, b, 0))
            continue
        if lightest >= 232:
            alpha = round((250 - lightest) / 18 * 255)
            # The pixel is ink over paper: take the paper out of it.
            factor = 255 / alpha
            pixels.append((
                max(0, min(255, round(255 - (255 - r) * factor))),
                max(0, min(255, round(255 - (255 - g) * factor))),
                max(0, min(255, round(255 - (255 - b) * factor))),
                alpha,
            ))
            continue
        pixels.append((r, g, b, 255))
    image.putdata(pixels)
    return image


def content_box(image: Image.Image, box=None) -> tuple[int, int, int, int]:
    """The tight box around everything that is not white.

    The coordinates are absolute: the box may be a region of the sheet.
    """
    origin_x, origin_y = (box[0], box[1]) if box else (0, 0)
    region = image.crop(box) if box else image
    rgb = region.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    left, top, right, bottom = width, height, 0, 0
    for y in range(height):
        for x in range(width):
            if min(pixels[x, y]) < 242:
                if x < left:
                    left = x
                if x > right:
                    right = x
                if y < top:
                    top = y
                if y > bottom:
                    bottom = y
    if right < left:
        return (origin_x, origin_y, origin_x + width, origin_y + height)
    return (origin_x + left, origin_y + top, origin_x + right + 1, origin_y + bottom + 1)


def bands(image: Image.Image) -> list[tuple[int, int]]:
    """The rows that hold ink, as (top, bottom) bands."""
    rgb = image.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    found, start = [], None
    for y in range(height):
        ink = any(
            min(pixels[x, y]) < 242
            for x in range(0, width, 2)
        )
        if ink and start is None:
            start = y
        elif not ink and start is not None:
            found.append((start, y - 1))
            start = None
    if start is not None:
        found.append((start, height - 1))
    return found


def column_gap(image: Image.Image, top: int, bottom: int) -> int:
    """The white gap between the mark and the wordmark.

    Only the gap *inside* the ink counts: the margins on either side of
    the artwork are wider than the gap and would win otherwise.
    """
    rgb = image.convert("RGB")
    width = rgb.size[0]
    pixels = rgb.load()

    def has_ink(x: int) -> bool:
        return any(
            min(pixels[x, y]) < 242
            for y in range(top, bottom + 1, 2)
        )

    inked = [x for x in range(width) if has_ink(x)]
    if not inked:
        return width // 2
    first, last = inked[0], inked[-1]

    best = None
    run = 0
    for x in range(first, last + 1):
        if not has_ink(x):
            run += 1
        else:
            if run and (best is None or run > best[1] - best[0]):
                best = (x - run, x)
            run = 0
    if run and (best is None or run > best[1] - best[0]):
        best = (last + 1 - run, last + 1)
    return best[0] if best else width // 2


def save(image: Image.Image, name: str, width: int | None = None) -> None:
    if width:
        ratio = width / image.size[0]
        image = image.resize(
            (width, max(1, round(image.size[1] * ratio))), Image.LANCZOS,
        )
    path = OUT / name
    image.save(path, "PNG", optimize=True)
    print(f"  {path.relative_to(REPO)}  {image.size[0]}×{image.size[1]}  "
          f"{path.stat().st_size // 1024} KB")


def main(source: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sheet = Image.open(source)
    print(f"source: {source}  {sheet.size}")

    transparent = white_to_alpha(sheet)
    rows = bands(sheet)
    print("ink bands:", rows)
    if len(rows) < 3:
        raise SystemExit("The sheet does not look like the expected artwork.")

    mark_band = rows[0]                 # the cube and the wordmark
    arabic_band = rows[1]               # the Arabic company line
    english_band = rows[2]              # the English company line

    gap = column_gap(sheet, *mark_band)
    print("the gap between the mark and the wordmark is at x =", gap)

    def box(y0, y1, x0=None, x1=None):
        left, top, right, bottom = content_box(sheet, (x0 or 0, y0, x1 or sheet.size[0], y1))
        return (left, top, right, bottom)

    mark_box = box(*mark_band, 0, gap)
    wordmark_box = box(*mark_band)
    lockup_box = box(mark_band[0], english_band[1])

    print("the mark:", mark_box)
    print("the wordmark:", wordmark_box)
    print("the lockup:", lockup_box)

    mark = transparent.crop(mark_box)
    # A square for the favicon: the mark is a little taller than wide.
    side = max(mark.size)
    square = Image.new("RGBA", (side, side), (255, 255, 255, 0))
    square.alpha_composite(mark, ((side - mark.size[0]) // 2, (side - mark.size[1]) // 2))
    save(square, "bawazir-favicon.png", 256)

    save(transparent.crop(mark_box), "bawazir-mark.png", 512)
    save(transparent.crop(mark_box), "bawazir-mark-print.png", 160)
    save(transparent.crop(wordmark_box), "bawazir-wordmark.png", 640)
    save(transparent.crop(lockup_box), "bawazir-lockup.png", 900)
    print("done")


if __name__ == "__main__":
    main(sys.argv[1])
