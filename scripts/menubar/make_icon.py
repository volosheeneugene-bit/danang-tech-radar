"""Генерация иконки «радар» 1024x1024 PNG без внешних зависимостей.

Суперсэмплинг x2 + ручная упаковка PNG (zlib). Запуск:
    python3 scripts/menubar/make_icon.py /tmp/icon.png
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

SIZE = 1024
SS = 2  # суперсэмплинг


def lerp(a, b, t):
    return a + (b - a) * t


def shade(pixel, overlay, alpha):
    return tuple(int(lerp(pixel[i], overlay[i], alpha)) for i in range(3))


def render() -> list[list[tuple[int, int, int]]]:
    n = SIZE * SS
    cx = cy = n / 2
    top = (13, 27, 42)       # #0d1b2a
    bottom = (18, 42, 63)   # #122a3f
    green = (76, 195, 138)  # акцент дашборда
    orange = (255, 180, 84) # цена на дашборде

    blips = [(0.30, -0.9, orange), (0.38, 2.4, green), (0.22, 1.2, orange)]

    rows: list[list[tuple[int, int, int]]] = []
    for y in range(SIZE):
        row = []
        for x in range(SIZE):
            acc = [0, 0, 0]
            for sy in range(SS):
                for sx in range(SS):
                    px = (x * SS + sx + 0.5) / n
                    py = (y * SS + sy + 0.5) / n
                    dx, dy = px - 0.5, py - 0.5
                    dist = math.hypot(dx, dy) * 2  # 0 в центре, 1 у края
                    angle = math.atan2(dy, dx)

                    col = tuple(
                        int(lerp(top[i], bottom[i], py)) for i in range(3)
                    )

                    # Кольца радара
                    for r, w, a in ((0.34, 0.012, 0.55), (0.58, 0.012, 0.45), (0.82, 0.014, 0.6)):
                        if abs(dist - r) < w:
                            col = shade(col, green, a)

                    # Развёрнутый сектор-метка: от -90° (верх) по часовой на 55°
                    sweep = (angle + math.pi / 2) % (2 * math.pi)
                    if dist < 0.9 and sweep < math.radians(55):
                        fade = 1.0 - sweep / math.radians(55)
                        col = shade(col, green, 0.38 * fade)

                    # Блипы-цели
                    for br, ba, bc in blips:
                        bx = br / 2 * math.cos(ba)
                        by = br / 2 * math.sin(ba)
                        if math.hypot(dx - bx, dy - by) < 0.028:
                            col = shade(col, bc, 0.95)

                    # Центр
                    if dist < 0.045:
                        col = shade(col, (255, 255, 255), 0.95)

                    for i in range(3):
                        acc[i] += col[i]
            row.append(tuple(v // (SS * SS) for v in acc))
        rows.append(row)
    return rows


def write_png(path: Path, rows) -> None:
    raw = b"".join(
        b"\x00" + b"".join(bytes(px) for px in row) for row in rows
    )
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9))
    png += chunk(b"IEND", b"")
    path.write_bytes(png)


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/radar-icon.png")
    write_png(out, render())
    print(f"иконка готова: {out} ({SIZE}x{SIZE})")
