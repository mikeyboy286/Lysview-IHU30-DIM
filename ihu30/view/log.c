/* log.c - the log. A line goes into memory and a thread takes it to the disk five times a second, so writing one costs no time
 * where it is written. Every run has a file of its own in data\out, and only the last ones are kept. Nothing private belongs into a line.
 * From SensusMirror. */
#include "unit.h"

#define ROOM (512 * 1024u)
#define FILE_MOST (6u * 1024 * 1024)                   /* then only what matters, and nothing after twice that */
#define RUNS 3
const wchar_t *g_data;
wchar_t g_out[300];
static lock lk;
static char *mem;
static u32 put_at, got_at, lost, written;
static volatile u32 on_disk;                           /* up to where of put_at */
static wchar_t file[340];
static HANDLE out = INVALID_HANDLE_VALUE;
static int started, run;                               /* run: its number */
static HANDLE wake;

void log_line(int level, const char *f, ...)
{
  char t[1100];
  u32 now = GetTickCount();
  va_list ap;
  if (!started) return;
  int n = fmt(t, sizeof t, "%5d.%03d %s ", now / 1000, now % 1000, level == LOG_ERROR ? "ERROR" : level == LOG_INFO ? "     " : "    .");
  va_start(ap, f);
  n += fmt_v(t + n, (int)sizeof t - n - 2, f, ap);
  va_end(ap);
  t[n] = 0;
  lock_in(&lk);
  if ((level != LOG_DETAIL || written < FILE_MOST) && written < 2 * FILE_MOST) {
    t[n++] = '\r'; t[n++] = '\n';
    if (ROOM - (put_at - got_at) < (u32)n) lost++;
    else for (int i = 0; i < n; i++) mem[(put_at + (u32)i) % ROOM] = t[i];
    if (ROOM - (put_at - got_at) >= (u32)n) put_at += (u32)n;
  }
  lock_out(&lk);
}

static void to_disk(void)
{
  static char piece[16384];
  for (;;) {
    u32 n, l;
    lock_in(&lk);
    n = put_at - got_at;
    if (n > sizeof piece) n = sizeof piece;
    for (u32 i = 0; i < n; i++) piece[i] = mem[(got_at + i) % ROOM];
    while (n && piece[n - 1] != '\n') n--;
    got_at += n;
    l = lost; lost = 0;
    lock_out(&lk);
    DWORD put;
    if (l) { char t[80]; int k = fmt(t, sizeof t, "ERROR [log] %u lines lost here: too many at once\r\n", l); WriteFile(out, t, (DWORD)k, &put, 0); }
    if (!n) return;
    if (out != INVALID_HANDLE_VALUE) { WriteFile(out, piece, n, &put, 0); FlushFileBuffers(out); }
    written += n;
    on_disk = got_at;
  }
}

/* a crash: written straight to the file, as there may be no later. The addresses are counted from ihu_main, whose place is in the log. */
static LONG on_crash(void **info)
{
  static int count;
  static char t[900];
  const DWORD *r = info[0], *c = info[1];              /* EXCEPTION_RECORD; CONTEXT: flags, r0 to r12, sp, lr, pc, psr */
  DWORD put;
  if (count++ > 5 || out == INVALID_HANDLE_VALUE) return 0;
  int n = fmt(t, sizeof t, "\r\nERROR [crash] code %x at %x, address %x %x\r\n", r[0], r[3], r[4] ? r[5] : 0, r[4] > 1 ? r[6] : 0);
  for (int i = 1; i <= 17; i++) n += fmt(t + n, (int)sizeof t - n, "%s=%x ", i == 14 ? "sp" : i == 15 ? "lr" : i == 16 ? "pc" : i == 17 ? "psr" : i > 10 ? "r1+" : "r", c[i]);
  n += fmt(t + n, (int)sizeof t - n, "\r\nthis program's ihu_main is at %x; stack:", (u32)ihu_main);
  if (c[14] && !(c[14] & 3)) for (int i = 0; i < 24 && ((c[14] + 4u * (u32)i) & 0xFFF || !i); i++) n += fmt(t + n, (int)sizeof t - n, " %x", ((const DWORD *)c[14])[i]);
  n += fmt(t + n, (int)sizeof t - n, "\r\n");
  WriteFile(out, t, (DWORD)n, &put, 0);
  FlushFileBuffers(out);
  return 0;                                            /* EXCEPTION_CONTINUE_SEARCH */
}

/* what src has more than dst, which has *have bytes of it from before; if it does not, all of src. Opens src for shared read, so it works on the live log too */
static void copy_path(const wchar_t *src, const wchar_t *dst, u32 *have)
{
  static char buf[32768];
  DWORD r, w;
  HANDLE in = CreateFileW(src, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, OPEN_EXISTING, 0, 0);
  if (in == INVALID_HANDLE_VALUE) return;
  HANDLE o = *have ? CreateFileW(dst, GENERIC_WRITE, 0, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0) : INVALID_HANDLE_VALUE;
  if (o != INVALID_HANDLE_VALUE && (GetFileSize(o, 0) != *have || SetFilePointer(o, (LONG)*have, 0, 0) != *have || SetFilePointer(in, (LONG)*have, 0, 0) != *have)) {
    CloseHandle(o); o = INVALID_HANDLE_VALUE;
  }
  if (o == INVALID_HANDLE_VALUE) { *have = 0; SetFilePointer(in, 0, 0, 0); o = CreateFileW(dst, GENERIC_WRITE, 0, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0); }
  if (o != INVALID_HANDLE_VALUE) {
    while (ReadFile(in, buf, sizeof buf, &r, 0) && r && WriteFile(o, buf, r, &w, 0)) { *have += w; to_disk(); if (w != r) break; }      /* log_sync() waits a second at most, and the program may be closing */
    CloseHandle(o);
  }
  CloseHandle(in);
}

/* the owner's picture of the car: car.png or car.jpg in the stick's driveview-dim folder is kept as data\car.png. Qt goes by what is in it, not by the name */
volatile int car_photo;
static u32 size_of(const wchar_t *path, u32 *points)   /* 0: not there. points: of a PNG, which Qt unpacks whole before it is made smaller; else 0 */
{
  u8 b[24];
  DWORD got = 0;
  HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING, 0, 0);
  if (h == INVALID_HANDLE_VALUE) return 0;
  u32 n = GetFileSize(h, 0);
  if (points) {
    *points = 0;
    if (ReadFile(h, b, sizeof b, &got, 0) && got == sizeof b && !memcmp(b, "\x89PNG", 4)) {
      u32 w = (u32)b[16] << 24 | (u32)b[17] << 16 | (u32)b[18] << 8 | b[19], tall = (u32)b[20] << 24 | (u32)b[21] << 16 | (u32)b[22] << 8 | b[23];
      *points = w > 8192 || tall > 8192 ? ~0u : w * tall;
    }
  }
  CloseHandle(h);
  return n;
}
static void take_photo(const wchar_t *stick)
{
  static const wchar_t *const names[] = { L"car.png", L"car.jpg" };
  static u32 refused;
  wchar_t from[360], to[300], part[300];
  wsprintfW(to, L"%scar.png", g_data); wsprintfW(part, L"%scar.new", g_data);
  for (int i = 0; i < 2; i++) {
    wsprintfW(from, L"\\%s\\driveview-dim\\%s", stick, names[i]);
    u32 points, n = size_of(from, &points), have = 0;
    if (!n) continue;
    if (n == refused || n == size_of(to, 0)) return;   /* this one is here already */
    if (n > 8u << 20 || points > 4u << 20) { refused = n; LOG("[log] the picture of the car is too large: %u bytes, %u points", n, points); return; }
    copy_path(from, part, &have);
    LOG("[log] a picture of the car from the stick, %u of %u bytes", have, n);
    if (have == n) { DeleteFileW(to); if (MoveFileW(part, to)) { car_photo++; return; } }
    DeleteFileW(part);                                 /* the stick was pulled out, or there is no room: the old one stays */
    if (size_of(from, 0) == n) refused = n;
    return;
  }
}

/* put the current log on any inserted stick that already has a \driveview-dim folder (sticks mount as \UH..). The stick is often
 * out while CarPlay runs; this runs on a timer, so a stick pushed in afterwards still gets the log. */
void log_export(void)
{
  static int old_sent;
  static u32 in_app, on_stick;                         /* bytes that are there already */
  WIN32_FIND_DATAW e;
  wchar_t p[360];
  if (out == INVALID_HANDLE_VALUE) return;
  /* mirror into the app folder so the on-device App Installer's copy-app-log (it copies <pkg>\app\) can retrieve them with no stick */
  wsprintfW(p, L"%sapp\\log.txt", g_base); copy_path(file, p, &in_app);
  HANDLE h = FindFirstFileW(L"\\UH*", &e);
  if (h == INVALID_HANDLE_VALUE) return;
  do {
    if (!(e.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) continue;
    wsprintfW(p, L"\\%s\\driveview-dim", e.cFileName);
    if (GetFileAttributesW(p) == 0xFFFFFFFFu) continue;         /* not one of ours: leave it alone */
    take_photo(e.cFileName);
    wsprintfW(p, L"\\%s\\driveview-dim\\log.txt", e.cFileName);
    copy_path(file, p, &on_stick);
    for (int i = 1; i <= RUNS && run > i && !old_sent; i++) {    /* the runs before too: the iPhone and the stick can share one socket, so the run that matters is often over */
      wchar_t old[340];
      u32 none = 0;
      wsprintfW(old, L"%s\\view-%04d.log", g_out, run - i);
      wsprintfW(p, L"\\%s\\driveview-dim\\view.%d.log", e.cFileName, i);
      copy_path(old, p, &none);
    }
    old_sent = 1;
  } while (FindNextFileW(h, &e));
  FindClose(h);
}

static DWORD log_thread(void *unused)
{
  int t = 0;
  (void)unused;
  touch_stack(6);
  for (;; WaitForSingleObject(wake, 200)) { to_disk(); if (++t >= 15) { t = 0; log_export(); } }      /* to the stick every ~3 s */
  return 0;
}

static int number_of(const wchar_t *name)              /* "view-0012.log" -> 12, anything else -1 */
{
  int n = 0;
  for (int i = 0; i < 5; i++) if (name[i] != L"view-"[i]) return -1;
  for (int i = 5; i < 9; i++) { if (name[i] < '0' || name[i] > '9') return -1; n = n * 10 + name[i] - '0'; }
  return n;
}

void log_start(void)
{
  WIN32_FIND_DATAW r;
  int last = 0;
  lock_init(&lk);
  mem = ihu_alloc(ROOM);
  wsprintfW(g_out, L"%sout", g_data);
  CreateDirectoryW(g_out, 0);
  wsprintfW(file, L"%s\\*", g_out);
  for (int pass = 0; pass < 2; pass++) {
    HANDLE h = FindFirstFileW(file, &r);
    if (h == INVALID_HANDLE_VALUE) break;
    do {
      int n = number_of(r.cFileName);
      if (n > last) last = n;
      if (pass && (n < 0 || n <= last - RUNS) && !(r.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) {      /* old logs */
        wsprintfW(file, L"%s\\%s", g_out, r.cFileName);
        DeleteFileW(file);
      }
    } while (FindNextFileW(h, &r));
    FindClose(h);
  }
  wsprintfW(file, L"%scar.png", g_data); car_photo = size_of(file, 0) != 0;
  run = last = last % 9999 + 1;
  wsprintfW(file, L"%s\\view-%04d.log", g_out, last);
  out = CreateFileW(file, GENERIC_WRITE, FILE_SHARE_READ, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
  started = mem != 0;
  HANDLE core = LoadLibraryW(L"coredll.dll");
  void *(*fast)(void *, const void *, size_t) = core ? GetProcAddressW(core, L"memcpy") : 0;
  void *(*handler)(DWORD, void *) = core ? GetProcAddressW(core, L"AddVectoredExceptionHandler") : 0;
  if (fast) copy_fast = fast;
  if (handler) handler(1, on_crash);
  WORD t[8] = { 0 };
  GetLocalTime(t);
  LOG("[log] run %d, %04d-%02d-%02d %02d:%02d:%02d by the unit's clock; the numbers in front are seconds since the unit started", last, t[0], t[1], t[3], t[4], t[5], t[6]);
}
void log_run(void) { wake = CreateEventW(0, 0, 0, 0); thread_start("log", log_thread, 0, 0, 251); }

void log_sync(void)
{
  u32 to = put_at, t = GetTickCount();
  if (wake) SetEvent(wake);
  while ((int)(on_disk - to) < 0 && GetTickCount() - t < 1000) Sleep(2);
}

/* ---- small things that need the log ---- */
__attribute__((noinline)) void touch_stack(int pages)
{
  char page[3800];
  page[0] = page[3799] = (char)pages;
  __asm__ volatile("" : : "r"(page) : "memory");       /* or the compiler keeps only the two bytes */
  if (pages > 1) touch_stack(pages - 1);
  __asm__ volatile("" : : "r"(page) : "memory");       /* not a tail call */
}

void *(*copy_fast)(void *, const void *, size_t) = memcpy;

int thread_priority(HANDLE th, int priority)
{
  static int (*set)(HANDLE, int);
  if (!set) { HANDLE core = LoadLibraryW(L"coredll.dll"); if (core) set = GetProcAddressW(core, L"CeSetThreadPriority"); }
  return !set || set(th, priority);
}

HANDLE thread_start(const char *name, DWORD (*fn)(void *), void *arg, DWORD stack, int priority)
{
  DWORD id = 0;
  HANDLE th = CreateThread(0, stack, fn, arg, stack ? 0x10000 /* STACK_SIZE_PARAM_IS_A_RESERVATION */ : 0, &id);
  if (!th) { LOGE("[thread] %s cannot be started, error %u", name, GetLastError()); return 0; }
  int ok = priority == 251 || thread_priority(th, priority);
  LOGD("[thread] %s: %x, priority %d%s", name, id, priority, ok ? "" : " refused");
  return th;
}

HANDLE dll_load(const char *name)
{
  wchar_t w[80];
  int i = 0;
  for (; name[i] && i < 79; i++) w[i] = (wchar_t)name[i];
  w[i] = 0;
  HANDLE h = LoadLibraryW(w);
  if (h) LOGD("[dll] %s loaded", name); else LOGE("[dll] %s cannot be loaded, error %u", name, GetLastError());
  return h;
}

void *dll_function(HANDLE dll, const char *name)
{
  wchar_t w[220];
  int i = 0;
  if (!dll) return 0;
  for (; name[i] && i < 219; i++) w[i] = (wchar_t)name[i];
  w[i] = 0;
  void *p = GetProcAddressW(dll, w);
  if (!p) LOGE("[dll] there is no %s", name);
  return p;
}
