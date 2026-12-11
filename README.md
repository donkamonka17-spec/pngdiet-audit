# pngdiet-audit

A read-only audit of where a PNG file's bytes go. It lists the chunks, finds
avoidable causes of size, and prints a plain table of estimated savings per cause.
It never rewrites, creates or deletes a file. One script, Python standard library only.

## Usage

    python3 pngdiet.py FILE.png [FILE2.png ...] [--budget BYTES] [--max-pixels N]

Exit codes: 0 fine; 1 the total estimated savings exceed `--budget`; 2 bad input
(not a PNG, truncated, CRC mismatch, missing IEND/IDAT, unreadable file, bad options).
A bad file wins over a budget failure.

`--max-pixels N` (default 4,000,000): an image with width*height above N skips the
pixel-based causes (alpha, gray, palette, 16-bit) and prints a note; chunk causes
(metadata) are still reported. Measured memory is about 180 bytes per pixel (a 2000x2000
image with 200 colors took 2.6 s and 720 MB peak), so for 8-bit images the default allows roughly 0.75 GB (measured 730 MB at 4M pixels). 16-bit RGBA costs more per pixel: a 2000x2000 one measured 900 MB, and 1352 MB when the 16-bit cause fires (high and low bytes equal), at the default cap.
The inflate bound comes from the header (width, height, depth), so a small file claiming
huge dimensions is not inflated beyond what the header implies; that bound can still be
large, which is what the pixel cap is for.

Example output (fixture `02_unused_alpha.png`):

    fixtures/02_unused_alpha.png: 19571 bytes, 96x64, bit depth 8, color type 6 (RGBA)
      ancillary chunks: none
      cause                       found  est. savings (bytes)
      unused_alpha                yes        1999  alpha channel all opaque
      gray_as_rgb                 no            0  gray stored as RGB
      palette_fit                 no            0  <=256 colors as truecolor
      sixteen_bit_low_precision   no            0  16-bit holding 8-bit data
      ancillary_metadata          no            0  removable metadata chunks
      pixel causes combined                  1999  (reduced format)
      TOTAL (combined+metadata)              1999
    total estimated savings: 1999 bytes

## What it reports

- Every ancillary chunk (lowercase first letter) with its size on disk (data plus 12
  bytes framing). tEXt, zTXt, iTXt, eXIf, iCCP and tIME count as removable savings;
  others (pHYs, gAMA, ...) are listed but not counted.
- Bit depth and color type.
- Causes, each estimated on its own:
  - `unused_alpha`: RGBA or gray+alpha where every alpha sample is fully opaque.
  - `gray_as_rgb`: RGB/RGBA where R=G=B for every pixel.
  - `palette_fit`: 8-bit RGB/RGBA with at most 256 distinct colors (index depth 1/2/4/8
    bits; PLTE and tRNS cost is deducted).
  - `sixteen_bit_low_precision`: 16-bit samples whose high and low bytes are equal
    (exactly 8-bit data scaled by 257).
  - `ancillary_metadata`: see above.
- The causes overlap, so the table adds a "pixel causes combined" row (the best single
  target format) and a TOTAL = combined + metadata. `--budget` compares against TOTAL,
  summed over all files.

## How the estimate works

The tool unfilters the pixels, builds the smaller representation in memory, re-applies the
file's own per-row filter choice (so mixed-filter files are compared fairly), compresses
with zlib level 6 and subtracts that from the file's real IDAT size (no scaling). For
palette_fit it tries two index orders (first appearance, sorted colors) and keeps the
better. Nothing is written.

## Reading the output

From the repo root:

    python3 pngdiet.py fixtures/02_unused_alpha.png

    fixtures/02_unused_alpha.png: 19571 bytes, 96x64, bit depth 8, color type 6 (RGBA)
      ancillary chunks: none
      cause                       found  est. savings (bytes)
      unused_alpha                yes        1999  alpha channel all opaque
      gray_as_rgb                 no            0  gray stored as RGB
      palette_fit                 no            0  <=256 colors as truecolor
      sixteen_bit_low_precision   no            0  16-bit holding 8-bit data
      ancillary_metadata          no            0  removable metadata chunks
      pixel causes combined                  1999  (reduced format)
      TOTAL (combined+metadata)              1999
    total estimated savings: 1999 bytes

- Line 1: real file size on disk, then dimensions, bit depth and color type.
- `ancillary chunks: none`: nothing removable. Otherwise each chunk is listed with its size.
- `found yes` and a number: that cause applies, with its own estimate (not added to the others).
- `pixel causes combined`: the best single reduced format, since pixel causes overlap.
- `TOTAL`: combined plus metadata; this is the number `--budget` is compared with.

With a budget (exit code 1 when TOTAL, summed over files, is above it):

    python3 pngdiet.py fixtures/06_metadata.png --budget 100; echo "exit=$?"

The last lines are `total estimated savings: 1396 bytes`, `over budget: 1396 > 100` and
`exit=1`. Here the savings are all `ancillary_metadata` (iCCP, tEXt, zTXt, iTXt, eXIf,
tIME; pHYs is listed as not counted). A budget of 1396 or more would exit 0.

Text taken from the files you scan is printed escaped so that a crafted name cannot fake an output line or drive a terminal: Control characters and non-ASCII characters in file names and error messages are shown as `\xNN` (`\uNNNN` and `\UNNNNNNNN` for higher code points); printable ASCII, including the backslash, is unchanged. Ordinary names print exactly as before; the escape is not reversible (a literal backslash is not doubled). Command-line usage errors that quote an argument go through the same escape.

### When not to trust the numbers

- Estimates assume zlib level 6; a file made at level 1 or 9 had a median error of about 34 to 38 percent on the Pillow-made set
  (see "What it does not cover" for the measurements).
- Noisy or photographic content is estimated worse than smooth or flat content.
- Files whose own per-row filters beat a single uniform filter, or the reverse, shift the error.
- Interlaced, palette and sub-8-bit sources get no pixel analysis, so a low TOTAL there means
  "not examined", not "nothing to save".
- Images above `--max-pixels` skip pixel causes; only metadata is counted.
- Stronger encoders (zopfli, oxipng) will find more (or different) savings than shown.

## What it does not cover

- Estimates are estimates, and they can be wrong; how wrong depends on the image content.
  Error is (estimate - measured) / measured, where measured is the original size minus the size
  of the same image re-encoded by hand with the fix applied, at the same zlib level.
  - The 11 synthetic fixtures (`tests/verify_estimates.py`): at level 6 every error is within
    0.1%; at level 1 up to 8.4%; at level 9 up to 11.3%. These are the best case: the fixtures
    are made by the same small encoder the tests use.
  - 76 Pillow-made 128x96 files at level 6 (alpha, gray-as-RGB, 40-color and 16-bit causes, on
    five kinds of content; savings of at least 50 bytes): median absolute error 11%, and 43 of
    the 76 were off by more than 10%. By content: smooth gradients about 0.5%, flat shapes and
    flat blocks 3-4%, noisy gradients 15%, photo-like (smooth plus slight noise) 23%. Errors on
    noisy or photo-like content were mostly under-estimates (gray -13% to -16%, 16-bit -17% to
    -29%), but dropping an unused alpha channel was over-estimated by 93% on noisy gradients
    and under-estimated by 70% on photo-like content.
  - The same files at other levels were worse: median absolute error 38% at level 1 and 34% at
    level 9, and a saving of a few bytes can be wrong by several times.
  - These Pillow-made measurements come from a one-off script that is not part of this repository,
    use one encoder and synthetic images, and were not run on real photos or screenshots. Treat
    numbers as rough guidance, not a promise: treat the byte count as an estimate.
    Metadata savings (tEXt, zTXt, iTXt, eXIf, iCCP, tIME) were exact on the metadata fixture at all three levels.
    Stronger encoders (zopfli, oxipng), interlaced files and tRNS palette targets are untested.
- Decompression is bounded: IDAT that inflates past the size the header implies is
  rejected with exit 2. Images above `--max-pixels` skip pixel causes (see Usage).
- Palette images, interlaced images and bit depths below 8 are parsed and their chunks
  listed, but pixel causes are not analysed.
- Not examined: better filter choice, stronger deflate, redundant palette entries,
  lossy quantization, trailing data after IEND, multiple IDAT chunk overhead, APNG frames.
- Alpha that is nearly but not fully opaque, and 16-bit data that is almost 8-bit, are
  not flagged (only exact matches).
- Removing iCCP can change how colors render, and eXIf can hold orientation; the tool
  counts the bytes, it does not judge whether removal is safe.
- Gray-as-RGB images with at most 256 gray levels can also match `palette_fit`, but
  `palette_fit` is reported only when it saves more than 0 bytes; the combined row
  picks the better of the two.
- Chunk CRCs are checked; ancillary chunk contents (text, profiles) are not validated.
- Python versions: the CI configuration lists Python 3.12 and 3.14 (CI has not run yet), and the tests have been run locally on 3.14 only; the lowest supported Python is untested.

## Tests

    python3 -m unittest discover
    python3 tests/make_fixtures.py     # regenerate fixtures/ (deterministic)
    python3 tests/verify_estimates.py  # estimate vs measured, at zlib levels 6, 1, 9

The 11 fixtures are generated by `tests/make_fixtures.py` with an independent tiny
encoder (`tests/pnglib.py`); each has a known cause, and a by-hand fixed twin is
re-encoded to measure the real saving.
