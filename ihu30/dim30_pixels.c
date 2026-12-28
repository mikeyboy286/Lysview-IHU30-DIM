/* SPDX-License-Identifier: GPL-2.0-only
 * DriveView DIM: independent 3.0 map-frame preparation. Host/bench only.
 * References (geometry, not copied implementation): view/map.c (640x384
 * CarPlay map) and auto/src/cluster.h (640x480 IHU 3.0 surface).
 * No firmware, hardware API, framebuffer address or process memory access.
 * Caller may only pass ordinary owned memory, never a live vehicle surface.
 * The future display backend must separately verify ownership, geometry,
 * buffer format and restoration. IHU 3.0 CarPlay stream negotiation remains
 * unimplemented. This file is intentionally outside the app build.
 */
#include <stdint.h>
#include <stddef.h>
#include <string.h>

enum { MAP_WIDTH=640, MAP_HEIGHT=384, DIM_WIDTH=640, DIM_HEIGHT=480,
       DIM_ROW=4*DIM_WIDTH, DIM_BYTES=DIM_ROW*DIM_HEIGHT,
       MAP_TOP=(DIM_HEIGHT-MAP_HEIGHT)/2 };

typedef struct { const uint8_t *data; size_t length, stride; } map_plane;

static int fits(map_plane p, size_t width, size_t rows) {
    return p.data && p.length>=width && p.stride>=width &&
           (rows==1 || p.stride<=(p.length-width)/(rows-1));
}
static int separate(const uint8_t *a, size_t an, const uint8_t *b, size_t bn) {
    uintptr_t x=(uintptr_t)a, y=(uintptr_t)b;
    return x<=y ? y-x>=an : x-y>=bn;
}
static uint8_t clamp8(int n) { return (uint8_t)(n<0?0:n>255?255:n); }
/* Limited-range BT.601 test contract. Reject unexpected dimensions, short
 * planes, undersized output and aliasing before touching the destination.
 * Center map at native scale: 48 black rows above/below, no stretching.
 * Output byte order B,G,R,A; colorimetry must be confirmed on real streams.
 */
int dim30_prepare_frame(unsigned w, unsigned h, map_plane y, map_plane u,
                        map_plane v, uint8_t *out, size_t capacity) {
    if (w!=MAP_WIDTH || h!=MAP_HEIGHT || !out || capacity<DIM_BYTES ||
        !fits(y,w,h) || !fits(u,w/2,h/2) || !fits(v,w/2,h/2) ||
        !separate(out,DIM_BYTES,y.data,y.length) ||
        !separate(out,DIM_BYTES,u.data,u.length) ||
        !separate(out,DIM_BYTES,v.data,v.length)) return 0;
    for (unsigned r=0; r<DIM_HEIGHT; ++r) {
        uint8_t *dst=out+(size_t)r*DIM_ROW;
        if (r<MAP_TOP || r>=MAP_TOP+h) {
            for (unsigned x=0; x<w; ++x) {
                dst[4*x]=dst[4*x+1]=dst[4*x+2]=0; dst[4*x+3]=255;
            }
            continue;
        }
        unsigned row=r-MAP_TOP;
        const uint8_t *yy=y.data+row*y.stride;
        const uint8_t *uu=u.data+(row/2)*u.stride;
        const uint8_t *vv=v.data+(row/2)*v.stride;
        for (unsigned x=0; x<w; ++x) {
            int l=298*((int)yy[x]-16), b=(int)uu[x/2]-128, c=(int)vv[x/2]-128;
            dst[4*x]=clamp8((l+516*b+128)/256);
            dst[4*x+1]=clamp8((l-100*b-208*c+128)/256);
            dst[4*x+2]=clamp8((l+409*c+128)/256);
            dst[4*x+3]=255;
        }
    }
    return 1;
}

#ifdef DIM30_PIXELS_TEST
#include <assert.h>
#include <stdio.h>
#define Y_STRIDE (MAP_WIDTH+16)
#define UV_STRIDE (MAP_WIDTH/2+8)
static uint8_t yy[Y_STRIDE*MAP_HEIGHT], uu[UV_STRIDE*MAP_HEIGHT/2], vv[UV_STRIDE*MAP_HEIGHT/2];
static uint8_t dst[DIM_BYTES+2];
static void eq(unsigned x,unsigned y,unsigned b,unsigned g,unsigned r) {
    const uint8_t *p=dst+1+(size_t)y*DIM_ROW+4*x;
    assert(p[0]==b && p[1]==g && p[2]==r && p[3]==255);
}
int main(void) {
    map_plane y={yy,sizeof yy,Y_STRIDE}, u={uu,sizeof uu,UV_STRIDE}, v={vv,sizeof vv,UV_STRIDE};
    memset(yy,235,sizeof yy); memset(uu,128,sizeof uu); memset(vv,128,sizeof vv);
    memset(dst,0xA5,sizeof dst);
    assert(dim30_prepare_frame(640,384,y,u,v,dst+1,DIM_BYTES));
    eq(0,0,0,0,0); eq(639,47,0,0,0); eq(0,48,255,255,255);
    eq(639,431,255,255,255); eq(0,432,0,0,0); eq(639,479,0,0,0);
    assert(dst[0]==0xA5 && dst[DIM_BYTES+1]==0xA5);
    memset(yy,81,sizeof yy); memset(uu,90,sizeof uu); memset(vv,240,sizeof vv);
    assert(dim30_prepare_frame(640,384,y,u,v,dst+1,DIM_BYTES));
    eq(0,48,0,0,255); eq(639,431,0,0,255);
    memset(dst,0xA5,sizeof dst);
    assert(!dim30_prepare_frame(640,480,y,u,v,dst+1,DIM_BYTES));
    assert(!dim30_prepare_frame(640,384,y,u,v,dst+1,DIM_BYTES-1));
    y.length=100; assert(!dim30_prepare_frame(640,384,y,u,v,dst+1,DIM_BYTES));
    y.length=sizeof yy; y.stride=SIZE_MAX;
    assert(!dim30_prepare_frame(640,384,y,u,v,dst+1,DIM_BYTES));
    y.stride=Y_STRIDE; u.data=dst+1;
    assert(!dim30_prepare_frame(640,384,y,u,v,dst+1,DIM_BYTES));
    for(size_t i=0;i<sizeof dst;i++) assert(dst[i]==0xA5);
    puts("PASS: native 640x384 map to 640x480 BGRA, padding, colors, bounds and isolation (host only).");
    return 0;
}
#endif
