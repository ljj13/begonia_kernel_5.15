#!/usr/bin/env python3
"""Convert a 1080x2340 XRGB8888 little-endian raw frame to PNG (pure stdlib)."""
import struct, sys, zlib

def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

def main(src, dst, w=1080, h=2340):
    raw = open(src, "rb").read()
    assert len(raw) == w * h * 4, (len(raw), w * h * 4)
    rows = bytearray()
    mv = memoryview(raw)
    for y in range(h):
        rows.append(0)
        base = y * w * 4
        for x in range(w):
            off = base + x * 4
            b, g, r = mv[off], mv[off + 1], mv[off + 2]
            rows += bytes((r, g, b))
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 6))
    png += chunk(b"IEND", b"")
    open(dst, "wb").write(png)

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
