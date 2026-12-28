/* main.cpp - Lysview's browser (Web.exe): a web page in the unit's own WebKit (Qt 5.1), without a window.
 *
 * Lysview.exe starts it with a number on its command line (view/web.h) and shows what it draws. It ends itself when that number
 * changes or Lysview.exe is gone. What it says for the log goes through the shared memory too. No address is written into the log. */
#include "qt_web.h"
extern "C" {
#include <ihu/ihu.h>
#include "../view/web.h"
int firewall_open(void);
void web_log(const char *f, ...);
void probe(const char *host, const char *what);
void text_start(void);
u8 *picture_bitmap(const u8 *from, int n, int *size);
void picture_free(void *p);
extern void *(*qt_reader)(void *, void *, const void *);
}
#define LOG(...) web_log(__VA_ARGS__)
inline void *operator new(unsigned int, void *p) { return p; }
void operator delete(void *) noexcept {}                 /* nothing here is ever freed */
void operator delete(void *, unsigned int) noexcept {}
extern const QMetaObject *const qobject_meta_import __asm__("__imp_?staticMetaObject@QObject@@2UQMetaObject@@B");

static web_block *b;
static u32 mine;
static const DWORD *stack_top;                          /* of the first thread, where WebKit runs */

/* WebKit's way to every picture its Qt is to read: new QImageReader(buffer, format). The buffer (a QBuffer) is WebKit's; a photo in it is
 * exchanged for the same as a bitmap. The array's head is QArrayData: users, size, room, where it begins */
struct array { int users, size; u32 room; int begins; };
extern "C" const array *const *buffer_data(const void *buffer) __asm__("?data@QBuffer@@QBAABVQByteArray@@XZ");
extern "C" void buffer_set(void *buffer, const u8 *from, int n) __asm__("?setData@QBuffer@@QAAXPBDH@Z");
extern "C" bool buffer_open(void *buffer, int how) __asm__("?open@QBuffer@@UAA_NV?$QFlags@W4OpenModeFlag@QIODevice@@@@@Z");
extern "C" void buffer_close(void *buffer) __asm__("?close@QBuffer@@UAAXXZ");
extern "C" void *picture_reader(void *self, void *from, const void *format)
{
  static int shown, left_out;
  const array *a = *buffer_data(from);
  const u8 *d = (const u8 *)a + a->begins;
  int n = 0, was = a->size;
  if (was > 2 && d[0] == 0xFF && d[1] == 0xD8) {
    u32 t = GetTickCount();
    u8 *b = picture_bitmap(d, was, &n);
    if (b) {
      buffer_close(from);                                /* or Qt takes nothing new */
      buffer_set(from, b, n);
      buffer_open(from, 0x21);                           /* ReadOnly, Unbuffered: as WebKit had it */
      picture_free(b);
      if (shown++ < 5) LOG("a photo of %d bytes is now a bitmap of %d, after %u ms", was, n, GetTickCount() - t);
    } else if (left_out++ < 5) LOG("a photo of %d bytes is left out", was);
  }
  else if (was > 12 && !memcmp(d, "RIFF", 4) && !memcmp(d + 8, "WEBP", 4) && left_out++ < 5) LOG("a picture is WebP, which nothing here can read");
  return qt_reader(self, from, format);
}

extern "C" void web_log(const char *f, ...)
{
  static int held;                                       /* Qt's threads and probe.c write too */
  for (int i = 0; __atomic_exchange_n(&held, 1, __ATOMIC_ACQUIRE); i++) { if (i > 100) return; Sleep(1); }
  va_list ap;
  u32 at = b->line_put;
  if (at - LOAD(b->line_got) < WEB_LINES) {
    va_start(ap, f);
    fmt_v(b->lines[at % WEB_LINES], WEB_LINE, f, ap);
    va_end(ap);
    STORE(b->line_put, at + 1);
  }
  __atomic_store_n(&held, 0, __ATOMIC_RELEASE);
}

static LONG on_crash(void **info)
{
  const DWORD *r = (const DWORD *)info[0], *c = (const DWORD *)info[1];
  static int count;
  if (count++ < 5) LOG("ERROR code %x at %x, address %x, lr %x", r[0], r[3], r[4] > 1 ? r[6] : 0, c[15]);
  if (r[0] != 0xC0000005 || c[14] >= (u32)stack_top || (u32)stack_top - c[14] > 1 << 20 || (r[3] >= 0x40000000 && r[3] < 0x40100000) || r[3] >= 0x60000000) return 0;      /* there: coredll and the system, which try addresses on purpose */
  /* WebKit is done for. Who called whom, as far as the stack tells, and then the end: the window says so, instead of a page that stands still */
  const DWORD *sp = (const DWORD *)c[14];
  u32 last = 0, found = 0;
  char t[WEB_LINE - 40];
  int n = 0;
  for (int i = 0; i < 1500 && found < 60 && sp + i < stack_top; i++) if (sp[i] >= 0x40100000 && sp[i] < 0x60000000 && sp[i] != last) {
    n += fmt(t + n, (int)sizeof t - n, " %x", last = (u32)sp[i]);
    if (++found % 20 == 0) { LOG("stack:%s", t); n = 0; }
  }
  if (n) LOG("stack:%s", t);
  for (int i = 0; i < 50 && LOAD(b->line_got) != b->line_put; i++) Sleep(10);
  TerminateProcess((HANDLE)0x42, r[0]);
  return 0;
}

static QString qs(const u16 *s) { int n = 0; while (s[n]) n++; return QString::fromWCharArray(s, n); }
static QString q(const char *s)
{
  static u16 w[1600];
  int i = 0;
  for (; s[i] && i < 1599; i++) w[i] = (u16)s[i];
  return QString::fromWCharArray(w, i);
}

/* a text of Qt's for the log: a word with a dot, slash or colon inside may be an address and is left out, but for a DLL's name */
static const char *plain(const QString &s, char *out, int cap)
{
  const u16 *w = s.utf16();
  int n = 0;
  while (*w && n < cap - 5) {
    int first = n, hide = 0;
    for (; *w && *w != ' ' && *w != '\n'; w++) {
      if ((*w == '.' || *w == '/' || *w == ':' || *w > 126) && w[1] && w[1] != ' ' && w[1] != '\n') hide = 1;
      if (n < cap - 5) out[n++] = *w >= 32 && *w < 127 ? (char)*w : '?';
    }
    if (hide && !(n - first > 4 && (out[n - 1] | 32) == 'l' && (out[n - 2] | 32) == 'l' && (out[n - 3] | 32) == 'd' && out[n - 4] == '.')) { n = first; out[n++] = '('; out[n++] = '-'; out[n++] = ')'; }
    if (*w) { w++; out[n++] = ' '; }
  }
  out[n] = 0;
  return out;
}

static void on_qt_message(QtMsgType type, const QMessageLogContext &, const QString &text)
{
  static int n;
  char t[200];
  if (type >= QtWarningMsg && n++ < 40) LOG("Qt says (%d): %s", (int)type, plain(text, t, sizeof t));
}

/* Mozilla's list of who may vouch for a site. Read here and handed over as bytes: given the path, a car's Qt took nothing from it.
 * The names are looked up at run time, as a name that a unit does not have would keep the whole program from starting. */
static int certificates(const wchar_t *path)
{
  struct list { int ref, alloc, begin, end; } *l = 0;
  typedef void *(*bytes_fn)(void *, const char *, int);
  typedef void *(*from_fn)(void *, const void *, int);
  typedef void (*add_fn)(const void *);
  HANDLE core = LoadLibraryW(L"Qt5Core.dll"), net = LoadLibraryW(L"Qt5Network.dll");
  bytes_fn bytes = core ? (bytes_fn)GetProcAddressW(core, L"??0QByteArray@@QAA@PBDH@Z") : 0;
  from_fn from = net ? (from_fn)GetProcAddressW(net, L"?fromData@QSslCertificate@@SA?AV?$QList@VQSslCertificate@@@@ABVQByteArray@@W4EncodingFormat@QSsl@@@Z") : 0;
  add_fn add = net ? (add_fn)GetProcAddressW(net, L"?addDefaultCaCertificates@QSslSocket@@SAXABV?$QList@VQSslCertificate@@@@@Z") : 0;
  HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
  DWORD size = f == INVALID_HANDLE_VALUE ? 0 : GetFileSize(f, 0), got = 0;
  void *array = 0;
  if (f == INVALID_HANDLE_VALUE) LOG("ERROR the certificates cannot be opened, error %u", GetLastError());
  else {
    char *text = size && size < 0x200000 ? (char *)ihu_alloc(size) : 0;
    if (text && ReadFile(f, text, size, &got, 0) && got == size && bytes && from && add) { bytes(&array, text, (int)size); from(&l, &array, QSsl::Pem); }
    CloseHandle(f);
  }
  int n = l ? l->end - l->begin : 0;
  if (n > 0) add(&l);
  else LOG("ERROR no certificates: %u of %u bytes, %d %d %d", got, size, !!bytes, !!from, !!add);
  return n;
}

/* ---- the page: nothing in it may open a window of its own, as nobody would see it and all would wait for it ---- */
class Page : public QWebPage {
public:
  Page() : QWebPage(0) {}
  bool supportsExtension(Extension) const override { return false; }
  bool shouldInterruptJavaScript() override { LOG("a script took too long and was stopped"); return true; }
protected:
  QWebPage *createWindow(WebWindowType) override { return this; }      /* a new window opens here */
  QString chooseFile(QWebFrame *, const QString &) override { return q(""); }
  void javaScriptAlert(QWebFrame *, const QString &) override {}
  bool javaScriptConfirm(QWebFrame *, const QString &) override { return true; }
  bool javaScriptPrompt(QWebFrame *, const QString &, const QString &, QString *) override { return false; }
  void javaScriptConsoleMessage(const QString &, int, const QString &) override {}
};

/* ---- what moc would write for a class with six slots ---- */
static const struct { QByteArrayData data[8]; char chars[64]; } strings = {
  {
    { -1, 3, 0, 8 * 16 - 0 * 16 + 0 },                   /* "Web" */
    { -1, 7, 0, 8 * 16 - 1 * 16 + 4 },                   /* "onStart" */
    { -1, 0, 0, 8 * 16 - 2 * 16 + 12 },                  /* "" */
    { -1, 10, 0, 8 * 16 - 3 * 16 + 13 },                 /* "onProgress" */
    { -1, 5, 0, 8 * 16 - 4 * 16 + 24 },                  /* "onEnd" */
    { -1, 7, 0, 8 * 16 - 5 * 16 + 30 },                  /* "onDirty" */
    { -1, 7, 0, 8 * 16 - 6 * 16 + 38 },                  /* "onReply" */
    { -1, 0, 0, 0 },
  },
  "Web\0onStart\0\0onProgress\0onEnd\0onDirty\0onReply"
};
static const unsigned data[] = {
  7, 0, 0, 0, 5, 14, 0, 0, 0, 0, 0, 0, 0, 0,
  1, 0, 39, 2, 0x0a, 3, 0, 40, 2, 0x0a, 4, 0, 41, 2, 0x0a, 5, 0, 42, 2, 0x0a, 6, 0, 43, 2, 0x0a,
  43, 43, 43, 43, 43, 0
};
static void static_metacall(QObject *o, QMetaObject::Call c, int id, void **a);
static QMetaObject meta = { { 0, &strings, data, static_metacall, 0, 0 } };

static const char LOOK[] =                              /* whether the page waits for text, where it is, and its name */
  "(function(){var a=document.activeElement;return(a&&(/^TEXTAREA$/.test(a.tagName)||a.isContentEditable||a.tagName=='INPUT'&&!/^(button|submit|checkbox|radio|image|file|reset|range)$/.test(a.type))?1:0)"
  "+'\\n'+(location.href=='about:blank'?'':location.href)+'\\n'+document.title.replace(/\\s+/g,' ')})()";
static const char SCROLL[] =                            /* the innermost part under the finger that can scroll, else the page */
  "(function(x,y,l,d){var e=document.elementFromPoint(x,y),t;for(;e&&e!=document.body&&e!=document.documentElement;e=e.parentElement)"
  "if(e.scrollHeight>e.clientHeight+1&&/auto|scroll/.test(getComputedStyle(e).overflowY)){t=e.scrollTop;e.scrollTop+=d;if(e.scrollTop!=t)return}"
  "window.scrollBy(l,d)})(%d,%d,%d,%d)";
/* shortcut: a list box goes to its next choice with each tap, as its menu would need a window; draw a menu when long lists matter */
static const char CHOICE[] =
  "(function(x,y){var e=document.elementFromPoint(x,y);if(!e||e.tagName!='SELECT'||!e.options.length)return'0';e.selectedIndex=(e.selectedIndex+1)%%e.options.length;"
  "var v=document.createEvent('HTMLEvents');v.initEvent('change',true,true);e.dispatchEvent(v);return'1'})(%d,%d)";
static const char PLAYS[] =
  "(function(){var v=document.createElement('video');return'video '+(v.canPlayType?'yes, mp4 \"'+v.canPlayType('video/mp4')+'\", in pieces '+(typeof MediaSource!='undefined'||typeof WebKitMediaSource!='undefined'):'no')})()";
static const char VIDEO[] =                             /* for the log: how a video gets on. Four numbers of HTML5's, its size, and whether it moves */
  "(function(){var v=document.querySelector('video');return v?'has '+v.readyState+', loads '+v.networkState+', error '+(v.error?v.error.code:0)+', '+v.videoWidth+'x'+v.videoHeight+(v.paused?', paused':'')+(v.currentTime>0?', moves':''):''})()";
static const char PAUSE[] = "[].forEach.call(document.querySelectorAll('video,audio'),function(v){v.pause()})";

class Web : public QObject {
public:
  Web() : QObject(0), page(0), frame(0), height(656), dirty(true), drew(0), looked(0), typed(0), asked(0), ask_at(0), wait(false), again(false), retried(false),
          leaving(0), down_x(0), down_y(0), last_x(0), last_y(0), dragged(false), go_x(0), go_y(0), refused(0), pictures(0) { host[0] = 0; }

  const QMetaObject *metaObject() const override { return &meta; }
  int qt_metacall(QMetaObject::Call c, int id, void **a) override
  {
    id = QObject::qt_metacall(c, id, a);
    if (id < 0) return id;
    if (c == QMetaObject::InvokeMetaMethod) { if (id < 5) static_metacall(this, c, id, a); id -= 5; }
    return id;
  }

  void start()
  {
    page = new (ihu_alloc(sizeof(Page) + 64)) Page();
    frame = page->mainFrame();
    page->settings()->setAttribute(QWebSettings::LocalStorageEnabled, true);      /* without a folder: kept in memory only */
    page->networkAccessManager()->setProxy(QNetworkProxy(QNetworkProxy::NoProxy, q(""), 0, q(""), q("")));      /* or the unit's own proxy is asked, which denies every site */
    page->networkAccessManager()->setNetworkAccessible(QNetworkAccessManager::Accessible);
    size();
    link(page, "2loadStarted()", "1onStart()");
    link(page, "2loadProgress(int)", "1onProgress()");
    link(page, "2loadFinished(bool)", "1onEnd()");
    link(page, "2repaintRequested(QRect)", "1onDirty()");
    link(page, "2scrollRequested(int,int,QRect)", "1onDirty()");
    link(page->networkAccessManager(), "2finished(QNetworkReply*)", "1onReply()");
    QFocusEvent *f = new (event) QFocusEvent(QEvent::FocusIn, Qt::OtherFocusReason);
    page->event(reinterpret_cast<QEvent *>(f));
    char says[120];
    ask(PLAYS, says, sizeof says);
    LOG("the page is there: %s", says);
    b->state = WEB_READY;
    probe("www.wikipedia.org", "a site the unit was not told of");      /* whether the pictures of a page, which come from other hosts, can */
    startTimer(15, Qt::CoarseTimer);
  }

  void onStart()
  {
    char h[256];
    if (leaving) return;                                 /* the memory may be another browser's by now */
    b->state = WEB_LOADING; b->progress = 0;
    QUrl to = frame->requestedUrl();
    host_of(to, h);
    if (h[0] && !str_eq(h, host)) want(h);               /* a link to another site: this load goes on, and is tried once more if it fails */
  }
  void onProgress(void **a) { if (leaving) return; b->progress = *(int *)a[1]; dirty = true; }
  void onEnd(void **a)
  {
    bool ok = *(bool *)a[1];
    if (leaving) return;
    LOG("the page %s", ok ? "is loaded" : "did not load");
    dirty = true;
    looked = 0;
    if (!ok && !retried && !stopped) { retried = again = true; return; }      /* once more, when the unit has registered the site */
    b->state = ok || stopped ? WEB_READY : WEB_FAILED;
    if (b->state == WEB_FAILED && host[0]) probe(host, "this site");
    b->progress = 100;
    if (ok) retried = false;
    stopped = false;
  }
  void onReply(void **a)
  {
    QNetworkReply *r = *(QNetworkReply **)a[1];
    int e = r ? r->error() : 0;
    if (e && e != 5 && refused++ < 60) { char t[200]; LOG("a request failed with error %d: %s", e, plain(r->errorString(), t, sizeof t)); }      /* QNetworkReply::NetworkError; 5: we stopped it */
  }
  void onDirty() { dirty = true; }

protected:
  void timerEvent(QTimerEvent *) override
  {
    u32 t = GetTickCount();
    if (leaving) { if (t - leaving > 400) QCoreApplication::quit(); return; }
    if (LOAD(b->owner) != mine || t - LOAD(b->beat) > 8000) {
      leaving = t | 1;
      frame->setHtml(q(""), QUrl());                     /* what plays gives its decoder back */
      return;
    }
    if (asked && (LOAD(b->site_told) == asked || t - ask_at > 5000)) {
      LOG("the unit %s the site after %u ms", b->site_told != asked ? "says nothing about" : b->site_ok ? "has registered" : "does not register", t - ask_at);
      asked = 0;
    }
    if (!asked && wait) { wait = false; frame->load(QUrl::fromUserInput(qs(address))); }
    if (!asked && again) { again = false; LOG("once more"); QUrl u = frame->requestedUrl(); frame->load(u); }
    while (b->got != LOAD(b->put)) {
      web_command c = b->commands[b->got % WEB_COMMANDS];
      STORE(b->got, b->got + 1);
      take(c.what, c.value);
    }
    scroll();
    if (t - looked > 400) { looked = t; look(); }
    if (dirty && (b->shown == b->picture || t - drew > 1000)) draw(t);
  }

private:
  void link(QObject *from, const char *signal, const char *slot)
  {
    QMetaObject::Connection c = QObject::connect(from, signal, this, slot, Qt::AutoConnection);
    if (!c.d_ptr) LOG("ERROR cannot connect %s", signal + 1);
  }

  void size() { QSize s = { WEB_W, height }; page->setViewportSize(s); dirty = true; }

  /* what a line of JavaScript says, as plain letters */
  void ask(const char *script, char *out, int cap)
  {
    QVariant v = frame->evaluateJavaScript(q(script));
    QString s = v.toString();
    const u16 *w = s.utf16();
    int i = 0;
    for (; w[i] && i < cap - 1; i++) out[i] = w[i] < 127 ? (char)w[i] : '?';
    out[i] = 0;
  }
  void run(const char *script) { frame->evaluateJavaScript(q(script)); }

  static void host_of(const QUrl &u, char *out)
  {
    QString s = u.host(0);
    const u16 *w = s.utf16();
    int i = 0;
    for (; w[i] && i < 255; i++) { if (w[i] > 126) { i = 0; break; } out[i] = (char)w[i]; }
    out[i] = 0;
  }

  void want(const char *h)
  {
    int i = 0;
    for (; h[i] && i < 255; i++) host[i] = b->site[i] = h[i];
    host[i] = b->site[i] = 0;
    asked = b->site_asked + 1;
    if (!asked) asked = 1;
    ask_at = GetTickCount();
    STORE(b->site_asked, asked);
  }

  void take(int what, int v)
  {
    int x = v >> 16, y = v & 0xFFFF;
    if (what == WEB_CHAR) { if (typed < 399) address[typed++] = (u16)v; }
    else if (what == WEB_GO) {
      char h[256];
      address[typed] = 0; typed = 0;
      retried = again = stopped = false;
      wait = true;
      b->state = WEB_LOADING; b->progress = 0;
      QUrl u = QUrl::fromUserInput(qs(address));
      host_of(u, h);
      if (h[0] && !str_eq(h, host)) want(h);
    }
    else if (what == WEB_DOWN) { down_x = last_x = x; down_y = last_y = y; dragged = false; }
    else if (what == WEB_MOVE) {
      if (!dragged && (x - down_x) * (x - down_x) + (y - down_y) * (y - down_y) > 256) dragged = true;
      if (dragged) { go_x += last_x - x; go_y += last_y - y; last_x = x; last_y = y; }
    }
    else if (what == WEB_UP) { if (!dragged) tap(); }
    else if (what == WEB_KEY) key(v);
    else if (what == WEB_HEIGHT) {
      if (v < 100 || v > WEB_MOST || v == height) return;
      bool less = v < height;
      height = v;
      size();
      if (less) run("var a=document.activeElement;if(a&&a!=document.body)a.scrollIntoView(false)");      /* the keyboard came up */
    }
    else if (what == WEB_DO) {
      if (v == 0) { retried = true; page->triggerAction(QWebPage::Back, false); }
      else if (v == 1) { retried = true; page->triggerAction(QWebPage::Forward, false); }
      else if (v == 2) { if (b->state == WEB_FAILED) { retried = false; again = true; } else page->triggerAction(QWebPage::Reload, false); }
      else if (v == 3) { stopped = b->state == WEB_LOADING; wait = again = false; page->triggerAction(QWebPage::Stop, false); if (b->state == WEB_LOADING) b->state = WEB_READY; }
      else if (v == 4 || v == 5) { down_x = WEB_W / 2; down_y = height / 2; go_y += (v == 4 ? -1 : 1) * height * 3 / 4; }
      else if (v == 6) run(PAUSE);
    }
  }

  void scroll()
  {
    char s[900];
    if (!go_x && !go_y) return;
    fmt(s, sizeof s, SCROLL, down_x, down_y, go_x, go_y);
    go_x = go_y = 0;
    run(s);
    dirty = true;
  }

  void tap()
  {
    char s[600], is[4];
    fmt(s, sizeof s, CHOICE, down_x, down_y);
    ask(s, is, sizeof is);
    dirty = true;
    looked = 0;
    if (is[0] == '1') return;
    mouse(QEvent::MouseMove, 0, 0);
    mouse(QEvent::MouseButtonPress, 1, 1);
    mouse(QEvent::MouseButtonRelease, 1, 0);
  }
  void mouse(QEvent::Type t, int button, int held)
  {
    QPointF at = { (float)down_x, (float)down_y };
    page->event(reinterpret_cast<QEvent *>(new (event) QMouseEvent(t, at, (Qt::MouseButton)button, held, 0)));
  }

  void key(int c)
  {
    u16 w[2] = { (u16)(c == 13 ? 13 : c), 0 };
    int code = c == 8 ? 0x01000003 : c == 13 ? 0x01000004 : c >= 'a' && c <= 'z' ? c - 32 : c;      /* Qt::Key */
    for (int up = 0; up < 2; up++) {
      QKeyEvent *e = new (event) QKeyEvent(up ? QEvent::KeyRelease : QEvent::KeyPress, code, 0, qs(w), false, 1);
      page->event(reinterpret_cast<QEvent *>(e));
      e->QKeyEvent::~QKeyEvent();
    }
    dirty = true;
  }

  /* where the page is, what it is called, and whether it waits for text */
  void look()
  {
    static u16 url[400], title[200];
    QVariant v = frame->evaluateJavaScript(q(LOOK));
    QString s = v.toString();
    const u16 *w = s.utf16();
    int n = 0, news = 0;
    if (!w[0] || w[1] != '\n') return;
    b->typing = w[0] == '1';
    w += 2;
    for (; *w && *w != '\n'; w++) if (n < 399) url[n++] = *w;
    url[n] = 0;
    if (*w) w++;
    int m = 0;
    for (; *w; w++) if (m < 199) title[m++] = *w;
    title[m] = 0;
    for (int i = 0; i <= n; i++) if (b->url[i] != url[i]) { b->url[i] = url[i]; news = 1; }
    for (int i = 0; i <= m; i++) if (b->title[i] != title[i]) { b->title[i] = title[i]; news = 1; }
    if (news) STORE(b->text, b->text + 1);
    static char before[120];
    static int told, turn;
    if (++turn % 3 || told > 40) return;
    char now[120];
    ask(VIDEO, now, sizeof now);
    if (str_eq(now, before)) return;
    fmt(before, sizeof before, "%s", now);
    told++;
    LOG("the video %s", now[0] ? now : "is gone");
  }

  void draw(u32 t)
  {
    alignas(8) static char image[64], painter[64], region[64];
    u32 n = b->picture + 1;
    dirty = false;
    QImage *i = new (image) QImage((unsigned char *)b->pixels[n & 1], WEB_W, height, WEB_W * 4, QImage::Format_RGB32, 0, 0);
    i->fill(0xFFFFFFFFu);
    QPainter *p = new (painter) QPainter(reinterpret_cast<QPaintDevice *>(i));
    QRegion *r = new (region) QRegion(0, 0, WEB_W, height, QRegion::Rectangle);
    frame->render(p, *r);
    r->~QRegion();
    p->~QPainter();
    i->QImage::~QImage();
    b->height[n & 1] = height;
    STORE(b->picture, n);
    drew = GetTickCount();
    if (!pictures++ || (pictures % 500 == 0)) LOG("picture %u took %u ms", pictures, drew - t);
  }

  Page *page;
  QWebFrame *frame;
  int height;
  bool dirty;
  u32 drew, looked;
  int typed;
  u32 asked, ask_at;                                     /* the request to the window that is open, 0: none */
  bool wait, again, retried, stopped = false;            /* open the address, open the last one once more, as soon as the unit has answered */
  u32 leaving;
  int down_x, down_y, last_x, last_y;
  bool dragged;
  int go_x, go_y;
  u32 refused, pictures;
  char host[256];
  u16 address[400];
  alignas(8) char event[256];                            /* one event at a time; Qt's have up to 100 bytes */
};

static void static_metacall(QObject *o, QMetaObject::Call c, int id, void **a)
{
  Web *w = static_cast<Web *>(o);
  if (c != QMetaObject::InvokeMetaMethod) return;
  if (id == 0) w->onStart();
  else if (id == 1) w->onProgress(a);
  else if (id == 2) w->onEnd(a);
  else if (id == 3) w->onDirty();
  else if (id == 4) w->onReply(a);
}

extern "C" int ihu_main(void)
{
  static wchar_t dir[300], path[340];
  static char name[] = "DriveViewWeb.exe", *argv[] = { name, 0 };
  static int argc = 1;
  HANDLE h = CreateFileMappingW(INVALID_HANDLE_VALUE, 0, PAGE_READWRITE, 0, sizeof(web_block), WEB_MAP);
  b = h ? (web_block *)MapViewOfFile(h, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(web_block)) : 0;
  for (const wchar_t *c = ihu_cmdline ? ihu_cmdline : L""; *c; c++) if (*c >= '0' && *c <= '9') mine = mine * 10 + (u32)(*c - '0');
  if (!b || !mine || b->owner != mine) return 1;         /* not started by Lysview */
  HANDLE core = LoadLibraryW(L"coredll.dll");
  void *(*handler)(DWORD, void *) = core ? (void *(*)(DWORD, void *))GetProcAddressW(core, L"AddVectoredExceptionHandler") : 0;
  if (handler) handler(1, (void *)on_crash);
  stack_top = (const DWORD *)__builtin_frame_address(0);
  LOG("the browser starts; ihu_main at %x", (unsigned)ihu_main);
  int e = firewall_open();
  LOG("the unit's firewall: %x", (unsigned)e);

  int n = (int)GetModuleFileNameW(0, dir, 260);
  while (n > 0 && dir[n - 1] != L'\\') n--;
  dir[n] = 0;
  wsprintfW(path, L"%sca.pem", dir);
  text_start();
  qInstallMessageHandler(on_qt_message);
  new (ihu_alloc(1024)) QApplication(argc, argv, 0x050100);
  bool ssl = QSslSocket::supportsSsl();
  int roots = ssl ? certificates(path) : 0;
  LOG("Qt is up; secure connections %d, certificates %d", ssl, roots);
  meta.d.superdata = qobject_meta_import;
  (new (ihu_alloc(sizeof(Web) + 64)) Web())->start();
  int rc = QApplication::exec();
  LOG("the browser ends");
  return rc;
}
