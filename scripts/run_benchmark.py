#!/usr/bin/env python3
"""HEVC vs AV1 benchmark.

For every input clip, codec and quality level:
  1. encode the clip with ffmpeg and time it,
  2. measure the bitrate of the encoded video stream,
  3. decode back to raw YUV and run `vqb` for PSNR-Y and SSIM-Y,
  4. run VMAF through ffmpeg's libvmaf filter,
and write everything to results/results.csv.

Example:
    python scripts/run_benchmark.py --input data/foreman_cif.y4m
    python scripts/run_benchmark.py --input data/a.y4m data/b.y4m --codecs x265 svtav1 hevc_nvenc
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Encoder settings. "{q}" is replaced by the quality level (CRF, or CQ for NVENC).
CODECS: dict[str, dict] = {
    "x265": {
        "ext": ".mp4",
        "levels": [22, 27, 32, 37],
        "args": ["-c:v", "libx265", "-preset", "medium", "-crf", "{q}",
                 "-x265-params", "log-level=error"],
    },
    # SVT-AV1's CRF scale (1-63) is not the same as x265's (0-51). These levels
    # give roughly the same bitrate range as x265 CRF 22-37 on the test clips,
    # so the two RD curves overlap and BD-rate can be computed.
    "svtav1": {
        "ext": ".mkv",
        "levels": [30, 40, 50, 60],
        "args": ["-c:v", "libsvtav1", "-preset", "8", "-crf", "{q}"],
    },
    # NVIDIA hardware encoders (constant-quality VBR, no bitrate cap).
    "hevc_nvenc": {
        "ext": ".mp4",
        "levels": [22, 27, 32, 37],
        "args": ["-c:v", "hevc_nvenc", "-preset", "p5", "-tune", "hq",
                 "-rc", "vbr", "-cq", "{q}", "-b:v", "0"],
    },
    "av1_nvenc": {   # RTX 40 series and newer only; not tested here (GTX 1070)
        "ext": ".mkv",
        "levels": [25, 32, 39, 46],
        "args": ["-c:v", "av1_nvenc", "-preset", "p5", "-tune", "hq",
                 "-rc", "vbr", "-cq", "{q}", "-b:v", "0"],
    },
}

RESULT_FIELDS = ["clip", "codec", "crf", "bitrate_kbps", "encode_fps", "psnr_y", "ssim_y", "vmaf"]


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    fps: Fraction
    frames: int

    @property
    def duration(self) -> float:
        return float(self.frames / self.fps)


# --------------------------------------------------------------------------
# Small pure helpers (unit-tested in tests/test_benchmark.py)
# --------------------------------------------------------------------------

def bitrate_kbps(num_bytes: int, duration_s: float) -> float:
    """Average bitrate in kbit/s."""
    if duration_s <= 0:
        raise ValueError("duration must be positive")
    return num_bytes * 8 / duration_s / 1000


def encode_fps(frames: int, seconds: float) -> float:
    """Encoding speed in frames per second."""
    if seconds <= 0:
        raise ValueError("encode time must be positive")
    return frames / seconds


def encoder_args(codec: str, level: int) -> list[str]:
    return [a.replace("{q}", str(level)) for a in CODECS[codec]["args"]]


def parse_vqb_csv(text: str) -> list[dict[str, float]]:
    """Parse vqb's per-frame CSV output."""
    rows = csv.DictReader(io.StringIO(text))
    return [{k: float(v) for k, v in row.items()} for row in rows]


def mean(values: list[float]) -> float:
    if not values:
        raise ValueError("no values")
    return sum(values) / len(values)


def parse_vmaf_json(data: dict) -> float:
    """Pooled mean VMAF from a libvmaf JSON log."""
    return float(data["pooled_metrics"]["vmaf"]["mean"])


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

def run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Run a command, raise with its stderr if it fails."""
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-8:])
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{tail}")
    return proc


def find_vqb(build_dir: Path = ROOT / "build") -> Path:
    for name in ("vqb", "vqb.exe"):
        path = build_dir / name
        if path.is_file():
            return path
    raise FileNotFoundError(f"vqb not found in {build_dir}. Build it first: cmake -S . -B build && cmake --build build")


def probe_video(path: Path) -> VideoInfo:
    """Width, height, frame rate and exact frame count (decodes the whole file)."""
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
               "-show_entries", "stream=width,height,r_frame_rate,nb_read_frames",
               "-of", "json", str(path)]).stdout
    s = json.loads(out)["streams"][0]
    return VideoInfo(int(s["width"]), int(s["height"]), Fraction(s["r_frame_rate"]),
                     int(s["nb_read_frames"]))


def video_stream_bytes(path: Path) -> int:
    """Size of the video bitstream only (sum of packet sizes), without container overhead."""
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
               "-show_entries", "packet=size", "-of", "csv=p=0", str(path)]).stdout
    return sum(int(line) for line in out.split() if line.strip())


def raw_input_args(info: VideoInfo) -> list[str]:
    return ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{info.width}x{info.height}",
            "-r", str(info.fps)]


# --------------------------------------------------------------------------
# Benchmark steps
# --------------------------------------------------------------------------

def encode(src: Path, out: Path, codec: str, level: int, ffmpeg: str = "ffmpeg") -> float:
    """Encode `src` and return the wall-clock encoding time in seconds."""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-an",
           *encoder_args(codec, level), "-pix_fmt", "yuv420p", str(out)]
    t0 = time.perf_counter()
    run(cmd)
    return time.perf_counter() - t0


def decode_to_yuv(src: Path, out_yuv: Path) -> None:
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-f", "rawvideo", "-pix_fmt", "yuv420p", str(out_yuv)])


def run_vqb(vqb: Path, ref_yuv: Path, dist_yuv: Path, info: VideoInfo) -> dict[str, float]:
    """Mean PSNR-Y and SSIM-Y over all frames, computed by our own tool."""
    out = run([str(vqb), "--ref", str(ref_yuv), "--dist", str(dist_yuv),
               "--width", str(info.width), "--height", str(info.height)]).stdout
    rows = parse_vqb_csv(out)
    if len(rows) != info.frames:
        print(f"  warning: vqb compared {len(rows)} frames, expected {info.frames}", file=sys.stderr)
    return {"psnr_y": mean([r["psnr_y"] for r in rows]),
            "ssim_y": mean([r["ssim_y"] for r in rows])}


def run_vmaf(dist_yuv: Path, ref_yuv: Path, info: VideoInfo, threads: int) -> float:
    """VMAF (default model vmaf_v0.6.1) via ffmpeg's libvmaf filter.

    Both inputs are the raw YUV files, so VMAF sees exactly the same frames as vqb.
    The log is written into a temp dir and referenced by a relative name, because
    a Windows drive letter ("C:") would break ffmpeg's filter-option parsing.
    """
    with tempfile.TemporaryDirectory() as tmp:
        lavfi = f"[0:v][1:v]libvmaf=log_fmt=json:log_path=vmaf.json:n_threads={threads}"
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             *raw_input_args(info), "-i", str(dist_yuv.resolve()),
             *raw_input_args(info), "-i", str(ref_yuv.resolve()),
             "-lavfi", lavfi, "-f", "null", "-"], cwd=Path(tmp))
        with open(Path(tmp) / "vmaf.json", encoding="utf-8") as f:
            return parse_vmaf_json(json.load(f))


def benchmark_clip(src: Path, codecs: list[str], workdir: Path, vqb: Path,
                   vmaf_threads: int, nvenc_ffmpeg: str = "ffmpeg",
                   speed_runs: int = 1) -> list[dict]:
    clip = src.stem
    info = probe_video(src)
    print(f"{clip}: {info.width}x{info.height}, {info.frames} frames @ {float(info.fps):.2f} fps",
          flush=True)

    clip_dir = workdir / clip
    clip_dir.mkdir(parents=True, exist_ok=True)
    ref_yuv = clip_dir / "ref.yuv"
    if not ref_yuv.exists():
        decode_to_yuv(src, ref_yuv)

    rows = []
    for codec in codecs:
        for level in CODECS[codec]["levels"]:
            out = clip_dir / f"{codec}_q{level}{CODECS[codec]['ext']}"
            dist_yuv = clip_dir / f"{codec}_q{level}.yuv"
            ffmpeg = nvenc_ffmpeg if codec.endswith("_nvenc") else "ffmpeg"
            try:
                # Encoding time is noisy, so encode `speed_runs` times and keep the median.
                seconds = statistics.median(encode(src, out, codec, level, ffmpeg)
                                            for _ in range(speed_runs))
            except RuntimeError as e:
                print(f"  {codec}: encoding failed, skipping this codec\n{e}", file=sys.stderr)
                break

            decode_to_yuv(out, dist_yuv)
            quality = run_vqb(vqb, ref_yuv, dist_yuv, info)
            vmaf = run_vmaf(dist_yuv, ref_yuv, info, vmaf_threads)
            dist_yuv.unlink()   # raw files are large, keep only the encoded stream

            row = {
                "clip": clip,
                "codec": codec,
                "crf": level,
                "bitrate_kbps": round(bitrate_kbps(video_stream_bytes(out), info.duration), 2),
                "encode_fps": round(encode_fps(info.frames, seconds), 2),
                "psnr_y": round(quality["psnr_y"], 4),
                "ssim_y": round(quality["ssim_y"], 6),
                "vmaf": round(vmaf, 4),
            }
            rows.append(row)
            print(f"  {codec:<10} q={level:<3} {row['bitrate_kbps']:>9.1f} kbps "
                  f"{row['encode_fps']:>7.1f} fps  PSNR-Y {row['psnr_y']:.2f}  "
                  f"SSIM-Y {row['ssim_y']:.4f}  VMAF {row['vmaf']:.2f}", flush=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--input", nargs="+", type=Path, default=[ROOT / "data" / "foreman_cif.y4m"],
                        help="reference clip(s), e.g. .y4m files")
    parser.add_argument("--codecs", nargs="+", default=["x265", "svtav1"], choices=list(CODECS))
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "results.csv")
    parser.add_argument("--workdir", type=Path, default=ROOT / "data" / "bench",
                        help="where encoded files and raw YUV go (large)")
    parser.add_argument("--vqb", type=Path, default=None, help="path to vqb (default: build/vqb)")
    parser.add_argument("--vmaf-threads", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--nvenc-ffmpeg", default="ffmpeg",
                        help="ffmpeg binary used for *_nvenc encodes only. Useful when the "
                             "main ffmpeg needs a newer NVIDIA driver than the GPU supports.")
    parser.add_argument("--speed-runs", type=int, default=1,
                        help="encode each point N times and report the median speed")
    args = parser.parse_args()

    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            print(f"error: {tool} not found on PATH", file=sys.stderr)
            return 1
    vqb = args.vqb or find_vqb()

    rows = []
    for src in args.input:
        rows += benchmark_clip(src, args.codecs, args.workdir, vqb, args.vmaf_threads,
                               args.nvenc_ffmpeg, args.speed_runs)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} rows to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
