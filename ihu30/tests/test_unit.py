#!/usr/bin/env python3
"""Runs Lysview.exe, the very file for the unit, in an ARM emulator.

  python build.py ihu30 && python build.py ihu30 fake && python ihu30/tests/test_unit.py [story] [-v]        needs: pip install "unicorn>=2"

Windows CE, Qt, OpenGL ES and the decoder are stand-ins, from SensusAuto's tests/emulate.py (GPL 2.0). The unit's CarPlay program, its menu,
its player and the iPhone are stand-ins too, made after what the programs of an IHU 3.2 and a 3.0 do. So this shows that the program does what it
should with them, not that the unit behaves like them. Time is made up."""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

STORIES = ["show", "small", "menu", "jam", "silent", "nothing", "gone", "stale", "other", "closed", "refused", "back", "busy", "chosen", "leave", "own", "faster", "clock", "swipes", "broken", "early", "again", "web", "nosite", "replug", "handed", "nolist"]
STORIES += [s + "@3.0" for s in STORIES] + ["soft@3.0", "hurt@3.0", "lag@3.0", "late@3.0", "slow", "slow@3.0", "race", "race@3.0", "race2@3.0", "reverse@3.0", "reverse_call@3.0", "reverse_short@3.0", "reverse_twice@3.0", "reverse_end@3.0", "keeps", "keeps@3.0"]              # the same with the other known unit, and its own: no decoder library
STORIES += [s + "@hw" for s in ("plane", "small", "menu", "jam", "playerless", "silent", "nothing", "gone", "stale", "other", "closed", "refused", "back", "busy", "leave", "own", "faster", "clock", "swipes", "broken", "early", "again", "web", "replug", "handed", "nolist",
                                "late", "slow", "race", "race2", "covered", "coveredlong", "camerastream", "camerarace", "cameratwice", "camerafirst", "notjoined", "stops", "falls", "nokey", "opening", "fine", "finefails", "finesilent", "smoothfails", "smoothagain", "bothfail", "smooth", "fineend", "smoothend", "chosen", "taken_", "unseen", "coveredever", "coveredcall", "reverse", "reverse_call", "reverse_short", "reverse_twice", "reverse_end", "reverse_slow", "reverse_thrice", "reverse_given", "reverse_lost", "away", "strange", "wish")]      # a 3.0 whose own filters show the picture
if len(sys.argv) < 2 or sys.argv[1] not in STORIES:
    with ThreadPoolExecutor(min(len(STORIES), os.cpu_count() or 1)) as pool:       # each story is a program of its own
        done = list(pool.map(lambda s: subprocess.run([sys.executable, __file__, s] + sys.argv[1:], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT), STORIES))
    print("".join(d.stdout for d in done), end="")
    sys.exit("FAILED" if any(d.returncode for d in done) else 0)

from unicorn import Uc, UcError, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MODE_THUMB  # noqa: E402
from unicorn.arm_const import *  # noqa: E402, F403

(STORY, _, MODEL), VERBOSE = sys.argv[1].partition("@"), "-v" in sys.argv
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HW = MODEL == "hw"
PKG = os.path.join(ROOT, "build", "ihu30", *["fake"] * HW, "pkg")
UNIT = os.path.join(ROOT, "build", "ihu30", "test", sys.argv[1])
HOME = "\\HDD3\\Qt\\0x000000B9\\"
EXE = "Lysview.exe"
STUBS, HEAP, HEAP_SIZE, STACKS, STACK, BACK, SHARED = 0x70000000, 0x20000000, 0x08000000, 0x60000000, 0x100000, 0x700FFF00, 0x58000000
R = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]
NEVER = float("inf")


def real(path): return os.path.join(UNIT, *[p for p in path.split("\\") if p])


def put(path, data=b""):
    os.makedirs(os.path.dirname(real(path)), exist_ok=True)
    open(real(path), "wb").write(data)


shutil.rmtree(UNIT, ignore_errors=True)
shutil.copytree(PKG, real(HOME + "app"))

# ---- the processor and its memory ----
uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A9 if MODEL else UC_CPU_ARM_CORTEX_A15)      # a 3.0's refuses sdiv, udiv and vfma
uc.reg_write(UC_ARM_REG_C1_C0_2, uc.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
u32 = lambda a: struct.unpack("<I", uc.mem_read(a, 4))[0]
i32 = lambda a: struct.unpack("<i", uc.mem_read(a, 4))[0]
s32 = lambda v: v - (1 << 32) if v >> 31 else v
w32 = lambda a, *v: uc.mem_write(a, struct.pack("<%dI" % len(v), *[x & 0xFFFFFFFF for x in v]))
wput = lambda a, t: uc.mem_write(a, t.encode("utf-16le") + b"\0\0")
for at, n in ((HEAP, HEAP_SIZE), (STUBS, 0x100000), (STACKS, 32 * STACK), (SHARED, 0x100000)): uc.mem_map(at, n)
heap_at, sizes, spare = HEAP, {}, {}


def cstr(a):
    b = b""
    while b"\0" not in b: b += bytes(uc.mem_read(a + len(b), 16))
    return b[:b.index(b"\0")].decode("latin-1")


def wstr(a, n=None):
    out = ""
    while n is None or len(out) < n:
        c = struct.unpack("<H", uc.mem_read(a + 2 * len(out), 2))[0]
        if n is None and not c: break
        out += chr(c)
    return out


def alloc(n):
    global heap_at
    n = max(8, (n + 7) & ~7)
    if spare.get(n): a = spare[n].pop(); uc.mem_write(a, b"\0" * n)
    else:
        a, heap_at = heap_at, heap_at + n + 16
        assert heap_at < HEAP + HEAP_SIZE, "out of memory"
        uc.mem_write(a + n, b"\xA5" * 16)                # a fence behind each block
    sizes[a] = n
    return a


# ---- the program ----
exe = open(os.path.join(PKG, EXE), "rb").read()
pe = struct.unpack_from("<I", exe, 0x3C)[0]
opt = pe + 24
entry, base = struct.unpack_from("<I", exe, opt + 16)[0], struct.unpack_from("<I", exe, opt + 28)[0]
uc.mem_map(base, (struct.unpack_from("<I", exe, opt + 56)[0] + 0xFFF) & ~0xFFF)
for i in range(struct.unpack_from("<H", exe, pe + 6)[0]):
    vs, va, rs, ro = struct.unpack_from("<4I", exe, opt + struct.unpack_from("<H", exe, pe + 20)[0] + 40 * i + 8)
    uc.mem_write(base + va, exe[ro:ro + min(rs, vs)])
names, by_name = [], {}


def stub(name):
    if name not in by_name:
        by_name[name] = STUBS + 4 * len(names)
        uc.mem_write(by_name[name], b"\x70\x47\x00\xbf")      # bx lr
        names.append(name)
    return by_name[name] | 1


o = base + struct.unpack_from("<I", exe, opt + 104)[0]
while u32(o + 12):
    ilt, iat, k = base + (u32(o) or u32(o + 16)), base + u32(o + 16), 0
    while u32(ilt + 4 * k):
        n = cstr(base + u32(ilt + 4 * k) + 2)
        w32(iat + 4 * k, alloc(32) if n.startswith("?staticMetaObject") else stub(n))
        k += 1
    o += 20

# ---- threads: one runs until it waits ----
now, stop, in_call, ended = 1000.0, None, 0, None
threads, current, stacks, born, pending = [], None, list(range(32)), [], []


class Thread:
    def __init__(self, fn, args, name):
        self.name, self.wake, self.on, self.then, self.waits_for = name, now, None, None, None
        self.place = stacks.pop(0)
        for r in R: uc.reg_write(r, 0)
        for r, a in zip(R, args): uc.reg_write(r, a & 0xFFFFFFFF)
        sp = STACKS + STACK * (self.place + 1) - 64
        for i, a in enumerate(args[4:]): w32(sp + 4 * i, a)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, BACK | 1)
        uc.reg_write(UC_ARM_REG_PC, fn)
        self.ctx, self.pc = uc.context_save(), fn


def run(t, result=None):
    global current, stop
    current, stop = t, None
    uc.context_restore(t.ctx)
    if result is not None: uc.reg_write(R[0], result & 0xFFFFFFFF)
    try: uc.emu_start(t.pc, BACK)
    except UcError as e:
        print("CRASH in", t.name, e, "pc %x lr %x sp %x" % tuple(uc.reg_read(r) for r in (UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP)))
        raise
    if stop is None:
        t.wake = NEVER
        if t in threads: threads.remove(t); stacks.append(t.place)
        return "ended"
    t.pc, t.ctx = uc.reg_read(UC_ARM_REG_LR), uc.context_save()
    if stop != "Wait": t.waits_for = None
    return stop


def pause(why, until_, on=None, then=None):
    global stop
    assert not in_call, "the first thread waits in " + why
    assert not held, "asleep with the unit's lock %s" % held
    stop = why
    current.wake, current.on, current.then = until_, on, then
    uc.emu_stop()


def call(fn, *args):
    """a function of the program on the first thread, which waits in exec()"""
    global in_call, current
    before, current = current, gui
    uc.context_restore(gui.ctx)
    for r, v in zip(R, args): uc.reg_write(r, v & 0xFFFFFFFF)
    uc.reg_write(UC_ARM_REG_LR, BACK | 1)
    in_call = 1
    uc.emu_start(fn, BACK)
    in_call = 0; current = before
    return uc.reg_read(R[0])


# ---- the stand-ins ----
files, events, next_handle, locks, last_error, held, soon_done = {}, {}, 100, {}, 0, [], []
wrote = {}                                             # bytes into each file
props, links, timers, drawn, updates, tiles = {}, {}, {}, {}, 0, []
layout = (0, 0, 0, 0, 0, 0, 0)
running, free_mb = ["nk.exe", "QtArbiter.exe", "DiPO.exe", EXE], 2000
MAY_WRITE = re.compile(r"\\HDD3\\Qt\\0x000000B9\\(data|app\\log\.txt)|\\UH2\\lysview\\", re.I)


class Browser:
    """Web.exe's side of the shared memory (view/web.h). test_web.py runs the real one"""
    SIZE, COMMANDS, STATE, URL, TITLE, LINES, PIXELS = 22772 + 2 * 4 * 748 * 760, 284, 2348, 2364, 3164, 3572, 22772
    at, starts, killed, gone, handle, framework, listener = 0, [], 0, set(), 0, [], 0

    def got():
        """the commands that have come"""
        b, put = Browser.at, u32(Browser.at + 276)
        c = [struct.unpack("<2i", uc.mem_read(b + 284 + 8 * (i % 256), 8)) for i in range(u32(b + 280), put)]
        w32(b + 280, put)
        return c

    def draw(h, colour):
        b, n = Browser.at, u32(Browser.at + 2332) + 1
        uc.mem_write(b + Browser.PIXELS + (n & 1) * 4 * 748 * 760, struct.pack("<I", colour) * 748 * h); w32(b + 2340 + 4 * (n & 1), h); w32(b + 2332, n)


class Decoder:
    comp, cb, state, ports, buffers, inputs, free_out, given, made, freed, delay, deaf, ready = 0, 0, 1, {}, {0: [], 1: []}, [], [], [], 0, 0, 0, False, 0
    use, open_, takes = "", 0, 100


def arg(i): return uc.reg_read(R[i]) if i < 4 else u32(uc.reg_read(UC_ARM_REG_SP) + 4 * (i - 4))


def handle(v):
    global next_handle
    next_handle += 4
    files[next_handle] = v
    return next_handle


def changes(path):
    assert MAY_WRITE.match(path), "it writes to " + path
    return real(path)


def find_data(a, d, name):
    p = os.path.join(d, name)
    uc.mem_write(a, b"\0" * 560)
    w32(a, 0x10 if os.path.isdir(p) else 0x80); w32(a + 28, 0, os.stat(p).st_size)
    wput(a + 40, name)


def omx_state(d, new): d.state = new; pending.append((u32(d.cb), (d.comp, 0, 0, 0, new, 0)))


def on_call(_uc, at, _size, _):
    global updates, last_error
    n = names[(at - STUBS) // 4]
    r = 0
    if n.startswith("omx."): dec = Decoder; assert dec.use and dec.comp == arg(0)
    elif n == "OMX_Deinit": assert not Decoder.use
    if n == "EnterCriticalSection":
        o = locks.get(arg(0))
        assert o is None or o[0] is current, "%s waits for a lock that %s holds while it sleeps" % (current.name, o[0].name)
        locks[arg(0)] = (current, (o[1] if o else 0) + 1); return
    if n == "LeaveCriticalSection":
        o = locks[arg(0)]; assert o[0] is current
        locks[arg(0)] = (current, o[1] - 1) if o[1] > 1 else None; return
    if n == "WriteFile": wrote[files[arg(0)].name] = wrote.get(files[arg(0)].name, 0) + arg(2)
    if n == "GetTickCount": r = int(now + GPU.lost)
    elif n == "LocalAlloc": r = alloc(arg(1))
    elif n == "LocalFree": spare.setdefault(sizes.pop(arg(0)), []).append(arg(0))
    elif n == "memcpy":
        uc.mem_write(arg(0), bytes(uc.mem_read(arg(1), arg(2))))
        return
    elif n == "Sleep": return pause("Sleep", now + max(1, arg(0)))
    elif n == "CreateEventW": r = handle("event " + (wstr(arg(3)) if arg(3) else "")); events[r] = bool(arg(2))
    elif n == "CreateMutexW": r = handle("mutex " + (wstr(arg(2)) if arg(2) else ""))
    elif n == "ReleaseMutex": held.remove(files[arg(0)]); r = 1
    elif n == "EventModify":
        events[arg(0)] = arg(1) == 3; r = 1
        if files[arg(0)] == "event DIPOQUEUEEVENT": events[arg(0)] = False; Car.signal()
        if files[arg(0)] == "event UI_FUNCDB_SERVER_FUNCWAIT_07": Car.signalled = True
        if files[arg(0)] == "event EVHANDLER_EVNAME_7": Car.woken = True
    elif n == "CreateProcessW":
        assert wstr(arg(0)) == HOME + "app\\Web.exe"; h = handle("browser"); Browser.starts.append(int(wstr(arg(1)))); Browser.handle = h; w32(arg(9), h, handle("thread"), 1, 2); r = 1
    elif n == "TerminateProcess": assert files[arg(0)] == "browser"; Browser.killed += 1; Browser.gone.add(arg(0)); r = 1
    elif n == "GetExitCodeProcess": w32(arg(1), 0xC0000005); r = 1
    elif n == "WaitForSingleObject" and files[arg(0)] == "browser": assert arg(1) == 0; r = 0 if arg(0) in Browser.gone else 258
    elif n == "WaitForSingleObject":
        e, ms = arg(0), arg(1)
        if files[e] == "mutex UI_FUNCDB_QUEUE_SYNC_FUNCTION_07" and Car.locked:
            def ours(): held.append(files[e]); return 0
            return pause("Wait", now + ms, lambda: not Car.locked, lambda: 258 if Car.locked else ours())
        if files[e][:5] == "mutex": held.append(files[e]); uc.reg_write(R[0], 0); return      # pause() sees to it that none is held in sleep

        def end():
            if events.get(e): events[e] = False; return 0
            return 258
        current.waits_for = files[e]
        return pause("Wait", NEVER if ms == 0xFFFFFFFF else now + ms, lambda: events.get(e), end)
    elif n in ("GetLocalTime", "GetSystemTime"): uc.mem_write(arg(0), struct.pack("<8H", 2026, 12, 6, 26, 12, 30, 15, 0))
    elif n == "GetLastError": r = last_error
    elif n == "SetLastError": last_error = arg(0)
    elif n == "GetDiskFreeSpaceExW": uc.mem_write(arg(1), struct.pack("<Q", free_mb << 20)); r = 1
    elif n == "GetModuleFileNameW": wput(arg(1), HOME + "app\\" + EXE); r = len(HOME) + 4 + len(EXE)
    elif n == "CreateFileMappingW" and wstr(arg(5)) == "LysviewWeb":
        assert arg(4) == Browser.SIZE, arg(4)
        if not Browser.at: Browser.at = 0x50000000; uc.mem_map(Browser.at, 0x500000); Car.shared["LysviewWeb"] = Browser.at
        r = handle("LysviewWeb")
    elif n == "CreateFileMappingW": r = handle(wstr(arg(5))); last_error = 183 if files[r] in Car.shared else 0
    elif n == "MapViewOfFile": r = Car.shared[files[arg(0)]]
    elif n == "UnmapViewOfFile": assert arg(0) in Car.shared.values(); r = 1
    # files
    elif n == "CreateFileW":
        name, w, how = wstr(arg(0)), arg(1) & 0x40000000, arg(4)
        p = changes(name) if w else real(name)
        try:
            r = handle(open(p, "rb" if not w else "r+b" if how == 3 or how == 4 and os.path.exists(p) else "w+b"))
        except OSError: r, last_error = 0xFFFFFFFF, 2
    elif n == "ReadFile": d = files[arg(0)].read(arg(2)); uc.mem_write(arg(1), d); w32(arg(3), len(d)); r = 1
    elif n == "WriteFile": files[arg(0)].write(bytes(uc.mem_read(arg(1), arg(2)))); w32(arg(3), arg(2)); r = 1
    elif n == "SetFilePointer": files[arg(0)].seek(s32(arg(1)), arg(3)); r = files[arg(0)].tell()
    elif n == "GetFileSize":
        f = files[arg(0)]
        if f.writable(): f.flush()
        r = os.fstat(f.fileno()).st_size
    elif n == "FlushFileBuffers": files[arg(0)].flush(); r = 1
    elif n in ("CloseHandle", "CloseToolhelp32Snapshot", "FindClose"):
        f = files.pop(arg(0), None); r = 1
        if hasattr(f, "close"): f.close()
    elif n in ("DeleteFileW", "MoveFileW", "CreateDirectoryW"):
        p = changes(wstr(arg(0)))
        try: os.remove(p) if n[0] == "D" else os.mkdir(p) if n[0] == "C" else os.rename(p, changes(wstr(arg(1)))); r = 1
        except OSError: pass
    elif n == "GetFileAttributesW": p = real(wstr(arg(0))); r = 0xFFFFFFFF if not os.path.exists(p) else 0x10 if os.path.isdir(p) else 0x80
    elif n == "FindFirstFileW":
        d, _, pat = wstr(arg(0)).rpartition("\\")
        d = real(d); pat = pat.rstrip("*").lower()
        got = sorted(f for f in os.listdir(d) if f.lower().startswith(pat)) if os.path.isdir(d) else []
        if got: find_data(arg(1), d, got[0]); r = handle([d, got[1:]])
        else: r = 0xFFFFFFFF
    elif n == "FindNextFileW":
        d, rest = files[arg(0)]
        if rest: find_data(arg(1), d, rest.pop(0)); r = 1
    elif n == "wsprintfW":
        f, k, out, i = wstr(arg(1)), 2, "", 0
        while i < len(f):
            if f[i] != "%": out += f[i]; i += 1; continue
            j = i + 1
            while f[j] in "0123456789": j += 1
            out += wstr(arg(k)) if f[j] == "s" else ("%" + f[i + 1:j + 1]) % arg(k); k += 1; i = j + 1
        wput(arg(0), out); r = len(out)
    # programs and libraries
    elif n == "CreateThread": r = handle("thread"); born.append((arg(2), arg(3))); arg(5) and w32(arg(5), 0x500)
    elif n in ("CeSetThreadPriority", "AddVectoredExceptionHandler"): r = 1
    elif n == "LoadLibraryW": r = 0 if (REAL and wstr(arg(0)) == "libomxr_core.dll") or wstr(arg(0)) == "NDeviceLib.dll" else handle(wstr(arg(0)))
    elif n == "GetProcAddressW": r = stub(wstr(arg(1)))
    elif n == "CeGetTotalProcessors": r = 4
    elif n == "CeGetIdleTimeEx": assert 1 <= arg(0) <= 4; w32(arg(1), int(now) * arg(0) // 5); r = 1
    elif n == "GetCurrentProcessorNumber":            # asked once for each picture that the program has decoded itself
        if STORY == "lag": return pause("Sleep", now + Decoder.takes)
    elif n == "CeGetProcessAffinity": w32(arg(1), 1); r = 1
    elif n == "CeSetProcessAffinity": assert arg(1) == 0; r = 1
    elif n == "??_FIPI_ExternalInterface@@QAAXXZ": uc.mem_write(arg(0), b"\1" * 0x600); Car.interface = arg(0)
    elif n == "?GetInstance@IPI_ExternalInterface@@KAPAV1@XZ": r = Car.interface
    elif n == "CreateToolhelp32Snapshot": r = handle([list(enumerate(running)), 0])
    elif n in ("Process32First", "Process32Next"):
        have, i = s = files[arg(0)]
        s[1] += 1
        if i < len(have): a = arg(1); assert u32(a) == 564, u32(a); r = 1; w32(a + 8, 0x100 + have[i][0]); wput(a + 36, have[i][1])
    # the unit's CarPlay program
    elif n == "OpenProcess": assert arg(2) == Car.ID; r = 0 if STORY == "closed" else handle("DiPO.exe"); last_error = 5
    elif n == "ReadProcessMemory":
        a, size = arg(1), arg(3)
        assert files[arg(0)] == "DiPO.exe"
        if Car.lives and Car.LOW <= a and a + size <= Car.HIGH: uc.mem_write(arg(2), bytes(Car.mem[a:a + size])); w32(arg(4), size); r = 1
    elif n == "WriteProcessMemory":
        a, size = arg(1), arg(3); assert files[arg(0)] == "DiPO.exe"
        assert a >= (0xB8000 if MODEL else 0xC0000), "it writes into the code: %x" % a
        if Car.lives and STORY != "refused": Car.mem[a:a + size] = uc.mem_read(arg(2), size); Car.written.append((a, size)); w32(arg(4), size); r = 1
        if Car.camera_at and Car.camera_at == {(Car.STATUS, 3): "poked", (Car.ASK, 1): "asked"}.get((a, Car.mem[a])): Car.camera_at = None; w32(Car.QUEUE + 20, 0, 0); Car.event(lambda: Car.said(0))
        if Car.camera_at is not None and Car.camera_at == {(Car.STATUS, 3): Car.OTHER, (Car.ASK, 1): 3}.get((a, Car.mem[a])):      # its word is in the queue, and DiPO.exe has not come to it
            w32(Car.QUEUE + 20, 0, 0); soon_done.append((now + 30, lambda: Car.camera_at is None or (setattr(Car, "camera_at", None), Car.event(lambda: Car.said(0)))))
    elif n == "?NotifyTouchEvent@IPI_DiPO@@SA?AW4IPI_RESULT@@EPAKK@Z":
        assert Car.interface, "IPILib without its object: the program would end here"
        Car.name_finger(arg(0), u32(arg(1)), arg(2))
    # the decoder
    elif n == "OMX_FreeHandle": dec = Decoder; assert dec.comp == arg(0); assert not any(dec.buffers.values()); dec.freed += 1; dec.use = ""
    elif n == "OMX_GetHandle":
        assert cstr(arg(1)) == "OMX.RENESAS.VIDEO.DECODER.H264"
        dec = Decoder; assert not dec.use; dec.use = "used"
        c = dec.comp = alloc(0x80); dec.cb = arg(3); dec.state = 1; dec.inputs = []; dec.free_out = []; dec.buffers = {0: [], 1: []}
        dec.ports = {0: [0x60, 0, 0, 0, 4, 2, 0x80000] + [0] * 17, 1: [0x60, 0, 1, 1, 6, 4, 1 << 20] + [0] * 17}
        for off, f in ((0x14, "omx.command"), (0x18, "omx.get"), (0x1C, "omx.set"), (0x38, "omx.allocate"), (0x3C, "omx.free"), (0x40, "omx.empty"), (0x44, "omx.fill")): w32(c + off, stub(f))
        w32(arg(0), c)
    elif n == "omx.command": omx_state(dec, arg(2)) if arg(2) != 2 or dec.state == 3 else setattr(dec, "want_idle", True)
    elif n in ("omx.get", "omx.set"):
        what, a = arg(1), arg(2)
        if what == 0x01000004: w32(a + 8, 2, 0)
        elif what == 0x02000001:
            p = dec.ports[u32(a + 8)]
            if n == "omx.get": w32(a, *p)
            else:
                p[:] = struct.unpack("<24I", uc.mem_read(a, 96))
                if p[2]: p[6] = p[14] * p[15] * 3 // 2
    elif n == "omx.allocate":
        b = alloc(0x4C); w32(b, 0x4C, 0, alloc(arg(4)), arg(4)); w32(arg(1), b); dec.buffers[arg(2)].append(b)
        if sum(len(x) for x in dec.buffers.values()) == 10: omx_state(dec, 2)
    elif n == "omx.free": assert dec.state == 1; b = arg(2); dec.buffers[arg(1)].remove(b); [spare.setdefault(sizes.pop(x), []).append(x) for x in (u32(b + 8), b)]
    elif n == "omx.fill": dec.free_out.append(arg(1))
    elif n == "omx.empty": b = arg(1); assert dec.state == 3; dec.inputs.append((bytes(uc.mem_read(u32(b + 8), u32(b + 0x10))), b)); assert u32(b + 0x40) == 0x10
    # Qt
    elif n == "?fromWCharArray@QString@@SA?AV1@PBGH@Z": t = wstr(arg(1), arg(2)); a = alloc(2 * len(t) + 2); wput(a, t); w32(arg(0), a); r = arg(0)
    elif n.startswith("?utf16@"): r = u32(arg(0))
    elif n.startswith("?fromLocalFile"): w32(arg(0), u32(arg(1))); r = arg(0)
    elif n.startswith("?setSource"): props["source"] = wstr(u32(arg(1)))
    elif n == "??0QVariant@@QAA@H@Z": w32(arg(0), arg(1)); r = arg(0)
    elif n == "??0QVariant@@QAA@ABVQString@@@Z": w32(arg(0), u32(arg(1))); r = arg(0)
    # the unit's network framework
    elif n.startswith("?GetInstance@QVICIF"): r = 0x7000F100
    elif n.startswith("?SetOnEventCallback@"): Browser.framework.append("on"); Browser.listener = arg(1); r = int(STORY != "nosite")
    elif n.startswith("?SetOffEventCallback@"): Browser.framework.append("off"); r = 1
    elif n.startswith("?RequestStreamConnection@"): assert (arg(2), arg(3)) == (1, 0); Browser.framework.append(cstr(u32(arg(1)))[:u32(arg(1) + 4)]); r = 1
    elif n.startswith("?RequestStreamControl@"): Browser.framework.append(arg(1)); r = 1
    elif n.startswith("?setProperty"): props[cstr(arg(1))] = wstr(u32(arg(2))) if cstr(arg(1)) in ("webUrl", "webTitle") else i32(arg(2)); r = 1
    elif n.startswith("?rootObject"): r = 0x7000F000
    elif n.startswith("?connect@"): links[cstr(arg(2))[1:]] = (arg(3), cstr(arg(4))[1:], arg(5)); w32(arg(0), 1); r = arg(0)
    elif n.startswith("?startTimer"): timers[len(timers) + 1] = [arg(1), now + arg(1), arg(0)]; r = len(timers)
    elif n.startswith("?killTimer"): timers[arg(1)][1] = NEVER
    elif n.startswith("?timerId"): r = u32(arg(0))
    elif n.startswith("?update@"): updates += 1
    elif n.startswith("?exec@"): return pause("exec", NEVER)
    elif n == "?getWidgetAttribute@QIVIBuiltInSystemUI@@QBA?AUSystemUI_LayoutInfo@@XZ": w32(arg(1), *layout); r = arg(1)
    elif n.startswith("?requestGetStartUp"): w32(arg(1), 0, 0, 0, 0); r = arg(1)
    elif n.startswith("?registerApp"): tiles.append(wstr(u32(arg(1))))
    elif n.startswith("??0"): r = arg(0)
    # OpenGL ES
    elif n in ("glTexImage2D", "glTexSubImage2D") and arg(8) and (arg(3) if n == "glTexImage2D" else arg(4)) * {0x1909: 1, 0x190A: 2}.get(arg(6), 4) % 4: raise AssertionError("OpenGL steps whole words from row to row")
    elif n in ("glGetShaderiv", "glGetProgramiv"): w32(arg(2), 1)
    elif n == "glGetIntegerv": w32(arg(1), *((0, 0, 768, 1024) if arg(0) == 0x0BA2 else (4,) if arg(0) == 0x0CF5 else (7,)))
    elif n == "glGetVertexAttribiv": w32(arg(2), 0)
    elif n in ("glCreateShader", "glCreateProgram"): r = 5
    elif n == "glGenTextures": w32(arg(1), *range(11, 11 + arg(0)))
    elif n == "glGetString": r = alloc(400); uc.mem_write(r, b"GL_FIRST " + b"x" * 200 + b" GL_LAST\0")
    elif n == "glActiveTexture": GPU.unit = arg(0) & 3
    elif n == "glBindTexture": GPU.bound[GPU.unit] = arg(1)
    elif n == "glTexImage2D" and not arg(8): GPU.size[GPU.bound[GPU.unit]] = arg(3), arg(4), arg(6)
    elif REAL and n in ("glTexImage2D", "glTexSubImage2D"):
        w, h, form = (arg(3), arg(4), arg(6)) if n == "glTexImage2D" else (arg(4), arg(5), arg(6))
        plane = GPU.unit; row = w * {0x1909: 1, 0x190A: 2}.get(form, 4); all_ = bytes(uc.mem_read(arg(8), row * h))
        GPU.planes[plane] = b"".join(all_[y * row:y * row + (374 if plane else 748)] for y in range(h))      # the rows are longer than the picture is wide
        if len(GPU.planes) == 3:
            pairs = bytearray(2 * len(GPU.planes[1])); pairs[::2], pairs[1::2] = GPU.planes[1], GPU.planes[2]
            shown.append(hashlib.md5(GPU.planes[0] + pairs).hexdigest()); GPU.planes.clear(); GPU.lost += GPU.cost
    elif n == "glTexSubImage2D" and not REAL: GPU.fill(arg(4), arg(5), arg(6), arg(8))
    elif n == "glGetError": r, GPU.error = GPU.error, 0
    elif n == "glTexImage2D": drawn[arg(6)] = (arg(3), arg(4), bytes(uc.mem_read(arg(8), 8))); GPU.fill(arg(3), arg(4), arg(6), arg(8))
    elif n == "glViewport": drawn["last"] = tuple(arg(i) for i in range(4))
    elif n == "glDrawArrays": drawn["at"] = drawn["last"]; drawn["n"] = drawn.get("n", 0) + 1; drawn["when"] = now; GPU.draw()
    uc.reg_write(R[0], int(r) & 0xFFFFFFFF)


# ---- the unit's CarPlay program DiPO.exe, the menu, the player, and an iPhone ----
def bits(*parts): return "".join(format(v, "0%db" % n) for v, n in parts)
def ue(v): return "0" * (len(bin(v + 1)) - 3) + bin(v + 1)[2:]


def settings(w, h):
    """H.264's settings (SPS, PPS) for this size, as an iPhone made them"""
    mw, mh = (w + 15) // 16, (h + 15) // 16
    b = bits((100, 8), (0, 8), (31, 8)) + ue(0) + ue(1) + ue(0) + ue(0) + "00" + ue(0) + ue(2) + ue(4) + "0" + ue(mw - 1) + ue(mh - 1) + "11" + "1" + ue(0) + ue((mw * 16 - w) // 2) + ue(0) + ue((mh * 16 - h) // 2) + "0" + "1"
    b += "0" * (-len(b) % 8)
    raw = bytes(int(b[i:i + 8], 2) for i in range(0, len(b), 8))
    return [b"\x27" + re.sub(b"\0\0(?=[\0-\3])", b"\0\0\3", raw), b"\x28\xee\x3c\x80"]


class GPU:
    """what is bound, what each texture is of, and how long it takes to fill one. Textures 11 to 13 are brightness and one or two colours, 14 is the browser's"""
    unit, bound, size, of, lost, busy, wrong, error = 0, [0] * 4, {}, {}, 0, 0, [], 0
    planes = {}
    cost = 0                                          # ms, for each texture; twice that if it is four in one, as in the car

    @staticmethod
    def fill(w, h, form, at):
        t = GPU.bound[GPU.unit]
        if t == 14: return
        if GPU.size.get(t) != (w, h, form): GPU.wrong.append((t, w, h, form))
        bytes_ = w * h * {0x1909: 1, 0x190A: 2}.get(form, 4)
        GPU.of[t] = at - (2 * bytes_ if t > 11 else 0)                           # where its picture begins: the colour is half as much, after the brightness
        GPU.lost += GPU.cost * (1 if form in (0x1909, 0x190A) else 2)

    @staticmethod
    def draw():
        a, b = GPU.bound[:2]
        if a != 14 and (b != a + 1 or GPU.of.get(a) is None or GPU.of[a] != GPU.of.get(b)): GPU.wrong.append(("of two pictures", a, b))


REAL, shown = STORY in ("soft", "hurt", "lag", "falls"), []         # a real video, decoded by the program itself
if REAL:
    DATA = os.path.join(ROOT, "ihu30", "tests", "data")
    WANT = open(os.path.join(DATA, "phone.md5")).read().split()
    UNITS, VIDEO = [u for u in re.split(rb"\x00?\x00\x00\x01", open(os.path.join(DATA, "phone.h264"), "rb").read()) if u], [[]]
    for unit in UNITS:                               # one list for each picture: what comes before it, and itself
        VIDEO[-1].append(unit)
        if unit[0] & 31 in (1, 5): VIDEO.append([])
    VIDEO.pop()


class Car:
    LOW, HIGH, ID, RING = 0x10000, 0x300000, 0x102, 0x70800
    CLIENT, SCREEN, INPUT, THREAD, LIST, TOLD = 0x200000, 0x201000, 0x202000, 0x203000, 0x204000, 0x205000
    # what differs between a 3.0 and a 3.2: two globals, two places in the client, and the number for "something else is on the screen"
    STATUS, GLOBALS, AT_TOLD, AT_SETTINGS, OTHER = (0xBBA60, 0xC9150, 0x24, 0x34, 4) if MODEL else (0xC2ADC, 0xD038C, 0x2C, 0x3C, 6)
    camera_at, whole = None, False                     # when the menu says that the camera is on, see camerafirst(); a whole picture is sent next
    never, relaxed = False, 0                                                                   # how often the car has allowed the phone to take the screen, unasked by the menu
    CODE_IN_DLL, DLL_LIST, LISTED_TOLD = 0x220000, 0x220000 + 0x1E8E8, 0x206000     # a 3.0's list of what its iPhones were told
    CLIENT_AT = GLOBALS
    SESSION, ASK_KIND, ASK, ASK_NOT, STREAM = GLOBALS + 4, GLOBALS + 0xC, GLOBALS + 0x2D, GLOBALS + 0x30, GLOBALS + 0x61
    UNIT, OURS = (748, 480, 134, 86, 8, 60), (748, 856, 134, 153, 8, 30)
    mem, lives, written, says, asked_menu, asked_phone, fingers, sent, lost = bytearray(HIGH), True, [], [], [], [], [], [], 0
    signalled, woken, locked, waits, todo, busy, slow = False, False, False, False, [], 0, 0
    answers, plays, phone_sends, stream, size, touches, parts = True, True, True, False, None, [], []
    interface, event_set, player, played = 0, False, "none", 0      # player: "waits" for the ring's event, "reads", "failed", "none"
    shared = {"UI_FUNCDB_SHAREDINFO_MEMORY": SHARED, "UI_FUNCDB_QUEUE_FUNCTION_07": SHARED + 0x8000, "DIPOQUEUEMEM": SHARED + 0x20000}
    LISTED, QUEUE, DATA = SHARED + 4, SHARED + 0x8000, SHARED + 0x20000

    def get(a): return struct.unpack_from("<I", Car.mem, a)[0]
    def put(a, *v): struct.pack_into("<%dI" % len(v), Car.mem, a, *v)

    def begin():
        c, total = Car, 0x811C9DC5
        for i in range(0x1A000 // 4 - 1): total = total * 0x01000193 & 0xFFFFFFFF                      # its code is zeros here, and a last word that makes the sum right
        target = 0xD9E75D0D if MODEL else 0x4971FD1F
        c.put(0x38000 - 4, total ^ (target * pow(0x01000193, -1, 1 << 32) & 0xFFFFFFFF) if STORY != "other" else 1)
        c.put(c.STATUS, c.OTHER); c.put(c.GLOBALS, c.CLIENT); c.put(Car.SESSION, 1); c.put(c.GLOBALS + 0x1C, c.SCREEN, c.INPUT); c.mem[Car.ASK_NOT] = 1
        c.put(c.CLIENT + c.AT_TOLD, 0); c.put(c.CLIENT + c.AT_SETTINGS, c.CLIENT + 0x100); c.put(c.CLIENT + 0x160, *c.UNIT); c.put(c.INPUT + 0xC, 10, 424, 748, 480)
        if MODEL: c.put(0xB810C, c.CODE_IN_DLL); c.put(c.DLL_LIST, 0)
        c.locked, c.waits, c.todo = False, False, []; c.hum()
        w32(c.LISTED + 0x80, 9)
        for i in range(9): wput(c.LISTED + 0x88 + 128 * i, "DIPO" if i == 7 else "PROGRAM%d" % i); wput(c.LISTED + 0x1488 + 128 * i, "EVHANDLER_EVNAME_%d" % i); w32(c.LISTED + 0x2888 + 4 * i, c.ID if i == 7 else 0x200 + i)
        w32(c.QUEUE, 0x10410, 0x10400, 12, 12, 0, 0, c.OTHER)                   # as the last call left it
        w32(c.DATA, 0x11435612, 0x70700, 0x70700, 0, 2)             # so that the first pictures go over its end

    def connect():
        """the first iPhone is told what the settings say; that is noted down (_SetupAirPlay), and all that follow are told what is noted"""
        c = Car
        n = c.get(c.DLL_LIST) and c.get(c.LISTED_TOLD + 0x1C)                                          # a 3.0 adds one for each connection, and uses the first
        if MODEL or not c.get(c.CLIENT + c.AT_TOLD):
            new = c.TOLD + 0x100 * n
            w, h, wm, hm, _, rate = struct.unpack_from("<6I", c.mem, c.CLIENT + 0x160); c.put(new + 0xC, 8, rate, 0, w, h, wm, hm); c.put(c.CLIENT + c.AT_TOLD, new)
            if MODEL: c.put(c.DLL_LIST, c.LISTED_TOLD); c.put(c.LISTED_TOLD, 0x156); c.put(c.LISTED_TOLD + 0x1C, n + 1, c.LISTED_TOLD + 0x100); c.put(c.LISTED_TOLD + 0x100 + 4 * n, new)
        c.size = struct.unpack_from("<2I", c.mem, c.TOLD + 0x18); c.rate = c.get(c.TOLD + 0x10); c.put(Car.SESSION, 2)
        if MODEL: c.never = True; c.put(c.SCREEN + 8, 1, 500, 1000, 500, 0)                                            # getInitialModeParam: the car has the screen, and the phone may never take it
        soon_done.append((now + 300, lambda: c.put(Car.SESSION, 4)))
    def unplug(): MODEL and Car.put(Car.CLIENT + Car.AT_TOLD, 0); Car.put(Car.SESSION, 1); Car.put(Car.SCREEN + 0x1C, 0); Car.stop()
    def phone(): return Car.get(Car.SESSION) in (3, 4)

    def round():
        """DiPO.exe's one thread for calls and events (UI_FunctionDBServer::DoAction, NEventHandler::EventWaitLoop). After a call it waits for the
        caller's second signal, without a limit, and does nothing else"""
        c, q = Car, Car.QUEUE
        if now < c.busy or c.locked or not c.answers: return
        if c.waits:
            if not c.signalled: return
            c.signalled = c.waits = False; c.woken = True
        if not c.woken: return
        if u32(q + 16):
            assert u32(q + 16) == 1 and (u32(q + 8), u32(q + 12), u32(q + 20)) == (8, 0, 0), "another function: %s" % [u32(q + 4 * i) for i in range(7)]
            v = u32(q + 24)
            if c.never and v == c.OTHER: c.relaxed += 1
            else: c.says.append(v)
            if c.camera_at == v: c.camera_at = None; c.todo.append(lambda: c.said(0))
            slow, c.slow = c.slow, 0
            c.todo += [lambda: setattr(c, "busy", now + slow), lambda: c.said(v)]; w32(q + 8, 0, 0); w32(q + 16, 4)
            c.locked = True; soon_done.append((now + 2, c.answered)); return
        c.woken = False
        while c.todo and now >= c.busy: c.todo.pop(0)()
        c.woken = bool(c.todo)

    def hum(): Car.woken = True; soon_done.append((now + 700, Car.hum))      # there is always something else for it
    def answered(): Car.signalled = Car.locked = False; Car.waits = True
    def event(what): Car.todo.append(what); Car.woken = True
    def menu(v):
        """the menu's own call, with both signals; there is room for one in the queue"""
        if u32(Car.QUEUE + 16): soon_done.append((now + 1, lambda: Car.menu(v))); return
        Car.waits = False; w32(Car.QUEUE + 20, 0, v); Car.event(lambda: Car.said(v))

    def said(v):
        """notifyApplicationScreenStatus"""
        c, before = Car, Car.get(Car.STATUS)
        if MODEL and not 0 <= v <= 4: return                                                            # it says "invalid number" and drops it
        if v != before:
            owner, popup = c.get(c.SCREEN + 0x1C), c.get(c.SCREEN + 0x58) == 3 and v == 5
            if MODEL: c.screen30(v)
            elif popup: pass
            elif v in (2, 4, 6):
                c.car_takes(0)
            elif v in (0, 1): c.car_takes(2)
            elif v == 3 and owner != 3: c.mem[Car.ASK] = 1; c.never = False      # it gives the screen up
            if not popup: c.put(c.SCREEN + 0x58, v)
            c.put(Car.STATUS, v)
        if not c.phone(): return
        c.put(c.INPUT + 0x38, int(v == 3))
        if v == 3 and not c.get(c.INPUT + 8): c.put(c.INPUT + 8, c.THREAD); c.mem[c.THREAD + 0xF0:c.THREAD + 0x100] = c.mem[c.INPUT + 0xC:c.INPUT + 0x1C]; c.put(c.THREAD + 0x108, c.LIST, c.LIST, c.LIST + 2000)
        if c.mem[Car.ASK]:
            c.mem[Car.ASK] = 0
            if not c.mem[Car.ASK_NOT] and c.get(Car.ASK_KIND) == 0: c.asked_phone.append(now); soon_done.append((now + 300, lambda: c.event(c.phone_takes)))
        if v != 3 or not c.mem[Car.STREAM]: c.mem[Car.ASK_NOT] = 0

    def screen30(v):
        """a 3.0's DiPOAppScreen::notifyApplicationScreenStatus, 0x300B8"""
        c, owner, kind = Car, Car.get(Car.SCREEN + 0x1C), Car.get(Car.SCREEN + 8)      # 1 taken, 2 given up, 3 borrowed, 4 given back
        c.mem[c.SCREEN + 0x50] = int(v == 1 and owner in (2, 3))
        if v in (0, 1):
            if owner == 2 or (owner == 0 and kind == 3): c.put(c.SCREEN + 8, 3, 500, 0, 0, 1000); c.car_takes(1)
            elif owner == 3 or (owner == 0 and kind == 1): c.never = True; c.put(c.SCREEN + 8, 1, 500, 1000, 1000, 0); c.car_takes(1)
        elif v == 3: owner < 2 and c.give_up()
        elif owner == 2 or (owner == 1 and kind == 3): c.put(c.SCREEN + 8, 3, 500, 0, 0, 500); c.car_takes(0)
        elif owner == 3 or (owner == 1 and kind == 1): c.never = False; c.put(c.SCREEN + 8, 1, 500, 500, 100, 0); c.car_takes(0)

    def give_up():
        c, kind = Car, Car.get(Car.SCREEN + 8)
        if kind == 3: c.never = False; c.put(c.SCREEN + 8, 4, 0, 0, 0, 0); c.put(c.SCREEN + 0x1C, 0); soon_done.append((now + 40, lambda: c.event(c.phone_takes)))
        elif kind == 1: c.never = False; c.put(c.SCREEN + 8, 2, 0, 0, 0, 0); c.put(c.SCREEN + 0x1C, 0); c.mem[Car.ASK] = 1

    def call_ends():
        """requestUnborrow, 0x31400: the sound of a call has ended, and no word of the menu is waited for"""
        c = Car
        if c.get(c.SCREEN + 0x1C) == 1 and c.mem[c.SCREEN + 0x50]: c.give_up()
        c.mem[c.SCREEN + 0x50] = 0
        if c.mem[Car.ASK] and not c.mem[Car.ASK_NOT]: c.mem[Car.ASK] = 0; soon_done.append((now + 40, lambda: c.event(c.phone_takes)))

    def camera_known(): return Car.get(Car.STATUS) == 0 or (Car.get(Car.STATUS) == 3 and not Car.get(Car.INPUT + 0x38))      # or the app has noted "CarPlay" meanwhile

    def car_takes(owner): Car.put(Car.SCREEN + 0x1C, owner); Car.stop()

    def phone_takes():
        """notifyModesChanged: the phone has the screen"""
        c = Car
        if not c.phone() or (MODEL and c.get(c.SCREEN + 0x1C) == 1): return                              # "Precondition is Force": lent, and nothing is done
        if c.never:                                                                                     # seen in a car: the phone says that the car has it
            if c.get(c.SCREEN + 0x1C) in (2, 3): c.put(c.SCREEN + 0x1C, 0); c.put(c.SCREEN + 8, 3, 500, 0, 0, 500)
            return
        if c.get(c.SCREEN + 0x1C) in (0, 1): c.asked_menu.append(True); c.put(c.SCREEN + 0x1C, 3)      # the menu would switch to the unit's own CarPlay view
        if not c.phone_sends or c.stream: return
        c.stream, c.mem[Car.STREAM], c.player = True, 1, "waits"
        assert not u32(c.DATA + 20), "the player would end at once: the last one's stop is still set"
        sent = [0]

        def picture():
            if not c.stream: return
            n = sent[0]; sent[0] += 1
            if c.whole: c.whole, n = False, 0
            units = (settings(*c.size) if not n else []) + [(b"\x21" if n else b"\x25") + bytes([1 + (len(c.sent) * 7 + i) % 255 for i in range(200)]) * (n % 7 * 9 + 1 if n else 150) + b"\7" * (n % 4)]
            if REAL:
                if STORY == "lag": n %= len(VIDEO)
                if n >= len(VIDEO): return
                units = [u[:len(u) // 3] if STORY == "hurt" and n == 1 and not shown[1:] else u for u in VIDEO[n]] + ([b"\x0c" + b"\xff" * 12000] if STORY == "lag" else [])
            wait = c.write(struct.pack("<Q", 0), b"".join(struct.pack(">I", len(u)) + u for u in units))      # each with its length in front
            if not wait: c.sent.append(b"".join(b"\0\0\0\1" + u for u in units))
            soon_done.append((now + (wait or (17 if c.size[1] == 856 and c.rate == 60 else 33)), picture))
        soon_done.append((now + 200, picture))

    def stop():
        c = Car
        if c.stream and c.player == "waits": w32(c.DATA + 20, 1); c.signal(); soon_done.append((now + 40, c.stopped))
        c.stream = False; c.mem[Car.STREAM] = 0
    def stopped(): assert Car.player == "none" and not u32(Car.DATA + 20), "the player waits for its end for ever"

    def signal():
        """the ring's event: one of those who wait is woken, the most urgent one, and that is not the player"""
        mine = [t for t in threads if t.waits_for == "event DIPOQUEUEEVENT" and t.on]
        if mine: next(events.__setitem__(e, True) for e, f in files.items() if f == "event DIPOQUEUEEVENT")
        elif Car.player == "waits": Car.player = "reads"; soon_done.append((now + 1, Car.play))
        else: Car.event_set = True

    def play():
        """as DipoSourceFilter.dll reads the ring, and the unit's decoder what it gets"""
        c, h = Car, Car.DATA
        assert not [x for x in held if "DIPOQUEUE" in x]
        if not u32(h + 12):
            if u32(h + 20): w32(h + 20, 0); c.player = "none"; return
            c.player = "waits"
            if c.event_set: c.event_set = False; c.signal()
            return
        if not c.plays: return
        got, two = u32(h + 8), []
        for _ in range(2):
            got %= c.RING; n = u32(h + 24 + got); got += 4
            two.append(bytes(uc.mem_read(h + 24 + (got + i) % c.RING, 1)[0] for i in range(min(n, 40)))); got += n + 3 & ~3
            if got > c.RING: got -= c.RING
            w32(h + 12, u32(h + 12) - 4 - (n + 3 & ~3))
        assert len(two[0]) == 8 and len(two[1]) > 8, "half a pair for the player: %s" % two
        w32(h + 8, got); c.played += 1
        if two[1][4] == 0x27 and two[1][4:4 + len(settings(748, 480)[0])] != settings(748, 480)[0]: c.player = "failed"; return
        c.play()

    def write(*records):
        """as DipoClient.dll writes the ring"""
        c, h = Car, Car.DATA
        need = sum(4 + (len(r) + 3 & ~3) for r in records)
        assert not [x for x in held if "DIPOQUEUE" in x]
        if c.RING - u32(h + 12) < need: c.lost += 1; return 500
        for r in records:
            at = u32(h + 4)
            if at == c.RING: at = 0
            w32(h + 24 + at, len(r)); at += 4; w32(h + 4, at)
            pad, part = -len(r) % 4, c.RING - at
            w32(h + 12, u32(h + 12) + 4 + len(r) + pad)
            uc.mem_write(h + 24 + at, r[:part]); uc.mem_write(h + 24, r[part:])
            w32(h + 4, at + len(r) + pad if len(r) <= part else len(r) + pad - part)
        c.signal()
        return 0

    def tell_phone(down, x, y):
        """dipo_ui_touch_event: the iPhone is told which part of the width and height in the settings that is, and nothing beyond them"""
        w, h = picture_size()[:2]
        if 0 <= x <= w and 0 <= y <= h: Car.touches.append((down, x, y)); Car.parts.append((x / w, y / h))

    def touch(finger, *points):
        """a finger as the touch thread sees it: ten milliseconds from point to point, the last one lets go"""
        c, t = Car, Car.THREAD

        def one(x, y, down):
            ax, ay, w, h = struct.unpack_from("<4I", c.mem, t + 0xF0)
            if not (ax <= x <= ax + w and ay <= y <= ay + h): x, y, down = ax, ay, 0
            if c.get(t + 0x100) == finger:
                c.tell_phone(down, x - ax, y - ay)
                if not down: c.put(t + 0x100, 0)
            else: end = c.get(t + 0x10C); c.put(end, finger, int(now) & 0xFFFF, down, x, y); c.put(t + 0x10C, end + 20)
        for i, (x, y) in enumerate(points): soon_done.append((now + 10 * i, lambda x=x, y=y, d=int(i < len(points) - 1): one(x, y, d)))

    def name_finger(n, finger, since):
        c, t = Car, Car.THREAD
        assert n == 1 and c.get(c.INPUT + 0x38), "touches are not wanted"
        c.fingers.append(finger); ax, ay = struct.unpack_from("<2I", c.mem, c.INPUT + 0xC)
        if not c.get(t + 0x100): c.put(t + 0x100, finger)
        for at in range(c.get(t + 0x108), c.get(t + 0x10C), 20):
            f, when, down, x, y = struct.unpack_from("<5I", c.mem, at)
            if f == finger and when >= since:
                c.tell_phone(down, x - ax, y - ay)
                if not down: c.put(t + 0x100, 0)
        c.put(t + 0x10C, c.get(t + 0x108))


uc.hook_add(UC_HOOK_CODE, on_call, begin=STUBS, end=STUBS + 0xEFFF)


class Plane:
    """an IHU 3.0's filters and its video plane, as far as view/graph30.h promises: tests/fake_graph30.c. What it is given and shows is noted where the
    stories look for it on a 3.2: Decoder.given, Decoder.freed, drawn"""
    BOX, NONE, READY, PICTURE, FAILED = 0x71000000, 0, 2, 3, 4
    state, opened, place, places, shown, waiting, begun, settings, checked, tidied, ended = 0, [], None, [], 0, 0, False, b"", 0, 0, 0
    refuses = silent = None                                                  # the size that it does not take, and the one of which nothing comes out
    rate, rates = 0, []                                                      # how many pictures a second each was opened for
    joins, busy_until, covered, gone, wants_key, alone, deaf = True, 0, False, False, False, False, False      # what the stories set

    def open(*a):
        p = Plane; assert p.state == p.NONE and not p.ended, "it is open"
        if p.covered or now < p.busy_until: return -1
        assert (a[0] <= 748 or a[:2] == (940, 1080)) and a[2:] == (0, a[0], 748, 856), "opened for %s" % (a,)
        p.opened.append(a); p.rates.append(p.rate); p.shown, p.waiting, p.begun, p.settings, p.gone, p.state = 0, 0, False, b"", False, p.READY if p.joins and a[:2] != p.refuses else p.FAILED
        return int(p.state == p.READY)
    def give(at, n, *_):
        p, b = Plane, bytes(uc.mem_read(at, n)); kinds = [b[i + 4] & 31 for i in range(n - 4) if b[i:i + 4] == b"\0\0\0\1"]
        assert p.state != p.NONE, "nothing is open"
        if not {1, 5} & set(kinds): p.settings += b; return 0
        Decoder.given.append(p.settings + b); p.settings = b""
        p.begun |= 5 in kinds; p.waiting += p.begun; p.show(); return 0
    def show():                                                              # what came before there was a place for it is kept
        p = Plane
        if p.covered and p.state != p.NONE: p.gone = True                                            # it steps aside, and what is made anew begins with a whole picture
        if p.waiting and p.place and p.state != p.FAILED and not p.deaf and not p.gone and p.opened[-1][:2] != p.silent: p.shown += p.waiting; p.waiting, p.state = 0, p.PICTURE; drawn["at"] = place_of(*p.place); drawn["n"] = p.shown
    def close(*_):
        p = Plane
        if p.state != p.NONE: p.state, p.gone = p.NONE, False; Decoder.freed += 1; p.at_close = p.place
        return 1
    def put(x, y, w, h, *_): Plane.place = (x, y, w, h) if w else None; Plane.places.append(Plane.place); Plane.show(); return 0
    def tidy(*_): Plane.tidied += 1; return 0
    def check(*_): Plane.checked += 1; return 1
    def told_rate(n, *_): Plane.rate = n; return 0
    def end(*_): Plane.ended += 1; assert Plane.state == Plane.NONE, "the decoder is still open"; return 1
    CALLS = [open, give, close, lambda *_: Plane.state, lambda *_: Plane.shown, lambda *_: Plane.alone, lambda *_: 0, lambda *_: 120, lambda *_: Plane.wants_key or Plane.gone and not Plane.covered, put, tidy, lambda *_: Plane.covered, check, end, told_rate]

    def called(_uc, _kind, _at, _size, what, _): w32(Plane.BOX, int(Plane.CALLS[what - 1](*struct.unpack("<6i", uc.mem_read(Plane.BOX + 4, 24)))))


if HW:
    uc.mem_map(Plane.BOX, 0x1000)
    uc.hook_add(UC_HOOK_MEM_WRITE, Plane.called, begin=Plane.BOX + 28, end=Plane.BOX + 28)


def decode(d_):
    while d_.state == 3 and d_.inputs and d_.free_out and now >= d_.ready:
        d_.ready = now + d_.delay
        d, b = d_.inputs.pop(0)
        d_.given.append(d)
        pending.append((u32(d_.cb + 4), (d_.comp, 0, b)))
        if d_.deaf: continue
        out, p = d_.free_out.pop(0), d_.ports[1]
        for i in range(0, p[14] * p[13], p[14] * 100): uc.mem_write(u32(out + 8) + i, b"\x51" * 8)
        uc.mem_write(u32(out + 8) + p[14] * p[15], b"\xC0" * 8)
        w32(out + 0x10, p[14] * p[15] * 3 // 2); w32(out + 0x40, 0x10); d_.made += 1
        pending.append((u32(d_.cb + 8), (d_.comp, 0, out)))


# ---- Qt's side of the signals: the slot is found by name in the program's hand-written meta-object, as Qt does it ----
SCRATCH = alloc(256)


def emit(signal, *values):
    receiver, slot, _how = links[signal]
    meta = call(u32(u32(receiver)), receiver)
    strings, data = u32(meta + 4), u32(meta + 8)
    text = lambda i: bytes(uc.mem_read(strings + 16 * i + i32(strings + 16 * i + 12), i32(strings + 16 * i + 4))).decode()
    ids = {text(u32(data + 4 * (u32(data + 20) + 5 * i))) + "()": i for i in range(u32(data + 16))}
    w32(SCRATCH, 0, *[SCRATCH + 64 + 4 * i for i in range(len(values))])
    if values: w32(SCRATCH + 64, *values)
    call(u32(meta + 12), receiver, 0, ids[slot], SCRATCH)


def advance(ms):
    """lets the unit run for this long"""
    global now, updates
    end = now + ms
    while True:
        decode(Decoder)
        Car.round()
        for x in sorted((x for x in soon_done if x[0] <= now), key=lambda x: x[0]): soon_done.remove(x); x[1]()
        while pending: fn, a = pending.pop(0); threads.append(Thread(fn, a, "callback"))
        while born: fn, a = born.pop(0); threads.append(Thread(fn, (a,), "thread at %x" % fn))
        ran = False
        for t in list(threads):
            if t in threads and (t.wake <= now or (t.on and t.on())):
                then, t.on, t.then = t.then, None, None
                run(t, then() if then else None); ran = True
        for i, t in list(timers.items()):
            if t[1] <= now and now >= GPU.busy: t[1] = now + t[0]; w32(SCRATCH + 128, i); call(u32(u32(t[2]) + 24), t[2], SCRATCH + 128)
        if updates and now >= GPU.busy: updates = 0; emit("afterRendering()"); emit("frameSwapped()"); GPU.busy, GPU.lost = now + GPU.lost, 0      # Qt's one thread is held up by a drawing, the others go on
        if ran and any(t.wake <= now or (t.on and t.on()) for t in threads) or born or pending: continue
        if now >= end: return
        soon = [end] + [t.wake for t in threads if t.wake > now] + [t for t in [GPU.busy] + [t[1] for t in timers.values()] if t > now] + [x[0] for x in soon_done]
        soon += [Decoder.ready] * (Decoder.ready > now)
        now = max(now + .01, min(soon))


def until(what, ms=20000):
    end = now + ms
    while now < end and not what(): advance(50)
    return bool(what())


def place(state):
    global layout
    layout = {2: (0, 0, 0, 0, 0, 0, 2), 3: (8, 320, 748, 576, 8, 499, 3), 4: (10, 56, 748, 856, 10, 56, 4)}[state]
    emit("notifyWillSetWidgetState()"); advance(100); emit("notifyDidSetWidgetState()")


def the_log():
    d = real(HOME + "data\\out")
    return "".join(open(os.path.join(d, f), encoding="latin-1", newline="").read() for f in sorted(os.listdir(d)) if re.match(r"view-\d+\.log", f))


fails = []


def check(what, ok, detail=""):
    print(("ok    " if ok else "FAILED") + " " + what + ("" if ok else "   " + str(detail)))
    if not ok: fails.append(what)


def start(before=lambda: None):
    global gui, layout
    os.makedirs(real("\\HDD7\\Qt"));
    for old in ("SD2#APL#DiPO.exe", "programs.txt", "copy-0001.log"): put(HOME + "data\\out\\" + old, b"old")
    layout = (8, 320, 748, 576, 8, 499, 3)
    put(HOME + "data\\settings", b"1110001")           # of an earlier version, with all it had switched on: it is not read any more
    cmd = alloc(256); wput(cmd, '0x00000004 0x000000B9 "" "" 0:3:1:0:0x0a:2')
    Car.begin(); before()
    gui = Thread(base + entry, (1, 0, cmd), "first thread")
    check(EXE + " starts", run(gui) == "exec")
    advance(3500)


press = lambda what, value: emit("command(int,int)", what, value)
now_is = lambda *names: tuple(props.get(n) for n in names)
place_of = lambda x, y, w, h: (x, 1024 - y - h, w, h)              # OpenGL counts from the bottom
picture_size = lambda: struct.unpack_from("<6I", Car.mem, Car.CLIENT + 0x160)
told = lambda: struct.unpack_from("<4I", Car.mem, Car.TOLD + 0x18)      # what each further iPhone gets


def connected(first_size=True):
    """full view, and an iPhone connected; first_size False: before the app was started"""
    start(before=(lambda: None) if first_size else Car.connect); place(4); advance(900)
    if first_size: check("the size is set", now_is("car", "size") == (1, 2) and picture_size() == Car.OURS, (props, picture_size())); Car.connect(); advance(1200)


def live(where=(10, 56, 748, 856)):
    drawn.pop("at", None); press(2, 1); advance(250)
    check("the page says that it asks", props["live"] == 1, props)
    check("the picture comes, in its place", until(lambda: "at" in drawn, 5000) and drawn["at"] == place_of(*where) and now_is("live", "pictureHeight") == (2, where[3]), (drawn, props))


def end_it(): timers.clear(); threads.append(gui); gui.wake, gui.then = now, lambda: 0; advance(3000)


def plane():
    """the whole way with the unit's own filters"""
    connected()
    check("what a run that died may have left on the display is looked after, once", Plane.checked == 1, Plane.checked)
    check("nothing is said to the unit unasked", not Car.says and not Car.relaxed and not any(a < 0x200000 for a, n in Car.written), (Car.says, Car.written))
    live(); advance(20000)
    check("nothing was chosen: it is the unit's decoder, and the page knows that the picture is under it", props["under"] == 1 and props["chosen"] == 0, props)
    check("the car allowed the phone to take the screen, then is told once that CarPlay is on it; its menu is not asked to switch", Car.relaxed == 1 and Car.says == [3] and not Car.asked_menu, (Car.relaxed, Car.says, Car.asked_menu))
    check("and still knows what the menu itself said", Car.get(Car.STATUS) == Car.OTHER)
    check("the filters are joined once, for the picture as it is", Plane.opened == [(748, 856, 0, 748, 748, 856)], Plane.opened)
    check("the picture has its place before the page says that it is there", [x for x in Plane.places if x] == [(10, 56, 748, 856)], Plane.places)
    check("the unit's player gets none of the large pictures, and goes on waiting", Car.played == 0 and Car.player == "waits" and Car.lost == 0, (Car.played, Car.player, Car.lost))
    n = len(Decoder.given)
    check("every picture reaches the filters, whole and in order, also over the end of the ring", n > 550 and Decoder.given == Car.sent[:n] and len(Car.sent) - n < 4, (n, len(Car.sent)))
    check("30 a second, and the page can say so", 295 < props["rate"] < 310 and props["took"] == 0, (props["rate"], props["took"]))
    check("OpenGL draws nothing of it, and neither OpenMAX nor the processor decodes", not GPU.of and Decoder.comp == 0 and "a picture is lost" not in the_log() and "at a time, priority" not in the_log(), (GPU.of, Decoder.comp))
    area = (10, 56, 748, 856)
    check("touches are taken where the picture is", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == area == struct.unpack_from("<4I", Car.mem, Car.THREAD + 0xF0))
    check("a tap", tap())
    place(3); advance(1500)
    check("away from full view the picture goes, and the car takes the screen back", Plane.place is None and Car.says == [3, Car.OTHER] and Car.get(Car.SCREEN + 0x1C) == 0 and not Car.stream and Car.get(Car.STATUS) == Car.OTHER, (Plane.place, Car.says))
    check("the touches' place is as before, and the filters are let go", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == (10, 424, 748, 480) and Decoder.freed == 1 and now_is("live", "pictureHeight") == (0, 0), props)
    place(4); check("back in full view it goes on by itself", until(lambda: props["live"] == 2, 5000) and Car.says == [3, Car.OTHER, 3] and len(Plane.opened) == 2)
    advance(1000); end_it()
    check("the app ends: the screen and the display are the car's again before the program is gone", Car.says[-1] == Car.OTHER and Plane.ended == 1 and Plane.place is None and Decoder.freed == 2 and "exit 0" in the_log(), (Car.says, Plane.ended, Plane.place, Decoder.freed))
    Car.unplug(); advance(600); check("the unit's player was let go", Car.player == "none")


def covered():
    """the display goes to something else, the camera for one, and the menu says nothing of it"""
    connected(); live(); advance(1000)
    n, freed = len(Car.says), Decoder.freed; Plane.covered = True; advance(25000)
    check("the menu and the phone are left alone, however long it takes", len(Car.says) == n and len(Plane.opened) == 1 and Decoder.freed == freed and props["live"] == 2 and Car.get(Car.STATUS) == Car.OTHER, (Car.says[n:], Plane.opened, props))
    Plane.covered = False
    check("it is over: the filters are let go", until(lambda: Decoder.freed == freed + 1, 3000), Decoder.freed)
    check("and with new ones CarPlay is back by itself", until(lambda: len(Plane.opened) == 2 and props["live"] == 2, 8000), (props, Car.says[n:]))
    check("what may have been left on the display is looked after", Plane.tidied > 100)


def camerastream():
    """the camera is on, and the iPhone goes on sending, whole pictures too"""
    connected(); live(); advance(1000); n, sent = len(Plane.opened), len(Car.sent); Car.put(Car.STATUS, 0)
    for _ in range(12): Car.whole = True; advance(250)
    check("no filters are opened beside the camera", len(Car.sent) > sent + 60 and len(Plane.opened) == n and Plane.state == Plane.NONE and Plane.place is None, (len(Car.sent) - sent, Plane.opened))
    Car.menu(Car.OTHER); check("after it CarPlay is back", until(lambda: len(Plane.opened) == n + 1 and props["live"] == 2, 8000), props)


def cameratwice():
    """the camera comes on once more, at every moment around the one when CarPlay is asked for again"""
    connected(); live(); bad = []
    for ms in range(480, 580, 4):
        Car.menu(0); advance(300); Car.menu(Car.OTHER); advance(ms); Car.menu(0); n = len(Plane.opened); advance(400)
        if Plane.place or len(Plane.opened) > n or not Car.camera_known(): bad.append((ms, "beside the camera", Plane.place, Car.get(Car.STATUS)))
        Car.menu(Car.OTHER)
        if not until(lambda: props["live"] == 2, 6000): bad.append((ms, "CarPlay does not come back", props["live"])); live()
    check("no picture is up beside it, and CarPlay always comes back by itself", not bad, bad)


def camerafirst():
    """the camera's word reaches DiPO.exe right before one of the app's, which wipes it out: at each of the four moments when that can be"""
    connected()
    for moment, when in (("poked", "after the app has made it news that something else is on the screen"), (Car.OTHER, "together with the app's word for that"),
                         ("asked", "after the phone is to be asked"), (3, "together with the app's word that CarPlay is on the screen")):
        press(2, 1); Car.unplug(); advance(1500); Car.connect(); Car.camera_at, n = moment, len(Plane.opened); advance(4000)
        check(when + ": no picture is opened beside the camera", Car.camera_at is None and len(Plane.opened) == n and Plane.place is None, (Car.camera_at, Plane.opened[n:], Plane.place))
        check("that it is on is not lost", Car.camera_known() and props["live"] == 1, (Car.get(Car.STATUS), props))
        Car.menu(Car.OTHER); check("after it CarPlay comes", until(lambda: len(Plane.opened) == n + 1 and props["live"] == 2, 9000), props)


def camerarace():
    """the camera comes on at every moment around the one when a new iPhone is asked for its screen"""
    connected(); bad, noted = [], 0
    for ms in list(range(1200, 1700, 25)) + list(range(1290, 1310, 3)):
        press(2, 1); Car.unplug(); advance(1500); Car.connect(); advance(ms); Car.menu(0); n = len(Plane.opened); advance(1500)
        knows = Car.camera_known(); noted += knows
        if Plane.place or len(Plane.opened) > n or not (knows or props["live"] == -2): bad.append((ms, Car.get(Car.STATUS), Plane.place, props["live"]))
        Car.menu(Car.OTHER)
        if knows and not until(lambda: props["live"] == 2, 6000): bad.append((ms, "CarPlay does not come back", props["live"]))
    check("no picture is opened beside it, and either DiPO.exe still knows of the camera and CarPlay comes by itself after it, or the app has stopped asking", not bad, bad)
    check("nearly always the first", noted >= 24, noted)


def coveredlong():
    """the menu says that the camera is over, and the display is not given back yet"""
    connected(); live(); advance(1000)
    n = len(Car.says); Car.menu(0); Plane.covered = True; advance(3000); Car.menu(Car.OTHER); advance(6000)
    check("nothing is asked and nothing is opened, whatever the menu says", len(Car.says) == n and len(Plane.opened) == 1 and props["live"] == 1, (Car.says[n:], props))
    Plane.covered = False
    check("the display is given back: CarPlay comes by itself", until(lambda: len(Plane.opened) == 2 and props["live"] == 2, 8000) and Car.says[n:] == [3], (props, Car.says[n:]))


def by_itself(opened):
    """the program's own decoder shows the picture (which one it is in these stories: OpenMAX), as the unit's filters cannot"""
    check("the picture comes all the same, decoded by the program", until(lambda: props["live"] == 2 and props["under"] == 0 and GPU.of, 9000) and len(Plane.opened) == opened, (props, Plane.opened))
    check("nothing of the filters stays: neither the picture's place nor they", Plane.place is None and Plane.state == Plane.NONE, (Plane.place, Plane.state))
    n = drawn["n"]; advance(9000); check("and it runs", props["live"] == 2 and drawn["n"] > n + 200 and Car.lost == 0, (props, drawn["n"] - n, Car.lost))
    place(3); advance(1500); place(4); check("the filters are not tried again until the app is opened anew", until(lambda: props["live"] == 2, 6000) and len(Plane.opened) == opened and props["under"] == 0, (props, Plane.opened))
    end_it(); check("the app ends, and the display is as it was", "exit 0" in the_log() and Plane.ended == 1, Plane.ended)


def notjoined(): Plane.joins = False; connected(); press(2, 1); by_itself(1)


def stops(): connected(); live(); advance(3000); drawn.clear(); Plane.state = Plane.FAILED; by_itself(1)


def falls():
    Plane.joins = False; connected(); press(2, 1)
    check("the filters do not join, and there is no OpenMAX either: the processor decodes every picture, to the last bit", until(lambda: len(shown) == len(WANT), 12000) and shown == WANT and now_is("live", "under") == (2, 0), (len(shown), props))


def taken_():
    """the car says for ever that it has a picture up"""
    Plane.busy_until = NEVER; connected(); press(2, 1); t = now; check("it is not waited for much longer than a camera would take", until(lambda: props["under"] == 0 and props["live"] == 1, 40000), (now - t, props)); by_itself(0)


def unseen():
    """the filters join and never show anything, and do not say that they fail"""
    Plane.deaf = True; connected(); press(2, 1); until(lambda: props["under"] == 0 and props["live"] == 1, 90000); by_itself(3)


def coveredever():
    """the display never gets its old mode back"""
    connected(); live(); advance(1000); Plane.covered = True; Car.menu(0); advance(70000)
    check("as long as the menu says that it is the camera, it is waited for", props["live"] == 1 and props["under"] == 1 and len(Plane.opened) == 1, props)
    Car.menu(Car.OTHER); advance(50000); check("and a while longer", props["live"] == 1 and props["under"] == 1, props); by_itself(1) if until(lambda: props["under"] == 0, 15000) else check("then it goes on without the filters", False, props)


def coveredcall():
    connected(); live(); advance(1000); Plane.covered = True; Car.menu(1); advance(70000); Plane.covered = False; Car.menu(Car.OTHER)
    check("a call of more than a minute: after it the filters show the picture again", until(lambda: props["live"] == 2, 9000) and props["under"] == 1 and len(Plane.opened) == 2, (props, Plane.opened))


def reversing(name, first, wait):
    """seen in a car: at the end of the camera the menu says "CarPlay", and the car's own CarPlay page came up and closed the app"""
    connected(); live(); advance(2000)
    for after in (3, Car.OTHER, 2, 3):
        Plane.covered = HW; Car.menu(first); advance(wait); check(name + ": the picture is away", props["live"] == 2 - HW and Plane.place is None and not Car.stream, props)
        n = len(Plane.opened); Plane.covered = False; Car.event(Car.call_ends); advance(300); Car.menu(after)
        check("the menu says %d at its end: CarPlay is back by itself" % after, until(lambda: Car.stream and props["live"] == 2, 6000) and len(Plane.opened) == n + HW, (props, Car.says)); advance(3000)
        check("the car's own page was not asked for", not Car.asked_menu and Car.stream and Car.get(Car.SCREEN + 0x1C) == 3 and Car.get(Car.STATUS) in (2, Car.OTHER) and tap(), (Car.asked_menu, Car.get(Car.STATUS)))


def reverse(): reversing("the reversing camera", 0, 6000)
def reverse_call(): reversing("a call", 1, 3000)
def reverse_short(): reversing("a short look back", 0, 250)


def reverse_twice():
    """the camera again, at every moment around the one when CarPlay is asked for after it; and a call during it"""
    connected(); live(); advance(1000); bad = []
    for ms in list(range(0, 100, 10)) + list(range(470, 580, 8)):
        Car.menu(0); advance(300); Car.menu(3); advance(ms); Car.menu(0); n = len(Plane.opened); advance(900)
        if Plane.place or len(Plane.opened) > n or Car.stream: bad.append((ms, "beside the camera", Plane.place, props["live"]))
        Car.menu(3)
        if not until(lambda: Car.stream and props["live"] == 2, 9000) or Car.asked_menu: bad.append((ms, "not back", props["live"], len(Car.asked_menu))); break
        advance(200)
    check("no picture is up beside it, CarPlay always comes back, and the car's own page never", not bad, bad)
    Car.menu(0); advance(2000); Car.menu(1); advance(2000); Car.menu(3); check("a call during the camera", until(lambda: Car.stream and props["live"] == 2, 6000) and not Car.asked_menu, props)


def reverse_slow():
    """the camera again right at its end, while DiPO.exe is busy and comes to that word late"""
    connected(); live(); advance(1000); bad = []
    for lag in (10, 45, 90, 150, 400):
        for ms in range(0, 60, 8):
            Car.menu(0); advance(300); Car.menu(3); advance(ms); Car.busy = now + lag; Car.menu(0); n = len(Plane.opened); advance(1600)
            if Plane.place or len(Plane.opened) > n or Car.stream or not Car.camera_known(): bad.append((lag, ms, "beside the camera", Plane.place, Car.get(Car.STATUS)))
            Car.menu(3)
            if not until(lambda: props["live"] == 2, 9000) or Car.asked_menu: bad.append((lag, ms, "not back", props["live"], len(Car.asked_menu))); break
            advance(100)
    check("no picture beside the camera, and CarPlay comes back each time", not bad, bad)


def reverse_thrice():
    """twice in a row the camera is back right at its end, while DiPO.exe is busy"""
    connected(); live(); advance(1000); bad = []
    for lag in (10, 45, 90, 150):
        for ms in range(0, 60, 8):
            Car.menu(0); advance(300); n = len(Plane.opened)
            for _ in 1, 2: Car.menu(3); advance(ms); Car.busy = now + lag; Car.menu(0); advance(900)
            if Plane.place or len(Plane.opened) > n or Car.stream or not Car.camera_known(): bad.append((lag, ms, "beside the camera", Plane.place, Car.get(Car.STATUS)))
            Car.menu(3)
            if not until(lambda: props["live"] == 2, 9000) or Car.asked_menu: bad.append((lag, ms, "not back", props["live"], len(Car.asked_menu))); break
            advance(100)
    check("no picture beside the camera, and CarPlay comes back each time", not bad, bad)


def reverse_given():
    """DiPO.exe gives the screen up by itself while the camera is on (requestUnborrow(0))"""
    connected(); live(); advance(1000); Car.menu(0); advance(1000); n = len(Plane.opened)
    Car.put(Car.SCREEN + 0x1C, 0); advance(5000)
    check("the camera is still on: nothing is asked and nothing is opened", len(Plane.opened) == n and Plane.place is None and not Car.stream and props["live"] == 1, (Plane.opened[n:], props))
    Car.menu(Car.OTHER); check("after it CarPlay is back", until(lambda: props["live"] == 2, 6000), props)


def reverse_lost():
    """the menu's word is wiped out by the app's note, and what an app that was stopped during the camera leaves behind"""
    connected(); live(); advance(1000); Car.menu(0); advance(1000)
    w32(Car.QUEUE + 20, 0, Car.OTHER); Car.screen30(Car.OTHER); check("the screen is the car's, and nothing says so: CarPlay is back all the same", until(lambda: props["live"] == 2, 6000) and not Car.asked_menu, props); advance(1000); press(2, 1); advance(500)
    Car.put(Car.STATUS, 3); Car.put(Car.SCREEN + 8, 1, 500, 1000, 1000, 0); Car.put(Car.SCREEN + 0x1C, 1); Car.put(Car.INPUT + 0x38, 0); n = len(Plane.opened); press(2, 1); advance(6000)
    check("left behind by a run before: the camera may still be on, and nothing is asked", props["live"] == 1 and len(Plane.opened) == n and Car.get(Car.SCREEN + 0x1C) == 1, (props, Car.get(Car.SCREEN + 0x1C)))
    Car.menu(3); check("at its end CarPlay comes", until(lambda: props["live"] == 2, 6000) and not Car.asked_menu, props)


def reverse_end():
    """what the menu said is noted again when the app goes meanwhile, or the iPhone does"""
    connected(); live(); advance(1000)
    Car.menu(0); advance(2000); press(2, 0); advance(1000); check("stopped during the camera", Car.get(Car.STATUS) == 0 and props["live"] == 0, (Car.get(Car.STATUS), props))
    Car.menu(Car.OTHER); advance(500); press(2, 1); check("after it CarPlay comes", until(lambda: props["live"] == 2, 6000), props); advance(1000)
    Car.menu(1); advance(2000); Car.unplug(); advance(1000); check("the iPhone is unplugged during a call", Car.get(Car.STATUS) == 1, Car.get(Car.STATUS)); Car.menu(Car.OTHER); advance(500)
    Car.connect(); check("the next one comes by itself", until(lambda: props["live"] == 2, 9000), props); advance(1000)
    Car.menu(0); advance(2000); end_it(); check("the app is closed during the camera", Car.get(Car.STATUS) == 0 and "exit 0" in the_log(), Car.get(Car.STATUS))


def wish():
    """the app is closed while the full size is still wished for, and only then can it be written"""
    start(before=lambda: (Car.connect(), struct.pack_into("<4I", Car.mem, Car.TOLD + 0x18, 960, 540, 1, 2))); place(4); advance(900); press(1, 1); advance(900)
    struct.pack_into("<4I", Car.mem, Car.TOLD + 0x18, *Car.UNIT[:4]); end_it()
    check("neither what iPhones are told nor the settings keep our size", told() == Car.UNIT[:4] and picture_size() == Car.UNIT, (told(), picture_size()))


def away():
    """the app is closed while no iPhone is there: the next one must not be told our size, which the unit's own player cannot show"""
    start(before=Car.connect); place(4); advance(900); press(1, 1); advance(500)
    check("the next iPhone is to get the full size", told() == Car.OURS[:4], told())
    Car.unplug(); Car.put(Car.CLIENT_AT, 0); advance(1500); end_it()      # not even a client
    check("closed without an iPhone: the car's own size is noted again", told() == Car.UNIT[:4], told())


def strange():
    start(before=lambda: (Car.connect(), struct.pack_into("<4I", Car.mem, Car.TOLD + 0x18, 960, 540, 1, 2))); place(4); advance(900); press(1, 1); advance(900)
    check("what iPhones are told has not been written yet: it is left alone, and nothing is out of reach", told() == (960, 540, 1, 2) and picture_size() == Car.UNIT and now_is("car", "size") == (2, 0), (told(), props))
    struct.pack_into("<4I", Car.mem, Car.TOLD + 0x18, *Car.UNIT[:4]); advance(900); check("once it is, the full size is set", told() == Car.OURS[:4], told())


def fine():
    """the iPhone was connected while a larger picture was chosen, and has that size until it is unplugged"""
    sharp = (1122, 1284, 134, 153, 8, 30); start(before=lambda: (Car.put(Car.CLIENT + 0x160, *sharp), Car.connect())); place(4); advance(900); press(2, 1)
    check("it is too large for the filters: the program decodes it", until(lambda: props["live"] == 2 and props["under"] == 0, 6000) and not Plane.opened and Car.size == sharp[:2], (props, Plane.opened, Car.size))
    check("the next one is told the size that they can show", until(lambda: told() == Car.OURS[:4], 2000), told()); advance(2000)
    check("this one's touches arrive where the finger is", lands(), (Car.touches, Car.parts, picture_size()))
    Car.unplug(); advance(1500); Car.connect(); check("and then they do", until(lambda: props["live"] == 2 and props["under"] == 1, 8000) and len(Plane.opened) == 1, (props, Plane.opened))


def ask_for(as_, size, rate):
    """an iPhone that comes after this was chosen, and CarPlay with it"""
    start(); place(4); advance(900); press(20, as_); advance(500); Car.connect()
    check("the iPhone is asked for it", until(lambda: now_is("car", "size") == (2, 2), 4000) and Car.size == size and Car.rate == rate and picture_size() == size + (134, 153, 8, rate), (Car.size, Car.rate, picture_size()))
    press(2, 1)


def usual_again(size, rate, tries):
    """the unit's decoder has not taken what was asked for: only that is given up"""
    check("the program decodes it itself, in the same place", until(lambda: props["live"] == 2 and props["under"] == 0 and drawn.get("at") == place_of(10, 56, 748, 856), 60000) and len(Plane.opened) == tries, (props, drawn, Plane.opened))
    check("the next iPhone gets the usual picture, and the touches stay right for this one", until(lambda: told() == Car.OURS[:4] and Car.get(Car.TOLD + 0x10) == 30 and picture_size() == Car.OURS[:5] + (rate,), 2000) and lands(), (told(), picture_size(), Car.touches, Car.parts))
    place(3); advance(1500); place(4); check("this iPhone's is not tried again", until(lambda: props["live"] == 2, 9000) and props["under"] == 0 and len(Plane.opened) == tries, (props, Plane.opened))
    Car.unplug(); advance(1500); Car.connect(); check("the next one's comes from the unit's decoder", until(lambda: props["live"] == 2 and props["under"] == 1, 9000) and Car.size == (748, 856) and Car.rate == 30 and picture_size() == Car.OURS and len(Plane.opened) == tries + 1, (props, Car.size, picture_size(), Plane.opened))


def finefails(): Plane.refuses = (940, 1080); ask_for(2, (940, 1080), 30); usual_again((940, 1080), 30, 1)


def finesilent(): Plane.silent = (940, 1080); ask_for(2, (940, 1080), 30); until(lambda: props["live"] == 2 and props["under"] == 0, 60000); usual_again((940, 1080), 30, len(Plane.opened))


def smoothfails(): Plane.refuses = (748, 856); ask_for(1, (748, 856), 60); until(lambda: props["under"] == 0 and props["live"], 9000); Plane.refuses = None; usual_again((748, 856), 60, 1)


def smoothagain():
    """60 a second fails, after the app was closed and opened again with the iPhone connected: the car's own size is in the settings then"""
    def was(): put(HOME + "data\\choice", b"1"); Car.put(Car.CLIENT + 0x160, *Car.OURS[:5], 60); Car.connect(); Car.put(Car.CLIENT + 0x160, *Car.UNIT)
    Plane.refuses = (748, 856); start(before=was); place(4); advance(900); check("the choice was kept", props["chosen"] == 1, props); press(2, 1)
    until(lambda: props["under"] == 0 and props["live"], 9000); Plane.refuses = None; check("the filters were told 60", Plane.rates == [60], Plane.rates); usual_again((748, 856), 60, 1)


def bothfail():
    """neither the finer picture nor the usual one: as ever, the program does it until it is opened again"""
    Plane.joins = False; ask_for(2, (940, 1080), 30); until(lambda: props["live"] == 2, 9000); Car.unplug(); advance(1500); Car.connect()
    check("the usual one was tried too, once", until(lambda: props["live"] == 2 and props["under"] == 0, 9000) and [a[:2] for a in Plane.opened] == [(940, 1080), (748, 856)], (props, Plane.opened)); advance(2000)
    Car.unplug(); advance(1500); Car.connect(); check("and not again", until(lambda: props["live"] == 2, 9000) and len(Plane.opened) == 2 and Car.size == (748, 856), (props, Plane.opened, Car.size))


def smooth():
    """a minute of 60 a second"""
    ask_for(1, (748, 856), 60); check("it comes", until(lambda: props["live"] == 2, 6000), props); check("touches arrive where the finger is", lands(), (Car.touches, Car.parts)); advance(60000); n = len(Decoder.given)
    check("every picture goes to the unit's decoder, in order, and none is lost", n > 3400 and Decoder.given == Car.sent[:n] and len(Car.sent) - n < 6 and Car.lost == 0 and Plane.rates == [60], (n, len(Car.sent), Car.lost, Plane.rates))
    Car.menu(0); advance(3000); check("the camera has the screen", Plane.place is None and not Car.stream, Plane.place); Car.menu(3); check("and CarPlay is back after it, at 60 as well", until(lambda: props["live"] == 2, 6000) and Plane.rates == [60, 60] and not Car.asked_menu, (props, Plane.rates))


def at_end():
    until(lambda: props["live"] == 2, 6000); advance(1000); end_it(); check("closed: the next iPhone gets the car's own size and rate, and the settings are the car's", "exit 0" in the_log() and told() == Car.UNIT[:4] and Car.get(Car.TOLD + 0x10) == Car.UNIT[5] and picture_size() == Car.UNIT, (told(), Car.get(Car.TOLD + 0x10), picture_size()))


def fineend(): ask_for(2, (940, 1080), 30); at_end()


def smoothend(): ask_for(1, (748, 856), 60); at_end()


def nokey():
    connected(); live(); advance(2000); n = len(Car.says); Plane.wants_key = True; Plane.deaf = True
    check("the renderer waits for a whole picture: the phone is asked again, as it sends one only at the start", until(lambda: len(Car.says) > n, 3000) and Car.says[n:n + 2] == [Car.OTHER, 3][:len(Car.says) - n], Car.says)
    Plane.wants_key = Plane.deaf = False; check("and it is back", until(lambda: props["live"] == 2 and len(Plane.opened) == 2, 6000), props)


def opening():
    connected(); Plane.busy_until = now + 5000; press(2, 1); advance(4000)
    check("a picture of the car's own is up: what comes meanwhile waits", not Plane.opened and props["live"] == 1 and len(Car.says) == 1 and Car.lost == 0, (Plane.opened, props, Car.says, Car.lost))
    check("then nothing is missing", until(lambda: props["live"] == 2, 6000) and Decoder.given == Car.sent[:len(Decoder.given)] and Car.says == [3], (props, len(Decoder.given), Car.says))


def playerless():
    """the unit's own player has been ended for our picture, and pictures of its own size come"""
    Plane.alone = True; Car.plays = False; connected(first_size=False); live((10, 56 + 188, 748, 480)); before = Car.lost; advance(9000)
    check("the ring is emptied before it is full: the phone's stream never waits", Car.lost == before == 0 and Decoder.given == Car.sent[:len(Decoder.given)] and len(Decoder.given) > 280, (before, Car.lost, len(Decoder.given)))


def show():
    connected()
    check("shown on the page: size and iPhone", now_is("car", "size", "live") == (2, 2, 0), props)
    check("only this run's log is there", sorted(os.listdir(real(HOME + "data\\out"))) == ["view-0001.log"])
    check("nothing is said to the unit unasked", not Car.says and not any(a < 0x200000 for a, n in Car.written), (Car.says, Car.written))
    live(); advance(20000)
    check("the unit is told once that CarPlay is on the screen, and its menu is not asked to switch", Car.says == [3] and not Car.asked_menu, (Car.says, Car.asked_menu))
    check("and still knows what the menu itself said", Car.get(Car.STATUS) == Car.OTHER)
    check("the unit's player gets none of the large pictures, and goes on waiting", Car.played == 0 and Car.player == "waits" and Car.lost == 0, (Car.played, Car.player, Car.lost))
    n = len(Decoder.given)
    check("every picture reaches the decoder, whole and in order, also over the end of the ring", n > 550 and Decoder.given == Car.sent[:n] and len(Car.sent) - n < 4, (n, len(Car.sent)))
    check("30 a second on the screen, in whole blocks for the decoder", drawn["n"] > 550 and Decoder.ports[1][12:14] == [752, 864] and GPU.size[11][:2] == (748, 856) and GPU.size[12][:2] == (374, 428), (drawn["n"], Decoder.ports[1]))
    area = (10, 56, 748, 856)
    check("touches are taken where the picture is", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == area == struct.unpack_from("<4I", Car.mem, Car.THREAD + 0xF0))
    Car.touch(5, (110, 156), (110, 156)); advance(3); press(3, 1); advance(300)
    check("a short tap", Car.touches == [(1, 100, 100), (0, 100, 100)] and Car.fingers == [5], (Car.touches, Car.fingers))
    Car.touches.clear(); way = [(200 + 5 * i, 700 - 10 * i) for i in range(40)]
    Car.touch(5, *way); advance(25); press(3, 1); advance(600)
    check("a swipe of the same finger, from its very start, and nothing of the tap", Car.touches == [(int(i < 39), x - 10, y - 56) for i, (x, y) in enumerate(way)], Car.touches)
    Car.touches.clear(); press(3, 1); advance(1000); check("a press that the unit does not have does nothing", not Car.touches and len(Car.fingers) == 2)
    place(3); advance(1500)
    check("away from full view the car takes the screen back, and the phone stops", Car.says == [3, Car.OTHER] and Car.get(Car.SCREEN + 0x1C) == 0 and not Car.stream and Car.get(Car.STATUS) == Car.OTHER, Car.says)
    check("the touches' place is as before", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == (10, 424, 748, 480) and Decoder.freed == 1 and props["live"] == 0)
    place(4); check("back in full view it goes on by itself", until(lambda: props["live"] == 2, 5000) and Car.says == [3, Car.OTHER, 3])
    os.makedirs(real("\\UH1")); place(3); advance(7000); check("nothing is written to a stick", not os.listdir(real("\\UH1")))
    check("DiPO.exe is called with both signals, and let go at once", not Car.waits and max(int(x) for x in re.findall(r"(?:done|taken in) after (\d+) ms", the_log())) < 20, re.findall(r".* after \d+ ms", the_log()))
    Car.unplug(); advance(600)
    check("the player was let go", Car.player == "none")


def soft():
    connected(); live(); advance(3000)
    check("the unit has no decoder for us: every picture is decoded by the program itself, to the last bit", shown == WANT, (len(shown), [a == b for a, b in zip(shown, WANT)]))
    check("the unit's own is left alone", not Decoder.comp and "ERROR" not in the_log())
    place(3); advance(1500); shown.clear(); place(4)
    check("it stops and begins again", until(lambda: len(shown) == len(WANT), 5000) and shown == WANT and props["live"] == 2, (len(shown), props))
    check("the car allowed the phone to take the screen once, and that was enough", Car.relaxed == 1, Car.relaxed)
    Car.unplug(); advance(1500); shown.clear(); Car.connect()
    check("the next iPhone is allowed too", until(lambda: len(shown) == len(WANT), 6000) and Car.relaxed == 2, (len(shown), Car.relaxed))
    check("two pictures at a time, and what else runs still gets its turn", set(re.findall(r"(\d) pictures at a time, priority (\d+)", the_log())) == {("2", "251")}, re.findall(r".* pictures at a time.*", the_log()))


def hurt():
    connected(); live()
    check("after a broken picture the phone is asked for a new beginning, soon", until(lambda: len(shown) > 20, 3000), (len(shown), props))
    check("and nothing is shown that is built on the broken one", shown == WANT[:1] + WANT[:len(shown) - 1], shown)


def lag():
    GPU.cost = 65; connected(); live(); advance(20000)
    asked = len(Car.asked_phone)
    check("the processor is too slow: it begins anew each time, and is not given up", props["live"] in (1, 2) and 1 < asked < 6 and len(shown) > 240, (asked, len(shown), props))
    check("the log says how much of each processor is left", re.search("idle 19% (39|40)% (59|60)% 80%", the_log()), re.findall("processors used.*", the_log()))
    n = [tuple(map(int, x)) for x in re.findall(r"(\d+) were never drawn, as the next came (\d+) ms later", the_log())]
    check("and how many pictures a newer one replaced before they were drawn", n and 20 < n[0][0] < 120 and 0 < n[0][1] <= 65, (n, len(shown)))
    check("what is left of the old stream is not taken for the new one", "the stream has ended" not in the_log())


def late():
    connected(); Car.slow = 4000; press(2, 1)
    check("DiPO.exe is late when the phone is to be allowed: it is not asked, as it would refuse", until(lambda: props["live"] == -2, 8000) and not Car.asked_phone and not Car.asked_menu, (props, Car.asked_phone))
    advance(5000); check("the car has the screen, and the menu's word is as it was", Car.get(Car.SCREEN + 0x1C) == 0 and Car.get(Car.STATUS) == Car.OTHER)
    live()
    place(3); advance(1500); Car.never = True; Car.put(Car.SCREEN + 8, 3, 500, 0, 0, 500)      # as a refusal leaves it
    place(4); check("after a refusal the phone is allowed again", until(lambda: props["live"] == 2, 5000), props)


def slow():
    connected(); live(); advance(1500); Car.slow = 4000; place(3); advance(12000)
    check("DiPO.exe is late when the screen is given back: it is given back all the same", Car.get(Car.SCREEN + 0x1C) == 0 and not Car.stream, (Car.get(Car.SCREEN + 0x1C), Car.get(Car.STATUS), Car.stream))


def menu_interrupts(when):
    """the menu says "camera" right after our "something else" """
    said = Car.said
    def both(v):
        said(v)
        if v == Car.OTHER and Car.said is both: Car.said = said; said(0)
    Car.said = both; when()


def race():
    connected(); live(); advance(1500); menu_interrupts(lambda: place(3)); advance(5000)
    check("the camera comes just as the screen is given back: the menu's word stays", Car.get(Car.STATUS) == 0 and Car.get(Car.SCREEN + 0x1C) in (1, 2), (Car.get(Car.STATUS), Car.says))


def race2():
    connected(); menu_interrupts(lambda: press(2, 1)); advance(5000)
    check("the camera comes just as the phone is to be allowed: its word stays, and CarPlay does not come over it", Car.camera_known() and Car.get(Car.SCREEN + 0x1C) == 1 and not Car.asked_phone and props["live"] == 1, (Car.get(Car.STATUS), props))
    Car.menu(Car.OTHER); check("after it the picture comes", until(lambda: props["live"] == 2, 6000), props)


def keeps():
    GPU.cost = 15                                      # 30 ms for a picture, as the car measured
    connected(); live(); advance(1000)
    n, at = len(Decoder.given), drawn["n"]; advance(10000)
    n, at = len(Decoder.given) - n, drawn["n"] - at
    check("a picture takes a little less to draw than the phone takes to send one: as good as all are drawn", n > 290 and at > n * .95, (n, at))
    lines = [x for x in the_log().splitlines() if "[screen]" in x]
    check("the log says how long that takes", any(re.search(r"200 pictures: 0 us to ask, 30000 us to hand over, 30000 us in all until shown, 30 ms at most; 200 took", x) for x in lines), lines)
    check("what the unit's OpenGL can do is in the log, to its end", any("can: GL_FIRST" in x for x in lines) and any(x.endswith("GL_LAST") for x in lines), lines)
    check("brightness and colour are always of the same picture", not GPU.wrong and set(GPU.of) == {11, 12}, (GPU.wrong[:5], set(GPU.of)))


def small():
    connected(first_size=False)
    check("an iPhone that was there before keeps its size, touches with it, and that is said", now_is("car", "size") == (2, 1) and picture_size() == Car.UNIT and told() == Car.OURS[:4], (props, told()))
    live((10, 56 + 188, 748, 480))
    advance(300)                                       # until there is a picture, fingers() looks five times a second
    Car.touch(9, (10, 244), (757, 723)); advance(3); press(3, 1); advance(200)
    check("touches count from the small picture's corner", Car.touches == [(1, 0, 0), (0, 747, 479)], Car.touches)
    check("the unit's player gets every picture of its own size", len(Car.sent) - Car.played < 2 and Car.player in ("waits", "reads"), (Car.played, len(Car.sent)))
    Car.unplug(); advance(1500)
    check("the iPhone is pulled out: now the size is set", now_is("car", "size", "live") == (1, 2, 0) and picture_size() == Car.OURS and Decoder.freed == 1 and Car.says == [3], (props, Car.says))
    Car.connect(); check("and comes back with the full size, shown at once", until(lambda: props["pictureHeight"] == 856, 6000) and drawn["at"] == place_of(10, 56, 748, 856), props)


def chosen():
    kept = lambda: open(real(HOME + "data\\choice")).read()
    FINE = (940, 1080) if HW else (1122, 1284)         # a 3.0's own decoder takes 1080 rows at most
    connected(); check("at first it is as usual, whatever an earlier version had chosen", props["chosen"] == 0 and props["choice"] == bool(MODEL) and told() == Car.OURS[:4], (props, told()))
    if MODEL and not HW:                               # the processor of a 3.0 does it
        for as_ in 1, 2: press(20, as_); advance(1500); check("choice %d is kept, but the processor would not keep up: the iPhone is not told" % as_, kept() == str(as_) and told() == Car.OURS[:4] and Car.get(Car.TOLD + 0x10) == 30 and picture_size() == Car.OURS, (kept(), told(), picture_size()))
        return
    press(20, 2); advance(500); check("a finer picture: kept, and for the next connection of the iPhone", until(lambda: told() == FINE + (134, 153), 2000) and kept() == "2" and picture_size() == Car.OURS and props["chosen"] == 2, (told(), kept(), props))
    Car.put(Car.CLIENT + 0x160, *Car.UNIT); live(); advance(1000)      # as when the app was closed and opened again
    check("an iPhone that is connected keeps the size it has, whatever is chosen", picture_size() == Car.OURS and told() == FINE + (134, 153), (picture_size(), told()))
    press(2, 0); advance(500); Car.unplug(); advance(1500); Car.connect()
    check("the iPhone gets it", until(lambda: now_is("car", "size") == (2, 2), 4000) and Car.size == FINE and picture_size() == FINE + (134, 153, 8, 30), (Car.size, picture_size(), props))
    live(); advance(1500)
    if HW: check("the unit's filters are given it, and show it over the same place", Plane.opened[-1] == (940, 1080, 0, 940, 748, 856) and Plane.place == (10, 56, 748, 856) and Plane.rates == [30, 30] and props["under"] == 1, (Plane.opened, Plane.place, Plane.rates, props))
    else: check("its picture is drawn smaller, over the same place", drawn["at"] == place_of(10, 56, 748, 856) and Decoder.ports[1][12:14] == [1136, 1296] and GPU.size[11][1] == 1284 and 1122 <= GPU.size[11][0] <= 1152, (drawn, Decoder.ports, GPU.size))
    check("and touches are taken there", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == (10, 56, 748, 856))
    check("and arrive where the finger is", lands(), (Car.touches, Car.parts, picture_size()))
    press(20, 1); check("60 a second takes its place: never both", until(lambda: told() == Car.OURS[:4] and Car.get(Car.TOLD + 0x10) == 60, 2000) and kept() == "1" and props["chosen"] in (1, 2) and picture_size() == Car.OURS, (told(), kept(), picture_size()))
    press(20, 7); advance(300); check("what cannot be chosen changes nothing", props["chosen"] == 1 and kept() == "1", (props, kept()))
    press(2, 0); Car.unplug(); advance(1500); check("without an iPhone the settings follow", picture_size() == Car.OURS[:5] + (60,), picture_size())
    Car.connect(); advance(900); live(); advance(1500); check("the next one is asked for 60 a second", Car.size == (748, 856) and picture_size() == Car.OURS[:5] + (60,), (Car.size, picture_size()))
    if HW: check("and the unit's filters are told so", Plane.opened[-1][:2] == (748, 856) and Plane.rates == [30, 30, 60], (Plane.opened, Plane.rates))
    press(20, 0); check("and back", until(lambda: told() == Car.OURS[:4] and Car.get(Car.TOLD + 0x10) == 30, 2000) and kept() == "0", (told(), kept()))


def menu():
    connected()
    w32(Car.QUEUE + 8, 4, 0, 0); soon_done.append((now + 40, lambda: w32(Car.QUEUE + 8, 8, 0, 2))); soon_done.append((now + 90, lambda: w32(Car.QUEUE + 8, 0, 0, 0)))
    live(); advance(1000)
    for name, first, wait in (("the reversing camera", 0, 5000), ("a call", 1, 3000), ("a message over the picture", 5, 2000))[:2 if MODEL else 3]:      # a 3.0 has no number for a message
        n, freed = len(Car.says), Decoder.freed; Car.menu(first)
        if HW: check(name + ": our picture is away at once, and the filters with it", until(lambda: Decoder.freed == freed + 1, 400) and Plane.place is None, Decoder.freed)
        advance(wait)
        check(name + ": left alone", len(Car.says) == n and Car.get(Car.STATUS) == (3 if MODEL else first), (Car.says, Car.get(Car.STATUS)))      # on a 3.0 "CarPlay" is noted meanwhile
        Car.menu(Car.OTHER); given = len(Decoder.given); advance(4000)
        check("and after it the picture comes back", Car.says[n:] == [3] and len(Decoder.given) > given + 60 and Decoder.given[-1] in Car.sent[-3:], (Car.says[n:], len(Decoder.given) - given))
    Car.car_takes(0); advance(1500)
    check("the phone gives the screen back: the page is there again", props["live"] == 0 and Car.says[-1] == 3 and Decoder.freed == (3 if HW else 1), (props, Car.says))
    advance(5000); check("and it stays", props["live"] == 0 and not Car.stream)
    live(); Car.menu(3); place(2); advance(1500)
    check("the unit's own CarPlay view comes: nothing is said against it", Car.says[-1] == 3 and Car.get(Car.STATUS) == 3 and Car.stream, Car.says)
    check("the menu was never asked to switch", not Car.asked_menu)


def jam():
    Car.plays = False
    connected(first_size=False); live((10, 56 + 188, 748, 480)); advance(30000)
    check("a player that does not read does not hold up the picture", len(Decoder.given) > 850 and Decoder.given == Car.sent[:len(Decoder.given)] and Car.lost < 3, (len(Decoder.given), len(Car.sent), Car.lost))
    check("said once", the_log().count("the ring is emptied") == 1)


def silent():
    Car.answers = False
    connected(); press(2, 1)
    check("DiPO.exe does not answer", until(lambda: props["live"] == -2, 8000), props)
    check("the screen's owner is as before, and the queue is free", Car.get(Car.SCREEN + 0x1C) == 0 and u32(Car.QUEUE + 16) == 0)
    advance(5000); check("it is not tried again by itself", the_log().count("the car has the screen" if MODEL else "asking the phone") == 1 and not Car.asked_phone)      # a 3.0 is not even asked, as it did not take the first call


def nothing():
    Car.phone_sends = False
    connected(); press(2, 1)
    check("the phone sends nothing: three tries, then it is said", until(lambda: props["live"] == -3, 60000) and Car.says == [3, Car.OTHER] * 3, (props, Car.says))
    check("no decoder was asked for", Decoder.comp == 0)


def gone():
    connected(); live(); Car.lives = False; running.remove("DiPO.exe"); advance(3000)
    check("DiPO.exe ends", now_is("car", "live") == (0, 0) and Decoder.freed == 1, props)
    Car.lives = True; running.insert(2, "DiPO.exe"); Car.stop(); Car.begin(); Car.connect()
    check("and is found again", until(lambda: props["car"] == 2 and props["size"] == 0, 5000), props)


def stale():
    connected(); Car.mem[Car.ASK_NOT] = 0; Car.menu(3); advance(2000)
    check("the unit's own CarPlay view has the picture", Car.stream and Car.asked_menu)
    n = len(Car.says); press(2, 1)
    check("the menu never said that it is gone: the picture is asked for anew, as it has no beginning", until(lambda: props["live"] == 2, 40000) and Car.says[n:] == [3, Car.OTHER, 3], (props, Car.says))


def back():
    start(); Car.put(Car.CLIENT + 0x160, *Car.OURS); Car.connect(); advance(700); place(4); advance(500)
    check("the app ended meanwhile, and the iPhone has the full size", now_is("car", "size") == (2, 2), props)
    live()
    check("the menu does not switch to the unit's own CarPlay", len(Car.asked_phone) == 1 and not Car.asked_menu)


def busy():
    connected(); Car.slow = 9000; press(2, 1)
    check("DiPO.exe has something else to do for nine seconds", until(lambda: props["live"] == -2, 8000), props)
    advance(9000); Car.menu(2); advance(3000)
    check("late as it is, it does not ask the phone any more, and the unit's own CarPlay does not come up", not Car.asked_phone and not Car.asked_menu and Car.get(Car.SCREEN + 0x1C) == 0, (Car.asked_phone, Car.says))
    Car.busy = now + 9000; press(2, 1)
    check("nor when it does not even take the call", until(lambda: props["live"] == -2, 8000), props)
    advance(9000); Car.menu(Car.OTHER); advance(3000); check("again nothing comes up", not Car.asked_phone and not Car.asked_menu)
    live()


def leave():
    connected(); live()
    timers.clear(); threads.append(gui); gui.wake, gui.then = now, lambda: 0; advance(3000)
    check("the page is ended: the next iPhone gets the car's own size", picture_size() == Car.UNIT and told() == Car.UNIT[:4], (picture_size(), told()))
    check("and the program does end", "exit 0" in the_log() and gui not in threads)
    check("no mark is left", not os.path.exists(real(HOME + "data\\full-try")))


def replug():
    start(before=lambda: (Car.connect(), Car.unplug())); place(4); advance(900)
    check("an iPhone was there and went before the app was started: the size is set all the same", told() == Car.OURS[:4] and picture_size() == Car.OURS, (told(), picture_size()))
    press(2, 1)
    for i in range(3):
        if i: Car.unplug(); advance(1500)
        Car.connect(); check("it gets the full size, and is shown", Car.size == (748, 856) and until(lambda: props["live"] == 2 and props["pictureHeight"] == 856, 6000), (Car.size, props))
    timers.clear(); threads.append(gui); gui.wake, gui.then = now, lambda: 0; advance(8000)
    check("the page is ended: the next iPhone gets the car's own size", picture_size() == Car.UNIT and told() == Car.UNIT[:4], (picture_size(), told()))
    check("and the screen is given back before the program ends", Car.says[-1] == Car.OTHER and "exit 0" in the_log() and u32(Car.QUEUE + 16) == 0, Car.says)


def handed():
    connected(); live(); Car.put(Car.SCREEN + 0x1C, 2 if MODEL else 3); place(2); advance(1500)      # a 3.0 also has 2 for the phone
    check("the screen is given back however the phone has it", Car.says == [3, Car.OTHER] and Car.get(Car.SCREEN + 0x1C) == 0, Car.says)


def nolist():
    start(before=lambda: MODEL and Car.put(0xB810C, 0x7FFF0000)); place(4); advance(900); Car.connect(); advance(1200); live()
    check("a list out of reach is said, and the first iPhone still gets the full size", Car.size == (748, 856) and ("cannot be read (7fff0000" in the_log()) == bool(MODEL))


def own():
    connected(); Car.mem[Car.ASK_NOT] = 0; Car.menu(3); advance(3000)
    check("the unit's own CarPlay view asks for the large picture: its player gets none of it", Car.stream and len(Car.sent) > 50 and Car.played == 0 and Car.player == "waits", (len(Car.sent), Car.played, Car.player))


def faster():
    connected(); signal = Car.signal

    def first():
        Car.signal = signal
        if Car.player == "waits": Car.player = "reads"; soon_done.append((now + .5, Car.play))
        else: signal()
    Car.signal = first; live(); advance(5000)
    check("the unit's player is faster once and fails: the picture stays all the same", Car.player == "failed" and drawn["n"] > 100 and Car.lost == 0, (Car.player, drawn, Car.lost))


def tap(x=300, y=400, told=True):
    Car.touches.clear(); Car.touch(1, (x, y), (x, y)); advance(3)
    if told: press(3, 1)
    advance(700); return Car.touches == [(1, x - 10, y - 56), (0, x - 10, y - 56)]


def lands(x=700, y=860):
    """a tap near the lower right corner: is the iPhone told the same place of its picture, whatever that picture's size is"""
    Car.parts.clear(); return tap(x, y) and Car.parts == [((x - 10) / 748, (y - 56) / 856)] * 2


def clock():
    global now
    connected(); live(); got = []
    for wait in (1, 30000, 34000, 40000, 66000, 100, 20000, 131000): now += wait; advance(300); got.append(tap())      # skipped, not run through
    check("taps arrive at any time, though the unit's touch times begin anew every 65.5 seconds", all(got), got)
    place(3); advance(1500); place(4); until(lambda: props["live"] == 2, 5000); check("and after the home screen", tap())
    Car.unplug(); advance(1500); Car.connect(); advance(1500); press(2, 1); until(lambda: props["live"] == 2, 5000); check("and after the iPhone was unplugged", tap())


def swipes():
    connected(); live(); advance(500); named = lambda: len(Car.fingers)
    way = [(600 - 10 * i, 500) for i in range(40)]; Car.touch(1, *way); advance(1000)
    check("a swipe that the page is not told of arrives whole, and once", Car.touches == [(int(i < 39), x - 10, y - 56) for i, (x, y) in enumerate(way)] and named() == 1, Car.touches)
    check("a tap that the page is not told of does not: it may be the unit's own", not tap(told=False) and named() == 1, Car.touches)
    Car.touch(1, *[(700, 20 + 10 * i) for i in range(40)]); advance(1000)
    check("nor a swipe that comes in from outside the picture", named() == 1, Car.touches)
    advance(5000); press(3, 1); advance(1000)
    check("and those are not passed on later", named() == 1, Car.touches)
    check("then a tap as ever", tap())


def broken():
    connected(); live(); advance(2000); Car.stop(); n = len(Car.sent); advance(300)
    check("the stream ends by itself: the page says that it asks again", props["live"] == 1 and props["pictureHeight"] == 0, props)
    check("and the picture is back soon, with touches", until(lambda: props["live"] == 2, 4000) and len(Car.sent) > n and tap(), props)
    Car.phone_sends = False; Car.stop(); advance(3000); Car.unplug(); advance(2000); Car.phone_sends = True; Car.connect()
    check("the iPhone's connection ends too: once it is back, so is the picture, without a tap", until(lambda: props["live"] == 2, 8000), props)


def early():
    begin = Car.begin
    Car.begin = lambda: (begin(), Car.put(Car.SESSION, 2))          # the first iPhone is just connecting, and has not been told a size
    start(); check("the full size is set at once, without a tap", picture_size() == Car.OURS, picture_size())
    Car.connect(); advance(1200); check("so the first iPhone after the unit's start has the full size", Car.size == (748, 856) and now_is("car", "size") == (2, 2), (Car.size, props))
    place(4); live()
    check("a mark says that it is being tried", os.path.exists(real(HOME + "data\\full-try")))
    advance(60000); check("and is gone after a minute", not os.path.exists(real(HOME + "data\\full-try")))


def again():
    os.makedirs(real("\\UH2\\lysview")); put(HOME + "data\\out\\view-0008.log", b"the run before"); put(HOME + "data\\out\\view-0006.log", b"long ago")
    put(HOME + "data\\full-try"); start(); advance(4000)
    on_stick = {f: open(real("\\UH2\\lysview\\" + f), "rb").read() for f in os.listdir(real("\\UH2\\lysview"))}
    check("a stick with a lysview folder gets this log and those of the runs before", sorted(on_stick) == ["log.txt", "view.1.log", "view.3.log"] and (on_stick["view.1.log"], on_stick["view.3.log"]) == (b"the run before", b"long ago") and b"[view]" in on_stick["log.txt"], on_stick.keys())
    press(2, 0); advance(20000); at = real("\\UH2\\lysview\\log.txt"), real(HOME + "app\\log.txt")
    texts = [open(f, "rb").read() for f in at]
    check("both copies of the log grow by what is new, and nothing is written twice", all(len(t) > len(on_stick["log.txt"]) and t.decode("latin-1") in the_log() and wrote[f] == len(t) for f, t in zip(at, texts)), [(len(t), wrote.get(f)) for f, t in zip(at, texts)])
    os.remove(at[0]); advance(4000); check("a stick that has lost it gets all of it again", len(open(at[0], "rb").read()) >= len(texts[0]))
    check("no picture of the car yet", not props.get("photo"), props)
    put("\\UH2\\lysview\\car.jpg", b"a picture"); advance(4000); mine = real(HOME + "data\\car.png")
    check("one on the stick is taken, and the page told", props.get("photo") == 1 and open(mine, "rb").read() == b"a picture" and wrote[mine.replace(".png", ".new")] == 9, (props, wrote))
    advance(8000); check("once", wrote[mine.replace(".png", ".new")] == 9); put("\\UH2\\lysview\\car.png", b"another picture"); advance(4000); check("a new one takes its place", open(mine, "rb").read() == b"another picture")
    put("\\UH2\\lysview\\car.png", b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR" + struct.pack(">2I", 8000, 8000) + b"flat"); advance(8000); check("one that takes too much memory to open does not", open(mine, "rb").read() == b"another picture" and the_log().count("is too large") == 1)
    put("\\UH2\\lysview\\car.png", b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR" + struct.pack(">2I", 1290, 2796) + b"a screenshot"); advance(4000); check("a screenshot of an iPhone does, and nothing else is left", open(mine, "rb").read().endswith(b"a screenshot") and not os.path.exists(real(HOME + "data\\car.new")))
    check("the unit went down within a minute of the last start: the size is left alone", not Car.written and props["size"] == 0, Car.written)
    check("but only this once", not os.path.exists(real(HOME + "data\\full-try")))
    press(1, 1); advance(600); check("and a tap sets it", picture_size() == Car.OURS)


def web():
    B = Browser
    start(); place(4); advance(300)
    check("nothing of the browser is touched before it is wanted", not B.at and not B.framework and not any("QVICIF" in n for n in names))
    press(10, 656); [press(11, ord(c)) for c in "https://bbc.co.uk"]; press(12, 0)
    check("Web.exe is started once, with the number that is in the memory", len(B.starts) == 1 and u32(B.at) == B.starts[0] > 0, B.starts)
    check("the address waits for it", B.got() == [(18, 656), (18, 656)] + [(11, ord(c)) for c in "https://bbc.co.uk"] + [(12, 0)])
    advance(300); check("the page says that it starts", props["webState"] == 1, props)
    beat = u32(B.at + 4); uc.mem_write(B.at + 20, b"bbc.co.uk\0"); w32(B.at + 8, 1); advance(300)
    check("a site is registered with the unit as a car wants it", B.framework == ["on", "https://bbc.co.uk:443/", 0] and u32(B.at + 12) == 0 and u32(B.at + 4) > beat, B.framework)
    advance(2200); check("no word for two seconds is a yes", (u32(B.at + 12), u32(B.at + 16)) == (1, 1))
    uc.mem_write(B.at + 20, b"example.org\0"); w32(B.at + 8, 2); advance(100); call(u32(u32(B.listener) + 8), B.listener, 5, 0, 0); advance(100)
    check("the next site: the first is given back, and a no is a no", B.framework[3:8] == [1, "off", "on", "https://example.org:443/", 0] and (u32(B.at + 12), u32(B.at + 16)) == (2, 0), B.framework)
    w32(B.at + B.STATE, 3, 100, 1); wput(B.at + B.URL, "https://bbc.co.uk/"); wput(B.at + B.TITLE, "Home"); w32(B.at + 2360, 1); advance(300)
    check("the page hears how things stand", now_is("webState", "webTyping", "webUrl", "webTitle") == (3, 1, "https://bbc.co.uk/", "Home"), props)
    drawn.clear(); B.draw(656, 0xFF112233); advance(60)
    check("the picture is drawn below the address line, blue first", drawn.get("at") == place_of(10, 156, 748, 656) and drawn[0x1908][:2] == (748, 656) and drawn[0x1908][2][:4] == b"\x33\x22\x11\xff", drawn)
    check("and the browser is told, so that it makes the next", u32(B.at + 2336) == 1)
    drawn.clear(); press(18, 380); advance(60); check("while the keyboard comes up, the old picture is not drawn over it", "at" not in drawn)
    B.draw(380, 0xFF445566); advance(60); check("then the smaller one is", drawn.get("at") == place_of(10, 156, 748, 380), drawn)
    uc.mem_write(B.at + B.LINES, b"hello from the browser\0"); w32(B.at + 3564, 1); advance(300); check("what it says is in the log, and no address is", "hello from the browser" in the_log() and "bbc" not in the_log() and "example" not in the_log())
    press(10, 0); advance(100); check("leaving ends it", u32(B.at) == 0 and B.framework[-1] == "off" and not B.killed); B.gone.add(B.handle); advance(5000); check("without force", not B.killed)
    press(10, 656); advance(100); check("another one gets another number", len(B.starts) == 2 and B.starts[1] > B.starts[0]); press(10, 0); advance(5000); check("one that does not end is ended", B.killed == 1)
    press(10, 656); advance(300); B.gone.add(B.handle); advance(300); check("one that crashes is said, and the rest goes on", props["webState"] == -2 and "ended by itself" in the_log())
    press(10, 656); advance(300); check("and can be started again", props["webState"] == 1)
    Car.connect(); advance(1200); w32(B.at + B.STATE, 3); B.draw(656, 0); drawn.clear(); press(2, 1); check("CarPlay still opens over it", until(lambda: props.get("live") == 2, 6000), props)


def nosite():
    start(); place(4); press(10, 656); uc.mem_write(Browser.at + 20, b"a.org\0"); w32(Browser.at + 8, 1); advance(300)
    check("the framework is in use: the browser is told, and may try without", (u32(Browser.at + 12), u32(Browser.at + 16)) == (1, 0))


def other():
    start(); place(4); advance(300); Car.connect(); press(1, 1); press(2, 1); advance(3000)
    check("another DiPO.exe is not touched", now_is("car", "size", "live") == (-2, 0, 0) and not Car.written and not Car.says, (props, Car.written))


def closed():
    start(); place(4); press(1, 1); press(2, 1); advance(3000)
    check("no way in", props["car"] == -1 and not Car.written, props)


def refused():
    start(); place(4); press(1, 1); advance(600)
    check("nothing can be written: said, and nothing more is tried", now_is("car", "size") == (-1, 0), props)
    Car.connect(); advance(700); press(2, 1); advance(3000); check("not by Show CarPlay either", not Car.says and props["live"] == 0)


print("----", STORY)
globals()[STORY]()
broken = [hex(a) for a, n in sizes.items() if bytes(uc.mem_read(a + n, 16)) != b"\xA5" * 16]
check("no write behind a block of memory", not broken, broken)
errors = [x for x in the_log().splitlines() if "ERROR" in x or " there is no " in x]
if VERBOSE: print(the_log())
check("no errors in the log but those expected", STORY in ("web", "hurt", "lag", "late", "slow", "race", "race2", "nolist", "broken", "silent", "busy", "nothing", "gone", "stale", "other", "closed", "refused", "nokey", "notjoined", "finefails", "finesilent", "smoothfails", "smoothagain", "bothfail", "stops", "falls", "reverse_twice", "reverse_slow", "reverse_thrice", "camerafirst", "camerarace", "cameratwice", "covered", "taken_", "unseen", "coveredever", "coveredcall", "strange", "wish") or not errors, errors)
sys.exit(1 if fails else 0)
