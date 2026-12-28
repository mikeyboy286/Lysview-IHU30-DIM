#!/usr/bin/env python3
"""Package the synthetic IHU 3.0 native decoder bench as a standalone test.
GPL-2.0-only. Uses the existing diagnostic HMI shell, not the live player.
The child program receives only its compiled fixture and writes to owned RAM.
There is no CarPlay negotiation, DIM surface, firmware modification, network,
foreign process memory access or background service. Test while parked.
"""
from pathlib import Path
import shutil, subprocess, sys, re
from PIL import Image, ImageDraw
import build_dim_check as check
import build_dim_native_bench as native

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'build'/'dim-native-test'
SRC=OUT/'src'
PKG=OUT/'pkg'
VIEW=ROOT/'ihu30'/'view'
sys.path.insert(0,str(ROOT/'ihu'))
import toolchain, manifest

LAUNCH=r'''
/* Only this package's fixed child is launched. The process handle returned by
 * CreateProcessW is the only one ever waited upon or terminated. */
static volatile int stage;
static void record_stage(int value) { __sync_lock_test_and_set(&stage,value); }
static int read_stage(void) { return __sync_fetch_and_add(&stage,0); }
static DWORD run_fixture(void *unused) {
    (void)unused;
    wchar_t path[260];
    const wchar_t child[]=L"DimNativeBench.exe";
    DWORD n=GetModuleFileNameW(0,path,260);
    if (!n || n>=260) { record_stage(3); return 0; }
    while(n && path[n-1]!=L'\\') n--;
    if (!n || n+sizeof child/sizeof *child>260) { record_stage(3); return 0; }
    for (unsigned i=0;i<sizeof child/sizeof *child;i++) path[n+i]=child[i];
    PROCESS_INFORMATION pi;
    memset(&pi,0,sizeof pi);
    if (!CreateProcessW(path,0,0,0,0,0,0,0,0,&pi) || !pi.hProcess) { record_stage(3); return 0; }
    if(pi.hThread)CloseHandle(pi.hThread);
    DWORD wait=WaitForSingleObject(pi.hProcess,15000), code=0;
    int result=5;
    if(wait==0) {
        if(GetExitCodeProcess(pi.hProcess,&code)) result=code==0?2:code<=10?100+(int)code:5;
    } else {
        /* Stop only the child created above. It also has its own watchdog. */
        if(TerminateProcess(pi.hProcess,9)) { WaitForSingleObject(pi.hProcess,500); result=4; }
        else result=6;
    }
    CloseHandle(pi.hProcess);
    record_stage(result);
    return 0;
}
const u16 *dim_status(void) {
    switch(read_stage()) {
    case 0:return (const u16 *)L"Start de decodertest als de auto stilstaat. Sluit andere CarPlay-apps eerst. Test duurt maximaal ongeveer 15 seconden.";
    case 1:return (const u16 *)L"Test loopt...\n3 H.264-testframes, native ARM-decoder, 640 x 480 in eigen geheugen.";
    case 2:return (const u16 *)L"GESLAAGD\n3 van 3 testframes gedecodeerd en omgezet naar 640 x 480 BGRA. De ARM-decoder draait op deze IHU.\n\nGeen DIM-uitvoer geactiveerd.";
    case 3:return (const u16 *)L"FOUT: het aparte testprogramma kon niet starten.";
    case 4:case 109:return (const u16 *)L"FOUT: tijdslimiet bereikt. Test gestopt.";
    case 6:return (const u16 *)L"FOUT: de test kon niet worden bevestigd als gestopt. Start geen nieuwe test.";
    case 101:return (const u16 *)L"FOUT 1: test-event kon niet worden gemaakt.";
    case 102:return (const u16 *)L"FOUT 2: streams 110 en 111 konden niet worden gescheiden.";
    case 103:return (const u16 *)L"FOUT 3: videoconfiguratie niet geldig.";
    case 104:return (const u16 *)L"FOUT 4: native softwaredecoder kon niet openen.";
    case 105:return (const u16 *)L"FOUT 5: decoder accepteert de videoconfiguratie niet.";
    case 106:return (const u16 *)L"FOUT 6: testframe kon niet worden gedecodeerd.";
    case 107:return (const u16 *)L"FOUT 7: beeldconversie of framecontrole niet geslaagd.";
    case 108:return (const u16 *)L"FOUT 8: decoder kon niet netjes sluiten.";
    case 110:return (const u16 *)L"FOUT 10: watchdog kon niet worden gestart; decoder niet geactiveerd.";
    default:return (const u16 *)L"FOUT: testproces is onverwacht gestopt.";
    }
}
const u16 *dim_check(void) {
    /* One deliberate test per opening of the UI; no repeated/automatic runs. */
    if (__sync_bool_compare_and_swap(&stage,0,1)) {
        DWORD id=0;
        HANDLE t=CreateThread(0,0,run_fixture,0,0,&id);
        if (t) CloseHandle(t); else record_stage(3);
    }
    return dim_status();
}
'''

def main():
    SRC.mkdir(parents=True,exist_ok=True)
    PKG.mkdir(parents=True,exist_ok=True)
    # Native bench already bounds each decode. Add a process-local watchdog
    # as well, so even closing the parent UI cannot leave a hung child behind.
    native.C=check.replace_once(native.C,'int ihu_main(void) {\n    dim30_rx rx;', '''typedef void (*bench_exit_fn)(DWORD);
static bench_exit_fn bench_exit;
static DWORD watchdog(void *unused) {
    (void)unused; Sleep(12000); bench_exit(9); return 0;
}
int ihu_main(void) {
    HANDLE core=LoadLibraryW(L"coredll.dll");
    bench_exit=core?(bench_exit_fn)GetProcAddressW(core,L"ExitProcess"):0;
    if (!bench_exit) return 10;
    DWORD id=0;
    HANDLE watch=CreateThread(0,0,watchdog,0,0,&id);
    if (!watch) return 10;
    CloseHandle(watch);
    dim30_rx rx;''')
    native.main()
    shutil.copy(native.OUT/'DimNativeBench.exe',PKG/'DimNativeBench.exe')
    src=(VIEW/'main.cpp').read_text(encoding='utf-8')
    src=check.replace_once(src,'  CreateDirectoryW(path, 0);','  /* no diagnostic files are written */')
    (SRC/'main.cpp').write_text(src,encoding='utf-8')
    shell=(VIEW/'shell.cpp').read_text(encoding='utf-8')
    shell=check.replace_once(shell,'#include "web.h"','#include "web.h"\nextern "C" const u16 *dim_check(void);\nextern "C" const u16 *dim_status(void);')
    shell=check.replace_once(shell,'    int what = *(int *)a[1], v = *(int *)a[2];','    int what = *(int *)a[1], v = *(int *)a[2];\n    if (what == 99) { set_text("probeText", dim_check()); return; }')
    shell=check.replace_once(shell,'if (e->timerId() == beat) { onBeat(); return; }','if (e->timerId() == beat) { set_text("probeText", dim_status()); onBeat(); return; }')
    shell,n=re.subn(r'(collapsed \? L")[^"]+(" : L"")',r'\1DriveView DIM Native Test\2',shell)
    assert n==1
    shell=check.replace_once(shell,'beat = startTimer(10, Qt::CoarseTimer);','beat = startTimer(250, Qt::CoarseTimer);')
    (SRC/'shell.cpp').write_text(shell,encoding='utf-8')
    marker='/* The process shape, code region and checksum'
    assert check.PROBE.count(marker)==1
    (SRC/'launch.c').write_text(check.PROBE.split(marker)[0]+LAUNCH,encoding='utf-8')
    qml=check.QML.replace('DriveView DIM Check','DriveView DIM Native Test').replace('Druk op Controleer als de auto stilstaat.','Start de test uitsluitend als de auto stilstaat.').replace('IHU 3.0 - alleen-lezen controle. Dit toont nog geen kaart op het DIM.','IHU 3.0 - echte ARM-decoder met 3 testframes. Geen DIM-kaart.').replace('"Controleer"','"Start test"').replace('Geen firmwarekopie, logbestand of netwerkverbinding.','Geen voertuiggegevens, netwerk of DIM-uitvoer.')
    tc=toolchain.Ihu(str(ROOT/'ihu'/'openihu'),str(OUT),'cortex_a9','vfpv3-d16')
    tc.imports('coredll',[str(ROOT/'ihu'/'openihu'/'spec'/'coredll.spec'),str(VIEW/'coredll_more.spec')])
    tc.cxx_imports('qt',str(VIEW/'qt.imports'))
    flags=tc.cflags+['-I'+str(VIEW),'-I'+str(ROOT/'ihu'/'libc'),'-I'+str(ROOT/'web'),'-DAPP_VERSION="0.1.0-bench"','-DAPP_NAME="DriveView DIM Native Test"','-Wall','-Wextra']
    objs=[]
    for f in [SRC/'main.cpp',SRC/'shell.cpp',SRC/'launch.c',VIEW/'util.c',VIEW/'rt_div.c']:
        obj=OUT/(f.stem+'.o'); cxx=f.suffix=='.cpp'
        subprocess.check_call((tc.cxx if cxx else tc.cc)+flags+(tc.cxxflags if cxx else [])+['-c',str(f),'-o',str(obj)])
        objs.append(str(obj))
    exe=Path(tc.link('DriveDimNativeTest.exe',objs,['coredll','qt']))
    shutil.copy(exe,PKG/exe.name)
    for f in PKG.glob('*.exe'):
        data=f.read_bytes(); assert data[:2]==b'MZ'
        for bad in ['ReadProcessMemory','WriteProcessMemory','VirtualAllocEx','DIPOQUEUEMEM','NPrimarySurface','NVideoSurface','WinInet','ws2.dll']:
            assert bad.encode() not in data and bad.encode('utf-16le') not in data,bad
    (PKG/'qml').mkdir(exist_ok=True)
    (PKG/'qml'/'main.qml').write_text(qml,encoding='utf-8')
    for name,size in [('icon',84),('app_pane',84),('mini',80),('tile_icon',176)]:
        im=Image.new('RGBA',(size,size),(0,0,0,0)); d=ImageDraw.Draw(im); q=size/84
        d.rounded_rectangle((8*q,8*q,76*q,76*q),radius=15*q,fill='#18394d')
        d.rounded_rectangle((17*q,22*q,67*q,57*q),radius=7*q,outline='#cce8eb',width=max(2,int(3*q)))
        d.polygon([(34*q,30*q),(34*q,49*q),(52*q,39*q)],fill='#54e4b6')
        im.save(PKG/(name+'.png'))
    conf={'PackageID':'0x4F49D132','PartNumber':'49009132AA','ApplicationName':'DriveView DIM Native Test','ViewProcess':'DriveDimNativeTest.exe','Version':'1','VersionName':'0.1.0-bench','Category':'3','MemoryKB':'10240','AudioPriority':'1','MaximizedTile':'1'}
    manifest.write_manifest(conf,str(PKG/'ManifestFile.ini'))
    (PKG/'licenses').mkdir(exist_ok=True)
    shutil.copy(ROOT/'LICENSE',PKG/'licenses'/'GPL-2.0.txt')
    shutil.copy(ROOT/'ihu'/'openihu'/'LICENSE',PKG/'licenses'/'openihu.txt')
    shutil.copy(ROOT/'ihu30'/'NOTICE.txt',PKG/'licenses'/'NOTICE.txt')
    shutil.copy(ROOT/'auto'/'third_party'/'ffmpeg'/'COPYING.LGPLv2.1',PKG/'licenses'/'FFmpeg.txt')
    (PKG/'TEST.txt').write_text('Synthetic native ARM decoder test ONLY. No DIM output. Test parked, close other CarPlay apps. Source: https://github.com/mikeyboy286/Lysview-IHU30-DIM/tree/ihu30-dim-dev\n',encoding='utf-8')
    print('PASS: standalone UI + synthetic native decoder child; no physical DIM output')

if __name__=='__main__': main()
