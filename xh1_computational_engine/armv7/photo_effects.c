/* X-H1 2.15 UniJpeg, packed little-endian Y0 Y1 Cb Cr, one word per pair.
 * Compiled freestanding, integer only. No heap, file, or settings calls. */
#include <stdint.h>

typedef unsigned int u32;
typedef uint8_t u8;
typedef struct {
    u32 stride, x, y, w, h;
    u8 *data;
} Frame;

#define GRID ((u8 *)0x0156c300u)
#define PITCH 51
#define BUSY ((u32 *)0x0156cf08u)
#define prepare ((void (*)(void *, u32))0x00d3a8b4u)
#define clean ((void (*)(void *, u32))0x00d3a858u)
#define read_clock ((void (*)(u8 *))0x00caa1b4u)

static inline int min(int a, int b) { return a < b ? a : b; }
static inline int max(int a, int b) { return a > b ? a : b; }

/* Sliding [1,2,1] with endpoint replication, including v2's extra edge cell. */
static void blur(u8 *p, int step, int last) {
    int prev = *p;
    for (int i = 0; i <= last; ++i, p += step) {
        int cur = *p, next = i == last ? cur : p[step];
        *p = (prev + 2 * cur + next + 2) >> 2;
        prev = cur;
    }
}

#ifdef HIGHLIGHT_MIST
/* Broad field at 128 px and a rolling, four-times-finer field for light
 * strips. Halve both spacings on S frames. Merge at the fine cell centres
 * before a single screen blend. No sample ever reads an already lit pixel. */
#define FINE_PITCH 200
#define WIDE_SIZE (35*PITCH)
#define RING (GRID + WIDE_SIZE)
#define RESPONSE (RING + 5*FINE_PITCH)
_Static_assert(WIDE_SIZE + 5*FINE_PITCH + 256 <= 0xc08, "mist scratch overflow");

static int mist_energy(const u8 *base, int stride, int w, int h,
                       int x, int y, int step, int fine) {
    int sum = 0, peak = 0;
    /* Fine sampling shifts the phase by column and by row. Thin lines do
     * not have to coincide with the centre of a subsampling interval. */
    for (int j = 0; j < 8; ++j) {
        int row = y + j*step;
        int dx = fine ? (j & (step-1) & ~1) : step/2;
        for (int i = 0; i < 8; ++i) {
            int dy = fine ? ((i+j) & (step-1)) : step/2;
            const u8 *p = base + min(h-1,row+dy)*stride + 2*min(w-2,x+i*step+dx);
            int energy = RESPONSE[max(p[0],p[1])];
            sum += energy;
            peak = max(peak, energy);
        }
    }
    int avg = (sum+32)>>6;
    if (fine) return (avg + min(peak, 8*avg) + 1)>>1;
    return (3*avg + min(peak, 4*avg) + 2)>>2;
}

static int wide_sample(int i, int j, int nx, int ny) {
    int x = min((nx-1)*8, max(0, 2*i-3)), y = min((ny-1)*8, max(0, 2*j-3));
    int a = x>>3, b = y>>3, c = min(a+1,nx-1);
    const u8 *top = GRID + b*PITCH, *bottom = GRID + min(b+1,ny-1)*PITCH;
    int u = (8-(x&7))*top[a] + (x&7)*top[c];
    int v = (8-(x&7))*bottom[a] + (x&7)*bottom[c];
    return ((8-(y&7))*u + (y&7)*v + 32)>>6;
}

static void black_mist(u8 *base, int stride, int w, int h, int strength) {
    int shift = w <= 3200 && h <= 2240 ? 4 : 5;
    int cell = 1<<shift, half = cell>>1;
    int nx = (w+cell-1)>>shift, ny = (h+cell-1)>>shift;
    int wx = (nx+3)>>2, wy = (ny+3)>>2;
    for (int i = 0; i < 256; ++i) {
        int v = max(0,i-178);
        RESPONSE[i] = min(255, (v*v+8)>>4);
    }
    for (int j = 0; j < wy; ++j) {
        for (int k = 0; k < 8; ++k)
            prepare(base + min(h-1,4*cell*j+k*half+half/2)*stride, 2*w);
        for (int i = 0; i < wx; ++i)
            GRID[j*PITCH+i] = mist_energy(base,stride,w,h,4*cell*i,4*cell*j,half,0);
        blur(GRID+j*PITCH,1,wx-1);
    }
    for (int i = 0; i < wx; ++i) blur(GRID+i,PITCH,wy-1);

    u8 *prev = RING + 3*FINE_PITCH, *cur = prev+FINE_PITCH;
    int active = 0;
    for (int j = 0; j <= ny+1; ++j) {
        if (j < ny) {
            int y0 = j*cell, lines = min(cell,h-y0);
            prepare(base + y0*stride,(lines-1)*stride+2*w);
            u8 *g = RING + (j%3)*FINE_PITCH;
            for (int i = 0; i < nx; ++i)
                g[i] = mist_energy(base,stride,w,h,i*cell,y0,cell>>3,1);
            blur(g,1,nx-1);
        }
        if (!j) continue;
        int r = min(ny-1,j-1);
        const u8 *a = RING + (max(0,r-1)%3)*FINE_PITCH;
        const u8 *b = RING + (r%3)*FINE_PITCH;
        const u8 *c = RING + (min(r+1,ny-1)%3)*FINE_PITCH;
        int lit = 0;
        for (int i = 0; i < nx; ++i) {
            int near = (a[i]+2*b[i]+c[i]+2)>>2;
            int far = wide_sample(i,r,wx,wy);
            int e = (5*near + 3*far + 4)>>3;
            /* Retain a visible shoulder around small emitters while keeping
             * the strongest reflections within the original white point. */
            lit |= cur[i] = min(255, 2*e - ((e*e+128)>>8));
        }
        int first = max(0,(j-1)*cell-half), last = min(h,j*cell-half);
        if ((active | lit) && first < last) {
            for (int y = first; y < last; ++y) {
                int f = j==1 ? cell : y-first;
                u8 *row = base + y*stride;
                int left = j==1 ? cell*cur[0] : (cell-f)*prev[0] + f*cur[0];
                for (int i = -1; i < nx; ++i) {
                    int k = min(nx-1,i+1);
                    int right = j==1 ? cell*cur[k] : (cell-f)*prev[k] + f*cur[k];
                    if (left | right) {
                        int end = min(w,(i+1)*cell+half), val = left*cell;
                        for (int x = max(0,i*cell+half); x < end; x += 2, val += 2*(right-left)) {
                            u8 *p = row+2*x;
                            int gain = ((val*strength)>>(2*shift-1));
                            p[0] += (gain*(255-p[0])+32768)>>16;
                            p[1] += (gain*(255-p[1])+32768)>>16;
                        }
                    }
                    left = right;
                }
            }
            clean(base + first*stride,(last-first-1)*stride+2*w);
        }
        u8 *tmp = prev; prev = cur; cur = tmp;
        active = lit;
    }
}
#else
static void black_mist(u8 *base, int stride, int w, int h, int strength) {
    const int nx = (w + 127) >> 7, ny = (h + 127) >> 7;
    for (int j = 0; j < ny; ++j) {
        u8 *g = GRID + j * PITCH;
        for (int k = 8; k < 128; k += 16)
            prepare(base + min(128*j + k, h-1) * stride, w * 2);
        for (int i = 0; i < nx; ++i) {
            int total = 0, peak = 0;
            for (int k = 8; k < 128; k += 16) {
                const u8 *line = base + min(128*j + k, h-1) * stride;
                for (int l = 8; l < 128; l += 16) {
                    int v = max(0, line[min(128*i + l, w-2) * 2] - 176);
                    int energy = (v * v) >> 5;
                    total += energy;
                    peak = max(peak, energy);
                }
            }
            g[i] = min(255, (total >> 6) + (peak >> 2));
        }
        g[nx] = g[nx-1];
    }
    for (int i = 0; i <= nx; ++i)
        GRID[ny*PITCH+i] = GRID[(ny-1)*PITCH+i];
    for (int pass = 0; pass < 3; ++pass) {
        for (int j = 0; j <= ny; ++j) blur(GRID + j*PITCH, 1, nx);
        for (int i = 0; i <= nx; ++i) blur(GRID + i, PITCH, ny);
    }
    for (int band = 0; band < h; band += 128) {
        int last = min(band + 128, h), active = 0;
        for (int j = max(0, (band >> 7) - 1); j <= (band >> 7) + 1; ++j)
            for (int i = 0; i <= nx; ++i) active |= GRID[j*PITCH+i];
        if (!active) continue;
        u8 *start = base + band * stride;
        int span = (last - band - 1) * stride + w*2;
        prepare(start, span);
        for (int y = band; y < last; ++y) {
            int t = min(max(0, y-64), (ny-1)*128), f = t & 127;
            const u8 *g = GRID + (t >> 7)*PITCH;
            u8 *line = base + y*stride;
            int left = (128-f)*g[0] + f*g[PITCH];
            for (int i = -1; i < nx; ++i) {
                int right = (128-f)*g[i+1] + f*g[i+1+PITCH];
                if (left | right) {
                    int from = max(0, 64 + 128*i), to = min(w, 192 + 128*i);
                    int acc = left << 7, step = (right-left)*2;
                    for (int x = from; x < to; x += 2, acc += step) {
                        int gain = (acc >> 14) * strength;
                        u8 *p = line + 2*x;
                        for (int k = 0; k < 2; ++k)
                            p[k] = min(255, p[k] + ((gain * (255 - p[k])) >> 14));
                    }
                }
                left = right;
            }
        }
        clean(start, span);
    }
}

#endif

/* XH1FX.BIN contains bounded 8-bit transfer functions, never instructions.
 * Five 16-pixel source rows and two interpolants share the mist workspace.
 * Finish sampling future rows before blending over the original highlights. */
#ifdef FILM_FX
#define FX_TABLE ((const u8 *)LIGHT_ADDR)
#define FX_TONES ((const u8 *)TONES_ADDR)
#else
#define FX_TABLE ((const u8 *)0x00782c00u)
#define FX_TONES (FX_TABLE + 1024)
#endif
#define FX_READY ((const u32 *)0x00784880u)
#define ROW 402
_Static_assert(7*ROW <= 0xc08, "effect scratch exceeds its reservation");

static void halation(u8 *base, int stride, int w, int h, int mode) {
#ifdef TONES2_ADDR
    const u8 *amount = mode == 3 ? (const u8 *)TONES2_ADDR : (FX_TONES + (mode-1)*2048);
#else
    const u8 *amount = FX_TONES + (mode-1)*2048;
#endif
    int nx = (w+15)>>4, ny = (h+15)>>4;
    u8 *src[5], *prev = GRID + 5*ROW, *cur = prev + ROW;
    int active = 0;
    for (int j = 0; j < ny+3; ++j) {
        if (j < ny) {
            u8 *g = GRID + (j%5)*ROW;
            for (int dy = 2; dy < 16; dy += 4)
                prepare(base + min(j*16+dy, h-1)*stride, w*2);
            for (int i = 0; i < nx; ++i) {
                int sum = 0;
                for (int dy = 2; dy < 16; dy += 4) {
                    const u8 *row = base + min(j*16+dy, h-1)*stride;
                    for (int dx = 2; dx < 16; dx += 4) {
                        const u8 *p = row + min(i*16+dx, w-2)*2;
                        sum += FX_TABLE[(p[3]>>4)*64 + (max(p[0],p[1])>>2)];
                    }
                }
                g[i] = (sum+8)>>4;
            }
            blur(g, 1, nx-1);
            blur(g, 1, nx-1);
        }
        if (j < 2) continue;
        for (int t = 0; t < 5; ++t)
            src[t] = GRID + (min(ny-1, max(0, j+t-4))%5)*ROW;
        int current = 0;
        for (int i = 0; i < nx; ++i) {
            int sum = src[0][i]+src[4][i] + 4*(src[1][i]+src[3][i]) + 6*src[2][i];
            current |= cur[i] = (sum+8)>>4;
        }
        cur[nx] = cur[nx-1];
        int first = max(0, j*16-40), last = min(h, j*16-24);
        if ((active | current) && first < last) {
            u8 *start = base + first*stride;
            int span = (last-first-1)*stride + w*2;
            prepare(start, span);
            for (int y = first; y < last; ++y) {
                int f = j == 2 ? 16 : y-first;
                u8 *row = base + y*stride;
                int left = j == 2 ? 16*cur[0] : prev[0]*(16-f)+cur[0]*f;
                for (int i = -1; i < nx; ++i) {
                    int right = j == 2 ? 16*cur[i+1] : prev[i+1]*(16-f)+cur[i+1]*f;
                    if (left | right) {
                        int end = min(w, i*16+24), val = left*16;
                        for (int x = max(0, i*16+8); x < end; x += 2, val += 2*(right-left)) {
                            u8 *p = row + x*2;
                            int glow = amount[(max(p[0],p[1])>>3)*64 + (val>>10)];
                            if (!glow) continue;
                            int lift = (glow*5+4)>>3;
                            p[0] = min(255, p[0]+lift);
                            p[1] = min(255, p[1]+lift);
                            p[2] = max(0, p[2]-((glow*3+4)>>3));
                            p[3] = min(255, p[3]+glow);
                        }
                    }
                    left = right;
                }
            }
            clean(start, span);
        }
        u8 *tmp = prev; prev = cur; cur = tmp;
        active = current;
    }
}

/* Same segment geometry, optical falloff and glyph advances as datestamp v1. */
static const u8 segments[8][4] = {
    {20,18,48,18}, {51,22,51,52}, {51,60,51,90}, {20,94,48,94},
    {17,60,17,90}, {17,22,17,52}, {20,56,48,56}, {24,18,24,30}
};
static const u8 masks[] = {63,6,91,79,102,109,125,7,127,111,128,0};
static const u8 glow[16][4] = {
    {244,252,78,184}, {238,248,70,194}, {230,238,56,212}, {218,224,42,232},
    {204,206,34,246}, {182,186,34,250}, {154,166,38,248}, {124,150,46,244},
    {96,136,54,238}, {72,126,62,230}, {52,118,70,220}, {36,112,78,208},
    {24,108,86,194}, {15,104,94,180}, {9,100,104,166}, {5,98,114,152}
};

static void film(u8 *base, int stride, int scale, const u8 *digits) {
    for (int c = 0; c < 9; ++c) {
        int glyph = digits[c], mask = masks[glyph];
        for (int y = 0; mask && y < 112; ++y) {
            u8 *p = base + y*scale*stride;
            for (int x = 0; x < 68; x += 3-scale, p += 4) {
                int u = x - ((96-y) >> 3), d = 16;
                for (int s = 0; s < 8; ++s) {
                    if (!(mask & (1 << s))) continue;
                    const u8 *r = segments[s];
                    int dx = max(0, max(r[0]-u, u-r[2]));
                    int dy = max(0, max(r[1]-y, y-r[3]));
                    d = min(d, dx + dy - (min(dx,dy) >> 1));
                }
                if (d == 16) continue;
                for (int k = 0; k < 4; ++k) {
                    int delta = glow[d][k ? k : 1] - p[k];
                    if (k < 2 && delta < 0) delta = 0;
                    p[k] += (delta * glow[d][0]) >> 8;
                }
                if (scale == 2) *(u32 *)(p+stride) = *(u32 *)p;
            }
        }
        base += 2 * scale * (glyph == 10 ? 28 : glyph == 11 ? 36 : 56);
    }
}

/* 5x7 columns, bit 0 at the top. 10 = dash, 11 = space, 12 = colon. */
static const u8 font[][5] = {
    {62,81,73,69,62}, {0,66,127,64,0}, {98,81,73,73,70}, {34,65,73,73,54},
    {24,20,18,127,16}, {39,69,69,69,57}, {60,74,73,73,48}, {1,113,9,5,3},
    {54,73,73,73,54}, {6,73,73,41,30}, {8,8,8,8,8}, {0,0,0,0,0}, {0,0,36,0,0}
};

static void pixel(u8 *base, int stride, int scale, const u8 *digits) {
    /* A two-pixel keyline on the shadow side keeps pale backgrounds legible. */
    for (int shadow = 1; shadow >= 0; --shadow) {
        for (int c = 0; c < 16; ++c) {
            for (int x = 0; x < 5; ++x) {
                int bits = font[digits[c]][x];
                for (int y = 0; y < 7; ++y) {
                    if (!(bits & (1 << y))) continue;
                    u8 *p = base + (y*scale + shadow*2)*stride + (6*c+x)*scale*2 + shadow*4;
                    for (int j = 0; j < scale; ++j, p += stride)
                        for (int i = 0; i < scale; i += 2)
                            *(u32 *)(p + i*2) = shadow ? 0x837c2828u : 0x9d46dadau;
                }
            }
        }
    }
}

static void watermark(u8 *base, int stride, int w, int h, int mode) {
    u8 rtc[8];
    read_clock(rtc);
    static const u8 days[] = {31,28,31,30,31,30,31,31,30,31,30,31};
    if (rtc[0] > 99 || !rtc[1] || rtc[1] > 12 || !rtc[2] ||
        rtc[2] > days[rtc[1]-1] + (rtc[1] == 2 && !(rtc[0] & 3)) ||
        rtc[3] > 23 || rtc[4] > 59) return;
    u8 text[16] = {2,0,0,0,10,0,0,10,0,0,11,0,0,12,0,0};
    for (int i = 0; i < 5; ++i) {
        text[2 + i*3] = rtc[i] / 10;
        text[3 + i*3] = rtc[i] % 10;
    }
    int scale, bw, bh;
    if (mode == 1) {
        text[1] = 10;
        text[4] = text[7] = 11;
        scale = w >= 3600 && h >= 2600 ? 2 : 1;
        bw = 448 * scale;
        bh = 112 * scale;
    } else {
        scale = w >= 5000 ? 8 : w >= 3600 ? 6 : 4;
        bw = 95 * scale + 2;
        bh = 7 * scale + 2;
    }
    int x = w - ((w >> 4) & ~1) - bw;
    int y = h - ((h >> 4) & ~1) - bh;
    u8 *start = base + y*stride + 2*x;
    int span = (bh-1)*stride + bw*2;
    prepare(start, span);
    if (mode == 1) film(start, stride, scale, text+1);
    else pixel(start, stride, scale, text);
    clean(start, span);
}

#ifdef FILM_FX
/* One transient sequence per boot. The seed is never written to the journal. */
static u32 frame_seed(void) {
    u8 rtc[8] = {0};
    read_clock(rtc);
    u32 t = (rtc[2]<<17) ^ (rtc[3]<<12) ^ (rtc[4]<<6) ^ rtc[5];
    u32 v = (++BUSY[1] * 0x9e3779b9u) ^ t;
    v = (v ^ (v>>16)) * 0x7feb352du;
    v = (v ^ (v>>15)) * 0x846ca68bu;
    return (v ^ (v>>16)) | 1u;
}

static inline u32 noise(u32 v) {
    v ^= v << 13;
    v ^= v >> 17;
    return v ^ (v << 5);
}

/* A fine triangular component plus a slower, correlated silver clump field.
 * The envelope rolls off at both endpoints. Chroma and padding stay untouched.
 * abs(noise) <= 4*255 + 8*128. At peak gain 116 the output still fits a byte. */
static void silver(u8 *base, int stride, int w, int h, int mode, u32 seed) {
    static const u8 peaks[] = {0, 34, 62, 86, 116};
    static const u8 weights[] = {0, 0, 3, 6, 8};
    int count = (w+3)>>2, weight = weights[mode];
    u8 *field = GRID;
    u8 *gain = GRID + 1616;
    for (int i = 0; i < 256; ++i)
        gain[i] = (peaks[mode]*min(64, min(i,255-i)))>>6;
    for (int i = 0; i <= count; ++i) {
        seed = noise(seed);
        field[i] = seed>>24;
    }
    for (int band = 0; band < h; band += 64) {
        int last = min(h,band+64);
        u8 *start = base + band*stride;
        int span = (last-band-1)*stride + 2*w;
        prepare(start, span);
        for (int y = band; y < last; ++y) {
            if (weight) {
                for (int i = 0; i <= count; ++i) {
                    seed = noise(seed);
                    field[i] = (field[i] + (seed>>24) + ((seed>>8)&1)) >> 1;
                }
            }
            int prev = 0;
            u8 *p = base + y*stride;
            for (int x = 0; x < w; x += 2, p += 4) {
                seed = noise(seed);
                int a = (u8)seed - (u8)(seed>>8);
                int b = (u8)(seed>>16) - (u8)(seed>>24);
                int i = x>>2;
                int shared = weight * (field[i] + field[(x+2)>>2] - 255) >> 1;
                p[0] += ((shared + 3*a + prev)*gain[p[0]] + 2048)>>12;
                p[1] += ((shared + 3*b + a)*gain[p[1]] + 2048)>>12;
                prev = b;
            }
        }
        clean(start, span);
    }
}

/* Fixed-point steps for optical coordinates. Called twice per frame.
 * Supported lengths are 250..4480, so the product fits a word. */
static int norm_step(int n) {
    int step = 0;
    for (int bit = 1<<16; bit; bit >>= 1)
        if ((step + bit)*n <= (1<<24)) step += bit;
    return step;
}

static inline int sq(int a) { return a*a; }

/* One softly feathered edge. Random chooses one of the four named stocks.
 * The perforation print is rounded and fades into the same exposure curve. */
static void leak_edge(u8 *base, int stride, int w, int h, int mode, int style, u32 seed) {
    if (!style) style = 1 + ((seed>>4)&3);
    int right = (seed>>6)&1, center = 144 + (((seed>>8)&1023)*736>>10);
    int phase = (seed>>18)&127;
    int width = style == 1 ? w>>3 : style == 2 ? (w*3)>>3 : w>>2;
    width &= ~1;
    int dx = 2*norm_step(width), dy = norm_step(h);
    int peak = mode == 2 ? 244 : 136;
    /* Split the red fringe and the warmer, brighter core. */
    for (int i = 0; i < 256; ++i) {
        int power = (i*peak)>>8;
        int core = max(0, power-96);
        GRID[3*i] = (power*(style == 3 ? 75 : 124) + core*68 + 128)>>8;
        GRID[3*i+1] = (power*(style == 3 ? 38 : 85) + 128)>>8;
        GRID[3*i+2] = (power*(style == 3 ? 155 : 130) - core*(style == 3 ? 44 : 129) + 128)>>8;
    }
    for (int y = 0; y < h; ++y) {
        int v = (y*dy)>>14;
        int broad = max(0, 256 - (sq(v-center)>>10));
        int narrow = max(0, 256 - (sq(v-center)>>7));
        int outer = 112 + ((broad*3 + narrow*6)>>4);
        int slot_y = max(0, __builtin_abs(((v+phase)&127)-64)-21);
        u8 *edge = base + y*stride + (right ? 2*(w-width) : 0);
        prepare(edge, width*2);
        for (int x = 0, fx = 0; x < width; x += 2, fx += dx) {
            int u = fx>>16;
            if (u >= outer) break;
            int energy = (sq(outer-u)+128)>>8;
            if (style == 4 && u < 94) {
                int slot_x = max(0, __builtin_abs(u-50)-13);
                int slot = max(0, 200 - ((sq(slot_y)+sq(slot_x))>>1));
                energy += (slot*(256-energy))>>8;
            }
            if (!energy) continue;
            const u8 *color = GRID + 3*min(255,energy);
            u8 *p = edge + 2*(right ? width-2-x : x);
            int headroom = 255 - ((p[0]+p[1])>>1);
            p[0] += ((255-p[0])*color[0]+128)>>8;
            p[1] += ((255-p[1])*color[0]+128)>>8;
            p[2] = max(0, p[2]-((headroom*color[1]+128)>>8));
            p[3] = min(255, p[3]+((headroom*color[2]+128)>>8));
        }
        clean(edge, width*2);
    }
}
#endif

#ifdef FILM_FX
/* 独立洁净室行带保边美颜（零外部代码，仅复用现有 3,080 B GRID）。
 * 水平每 4 个像素对 (8 px) 采样 1 点亮度均值，3 行滚动缓冲 = 3 × 768 = 2,304 B。 */
#define BEAUTY_STRIDE 768
_Static_assert(3 * BEAUTY_STRIDE <= 0xc08, "beauty scratch overflow");

static void skin_beauty(u8 *base, int stride, int w, int h, int level) {
    int cw = (w + 7) >> 3;
    if (cw > BEAUTY_STRIDE) cw = BEAUTY_STRIDE;
    int edge_lim = level == 2 ? 36 : 28;
    int blend_k = level == 2 ? 176 : 120;
    int lift_k = level == 2 ? 22 : 12;
    int cb_add = level == 2 ? 2 : 1;
    int glow_k = level == 2 ? 28 : 0;

    for (int y = 0; y < h; ++y) {
        if (y == 0) {
            for (int r = 0; r < 3 && r < h; ++r) {
                prepare(base + r * stride, 2 * w);
                u8 *g = GRID + (r % 3) * BEAUTY_STRIDE;
                const u8 *src = base + r * stride;
                for (int cx = 0; cx < cw; ++cx) {
                    int px = cx << 3;
                    int sum = 0;
                    for (int k = 0; k < 4; ++k) {
                        int sx = min(w - 2, px + k * 2);
                        sum += src[sx * 2] + src[sx * 2 + 1];
                    }
                    g[cx] = (u8)((sum + 4) >> 3);
                }
            }
        } else if (y + 1 < h) {
            int nr = y + 1;
            prepare(base + nr * stride, 2 * w);
            u8 *g = GRID + (nr % 3) * BEAUTY_STRIDE;
            const u8 *src = base + nr * stride;
            for (int cx = 0; cx < cw; ++cx) {
                int px = cx << 3;
                int sum = 0;
                for (int k = 0; k < 4; ++k) {
                    int sx = min(w - 2, px + k * 2);
                    sum += src[sx * 2] + src[sx * 2 + 1];
                }
                g[cx] = (u8)((sum + 4) >> 3);
            }
        }

        const u8 *gp = GRID + (max(0, y - 1) % 3) * BEAUTY_STRIDE;
        const u8 *gc = GRID + (y % 3) * BEAUTY_STRIDE;
        const u8 *gn = GRID + (min(h - 1, y + 1) % 3) * BEAUTY_STRIDE;
        u8 *row = base + y * stride;
        prepare(row, 2 * w);
        int dirty = 0;

        for (int x = 0; x < w; x += 2) {
            u8 *p = row + x * 2;
            int cb = p[2], cr = p[3];
            /* 非肤色快速早退：确保背景、蓝天、文字 100% 比特无损 */
            if (cb < 82 || cb > 128 || cr < 132 || cr > 174) continue;
            int y0 = p[0], y1 = p[1];
            int ym = (y0 + y1 + 1) >> 1;
            if (ym < 48 || ym > 248) continue;

            int sd = 5 * __builtin_abs(cb - 108) + 6 * __builtin_abs(cr - 150);
            if (sd >= 140) continue;
            int sw = sd <= 72 ? 255 : ((140 - sd) * 255) / 68;
            if (ym < 72) sw = (sw * (ym - 48)) / 24;
            else if (ym > 230) sw = (sw * (248 - ym)) / 18;
            if (sw <= 0) continue;

            int cx = x >> 3;
            int c0 = max(0, cx - 1), c2 = min(cw - 1, cx + 1);
            int y_ref = (gp[cx] + gn[cx] + gc[c0] + gc[c2] + 4 * gc[cx] + 4) >> 3;

            int prev_y0 = x > 0 ? p[-3] : y0;
            int next_y1 = x + 2 < w ? p[4] : y1;
            int loc0 = (prev_y0 + 2 * y0 + y1 + 2 * y_ref + 3) / 6;
            int loc1 = (y0 + 2 * y1 + next_y1 + 2 * y_ref + 3) / 6;

            int d0 = loc0 - y0, ad0 = __builtin_abs(d0);
            if (ad0 < edge_lim) {
                int ew = ((edge_lim - ad0) * 255) / edge_lim;
                int w0 = (sw * ew * blend_k) >> 16;
                y0 += (d0 * w0 + 128) >> 8;
            }
            int d1 = loc1 - y1, ad1 = __builtin_abs(d1);
            if (ad1 < edge_lim) {
                int ew = ((edge_lim - ad1) * 255) / edge_lim;
                int w1 = (sw * ew * blend_k) >> 16;
                y1 += (d1 * w1 + 128) >> 8;
            }

            /* 中间调通透提亮 + 档位 2 柔光漫射 */
            int t0 = (lift_k * ((sw * (255 - y0)) >> 8)) >> 8;
            int t1 = (lift_k * ((sw * (255 - y1)) >> 8)) >> 8;
            if (glow_k && y_ref > 152) {
                int gl = ((y_ref - 152) * glow_k * sw) >> 16;
                t0 += ((255 - y0) * gl + 128) >> 8;
                t1 += ((255 - y1) * gl + 128) >> 8;
            }
            p[0] = (u8)min(255, max(0, y0 + t0));
            p[1] = (u8)min(255, max(0, y1 + t1));
            p[2] = (u8)min(255, cb + ((cb_add * sw + 128) >> 8));
            dirty = 1;
        }
        if (dirty) clean(row, 2 * w);
    }
}
#endif

__attribute__((section(".text.entry")))
void photo_effects(const Frame *desc, u32 flags) {
    int level = flags & 3, halo = (flags >> 4) & 3, stamp = flags >> 8;
    if (halo && __atomic_load_n(FX_READY, __ATOMIC_ACQUIRE) != 1) halo = 0;
#ifdef FILM_FX
    int grain = (flags >> 13) & 7, leak = (flags >> 2) & 3;
    int style = (flags >> 10) & 7, rate = (flags >> 6) & 3;
    int beauty = (flags >> 16) & 3;
    stamp &= 3;
    if (grain > 4 || style > 4 || leak > 2 || rate > 2 || stamp > 2 || beauty > 2) return;
    /* Stock property 0x2f. Only run silver when Fuji grain is explicitly OFF. */
    if (grain && *(volatile u8 *)STOCK_GRAIN != 2) grain = 0;
    if ((!level && !stamp && !halo && !grain && !leak && !beauty) ||
#else
    if ((!level && !stamp && !halo) || (flags & 0xcc) || stamp > 2 ||
#endif
        (uintptr_t)desc < 0x01000000 || (uintptr_t)desc > 0xf0000000u - sizeof(Frame) ||
        ((uintptr_t)desc & 3)) return;
    u32 w = desc->w, h = desc->h, s = desc->stride, x = desc->x, y = desc->y;
    uintptr_t data = (uintptr_t)desc->data;
    if (w < 2000 || w > 6400 || h < 1000 || h > 4480 || s > 8192 ||
        x > 4096 || y > 2048 || x+w > s || ((x | w | s) & 1) || (data & 7) ||
        data < 0x04000000 || data > 0xf0000000u - 2*((y+h-1)*s+x+w)) return;
    u32 idle = 0;
    if (!__atomic_compare_exchange_n(BUSY, &idle, 1, 0, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED))
        return;
    u8 *base = (u8 *)(data + 2*(y*s+x));
    if (halo) halation(base, 2*s, w, h, halo);
    if (level) black_mist(base, 2*s, w, h, level*36);
#ifdef FILM_FX
    if (beauty) skin_beauty(base, 2*s, w, h, beauty);
    if (leak || grain) {
        u32 seed = frame_seed();
        if (leak && !((seed>>1) & ((1u<<rate)-1)))
            leak_edge(base, 2*s, w, h, leak, style, seed);
        if (grain) silver(base, 2*s, w, h, grain, seed);
    }
#endif
    if (stamp) watermark(base, 2*s, w, h, stamp);
    __atomic_store_n(BUSY, 0, __ATOMIC_RELEASE);
}
