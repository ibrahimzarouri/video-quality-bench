// vqb: per-frame PSNR (Y, U, V) and SSIM (Y) between two raw YUV 4:2:0 files.
//
// Usage: vqb --ref ref.yuv --dist dist.yuv --width 1280 --height 720 [options]

#include "metrics.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#ifdef _OPENMP
#include <omp.h>
#endif

namespace {

using Clock = std::chrono::steady_clock;

struct Options {
    std::string ref_path;
    std::string dist_path;
    int width = 0;
    int height = 0;
    long max_frames = -1;    // -1 = all frames
    int threads = 0;         // 0 = OpenMP default (all cores)
    bool ssim_ref = false;   // use the slow reference SSIM
    bool summary_only = false;
};

// Byte layout of one YUV 4:2:0 frame: Y (w*h), then U and V (each cw*ch).
struct FrameLayout {
    int width, height;
    int cw, ch;
    size_t y_size, c_size, frame_size;

    FrameLayout(int w, int h)
        : width(w), height(h), cw((w + 1) / 2), ch((h + 1) / 2),
          y_size(static_cast<size_t>(w) * h),
          c_size(static_cast<size_t>(cw) * ch),
          frame_size(y_size + 2 * c_size) {}
};

struct FrameMetrics {
    double psnr_y = 0.0;
    double psnr_u = 0.0;
    double psnr_v = 0.0;
    double ssim_y = 0.0;
};

void print_usage(const char* prog) {
    std::cerr
        << "Usage: " << prog << " --ref REF.yuv --dist DIST.yuv --width W --height H [options]\n"
        << "\n"
        << "Computes PSNR (Y, U, V) and SSIM (Y) for every frame of two raw\n"
        << "8-bit YUV 4:2:0 (yuv420p) files. Per-frame CSV goes to stdout,\n"
        << "the summary and timing go to stderr.\n"
        << "\n"
        << "Options:\n"
        << "  --frames N      process at most N frames\n"
        << "  --threads N     worker threads (OpenMP builds; default: all cores)\n"
        << "  --ssim fast|ref SSIM implementation (default: fast)\n"
        << "  --summary       print only the summary, no per-frame rows\n"
        << "  -h, --help      show this help\n";
}

int parse_int(const std::string& name, const std::string& value) {
    try {
        size_t pos = 0;
        const int v = std::stoi(value, &pos);
        if (pos != value.size()) throw std::invalid_argument("trailing characters");
        return v;
    } catch (const std::exception&) {
        throw std::runtime_error("invalid number for " + name + ": '" + value + "'");
    }
}

Options parse_args(int argc, char** argv) {
    Options opt;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto value = [&]() -> std::string {
            if (i + 1 >= argc) throw std::runtime_error("missing value for " + arg);
            return argv[++i];
        };

        if (arg == "--ref") {
            opt.ref_path = value();
        } else if (arg == "--dist") {
            opt.dist_path = value();
        } else if (arg == "--width") {
            opt.width = parse_int(arg, value());
        } else if (arg == "--height") {
            opt.height = parse_int(arg, value());
        } else if (arg == "--frames") {
            opt.max_frames = parse_int(arg, value());
        } else if (arg == "--threads") {
            opt.threads = parse_int(arg, value());
        } else if (arg == "--ssim") {
            const std::string v = value();
            if (v == "ref") opt.ssim_ref = true;
            else if (v == "fast") opt.ssim_ref = false;
            else throw std::runtime_error("--ssim must be 'fast' or 'ref'");
        } else if (arg == "--summary") {
            opt.summary_only = true;
        } else if (arg == "-h" || arg == "--help") {
            print_usage(argv[0]);
            std::exit(0);
        } else {
            throw std::runtime_error("unknown option: " + arg);
        }
    }

    if (opt.ref_path.empty() || opt.dist_path.empty())
        throw std::runtime_error("--ref and --dist are required");
    if (opt.width <= 0 || opt.height <= 0)
        throw std::runtime_error("--width and --height must be positive");
    if (opt.threads < 0) throw std::runtime_error("--threads must be >= 0");
    return opt;
}

// Number of whole frames in a file. Warns if the size does not divide evenly,
// which usually means the wrong --width/--height.
long count_frames(const std::string& path, size_t frame_size) {
    const auto bytes = std::filesystem::file_size(path);
    if (bytes % frame_size != 0) {
        std::cerr << "warning: " << path << " is " << bytes << " bytes, not a multiple of the "
                  << frame_size << "-byte frame size (wrong --width/--height?). "
                  << "The trailing partial frame is ignored.\n";
    }
    return static_cast<long>(bytes / frame_size);
}

FrameMetrics compute_frame(const uint8_t* ref, const uint8_t* dist, const FrameLayout& L,
                           bool ssim_ref) {
    const uint8_t* ref_u = ref + L.y_size;
    const uint8_t* ref_v = ref_u + L.c_size;
    const uint8_t* dist_u = dist + L.y_size;
    const uint8_t* dist_v = dist_u + L.c_size;

    FrameMetrics m;
    m.psnr_y = psnr_from_mse(mse_plane(ref, dist, L.y_size));
    m.psnr_u = psnr_from_mse(mse_plane(ref_u, dist_u, L.c_size));
    m.psnr_v = psnr_from_mse(mse_plane(ref_v, dist_v, L.c_size));
    m.ssim_y = ssim_ref ? ssim_plane_ref(ref, dist, L.width, L.height)
                        : ssim_plane(ref, dist, L.width, L.height);
    return m;
}

double seconds_since(Clock::time_point t0) {
    return std::chrono::duration<double>(Clock::now() - t0).count();
}

}  // namespace

int main(int argc, char** argv) {
    Options opt;
    try {
        opt = parse_args(argc, argv);
    } catch (const std::exception& e) {
        std::cerr << "error: " << e.what() << "\n\n";
        print_usage(argv[0]);
        return 2;
    }

    const auto t_start = Clock::now();
    const FrameLayout layout(opt.width, opt.height);

    std::ifstream ref_in(opt.ref_path, std::ios::binary);
    std::ifstream dist_in(opt.dist_path, std::ios::binary);
    if (!ref_in) {
        std::cerr << "error: cannot open " << opt.ref_path << "\n";
        return 1;
    }
    if (!dist_in) {
        std::cerr << "error: cannot open " << opt.dist_path << "\n";
        return 1;
    }

    const long ref_frames = count_frames(opt.ref_path, layout.frame_size);
    const long dist_frames = count_frames(opt.dist_path, layout.frame_size);
    if (ref_frames != dist_frames) {
        std::cerr << "warning: frame count differs (ref " << ref_frames << ", dist "
                  << dist_frames << "), comparing the first " << std::min(ref_frames, dist_frames)
                  << "\n";
    }
    long total_frames = std::min(ref_frames, dist_frames);
    if (opt.max_frames >= 0) total_frames = std::min(total_frames, opt.max_frames);

    int threads = 1;
#ifdef _OPENMP
    threads = opt.threads > 0 ? opt.threads : omp_get_max_threads();
#else
    if (opt.threads > 1)
        std::cerr << "warning: built without OpenMP, --threads ignored (using 1)\n";
#endif

    // Frames are read in batches of `threads` frames, then the batch is
    // processed in parallel, one frame per thread.
    const size_t batch = static_cast<size_t>(threads);
    std::vector<uint8_t> ref_buf(batch * layout.frame_size);
    std::vector<uint8_t> dist_buf(batch * layout.frame_size);
    std::vector<FrameMetrics> results(batch);

    std::ios::sync_with_stdio(false);
    std::cout << std::fixed;
    if (!opt.summary_only) std::cout << "frame,psnr_y,psnr_u,psnr_v,ssim_y\n";

    double sum_psnr_y = 0.0, sum_psnr_u = 0.0, sum_psnr_v = 0.0, sum_ssim_y = 0.0;
    double read_seconds = 0.0, metrics_seconds = 0.0;
    long done = 0;

    while (done < total_frames) {
        const auto t_read = Clock::now();
        const long want = std::min<long>(static_cast<long>(batch), total_frames - done);
        const auto bytes = static_cast<std::streamsize>(want * layout.frame_size);
        ref_in.read(reinterpret_cast<char*>(ref_buf.data()), bytes);
        dist_in.read(reinterpret_cast<char*>(dist_buf.data()), bytes);
        read_seconds += seconds_since(t_read);
        if (ref_in.gcount() != bytes || dist_in.gcount() != bytes) {
            std::cerr << "error: short read after frame " << done << "\n";
            return 1;
        }

        const auto t_metrics = Clock::now();
        const int n = static_cast<int>(want);
#ifdef _OPENMP
#pragma omp parallel for schedule(static) num_threads(threads)
#endif
        for (int i = 0; i < n; ++i) {
            const size_t off = static_cast<size_t>(i) * layout.frame_size;
            results[i] = compute_frame(ref_buf.data() + off, dist_buf.data() + off, layout,
                                       opt.ssim_ref);
        }
        metrics_seconds += seconds_since(t_metrics);

        for (int i = 0; i < n; ++i) {
            const FrameMetrics& m = results[i];
            if (!opt.summary_only) {
                std::cout << done + i << ',' << std::setprecision(4) << m.psnr_y << ','
                          << m.psnr_u << ',' << m.psnr_v << ',' << std::setprecision(6)
                          << m.ssim_y << '\n';
            }
            sum_psnr_y += m.psnr_y;
            sum_psnr_u += m.psnr_u;
            sum_psnr_v += m.psnr_v;
            sum_ssim_y += m.ssim_y;
        }
        done += n;
    }
    std::cout.flush();

    const double total_seconds = seconds_since(t_start);
    if (done == 0) {
        std::cerr << "error: no complete frames to compare\n";
        return 1;
    }

    const double n = static_cast<double>(done);
    std::cerr << std::fixed << std::setprecision(4)
              << "summary: frames=" << done
              << " psnr_y=" << sum_psnr_y / n
              << " psnr_u=" << sum_psnr_u / n
              << " psnr_v=" << sum_psnr_v / n
              << std::setprecision(6) << " ssim_y=" << sum_ssim_y / n << "\n"
              << std::setprecision(3)
              << "timing: total=" << total_seconds << "s"
              << " read=" << read_seconds << "s"
              << " metrics=" << metrics_seconds << "s"
              << std::setprecision(1) << " fps=" << n / total_seconds
              << " threads=" << threads
              << " ssim=" << (opt.ssim_ref ? "ref" : "fast") << "\n";
    return 0;
}
