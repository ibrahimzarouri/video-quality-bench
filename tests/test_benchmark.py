"""Tests for the Python scripts. Run from the repo root with: pytest"""

import math
import subprocess
from fractions import Fraction

import numpy as np
import pytest

import bd_rate
import compare_ffmpeg
import run_benchmark as rb


# --------------------------------------------------------------------------
# run_benchmark helpers
# --------------------------------------------------------------------------

def test_bitrate_kbps():
    # 1,000,000 bytes over 10 s = 800 kbps
    assert rb.bitrate_kbps(1_000_000, 10.0) == pytest.approx(800.0)


def test_bitrate_rejects_zero_duration():
    with pytest.raises(ValueError):
        rb.bitrate_kbps(1000, 0)


def test_encode_fps():
    assert rb.encode_fps(300, 2.0) == pytest.approx(150.0)


def test_video_info_duration():
    info = rb.VideoInfo(352, 288, Fraction(30000, 1001), 300)
    assert info.duration == pytest.approx(10.01)


def test_encoder_args_substitutes_level():
    args = rb.encoder_args("x265", 27)
    assert args[args.index("-crf") + 1] == "27"
    assert "{q}" not in " ".join(args)


def test_every_codec_has_four_levels():
    for codec, cfg in rb.CODECS.items():
        assert len(cfg["levels"]) == 4, codec
        assert any("{q}" in a for a in cfg["args"]), codec


def test_parse_vqb_csv():
    text = "frame,psnr_y,psnr_u,psnr_v,ssim_y\n0,40.0,42.0,43.0,0.98\n1,38.0,41.0,42.0,0.96\n"
    rows = rb.parse_vqb_csv(text)
    assert len(rows) == 2
    assert rows[1]["psnr_y"] == 38.0
    assert rb.mean([r["ssim_y"] for r in rows]) == pytest.approx(0.97)


def test_parse_vmaf_json():
    data = {"pooled_metrics": {"vmaf": {"min": 80.0, "mean": 93.5, "max": 99.0}}}
    assert rb.parse_vmaf_json(data) == 93.5


# --------------------------------------------------------------------------
# compare_ffmpeg parsing
# --------------------------------------------------------------------------

def test_parse_psnr_stats():
    text = ("n:1 mse_avg:4.03 mse_y:4.66 mse_u:2.78 mse_v:2.84 psnr_avg:42.08 "
            "psnr_y:41.45 psnr_u:43.69 psnr_v:43.60\n"
            "n:2 mse_avg:0.00 mse_y:0.00 mse_u:0.00 mse_v:0.00 psnr_avg:inf "
            "psnr_y:inf psnr_u:inf psnr_v:inf\n")
    rows = compare_ffmpeg.parse_stats(text)
    assert rows[0]["psnr_y"] == 41.45
    assert math.isinf(rows[1]["psnr_y"])


def test_parse_ssim_stats():
    rows = compare_ffmpeg.parse_stats("n:1 Y:0.989214 U:0.988200 V:0.987100 All:0.988500 (19.390)\n")
    assert rows[0]["Y"] == 0.989214


def test_compare_skips_infinite_frames():
    c = compare_ffmpeg.compare([100.0, 40.0], [math.inf, 39.99])
    assert c["frames"] == 1
    assert c["max_abs_diff"] == pytest.approx(0.01)


# --------------------------------------------------------------------------
# BD-rate
# --------------------------------------------------------------------------

RATES = np.array([100.0, 200.0, 400.0, 800.0])
QUALITY = np.array([30.0, 33.0, 36.0, 39.0])


def test_bd_rate_identical_curves_is_zero():
    assert bd_rate.bd_rate(RATES, QUALITY, RATES, QUALITY) == pytest.approx(0.0, abs=1e-9)


def test_bd_rate_ten_percent_fewer_bits():
    # Same quality with 10% fewer bits everywhere -> BD-rate = -10%
    assert bd_rate.bd_rate(RATES, QUALITY, 0.9 * RATES, QUALITY) == pytest.approx(-10.0)


def test_bd_rate_needs_overlap():
    with pytest.raises(ValueError):
        bd_rate.bd_rate(RATES, QUALITY, RATES, QUALITY + 20)


# --------------------------------------------------------------------------
# vqb end to end (skipped if the C++ tool is not built)
# --------------------------------------------------------------------------

def test_vqb_end_to_end(tmp_path):
    try:
        vqb = rb.find_vqb()
    except FileNotFoundError:
        pytest.skip("vqb is not built")

    w, h, frames = 64, 48, 3
    frame_size = w * h * 3 // 2
    rng = np.random.default_rng(0)
    ref = rng.integers(0, 256, frames * frame_size, dtype=np.uint8)
    dist = ref.copy()
    dist[frame_size:] ^= 1          # frames 1 and 2 differ by 1 in every sample
    (tmp_path / "ref.yuv").write_bytes(ref.tobytes())
    (tmp_path / "dist.yuv").write_bytes(dist.tobytes())

    out = subprocess.run([str(vqb), "--ref", str(tmp_path / "ref.yuv"),
                          "--dist", str(tmp_path / "dist.yuv"),
                          "--width", str(w), "--height", str(h)],
                         capture_output=True, text=True, check=True).stdout
    rows = rb.parse_vqb_csv(out)
    assert len(rows) == frames
    assert rows[0]["psnr_y"] == 100.0 and rows[0]["ssim_y"] == 1.0
    assert rows[1]["psnr_y"] == pytest.approx(48.1308, abs=1e-4)   # MSE = 1
    assert rows[1]["ssim_y"] < 1.0
