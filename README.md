# video-quality-bench

`vqb` is a small C/C++ command-line tool that computes PSNR and SSIM between two raw YUV 4:2:0 videos. A Python benchmark built around it compares HEVC (x265) and AV1 (SVT-AV1) on bitrate, encoding speed, PSNR, SSIM and VMAF, and draws rate-distortion curves.

The metrics are written from scratch in C (`src/metrics.c`), the command-line tool in C++17 (`src/main.cpp`). The tool was checked frame by frame against ffmpeg's `psnr` and `ssim` filters, then profiled and made 4.3x faster on 1080p input (2.2x on a single thread).

## Build and run

Requirements: CMake 3.16+, a C11/C++17 compiler (GCC or Clang), ffmpeg built with `libx265`, `libsvtav1` and `libvmaf`, and Python 3.10+. Developed and tested on Windows 11 with MinGW-w64 GCC 16.2. The code uses only standard C/C++ and OpenMP, so it should also build on Linux, but I have not tested that yet.

```bash
cmake -S . -B build
cmake --build build -j
ctest --test-dir build --output-on-failure

# a synthetic 720p test clip and a compressed copy of it
ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30 -t 5 -pix_fmt yuv420p data/ref.y4m
ffmpeg -i data/ref.y4m -f rawvideo -pix_fmt yuv420p data/ref.yuv
ffmpeg -i data/ref.y4m -c:v libx265 -crf 35 data/test.mp4
ffmpeg -i data/test.mp4 -f rawvideo -pix_fmt yuv420p data/dist.yuv

./build/vqb --ref data/ref.yuv --dist data/dist.yuv --width 1280 --height 720
```

CMake options: `-DVQB_OPENMP=OFF` (single-threaded), `-DVQB_NATIVE=ON` (`-O3 -march=native`), `-DVQB_GPROF=ON` (gprof instrumentation).

```text
frame,psnr_y,psnr_u,psnr_v,ssim_y
0,41.3012,41.5780,41.2905,0.989370
1,35.9815,38.0995,36.0119,0.974290
...
summary: frames=150 psnr_y=37.0660 psnr_u=38.2824 psnr_v=37.1272 ssim_y=0.976537
timing: total=0.195s read=0.102s metrics=0.086s fps=768.5 threads=12 ssim=fast
```

Per-frame CSV goes to stdout, the summary and timing to stderr. Options: `--frames N`, `--threads N` (OpenMP, default all cores), `--ssim fast|ref`, `--summary` (no per-frame rows).

Benchmark:

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest                               # Python unit tests (+ an end-to-end vqb test)

# test clips from https://media.xiph.org/video/derf/
curl -o data/foreman_cif.y4m        https://media.xiph.org/video/derf/y4m/foreman_cif.y4m
curl -o data/720p50_parkrun_ter.y4m https://media.xiph.org/video/derf/y4m/720p50_parkrun_ter.y4m

python scripts/run_benchmark.py --input data/foreman_cif.y4m data/720p50_parkrun_ter.y4m --speed-runs 3
python scripts/plot_rd.py            # results/rd_vmaf.png, rd_psnr.png, speed.png
python scripts/bd_rate.py            # BD-rate table, AV1 vs HEVC
```

### Layout

```text
include/metrics.h          C API: mse_plane, psnr_from_mse, ssim_plane, ssim_plane_ref
src/metrics.c              PSNR and SSIM (C11)
src/main.cpp               vqb command-line tool (C++17, optional OpenMP)
tests/test_metrics.cpp     C++ unit tests (ctest)
tests/test_benchmark.py    Python unit tests (pytest)
scripts/run_benchmark.py   encode -> decode -> vqb + VMAF -> results/results.csv
scripts/plot_rd.py         RD curves and speed chart
scripts/bd_rate.py         Bjontegaard delta rate between codecs
scripts/compare_ffmpeg.py  frame-by-frame check against ffmpeg's psnr/ssim filters
scripts/time_vqb.py        timing table for the profiling section
results/                   benchmark output (CSV and charts)
```

## How the metrics work

A YUV 4:2:0 frame is a full-resolution Y plane (`W*H` bytes) followed by U and V at half resolution in both directions (`(W/2)*(H/2)` bytes each), so one frame is `W*H*3/2` bytes.

**PSNR** per plane: `MSE = mean((a - b)^2)`, `PSNR = 10 * log10(255^2 / MSE)`. Identical planes return 100 dB instead of infinity.

**SSIM** on the Y plane: 8x8 windows placed every 4 pixels, no Gaussian weighting. For each window the code keeps five integer sums (`sum_x`, `sum_y`, `sum_xx`, `sum_yy`, `sum_xy`) and derives the means, variances and covariance from them:

```text
ssim = ((2*mu_x*mu_y + C1) * (2*cov_xy + C2)) / ((mu_x^2 + mu_y^2 + C1) * (var_x + var_y + C2))
C1 = (0.01*255)^2, C2 = (0.03*255)^2
```

The frame SSIM is the mean over all windows. There are two implementations with identical output:

- `ssim_plane_ref` sums the 64 pixels of every window. Because the windows overlap, most pixels are read four times.
- `ssim_plane` uses the fact that an 8x8 window at a 4-pixel step is exactly 2x2 blocks of 4x4. It computes each 4x4 block's sums once, keeps two rows of block sums, and builds each window from four blocks.

## Validation against ffmpeg

`scripts/compare_ffmpeg.py` runs ffmpeg's `psnr` and `ssim` filters with `stats_file` and compares them with `vqb` frame by frame.

Synthetic clip (`testsrc2`, 1280x720, 150 frames, x265 CRF 35):

| Metric | vqb mean | ffmpeg mean | mean diff | max abs diff |
|---|---|---|---|---|
| PSNR-Y (dB) | 37.0660 | 37.0659 | +0.0001 | 0.0049 |
| PSNR-U (dB) | 38.2824 | 38.2825 | -0.0001 | 0.0050 |
| PSNR-V (dB) | 37.1272 | 37.1271 | +0.0001 | 0.0049 |
| SSIM-Y | 0.976537 | 0.976426 | +0.000111 | 0.000141 |

foreman (352x288, 300 frames, x265 CRF 37):

| Metric | vqb mean | ffmpeg mean | mean diff | max abs diff |
|---|---|---|---|---|
| PSNR-Y (dB) | 29.9858 | 29.9859 | -0.0001 | 0.0050 |
| PSNR-U (dB) | 38.1011 | 38.1011 | -0.0000 | 0.0050 |
| PSNR-V (dB) | 39.1202 | 39.1202 | -0.0001 | 0.0050 |
| SSIM-Y | 0.845054 | 0.844082 | +0.000972 | 0.001153 |

**PSNR matches.** The largest difference is 0.005 dB, which is ffmpeg rounding its log to two decimals.

**SSIM is slightly higher in vqb (+0.0001 to +0.001), and the cause is known.** ffmpeg's `ssim` filter comes from x264 and uses the same window layout as vqb: 8x8 windows every 4 pixels, built from 4x4 block sums. The difference is the normalisation of the variance and covariance. vqb divides by N = 64 (population variance); ffmpeg divides by N - 1 = 63 (sample variance). Slightly larger variances make the `C2` constant relatively smaller, so ffmpeg's SSIM comes out a little lower. I checked this with a NumPy model of both formulas: with N - 1 the model matches ffmpeg to within 5e-7 on every frame of both clips, which is ffmpeg's float precision and 6-decimal log. The gap is bigger on the CRF 37 foreman encode because the contrast/structure term moves more when quality is low.

Neither implementation is the SSIM from the original paper (Wang et al., 2004), which uses an 11x11 Gaussian window with sigma 1.5. Numbers from different SSIM implementations should only be compared after checking they use the same windows and normalisation.

## Results: HEVC vs AV1

Setup: Intel Core i7-8700 (6 cores / 12 threads), Windows 11, ffmpeg 9.0.2 with x265 4.3 and SVT-AV1 4.2, VMAF model `vmaf_v0.6.1`. Encoders run with default threading.

| Encoder | Settings | Quality levels |
|---|---|---|
| HEVC: x265 | `-preset medium -crf {q}` | CRF 22, 27, 32, 37 |
| AV1: SVT-AV1 | `-preset 8 -crf {q}` | CRF 30, 40, 50, 60 |

Clips from the [Xiph test media collection](https://media.xiph.org/video/derf/): `foreman_cif` (352x288, 300 frames, 29.97 fps) and `720p50_parkrun_ter` (1280x720, 504 frames, 50 fps; dense detail and fast panning, a hard clip).

Measurement notes:

- **Bitrate** comes from the sum of the video packet sizes (`ffprobe -show_entries packet=size`), not the file size. x265 writes MP4 and SVT-AV1 writes MKV, and at 60-150 kbps the container overhead would otherwise bias the comparison.
- **Encoding speed** is frames / wall-clock time of the ffmpeg process, median of 3 runs. Single runs varied by up to 30%.
- **CRF values are not comparable between encoders.** x265 uses 0-51, SVT-AV1 1-63. The AV1 levels were chosen so both encoders cover about the same bitrate range, which BD-rate needs.
- PSNR-Y and SSIM-Y come from `vqb`; VMAF from ffmpeg's `libvmaf`. Both read the same decoded YUV files.

| Clip | Encoder | CRF | Bitrate (kbps) | Encode (fps) | PSNR-Y (dB) | SSIM-Y | VMAF |
|---|---|---:|---:|---:|---:|---:|---:|
| foreman_cif | x265 | 22 | 557.2 | 152.5 | 38.61 | 0.9663 | 96.82 |
| foreman_cif | x265 | 27 | 267.9 | 202.7 | 35.65 | 0.9413 | 92.14 |
| foreman_cif | x265 | 32 | 132.1 | 256.4 | 32.76 | 0.9016 | 82.14 |
| foreman_cif | x265 | 37 | 67.0 | 347.2 | 29.99 | 0.8451 | 65.94 |
| foreman_cif | SVT-AV1 | 30 | 505.7 | 249.0 | 38.91 | 0.9676 | 97.82 |
| foreman_cif | SVT-AV1 | 40 | 258.8 | 334.9 | 36.71 | 0.9531 | 95.31 |
| foreman_cif | SVT-AV1 | 50 | 150.5 | 363.3 | 34.83 | 0.9342 | 90.36 |
| foreman_cif | SVT-AV1 | 60 | 67.4 | 391.2 | 31.81 | 0.8879 | 77.45 |
| parkrun 720p | x265 | 22 | 19710.8 | 30.4 | 33.37 | 0.9527 | 97.60 |
| parkrun 720p | x265 | 27 | 8545.4 | 49.7 | 30.49 | 0.9221 | 93.89 |
| parkrun 720p | x265 | 32 | 3389.8 | 56.9 | 27.65 | 0.8666 | 83.39 |
| parkrun 720p | x265 | 37 | 1217.8 | 96.0 | 24.85 | 0.7724 | 66.30 |
| parkrun 720p | SVT-AV1 | 30 | 28583.2 | 92.3 | 35.19 | 0.9614 | 98.14 |
| parkrun 720p | SVT-AV1 | 40 | 11193.9 | 96.2 | 31.97 | 0.9340 | 96.60 |
| parkrun 720p | SVT-AV1 | 50 | 4800.3 | 85.7 | 29.69 | 0.9051 | 92.11 |
| parkrun 720p | SVT-AV1 | 60 | 1624.5 | 77.5 | 27.11 | 0.8475 | 82.18 |

Raw data: [`results/results.csv`](results/results.csv).

![VMAF vs bitrate](results/rd_vmaf.png)

![PSNR-Y vs bitrate](results/rd_psnr.png)

![Encoding speed](results/speed.png)

**BD-rate** (`scripts/bd_rate.py`, cubic fit of log-bitrate over the shared quality range): how many bits SVT-AV1 needs compared with x265 for the same quality. Negative means SVT-AV1 needs fewer.

| Clip | BD-rate PSNR-Y | BD-rate SSIM-Y | BD-rate VMAF |
|---|---:|---:|---:|
| foreman_cif | -29.3% | -32.1% | -23.4% |
| parkrun 720p | -25.9% | -22.4% | -5.2% |

What the numbers say:

- **SVT-AV1 at preset 8 beats x265 at preset medium on both compression and speed here.** On foreman it needs 23-32% fewer bits for the same quality and encodes about 1.4x faster on average (335 vs 240 fps); on parkrun 1.5x faster (88 vs 58 fps).
- **The VMAF gain on parkrun is small (-5%).** The two VMAF curves meet above about 95, where both encoders are close to transparent, so averaged over the shared range the gap is small. SVT-AV1 also ran with its default `tune=PSNR`, which optimises for PSNR rather than for perceived quality. Which metric you report changes the conclusion.
- **x265's speed depends strongly on CRF**: 30 fps at CRF 22 and 96 fps at CRF 37 on parkrun. SVT-AV1 at preset 8 stays between 78 and 96 fps across its range.
- Limits: two clips, one machine, one preset per encoder. Presets trade speed for efficiency, so x265 `slow` or SVT-AV1 preset 4 would give different numbers. This is a method demonstration, not a general ranking of the codecs.

## Profiling and optimisation

Test input: 1920x1080, 300 frames (`testsrc2` against an x265 encode), two 933 MB raw files, read from the OS file cache. Times come from `vqb`'s own timer: `read` is time spent reading frames, `metrics` is time spent computing PSNR and SSIM.

There is no `perf` or `valgrind` on Windows, so I used **gprof**: `cmake -S . -B build-gprof -DVQB_GPROF=ON -DVQB_OPENMP=OFF`. One catch: MinGW-w64 links executables with ASLR, so the addresses gprof records do not match the symbols in the file and the profile comes out empty. The `VQB_GPROF` option links with `--disable-dynamicbase` to fix that.

First version (reference SSIM, `-O2`, 1 thread):

```text
  %   cumulative   self              self     total
 time   seconds   seconds    calls  ms/call  ms/call  name
 89.83      1.59     1.59      300     5.30     5.30  ssim_plane_ref
 10.17      1.77     0.18      900     0.20     0.20  mse_plane
```

SSIM takes 90% of the CPU time. The 8x8 windows overlap (step 4), so the reference version reads most pixels four times. Building each window from four shared 4x4 block sums removes that repeated work:

```text
  %   cumulative   self              self     total
 time   seconds   seconds    calls  us/call  us/call  name
 63.01      0.46     0.46                             block_row_sums
 17.81      0.59     0.13      900   144.44   144.44  mse_plane
 17.81      0.72     0.13      300   433.33   433.33  ssim_plane
```

SSIM time drops from 1.59 s to 0.59 s, and the output is bit-identical (checked in `tests/test_metrics.cpp`).

Timings with `scripts/time_vqb.py` (median of 5 runs):

| # | Variant | Total (s) | Metrics (s) | Read (s) | Speed-up |
|---|---|---:|---:|---:|---:|
| 1 | `-O2`, reference SSIM, 1 thread | 3.15 | 2.75 | 0.38 | 1.0x |
| 2 | `-O2`, fast SSIM (4x4 block reuse), 1 thread | 1.77 | 1.39 | 0.37 | 1.8x |
| 3 | `-O3 -march=native`, reference SSIM, 1 thread | 2.94 | 2.54 | 0.40 | 1.1x |
| 4 | `-O3 -march=native`, fast SSIM, 1 thread | 1.45 | 1.09 | 0.36 | 2.2x |
| 5 | `-O3 -march=native`, fast SSIM, 6 threads (OpenMP) | 0.73 | 0.32 | 0.41 | 4.3x |
| 6 | `-O3 -march=native`, fast SSIM, 12 threads (OpenMP) | 0.78 | 0.28 | 0.49 | 4.1x |

What I found:

1. **The algorithm change gave the biggest single-thread gain (1.8x).** Compiler flags added about 20% on top for the fast version and 8% for the reference version.
2. **Threads cut the compute time from 1.09 s to 0.32 s, but the total only from 1.45 s to 0.73 s.** Frames are read in batches on one thread, then processed in parallel, one frame per thread. Reading 1.9 GB takes about 0.4 s no matter how many threads compute, so it now dominates (Amdahl's law). 12 threads are no better than 6: the CPU has 6 physical cores, and the bigger batches make reading slower.
3. **Code layout changed the runtime by about 20%.** The `-O2` build of the fast SSIM was consistently slower (1.40 s) than the gprof build (1.15 s), even though the gprof build has extra instrumentation. Turning off inlining or OpenMP did not change that. Rebuilding the same code with `-Wa,-mbranches-within-32B-boundaries` (1.06-1.13 s) or `-falign-loops=32` (1.11-1.20 s) did. That fits Intel's JCC erratum on Skylake-family CPUs like this i7-8700: after the microcode fix, a jump that crosses or ends on a 32-byte boundary is slow. I did not confirm it with hardware counters. The lesson is to check that a speed-up comes from the change itself and not from where the compiler happened to place a loop.

Next steps I did not take: read the next batch while the current one is processed (double buffering), which should bring the total close to the read time; AVX2 for the block sums; a faster read path (memory-mapped files).

## GPU encoding with NVENC (not run)

`run_benchmark.py` supports `--codecs hevc_nvenc av1_nvenc` (`-preset p5 -tune hq -rc vbr -cq {q} -b:v 0`), but there are no NVENC results yet. The test machine has a GTX 1070 (Pascal): it has an HEVC encoder but no AV1 encoder (AV1 NVENC needs RTX 40 or newer). ffmpeg 9.0.2 needs NVENC API 13.1, which needs driver 610 or newer; the installed driver is 582.78 (API 13.0). NVIDIA's 580 branch is, as far as I know, the last one that supports Pascal, so the GTX 1070 cannot use ffmpeg 9.x's NVENC. The script has `--nvenc-ffmpeg PATH` to use an older ffmpeg build (8.x) for the NVENC encodes only:

```bash
python scripts/run_benchmark.py --input data/foreman_cif.y4m data/720p50_parkrun_ter.y4m \
    --codecs x265 svtav1 hevc_nvenc --nvenc-ffmpeg /path/to/ffmpeg-8.1/bin/ffmpeg --speed-runs 3
```

## What I learned

- **Check a metric against a reference before trusting it.** PSNR matched ffmpeg exactly. SSIM was off by up to 0.001, and the cause was one detail: dividing the variance by N or by N - 1.
- **Profile before optimising.** SSIM was 90% of the time, and reusing the overlapping window sums helped more than any compiler flag.
- **A parallel speed-up is limited by whatever stays serial.** After OpenMP, reading the files took more time than computing the metrics.
- **Timing is noisy.** Single encode timings varied by 30%, and moving a loop's branches across a 32-byte boundary changed the runtime by 20%. Repeat runs, report the median, and check that a speed-up comes from the change being tested.
- **Codec comparisons depend on the setup:** CRF scales differ between encoders, presets set the speed/efficiency trade-off, bitrate should be measured on the bitstream rather than the file, and PSNR and VMAF can give different answers.
