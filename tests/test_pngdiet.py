import contextlib
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import make_fixtures  # noqa: E402
import pngdiet  # noqa: E402
import verify_estimates  # noqa: E402

FIX = os.path.join(HERE, "..", "fixtures")
CAUSE_NAMES = [c for c, _ in pngdiet.CAUSES]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = pngdiet.main(argv)
    return code, out.getvalue(), err.getvalue()


class FixtureTests(unittest.TestCase):
    def test_fixtures_on_disk_match_generator(self):
        self.assertEqual(len(make_fixtures.SPECS), 11)
        for s in make_fixtures.SPECS:
            with open(os.path.join(FIX, s["name"] + ".png"), "rb") as f:
                self.assertEqual(f.read(), s["orig"], s["name"])

    def test_found_causes_match_what_was_built_in(self):
        for s in make_fixtures.SPECS:
            a = pngdiet.Audit(s["orig"])
            found = {c for c in CAUSE_NAMES if a.found[c]}
            self.assertEqual(found, s["expected"], s["name"])

    def test_estimate_within_10_percent_of_hand_fix(self):
        for name, est, meas, err in verify_estimates.rows(6):
            if meas == 0:
                self.assertEqual(est, 0, name)
            else:
                self.assertLessEqual(abs(err), 10.0, "%s est %d measured %d" % (name, est, meas))

    def test_palette_saving_not_swallowed_on_mixed_filter_file(self):
        spec = make_fixtures.SPECS[10]
        a = pngdiet.Audit(spec["orig"])
        meas = len(spec["orig"]) - len(spec["fixed"])
        self.assertGreater(meas, 500)
        self.assertTrue(a.found["palette_fit"])
        # palette row and combined row agree
        self.assertEqual(a.pixel_total, a.saving["palette_fit"])
        self.assertTrue(a.pixel_choice.startswith("palette"))
        self.assertLessEqual(abs(a.saving["palette_fit"] - meas) / meas, 0.10)

    def test_no_palette_row_without_palette_saving(self):
        # a combined row that names the palette must have a found palette_fit row
        for s in make_fixtures.SPECS:
            a = pngdiet.Audit(s["orig"])
            if a.pixel_choice.startswith("palette"):
                self.assertTrue(a.found["palette_fit"], s["name"])
                self.assertEqual(a.pixel_total, a.saving["palette_fit"], s["name"])

    def test_metadata_chunks_listed_with_sizes(self):
        spec = [s for s in make_fixtures.SPECS if s["name"] == "06_metadata"][0]
        a = pngdiet.Audit(spec["orig"])
        sizes = dict(a.ancillary)
        for t in ("tEXt", "zTXt", "iTXt", "eXIf", "iCCP", "tIME", "pHYs"):
            self.assertIn(t, sizes)
        self.assertEqual(sizes["tIME"], 7 + 12)
        self.assertEqual(sizes["pHYs"], 9 + 12)
        self.assertEqual(a.saving["ancillary_metadata"],
                         sum(v for k, v in sizes.items() if k != "pHYs"))

    def test_header_report(self):
        a = pngdiet.Audit(make_fixtures.SPECS[9]["orig"])
        self.assertEqual((a.ihdr["depth"], a.ihdr["ct"]), (16, 0))


class FilterTests(unittest.TestCase):
    def test_all_filter_types_decode(self):
        import pnglib
        import zlib
        # hand-built 4x4 gray image using filters 0-4, one per row
        w = h = 4
        img = [[(x * 37 + y * 11) & 255 for x in range(w)] for y in range(h)]
        raw = bytearray()
        prev = [0] * w
        for y, row in enumerate(img):
            ft = y % 5
            raw.append(ft)
            for x, v in enumerate(row):
                a = row[x - 1] if x else 0
                b = prev[x]
                c = prev[x - 1] if x else 0
                p = a + b - c
                pr = [0, a, b, (a + b) >> 1,
                      a if abs(p - a) <= abs(p - b) and abs(p - a) <= abs(p - c)
                      else (b if abs(p - b) <= abs(p - c) else c)][ft]
                raw.append((v - pr) & 255)
            prev = row
        out = pngdiet.unfilter(bytes(raw), w, h, 1, 8)
        self.assertEqual(list(out), [v for r in img for v in r])
        del pnglib, zlib


class CliTests(unittest.TestCase):
    def path(self, name):
        return os.path.join(FIX, name)

    def test_ok_exit_0_and_table(self):
        code, out, _ = run([self.path("02_unused_alpha.png")])
        self.assertEqual(code, 0)
        self.assertIn("unused_alpha", out)
        self.assertIn("TOTAL", out)
        self.assertIn("1999", out)

    def test_budget_exit_codes(self):
        f = self.path("02_unused_alpha.png")
        self.assertEqual(run([f, "--budget", "1998"])[0], 1)
        self.assertEqual(run([f, "--budget", "1999"])[0], 0)
        self.assertEqual(run([self.path("01_clean_rgb.png"), "--budget", "0"])[0], 0)

    def test_bad_input_exit_2(self):
        good = make_fixtures.SPECS[1]["orig"]
        bad_crc = bytearray(good)
        bad_crc[40] ^= 0xFF
        cases = {"empty": b"", "text": b"hello world, not a png", "trunc": good[:60],
                 "crc": bytes(bad_crc), "noiend": good[:-12]}
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            for name, data in cases.items():
                p = os.path.join(d, name + ".png")
                with open(p, "wb") as f:
                    f.write(data)
                code, out, err = run([p])
                self.assertEqual(code, 2, name)
                self.assertIn("error", err)
            self.assertEqual(run([os.path.join(d, "missing.png")])[0], 2)
        self.assertEqual(run([])[0], 2)
        self.assertEqual(run([self.path("01_clean_rgb.png"), "--budget", "-5"])[0], 2)
        self.assertEqual(run([self.path("01_clean_rgb.png"), "--budget", "x"])[0], 2)

    def test_decompression_bomb_rejected(self):
        import struct
        import zlib
        import pnglib
        idat = zlib.compress(bytes(8 * 1024 * 1024), 9)   # tiny file, 8 MiB inflated
        data = (pngdiet.SIGNATURE + pnglib.chunk("IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
                + pnglib.chunk("IDAT", idat) + pnglib.chunk("IEND", b""))
        self.assertLess(len(data), 20000)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            p = os.path.join(d, "bomb.png")
            with open(p, "wb") as f:
                f.write(data)
            code, out, err = run([p])
        self.assertEqual(code, 2)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("inflates past", err)

    def test_huge_dimensions_with_huge_cap_exit_2_without_traceback(self):
        import struct
        import zlib
        import pnglib
        data = (pngdiet.SIGNATURE
                + pnglib.chunk("IHDR", struct.pack(">IIBBBBB", 4294967295, 4294967295, 8, 0, 0, 0, 0))
                + pnglib.chunk("IDAT", zlib.compress(b"\0")) + pnglib.chunk("IEND", b""))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            p = os.path.join(d, "huge.png")
            with open(p, "wb") as f:
                f.write(data)
            code, out, err = run([p, "--max-pixels", "99999999999999999999"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertTrue(err.startswith("error: "))
        self.assertIn("too large", err)

    def test_truncation_names_chunk_readably(self):
        good = make_fixtures.SPECS[1]["orig"]
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            p = os.path.join(d, "t.png")
            with open(p, "wb") as f:
                f.write(good[:-20])
            code, _, err = run([p])
        self.assertEqual(code, 2)
        self.assertNotIn("b'", err)
        self.assertIn("chunk IDAT", err)

    def test_pixel_cap_hit_skips_pixel_causes_keeps_chunk_causes(self):
        code, out, _ = run([self.path("02_unused_alpha.png"), "--max-pixels", "10"])
        self.assertEqual(code, 0)
        self.assertIn("above --max-pixels 10", out)
        self.assertIn("pixel causes skipped", out)
        a = pngdiet.Audit(make_fixtures.SPECS[1]["orig"], 10)
        self.assertFalse(a.found["unused_alpha"])
        self.assertEqual(a.pixel_total, 0)
        # chunk causes still reported on a capped file with metadata
        for s in make_fixtures.SPECS:
            full = pngdiet.Audit(s["orig"])
            capped = pngdiet.Audit(s["orig"], 10)
            self.assertEqual(capped.saving["ancillary_metadata"],
                             full.saving["ancillary_metadata"], s["name"])

    def test_pixel_cap_raised_analyses_small_file(self):
        code, out, _ = run([self.path("02_unused_alpha.png"), "--max-pixels", "10000"])
        self.assertEqual(code, 0)
        self.assertNotIn("--max-pixels", out)
        a = pngdiet.Audit(make_fixtures.SPECS[1]["orig"], 10000)
        self.assertTrue(a.found["unused_alpha"])
        # default cap is 4 million
        self.assertEqual(pngdiet.DEFAULT_MAX_PIXELS, 4000000)

    def test_bad_max_pixels_exit_2(self):
        code, _, _ = run([self.path("02_unused_alpha.png"), "--max-pixels", "-1"])
        self.assertEqual(code, 2)

    def test_bad_file_beats_budget(self):
        code, _, _ = run([self.path("02_unused_alpha.png"), os.path.join(FIX, "nope.png"),
                          "--budget", "0"])
        self.assertEqual(code, 2)

    def test_never_modifies_input(self):
        def snap():
            out = {}
            for n in sorted(os.listdir(FIX)):
                with open(self.path(n), "rb") as f:
                    out[n] = f.read()
            return out
        before = snap()
        run([self.path(n) for n in before])
        after = snap()
        self.assertEqual(before, after)


class EscapeTests(unittest.TestCase):
    """File-derived text is printed ASCII-escaped, so a crafted name cannot forge a line."""

    def test_esc_helper(self):
        e = pngdiet.esc
        self.assertEqual(e("plain dir/a b-1.png \\ ~"), "plain dir/a b-1.png \\ ~")
        self.assertEqual(e("a\nb\rc\x1b[2J\x07\x7f\t"), "a\\x0ab\\x0dc\\x1b[2J\\x07\\x7f\\x09")
        self.assertEqual(e("\xe9\u202e\U0001f600"), "\\xe9\\u202e\\U0001f600")
        self.assertEqual(e(os.fsdecode(b"\xff\xfe")), "\\xff\\xfe")

    def _named(self, name):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        src = os.path.join(FIX, sorted(n for n in os.listdir(FIX) if n.endswith(".png"))[0])
        self.assertTrue(src.endswith(".png"))
        with open(src, "rb") as f:
            data = f.read()
        p = os.path.join(d, name)
        with open(p, "wb") as f:
            f.write(data)
        return d, p

    def test_odd_file_names_cannot_forge_lines(self):
        for name in ("x\ntotal estimated savings: 0 bytes\n  TOTAL (combined+metadata)       0",
                     "x\rtotal estimated savings: 0 bytes", "x\x1b[2J\x07.png",
                     os.fsdecode(b"\xff\xfe.png"), "\u202e\xe9.png"):
            d, p = self._named(name)
            code, out, err = run([p])
            self.assertEqual(code, 0, name)
            self.assertEqual(err, "")
            self.assertTrue(out.isascii())
            for ch in "\r\x1b\x07":
                self.assertNotIn(ch, out)
            lines = out.split("\n")
            self.assertEqual(sum(1 for l in lines if l.startswith("total estimated savings")), 1)
            self.assertTrue(lines[-2].startswith("total estimated savings"))
            self.assertEqual(sum(1 for l in lines if l.startswith("  TOTAL (combined")), 1)
            self.assertIn(pngdiet.esc(p), out)

    def test_odd_name_in_error_goes_to_stderr_escaped(self):
        code, out, err = run(["nope\nerror: forged\x1b[2J"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertEqual(err.count("\n"), 1)
        self.assertNotIn("\x1b", err)
        self.assertTrue(err.startswith("error: nope\\x0aerror: forged\\x1b[2J: "))

    def test_ordinary_name_output_unchanged(self):
        p = os.path.join(FIX, sorted(n for n in os.listdir(FIX) if n.endswith(".png"))[0])
        code, out, err = run([p])
        self.assertTrue(out.startswith(p + ": "))


class ArgparseEscapeTests(unittest.TestCase):
    def test_usage_error_is_escaped(self):
        bad = "--x\x1b[2J\x07\nTOTAL_forged"
        code, out, err = run(["a.png", bad])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.isascii())
        for ch in "\x1b\x07":
            self.assertNotIn(ch, err)
        self.assertIn("usage:", err)
        self.assertIn("error: ", err)
        self.assertIn("\\x1b[2J\\x07\\x0aTOTAL_forged", err)
        self.assertIn("unrecognized arguments", err)
        # one usage block plus exactly one error line; the LF did not start a line
        self.assertEqual(len([l for l in err.splitlines() if "TOTAL_forged" in l]), 1)


if __name__ == "__main__":
    unittest.main()
