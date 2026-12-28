/* DriveView DIM - isolated map lifecycle port, based on the behaviour of the
 * upstream IHU 3.2 map.c, adapted for an independent IHU 3.0 decoder/backend.
 * BENCH ONLY: no vehicle backend is implemented or selected here. There are
 * deliberately no addresses, hooks, register writes or car APIs in this file.
 * Compile tests: cc -std=c99 -Wall -Wextra -Werror -pedantic
 *   -DDIM30_CONTROLLER_TEST dim30_controller.c -o dim30_ctl && ./dim30_ctl
 */
#include "dim30_native.c"

enum { MAP30_W = 640, MAP30_H = 384, MAP30_STALE_MS = 1000 };
typedef enum {
    MAP30_OFF, MAP30_UNSUPPORTED, MAP30_WAIT, MAP30_LIVE, MAP30_STOPPED
} map30_status;

/* A future backend must provide a genuinely independent decoder (never the
 * center display's decoder) and a validated, reversible dedicated map surface.
 * No production backend is included. Only the bench test supplies callbacks.
 * open/packet are decoder-only. present is called ONLY after a decoded frame.
 * Even a failed present may have acquired a surface, so restore is mandatory.
 */
typedef struct {
    void *ctx;
    int (*open)(void *ctx);
    int (*packet)(void *ctx, int config, const uint8_t *bytes, size_t count);
    int (*present)(void *ctx);  /* only return success if a complete frame exists */
    void (*restore)(void *ctx);
    void (*close)(void *ctx);
} map30_bench_backend;

typedef struct {
    dim30_rx rx;
    map30_bench_backend backend;
    map30_status status;
    uint32_t last_frame;
    int opened, acquired;
} map30_controller;

void map30_init(map30_controller *c) {
    memset(c,0,sizeof *c); dim30_init(&c->rx); c->status=MAP30_OFF;
}
static void release(map30_controller *c) {
    if (c->acquired) { c->acquired=0; c->backend.restore(c->backend.ctx); }
    if (c->opened) { c->opened=0; c->backend.close(c->backend.ctx); }
}
static void stop(map30_controller *c) {
    release(c); dim30_lost(&c->rx,c->rx.session,DIM30_STREAM); c->status=MAP30_STOPPED;
}
void map30_end(map30_controller *c) {
    release(c); dim30_init(&c->rx); c->status=MAP30_OFF;
}
/* There is no vehicle-compatible profile in this source tree. Normal runtime
 * calls this function and receives UNSUPPORTED without invoking any backend.
 * A real firmware/board profile must be established separately, not guessed.
 */
map30_status map30_vehicle_request(map30_controller *c) {
    map30_end(c); c->status=MAP30_UNSUPPORTED; return c->status;
}

#ifdef DIM30_CONTROLLER_TEST
/* This constructor is intentionally available only to host tests. It cannot
 * be called from a production IHU app or provide a way to bypass checks. */
static int map30_bench_start(map30_controller *c, map30_bench_backend b, uint32_t session) {
    map30_end(c);
    if (!b.open || !b.packet || !b.present || !b.close || !b.restore) {
        c->status=MAP30_UNSUPPORTED; return 0;
    }
    c->backend=b; dim30_connect(&c->rx,session); c->status=MAP30_WAIT; return 1;
}
#endif

/* On the selected session only. Decoder/display callbacks run synchronously
 * on one owner thread. The caller supplies distinct input and scratch memory.
 * The transport must already have authenticated and decrypted its input.
 */
void map30_packet(map30_controller *c,uint32_t session,unsigned stream,unsigned kind,
                  const uint8_t *p,size_t n,uint8_t *scratch,size_t cap,uint32_t now) {
    size_t written=0; dim30_result r;
    if (c->status!=MAP30_WAIT && c->status!=MAP30_LIVE) return;
    r=dim30_receive(&c->rx,session,stream,kind,p,n,scratch,cap,&written);
    if (r==DIM30_ERROR) { stop(c); return; }
    if (r==DIM30_IGNORE) return;
    if (r==DIM30_CONFIG) {
        release(c); c->status=MAP30_WAIT;
        /* A failed open can have allocated partially. close must be safe
         * after any attempted open, which also makes failure fail closed. */
        c->opened=1;
        if (!c->backend.open(c->backend.ctx)) { stop(c); return; }
        if (!c->backend.packet(c->backend.ctx,1,scratch,written)) stop(c);
        return;
    }
    if (!c->opened || !c->backend.packet(c->backend.ctx,0,scratch,written)) { stop(c); return; }
    /* A backend is responsible for SPS limits and rejecting decode errors;
       packet returning success means a complete, validated displayed frame. */
    c->acquired=1;
    if (!c->backend.present(c->backend.ctx)) { stop(c); return; }
    c->last_frame=now; c->status=MAP30_LIVE;
}

void map30_disconnect(map30_controller *c,uint32_t session) {
    if (c->rx.state!=DIM30_DISCONNECTED && c->rx.session==session) map30_end(c);
}
void map30_loss(map30_controller *c,uint32_t session,unsigned stream) {
    if ((c->status==MAP30_WAIT || c->status==MAP30_LIVE) &&
        c->rx.session==session && stream==DIM30_STREAM) stop(c);
}
void map30_tick(map30_controller *c,uint32_t now) {
    /* unsigned subtraction handles an ordinary 32-bit tick rollover. */
    if (c->status==MAP30_LIVE && now-c->last_frame>=MAP30_STALE_MS) stop(c);
}

#ifdef DIM30_CONTROLLER_TEST
#include <assert.h>
#include <stdio.h>
typedef struct { int opens, config, frames, shows, restores, closes, fail_show, fail_decode; } fake;
static int open_map(void *p) { ((fake *)p)->opens++; return 1; }
static int packet(void *p,int config,const uint8_t *b,size_t n) {
    fake *f=p;
    assert(n>=5 && b[0]==0 && b[1]==0 && b[2]==0 && b[3]==1);
    if (config) f->config++; else f->frames++;
    return !f->fail_decode;
}
static int show(void *p) { fake *f=p; f->shows++; return !f->fail_show; }
static void restore(void *p) { ((fake *)p)->restores++; }
static void close_map(void *p) { ((fake *)p)->closes++; }
int main(void) {
    const uint8_t cfg[]={1,66,0,30,255,225,0,4,0x67,66,0,30,1,0,2,0x68,0xce};
    const uint8_t key[]={0,0,0,2,0x65,0xaa}, inter[]={0,0,0,2,0x41,0xbb};
    uint8_t scratch[64]; map30_controller c; fake f={0};
    map30_bench_backend b={&f,open_map,packet,show,restore,close_map};
    map30_init(&c);
    assert(map30_vehicle_request(&c)==MAP30_UNSUPPORTED && !f.opens && !f.shows);
#define SEND(s,k,p,t) map30_packet(&c,7,(s),(k),(p),sizeof(p),scratch,sizeof(scratch),(t))
    SEND(111,1,cfg,0); assert(!f.opens && !f.shows);
    assert(map30_bench_start(&c,b,7));
    SEND(110,1,cfg,0); assert(!f.opens);
    SEND(111,1,cfg,1); assert(f.opens==1 && f.config==1 && !f.shows);
    SEND(111,0,inter,2); assert(!f.shows);
    SEND(111,0,key,3); assert(c.status==MAP30_LIVE && f.shows==1);
    map30_loss(&c,7,110); assert(c.status==MAP30_LIVE);
    map30_tick(&c,1003); assert(c.status==MAP30_STOPPED && f.restores==1 && f.closes==1);
    SEND(111,0,key,1004); assert(f.shows==1);
    map30_end(&c); assert(f.restores==1 && f.closes==1);
    assert(map30_bench_start(&c,b,7)); SEND(111,1,cfg,10);
    f.fail_show=1; SEND(111,0,key,11);
    assert(c.status==MAP30_STOPPED && f.restores==2 && f.closes==2);
    f.fail_show=0; assert(map30_bench_start(&c,b,7)); SEND(111,1,cfg,20);
    SEND(111,0,key,21); map30_disconnect(&c,8); assert(c.status==MAP30_LIVE);
    map30_disconnect(&c,7); assert(c.status==MAP30_OFF && f.restores==3 && f.closes==3);
    assert(map30_bench_start(&c,b,7)); SEND(111,1,cfg,30);
    f.fail_decode=1; SEND(111,0,key,31);
    assert(c.status==MAP30_STOPPED && f.restores==3 && f.closes==4);
    puts("DIM30 control: fail-closed, stream isolation, keyframe, stale-frame and restore tests passed (bench only).");
    return 0;
}
#endif
