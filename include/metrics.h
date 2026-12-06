#ifndef METRICS_H
#define METRICS_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Mean squared error between two 8-bit planes of n samples. */
double mse_plane(const uint8_t *a, const uint8_t *b, size_t n);

/* PSNR in dB for 8-bit content. Identical planes (mse == 0) return 100.0. */
double psnr_from_mse(double mse);

/*
 * Mean SSIM of one 8-bit plane, using 8x8 windows placed every 4 pixels
 * (no Gaussian weighting). Planes are tightly packed (stride == width).
 * Identical planes give exactly 1.0. Planes smaller than 8x8 give NAN.
 *
 * ssim_plane     : computes the sums of each 4x4 block once and reuses them
 *                  for the 4 overlapping windows that contain the block.
 * ssim_plane_ref : sums all 64 pixels of every window independently.
 *                  Kept as a reference for the tests and for profiling.
 *
 * Both functions return the same value.
 */
double ssim_plane(const uint8_t *a, const uint8_t *b, int width, int height);
double ssim_plane_ref(const uint8_t *a, const uint8_t *b, int width, int height);

#ifdef __cplusplus
}
#endif

#endif
