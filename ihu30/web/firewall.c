/* firewall.c - leave for the browser's connections: rules for the Windows Filtering Platform of Windows CE 7 (fwpuclnt.dll).
 * What a car accepts: a hard permit (flag 8), or the unit's own block wins, and a session that stays
 * open, as its rules end with it, so with this program. */
#include <ihu/ihu.h>
#include <stddef.h>
#include "../view/util.h"

/* Microsoft's fwpmtypes.h, in 32 bits; "any": not used here */
typedef struct { u32 a; u16 b, c; u8 d[8]; } guid;
typedef struct { u32 type; const void *value; } value;  /* 1: a byte, 2: 16 bits, 4: where 64 bits are */
typedef struct { guid key; const wchar_t *name, *text; u32 flags, any[8]; } session;
typedef struct { guid key; const wchar_t *name, *text; u32 flags, any[3]; u16 weight, any2; } sublayer;
typedef struct { guid field; u32 match; value is; } condition;
typedef struct { guid key; const wchar_t *name, *text; u32 flags, any[3]; guid layer, sublayer; value weight; u32 count; const condition *conditions; u32 action, any2[15]; } filter;
_Static_assert(sizeof(condition) == 28 && offsetof(filter, layer) == 40 && offsetof(filter, weight) == 72 && offsetof(filter, action) == 88 && sizeof(filter) == 152, "as in fwpmtypes.h");
_Static_assert(sizeof(session) >= 48 && sizeof(sublayer) == 44, "as in fwpmtypes.h");

static const guid CONNECT_V4 = { 0xc38d57d1, 0x05a7, 0x4c33, { 0x90, 0x4f, 0x7f, 0xbc, 0xee, 0xe6, 0x0e, 0x82 } };
static const guid PROTOCOL = { 0x3971ef2b, 0x623e, 0x4f9a, { 0x8c, 0xb1, 0x6e, 0x79, 0xb8, 0x06, 0xb9, 0xa7 } };
static const guid REMOTE_PORT = { 0xc35a604d, 0xd22b, 0x4e1a, { 0x91, 0xb4, 0x68, 0xf6, 0x74, 0xee, 0x67, 0x4b } };
static guid ours = { 0x87fa91d3, 0x85e2, 0x4cc0, { 0xa2, 0x6f, 0x37, 0x4a, 0x67, 0xd1, 0x30, 0x53 } };
enum { DYNAMIC = 1, HARD = 8, PERMIT = 0x1002, TCP = 6, UDP = 17 };

static HANDLE engine;

/* what the browser needs, out to a site. Returns 0: the rules are in force, else the first error */
int firewall_open(void)
{
  static const u64 most = ~0ull;
  static const session ses = { .name = L"DriveView DIM", .text = L"", .flags = DYNAMIC };
  static sublayer sub = { .name = L"DriveView DIM", .text = L"", .weight = 0xFFFF };
  static const struct { u16 protocol, port; } rules[3] = { { TCP, 443 }, { TCP, 80 }, { UDP, 53 } };
  u32 now = GetTickCount();
  ours.b = (u16)now; ours.c = (u16)(now >> 16);      /* another one each time: the same twice is refused */
  sub.key = ours;
  HANDLE dll = LoadLibraryW(L"fwpuclnt.dll");
  DWORD (*open)(const wchar_t *, DWORD, void *, const session *, HANDLE *) = dll ? GetProcAddressW(dll, L"FwpmEngineOpen0") : 0;
  DWORD (*add_sublayer)(HANDLE, const sublayer *, void *) = dll ? GetProcAddressW(dll, L"FwpmSubLayerAdd0") : 0;
  DWORD (*add_filter)(HANDLE, const filter *, void *, u64 *) = dll ? GetProcAddressW(dll, L"FwpmFilterAdd0") : 0;
  if (!open || !add_sublayer || !add_filter) return -1;
  int e = (int)open(0, 10, 0, &ses, &engine);
  if (e) { engine = 0; return e; }
  e = (int)add_sublayer(engine, &sub, 0);
  if (e) return e;
  for (int i = 0; i < 3; i++) {
    u64 id;
    condition both[2] = { { PROTOCOL, 0, { 1, (void *)(u32)rules[i].protocol } }, { REMOTE_PORT, 0, { 2, (void *)(u32)rules[i].port } } };
    filter f = { .name = L"DriveView DIM", .text = L"", .flags = HARD, .layer = CONNECT_V4, .sublayer = ours, .weight = { 4, &most }, .count = 2, .conditions = both, .action = PERMIT };
    int bad = (int)add_filter(engine, &f, 0, &id);
    if (!e) e = bad;
  }
  return e;
}

void firewall_close(void)                              /* the rules end with their session */
{
  HANDLE dll = LoadLibraryW(L"fwpuclnt.dll");
  DWORD (*close)(HANDLE) = dll ? GetProcAddressW(dll, L"FwpmEngineClose0") : 0;
  if (close && engine) close(engine);
  engine = 0;
}
