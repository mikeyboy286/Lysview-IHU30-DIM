/* carplay.c - the phone's CarPlay picture in full view, from the unit's own programs.
 *
 * The unit's DiPO.exe talks to the iPhone. It tells the phone how large the picture may be, puts the H.264 it gets into shared memory
 * (the "ring"), from where the unit's player takes it, and hands touches on. The menu tells it with one call what is on the screen.
 * So nothing of that is done again here. This
 *   1. writes a larger picture size (the unit has 748 x 480) to where DiPO.exe takes it from when an iPhone connects,
 *   2. makes the menu's call "CarPlay is on the screen" while Lysview is in full view, so that the phone sends its picture,
 *   3. reads along in the ring, gives the pictures to a decoder of our own (video.c), and keeps large ones from the unit's player, and
 *   4. tells DiPO.exe where the picture is, and which finger is meant for it.
 * Everything is in memory: when the unit restarts, it is as it was. No file or setting of the unit is changed.
 *
 * All places and names below were read out of the programs of an IHU 3.2 and a 3.0. Before anything is written, the code of the running DiPO.exe
 * is compared with those by a checksum; with any other, this does nothing. */
#include "unit.h"
#include "h264.h"
#include "graph30.h"

volatile int carplay_plane, carplay_choice, carplay_link, carplay_size, carplay_live, carplay_x, carplay_y, carplay_w, carplay_h;
static volatile int wanted, full, new_size, presses, ending;      /* from the page. ending 1: the app is being closed, 2: all is put back */

/* ---- DiPO.exe's memory. It is always loaded at 0x10000 ---- */
enum { CODE = 0x1E000, CODE_BYTES = 0x1A000 };         /* the functions that are checksummed, same region on every unit so far */

/* One head-unit's DiPO.exe: the checksum of its code, and what differs in it from the others. All of it was read out of that unit's
 * own DiPO.exe. The other offsets (+0x.. below) are the same in both. */
typedef struct {
  const char *name;
  u32 sum;                                             /* FNV-1a over [CODE, CODE+CODE_BYTES) */
  u32 status;                                          /* what the menu last said is on the screen, see SAID_ */
  u32 client;                                          /* -> +settings -> +0x60: w, h, both mm, features, fps; -> +told -> what each iPhone is told (+0x10: fps, ?, w, h) */
  u32 session;                                         /* 3, 4: an iPhone is connected with CarPlay */
  u32 ask_kind;                                        /* what to open on the phone; 0: what was open last */
  u32 screen;                                          /* -> +0x1C: whose the screen is, see OWNER_ */
  u32 input;                                           /* -> +8: the touch thread; +0xC: x, y, w, h of the picture; +0x38: touches are wanted */
  u32 ask, ask_not, stream;                            /* bytes: ask the phone for its screen; but do not; a picture stream runs */
  u32 told, settings;                                  /* offsets in the client */
  u32 other;                                           /* how the menu says that something else is on the screen */
  u32 phone;                                           /* the screen is the phone's from this owner on */
  u32 terms;                                           /* offset in what `screen` leads to: how the car has the screen now, see let_go(); 0: not needed */
  u32 dll, list;                                       /* DiPO.exe's pointer to dipo_command_request_ui in DipoClient.dll, and how far behind that the list in told_first() is; 0: not needed */
} unit_desc;

static const unit_desc units[] = {
  { "IHU 3.2", 0x4971FD1Fu, 0xC2ADC, 0xD038C, 0xD0390, 0xD0398, 0xD03A8, 0xD03AC, 0xD03B9, 0xD03BC, 0xD03ED, 0x2C, 0x3C, 6, 3, 0, 0, 0 },
  { "IHU 3.0", 0xD9E75D0Du, 0xBBA60, 0xC9150, 0xC9154, 0xC915C, 0xC916C, 0xC9170, 0xC917D, 0xC9180, 0xC91B1, 0x24, 0x34, 4, 2, 8, 0xB810C, 0x1E8E8 },      /* it knows only 0 to 4, and drops the rest */
};
static const unit_desc *unit;                          /* the row that matched this unit's DiPO.exe; set by known() */
#define STATUS   (unit->status)
#define CLIENT   (unit->client)
#define SESSION  (unit->session)
#define ASK_KIND (unit->ask_kind)
#define SCREEN   (unit->screen)
#define INPUT    (unit->input)
#define ASK      (unit->ask)
#define ASK_NOT  (unit->ask_not)
#define STREAM   (unit->stream)
#define SAID_OTHER (unit->other)
enum { SAID_CAMERA, SAID_CALL, SAID_MEDIA, SAID_CARPLAY };      /* and on a 3.2: 4 off, 5 a message */
enum { OWNER_CAR = 0, OWNER_PHONE = 3 };               /* 1, 2: lent to the car; 4: the phone's for a while */

static HANDLE dipo;
static u32 dipo_id;
static HANDLE (*open_process)(DWORD, BOOL, DWORD);
static BOOL (*read_memory)(HANDLE, const void *, void *, DWORD, DWORD *), (*write_memory)(HANDLE, void *, const void *, DWORD, DWORD *);

static int peek(u32 at, void *to, u32 n)
{
  DWORD got = 0;
  return read_memory(dipo, (const void *)at, to, n, &got) && got == n;
}
static u32 word(u32 at) { u32 v = 0; return peek(at, &v, 4) ? v : 0; }
static int poke(u32 at, const void *from, u32 n)
{
  DWORD put = 0;
  if (write_memory(dipo, (void *)at, from, n, &put) && put == n) return 1;
  LOGE("[car] writing %u bytes at %x failed, error %u", n, at, GetLastError());
  return 0;
}
static int poke_word(u32 at, u32 v) { return poke(at, &v, 4); }

typedef struct { DWORD size, usage, id, heap, module, threads, parent; LONG priority; DWORD flags; wchar_t exe[260]; DWORD base, key; } process_entry;

/* which programs run: gives DiPO.exe's number, and tells the log who has come and gone */
static u32 programs(void)
{
  static HANDLE (*snapshot)(DWORD, DWORD);
  static BOOL (*done)(HANDLE), (*first)(HANDLE, void *), (*next)(HANDLE, void *);
  static process_entry p;
  static struct { u32 id; int there; wchar_t exe[32]; } have[96];
  static int n, before;
  static const wchar_t name[] = L"dipo.exe";
  u32 id = 0;
  int i;
  if (!snapshot) {
    HANDLE t = dll_load("toolhelp.dll"), core = dll_load("coredll.dll");
    open_process = dll_function(core, "OpenProcess"); read_memory = dll_function(core, "ReadProcessMemory"); write_memory = dll_function(core, "WriteProcessMemory");
    done = dll_function(t, "CloseToolhelp32Snapshot"); first = dll_function(t, "Process32First"); next = dll_function(t, "Process32Next");
    snapshot = dll_function(t, "CreateToolhelp32Snapshot");
  }
  if (!snapshot || !done || !first || !next || !open_process || !read_memory || !write_memory) return 0;
  HANDLE h = snapshot(2 | 0x40000000, 0);              /* programs, without their heaps */
  if (h == INVALID_HANDLE_VALUE) return 0;
  for (i = 0; i < n; i++) have[i].there = 0;
  p.size = sizeof p;
  for (int ok = first(h, &p); ok; ok = next(h, &p)) {
    for (i = 0; name[i] && (p.exe[i] | 32) == (name[i] | 32); i++) ;
    if (!name[i] && !p.exe[i]) id = p.id;
    for (i = 0; i < n && have[i].id != p.id; i++) ;
    if (i == 96) continue;
    if (i == n) {
      n++; have[i].id = p.id;
      for (int k = 0; k < 32; k++) if (!(have[i].exe[k] = k < 31 ? p.exe[k] : 0)) break;
      if (before) LOG("[unit] %S has started", have[i].exe);
    }
    have[i].there = 1;
  }
  done(h);
  for (i = 0; i < n; ) if (have[i].there) i++; else { LOG("[unit] %S has ended", have[i].exe); have[i] = have[--n]; }
  before = 1;
  return id;
}

static int known(void)
{
  static u32 part[1024];
  u32 sum = 0x811C9DC5u;
  for (u32 at = CODE; at < CODE + CODE_BYTES; at += sizeof part) {
    if (!peek(at, part, sizeof part)) { LOGE("[car] DiPO.exe cannot be read at %x, error %u", at, GetLastError()); return LINK_CLOSED; }
    for (int i = 0; i < 1024; i++) sum = (sum ^ part[i]) * 0x01000193u;
  }
  for (unsigned i = 0; i < sizeof units / sizeof units[0]; i++)
    if (units[i].sum == sum) {
      unit = &units[i];
      LOG("[car] DiPO.exe is a known %s (%x)", unit->name, sum);
      return LINK_READY;
    }
  unit = 0;
  LOGE("[car] this DiPO.exe is another one: %x. Nothing is changed", sum);
  return LINK_OTHER;
}

/* ---- the call that the menu makes. The menu's programs call each other through shared memory: a number of the function and its
 * arguments go into the callee's queue, and two events are set: one for a callee that is in a call already, one that wakes it. After the
 * answer it waits, without a limit, for the first event once more, and does nothing else until then: no iPhone, no touches, no menu.
 * Shared memory of theirs has its size in front, 4 bytes. ---- */
typedef struct { u32 bytes, room, put, got, state, data[4]; } queue;
enum { QUEUE_ROOM = 0x10400, FREE = 0, CALLED = 1, DONE = 4 };      /* 2: it runs, 3: its answer did not fit */
static volatile queue *calls;
static HANDLE calls_lock, calls_event, calls_wake;

static void *shared(const wchar_t *name)               /* only if it is there already */
{
  HANDLE h = CreateFileMappingW(INVALID_HANDLE_VALUE, 0, PAGE_READWRITE, 0, 0x100, name);
  if (h && GetLastError() != 183) { CloseHandle(h); h = 0; }
  void *p = h ? MapViewOfFile(h, 2, 0, 0, 0) : 0;
  if (!p) LOGE("[car] there is no shared memory %S", name);
  return p;
}

static int find_calls(void)
{
  static wchar_t w[80];
  const u8 *list = shared(L"UI_FUNCDB_SHAREDINFO_MEMORY");
  if (!list) return 0;
  list += 4;
  int n = *(const int *)(list + 0x80), i, mine = -1;
  for (i = 0; i < n && i < 40; i++) {
    u32 id = *(const u32 *)(list + 0x2888 + 4 * i);
    if (id == dipo_id) mine = i;
  }
  if (mine >= 0) {
    const wchar_t *wake = (const wchar_t *)(list + 0x1488 + 128 * mine);
    LOG("[car] called as %d: %S, woken by %S", mine, (const wchar_t *)(list + 0x88 + 128 * mine), wake);
    calls_wake = CreateEventW(0, 0, 0, wake);
  }
  UnmapViewOfFile(list - 4);
  if (mine < 0) { LOGE("[car] DiPO.exe is not among the %d programs that can be called", n); return 0; }
  wsprintfW(w, L"UI_FUNCDB_QUEUE_FUNCTION_%02d", mine);
  volatile queue *q = shared(w);
  if (!q) return 0;
  if (q->room != QUEUE_ROOM) { LOGE("[car] its queue has another form: %x %x", q->bytes, q->room); return 0; }
  wsprintfW(w, L"UI_FUNCDB_QUEUE_SYNC_FUNCTION_%02d", mine);
  calls_lock = CreateMutexW(0, 0, w);
  wsprintfW(w, L"UI_FUNCDB_SERVER_FUNCWAIT_%02d", mine);
  calls_event = CreateEventW(0, 0, 0, w);
  if (!calls_lock || !calls_event || !calls_wake) return 0;
  calls = q;
  return 1;
}

static u32 said;                                       /* what the menu itself said last */
static int quicker;                                    /* 1: the menu has just said something, and so nothing was said here */

/* 1: the menu's last word in the queue is not known here yet: DiPO.exe is still to come to it, and one of ours right behind it would wipe it out, the
 * camera's too. Only once for each: a word that is still there at the next question has been taken in, or passed over. After nis057489's Sensus-CarPlay-Core. */
static u32 passed = 99;
static int unheard(void)
{
  u32 last = calls->data[1];
  if (calls->data[0] || last == said || last == SAID_CARPLAY || last >= unit->other || last == passed) { passed = 99; return 0; }
  LOG("[car] the menu has just said %u: that comes first", last);
  passed = last;
  return 1;
}

/* function 0: what is on the screen now. The menu fills the queue without its lock, so one that has just changed is left alone. */
static int say(u32 what)
{
  if (!calls && !find_calls()) return 0;
  for (int i = 0; i < 100; i++) {
    u32 put = calls->put, state = calls->state;
    Sleep(5);
    if (state != FREE || calls->state != FREE || calls->put != put || WaitForSingleObject(calls_lock, 200)) continue;
    int ours = calls->state == FREE && calls->put == put;
    quicker = ours && unit->dll && unheard();
    if (ours && !quicker) {
      calls->got = 0; calls->data[0] = 0; calls->data[1] = what; calls->put = 8;
      __sync_synchronize();
      calls->state = CALLED;
      SetEvent(calls_event); SetEvent(calls_wake);
    }
    ReleaseMutex(calls_lock);
    if (quicker) return 0;
    if (!ours) continue;
    u32 t = GetTickCount();
    while (calls->state < 3 && GetTickCount() - t < 2000) Sleep(1);
    state = calls->state;
    WaitForSingleObject(calls_lock, 1000);             /* it has the lock until it has cleared the event for the wait after its answer */
    calls->state = FREE;
    ReleaseMutex(calls_lock);
    SetEvent(calls_event);
    if (state == DONE) LOG("[car] said that %u is on the screen, done after %u ms", what, GetTickCount() - t);
    else LOGE("[car] said that %u is on the screen, but no answer: %u", what, state);
    return state == DONE;
  }
  LOGE("[car] its queue does not get free: %u", calls->state);
  return 0;
}

/* A 3.0's DipoClient.dll makes a new object for each connection and adds it to a list, but tells every iPhone what is in the first one.
 * The client only has the newest, and none while no iPhone is there. The list: 0x56, 1, ...; +0x1C: how many; +0x20 -> they. */
static u32 told_first(u32 client)
{
  static int said_so;
  u32 list, head[9];
  if (unit->dll) {
    u32 code = word(unit->dll);
    if (code && peek(code + unit->list, &list, 4)) {
      if (!list) return 0;
      if (peek(list, head, sizeof head) && (head[0] & 0xFFFF) == 0x156) return head[7] ? word(head[8]) : 0;
    }
    if (!said_so) { said_so = 1; LOGE("[car] the list of what iPhones are told cannot be read (%x, error %u): the size may be wrong after the iPhone was unplugged", code, GetLastError()); }
  }
  return client ? word(client + unit->told) : 0;
}

/* Only looked at, for the log. A 3.0's DipoClient.dll can ask the phone for a key picture (dipo_command_force_keyframe), which would be quicker than
 * beginning anew, but does so by itself only at the start of a stream. How that goes says whether we could have it done later:
 * the client (at 0x5A0D4 in the library) +4 the session, +0x334 its screen, +0x100 the stream: +0x10 the settings that wait for a key picture,
 * +0x18 a byte: they have gone out, +0x19: the phone was asked. Client +0x60: the last settings. */
static void watch_stream(u32 ms)
{
  static u32 was[4], lines;
  static int over = 1;
  if (!unit->dll) return;
  if (ms > 10000) { over = 1; return; }
  if (over) { over = 0; lines = 0; memset(was, 0xFF, sizeof was); }
  u32 code = word(unit->dll), client = code ? word(code + 0x1EA90) : 0, session = client ? word(client + 4) : 0, screen = session ? word(session + 0x334) : 0, at = screen ? word(screen + 0x100) : 0, s[3];
  if (!at || !peek(at + 0x10, s, sizeof s)) return;
  const u32 is_now[4] = { at, s[0], s[2] & 0xFFFF, word(client + 0x60) };
  if (memcmp(is_now, was, sizeof was) && lines++ < 40)
    LOG("[stream] after %u ms: %x, waiting settings %x (%u bytes), sent %u, asked %u; the last settings %x", ms, at, s[0], s[1], s[2] & 255, s[2] >> 8 & 255, is_now[3]);
  memcpy(was, is_now, sizeof was);
}

/* ---- what is going on in DiPO.exe ---- */
static struct { u32 settings, told, screen, input, session, status, owner, stream; } is;
static const u32 unit_size[6] = { 748, 480, 134, 86, 8, 60 };      /* 748 pixels are 134 mm */
/* The finer pictures have more points on the same millimetres, and are made smaller again when they are drawn. With 1.5 times as many the iPhone draws all
 * with 3 points for 2. An IHU 3.0's own decoder takes 1080 rows at most (FUN_41bd7b6c in DecoderFilterH264.dll), and its renderer wants multiples of 4:
 * 940 x 1080 then fills the place, 0.4 % out of shape. The last size is of earlier versions, which an iPhone may have been told. */
enum { SHARP_W = FULL_W * 3 / 2, SHARP_H = FULL_H * 3 / 2, FINE_W = 940, FINE_H = 1080 };
static const u32 our_sizes[][6] = { { FULL_W, FULL_H, 134, 153, 8, 30 }, { FULL_W, FULL_H, 134, 153, 8, 60 }, { SHARP_W, SHARP_H, 134, 153, 8, 30 }, { FINE_W, FINE_H, 134, 153, 8, 30 }, { SHARP_W, SHARP_H, 134, 153, 8, 60 } };
enum { SIZES = sizeof our_sizes / sizeof *our_sizes };
static h264_sps stream_is;                             /* what the phone sends; 0 x 0: nothing yet */
static int no_plane;                                   /* 1: the unit's own decoder has failed in this run, and the processor does it */
static int hardware(void) { return unit && unit->dll && !no_plane; }      /* an IHU 3.0's filters are to show the picture */
static int not_as;                                     /* 1 << AS_SMOOTH, 1 << AS_FINE: with that choice they have failed in this run, and it is not asked for again */
static const u32 *our_size(void)                      /* as chosen, but a 3.0's processor manages only the usual one */
{
  int as = picture_as;
  return our_sizes[unit && unit->dll ? no_plane || not_as >> as & 1 ? 0 : as == AS_FINE ? 3 : as : as];
}

/* The first iPhone after the unit's start is told the size in the settings, which is then noted down for all that follow. From then on the
 * settings only scale touches: dipo_ui_touch_event divides a finger's place, in points of the screen, by their width and height. So they have to be
 * the size that the picture is shown in, also when the iPhone sends a finer one. */
static int size_in(const u32 *v, int n)                /* 1: ours, 0: the unit's, -1: neither */
{
  for (int i = 0; i < SIZES; i++) if (!memcmp(v, our_sizes[i], 4u * (u32)n)) return 1;      /* also as it was chosen before */
  return !memcmp(v, unit_size, 4u * (u32)n) ? 0 : -1;
}
static int set_settings(const u32 *to)
{
  LOG("[car] picture size in the settings: %ux%u", to[0], to[1]);
  log_sync();
  return poke(is.settings, to, sizeof unit_size);
}
static int set_told(int ours)
{
  const u32 *to = ours ? our_size() : unit_size;
  LOG("[car] the next iPhone is told %ux%u", to[0], to[1]);
  log_sync();
  return poke(is.told + 0x18, to, 16) && poke_word(is.told + 0x10, to[5]);
}

static int sizes(void)                                 /* does what the page has asked for; gives carplay_size, or -1: out of reach */
{
  u32 v[6], t[4];
  int wish = new_size, alone = is.session <= 1 || !is.told;      /* no iPhone, or none has been told a size yet, though the first may be connecting */
  if (!is.settings || !peek(is.settings, v, sizeof v)) return 0;
  if (unit->dll && is.told && peek(is.told + 0x18, t, sizeof t) && size_in(t, 4) < 0) {      /* a 3.0 has not written there yet: it may be anything */
    static u32 unknown;
    if (unknown != is.told) { unknown = is.told; LOGE("[car] what iPhones are told is not a size we know, left alone: %x: %x %x %x %x", is.told, t[0], t[1], t[2], t[3]); }
    return size_in(v, 6) > 0 ? 3 : 0;                  /* what is wished for stays so, until it has been written */
  }
  int has = size_in(v, 6), next = is.told && peek(is.told + 0x18, t, sizeof t) ? size_in(t, 4) : has;      /* this iPhone, the next one */
  if (has < 0 || next < 0) {
    if (!wish) return 0;
    LOGE("[car] not the size that was expected, left alone: %ux%u, %ux%u mm, %x, %u a second; next %d", v[0], v[1], v[2], v[3], v[4], v[5], next);
    return -1;
  }
  if (wish) {
    if (is.told || is.session <= 1) new_size = 0;      /* or the first iPhone is just connecting: once more when it is noted down. Before our_size() is looked at, as another tap may come */
    if (is.told && (next != (wish > 0) || (next && (memcmp(t, our_size(), sizeof t) || word(is.told + 0x10) != our_size()[5]))) && !set_told(wish > 0)) return -1;
    next = wish > 0;
  }
  int to = alone ? next : carplay_w != FULL_W ? has : carplay_h == FULL_H ? 1 : carplay_h == (int)unit_size[1] ? 0 : has;
  /* once a connected iPhone's picture is there, the size is for touches alone. The rate stays, to be known by an app that is opened anew */
  const u32 *fits = !to ? unit_size : alone ? our_size() : stream_is.width ? our_sizes[(has ? v[5] : (u32)graph30_rate) == 60] : has ? v : our_size();
  if (memcmp(v, fits, sizeof v) && !set_settings(fits)) return -1;
  return to ? next ? 2 : 3 : next ? 1 : 0;
}

/* ---- the unit's player: its decoder is set up for 748 x 480. See guard() ---- */
enum { ALL, FIRST, NONE };                             /* what it gets of the stream: all; to be seen by the first picture; nothing */
static volatile int player_gets;
static const volatile u32 *guarded;                    /* once the guard runs: how much is in the ring */

static int look(void)                                  /* 0: DiPO.exe is not there any more */
{
  static u32 told[4] = { 99, 99, 99, 99 };
  u32 client;
  u8 stream = 0;
  if (!peek(CLIENT, &client, 4)) return 0;
  is.settings = client ? word(client + unit->settings) : 0; is.told = told_first(client);
  if (is.settings) is.settings += 0x60;
  is.screen = word(SCREEN); is.input = word(INPUT);
  is.session = word(SESSION); is.status = word(STATUS); is.owner = is.screen ? word(is.screen + 0x1C) : 0;
  peek(STREAM, &stream, 1); is.stream = stream;
  if (guarded && !is.stream && (player_gets == ALL || !*guarded)) player_gets = FIRST;
  if (told[0] != is.session || told[1] != is.status || told[2] != is.owner || told[3] != is.stream)
    LOG("[car] iPhone %u, on the screen %u, owner %u, stream %u", told[0] = is.session, told[1] = is.status, told[2] = is.owner, told[3] = is.stream);
  int phone = is.session == 3 || is.session == 4;
  static int refused;                                  /* then the page says that it is out of reach */
  int size = refused ? 0 : sizes();
  if (size < 0) refused = 1;
  if (refused) size = new_size = 0;
  carplay_size = size;
  carplay_link = refused ? LINK_CLOSED : phone ? LINK_PHONE : LINK_READY;
  return 1;
}

/* ---- the picture's place, for touches ---- */
static u32 area_was[4];
static void place_touches(const u32 *a)
{
  u32 v[4], thread = word(is.input + 8);
  if (is.input && peek(is.input + 0xC, v, 16) && memcmp(v, a, 16)) {
    if (!area_was[2]) memcpy(area_was, v, 16);
    LOG("[car] touches: from %u,%u %ux%u to %u,%u %ux%u", v[0], v[1], v[2], v[3], a[0], a[1], a[2], a[3]);
    poke(is.input + 0xC, a, 16);
  }
  if (thread && peek(thread + 0xF0, v, 16) && memcmp(v, a, 16)) poke(thread + 0xF0, a, 16);
}

/* ---- taking the screen for the phone, and giving it back ---- */
static int taken;
static const u8 no = 0;
#define NOT_TAKEN_IN 0xFFFFFFFFu
static u32 wait_status(u32 v, u32 from)                /* a call is only noted down; its one thread for all of this comes to it later. Gives v, or what the menu said meanwhile, or NOT_TAKEN_IN */
{
  u32 t = GetTickCount(), is_now = from;
  for (; GetTickCount() - t < 3000; Sleep(5)) {
    is_now = word(STATUS);
    if (is_now == v) { LOG("[car] %u taken in after %u ms", v, GetTickCount() - t); return v; }
    if (is_now != from) break;
  }
  LOGE("[car] %u is not taken in; it is %u", v, is_now);
  return is_now != from ? is_now : NOT_TAKEN_IN;
}

static int car_takes(void)                             /* the menu says that something else is on the screen; that is news, as CarPlay is noted as what it said last */
{
  u32 was = word(STATUS);
  quicker = unit->dll && was != said && was != SAID_CARPLAY;      /* the camera's word, for one: it must stay */
  if (quicker || !poke_word(STATUS, SAID_CARPLAY) || !say(SAID_OTHER)) return 0;
  u32 in = wait_status(SAID_OTHER, SAID_CARPLAY);
  int ok = in == SAID_OTHER;
  if (ok && said != SAID_OTHER && word(STATUS) == SAID_OTHER) poke_word(STATUS, said);      /* anything else is the menu's own word, and stays. Not taken in yet: it has to be news still when it is */
  return ok;
}

/* While the camera or a call has the screen, it is lent to the car. If the menu says "CarPlay" at the end, DiPO.exe gives the screen up and asks the phone, and
 * when that answers, has the menu switch to the unit's own CarPlay page, which ends this app. That was seen in a car each time after the camera. But DiPO.exe
 * passes over a word that it has noted already. So "CarPlay" is noted while the screen is still lent: then only another word gives the screen back, and
 * of "CarPlay" there remains the mark at input + 0x38. The way is nis057489's, from Sensus-CarPlay-Core (GPL 2), where it is for the 3.2; that a 3.0 does the
 * same was read out of its DiPO.exe (0x1D9BC, 0x34440, 0x30190). Only done there. */
static int lent;
static u32 lent_word, lent_owner;                      /* what the menu said, and is.status stays that; whose the screen was then */
static int lent_look(void)                             /* after each look(). 1: it is over, and the screen is the car's */
{
  if (!unit->dll || !is.input || !is.screen) return 0;
  if (is.status <= SAID_CALL) {
    if (word(STATUS) != is.status || !poke_word(is.input + 0x38, 0) || !poke(is.screen + 0x50, &no, 1)) return 0;      /* that byte: the end of a call gives the screen up without any word (0x31400) */
    lent_word = is.status; lent_owner = is.owner;
    lent = poke_word(STATUS, SAID_CARPLAY); passed = 99;
    LOG("[car] the screen is lent; \"CarPlay\" is noted meanwhile: %d", lent);
    return 0;
  }
  if (is.status != SAID_CARPLAY) { lent = 0; return 0; }      /* another word: all is as if nothing had been noted */
  if (!lent && is.owner == 1) { lent = 1; lent_word = SAID_CAMERA; lent_owner = 1; }      /* only this app leaves that behind, if it was stopped meanwhile */
  if (!lent) return 0;
  is.status = lent_word;
  int marked = word(is.input + 0x38) == 1;
  /* the car's now, without a mark: another word than the last one, and our note came right after it */
  if (!marked && !(lent_owner == 1 && is.owner == OWNER_CAR && (calls || find_calls()) && !calls->data[0] && calls->data[1] != lent_word)) return 0;
  LOG("[car] the loan is over: %s", marked ? "the menu says \"CarPlay\", and nothing comes of it" : "the screen is the car's");
  said = SAID_OTHER;
  if (!car_takes()) { if (quicker) poke_word(is.input + 0x38, 0); return 0; }      /* the camera again: the mark is from before it */
  lent = 0; is.status = word(STATUS); is.owner = word(is.screen + 0x1C);
  return 1;
}
static void lent_end(void)                             /* nobody looks any more: the menu's own word is noted again */
{
  if (lent && word(STATUS) == SAID_CARPLAY) {
    int over = word(is.input + 0x38) == 1;
    poke_word(STATUS, lent_word);
    if (over) say(SAID_CARPLAY);
  }
  lent = 0;
}

/* A 3.0 tells each new iPhone that the car has the screen and that it may never take it. Only when the car takes the screen back from the unit's
 * own CarPlay does it say "you may, if the user wants it". Until then the phone answers our question with "the car has the screen". So the car is
 * made to take the screen back once before we ask. */
static int let_go(void)                                /* 0: it failed, and the phone would refuse */
{
  enum { TAKE = 1, NEVER = 1000 };
  u32 t[5];                                            /* what the car did last, how urgent, and who may do when: take, borrow, end a loan */
  if (!unit->terms || !is.screen || is.owner != OWNER_CAR) return 1;
  if (!peek(is.screen + unit->terms, t, sizeof t)) return 0;
  LOG("[car] the car has the screen: %u, %u, taking %u, borrowing %u, ending %u", t[0], t[1], t[2], t[3], t[4]);
  if (t[0] == TAKE && t[2] != NEVER) return 1;         /* after a refusal it is not TAKE */
  if (!poke_word(is.screen + 0x1C, OWNER_PHONE)) return 0;
  if (!car_takes()) {                                  /* all as it was, so that nothing happens when it is taken in late */
    if (word(is.screen + 0x1C) == OWNER_PHONE) poke_word(is.screen + 0x1C, OWNER_CAR);
    if (word(STATUS) == SAID_CARPLAY) poke_word(STATUS, said);
    return 0;
  }
  Sleep(500);                                          /* the phone's answer to that must not come after our question */
  if (peek(is.screen + unit->terms, t, sizeof t)) LOG("[car] the phone may take it now: %u, %u, taking %u; owner %u", t[0], t[1], t[2], word(is.screen + 0x1C));
  else return !carplay_plane;
  if (t[2] != NEVER || !carplay_plane) return 1;
  LOGE("[car] it still may not: something came in between, the camera for one, and is not noted any more. Not asked again without a tap");
  return 0;
}

/* As the screen is already noted as the phone's, DiPO.exe asks the phone but does not ask the menu to switch to its own CarPlay page,
 * which would end this one. Then its note of what the menu said is put back, so that the menu's next word counts as news. */
static int take(void)                                  /* 0: it failed. 1, and nothing taken: the menu has said something else, and worker() begins anew */
{
  static const u8 yes = 1;
  said = is.status; quicker = 0;
  if (word(STATUS) != said) return 1;                  /* that was up to 250 ms old. let_go() writes there, and the camera's word must not be lost */
  int may = let_go();
  if (ending || word(STATUS) != said) return 1;        /* the menu has said something since: worker() begins anew */
  if (!may) return quicker;
  LOG("[car] asking the phone for its screen; the menu said %u", said);
  log_sync();
  if (!is.screen || !poke_word(is.screen + 0x1C, OWNER_PHONE)) return 0;
  if (!poke_word(ASK_KIND, 0) || !poke(ASK_NOT, &no, 1) || !poke(ASK, &yes, 1) || !say(SAID_CARPLAY)) { poke(ASK, &no, 1); if (word(is.screen + 0x1C) == OWNER_PHONE) poke_word(is.screen + 0x1C, is.owner); return quicker; }
  taken = 1;
  u32 in = wait_status(SAID_CARPLAY, said);
  if (in == NOT_TAKEN_IN) return 0;
  if (carplay_plane && in == SAID_CARPLAY && word(is.screen + 0x1C) == 1) in = SAID_CAMERA;      /* both came at once, and the car has borrowed the screen. A call does too, and is waited for in the same way */
  if (in != SAID_CARPLAY) { taken = 0; return 1; }      /* the menu was faster: the car has the screen */
  poke_word(STATUS, said);
  is.status = said;
  return 1;
}

static void give_back(void)
{
  if (!taken) return;
  taken = 0;
  is.status = word(STATUS); is.owner = word(is.screen + 0x1C);
  LOG("[car] giving the screen back; the menu said %u, owner %u", is.status, is.owner);
  if (is.status != said) return;                       /* the menu has done it */
  poke(ASK, &no, 1);                                   /* if it has not asked yet, it must not: the phone's answer would bring up the unit's own CarPlay */
  if (is.owner >= unit->phone) car_takes();
}

/* ---- the ring. A record is its length, the data, and zeros up to a multiple of 4; it goes on at the start of the data where it does not
 * fit. Each picture is two records: 8 bytes of time, then H.264. The writer moves `put` on after the length and after the data. */
#define RING 0x70800u
typedef struct { u32 magic, put, got, used, readers, stop; u8 data[RING]; } ring_map;      /* stop: the reader is to end, once it is empty */
static volatile ring_map *ring;
static HANDLE ring_lock, ring_event;
static u8 *picture;
static u32 at, seen, was_behind;                       /* where we are; `put` a round ago: what is before it has surely arrived in memory */
static u32 first_seen, got_before, got_moved;
static int begun, need_key, lost;
static struct { u32 pictures, bytes, keys, most, freed; } count;
static u32 came;                                       /* when the last picture did */

/* The unit's player is set up for 748 x 480 and its decoder fails with anything larger. So larger pictures are taken out before it sees them,
 * and it goes on waiting for its first one, as it does while nothing moves on the phone. Of the threads that wait for the ring's event only the
 * most urgent one is woken: this one. Two signals are not for it and are given back: "stop", for which the player is waited for, and pictures of
 * the unit's own size. read_ring() finds the pictures all the same, as it goes by `put` only. This runs from an iPhone's connection on, as the
 * unit's own CarPlay page may be the one that asks for the pictures. */
static struct { u32 hidden, slipped; } gate;

static int first_is_large(void)                        /* at `got`: 8 bytes of time with their length, a picture's length, its first unit's length, that unit */
{
  u8 b[64];
  h264_sps s;
  for (u32 i = 0; i < sizeof b; i++) b[i] = ring->data[(ring->got + 16 + i) % RING];
  u32 n = (u32)b[0] << 24 | b[1] << 16 | b[2] << 8 | b[3];
  return h264_read_sps(&s, b + 4, n < 60 ? n : 60) && (s.width > (int)unit_size[0] || s.height > (int)unit_size[1]);
}

static DWORD guard(void *unused)
{
  u32 left = 0;                                        /* where `got` was put last */
  (void)unused;
  touch_stack(2);
  for (;;) {
    if (player_gets == ALL) { Sleep(20); continue; }
    DWORD r = WaitForSingleObject(ring_event, 100);
    if (r && r != 258) { LOGE("[ring] its event cannot be waited for: %x", r); player_gets = ALL; continue; }
    r = WaitForSingleObject(ring_lock, 1000);
    if (r && r != 0x80) continue;                      /* 0x80: ours, though another program ended with it */
    if (ring->used) {
      if (player_gets == FIRST) player_gets = !ring->stop && first_is_large() ? NONE : ALL;
      if (player_gets == NONE && ring->got != left) gate.slipped++;
      if (player_gets == NONE && *(volatile u32 *)(ring->data + ring->got % RING) == 8) { ring->got = ring->put; ring->used = 0; gate.hidden++; }
    }
    left = ring->got;
    int others = ring->used || ring->stop;
    if (others) SetEvent(ring_event);
    ReleaseMutex(ring_lock);
    if (others) Sleep(10);                             /* so that it is the other one that waits now */
  }
  return 0;
}

static int open_ring(void)
{
  if (!ring) {
    volatile ring_map *r = shared(L"DIPOQUEUEMEM");
    if (!r) return 0;
    if (r->magic != 0x11435612) { LOGE("[ring] another form: %x", r->magic); return 0; }
    ring_lock = CreateMutexW(0, 0, L"DIPOQUEUELOCK"); ring_event = CreateEventW(0, 0, 0, L"DIPOQUEUEEVENT");
    if (!(picture = ihu_alloc(RING)) || !ring_lock || !ring_event) return 0;
    ring = r;
    if (thread_start("guard", guard, 0, 0, 100)) guarded = &r->used;
  }
  at = seen = ring->put; was_behind = 0;
  got_before = ring->got; got_moved = GetTickCount();
  begun = 0; first_seen = 0; need_key = 1; lost = 0;
  LOG("[ring] open: put %u, got %u, used %u, %u open it", ring->put, ring->got, ring->used, ring->readers);
  return 1;
}

/* The phone sends each unit with its length in front, 4 bytes, the highest first. The decoder wants start codes, which are as long. */
void set_start_codes(u8 *p, u32 n)
{
  static const u8 code[4] = { 0, 0, 0, 1 };
  u32 i, k;
#define UNIT_BYTES (k = (u32)p[i] << 24 | p[i + 1] << 16 | p[i + 2] << 8 | p[i + 3])
  for (i = 0; n - i > 4 && UNIT_BYTES && k <= n - i - 4; i += 4 + k) ;
  if (i != n) return;                                  /* those are no lengths */
  for (i = 0; i < n; i += 4 + k) { UNIT_BYTES; memcpy(p + i, code, 4); }
}

static int sent_as(void) { return stream_is.height > FULL_H ? AS_FINE : stream_is.height == FULL_H && graph30_rate == 60 ? AS_SMOOTH : AS_USUAL; }      /* what the connected iPhone was asked for */
static void show_picture(u32 n, u32 now)
{
  static int odd;
  h264_info i;
  set_start_codes(picture, n);
  h264_look(&i, picture, n);
  if (!i.starts || i.bad) { if (odd++ < 5) { char h[80]; LOGE("[ring] %u bytes that are no H.264: %s", n, hex_text(h, sizeof h, picture, n, 16)); } return; }
  count.pictures++; count.bytes += n; came = now;
  if (n > count.most) count.most = n;
  if (carplay_plane && is.status == SAID_CAMERA) return;      /* no filters are opened beside the camera: it has the same video surface */
  if (i.sps) {
    h264_sps s;
    char h[200];
    LOG("[ring] settings in %u bytes, units %x: %s", n, i.types, hex_text(h, sizeof h, i.sps, i.sps_bytes, 40));
    if (!h264_read_sps(&s, i.sps, i.sps_bytes) || s.width > SHARP_W || s.height > SHARP_H) { LOGE("[ring] a picture of %dx%d cannot be shown", s.width, s.height); return; }
    if (s.width != stream_is.width || s.height != stream_is.height || !carplay_w) {
      stream_is = s;
      LOG("[ring] the phone sends %dx%d, profile %d, level %d", s.width, s.height, s.profile, s.level);
      int fine = s.width > FULL_W || s.height > FULL_H;
      u32 v[6];                                        /* the settings are the connected iPhone's if they have its size; else, as when the app was opened anew, it was asked for what is chosen */
      int its = is.settings && peek(is.settings, v, sizeof v) && v[0] == (u32)s.width && v[1] == (u32)s.height;
      graph30_rate = (its ? v[5] == 60 : s.height == FULL_H && picture_as == AS_SMOOTH) ? 60 : 30;
      if (carplay_plane && (s.height > FINE_H || not_as >> sent_as() & 1)) { LOG("[ring] the unit's own filters do not take that: the processor does it until the iPhone is connected again"); carplay_plane = 0; }
      int block = carplay_plane ? 0 : 15;              /* whole blocks, of which the last ones are cut off. The unit's filters are told the size as it is */
      video_start((s.width + block) & ~block, (s.height + block) & ~block, 0, 0, s.width, s.height);
      int w = fine ? FULL_W : s.width, h = fine ? FULL_H : s.height;      /* all finer ones have the shape of the place */
      carplay_x = FULL_X + (FULL_W - w) / 2; carplay_y = FULL_Y + (FULL_H - h) / 2; carplay_h = h; carplay_w = w;
    }
    need_key = 0;
  }
  if (i.types & 1 << 5) count.keys++;
  if (need_key) return;                                /* nothing to begin with yet */
  video_push(picture, n, now, i.body == ~0u);          /* settings alone go in front of the next picture */
}

static void read_ring(u32 now)
{
  u32 end = seen, behind = (ring->put - at + RING) % RING;
  seen = ring->put;
  __sync_synchronize();
  if (behind < was_behind) { LOGE("[ring] overtaken by the writer"); at = seen; was_behind = 0; lost = 1; return; }
  if (ring->got != got_before || !ring->used) { got_before = ring->got; got_moved = now; if (first_seen) begun = 1; }
  if (!begun) {                                        /* the unit's player goes first: it gets its decoder before we ask for one */
    was_behind = behind;
    if (behind && !first_seen) { first_seen = now; got_moved = now; LOG("[ring] something comes"); }
    if (!first_seen || now - first_seen < 2000) return;
    LOG("[ring] the unit's player has taken nothing for two seconds");
    begun = 1;
  }
  while (video_room() > 1) {
    if (at == RING && end != RING) at = 0;
    if (at == end || at + 4 == end) break;             /* nothing, or only its length */
    u32 n = *(volatile u32 *)(ring->data + at), from = at + 4, part = RING - from;
    if (!n || n > RING - 8) { LOGE("[ring] a length of %x at %u", n, at); at = seen; lost = 1; break; }
    if (n < part) part = n;
    copy_fast(picture, (const void *)(ring->data + from), part);
    copy_fast(picture + part, (const void *)ring->data, n - part);
    u32 next = part < n ? ((n + 3) & ~3u) - part : from + ((n + 3) & ~3u);
    if ((ring->put - at + RING) % RING < behind) { LOGE("[ring] overtaken by the writer while reading"); at = ring->put; lost = 1; break; }
    behind = (ring->put - next + RING) % RING;
    at = next;
    if (n != 8) show_picture(n, now);
  }
  was_behind = (ring->put - at + RING) % RING;
  if (ring->used > RING / 2 && now - got_moved > (carplay_plane && (count.freed || graph30_alone()) ? 100u : 1000u) && was_behind < RING / 4 && !WaitForSingleObject(ring_lock, 20)) {
    ring->got = ring->put; ring->used = 0;             /* the unit's player does not read: the writer would wait for it, half a second for each picture */
    SetEvent(ring_event);
    ReleaseMutex(ring_lock);
    if (!count.freed++) LOG("[ring] the unit's player does not read any more: the ring is emptied for it");
    got_moved = now;
  }
}

static u32 free_memory(void)                           /* in MB, of the whole unit */
{
  static void (*status)(u32 *);
  u32 m[8] = { sizeof m };
  if (!status) status = dll_function(dll_load("coredll.dll"), "GlobalMemoryStatus");
  if (status) status(m);
  return m[3] >> 20;
}

/* ---- the full size is set as soon as the unit has started the app, as the iPhone connects at about the same time. data\\full-try is there for
 * the first minute of that: if a start finds it, the last one ended badly, and this one leaves the size alone. ---- */
enum { SETTLE_MS = 60000 };
static u32 trying;                                     /* since when; 0: not */
static const wchar_t *kept(const wchar_t *name) { static wchar_t w[2][300]; static int i; i ^= 1; wsprintfW(w[i], L"%s%s", g_data, name); return w[i]; }
static int there(const wchar_t *name) { return GetFileAttributesW(kept(name)) != 0xFFFFFFFFu; }
static int leave_mark(const wchar_t *name)
{
  HANDLE h = CreateFileW(kept(name), GENERIC_WRITE, 0, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
  if (h == INVALID_HANDLE_VALUE) { LOGE("[car] %S cannot be written, error %u", name, GetLastError()); return 0; }
  CloseHandle(h);
  return 1;
}
static void first_size(void)
{
  if (there(L"full-try")) { LOG("[car] the last start ended within a minute, so the size is left alone this time"); DeleteFileW(kept(L"full-try")); return; }
  if (!leave_mark(L"full-try")) return;
  trying = GetTickCount() | 1;                         /* perhaps one ahead of the clock */
  new_size = 1;
}

static void put_back(void)                             /* the app ends: the unit gets its own size */
{
  u32 t[4];
  int size = carplay_size;
  if (!size && !unit->dll) return;
  new_size = 0;                                        /* look() would still fulfil a wish */
  if (!look()) return;
  if (is.told && (!unit->dll || (peek(is.told + 0x18, t, sizeof t) && size_in(t, 4) > 0))) set_told(0);      /* a 3.0 tells the next iPhone so even if none is there now */
  if (size && is.settings) set_settings(unit_size);
  log_sync();
}

/* ---- the picture's place on the video plane, which has to be known before the first picture can come: from the page's thread, when the app's place
 * changes, and from ours, when the picture's does ---- */
static lock placing;
static void place_plane(void)
{
  static int x, y, w, h;
  if (!carplay_plane) return;
  lock_in(&placing);
  int to_w = full && carplay_live > 0 && !ending ? carplay_w : 0, to_h = to_w ? carplay_h : 0, to_x = to_w ? carplay_x : 0, to_y = to_w ? carplay_y : 0;
  if (to_x != x || to_y != y || to_w != w || to_h != h) graph30_place(x = to_x, y = to_y, w = to_w, h = to_h);
  lock_out(&placing);
}
static void picture_away(void) { carplay_w = 0; place_plane(); video_stop(); }      /* its place first: filters that are just opening would still put it up */
static void by_processor(int its_size)                 /* the unit's own filters cannot show it: from now on the program decodes it itself. its_size 0: whatever was asked for */
{
  int as = its_size ? sent_as() : AS_USUAL;
  LOGE("[car] the unit's own decoder cannot be used: the processor does it until the %s", as ? "iPhone is connected again, and gets the usual picture then" : "app is opened again");
  if (as) not_as |= 1 << as; else no_plane = 1;
  picture_away(); carplay_plane = 0; video_failed = 0;
  if (carplay_size == 1 || carplay_size == 2) new_size = 1;      /* the next iPhone is told what the processor manages */
  give_back(); carplay_live = LIVE_ASKED;
}
static u32 on_screen(void) { return carplay_plane ? video_pictures : screen_drawn; }      /* how many pictures have been: the video plane draws by itself */

/* ---- the thread that does all this ---- */
static void end_live(int how)
{
  LOG("[car] end (%d): %u pictures, %u key pictures, %u kB, the largest %u bytes, emptied %u times; decoded %u, drawn %u", how, count.pictures, count.keys, count.bytes >> 10, count.most, count.freed, video_pictures, on_screen());
  if (gate.hidden) LOG("[ring] the unit's player: %u pictures kept from it, %u times it was faster", gate.hidden, gate.slipped);
  gate.hidden = gate.slipped = 0;
  lent_end();
  give_back();
  if (area_was[2]) place_touches(area_was);
  picture_away();
  memset(&stream_is, 0, sizeof stream_is); memset(&count, 0, sizeof count);
  carplay_live = how;
}

static DWORD worker(void *unused)
{
  enum { SILENT_MS = 3000, FIRST_PICTURE_MS = 8000, OPENING_MOST_MS = 30000, COVERED_MOST_MS = 60000 };      /* pictures come and none is decoded; by the unit's filters longer for the first one, as graph30.c gives a silent decoder up itself; and joining them is waited for */
  u32 asked_at = 0, covered_at = 0, looked = 0, listed = 0, changed = 0, since = 0, tries = 0, decoded = 0, decoded_at = 0, given = 0, reported = 0;
  int ready = 0, state = 0;
  (void)unused;
  touch_stack(8);
  for (;; Sleep(ready ? 4 : 100)) {
    u32 now = GetTickCount();
    if (trying && (ending || (int)(now - trying) > SETTLE_MS)) { trying = 0; DeleteFileW(kept(L"full-try")); }
    if (ending) {                                      /* the unit's own CarPlay page comes next, perhaps: it needs the unit's size */
      if (ready) put_back();
      if (state) end_live(LIVE_NO);                    /* before the program may end: a call to DiPO.exe that is left half done stops it for good */
      ending = 2;
      return 0;
    }
    if (ready && now - listed > 2000) { listed = now; programs(); }
    int go = wanted && full;
    if (state && carplay_plane) { video_beat(); place_plane(); }
    if (now - looked >= (state || !ready ? 40u : 250u)) {
      looked = now;
      graph30_tidy();                                  /* nothing, unless a picture had to be left on the display */
      static u32 searched;
      if (!ready) {
        if (searched && now - searched < 2000) continue;
        searched = now | 1;
        if (carplay_link < 0 || !(dipo_id = programs())) continue;
        dipo = open_process(0, 0, dipo_id);
        if (!dipo) dipo = open_process(0x1F0FFF, 0, dipo_id);
        LOG("[car] DiPO.exe is process %x, handle %x, error %u", dipo_id, (u32)dipo, dipo ? 0 : GetLastError());
        carplay_link = dipo ? known() : LINK_CLOSED;
        ready = carplay_link > 0;
        carplay_choice = ready && unit->dll;
        if (carplay_choice && !graph30_check()) no_plane = 1;
        continue;
      }
      if (!look()) {
        LOGE("[car] DiPO.exe has ended");
        calls = 0; taken = 0; lent = 0; ready = 0; area_was[2] = 0; player_gets = ALL; carplay_link = LINK_NONE; carplay_size = 0;      /* its handle stays open: the other thread may be using it */
        if (state) { state = 0; end_live(LIVE_NO); }
        continue;
      }
      if (state && lent_look()) { changed = GetTickCount(); continue; }
    }
    if (!ready) continue;
    static int opened;
    if (!opened && carplay_link == LINK_PHONE) { opened = 1; open_ring(); }
    if (!state) {
      if (!go) { if (carplay_live > 0) carplay_live = LIVE_NO; continue; }
      if (carplay_link != LINK_PHONE) continue;
      LOG("[car] CarPlay is to be shown; size %d", carplay_size);
      tries = 0; changed = now - 1000; covered_at = now; taken = 0;
      carplay_plane = hardware(); video_failed = 0;
      LOG("[car] the pictures are decoded by %s", carplay_plane ? "the unit's own filters, which show them too" : unit->dll ? "the processor" : "the unit's decoder");
      carplay_live = LIVE_ASKED;
      if (!open_ring()) { wanted = 0; end_live(LIVE_NO_RING); continue; }
      state = 1;
    }
    if (!go || carplay_link != LINK_PHONE) { LOG("[car] %s", !wanted ? "stopped" : !full ? "not in full view any more" : "the iPhone is gone"); state = 0; end_live(LIVE_NO); continue; }

    if (taken && is.status != said) {                  /* the menu shows something else: a call, the camera, a message. It has taken the screen back itself */
      LOG("[car] the menu now says %u, it said %u", is.status, said);
      taken = 0; tries = 0; changed = now;
      if (carplay_plane) { picture_away(); need_key = 1; carplay_live = LIVE_ASKED; }      /* the picture is away before the camera comes, and new filters are made for it afterwards */
    }
    int covered = carplay_plane && graph30_covered();  /* the camera, though the menu may say nothing of it: nothing is asked of the phone or the menu meanwhile */
    if (!covered || is.status == SAID_CAMERA || is.status == SAID_CALL) covered_at = now;
    else if (now - covered_at > COVERED_MOST_MS) { by_processor(0); tries = 0; covered = 0; changed = now; continue; }
    if (covered) changed = now;
    /* if the menu said "CarPlay" last and this page is there all the same for three seconds, that is out of date */
    if (!taken && (is.status == SAID_MEDIA || is.status == SAID_OTHER ? now - changed > 500 : is.status == SAID_CARPLAY && now - changed > 3000)) {
      if (tries >= 3 && carplay_plane && count.pictures) { by_processor(1); tries = 0; changed = now; continue; }      /* the iPhone did send some */
      if (tries++ >= 3 || !take()) { LOGE("[car] given up after %u tries", tries); int how = tries > 3 ? LIVE_NO_PICTURE : LIVE_NO_ANSWER; wanted = 0; state = 0; end_live(how); continue; }
      if (!taken) { tries = 0; looked = 0; changed = GetTickCount(); continue; }      /* the menu spoke meanwhile. That was no try, and its word is looked at first */
      since = decoded_at = asked_at = GetTickCount(); decoded = video_pictures; need_key = 1; lost = 0; given = count.pictures;
      continue;
    }
    if (is.status == SAID_CAMERA || is.status == SAID_CALL) changed = now;      /* half a second after it ends */
    read_ring(now);
    if (!taken) continue;
    if (covered) { since = decoded_at = now; decoded = video_pictures; given = count.pictures; continue; }
    if (carplay_plane && video_opening && now - asked_at < OPENING_MOST_MS) { since = decoded_at = now; given = count.pictures; }
    if (looked == now) watch_stream(now - since);

    if (video_pictures != decoded) { decoded = video_pictures; decoded_at = now; given = count.pictures; carplay_live = LIVE_YES; if (now - since > (unit->dll ? 5000u : 20000u)) tries = 0; }      /* a 3.0 may be too slow for a while, and is not given up for that */
    if (carplay_w) {
      const u32 a[4] = { (u32)carplay_x, (u32)carplay_y, (u32)carplay_w, (u32)carplay_h };
      if (looked == now) { place_touches(a); if (is.input && !word(is.input + 0x38)) poke_word(is.input + 0x38, 1); }
    }
    if (now - reported > (now - since < 20000 ? 1000u : 10000u)) {
      reported = now;
      LOGD("[ring] %u pictures, %u kB, the largest %u; decoded %u, drawn %u; used %u, %u kept from the unit's player; %u MB free", count.pictures, count.bytes >> 10, count.most, video_pictures, on_screen(), ring->used, gate.hidden, free_memory());
    }
    if (video_failed && carplay_plane) {
      by_processor(1); tries = 0; changed = now;
      continue;
    }
    if (video_failed) { wanted = 0; state = 0; end_live(LIVE_NO_DECODER); continue; }
    if (is.owner == OWNER_CAR && decoded_at != since && now - since > 1500) { LOG("[car] the phone has given the screen back"); wanted = 0; state = 0; end_live(LIVE_NO); continue; }
    /* it begins anew where a key picture is needed: the phone sends one only at the start */
    const char *why = lost ? "a piece is missing" : decoded_at != since && !is.stream && is.owner == OWNER_PHONE ? "the stream has ended, though nobody else wants the screen" : decoded_at == since && now - since > 12000 ? "no picture came" : video_broken && carplay_w && now - decoded_at > (tries > 1 ? 3000u : 300u) ? "a picture was broken"
      : carplay_plane && carplay_w && graph30_wants_key() && now - decoded_at > (tries > 1 ? 3000u : 300u) ? "the decoder waits for a whole picture"
      : count.pictures - given > 20 && now - decoded_at > (carplay_plane && decoded_at == since ? FIRST_PICTURE_MS : SILENT_MS) ? "pictures come, but none can be decoded" : 0;
    if (why) {
      LOGE("[car] once more: %s; the last picture came %u ms ago, %u MB free", why, now - came, free_memory());
      picture_away();                                  /* what still waits for the decoder is of the old stream */
      give_back(); changed = now; carplay_live = LIVE_ASKED;
    }
  }
  return 0;
}

/* ---- fingers. DiPO.exe gets all touches itself, keeps the last 60 of them, and passes on those of one finger: which, the menu tells it, by the
 * number of the finger and the time from when it counts. We take both from what it keeps. ---- */
typedef struct { u32 finger, time, down, x, y; } touch;

/* IPILib needs its one IPI_ExternalInterface in the process and does not look whether it is there; without it the program ends at the first tap. */
static int (*finger_call(void))(BYTE, const u32 *, u32)
{
  static u32 room[512];                                /* 0x600 bytes are enough for it */
  HANDLE ipi = dll_load("IPILib.dll");
  void *(*have)(void) = dll_function(ipi, "?GetInstance@IPI_ExternalInterface@@KAPAV1@XZ");
  void (*make)(void *) = dll_function(ipi, "??_FIPI_ExternalInterface@@QAAXXZ");
  int (*name)(BYTE, const u32 *, u32) = dll_function(ipi, "?NotifyTouchEvent@IPI_DiPO@@SA?AW4IPI_RESULT@@EPAKK@Z");
  if (!have || !make || !name) return 0;
  log_sync();
  if (!have()) make(room);
  LOG("[touch] IPILib's object: %x", (u32)have());
  return have() ? name : 0;
}

/* The times are the lowest 16 bits of the unit's clock and begin anew every 65.5 seconds: here they are made whole. Compared as they
 * are, no touch arrives any more after that. */
static u32 whole(u32 time) { u32 now = GetTickCount() + 1000; return now - (u16)(now - time); }
static int apart(u32 a, u32 b) { int d = (int)(a - b); return d < 0 ? -d : d; }

/* A touch is passed on when the page says that it was pressed. The unit does not tell the page of every swipe, so one that begins on the
 * picture is passed on without that; a tap is not, as it may be meant for something of the unit's over the picture. */
static DWORD fingers(void *unused)
{
  static touch t[64];
  int (*name_finger)(BYTE, const u32 *, u32) = 0;
  int done = 0, waits = 0, named = 0, tried = 0;
  u32 before = 0, named_at = 0;
  (void)unused;
  touch_stack(4);
  for (;; Sleep(carplay_live == LIVE_YES ? 8 : 200)) {
    u32 k[4] = { 0 }, thread, now = GetTickCount();
    int n = 0, i, from = -1;
    if (carplay_live == LIVE_YES && !tried++) name_finger = finger_call();
    if (carplay_live != LIVE_YES || !name_finger) { waits = 0; done = presses; continue; }
    int pressed = done != presses;
    thread = word(is.input + 8);
    if (thread && peek(thread + 0x100, k, 16) && !k[0]) {
      n = (int)(k[3] - k[2]) / (int)sizeof(touch);
      if (n < 1 || n > 64 || !peek(k[2], t, (u32)n * sizeof(touch))) n = 0;
    }
    if (k[0]) { done = presses; waits = 0; continue; } /* one is being passed on, and all further ones of that number */
    for (i = n - 1; i >= 0 && t[i].finger == t[n - 1].finger && (!before || (int)(whole(t[i].time) - before) > 0); i--) {
      if (t[i].down) from = i; else if (from >= 0) break;      /* the touch before, of the same number */
    }
    if (from >= 0 && (int)(now - whole(t[from].time)) > 1500) from = -1;      /* an old one, that was not for the picture */
    int swipe = 0;
    if (from >= 0 && !pressed && now - named_at > 100) {       /* until then DiPO.exe may still have what was just passed on */
      const touch *f = &t[from];
      for (i = from + 1; i < n; i++) if (t[i].down && apart(t[i].x, f->x) + apart(t[i].y, f->y) > 24) swipe = 1;
      /* what is outside the picture is kept as "up, in its corner": this one came in from there */
      if (from && !f[-1].down && f[-1].x == (u32)carplay_x && f[-1].y == (u32)carplay_y && whole(f->time) - whole(f[-1].time) < 60) swipe = 0;
    }
    if (from < 0 || (!pressed && !swipe)) {
      if (pressed && ++waits > 50) {
        LOGD("[touch] a press that DiPO.exe does not have; %d kept, the last one %u ms ago, clock %u", n, n ? now - whole(t[n - 1].time) : 0, now);
        done = presses; waits = 0;
      }
      continue;
    }
    before = whole(t[n - 1].time); named_at = now; done = presses; waits = 0;
    if (!named++) log_sync();
    /* shortcut: of a touch during which the 16 bits begin anew, what came after that and before this call is left out; matters once in thousands */
    int e = name_finger(1, &t[from].finger, t[from].time);
    LOGD("[touch] finger %u from %u at %u,%u: %d; %d kept%s", t[from].finger, t[from].time, t[from].x, t[from].y, e, n, swipe ? "; a swipe that the page was not told of" : "");
  }
  return 0;
}

void carplay_start(void) { lock_init(&placing); first_size(); thread_start("carplay", worker, 0, 128 * 1024, 249); thread_start("fingers", fingers, 0, 0, 249); }
void carplay_resize(void) { new_size = 1; }
void carplay_show(int on) { if (on && carplay_live < 0) carplay_live = LIVE_NO; wanted = on; }
void carplay_full(int on) { full = on; place_plane(); }
void carplay_press(void) { presses++; }
void carplay_end(void)
{
  ending = 1;
  place_plane();                                       /* the picture goes at once */
  for (int i = 0; i < 550 && ending != 2; i++) Sleep(20);      /* DiPO.exe can take five seconds, twice */
  video_closed();
}
