#!/usr/bin/env python3
"""Print estimate vs measured saving per fixture (measured = original size - hand-fixed size)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import make_fixtures  # noqa: E402
import pngdiet  # noqa: E402


def rows(level=6):
    out = []
    for s in make_fixtures.build(level):
        a = pngdiet.Audit(s["orig"])
        est = a.total()
        meas = len(s["orig"]) - len(s["fixed"])
        err = None if meas == 0 else (est - meas) / meas * 100.0
        out.append((s["name"], est, meas, err))
    return out


if __name__ == "__main__":
    for level in (6, 1, 9):
        print("zlib level used by the fixtures and the by-hand fixes: %d" % level)
        print("%-24s %9s %9s %8s" % ("fixture", "estimate", "measured", "error%"))
        for n, e, m, err in rows(level):
            print("%-24s %9d %9d %8s" % (n, e, m, "n/a" if err is None else "%.1f" % err))
        print()
