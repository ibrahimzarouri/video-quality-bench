#!/usr/bin/env python3
"""Plot rate-distortion curves and encoding speed from results/results.csv.

Writes:
    results/rd_vmaf.png   bitrate vs VMAF, one line per codec, one panel per clip
    results/rd_psnr.png   bitrate vs PSNR-Y
    results/speed.png     mean encoding speed (fps) per codec

Example:
    python scripts/plot_rd.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# Fixed color and marker per codec, so a codec looks the same in every chart.
# Colors are the first slots of a colorblind-checked categorical palette;
# the marker shape is a second cue that does not depend on color.
CODEC_STYLE = {
    "x265":       {"label": "HEVC (x265, medium)", "short": "x265",
                   "tick": "HEVC\nx265 medium", "color": "#257de0", "marker": "o"},
    "svtav1":     {"label": "AV1 (SVT-AV1, preset 8)", "short": "SVT-AV1",
                   "tick": "AV1\nSVT-AV1 preset 8", "color": "#f47230", "marker": "s"},
    "hevc_nvenc": {"label": "HEVC (NVENC, p5)", "short": "NVENC HEVC",
                   "tick": "HEVC\nNVENC p5", "color": "#00b894", "marker": "^"},
    "av1_nvenc":  {"label": "AV1 (NVENC, p5)", "short": "NVENC AV1",
                   "tick": "AV1\nNVENC p5", "color": "#6a4ce2", "marker": "D"},
}
TEXT = "#191919"
TEXT_MUTED = "#666666"
GRID = "#e6e6e6"


def style(codec: str) -> dict:
    return CODEC_STYLE.get(codec, {"label": codec, "short": codec, "tick": codec,
                                   "color": "#666666", "marker": "o"})


def setup_axes(ax) -> None:
    ax.grid(True, which="major", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#bbbbbb")
    ax.tick_params(colors=TEXT_MUTED, labelsize=9)
    ax.xaxis.label.set_color(TEXT_MUTED)
    ax.yaxis.label.set_color(TEXT_MUTED)


def plot_rd(df: pd.DataFrame, metric: str, ylabel: str, out: Path) -> None:
    clips = list(dict.fromkeys(df["clip"]))
    fig, axes = plt.subplots(1, len(clips), figsize=(6.2 * len(clips), 4.4), squeeze=False)

    for ax, clip in zip(axes[0], clips):
        setup_axes(ax)
        for codec, g in df[df["clip"] == clip].groupby("codec", sort=False):
            g = g.sort_values("bitrate_kbps")
            s = style(codec)
            ax.plot(g.bitrate_kbps, g[metric], color=s["color"], marker=s["marker"],
                    linewidth=2, markersize=7, markeredgecolor="white", markeredgewidth=1.2,
                    label=s["label"])
            # Direct label at the lowest-bitrate point, where the curves are
            # furthest apart. Text color, not series color.
            first = g.iloc[0]
            ax.annotate(s["short"], (first.bitrate_kbps, first[metric]), xytext=(-8, 0),
                        textcoords="offset points", ha="right", va="center",
                        fontsize=9, color=TEXT)

        ax.set_xscale("log")
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        ax.xaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
        ax.set_xlabel("Bitrate (kbps, log scale)")
        ax.set_ylabel(ylabel)
        ax.set_title(clip, loc="left", fontsize=11, color=TEXT)
        ax.margins(x=0.22, y=0.08)

    axes[0][0].legend(loc="lower right", frameon=False, fontsize=9, labelcolor=TEXT)
    fig.suptitle(f"{ylabel} vs bitrate (higher and further left is better)",
                 x=0.01, ha="left", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_speed(df: pd.DataFrame, out: Path) -> None:
    """Mean encoding fps over the quality levels, one panel per clip
    (clips have very different resolutions, so they do not share an axis)."""
    clips = list(dict.fromkeys(df["clip"]))
    fig, axes = plt.subplots(1, len(clips), figsize=(4.6 * len(clips), 3.8), squeeze=False)

    for ax, clip in zip(axes[0], clips):
        setup_axes(ax)
        ax.grid(False, axis="x")
        speed = df[df["clip"] == clip].groupby("codec", sort=False).encode_fps.mean()
        x = range(len(speed))
        bars = ax.bar(x, speed.values, width=0.6,
                      color=[style(c)["color"] for c in speed.index],
                      edgecolor="white", linewidth=2)
        for bar, value in zip(bars, speed.values):
            ax.annotate(f"{value:.0f} fps", (bar.get_x() + bar.get_width() / 2, value),
                        xytext=(0, 3), textcoords="offset points", ha="center",
                        fontsize=9, color=TEXT)
        ax.set_xticks(list(x), [style(c)["tick"] for c in speed.index])
        ax.set_ylabel("Encoding speed (fps)")
        ax.set_title(clip, loc="left", fontsize=11, color=TEXT)
        ax.set_ylim(0, speed.max() * 1.18)

    fig.suptitle("Mean encoding speed over the 4 quality levels (higher is faster)",
                 x=0.01, ha="left", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig.savefig(out, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--results", type=Path, default=ROOT / "results" / "results.csv")
    parser.add_argument("--outdir", type=Path, default=ROOT / "results")
    args = parser.parse_args()

    df = pd.read_csv(args.results)
    args.outdir.mkdir(parents=True, exist_ok=True)
    plot_rd(df, "vmaf", "VMAF", args.outdir / "rd_vmaf.png")
    plot_rd(df, "psnr_y", "PSNR-Y (dB)", args.outdir / "rd_psnr.png")
    plot_speed(df, args.outdir / "speed.png")
    print(f"wrote rd_vmaf.png, rd_psnr.png and speed.png to {args.outdir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
