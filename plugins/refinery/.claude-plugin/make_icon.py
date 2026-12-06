"""
Draws the plugin icon (1024x1024 PNG) with the standard library only:
a dark rounded square, a score ring that is almost full, and a check mark.
Edges are anti-aliased with signed distances.
"""

import math
import struct
import sys
import zlib

SIZE = 1024
OUT = sys.argv[1]

BACKGROUND_TOP = (24, 32, 56)
BACKGROUND_BOTTOM = (12, 18, 34)
RING_TRACK = (44, 56, 88)
RING = (52, 211, 153)
CHECK = (236, 253, 245)

def clamp(value):
    return 0.0 if value < 0 else 1.0 if value > 1 else value

def coverage(distance):
    # distance < 0 is inside; one pixel of soft edge
    return clamp(0.5 - distance)

def rounded_square(x, y, half, radius):
    qx = abs(x) - (half - radius)
    qy = abs(y) - (half - radius)
    outside = math.hypot(max(qx, 0), max(qy, 0))
    inside = min(max(qx, qy), 0)
    return outside + inside - radius

def segment(px, py, ax, ay, bx, by):
    pax, pay = px - ax, py - ay
    bax, bay = bx - ax, by - ay
    h = clamp((pax * bax + pay * bay) / (bax * bax + bay * bay))
    return math.hypot(pax - bax * h, pay - bay * h)

def blend(base, color, alpha):
    return tuple(b + (c - b) * alpha for b, c in zip(base, color))

center = SIZE / 2
ring_radius = 300
ring_width = 56
# The ring is filled clockwise from the top up to 92 %.
ring_fill = 0.92

check_points = [(-150, 10), (-45, 115), (165, -115)]
check_width = 46

rows = []

for j in range(SIZE):
    row = bytearray([0])
    y = j + 0.5 - center
    vertical = (j / (SIZE - 1))
    background = blend(BACKGROUND_TOP, BACKGROUND_BOTTOM, vertical)

    for i in range(SIZE):
        x = i + 0.5 - center

        shape = coverage(rounded_square(x, y, SIZE / 2 - 8, 220))

        if shape <= 0:
            row += b"\x00\x00\x00\x00"
            continue

        color = background

        # Ring: track everywhere, colour on the filled arc.
        distance = abs(math.hypot(x, y) - ring_radius) - ring_width / 2
        ring_alpha = coverage(distance)

        if ring_alpha > 0:
            angle = (math.atan2(x, -y) / (2 * math.pi)) % 1.0
            on_arc = angle <= ring_fill
            color = blend(color, RING if on_arc else RING_TRACK, ring_alpha)

        # Check mark: two rounded strokes.
        check_distance = min(
            segment(x, y, *check_points[0], *check_points[1]),
            segment(x, y, *check_points[1], *check_points[2])
        ) - check_width / 2
        check_alpha = coverage(check_distance)

        if check_alpha > 0:
            color = blend(color, CHECK, check_alpha)

        row += bytes(int(round(c)) for c in color) + bytes([int(round(shape * 255))])

    rows.append(bytes(row))

def chunk(kind, data):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

png = b"\x89PNG\r\n\x1a\n"
png += chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 6, 0, 0, 0))
png += chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
png += chunk(b"IEND", b"")

with open(OUT, "wb") as file:
    file.write(png)

print(f"wrote {OUT}: {len(png)} bytes")
