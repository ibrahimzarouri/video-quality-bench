#!/usr/bin/env python3
"""Bjontegaard delta rate (BD-rate): one number that compares two RD curves.

BD-rate is the average bitrate difference, in percent, between two codecs at
the same quality. Negative means the test codec needs fewer bits.

Example:
    python scripts/bd_rate.py                      # reads results/results.csv
    python scripts/bd_rate.py --anchor x265
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
METRICS = [("psnr_y", "PSNR-Y"), ("ssim_y", "SSIM-Y"), ("vmaf", "VMAF")]


def bd_rate(rate_ref, quality_ref, rate_test, quality_test) -> float:
    """BD-rate of `test` relative to `ref`, in percent.

    Classic method (Bjontegaard, VCEG-M33): fit log10(bitrate) as a cubic
    polynomial of quality for each curve, integrate both fits over the quality
    range the curves share, and compare the averages.
    """
    q_ref = np.asarray(quality_ref, dtype=float)
    q_test = np.asarray(quality_test, dtype=float)
    log_ref = np.log10(np.asarray(rate_ref, dtype=float))
    log_test = np.log10(np.asarray(rate_test, dtype=float))

    degree = min(3, len(q_ref) - 1, len(q_test) - 1)
    if degree < 1:
        raise ValueError("need at least two points per curve")
    fit_ref = np.polyint(np.polyfit(q_ref, log_ref, degree))
    fit_test = np.polyint(np.polyfit(q_test, log_test, degree))

    lo = max(q_ref.min(), q_test.min())
    hi = min(q_ref.max(), q_test.max())
    if hi <= lo:
        raise ValueError("the quality ranges of the two curves do not overlap")

    avg_ref = (np.polyval(fit_ref, hi) - np.polyval(fit_ref, lo)) / (hi - lo)
    avg_test = (np.polyval(fit_test, hi) - np.polyval(fit_test, lo)) / (hi - lo)
    return float((10 ** (avg_test - avg_ref) - 1) * 100)


def bd_rate_table(df: pd.DataFrame, anchor: str) -> pd.DataFrame:
    """BD-rate of every codec against `anchor`, per clip and metric."""
    rows = []
    for clip, clip_df in df.groupby("clip", sort=False):
        ref = clip_df[clip_df.codec == anchor].sort_values("bitrate_kbps")
        if ref.empty:
            continue
        for codec, test in clip_df.groupby("codec", sort=False):
            if codec == anchor:
                continue
            test = test.sort_values("bitrate_kbps")
            row = {"clip": clip, "codec": codec, "anchor": anchor}
            for col, label in METRICS:
                try:
                    row[label] = bd_rate(ref.bitrate_kbps, ref[col], test.bitrate_kbps, test[col])
                except ValueError:
                    row[label] = float("nan")
            rows.append(row)
    return pd.DataFrame(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--results", type=Path, default=ROOT / "results" / "results.csv")
    parser.add_argument("--anchor", default="x265", help="reference codec (default: x265)")
    args = parser.parse_args()

    table = bd_rate_table(pd.read_csv(args.results), args.anchor)
    if table.empty:
        print(f"no codec to compare against anchor '{args.anchor}'", file=sys.stderr)
        return 1

    labels = [label for _, label in METRICS]
    print("| Clip | Codec vs " + args.anchor + " | " + " | ".join(f"BD-rate {l}" for l in labels) + " |")
    print("|---|---|" + "---|" * len(labels))
    for _, r in table.iterrows():
        cells = " | ".join("n/a" if np.isnan(r[l]) else f"{r[l]:+.1f}%" for l in labels)
        print(f"| {r["clip"]} | {r.codec} | {cells} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
