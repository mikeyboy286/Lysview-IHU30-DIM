#!/usr/bin/env python3
"""Build the DriveView IHU 3.0 software-decoder development variant.

The upstream hardware decoder owns vehicle video-plane and shared recovery
resources. Do not rename those. Instead build a separate copy of the source
without that hardware backend, with its normal CPU decoder at 30 fps.
No firmware/VBF is produced; the current exact firmware checks are retained.
This only isolates decoder resources; vehicle and CarPlay coexistence remain
unverified. Do not run this alongside another CarPlay app.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = '0.1.1-software-dev'


def replace_once(path, old, new):
    s = path.read_text(encoding='utf-8')
    if s.count(old) != 1:
        raise RuntimeError(f'{path.name}: expected exactly one matching source fragment')
    path.write_text(s.replace(old, new, 1), encoding='utf-8')


def prepare(source):
    view = source / 'ihu30' / 'view'
    cp = view / 'carplay.c'
    video = view / 'video.c'
    # No hardware interactions are made through this backend, including
    # recovery/cleanup. It reports failure if asked to open a video plane.
    (view / 'graph30.c').write_text('''/* DriveView software-only backend; no vehicle hardware access. */
#include "graph30.h"
volatile int graph30_rate = 30;
int graph30_open(int w,int h,int from,int wide,int pw,int ph) {
  (void)w;(void)h;(void)from;(void)wide;(void)pw;(void)ph;return 0;
}
void graph30_give(const unsigned char *p,unsigned n) {(void)p;(void)n;}
int graph30_close(void) {return 1;}
int graph30_held(void) {return 0;}
int graph30_state(void) {return G30_NONE;}
const char *graph30_error(void) {return "hardware backend disabled";}
unsigned graph30_shown(void) {return 0;}
int graph30_alone(void) {return 0;}
int graph30_waiting(void) {return 0;}
int graph30_room(void) {return 0;}
int graph30_wants_key(void) {return 0;}
int graph30_idle(void) {return 1;}
void graph30_place(int x,int y,int w,int h) {(void)x;(void)y;(void)w;(void)h;}
void graph30_tidy(void) {}
int graph30_covered(void) {return 0;}
int graph30_rows(void) {return 0;}
int graph30_check(void) {return 0;}
int graph30_end(void) {return 1;}
''', encoding='utf-8')
    # Keep the existing firmware identification, ownership and camera paths.
    # Never select the hardware plane, even if an old preference requests it.
    replace_once(cp, 'static int no_plane;', 'static int no_plane = 1;')
    replace_once(cp, 'static int hardware(void) { return unit && unit->dll && !no_plane; }',
                 'static int hardware(void) { return 0; }')
    replace_once(cp, '''  int as = picture_as;
  return our_sizes[unit && unit->dll ? no_plane || not_as >> as & 1 ? 0 : as == AS_FINE ? 3 : as : as];''',
                 '  return our_sizes[0]; /* normal 30 fps mode only */')
    replace_once(cp, 'carplay_choice = ready && unit->dll;', 'carplay_choice = 0;')
    # The app may be restored by the car automatically. Until a deliberate
    # CarPlay tile/size request, only read status and firmware identification.
    # The worker applies the existing crash-marker logic on the first request.
    replace_once(cp, 'static volatile int wanted, full, new_size, presses, ending;',
                 'static volatile int wanted, full, new_size, presses, ending;\nstatic volatile int driveview_requested, driveview_activated;')
    replace_once(cp, 'int size = refused ? 0 : sizes();',
                 'int size = refused || !driveview_activated ? 0 : sizes();')
    replace_once(cp, 'if (ready) put_back();', 'if (ready && driveview_activated) put_back();')
    replace_once(cp, '    int go = wanted && full;',
                 '    if (ready && driveview_requested && !driveview_activated) { driveview_requested = 0; driveview_activated = 1; first_size(); }\n    int go = wanted && full;')
    replace_once(cp, 'if (!opened && carplay_link == LINK_PHONE)',
                 'if (driveview_activated && !opened && carplay_link == LINK_PHONE)')
    replace_once(cp, 'lock_init(&placing); first_size(); thread_start("carplay", worker',
                 'lock_init(&placing); thread_start("carplay", worker')
    replace_once(cp, 'void carplay_resize(void) { new_size = 1; }',
                 'void carplay_resize(void) { if (driveview_activated) new_size = 1; else driveview_requested = 1; }')
    replace_once(cp, 'void carplay_show(int on) { if (on && carplay_live < 0) carplay_live = LIVE_NO; wanted = on; }',
                 'void carplay_show(int on) { if (on && carplay_live < 0) carplay_live = LIVE_NO; if (!driveview_activated) driveview_requested = on; wanted = on; }')
    # Force the existing CPU decoder. Remove the hardware status-only probe;
    # it is unnecessary in a build that cannot use the hardware decoder.
    replace_once(video, 'static int soft;', 'static const int soft = 1;')
    replace_once(video, '''  HANDLE own = LoadLibraryW(L"libomxr_core.dll");
  if (!own) { soft = 1; LOG("[video] the unit has no libomxr_core.dll: it is decoded on the processor"); look_for_cores(); }''',
                 '  LOG("[video] DriveView: software decoder only"); look_for_cores();')
    replace_once(video, '''    HANDLE e;                                          /* the unit's decoder library makes an event of this name while it is at work */
    ready_told = 1;
    SetLastError(0);
    e = CreateEventW(0, 0, 0, L"AVCDECResEvent");
    int there = GetLastError() == 183;
    if (e) CloseHandle(e);
    LOG("[video] the unit's own decoder is %s", there ? "in use" : "free");''',
                 '    ready_told = 1; /* no shared hardware event is opened */')
    replace_once(video, 'want.plane = carplay_plane;', 'want.plane = 0;')
    # Keep the original PartNumber in this ZIP-only candidate rather than
    # inventing a Volvo firmware part number. No VBF may be made here.
    conf = source / 'ihu30' / 'app.conf'
    text = conf.read_text(encoding='utf-8')
    for key, value in [('Version', '2'), ('VersionName', VERSION)]:
        text, changed = re.subn(r'^' + key + r'\s*=.*$', f'{key} = {value}', text, flags=re.M)
        if changed != 1:
            raise RuntimeError(f'Unexpected app.conf: {key}')
    conf.write_text(text, encoding='utf-8')


def verify(pkg):
    exe = pkg / 'DriveViewDIM.exe'
    data = exe.read_bytes()
    assert (pkg / 'DriveViewWeb.exe').is_file(), 'missing browser'
    assert (pkg / 'ManifestFile.ini').is_file(), 'missing manifest'
    # Inspect the actual linked executable: neither the shared event nor the
    # shared decoder-recovery file may survive the build, in either encoding.
    for forbidden in ('AVCDECResEvent', 'CarPlayCore-decoder.open'):
        for encoding in ('ascii', 'utf-16-le'):
            if forbidden.encode(encoding).lower() in data.lower():
                raise RuntimeError(f'Hardware decoder resource remains: {forbidden}')
    print('Linked binary: no hardware decoder shared event or recovery file.')


def main():
    if len(sys.argv) != 1:
        raise SystemExit('This ZIP-only build accepts no VBF or other options.')
    target = ROOT / 'build' / 'driveview-software' / 'pkg'
    with tempfile.TemporaryDirectory(prefix='driveview-software-') as tmp:
        source = Path(tmp) / 'source'
        shutil.copytree(ROOT, source, ignore=shutil.ignore_patterns('.git', 'build', 'packages', '__pycache__'))
        prepare(source)
        subprocess.check_call([sys.executable, 'build.py', 'ihu30'], cwd=source)
        pkg = source / 'build' / 'ihu30' / 'pkg'
        verify(pkg)
        if target.exists():
            raise SystemExit(f'Remove old output before building again: {target}')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(pkg, target)
    print(f'Development package: {target}')


if __name__ == '__main__':
    main()
