#!/usr/bin/env python3
"""Build a separate, read-only on-unit DIM compatibility checker.
No decoder, CarPlay hook, browser, firmware write, map surface, USB export,
networking or background service is linked. Reuses only Lysview's Qt HMI shell.
The diagnostic runs on a deliberate button press, and reports on-screen only.
This is not a DIM map implementation. GPL-2.0-only (same as the HMI shell).
"""
from pathlib import Path
import shutil, subprocess, sys, re
from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'build'/'dim-check'
PKG=OUT/'pkg'
SRC=OUT/'src'
VIEW=ROOT/'ihu30'/'view'
sys.path.insert(0,str(ROOT/'ihu'))
import toolchain, manifest

PROBE=r'''
#include "unit.h"
#include "web.h"
/* The shell gets harmless implementations; not linked to the carplay,
 * screen, video, graph, browser or log components of the original app. */
const wchar_t *g_data;
wchar_t g_out[300];
volatile int car_photo, picture_as, carplay_link, carplay_size, carplay_plane, carplay_choice, carplay_live;
volatile int carplay_x, carplay_y, carplay_w, carplay_h, video_rate, video_took, web_state;
volatile unsigned video_pictures, screen_drawn;
void log_start(void) {} void log_run(void) {} void log_line(int l,const char *s,...) {(void)l;(void)s;}
void settings_load(void) {} void settings_set(int x) {(void)x;}
void carplay_start(void) {} void carplay_end(void) {} void carplay_resize(void) {}
void carplay_show(int x) {(void)x;} void carplay_full(int x) {(void)x;} void carplay_press(void) {}
int screen_start(void) {return 0;} void screen_swapped(void) {} void screen_draw(void) {}
void screen_place(int x,int y,int w,int h,int web) {(void)x;(void)y;(void)w;(void)h;(void)web;}
void web_command_in(int what,int value) {(void)what;(void)value;} void web_beat(void) {}
unsigned web_picture(void) {return 0;} int web_progress(void) {return 0;} int web_typing(void) {return 0;}
unsigned web_text(const u16 **url,const u16 **title) {(void)url;(void)title;return 0;}

/* The process shape, code region and checksum are from ihu30/view/carplay.c.
 * Open only with read access; verify the exact build before following the
 * original source's dipo_command_request_ui import. Never call that function.
 * The proposed image base is a hint from watch_stream's documented relative
 * offsets, checked against a PE header; absence is inconclusive on WinCE. */
typedef struct { DWORD size,usage,id,heap,module,threads,parent; LONG priority; DWORD flags; wchar_t exe[260]; DWORD base,key; } process_entry;
typedef BOOL (*readfn)(HANDLE,const void *,void *,DWORD,DWORD *);
static readfn read_mem;
static HANDLE process;
static char report[1200];
static u16 wide[1200];
static unsigned used;
static u32 words[1024];
static int get(u32 addr,void *dst,u32 n) {
  DWORD got=0;
  return process && addr && n && n<=4096 && addr<=0xffffffffu-n && read_mem(process,(const void *)addr,dst,n,&got) && got==n;
}
static void add(const char *s) { while(*s && used+1<sizeof report) report[used++]=*s++; report[used]=0; }
static void num(const char *s,u32 n) { char b[80]; fmt(b,sizeof b,"%s%08x\n",s,n); add(b); }
static u32 le32(const u8 *p) { return (u32)p[0]|(u32)p[1]<<8|(u32)p[2]<<16|(u32)p[3]<<24; }
static unsigned le16(const u8 *p) { return p[0]|(unsigned)p[1]<<8; }
static int valid_rva(u32 base,u32 size,u32 rva,u32 len) { return len && rva<size && len<=size-rva && base<=0xffffffffu-size; }
static int lower(int ch) {return ch>='A'&&ch<='Z'?ch+32:ch;}
static int includes(const char *s,const char *key) {
  for(;*s;s++) { const char *a=s,*b=key; while(*a&&*b&&lower(*a)==*b) a++,b++; if(!*b)return 1; } return 0;
}
static void inspect_exports(u32 base) {
  u8 h[128],e[40]; u32 pe,size,er,names,nat;
  if ((base&4095)||!get(base,h,64)||h[0]!='M'||h[1]!='Z') {add("DLL header: not readable (CE ROM possible)\n");return;}
  pe=le32(h+60);
  if (pe<64||pe>4096||base>0xffffffffu-pe||!get(base+pe,h,sizeof h)||le32(h)!=0x4550||le16(h+24)!=0x10b||le16(h+20)<104) {add("DLL header: not recognised\n");return;}
  size=le32(h+80); er=le32(h+120);
  if(size<0x3b644u+256||size>16u*1024*1024||base>0xffffffffu-size) {add("DLL image size: unexpected\n");return;}
  add("DLL PE header: recognised\n"); num("DLL image size: ",size); num("DLL build timestamp: ",le32(h+8));
  if(!er||!valid_rva(base,size,er,sizeof e)||!get(base+er,e,sizeof e)) {add("Export table: not readable\n");return;}
  names=le32(e+24); nat=le32(e+32); num("Named exports: ",names);
  if(names>4096||!names||!valid_rva(base,size,nat,names*4)) {add("Export names: not accessible\n");return;}
  unsigned shown=0, limit=names>256?256:names;
  for(unsigned i=0;i<limit&&shown<5;i++) {
    u32 rva=0; char name[96];
    if(!get(base+nat+i*4,&rva,4)||!valid_rva(base,size,rva,sizeof name)||!get(base+rva,name,sizeof name)) continue;
    unsigned j=0;while(j<sizeof name&&name[j]>=32&&name[j]<=126)j++;
    if(j==sizeof name||name[j]||!j)continue;
    if(includes(name,"display")||includes(name,"stream")||includes(name,"cluster")||includes(name,"screen")||includes(name,"map")) { add(name); add("\n");shown++; }
  }
  if(!shown)add("No display/stream name found in first 256 exports.\n");
}
static void scan(void) {
  static HANDLE t,core;
  if(!t)t=LoadLibraryW(L"toolhelp.dll");
  if(!core)core=LoadLibraryW(L"coredll.dll");
  HANDLE (*snapshot)(DWORD,DWORD)=t?(void *)GetProcAddressW(t,L"CreateToolhelp32Snapshot"):0;
  BOOL (*done)(HANDLE)=t?(void *)GetProcAddressW(t,L"CloseToolhelp32Snapshot"):0;
  BOOL (*first)(HANDLE,void *)=t?(void *)GetProcAddressW(t,L"Process32First"):0;
  BOOL (*next)(HANDLE,void *)=t?(void *)GetProcAddressW(t,L"Process32Next"):0;
  HANDLE (*open)(DWORD,BOOL,DWORD)=core?(void *)GetProcAddressW(core,L"OpenProcess"):0;
  read_mem=core?(readfn)GetProcAddressW(core,L"ReadProcessMemory"):0;
  if(!snapshot||!done||!first||!next||!open||!read_mem){add("Read-only system API unavailable.\n");return;}
  HANDLE s=snapshot(2|0x40000000u,0);
  if(s==INVALID_HANDLE_VALUE){add("Process list unavailable.\n");return;}
  static process_entry p; DWORD id=0; p.size=sizeof p;
  for(int ok=first(s,&p),n=0;ok&&n<256;ok=next(s,&p),n++) {
    const wchar_t *target=L"dipo.exe"; unsigned j=0;
    while(target[j]&&(p.exe[j]|32)==target[j])j++;
    if(!target[j]&&!p.exe[j]){id=p.id;break;}
  }
  done(s);
  if(!id){add("DiPO.exe not running.\n");return;}
  process=open(0x10u|0x400u,0,id); /* VM_READ | QUERY_INFORMATION; not write/all access */
  if(!process||process==INVALID_HANDLE_VALUE){process=0;add("Read access not granted.\n");return;}
  u32 sum=0x811c9dc5u, anchor=0;
  for(u32 at=0x1e000;at<0x38000;at+=sizeof words) {
    if(!get(at,words,sizeof words)){add("DiPO code unreadable.\n");goto end;}
    for(unsigned i=0;i<1024;i++)sum=(sum^words[i])*0x01000193u;
  }
  num("DiPO build: ",sum);
  if(sum!=0xd9e75d0du){add("Other build - no further reads.\n");goto end;}
  add("Known IHU 3.0 profile.\n");
  if(!get(0xb810cu,&anchor,4)||!anchor){add("CarPlay UI import unavailable.\n");goto end;}
  anchor&=~1u;
  if(!get(anchor,words,256)){add("CarPlay UI code unreadable.\n");goto end;}
  sum=0x811c9dc5u;for(unsigned i=0;i<64;i++)sum=(sum^words[i])*0x01000193u;
  num("CarPlay UI code fingerprint: ",sum);
  if(anchor>=0x3b644u) inspect_exports(anchor-0x3b644u);
  add("Second-screen profile: not verified.\nNo DIM output was activated.\n");
end:
  CloseHandle(process);process=0;
}
const u16 *dim_check(void) {
  used=0;report[0]=0;scan();
  for(unsigned i=0;i<=used;i++)wide[i]=(u16)(unsigned char)report[i];
  return wide;
}
'''
QML=r'''
import QtQuick 2.0
Item {
    id: page
    width: 768; height: 1024
    property int safeX: 0
    property int safeY: 0
    property int safeWidth: 0
    property int safeHeight: 0
    property int freeY: 0
    property int layoutState: 0
    property string probeText: "Druk op Controleer als de auto stilstaat."
    signal fullScreenAsked()
    signal command(int what, int value)
    Rectangle {
        x: page.safeX; y: page.freeY
        width: page.safeWidth; height: page.safeY+page.safeHeight-page.freeY
        visible: width > 0 && height > 0
        color: "#151e25"; clip: true
        Text { x: 24; y: 22; text: "DriveView DIM Check"; color: "white"; font.pixelSize: 36; font.bold: true }
        Text { x: 24; y: 76; width: parent.width-48; wrapMode: Text.WordWrap; text: "IHU 3.0 - alleen-lezen controle. Dit toont nog geen kaart op het DIM."; color: "#c2d5dd"; font.pixelSize: 23 }
        Rectangle {
            x: 24; y: 156; width: parent.width-48; height: 78; radius: 13; color: tap.pressed ? "#086d70" : "#148e91"
            Text { anchors.centerIn: parent; text: page.layoutState !== 4 ? "Open controle" : "Controleer"; color: "white"; font.pixelSize: 30; font.bold: true }
            MouseArea { id: tap; anchors.fill: parent; onClicked: if(page.layoutState!==4)page.fullScreenAsked();else page.command(99,0) }
        }
        Flickable {
            x: 24; y: 260; width: parent.width-48; height: Math.max(0,parent.height-308)
            visible: page.layoutState===4; contentWidth: width; contentHeight: result.height; clip: true
            Text { id: result; width: parent.width; text: page.probeText; wrapMode: Text.WrapAnywhere; color: "white"; font.pixelSize: 24; font.family: "Monospace"; lineHeight: 1.12 }
        }
        Text { x: 24; anchors.bottom: parent.bottom; anchors.bottomMargin: 12; color: "#9aaeb9"; text: "Geen firmwarekopie, logbestand of netwerkverbinding."; font.pixelSize: 18; visible: page.layoutState===4 }
    }
}
'''

def replace_once(text,old,new):
    if text.count(old)!=1: raise RuntimeError('Source changed: '+old[:100])
    return text.replace(old,new,1)

def main():
    SRC.mkdir(parents=True,exist_ok=True)
    PKG.mkdir(parents=True,exist_ok=True)
    src=(VIEW/'main.cpp').read_text(encoding='utf-8')
    src=replace_once(src,'  CreateDirectoryW(path, 0);','  /* no diagnostic files are written */')
    (SRC/'main.cpp').write_text(src,encoding='utf-8')
    shell=(VIEW/'shell.cpp').read_text(encoding='utf-8')
    shell=replace_once(shell,'#include "web.h"','#include "web.h"\nextern "C" const u16 *dim_check(void);')
    shell=replace_once(shell,'    int what = *(int *)a[1], v = *(int *)a[2];','    int what = *(int *)a[1], v = *(int *)a[2];\n    if (what == 99) { set_text("probeText", dim_check()); return; }')
    shell,n=re.subn(r'(collapsed \? L")[^"]+(" : L"")',r'\1DriveView DIM Check\2',shell)
    if n!=1: raise RuntimeError("Tile name changed")
    shell=replace_once(shell,'beat = startTimer(10, Qt::CoarseTimer);','beat = startTimer(250, Qt::CoarseTimer);')
    (SRC/'shell.cpp').write_text(shell,encoding='utf-8')
    (SRC/'probe.c').write_text(PROBE,encoding='utf-8')
    tc=toolchain.Ihu(str(ROOT/'ihu'/'openihu'),str(OUT),'cortex_a9','vfpv3-d16')
    tc.imports('coredll',[str(ROOT/'ihu'/'openihu'/'spec'/'coredll.spec'),str(VIEW/'coredll_more.spec')])
    tc.cxx_imports('qt',str(VIEW/'qt.imports'))
    flags=tc.cflags+['-I'+str(VIEW),'-I'+str(ROOT/'ihu'/'libc'),'-I'+str(ROOT/'web'),'-DAPP_VERSION="0.1.0-check"','-DAPP_NAME="DriveView DIM Check"','-Wall','-Wextra']
    objs=[]
    for f in [SRC/'main.cpp',SRC/'shell.cpp',SRC/'probe.c',VIEW/'util.c',VIEW/'rt_div.c']:
        obj=OUT/(f.stem+'.o')
        cxx=f.suffix=='.cpp'
        subprocess.check_call((tc.cxx if cxx else tc.cc)+flags+(tc.cxxflags if cxx else [])+['-c',str(f),'-o',str(obj)])
        objs.append(str(obj))
    exe=Path(tc.link('DriveDimCheck.exe',objs,['coredll','qt']))
    data=exe.read_bytes()
    for bad in ['WriteProcessMemory','VirtualAllocEx','FlushInstructionCache','DIPOQUEUEMEM','AVCDECResEvent','NPrimarySurface','NVideoSurface','WinInet','ws2.dll']:
        assert bad.encode() not in data and bad.encode('utf-16le') not in data,bad
    assert 'ReadProcessMemory'.encode('utf-16le') in data
    shutil.copy(exe,PKG/exe.name)
    (PKG/'qml').mkdir(exist_ok=True)
    (PKG/'qml'/'main.qml').write_text(QML,encoding='utf-8')
    # Simple diagnostic icon, no dependency on the present CarPlay app's art.
    for name,size in [('icon',84),('app_pane',84),('mini',80),('tile_icon',176)]:
        im=Image.new('RGBA',(size,size),(0,0,0,0)); d=ImageDraw.Draw(im)
        q=size/84
        d.rounded_rectangle((8*q,8*q,76*q,76*q),radius=15*q,fill='#143b47')
        d.rounded_rectangle((17*q,22*q,67*q,57*q),radius=7*q,outline='#cce8eb',width=max(2,int(3*q)))
        d.line([(30*q,40*q),(39*q,49*q),(54*q,32*q)],fill='#54e4b6',width=max(3,int(5*q)))
        im.save(PKG/(name+'.png'))
    conf={'PackageID':'0x4F49D131','PartNumber':'49000185AA','ApplicationName':'DriveView DIM Check','ViewProcess':'DriveDimCheck.exe','Version':'1','VersionName':'0.1.0-check','Category':'3','MemoryKB':'10240','AudioPriority':'1','MaximizedTile':'1'}
    manifest.write_manifest(conf,str(PKG/'ManifestFile.ini'))
    (PKG/'licenses').mkdir(exist_ok=True)
    shutil.copy(ROOT/'LICENSE',PKG/'licenses'/'GPL-2.0.txt')
    shutil.copy(ROOT/'ihu'/'openihu'/'LICENSE',PKG/'licenses'/'openihu.txt')
    shutil.copy(ROOT/'ihu30'/'NOTICE.txt',PKG/'licenses'/'NOTICE.txt')
    (PKG/'CHECK.txt').write_text('Read-only developer check. No DIM map. Only code fingerprints and selected export names are displayed, no logs or firmware are collected. Source: https://github.com/mikeyboy286/Lysview-IHU30-DIM/tree/ihu30-dim-dev . Test while parked.\n',encoding='utf-8')
    print('PASS: standalone read-only Cortex-A9 diagnostic; no map, process write, decoder, browser or network components linked.')

if __name__=='__main__': main()
