// Unit tests for the metrics library. Run with: ctest --test-dir build
//
// Uses a small CHECK macro instead of assert(), because assert() is compiled
// out in Release / RelWithDebInfo builds (NDEBUG).

#include "metrics.h"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <random>
#include <vector>

namespace {

int g_checks = 0;
int g_failures = 0;

#define CHECK(cond)                                                              \
    do {                                                                         \
        ++g_checks;                                                              \
        if (!(cond)) {                                                           \
            std::fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, \
                         #cond);                                                 \
            ++g_failures;                                                        \
        }                                                                        \
    } while (0)

bool near(double a, double b, double tol) { return std::fabs(a - b) <= tol; }

using Plane = std::vector<uint8_t>;

Plane random_plane(int w, int h, unsigned seed) {
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> dist(0, 255);
    Plane p(static_cast<size_t>(w) * h);
    for (auto& v : p) v = static_cast<uint8_t>(dist(rng));
    return p;
}

// A smooth gradient, closer to real image content than pure noise.
Plane gradient_plane(int w, int h) {
    Plane p(static_cast<size_t>(w) * h);
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x)
            p[static_cast<size_t>(y) * w + x] = static_cast<uint8_t>((x * 3 + y * 2) % 256);
    return p;
}

Plane add_noise(const Plane& src, int amplitude, unsigned seed) {
    std::mt19937 rng(seed);
    std::uniform_int_distribution<int> dist(-amplitude, amplitude);
    Plane out(src.size());
    for (size_t i = 0; i < src.size(); ++i) {
        const int v = src[i] + dist(rng);
        out[i] = static_cast<uint8_t>(v < 0 ? 0 : (v > 255 ? 255 : v));
    }
    return out;
}

// 1. Identical frames: PSNR = 100, SSIM = 1.0 exactly.
void test_identical() {
    const int w = 64, h = 48;
    const Plane a = random_plane(w, h, 1);
    const double mse = mse_plane(a.data(), a.data(), a.size());
    CHECK(mse == 0.0);
    CHECK(psnr_from_mse(mse) == 100.0);
    CHECK(ssim_plane(a.data(), a.data(), w, h) == 1.0);
    CHECK(ssim_plane_ref(a.data(), a.data(), w, h) == 1.0);
}

// 2. Every pixel differs by 1: MSE = 1, PSNR = 10*log10(255^2) = 48.13 dB.
void test_constant_offset() {
    const int w = 32, h = 32;
    Plane a(w * h, 100), b(w * h, 101);
    const double mse = mse_plane(a.data(), b.data(), a.size());
    CHECK(mse == 1.0);
    CHECK(near(psnr_from_mse(mse), 48.1308, 1e-4));
}

// Worst case: black vs white gives MSE = 255^2 and PSNR = 0 dB.
void test_max_difference() {
    Plane a(16 * 16, 0), b(16 * 16, 255);
    const double mse = mse_plane(a.data(), b.data(), a.size());
    CHECK(mse == 255.0 * 255.0);
    CHECK(near(psnr_from_mse(mse), 0.0, 1e-12));
}

// 3. Noise lowers SSIM below 1, and more noise lowers it further.
void test_noise_lowers_ssim() {
    const int w = 128, h = 96;
    const Plane ref = gradient_plane(w, h);
    const Plane light = add_noise(ref, 4, 7);
    const Plane heavy = add_noise(ref, 40, 7);
    const double s_light = ssim_plane(ref.data(), light.data(), w, h);
    const double s_heavy = ssim_plane(ref.data(), heavy.data(), w, h);
    CHECK(s_light < 1.0);
    CHECK(s_heavy < s_light);
    CHECK(s_heavy > 0.0);
}

// Flat 8x8 windows with different brightness: variance and covariance are 0,
// so SSIM = (2*mu_x*mu_y + C1) / (mu_x^2 + mu_y^2 + C1).
void test_flat_window_closed_form() {
    Plane a(8 * 8, 100), b(8 * 8, 110);
    const double c1 = (0.01 * 255) * (0.01 * 255);
    const double expected = (2.0 * 100 * 110 + c1) / (100.0 * 100 + 110.0 * 110 + c1);
    CHECK(near(ssim_plane(a.data(), b.data(), 8, 8), expected, 1e-12));
    CHECK(near(ssim_plane_ref(a.data(), b.data(), 8, 8), expected, 1e-12));
}

// SSIM is symmetric.
void test_symmetry() {
    const int w = 40, h = 24;
    const Plane a = gradient_plane(w, h);
    const Plane b = add_noise(a, 20, 3);
    CHECK(ssim_plane(a.data(), b.data(), w, h) == ssim_plane(b.data(), a.data(), w, h));
}

// The fast SSIM must match the reference on any size, including sizes that
// are not multiples of 4 or 8.
void test_fast_matches_reference() {
    const int sizes[][2] = {{8, 8}, {12, 8}, {64, 48}, {67, 45}, {352, 288}, {101, 9}};
    unsigned seed = 11;
    for (const auto& s : sizes) {
        const int w = s[0], h = s[1];
        const Plane a = random_plane(w, h, seed++);
        const Plane b = add_noise(a, 25, seed++);
        const double fast = ssim_plane(a.data(), b.data(), w, h);
        const double ref = ssim_plane_ref(a.data(), b.data(), w, h);
        CHECK(near(fast, ref, 1e-12));
    }
}

// Planes smaller than one 8x8 window have no SSIM.
void test_too_small() {
    Plane a(7 * 7, 0);
    CHECK(std::isnan(ssim_plane(a.data(), a.data(), 7, 7)));
    CHECK(std::isnan(ssim_plane_ref(a.data(), a.data(), 7, 7)));
}

}  // namespace

int main() {
    test_identical();
    test_constant_offset();
    test_max_difference();
    test_noise_lowers_ssim();
    test_flat_window_closed_form();
    test_symmetry();
    test_fast_matches_reference();
    test_too_small();

    if (g_failures) {
        std::fprintf(stderr, "%d of %d checks failed\n", g_failures, g_checks);
        return 1;
    }
    std::printf("all %d checks passed\n", g_checks);
    return 0;
}
