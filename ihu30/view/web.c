/* web.c - starts and ends the browser (web/main.cpp), and carries things between it and the page. All but web_take on the window's thread. */
#include "unit.h"
#include "web.h"

volatile int web_state = WEB_OFF;
static web_block *b;
static HANDLE process, old;
static u32 old_since;
static int height = 656;

static void put(int what, int value)
{
  if (!b || b->put - LOAD(b->got) >= WEB_COMMANDS) return;
  b->commands[b->put % WEB_COMMANDS] = (web_command){ what, value };
  STORE(b->put, b->put + 1);
}

static void leave(void)                                /* it has four seconds to end by itself */
{
  if (!process) return;
  STORE(b->owner, 0);
  unit_end();
  if (old) { TerminateProcess(old, 0); CloseHandle(old); }
  old = process; old_since = GetTickCount(); process = 0;
}

static void begin(void)
{
  static wchar_t path[320], number[16];
  static u32 last;
  PROCESS_INFORMATION p = { 0 };
  if (!b) {
    HANDLE h = CreateFileMappingW(INVALID_HANDLE_VALUE, 0, PAGE_READWRITE, 0, sizeof(web_block), WEB_MAP);
    b = h ? MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(web_block)) : 0;
    if (!b) { LOGE("[web] no shared memory, error %u", GetLastError()); web_state = WEB_ENDED; return; }
  }
  memset(b, 0, offsetof(web_block, pixels));
  if (!unit_start(b)) LOG("[web] sites cannot be registered with the unit");
  b->beat = GetTickCount();
  u32 me = GetTickCount() & 0x7FFFFFFF;
  if (me <= last) me = last + 1;
  last = me;
  STORE(b->owner, me);
  put(WEB_HEIGHT, height);
  wsprintfW(path, L"%sapp\\DriveViewWeb.exe", g_base);
  wsprintfW(number, L"%d", me);
  if (!CreateProcessW(path, number, 0, 0, 0, 0, 0, 0, 0, &p)) { LOGE("[web] DriveViewWeb.exe cannot be started, error %u", GetLastError()); b->owner = 0; web_state = WEB_ENDED; return; }
  CloseHandle(p.hThread);
  process = p.hProcess;
  b->state = web_state = WEB_STARTING;
  LOG("[web] the browser is started");
}

void web_command_in(int what, int value)
{
  if (what == WEB_OPEN && value) { if (!process) begin(); }
  else if (what == WEB_OPEN) { leave(); web_state = WEB_OFF; }
  else { if (what == WEB_HEIGHT) height = value; if (process) put(what, value); }
}

void web_beat(void)
{
  if (old && (WaitForSingleObject(old, 0) == 0 || GetTickCount() - old_since > 4000)) {
    if (GetTickCount() - old_since > 4000) { LOG("[web] it does not end by itself"); TerminateProcess(old, 0); }
    CloseHandle(old);
    old = 0;
  }
  if (!b) return;
  while (b->line_got != LOAD(b->line_put)) {
    b->lines[b->line_got % WEB_LINES][WEB_LINE - 1] = 0;
    LOG("[web] %s", b->lines[b->line_got % WEB_LINES]);
    STORE(b->line_got, b->line_got + 1);
  }
  if (!process) return;
  STORE(b->beat, GetTickCount());
  unit_beat();
  web_state = b->state;
  if (WaitForSingleObject(process, 0) == 0) {
    DWORD code = 0;
    GetExitCodeProcess(process, &code);
    LOGE("[web] the browser has ended by itself, %x", code);
    CloseHandle(process);
    process = 0;
    web_state = WEB_ENDED;
  }
}

unsigned web_picture(void) { return b && process ? LOAD(b->picture) : 0; }
int web_progress(void) { return b ? b->progress : 0; }
int web_typing(void) { return b && process && b->typing; }
unsigned web_text(const u16 **url, const u16 **title)
{
  if (!b) return 0;
  b->url[399] = b->title[199] = 0;
  *url = b->url; *title = b->title;
  return LOAD(b->text);
}

const u32 *web_take(int *w, int *h, int *fresh)
{
  static u32 taken;
  u32 n = web_picture();
  if (!n) { taken = 0; return 0; }
  *w = WEB_W; *h = b->height[n & 1];
  if (*h < 1 || *h > WEB_MOST) return 0;
  *fresh = n != taken;
  taken = n;
  return b->pixels[n & 1];
}
void web_taken(void) { STORE(b->shown, web_picture()); }
