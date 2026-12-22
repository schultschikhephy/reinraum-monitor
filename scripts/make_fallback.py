"""Generate the bundled, neutral local fallback card with no third-party packages."""
from pathlib import Path
import struct
import zlib

FONT = {
    "A": [14, 17, 17, 31, 17, 17, 17], "B": [30, 17, 17, 30, 17, 17, 30],
    "D": [30, 17, 17, 17, 17, 17, 30], "E": [31, 16, 16, 30, 16, 16, 31],
    "I": [31, 4, 4, 4, 4, 4, 31], "K": [17, 18, 20, 24, 20, 18, 17],
    "L": [16, 16, 16, 16, 16, 16, 31], "M": [17, 27, 21, 21, 17, 17, 17],
    "N": [17, 25, 21, 19, 17, 17, 17], "O": [14, 17, 17, 17, 17, 17, 14],
    "R": [30, 17, 17, 30, 20, 18, 17], "T": [31, 4, 4, 4, 4, 4, 4],
    "U": [17, 17, 17, 17, 17, 17, 14], " ": [0] * 7,
}
WIDTH, HEIGHT = 1920, 1080
pixels = bytearray(bytes((13, 23, 32)) * WIDTH * HEIGHT)


def rectangle(x, y, w, h, color):
    for row in range(y, y + h):
        start = (row * WIDTH + x) * 3
        pixels[start:start + w * 3] = bytes(color) * w


def text(label, y, scale, color):
    x = (WIDTH - (len(label) * 6 - 1) * scale) // 2
    for char in label:
        for row, bits in enumerate(FONT[char]):
            for col in range(5):
                if bits & (1 << (4 - col)):
                    rectangle(x + col * scale, y + row * scale, scale, scale, color)
        x += 6 * scale


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


if __name__ == "__main__":
    rectangle(840, 310, 240, 6, (56, 189, 170))
    text("REINRAUM MONITOR", 400, 14, (230, 239, 242))
    text("LOKALE MEDIEN BEREIT", 580, 7, (132, 160, 174))
    raw = b"".join(b"\0" + pixels[y * WIDTH * 3:(y + 1) * WIDTH * 3] for y in range(HEIGHT))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    target = Path(__file__).resolve().parents[1] / "assets" / "welcome.png"
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(png)
