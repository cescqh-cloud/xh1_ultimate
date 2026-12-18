/*
 * Freestanding RGB8 compositor for two translated source scanlines.
 * Coordinates use integer pixel centers. The caller supplies a null source
 * pointer for a frame that does not cover this row.
 */
#include <stddef.h>
#include <stdint.h>

typedef struct {
    const uint8_t *a;
    const uint8_t *b;
    uint8_t *out;
    int32_t a_left;
    int32_t b_left;
    int32_t out_left;
    uint32_t a_width;
    uint32_t b_width;
    uint32_t out_width;
} MosaicRow;

typedef struct {
    const uint8_t *pixels;
    uint32_t begin;
    uint32_t end;
} Span;

enum {
    MOSAIC_OK = 0,
    MOSAIC_GAP = 1,
    MOSAIC_INVALID = 2,
};

static uint32_t clip_column(int64_t x, uint32_t width)
{
    if (x < 0) {
        return 0;
    }
    if (x > width) {
        return width;
    }
    return (uint32_t)x;
}

static Span intersect_row(const uint8_t *src, int32_t left, uint32_t width,
                          int32_t out_left, uint32_t out_width)
{
    Span span = {NULL, 0, 0};
    if (src != NULL && width != 0) {
        int64_t offset = (int64_t)left - out_left;
        span.begin = clip_column(offset, out_width);
        span.end = clip_column(offset + width, out_width);
        if (span.begin < span.end) {
            uint32_t source_x = (uint32_t)((int64_t)span.begin - offset);
            span.pixels = src + 3u * source_x;
        }
    }
    return span;
}

/* Concurrent ownership and valid source/destination buffers are caller responsibilities. */
int mosaic_blend_row(const MosaicRow *row)
{
    if (row == NULL || row->out == NULL || row->out_width == 0 ||
        row->out_width > UINT32_MAX / 3u || row->a_width > UINT32_MAX / 3u ||
        row->b_width > UINT32_MAX / 3u) {
        return MOSAIC_INVALID;
    }

    Span a = intersect_row(row->a, row->a_left, row->a_width, row->out_left, row->out_width);
    Span b = intersect_row(row->b, row->b_left, row->b_width, row->out_left, row->out_width);
    const Span *first = &a;
    const Span *second = &b;
    if (first->begin > second->begin) {
        first = &b;
        second = &a;
    }

    // Check coverage before writing even the first destination pixel.
    uint32_t covered = first->begin == 0 ? first->end : 0;
    if (second->begin <= covered && second->end > covered) {
        covered = second->end;
    }
    if (covered != row->out_width) {
        return MOSAIC_GAP;
    }

    uint8_t *dst = row->out;
    for (uint32_t x = 0; x < row->out_width; ++x) {
        const uint8_t *pa = x >= a.begin && x < a.end ? a.pixels + 3u * (x - a.begin) : NULL;
        const uint8_t *pb = x >= b.begin && x < b.end ? b.pixels + 3u * (x - b.begin) : NULL;
        if (pa != NULL && pb != NULL) {
            for (uint32_t channel = 0; channel < 3; ++channel) {
                dst[channel] = (uint8_t)(((uint32_t)pa[channel] + pb[channel] + 1u) >> 1);
            }
        } else {
            const uint8_t *src = pa != NULL ? pa : pb;
            dst[0] = src[0];
            dst[1] = src[1];
            dst[2] = src[2];
        }
        dst += 3;
    }
    return MOSAIC_OK;
}
