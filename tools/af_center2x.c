/*
 * CPU-only experiment. The test harness supplies both guest buffers.
 * Hypothesis: two intensity samples and two shared auxiliary bytes per pair.
 * No assumptions about the order or meaning of the two auxiliary channels.
 */
#include <stdint.h>

enum { ROW = 1280, FRAME = ROW * 480 };

int center2x(const uint8_t *src, uint32_t input_size, uint8_t *out, uint32_t output_size) {
    uintptr_t a = (uintptr_t)src;
    uintptr_t b = (uintptr_t)out;
    if (!a || !b || ((a | b) & 7u) || input_size != FRAME || output_size != FRAME)
        return -1;
    if (a > UINTPTR_MAX - FRAME || b > UINTPTR_MAX - FRAME ||
        (a > b ? a - b : b - a) < FRAME)
        return -2;

    for (unsigned y = 0; y < 240; ++y) {
        const uint8_t *p = src + (120 + y) * ROW + 160 * 2;
        uint8_t *q = out + 2 * y * ROW;
        for (unsigned i = 0; i < 160; ++i, p += 4, q += 8) {
            uint8_t l = p[0], r = p[1], c = p[2], d = p[3];
            q[0] = q[1] = q[ROW] = q[ROW + 1] = l;
            q[4] = q[5] = q[ROW + 4] = q[ROW + 5] = r;
            q[2] = q[6] = q[ROW + 2] = q[ROW + 6] = c;
            q[3] = q[7] = q[ROW + 3] = q[ROW + 7] = d;
        }
    }
    return 0;
}
