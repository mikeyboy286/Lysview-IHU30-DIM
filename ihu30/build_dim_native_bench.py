#!/usr/bin/env python3
"""IHU 3.0 standalone native DIM decoder bench, GPL-2.0-only.

Uses the actual Cortex-A9 software H.264 decoder from ihu30/h264, the
stream-111 receiver and the 640x480 pixel adapter. This is a separate process:
no global decoder state is shared with the full-screen CarPlay app. Input is a
synthetic compile-time fixture ONLY. The destination is an owned RAM buffer.
There is no DiPO hook, graphics DLL, device output or Homebrew manifest.
The resulting PE is a bench artifact, not a released vehicle app.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
IHU=ROOT/'ihu30'
OUT=ROOT/'build'/'dim30-native-bench'
SDK=ROOT/'ihu'/'openihu'
PORT=IHU/'h264'
FF=ROOT/'auto'/'third_party'/'ffmpeg'
LIBC=ROOT/'ihu'/'libc'
sys.path.insert(0,str(ROOT/'ihu'))
import toolchain

C=r'''
/* Native standalone execution harness. Never link to the main player. */
#include <ihu/ihu.h>
#include "h264/h264.h"
#include "dim30_native.c"
#include "dim30_pixels.c"
#include "fixture.h"

static HANDLE done;
static void (*decode_worker)(int);
static volatile unsigned finished, converted, checksum;
static volatile int outcome;
static uint8_t packet[DIM30_MAX_PICTURE+H264_PADDING];
static uint8_t frame[DIM_BYTES];  /* ordinary process memory, not a video surface */

void *h264_event(void) { return CreateEventW(0,0,0,0); }
void h264_set(void *e) { SetEvent(e); }
int h264_wait(void *e,int ms) { return WaitForSingleObject(e,(DWORD)ms)==0; }
void h264_nap(int ms) { Sleep((DWORD)ms); }
static DWORD worker_entry(void *arg) { decode_worker((int)(uintptr_t)arg); return 0; }
int h264_thread(void (*fn)(int),int k) {
    DWORD id=0;
    decode_worker=fn;
    HANDLE t=CreateThread(0,H264_STACK,worker_entry,(void *)(uintptr_t)k,0,&id);
    if (!t) return 0;
    CloseHandle(t);
    return 1;
}

/* The decoder owns the YUV planes until this callback returns. Copy and
 * convert synchronously; do not retain any library pointers. Exact size,
 * positive bounded stride and valid planes are mandatory. */
int h264_got(const h264_picture *p,unsigned tag,int worker) {
    (void)tag; (void)worker;
    if (!p || p->w!=MAP_WIDTH || p->h!=MAP_HEIGHT || !p->y || !p->u || !p->v ||
        p->y_row<MAP_WIDTH || p->y_row>4096 || p->uv_row<MAP_WIDTH/2 || p->uv_row>2048) return -1;
    map_plane y={p->y,(size_t)(p->h-1)*p->y_row+p->w,(size_t)p->y_row};
    map_plane u={p->u,(size_t)(p->h/2-1)*p->uv_row+p->w/2,(size_t)p->uv_row};
    map_plane v={p->v,(size_t)(p->h/2-1)*p->uv_row+p->w/2,(size_t)p->uv_row};
    if (!dim30_prepare_frame(p->w,p->h,y,u,v,frame,sizeof frame)) return -1;
    if (frame[0] || frame[1] || frame[2] || frame[3]!=255 ||
        frame[DIM_BYTES-4] || frame[DIM_BYTES-3] || frame[DIM_BYTES-2] || frame[DIM_BYTES-1]!=255) return -1;
    unsigned hash=2166136261u;
    for (size_t i=0;i<sizeof frame;i++) hash=(hash^frame[i])*16777619u;
    checksum=hash;
    converted++;
    return 1;
}
void h264_out(int got,int whole,unsigned tag) {
    outcome=(tag&2) ? (whole==1 && got==1) : whole>=0;
    finished=tag+1;
    SetEvent(done);
}

/* One bounded wait per submitted access unit. On failure the process exits;
 * neither decoder faults nor stale pictures can propagate to a car surface. */
static int submit(const uint8_t *p,size_t n,unsigned tag) {
    if (!n || n>DIM30_MAX_PICTURE) return 0;
    ResetEvent(done); finished=0; outcome=0;
    if (!h264_give(p,(int)n,tag)) return 0;
    if (WaitForSingleObject(done,2000)!=0) return 0;
    return finished==tag+1 && outcome && !h264_dead();
}

int ihu_main(void) {
    dim30_rx rx;
    size_t n=0;
    done=CreateEventW(0,0,0,0);
    if (!done) return 1;
    dim30_init(&rx); dim30_connect(&rx,1);
    if (dim30_receive(&rx,1,110,1,settings,sizeof settings,packet,sizeof packet,&n)!=DIM30_IGNORE) return 2;
    if (dim30_receive(&rx,1,111,1,settings,sizeof settings,packet,sizeof packet,&n)!=DIM30_CONFIG) return 3;
    if (!h264_open(1)) return 4; /* independent, single software worker */
    if (!submit(packet,n,0)) return 5;
    for (unsigned i=0;i<sizeof fixture/sizeof *fixture;i++) {
        dim30_result r=dim30_receive(&rx,1,111,0,fixture[i].data,fixture[i].size,packet,sizeof packet,&n);
        if (r!=DIM30_FRAME || !submit(packet,n,((i+1)<<2)|2u|(i==0))) return 6;
    }
    if (converted!=sizeof fixture/sizeof *fixture || !checksum) return 7;
    dim30_disconnect(&rx,1);
    if (!h264_close()) return 8;
    memset(frame,0,sizeof frame);
    CloseHandle(done);
    return 0;
}
'''

FF_C='cabac golomb h2645_parse h2645_vui h2645data h264_cabac h264_cavlc h264_direct h264_loopfilter h264_mb h264_parse h264_picture h264_ps h264_refs h264_slice h264chroma h264data h264dec h264dsp h264idct h264pred h264qpel mathtables refstruct startcode vlc videodsp'.split()
FF_ARM30='h264chroma_init_arm.c h264pred_init_arm.c h264qpel_init_arm.c videodsp_init_arm.c videodsp_init_armv5te.c h264cmc_neon.S h264dsp_neon.S h264idct_neon.S h264pred_neon.S h264qpel_neon.S hpeldsp_neon.S neon.S videodsp_armv5te.S'.split()

def fixture():
    raw=OUT/'synthetic.h264'
    subprocess.check_call(['ffmpeg','-hide_banner','-loglevel','error','-y','-f','lavfi','-i','testsrc2=size=640x384:rate=15','-frames:v','3','-c:v','libx264','-preset','ultrafast','-tune','zerolatency','-profile:v','baseline','-pix_fmt','yuv420p','-x264-params','aud=1:keyint=30:min-keyint=30:scenecut=0:bframes=0','-f','h264',str(raw)])
    parts=[n for n in re.split(b'\x00\x00\x00?\x01',raw.read_bytes()) if n]
    sps=next(n for n in parts if n[0]&31==7)
    pps=next(n for n in parts if n[0]&31==8)
    cfg=bytes([1,sps[1],sps[2],sps[3],255,225])+len(sps).to_bytes(2,'big')+sps+b'\x01'+len(pps).to_bytes(2,'big')+pps
    groups=[]
    for nal in parts:
        t=nal[0]&31
        if t==9: groups.append([])
        elif t in (1,5):
            assert groups
            groups[-1].append(nal)
    assert len(groups)==3 and all(groups)
    assert all(n[0]&31==5 for n in groups[0]) and all(n[0]&31==1 for g in groups[1:] for n in g)
    def c_array(name,data):
        return 'static const uint8_t '+name+'[]={\n'+',\n'.join(','.join(str(b) for b in data[i:i+24]) for i in range(0,len(data),24))+'\n};\n'
    head=c_array('settings',cfg)
    for i,group in enumerate(groups):
        record=b''.join(len(n).to_bytes(4,'big')+n for n in group)
        assert len(record)<512*1024
        head+=c_array('picture'+str(i),record)
    head+='static const struct { const uint8_t *data; size_t size; } fixture[]={\n'+',\n'.join('{picture%d,sizeof picture%d}'%(i,i) for i in range(len(groups)))+'\n};\n'
    (OUT/'fixture.h').write_text(head,encoding='utf-8')

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    fixture()
    (OUT/'native_bench.c').write_text(C,encoding='utf-8')
    tc=toolchain.Ihu(str(SDK),str(OUT),'cortex_a9','vfpv3-d16')
    tc.imports('coredll',[str(SDK/'spec'/'coredll.spec'),str(IHU/'view'/'coredll_more.spec')])
    base=tc.cflags+['-I'+str(LIBC)]
    flags=base+['-w','-ffunction-sections','-fdata-sections','-DHAVE_AV_CONFIG_H','-mfpu=neon','-I'+str(PORT/'libc'),'-I'+str(PORT),'-I'+str(FF),'-include',str(PORT/'libc'/'port.h')]
    dec=[FF/'libavcodec'/(n+'.c') for n in FF_C]+[FF/'libavutil'/n for n in ('log2_tab.c','reverse.c')]+[FF/'libavcodec'/'arm'/n for n in FF_ARM30]+[PORT/n for n in ('deblock.c','h264.c','arm.S','cabac_arm.S','mem.S')]
    def compile_one(item):
        i,src,opts=item
        obj=OUT/('%03d-%s.o'%(i,src.stem))
        subprocess.check_call(tc.cc+opts+['-c',str(src),'-o',str(obj)])
        return str(obj)
    own=base+['-I'+str(OUT),'-I'+str(IHU),'-Wall','-Wextra','-Werror']
    items=[(i,x,flags) for i,x in enumerate(dec)]
    items += [(len(items),OUT/'native_bench.c',own),(len(items)+1,IHU/'view'/'rt_div.c',base)]
    with ThreadPoolExecutor(max_workers=4) as threads:
        objs=list(threads.map(compile_one,items))
    exe=Path(tc.link('DimNativeBench.exe',objs,['coredll']))
    data=exe.read_bytes()
    assert data[:2]==b'MZ'
    for bad in ['ReadProcessMemory','WriteProcessMemory','VirtualAllocEx','DIPOQUEUEMEM','NPrimarySurface','NVideoSurface','WinInet','ws2.dll']:
        assert bad.encode() not in data and bad.encode('utf-16le') not in data,bad
    (OUT/'BUILD.txt').write_text('Cross-compiled Cortex-A9 Windows CE ARM test executable only. No target execution yet. No DIM output or install package.\nSHA256: '+hashlib.sha256(data).hexdigest()+'\n',encoding='utf-8')
    print('PASS: native Cortex-A9 decoder + stream receiver + BGRA adapter cross-compiled; execution still requires an isolated target/emulator.')

if __name__=='__main__': main()
