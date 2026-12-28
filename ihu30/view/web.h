/* web.h - the memory that Lysview's window (Lysview.exe) and its browser (Web.exe) share.
 *
 * The browser is a program of its own, so that a page that ends it does not end CarPlay. It draws the page into this memory
 * and has no window; the window shows the picture, and sends back where a finger is and what is typed. */
#pragma once
#include "util.h"

#define WEB_MAP L"DriveViewDIM.Web"
enum { WEB_W = 748, WEB_MOST = 760, WEB_COMMANDS = 256, WEB_LINES = 64, WEB_LINE = 300 };
enum { WEB_ENDED = -2, WEB_FAILED, WEB_OFF, WEB_STARTING, WEB_LOADING, WEB_READY };      /* FAILED: the page did not open; ENDED: the program is gone */
enum {                                                 /* also what main.qml's command() sends */
  WEB_OPEN = 10,                                       /* 1 start the browser, 0 end it; the window's own */
  WEB_CHAR, WEB_GO,                                    /* one character of the address after the other, then: open it */
  WEB_DOWN, WEB_MOVE, WEB_UP,                          /* a finger: x << 16 | y */
  WEB_KEY,                                             /* a character for the page; 8 backspace, 13 enter */
  WEB_DO,                                              /* 0 back, 1 forward, 2 again, 3 stop, 4 up, 5 down, 6 pause what plays */
  WEB_HEIGHT                                           /* how high the page's place is */
};

#define LOAD(p) __atomic_load_n(&(p), __ATOMIC_ACQUIRE)
#define STORE(p, v) __atomic_store_n(&(p), (v), __ATOMIC_RELEASE)

typedef struct { int what, value; } web_command;
typedef struct {
  u32 owner;                                           /* window: a number for the browser it started; another one: that browser ends itself */
  u32 beat;                                            /* window: GetTickCount() at its last look */
  u32 site_asked, site_told;                           /* browser: counts up when `site` is new; window: the request it has answered */
  int site_ok;                                         /* window: whether the unit took it */
  char site[256];                                      /* the host the browser wants to reach (unit.cpp) */
  u32 put, got;                                        /* window, browser */
  web_command commands[WEB_COMMANDS];
  u32 picture, shown;                                  /* browser: the number of the newest picture, in pixels[number & 1]; window: the last one it took */
  int height[2];                                       /* of the two pictures */
  int state, progress, typing;                         /* browser: WEB_..., 0 to 100, whether the page waits for text */
  u32 text;                                            /* browser: counts up when url or title are new */
  u16 url[400], title[200];
  u32 line_put, line_got;                              /* browser, window: for the log */
  char lines[WEB_LINES][WEB_LINE];
  u32 pixels[2][WEB_W * WEB_MOST];
} web_block;
