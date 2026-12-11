"""Generate the 11 fixture PNGs into ../fixtures and expose SPECS for the tests.

Each spec: name, expected causes, original bytes, and `fixed` bytes (the same image
re-encoded by hand with the fix applied, same zlib level and filter as the original).
Run: python3 tests/make_fixtures.py   (writes fixtures/*.png; deterministic)
"""
import os
import random
import struct
import zlib

import pnglib

W, H = 96, 64
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "fixtures")


def rgb_noise(rng):
    px = []
    for y in range(H):
        for x in range(W):
            px.append(((x * 2 + rng.randint(0, 15)) & 255, (y * 3 + rng.randint(0, 15)) & 255,
                       (x + y + rng.randint(0, 15)) & 255))
    return px


def gray_noise(rng):
    return [(x * 2 + y + rng.randint(0, 7)) & 255 for y in range(H) for x in range(W)]


def flat(px):
    return [c for p in px for c in p]


def spec(name, expected, orig, fixed):
    return dict(name=name, expected=set(expected), orig=orig, fixed=fixed)


def build(level=6):
    def enc(*a, **k):
        return pnglib.encode(*a, level=level, **k)

    specs = []
    r = random.Random(1)
    rgb = rgb_noise(r)
    # 01: nothing to find
    b = enc(W, H, 2, 8, flat(rgb))
    specs.append(spec("01_clean_rgb", [], b, b))
    # 02: RGBA with alpha always 255
    a = enc(W, H, 6, 8, flat([p + (255,) for p in rgb]))
    specs.append(spec("02_unused_alpha", ["unused_alpha"], a, enc(W, H, 2, 8, flat(rgb))))
    # 03: gray stored as RGB (also <=256 colors: a sorted palette saves some, gray saves more)
    g = gray_noise(random.Random(3))
    specs.append(spec("03_gray_as_rgb", ["gray_as_rgb", "palette_fit"],
                      enc(W, H, 2, 8, flat([(v, v, v) for v in g]), filt="sub"),
                      enc(W, H, 0, 8, g, filt="sub")))
    # 04: 12 colors in truecolor
    r4 = random.Random(4)
    pal = [(r4.randint(0, 255), r4.randint(0, 255), r4.randint(0, 255)) for _ in range(12)]
    idx = [(((x // 8) * 5 + (y // 8) * 3 + (r4.randint(0, 3) == 0 and r4.randint(0, 11))) % 12)
           for y in range(H) for x in range(W)]
    specs.append(spec("04_palette_fit", ["palette_fit"],
                      enc(W, H, 2, 8, flat([pal[i] for i in idx])),
                      enc(W, H, 3, 4, idx, plte=pal)))
    # 05: 16-bit RGB whose samples are all v*257
    specs.append(spec("05_sixteen_bit", ["sixteen_bit_low_precision"],
                      enc(W, H, 2, 16, [c * 257 for c in flat(rgb)]),
                      enc(W, H, 2, 8, flat(rgb))))
    # 06: metadata chunks
    r6 = random.Random(6)
    junk = bytes(r6.randint(0, 255) for _ in range(400))
    text = b"Comment\0" + b"a descriptive sentence about nothing in particular. " * 6
    ztxt = b"Note\0\0" + zlib.compress(b"compressible text " * 40)
    itxt = b"Title\0\0\0\0\0" + ("some utf8 text " * 20).encode()
    iccp = b"prof\0\0" + zlib.compress(junk * 4)
    meta = [("tEXt", text), ("zTXt", ztxt), ("iTXt", itxt), ("eXIf", junk[:200]),
            ("tIME", struct.pack(">HBBBBB", 2020, 1, 2, 3, 4, 5)), ("iCCP", iccp)]
    phys = ("pHYs", struct.pack(">IIB", 2835, 2835, 1))
    specs.append(spec("06_metadata", ["ancillary_metadata"],
                      enc(W, H, 2, 8, flat(rgb), pre=[("iCCP", iccp), phys],
                                    post=[m for m in meta if m[0] != "iCCP"]),
                      enc(W, H, 2, 8, flat(rgb), pre=[phys])))
    # 07: gray+alpha, alpha always 255
    specs.append(spec("07_gray_alpha_opaque", ["unused_alpha"],
                      enc(W, H, 4, 8, [c for v in g for c in (v, 255)], filt="sub"),
                      enc(W, H, 0, 8, g, filt="sub")))
    # 08: gray RGBA, opaque
    specs.append(spec("08_gray_rgba_opaque", ["unused_alpha", "gray_as_rgb", "palette_fit"],
                      enc(W, H, 6, 8, flat([(v, v, v, 255) for v in g])),
                      enc(W, H, 0, 8, g)))
    # 09: RGBA, real alpha, 5 colors -> palette with tRNS
    r9 = random.Random(9)
    pal9 = [(10, 20, 30, 255), (200, 40, 40, 128), (30, 200, 90, 255), (250, 250, 0, 0), (90, 90, 250, 200)]
    idx9 = [((x // 6 + y // 5 + (r9.randint(0, 5) == 0 and r9.randint(0, 4))) % 5)
            for y in range(H) for x in range(W)]
    specs.append(spec("09_rgba_palette", ["palette_fit"],
                      enc(W, H, 6, 8, flat([pal9[i] for i in idx9])),
                      enc(W, H, 3, 4, idx9, plte=[c[:3] for c in pal9],
                                    trns=[c[3] for c in pal9])))
    # 10: 16-bit gray with 8-bit precision
    specs.append(spec("10_gray16", ["sixteen_bit_low_precision"],
                      enc(W, H, 0, 16, [v * 257 for v in g], filt="sub"),
                      enc(W, H, 0, 8, g, filt="sub")))
    # 11: smooth diagonal gradient with 200 colors in truecolor, per-row filters mostly Paeth
    # (4) with some Up (2) and Sub (1), as in the real sc_good miss: the old estimate scaled by
    # a single-dominant-filter recompression and swallowed the palette saving
    pal11 = [((40 + i) & 255, (200 - i) & 255, 128 + (i * 3) % 50) for i in range(200)]
    W11, H11 = 128, 128
    idx11 = [((x * 5 + y * 3) // 4 + ((x * y) % 11 == 0)) % 200
             for y in range(H11) for x in range(W11)]
    specs.append(spec("11_palette_mixed_filter", ["palette_fit"],
                      enc(W11, H11, 2, 8, flat([pal11[i] for i in idx11]), filt="mixed"),
                      enc(W11, H11, 3, 8, idx11, plte=pal11, filt="mixed")))
    return specs


SPECS = build()

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for s in SPECS:
        with open(os.path.join(OUT, s["name"] + ".png"), "wb") as f:
            f.write(s["orig"])
    print("wrote %d fixtures" % len(SPECS))
