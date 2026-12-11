"""pngdiet-audit: report where a PNG file's bytes could be saved.

Read-only. Never rewrites, creates or deletes any file. Python standard library only.

Exit codes: 0 ok, 1 estimated savings exceed --budget, 2 bad input or usage.
"""
import argparse
import struct
import sys
import zlib


def esc(s):
    """Make text taken from a file name or file content safe to print on one line.

    Printable ASCII (space to tilde, backslash included) is kept as is. Every other
    character becomes a backslash escape: \\xNN for code points below 256 (and for the
    bytes Python smuggles into a name as lone surrogates), \\uNNNN above that, \\UNNNNNNNN
    beyond the BMP. Newline, CR, ESC and BEL can no longer start a fake output line or
    drive a terminal. A literal backslash is not doubled, so the mapping is not reversible."""
    out = []
    for ch in str(s):
        o = ord(ch)
        if 0x20 <= o <= 0x7E:
            out.append(ch)
        elif o < 0x100:
            out.append("\\x%02x" % o)
        elif 0xDC80 <= o <= 0xDCFF:
            out.append("\\x%02x" % (o - 0xDC00))
        elif o < 0x10000:
            out.append("\\u%04x" % o)
        else:
            out.append("\\U%08x" % o)
    return "".join(out)

SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
COLOR_NAMES = {0: "grayscale", 2: "RGB", 3: "palette", 4: "grayscale+alpha", 6: "RGBA"}
# Ancillary chunk types whose removal is counted as a saving.
METADATA = ("tEXt", "zTXt", "iTXt", "eXIf", "iCCP", "tIME")

CAUSES = (
    ("unused_alpha", "alpha channel all opaque"),
    ("gray_as_rgb", "gray stored as RGB"),
    ("palette_fit", "<=256 colors as truecolor"),
    ("sixteen_bit_low_precision", "16-bit holding 8-bit data"),
    ("ancillary_metadata", "removable metadata chunks"),
)


class PngError(Exception):
    pass


def parse_chunks(data):
    """Return a list of (type, payload) after checking signature, lengths and CRCs."""
    if data[:8] != SIGNATURE:
        raise PngError("not a PNG (bad signature)")
    pos, out = 8, []
    while pos < len(data):
        if pos + 12 > len(data):
            raise PngError("truncated chunk header at byte %d" % pos)
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        if not all(65 <= c <= 90 or 97 <= c <= 122 for c in ctype):
            raise PngError("invalid chunk type at byte %d" % (pos + 4))
        if length > 0x7FFFFFFF or pos + 12 + length > len(data):
            raise PngError("chunk %s runs past end of file (truncated)" % ctype.decode("ascii"))
        payload = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        if zlib.crc32(ctype + payload) & 0xFFFFFFFF != crc:
            raise PngError("CRC mismatch in chunk %s" % ctype.decode("ascii"))
        out.append((ctype.decode("ascii"), payload))
        pos += 12 + length
        if ctype == b"IEND":
            break
    names = [c[0] for c in out]
    if not names or names[0] != "IHDR":
        raise PngError("first chunk is not IHDR")
    if "IDAT" not in names:
        raise PngError("no IDAT chunk")
    if names[-1] != "IEND":
        raise PngError("missing IEND")
    return out


def parse_ihdr(payload):
    if len(payload) != 13:
        raise PngError("IHDR has wrong length")
    w, h, depth, ct, comp, filt, interlace = struct.unpack(">IIBBBBB", payload)
    if ct not in CHANNELS:
        raise PngError("invalid color type %d" % ct)
    if depth not in (1, 2, 4, 8, 16) or (ct == 2 or ct == 4 or ct == 6) and depth < 8 \
            or ct == 3 and depth == 16:
        raise PngError("invalid bit depth %d for color type %d" % (depth, ct))
    if w == 0 or h == 0:
        raise PngError("zero image size")
    if comp != 0 or filt != 0 or interlace not in (0, 1):
        raise PngError("unsupported compression/filter/interlace method")
    return dict(width=w, height=h, depth=depth, ct=ct, interlace=interlace)


def unfilter(raw, w, h, ch, depth):
    """Undo PNG scanline filters. Returns the concatenated unfiltered rows."""
    stride = (w * ch * depth + 7) // 8
    bpp = max(1, ch * depth // 8)
    if len(raw) != h * (stride + 1):
        raise PngError("decompressed size does not match header")
    out = bytearray()
    prev = bytearray(stride)
    pos = 0
    for _ in range(h):
        ft = raw[pos]
        cur = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += stride + 1
        if ft == 0:
            pass
        elif ft == 1:
            for i in range(bpp, stride):
                cur[i] = (cur[i] + cur[i - bpp]) & 255
        elif ft == 2:
            for i in range(stride):
                cur[i] = (cur[i] + prev[i]) & 255
        elif ft == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 255
        else:
            raise PngError("bad filter type %d" % ft)
        out += cur
        prev = cur
    return bytes(out)


def pack_rows(vals, w, h, ch, depth):
    """Unfiltered scanline bytes (one bytes object per row) for flat sample list `vals`."""
    n = w * ch
    rows = []
    for y in range(h):
        row = vals[y * n:(y + 1) * n]
        if depth == 8:
            rows.append(bytes(row))
        elif depth == 16:
            rows.append(struct.pack(">%dH" % n, *row))
        else:
            per = 8 // depth
            b = bytearray()
            for i in range(0, n, per):
                grp = row[i:i + per]
                acc = 0
                for v in grp:
                    acc = (acc << depth) | v
                acc <<= depth * (per - len(grp))
                b.append(acc)
            rows.append(bytes(b))
    return rows


def _filter_row(ft, r, prev, bpp):
    n = len(r)
    if ft == 0:
        return r
    if ft == 1:
        return bytes((r[i] - (r[i - bpp] if i >= bpp else 0)) & 255 for i in range(n))
    if ft == 2:
        return bytes((a - b) & 255 for a, b in zip(r, prev))
    if ft == 3:
        return bytes((r[i] - (((r[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 255
                     for i in range(n))
    out = bytearray(n)
    for i in range(n):
        a = r[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        p = a + b - c
        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
        out[i] = (r[i] - (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
    return bytes(out)


def filtered_z(vals, w, h, ch, depth, types):
    """zlib size (level 6) of the image re-filtered row by row with the filter types
    `types` (one per row: the file's own per-row choice) and compressed as one stream."""
    rows = pack_rows(vals, w, h, ch, depth)
    bpp = max(1, ch * depth // 8)
    out = bytearray()
    prev = bytes(len(rows[0]))
    for ft, r in zip(types, rows):
        out.append(ft)
        out += _filter_row(ft, r, prev, bpp)
        prev = r
    return len(zlib.compress(bytes(out), 6))


def _interleave(planes):
    m = len(planes)
    out = [0] * (len(planes[0]) * m)
    for k, p in enumerate(planes):
        out[k::m] = p
    return out


DEFAULT_MAX_PIXELS = 4000000


class Audit:
    def __init__(self, data, max_pixels=DEFAULT_MAX_PIXELS):
        self.max_pixels = max_pixels
        self.size = len(data)
        self.chunks = parse_chunks(data)
        self.ihdr = parse_ihdr(self.chunks[0][1])
        self.pixel_note = None
        self.found = {}      # cause -> bool
        self.saving = {}     # cause -> estimated bytes (>=0)
        self.pixel_total = 0
        self.pixel_choice = "none"
        self.ancillary = [(t, len(p) + 12) for t, p in self.chunks if t[0].islower()]
        self._analyse()

    def _analyse(self):
        ih = self.ihdr
        w, h, depth, ct = ih["width"], ih["height"], ih["depth"], ih["ct"]
        meta = sum(s for t, s in self.ancillary if t in METADATA)
        self.found["ancillary_metadata"] = meta > 0
        self.saving["ancillary_metadata"] = meta
        for c, _ in CAUSES[:4]:
            self.found[c] = False
            self.saving[c] = 0
        if ct == 3:
            self.pixel_note = "palette image: pixel causes not analysed"
            return
        if ih["interlace"]:
            self.pixel_note = "interlaced image: pixel causes not analysed"
            return
        if depth < 8:
            self.pixel_note = "bit depth below 8: pixel causes not analysed"
            return
        if w * h > self.max_pixels:
            self.pixel_note = ("%d x %d = %d pixels is above --max-pixels %d: pixel causes "
                               "skipped (chunk causes still reported)"
                               % (w, h, w * h, self.max_pixels))
            return
        try:
            comp = b"".join(p for t, p in self.chunks if t == "IDAT")
            ch = CHANNELS[ct]
            # Exact size a non-interlaced image must inflate to; anything bigger is rejected.
            limit = h * ((w * ch * depth + 7) // 8 + 1)
            d = zlib.decompressobj()
            raw = d.decompress(comp, limit + 1)
        except zlib.error as e:
            raise PngError("IDAT does not decompress (%s)" % e)
        except OverflowError:
            raise PngError("image dimensions are too large to analyse")
        if len(raw) > limit or d.unconsumed_tail:
            raise PngError("IDAT inflates past the %d bytes the header allows" % limit)
        flat = unfilter(raw, w, h, ch, depth)
        S = list(flat) if depth == 8 else list(struct.unpack(">%dH" % (len(flat) // 2), flat))
        orig_z = len(comp)
        stride = (w * ch * depth + 7) // 8
        used = [raw[y * (stride + 1)] for y in range(h)]   # the file's own filter per row
        planes = [S[k::ch] for k in range(ch)]
        top = 255 if depth == 8 else 65535
        has_alpha = ct in (4, 6)
        color = ct in (2, 6)

        def est(new_planes, nch, ndepth, extra=0):
            # Same per-row filters and level 6, compared with the real IDAT size (no scaling).
            nz = filtered_z(_interleave(new_planes), w, h, nch, ndepth, used)
            return max(0, orig_z - nz - extra)

        low16 = depth == 16 and all((v >> 8) == (v & 255) for v in S)
        base, bdepth = planes, depth
        if low16:
            base, bdepth = [[v & 255 for v in p] for p in planes], 8
            self.found["sixteen_bit_low_precision"] = True
            self.saving["sixteen_bit_low_precision"] = est(base, ch, 8)
        btop = 255 if bdepth == 8 else 65535
        drop_alpha = has_alpha and all(v == top for v in planes[-1])
        gray = color and planes[0] == planes[1] == planes[2]
        if drop_alpha:
            self.found["unused_alpha"] = True
            keep = base[:-1]
            self.saving["unused_alpha"] = est(keep, ch - 1, bdepth)
        if gray:
            self.found["gray_as_rgb"] = True
            keep = [base[0]] + ([base[3]] if has_alpha else [])
            self.saving["gray_as_rgb"] = est(keep, len(keep), bdepth)
        cands = []
        if low16 or drop_alpha or gray:
            cur = base
            if gray:
                cur = [cur[0]] + ([cur[3]] if has_alpha else [])
                if drop_alpha:
                    cur = cur[:1]
            elif drop_alpha:
                cur = cur[:-1]
            cands.append(("reduced format", est(cur, len(cur), bdepth)))
        if color and bdepth == 8:
            pix = list(zip(*base))
            uniq = {}
            for p in pix:
                if p not in uniq:
                    uniq[p] = len(uniq)
                    if len(uniq) > 256:
                        break
            if len(uniq) <= 256:
                n = len(uniq)
                pd = 1 if n <= 2 else 2 if n <= 4 else 4 if n <= 16 else 8
                # Index order changes how well the data compresses: try first-appearance order
                # and sorted-color order, as encoders do, and keep the smaller.
                order = {p: i for i, p in enumerate(sorted(uniq))}
                idx_sets = [[uniq[p] for p in pix], [order[p] for p in pix]]
                extra = 12 + 3 * n
                if has_alpha and any(p[3] != 255 for p in uniq):
                    extra += 12 + n
                # an existing PLTE/tRNS/bKGD-free truecolor file has none of these
                self.saving["palette_fit"] = max(est([ix], 1, pd, extra) for ix in idx_sets)
                self.found["palette_fit"] = self.saving["palette_fit"] > 0
                if self.found["palette_fit"]:
                    cands.append(("palette, %d-bit indices" % pd, self.saving["palette_fit"]))
        if cands:
            self.pixel_choice, self.pixel_total = max(cands, key=lambda c: c[1])

    def total(self):
        return self.pixel_total + self.saving["ancillary_metadata"]


def describe(path, a):
    ih = a.ihdr
    lines = ["%s: %d bytes, %dx%d, bit depth %d, color type %d (%s)%s" % (
        esc(path), a.size, ih["width"], ih["height"], ih["depth"], ih["ct"],
        COLOR_NAMES[ih["ct"]], ", interlaced" if ih["interlace"] else "")]
    if a.ancillary:
        lines.append("  ancillary chunks (bytes on disk incl. 12 bytes framing):")
        for t, s in a.ancillary:
            tag = "" if t in METADATA else "  (not counted)"
            lines.append("    %-5s %8d%s" % (t, s, tag))
    else:
        lines.append("  ancillary chunks: none")
    if a.pixel_note:
        lines.append("  note: " + a.pixel_note)
    lines.append("  %-27s %-6s %s" % ("cause", "found", "est. savings (bytes)"))
    for c, label in CAUSES:
        lines.append("  %-27s %-6s %8d  %s" % (c, "yes" if a.found[c] else "no", a.saving[c], label))
    lines.append("  %-27s %-6s %8d  (%s)" % ("pixel causes combined", "",
                                            a.pixel_total, a.pixel_choice))
    lines.append("  %-27s %-6s %8d" % ("TOTAL (combined+metadata)", "", a.total()))
    return lines


class _Parser(argparse.ArgumentParser):
    """ArgumentParser whose usage errors print the message through esc(), so an odd
    command-line argument cannot put raw control characters on stderr."""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "%s: error: %s\n" % (self.prog, esc(message)))


def main(argv=None):
    ap = _Parser(
        prog="pngdiet.py",
        description="Report estimated byte savings for PNG files. Never rewrites anything.")
    ap.add_argument("files", nargs="+", help="PNG files to audit")
    ap.add_argument("--budget", type=int, metavar="BYTES",
                    help="exit 1 if total estimated savings exceed BYTES")
    ap.add_argument("--max-pixels", type=int, metavar="N", default=DEFAULT_MAX_PIXELS,
                    help="skip pixel-based causes for images with width*height above N "
                         "(default %d; about 180 bytes of memory per pixel)" % DEFAULT_MAX_PIXELS)
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if args.budget is not None and args.budget < 0:
        print("error: --budget must be >= 0", file=sys.stderr)
        return 2
    if args.max_pixels < 0:
        print("error: --max-pixels must be >= 0", file=sys.stderr)
        return 2
    grand = 0
    bad = False
    for path in args.files:
        try:
            with open(path, "rb") as f:
                data = f.read()
            a = Audit(data, args.max_pixels)
        except (OSError, PngError) as e:
            print(esc("error: %s: %s" % (path, e)), file=sys.stderr)
            bad = True
            continue
        print("\n".join(describe(path, a)))
        grand += a.total()
    if bad:
        return 2
    print("total estimated savings: %d bytes" % grand)
    if args.budget is not None and grand > args.budget:
        print("over budget: %d > %d" % (grand, args.budget))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
