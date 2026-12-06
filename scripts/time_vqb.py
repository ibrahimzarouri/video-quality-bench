#!/usr/bin/env python3
"""Time vqb in several build / run configurations and print a speed-up table.

Needs two builds:
    cmake -S . -B build                          && cmake --build build
    cmake -S . -B build-native -DVQB_NATIVE=ON   && cmake --build build-native

Example:
    python scripts/time_vqb.py --ref data/ref1080.yuv --dist data/dist1080.yuv \
        --width 1920 --height 1080 --repeat 5
"""

from __future__ import annotations

import argparse
import re
import statistics
import subprocess
import sys
from pathlib import Path

from run_benchmark import ROOT, find_vqb

# (label, build directory, extra vqb arguments)
VARIANTS = [
    ("-O2, reference SSIM, 1 thread", "build", ["--ssim", "ref", "--threads", "1"]),
    ("-O2, fast SSIM (4x4 block reuse), 1 thread", "build", ["--threads", "1"]),
    ("-O3 -march=native, reference SSIM, 1 thread", "build-native", ["--ssim", "ref", "--threads", "1"]),
    ("-O3 -march=native, fast SSIM, 1 thread", "build-native", ["--threads", "1"]),
    ("-O3 -march=native, fast SSIM, 6 threads", "build-native", ["--threads", "6"]),
    ("-O3 -march=native, fast SSIM, 12 threads", "build-native", ["--threads", "12"]),
]

TIMING_RE = re.compile(r"timing: total=([\d.]+)s read=([\d.]+)s metrics=([\d.]+)s")


def time_once(vqb: Path, base_args: list[str], extra: list[str]) -> tuple[float, float, float]:
    proc = subprocess.run([str(vqb), *base_args, *extra, "--summary"],
                          capture_output=True, text=True, check=True)
    m = TIMING_RE.search(proc.stderr)
    if not m:
        raise RuntimeError(f"no timing line in vqb output:\n{proc.stderr}")
    total, read, metrics = map(float, m.groups())
    return total, read, metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ref", required=True)
    parser.add_argument("--dist", required=True)
    parser.add_argument("--width", required=True)
    parser.add_argument("--height", required=True)
    parser.add_argument("--repeat", type=int, default=3, help="runs per variant (median is reported)")
    args = parser.parse_args()
    base = ["--ref", args.ref, "--dist", args.dist, "--width", args.width, "--height", args.height]

    # Warm-up: get both files into the OS file cache so every variant reads from RAM.
    time_once(find_vqb(ROOT / "build"), base, ["--frames", "1000000"])

    print("| # | Variant | Total (s) | Metrics (s) | Read (s) | Speed-up |")
    print("|---|---|---|---|---|---|")
    baseline = None
    for i, (label, build, extra) in enumerate(VARIANTS, start=1):
        vqb = find_vqb(ROOT / build)
        runs = [time_once(vqb, base, extra) for _ in range(args.repeat)]
        total = statistics.median(r[0] for r in runs)
        read = statistics.median(r[1] for r in runs)
        metrics = statistics.median(r[2] for r in runs)
        baseline = baseline or total
        print(f"| {i} | {label} | {total:.2f} | {metrics:.2f} | {read:.2f} | "
              f"{baseline / total:.1f}x |", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
