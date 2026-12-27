/* Offline CPU accelerator for the fixed, verified X-H1 mode 0 layout.
 * No firmware, device access, trained weights or camera ABI in this file.
 * Input arrays are prepared and bounded by af_mode0_angles.Scanner. */
#include <stdint.h>
#include <stddef.h>

typedef struct {
    int32_t off[6]; /* byte offsets, including the response channel and plane */
    int32_t level;
    int32_t diagonal;
    int32_t threshold;
} Feature;

_Static_assert(sizeof(Feature)==9*sizeof(int32_t), "unexpected padding");

static inline int stage(const uint8_t *const origin[3], const Feature *f,
                        const int8_t *weights, const uint8_t *small,
                        const uint8_t *large, int first, int last,
                        int *total, int *margin) {
    int score = 0, low = 32767;
    for (int i=first; i<last; ++i) {
        const uint8_t *src=origin[f[i].level];
        const int32_t *k=f[i].off;
        int a=src[k[0]], b=src[k[1]], c=src[k[2]];
        int d=src[k[3]], e=src[k[4]], g=src[k[5]];
        unsigned idx;
        if (f[i].diagonal) {
            int x=b+c-2*a, y=d+e-2*a, z=b+d-2*g;
            idx=large[((x+30)*61+y+30)*61+z+30];
        } else {
            idx=small[((a-b+15)*31+c-d+15)*31+e-g+15];
        }
        score += weights[i*128+idx];
        int delta=score-f[i].threshold;
        if (delta<0) return 0;
        if (delta<low) low=delta;
    }
    *total=score;
    *margin=low;
    return first==0 || score>=0;
}

/* One shared gate for five independent long/short pairs. Return -1 to retry
 * with more space. Never silently clip or use NMS at the scoring boundary. */
int32_t scan_mode0(const uint8_t *pixels, const Feature *f, const int8_t *weights,
                  const uint8_t *small, const uint8_t *large, const int32_t *cuts,
                  const int32_t *width, int height, int32_t *out, int capacity) {
    int count=0;
    for (int y=0; y<=height-32; ++y) {
        for (int x=0; x<=width[0]-32; ++x) {
            const uint8_t *origin[3];
            for (int l=0; l<3; ++l)
                origin[l]=pixels+4*((y>>l)*width[l]+(x>>l));
            int s0,m0;
            if (!stage(origin,f,weights,small,large,0,cuts[1],&s0,&m0)) continue;
            for (int pair=1; pair<11; pair+=2) {
                int s1,m1,s2,m2;
                if (!stage(origin,f,weights,small,large,cuts[pair],cuts[pair+1],&s1,&m1)) continue;
                if (!stage(origin,f,weights,small,large,cuts[pair+1],cuts[pair+2],&s2,&m2)) continue;
                if (count>=capacity) return -1;
                int32_t *row=out+9*count++;
                row[0]=pair; row[1]=x; row[2]=y;
                row[3]=s0; row[4]=s1; row[5]=s2;
                row[6]=m0; row[7]=m1; row[8]=m2;
            }
        }
    }
    return count;
}
