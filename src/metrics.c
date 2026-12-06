#include "metrics.h"

#include <math.h>
#include <stdlib.h>

/* ------------------------------------------------------------------ */
/* PSNR                                                               */
/* ------------------------------------------------------------------ */

double mse_plane(const uint8_t *a, const uint8_t *b, size_t n) {
    uint64_t sum = 0;
    for (size_t i = 0; i < n; i++) {
        int d = (int)a[i] - (int)b[i];
        sum += (uint64_t)(d * d);
    }
    return (double)sum / (double)n;
}

double psnr_from_mse(double mse) {
    if (mse == 0.0) return 100.0;   /* identical frames */
    return 10.0 * log10((255.0 * 255.0) / mse);
}

/* ------------------------------------------------------------------ */
/* SSIM                                                               */
/* ------------------------------------------------------------------ */

#define WIN  8                  /* window size (8x8)        */
#define STEP 4                  /* distance between windows */
#define WIN_PIXELS (WIN * WIN)

static const double C1 = (0.01 * 255.0) * (0.01 * 255.0);
static const double C2 = (0.03 * 255.0) * (0.03 * 255.0);

/* Raw sums over a group of pixels. 64 * 255^2 fits easily in 32 bits. */
typedef struct {
    uint32_t x, y, xx, yy, xy;
} sums_t;

/*
 * SSIM of one 8x8 window from its raw sums.
 * Dividing by 64 is exact in floating point, so both implementations
 * below produce bit-identical results.
 */
static inline double ssim_from_sums(uint32_t sx, uint32_t sy, uint32_t sxx,
                                    uint32_t syy, uint32_t sxy) {
    const double n = (double)WIN_PIXELS;
    const double mu_x = sx / n;
    const double mu_y = sy / n;
    const double var_x = sxx / n - mu_x * mu_x;
    const double var_y = syy / n - mu_y * mu_y;
    const double cov_xy = sxy / n - mu_x * mu_y;

    return ((2.0 * mu_x * mu_y + C1) * (2.0 * cov_xy + C2)) /
           ((mu_x * mu_x + mu_y * mu_y + C1) * (var_x + var_y + C2));
}

/* Reference version: every window sums its own 64 pixels. */
double ssim_plane_ref(const uint8_t *a, const uint8_t *b, int width, int height) {
    if (width < WIN || height < WIN) return NAN;

    const int nwx = (width - WIN) / STEP + 1;
    const int nwy = (height - WIN) / STEP + 1;
    double total = 0.0;

    for (int wy = 0; wy < nwy; wy++) {
        for (int wx = 0; wx < nwx; wx++) {
            const size_t off = (size_t)wy * STEP * width + (size_t)wx * STEP;
            const uint8_t *pa = a + off;
            const uint8_t *pb = b + off;
            uint32_t sx = 0, sy = 0, sxx = 0, syy = 0, sxy = 0;

            for (int j = 0; j < WIN; j++) {
                for (int i = 0; i < WIN; i++) {
                    const uint32_t x = pa[i];
                    const uint32_t y = pb[i];
                    sx += x;
                    sy += y;
                    sxx += x * x;
                    syy += y * y;
                    sxy += x * y;
                }
                pa += width;
                pb += width;
            }
            total += ssim_from_sums(sx, sy, sxx, syy, sxy);
        }
    }
    return total / ((double)nwx * (double)nwy);
}

/* Sums of the 4x4 blocks in block row `by` (pixel rows 4*by .. 4*by+3). */
static void block_row_sums(const uint8_t *a, const uint8_t *b, int width,
                           int by, int nbx, sums_t *out) {
    const size_t row = (size_t)by * STEP * width;

    for (int bx = 0; bx < nbx; bx++) {
        const uint8_t *pa = a + row + (size_t)bx * STEP;
        const uint8_t *pb = b + row + (size_t)bx * STEP;
        uint32_t sx = 0, sy = 0, sxx = 0, syy = 0, sxy = 0;

        for (int j = 0; j < STEP; j++) {
            for (int i = 0; i < STEP; i++) {
                const uint32_t x = pa[i];
                const uint32_t y = pb[i];
                sx += x;
                sy += y;
                sxx += x * x;
                syy += y * y;
                sxy += x * y;
            }
            pa += width;
            pb += width;
        }
        out[bx].x = sx;
        out[bx].y = sy;
        out[bx].xx = sxx;
        out[bx].yy = syy;
        out[bx].xy = sxy;
    }
}

/*
 * Fast version. Windows are 8x8 and 4 pixels apart, so each window is
 * exactly 2x2 blocks of 4x4. We compute every 4x4 block once and keep two
 * block rows in memory (top and bottom half of the current window row).
 * Each pixel is read once per block instead of up to 4 times per window.
 */
double ssim_plane(const uint8_t *a, const uint8_t *b, int width, int height) {
    if (width < WIN || height < WIN) return NAN;

    const int nwx = (width - WIN) / STEP + 1;
    const int nwy = (height - WIN) / STEP + 1;
    const int nbx = nwx + 1;   /* 4x4 blocks needed per block row */

    sums_t *buf = (sums_t *)malloc(2 * (size_t)nbx * sizeof(sums_t));
    if (!buf) return NAN;
    sums_t *top = buf;
    sums_t *bot = buf + nbx;

    block_row_sums(a, b, width, 0, nbx, top);
    double total = 0.0;

    for (int wy = 0; wy < nwy; wy++) {
        block_row_sums(a, b, width, wy + 1, nbx, bot);

        for (int wx = 0; wx < nwx; wx++) {
            const sums_t *t0 = &top[wx], *t1 = &top[wx + 1];
            const sums_t *b0 = &bot[wx], *b1 = &bot[wx + 1];
            total += ssim_from_sums(t0->x + t1->x + b0->x + b1->x,
                                    t0->y + t1->y + b0->y + b1->y,
                                    t0->xx + t1->xx + b0->xx + b1->xx,
                                    t0->yy + t1->yy + b0->yy + b1->yy,
                                    t0->xy + t1->xy + b0->xy + b1->xy);
        }

        sums_t *tmp = top;   /* this bottom row is the next window row's top */
        top = bot;
        bot = tmp;
    }

    free(buf);
    return total / ((double)nwx * (double)nwy);
}
