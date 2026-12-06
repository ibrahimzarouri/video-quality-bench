#!/usr/bin/env python3
"""Validate vqb against ffmpeg's psnr and ssim filters, frame by frame.

Example:
    python scripts/compare_ffmpeg.py --ref data/ref.yuv --dist data/dist.yuv --width 1280 --height 720
"""

from __future__ import annotations

import argparse
import math
import sys
import tempfile
from pathlib import Path

from run_benchmark import find_vqb, parse_vqb_csv, run


def parse_stats(text: str) -> list[dict[str, float]]:
    """Parse an ffmpeg psnr/ssim stats_file. Each line looks like
    'n:1 mse_avg:4.03 ... psnr_y:41.45 ...' or 'n:1 Y:0.98 U:0.97 V:0.97 All:0.98 (17.2)'.
    """
    rows = []
    for line in text.splitlines():
        fields = {}
        for token in line.split():
            key, sep, value = token.partition(":")
            if not sep:
                continue
            try:
                fields[key] = float(value)   # also parses "inf"
            except ValueError:
                pass
        if fields:
            rows.append(fields)
    return rows


def ffmpeg_stats(filter_name: str, ref: Path, dist: Path, width: int, height: int) -> list[dict]:
    raw = ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{width}x{height}"]
    with tempfile.TemporaryDirectory() as tmp:
        # Relative stats_file name: a Windows drive letter would break filter parsing.
        run(["ffmpeg", "-hide_banner", "-loglevel", "error",
             *raw, "-i", str(dist.resolve()), *raw, "-i", str(ref.resolve()),
             "-lavfi", f"[0:v][1:v]{filter_name}=stats_file=stats.log", "-f", "null", "-"],
            cwd=Path(tmp))
        return parse_stats((Path(tmp) / "stats.log").read_text())


def compare(ours: list[float], theirs: list[float]) -> dict[str, float]:
    """Mean of both series, mean signed difference and max absolute difference.
    Frames where either value is infinite (identical frames) are skipped."""
    pairs = [(a, b) for a, b in zip(ours, theirs) if math.isfinite(a) and math.isfinite(b)]
    diffs = [a - b for a, b in pairs]
    return {
        "frames": len(pairs),
        "ours": sum(a for a, _ in pairs) / len(pairs),
        "ffmpeg": sum(b for _, b in pairs) / len(pairs),
        "mean_diff": sum(diffs) / len(diffs),
        "max_abs_diff": max(abs(d) for d in diffs),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ref", type=Path, required=True)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--vqb", type=Path, default=None)
    args = parser.parse_args()

    vqb = args.vqb or find_vqb()
    ours = parse_vqb_csv(run([str(vqb), "--ref", str(args.ref), "--dist", str(args.dist),
                              "--width", str(args.width), "--height", str(args.height)]).stdout)
    psnr = ffmpeg_stats("psnr", args.ref, args.dist, args.width, args.height)
    ssim = ffmpeg_stats("ssim", args.ref, args.dist, args.width, args.height)
    if not (len(ours) == len(psnr) == len(ssim)):
        print(f"warning: frame counts differ: vqb {len(ours)}, psnr {len(psnr)}, ssim {len(ssim)}",
              file=sys.stderr)

    checks = [
        ("PSNR-Y (dB)", "psnr_y", psnr, "psnr_y"),
        ("PSNR-U (dB)", "psnr_u", psnr, "psnr_u"),
        ("PSNR-V (dB)", "psnr_v", psnr, "psnr_v"),
        ("SSIM-Y", "ssim_y", ssim, "Y"),
    ]
    print(f"{len(ours)} frames, {args.width}x{args.height}\n")
    print("| Metric | vqb mean | ffmpeg mean | mean diff | max abs diff |")
    print("|---|---|---|---|---|")
    for label, our_key, stats, their_key in checks:
        c = compare([r[our_key] for r in ours], [r[their_key] for r in stats])
        digits = 6 if label.startswith("SSIM") else 4
        print(f"| {label} | {c['ours']:.{digits}f} | {c['ffmpeg']:.{digits}f} | "
              f"{c['mean_diff']:+.{digits}f} | {c['max_abs_diff']:.{digits}f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
