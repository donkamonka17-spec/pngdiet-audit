"""Tiny independent PNG encoder used for fixtures and by-hand fixes (tests only)."""
import struct
import zlib


def chunk(t, d):
    t = t.encode("ascii")
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)


def _pack(vals, w, h, ch, depth):
    n = w * ch
    rows = []
    for y in range(h):
        row = vals[y * n:(y + 1) * n]
        if depth == 8:
            rows.append(bytes(row))
        elif depth == 16:
            rows.append(b"".join(struct.pack(">H", v) for v in row))
        else:
            per = 8 // depth
            b = bytearray()
            for i in range(0, n, per):
                grp = list(row[i:i + per]) + [0] * (per - len(row[i:i + per]))
                acc = 0
                for v in grp:
                    acc = (acc << depth) | v
                b.append(acc)
            rows.append(bytes(b))
    return rows


def encode(w, h, ct, depth, vals, pre=(), post=(), filt="none", level=6, plte=None, trns=None):
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    bpp = max(1, ch * depth // 8)
    raw = bytearray()
    for r in _pack(vals, w, h, ch, depth):
        if filt == "sub":
            raw.append(1)
            raw += bytes((r[i] - (r[i - bpp] if i >= bpp else 0)) & 255 for i in range(len(r)))
        else:
            raw.append(0)
            raw += r
    out = b"\x89PNG\r\n\x1a\n" + chunk("IHDR", struct.pack(">IIBBBBB", w, h, depth, ct, 0, 0, 0))
    if plte is not None:
        out += chunk("PLTE", b"".join(bytes(c) for c in plte))
    if trns is not None:
        out += chunk("tRNS", bytes(trns))
    for t, d in pre:
        out += chunk(t, d)
    out += chunk("IDAT", zlib.compress(bytes(raw), level))
    for t, d in post:
        out += chunk(t, d)
    return out + chunk("IEND", b"")
