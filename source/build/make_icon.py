"""Draws organize.ico: a blue folder with an amber clock. Standard library only.

Run:  python tools/make_icon.py [preview.png]
"""
import os
import struct
import sys
import zlib

SIZES = (16, 24, 32, 48, 64, 128, 256)
BACK, TOP, BOTTOM = (11, 83, 148), (64, 156, 232), (22, 112, 196)
FACE, HANDS = (255, 190, 46), (74, 44, 0)


def rounded(x, y, left, top, right, bottom, r):
    """Distance to a rounded rectangle, negative inside."""
    dx = max(left + r - x, x - right + r)
    dy = max(top + r - y, y - bottom + r)
    return (max(dx, 0) ** 2 + max(dy, 0) ** 2) ** 0.5 + min(max(dx, dy), 0) - r


def line(x, y, x1, y1, x2, y2, width):
    """Distance to a line with round ends."""
    dx, dy = x2 - x1, y2 - y1
    t = min(1, max(0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
    return ((x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2) ** 0.5 - width / 2


def draw(size):
    """Rows of (r, g, b, a). Edges sit on whole pixels, so that small sizes stay crisp."""
    p = lambda part: round(part * size)
    left, right = p(.03), size - p(.03)
    tab, top, front, bottom = p(.12), p(.22), p(.34), p(.86)
    corner = max(1, size * .07)
    radius = size * .265
    cx, cy = right - radius + size * .02, size - radius - size * .03
    if size <= 24:  # the clock is a little larger, so that its hands can be seen
        radius = 5 if size == 16 else 7
        cx = cy = size - radius
    gap = max(1, size * .035)
    hand = max(1.3, size * .05)
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            x, y = px + .5, py + .5
            color, alpha = (0, 0, 0), 0.0

            def paint(distance, ink):
                nonlocal color, alpha
                cover = min(1, max(0, .5 - distance))
                total = cover + alpha * (1 - cover)
                if total:
                    color = tuple((i * cover + c * alpha * (1 - cover)) / total for i, c in zip(ink, color))
                alpha = total

            paint(rounded(x, y, left, tab, left + (right - left) * .46, bottom, corner), BACK)
            paint(rounded(x, y, left, top, right, bottom, corner), BACK)
            shade = min(1, max(0, (y - front) / (bottom - front)))
            paint(rounded(x, y, left, front, right, bottom, corner),
                  tuple(a + (b - a) * shade for a, b in zip(TOP, BOTTOM)))
            away = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            alpha *= 1 - min(1, max(0, .5 - (away - radius - gap)))  # a clear ring around the clock
            paint(away - radius, FACE)
            sx, sy = (cx - .5, cy + .5) if size <= 24 else (cx, cy)
            paint(line(x, y, sx, sy, sx, sy - radius * .58, hand), HANDS)
            paint(line(x, y, sx, sy, sx + radius * .46, sy, hand), HANDS)
            row.append(tuple(round(c) for c in color) + (round(alpha * 255),))
        rows.append(row)
    return rows


def png(rows):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\0" + b"".join(bytes(p) for p in row) for row in rows)
    head = struct.pack(">IIBBBBB", len(rows[0]), len(rows), 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def bitmap(rows):
    """The older form, which every program can read. Used for all sizes but the largest."""
    size = len(rows)
    pixels = b"".join(bytes((b, g, r, a)) for row in reversed(rows) for r, g, b, a in row)
    mask = bytes((size + 31) // 32 * 4 * size)
    return struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(mask), 0, 0, 0, 0) + pixels + mask


def ico(pictures):
    entries, body, start = b"", b"", 6 + 16 * len(pictures)
    for rows in pictures:
        size = len(rows)
        data = png(rows) if size == 256 else bitmap(rows)
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), start + len(body))
        body += data
    return struct.pack("<HHH", 0, 1, len(pictures)) + entries + body


def preview(pictures):
    """All sizes side by side, on a light and a dark taskbar. The small ones also enlarged."""
    shown = [[[p for p in row for _ in range(k)] for row in rows for _ in range(k)]
             for rows, k in [(r, 1) for r in pictures] + [(pictures[0], 8), (pictures[1], 6)]]
    width, height = sum(len(s) + 16 for s in shown) + 16, 288
    canvas = []
    for back in ((238, 238, 238), (32, 32, 32)):
        band = [[back + (255,)] * width for _ in range(height)]
        left = 16
        for rows in shown:
            for y, row in enumerate(rows):
                for x, (r, g, b, a) in enumerate(row):
                    band[y + 16][left + x] = tuple(round(c * a / 255 + k * (1 - a / 255))
                                                   for c, k in zip((r, g, b), back)) + (255,)
            left += len(rows) + 16
        canvas += band
    return png(canvas)


if __name__ == "__main__":
    drawn = [draw(size) for size in SIZES]
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "code", "organize.ico"), "wb") as f:
        f.write(ico(drawn))
    if len(sys.argv) > 1:
        with open(sys.argv[1], "wb") as f:
            f.write(preview(drawn))
