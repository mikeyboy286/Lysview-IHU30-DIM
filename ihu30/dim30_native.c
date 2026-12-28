/* DriveView DIM - portable native stream-111 receiver (BENCH ONLY).
 * Input must already be authenticated and decrypted by a future, verified
 * IHU 3.0 transport. No DiPO hooks, device IO, display writes or key requests.
 * Not a vehicle build target. Caller owns buffers and the separate decoder.
 * Build the synthetic tests: cc -std=c99 -Wall -Wextra -Werror
 *   -DDIM30_TEST dim30_native.c -o dim30_test && ./dim30_test
 */
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum { DIM30_STREAM = 111, DIM30_SETTINGS = 1, DIM30_PICTURE = 0 };
enum { DIM30_MAX_CONFIG = 512, DIM30_MAX_PICTURE = 512 * 1024 };
typedef enum { DIM30_DISCONNECTED, DIM30_WAIT_CONFIG, DIM30_WAIT_IDR,
               DIM30_RUNNING, DIM30_FAILED } dim30_state;
typedef enum { DIM30_ERROR = -1, DIM30_IGNORE = 0, DIM30_CONFIG = 1,
               DIM30_FRAME = 2 } dim30_result;
typedef struct { dim30_state state; uint32_t session; unsigned width; } dim30_rx;

void dim30_init(dim30_rx *rx) { memset(rx, 0, sizeof *rx); }
void dim30_connect(dim30_rx *rx, uint32_t session) {
    if (rx->state != DIM30_DISCONNECTED && rx->session == session) return;
    rx->session = session; rx->width = 0; rx->state = DIM30_WAIT_CONFIG;
}
void dim30_disconnect(dim30_rx *rx, uint32_t session) {
    if (rx->session == session) dim30_init(rx);
}
static dim30_result fail(dim30_rx *rx) {
    rx->state = DIM30_FAILED; rx->width = 0; return DIM30_ERROR;
}
void dim30_lost(dim30_rx *rx, uint32_t session, unsigned stream) {
    if (stream == DIM30_STREAM && rx->session == session &&
        rx->state != DIM30_DISCONNECTED) (void)fail(rx);
}

static unsigned nal_type(const uint8_t *p, size_t n) {
    unsigned t;
    if (!n || (p[0] & 0x80)) return 0;
    t = p[0] & 31u; return t >= 1u && t <= 23u ? t : 0;
}

/* No output is published until the whole record has been verified. A NULL
 * output performs the validation pass. Input/output must not overlap. */
static int append(const uint8_t *p, size_t n, uint8_t *out,
                  size_t cap, size_t *used) {
    static const uint8_t start[] = {0,0,0,1};
    if (*used > cap || cap - *used < 4 || n > cap - *used - 4) return 0;
    if (out) {
        memcpy(out + *used, start, 4);
        memcpy(out + *used + 4, p, n);
    }
    *used += 4 + n; return 1;
}

static int config_record(const uint8_t *p, size_t n, uint8_t *out,
                         size_t cap, size_t *written, unsigned *width) {
    size_t pos = 6, used = 0; unsigned set, count, i;
    if (!p || n < 8 || n > DIM30_MAX_CONFIG || p[0] != 1 ||
        (p[4] & 0xfc) != 0xfc || (p[5] & 0xe0) != 0xe0) return 0;
    *width = (p[4] & 3u) + 1u;
    if (*width == 3) return 0;
    for (set = 0; set < 2; ++set) {
        if (set && pos >= n) return 0;
        count = set ? p[pos++] : p[5] & 31u;
        if (!count) return 0;
        for (i = 0; i < count; ++i) {
            size_t len;
            if (n - pos < 2) return 0;
            len = (size_t)p[pos] * 256u + p[pos + 1]; pos += 2;
            if (len > n - pos || nal_type(p + pos, len) != 7 + set ||
                !append(p + pos, len, out, cap, &used)) return 0;
            pos += len;
        }
    }
    if (pos != n) return 0; /* unknown extensions require a validated capture */
    *written = used; return 1;
}

static int picture_record(const uint8_t *p, size_t n, unsigned width,
                          uint8_t *out, size_t cap, size_t *written, int *idr) {
    size_t pos = 0, used = 0; int inter = 0;
    *idr = 0;
    if (!p || !n || n > DIM30_MAX_PICTURE ||
        (width != 1 && width != 2 && width != 4)) return 0;
    while (pos < n) {
        uint32_t len = 0; unsigned i, type;
        if (n - pos < width) return 0;
        for (i = 0; i < width; ++i) len = (len << 8) | p[pos++];
        if (len > n - pos || !(type = nal_type(p + pos, len))) return 0;
        *idr |= type == 5; inter |= type >= 1 && type <= 4;
        if (!append(p + pos, len, out, cap, &used)) return 0;
        pos += len;
    }
    if (*idr && inter) return 0;
    *written = used; return 1;
}

/* Caller supplies independent input/output buffers; call on one receiver
 * thread. Result describes ONLY the buffer provided by the caller. A decoder
 * must still validate SPS dimensions, profile and actual decoded output. */
dim30_result dim30_receive(dim30_rx *rx, uint32_t session, unsigned stream,
                           unsigned kind, const uint8_t *p, size_t n,
                           uint8_t *out, size_t cap, size_t *written) {
    size_t len = 0; unsigned width = 0; int idr = 0;
    *written = 0;
    if (stream != DIM30_STREAM || session != rx->session ||
        rx->state == DIM30_DISCONNECTED || rx->state == DIM30_FAILED) return DIM30_IGNORE;
    if (kind != DIM30_SETTINGS && kind != DIM30_PICTURE) return DIM30_IGNORE;
    if (kind == DIM30_PICTURE && rx->state == DIM30_WAIT_CONFIG) return DIM30_IGNORE;
    if (!out) return fail(rx);
    if (cap > DIM30_MAX_PICTURE) cap = DIM30_MAX_PICTURE;
    if (kind == DIM30_SETTINGS) {
        if (!config_record(p,n,NULL,cap,&len,&width) ||
            !config_record(p,n,out,cap,&len,&width)) return fail(rx);
        rx->width = width; rx->state = DIM30_WAIT_IDR;
        *written = len; return DIM30_CONFIG;
    }
    if (!picture_record(p,n,rx->width,NULL,cap,&len,&idr)) return fail(rx);
    if (rx->state == DIM30_WAIT_IDR && !idr) return DIM30_IGNORE;
    if (!picture_record(p,n,rx->width,out,cap,&len,&idr)) return fail(rx);
    rx->state = DIM30_RUNNING; *written = len; return DIM30_FRAME;
}

#ifdef DIM30_TEST
#include <assert.h>
#include <stdio.h>
int main(void) {
    const uint8_t cfg[] = {1,66,0,30,255,225,0,4,0x67,66,0,30,1,0,2,0x68,0xce};
    const uint8_t key[] = {0,0,0,2,0x65,0xaa};
    const uint8_t inter[] = {0,0,0,2,0x41,0xbb};
    const uint8_t bad[] = {0,0,0,9,0x65};
    const uint8_t mixed[] = {0,0,0,1,0x65,0,0,0,1,0x41};
    uint8_t cfg2[sizeof cfg], out[64]; size_t n; dim30_rx r;
    dim30_init(&r); dim30_connect(&r,1);
#define R(s,k,p) dim30_receive(&r,1,(s),(k),(p),sizeof(p),out,sizeof(out),&n)
    assert(R(110,1,cfg) == DIM30_IGNORE && r.state == DIM30_WAIT_CONFIG && n == 0);
    assert(R(111,0,key) == DIM30_IGNORE && n == 0);
    assert(R(111,1,cfg) == DIM30_CONFIG && n == 14 && r.width == 4);
    assert(R(111,0,inter) == DIM30_IGNORE && n == 0);
    assert(R(111,0,key) == DIM30_FRAME && n == 6 && out[3] == 1 && out[4] == 0x65);
    assert(R(111,0,inter) == DIM30_FRAME && r.state == DIM30_RUNNING);
    dim30_lost(&r,1,110); assert(r.state == DIM30_RUNNING);
    memset(out,0xa5,sizeof out);
    assert(R(111,0,bad) == DIM30_ERROR && n == 0 && out[0] == 0xa5);
    dim30_connect(&r,1); assert(R(111,1,cfg) == DIM30_IGNORE);
    dim30_disconnect(&r,1); dim30_connect(&r,1);
    assert(R(111,1,cfg) == DIM30_CONFIG);
    assert(R(111,0,mixed) == DIM30_ERROR && n == 0);
    dim30_disconnect(&r,1); dim30_connect(&r,1);
    memcpy(cfg2,cfg,sizeof cfg); cfg2[4] = 254;
    assert(R(111,1,cfg2) == DIM30_ERROR && n == 0);
    dim30_disconnect(&r,1); dim30_connect(&r,1);
    assert(R(111,1,cfg) == DIM30_CONFIG);
    assert(dim30_receive(&r,1,111,0,key,sizeof key,out,5,&n) == DIM30_ERROR && n == 0);
    dim30_connect(&r,2); assert(R(111,1,cfg) == DIM30_IGNORE);
    dim30_lost(&r,2,111); assert(r.state == DIM30_FAILED);
    dim30_disconnect(&r,1); assert(r.state == DIM30_FAILED);
    dim30_disconnect(&r,2); assert(r.state == DIM30_DISCONNECTED);
    puts("DIM30 native synthetic stream tests passed (no vehicle access).");
    return 0;
}
#endif
