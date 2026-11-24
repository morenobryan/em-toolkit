"""Generate assets/icon.png: a 512x512 "EM" monogram (stdlib only)."""
import struct
import zlib
from pathlib import Path

N = 512
BG, FG = (31, 41, 55), (243, 244, 246)
# 5x7 block glyphs
E = ["11111", "10000", "10000", "11110", "10000", "10000", "11111"]
M = ["10001", "11011", "10101", "10101", "10001", "10001", "10001"]
CELL, GAP = 28, 28
gw = 5 * CELL
total = 2 * gw + GAP
x0, y0 = (N - total) // 2, (N - 7 * CELL) // 2


def filled(x, y):
    for i, g in enumerate((E, M)):
        gx = x0 + i * (gw + GAP)
        if gx <= x < gx + gw and y0 <= y < y0 + 7 * CELL:
            return g[(y - y0) // CELL][(x - gx) // CELL] == "1"
    return False


raw = b"".join(
    b"\x00" + b"".join(bytes(FG if filled(x, y) else BG) for x in range(N)) for y in range(N)
)


def chunk(t, d):
    c = struct.pack(">I", len(d)) + t + d
    return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)


png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 2, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
Path(__file__).resolve().parent.parent.joinpath("assets/icon.png").write_bytes(png)
