/* Because runtime implementation.
 * Small, dependency-free, C11. Linked directly into every generated binary.
 */
#include "because.h"
#include <time.h>
#include <errno.h>
#include <math.h>

#ifdef _WIN32
#  include <winsock2.h>
#  include <ws2tcpip.h>
#  include <windows.h>
   typedef SOCKET bc_sock;
#  define BC_INVALID INVALID_SOCKET
#  define bc_close   closesocket
#else
#  include <sys/socket.h>
#  include <netinet/in.h>
#  include <arpa/inet.h>
#  include <unistd.h>
   typedef int bc_sock;
#  define BC_INVALID (-1)
#  define bc_close   close
#endif

static int      g_alloc_mode = BC_ALLOC_ARENA;
static int      g_checks     = 1;
static char    *g_arena      = NULL;
static size_t   g_arena_cap  = 0;
static size_t   g_arena_used = 0;
static int      g_argc       = 0;
static char   **g_argv       = NULL;

void bc_init(int alloc_mode, int checks, size_t stack_size) {
#ifdef _WIN32
    SetConsoleOutputCP(65001);   /* UTF-8 console output */
#endif
    g_alloc_mode = alloc_mode;
    g_checks     = checks;
    if (stack_size == 0) stack_size = 1u << 20;
    if (alloc_mode == BC_ALLOC_ARENA) {
        g_arena_cap = stack_size;
        g_arena = (char*)malloc(g_arena_cap);
        if (!g_arena) { fprintf(stderr, "[because] cannot allocate arena\n"); exit(1); }
        g_arena_used = 0;
    }
}

void *bc_alloc(size_t n) {
    if (g_alloc_mode != BC_ALLOC_ARENA) return malloc(n ? n : 1);
    n = (n + 15) & ~(size_t)15;
    if (g_arena_used + n > g_arena_cap) {
        size_t nc = g_arena_cap;
        while (nc < g_arena_used + n) nc *= 2;
        char *p = (char*)realloc(g_arena, nc);
        if (!p) { fprintf(stderr, "[because] arena exhausted\n"); exit(1); }
        g_arena = p; g_arena_cap = nc;
    }
    void *r = g_arena + g_arena_used;
    g_arena_used += n;
    return r;
}
void *bc_raw_alloc(size_t n) { return malloc(n ? n : 1); }
void  bc_raw_free(void *p)   { free(p); }
size_t bc_arena_mark(void)   { return g_arena_used; }
void   bc_arena_reset(size_t m) {
    if (g_alloc_mode == BC_ALLOC_ARENA && m <= g_arena_used) g_arena_used = m;
}

/* ---------------- strings ---------------- */
BStr bc_lit(const char *s, int64_t n) { BStr r; r.p = s; r.n = n < 0 ? 0 : n; return r; }

BStr bc_alloc_str(int64_t n) {
    if (n < 0) n = 0;
    char *p = (char*)bc_alloc((size_t)n + 1);
    p[n] = 0;
    BStr r; r.p = p; r.n = n; return r;
}

BStr bc_cat(BStr a, BStr b) {
    BStr r = bc_alloc_str(a.n + b.n);
    char *p = (char*)r.p;
    if (a.n) memcpy(p, a.p, (size_t)a.n);
    if (b.n) memcpy(p + a.n, b.p, (size_t)b.n);
    return r;
}

int bc_eq(BStr a, BStr b) {
    if (a.n != b.n) return 0;
    return a.n == 0 || memcmp(a.p, b.p, (size_t)a.n) == 0;
}

static BStr fmt(const char *pattern, double v, int is_int) {
    char tmp[64];
    int n;
    if (is_int) n = snprintf(tmp, sizeof(tmp), "%lld", (long long)(int64_t)v);
    else        n = snprintf(tmp, sizeof(tmp), "%.10g", v);
    (void)pattern;
    if (n < 0) n = 0;
    BStr r = bc_alloc_str(n);
    memcpy((char*)r.p, tmp, (size_t)n);
    return r;
}
BStr bc_str_i(int64_t v)  { return fmt("%lld", (double)v, 1); }
BStr bc_str_f(double v)   { return fmt("%.10g", v, 0); }
BStr bc_str_b(int v)      { BStr r = { v ? "true" : "false", v ? 4 : 5 }; return r; }
BStr bc_str_ptr(const void *v) {
    char tmp[64]; int n = snprintf(tmp, sizeof(tmp), "%p", v);
    BStr r = bc_alloc_str(n); memcpy((char*)r.p, tmp, (size_t)n); return r;
}
int64_t bc_parse_i(BStr s) {
    char tmp[64]; int64_t n = s.n;
    if (n > 62) n = 62;
    memcpy(tmp, s.p, (size_t)(n < 0 ? 0 : n)); tmp[n < 0 ? 0 : n] = 0;
    return (int64_t)strtoll(tmp, NULL, 10);
}
double bc_parse_f(BStr s) {
    char tmp[64]; int64_t n = s.n < 62 ? s.n : 62;
    memcpy(tmp, s.p, (size_t)(n < 0 ? 0 : n)); tmp[n < 0 ? 0 : n] = 0;
    return strtod(tmp, NULL);
}
int64_t bc_len(BStr s) { return s.n; }
BStr bc_sub(BStr s, int64_t from, int64_t to) {
    if (from < 0) from = 0;
    if (to > s.n) to = s.n;
    if (g_checks && (from > to || to > s.n)) return bc_lit("", 0);
    return bc_lit(s.p + from, to - from);
}

/* ---------------- output ---------------- */
void bc_out_i(int64_t v)  { printf("%lld", (long long)v); }
void bc_out_f(double v)   { printf("%.10g", v); }
void bc_out_b(int v)      { fputs(v ? "true" : "false", stdout); }
void bc_out_s(BStr v)     { if (v.n > 0 && v.p) fwrite(v.p, 1, (size_t)v.n, stdout); }
void bc_out_ptr(const void *v) { printf("%p", v); }
void bc_out_sep(void)     { fputc(' ', stdout); }
void bc_out_nl(void)      { fputc('\n', stdout); fflush(stdout); }

/* ---------------- lists ---------------- */
BList bc_list_make(BVal *items, int64_t n) {
    BList l; l.cap = n > 4 ? n : 4; l.n = n;
    l.v = (BVal*)bc_alloc((size_t)l.cap * sizeof(BVal));
    if (n && items) memcpy(l.v, items, (size_t)n * sizeof(BVal));
    return l;
}
void bc_list_push(BList *l, BVal v) {
    if (l->n >= l->cap) {
        int64_t nc = l->cap * 2;
        BVal *nv = (BVal*)bc_raw_alloc((size_t)nc * sizeof(BVal));
        memcpy(nv, l->v, (size_t)l->n * sizeof(BVal));
        l->v = nv; l->cap = nc;
    }
    l->v[l->n++] = v;
}
BVal bc_list_get(BList l, int64_t i) {
    BVal z; memset(&z, 0, sizeof(z));
    if (i < 0 || i >= l.n) {
        if (g_checks) { fprintf(stderr, "[because] index %lld out of range (%lld)\n", (long long)i, (long long)l.n); exit(1); }
        return z;
    }
    return l.v[i];
}
int64_t bc_list_len(BList l) { return l.n; }
BRange  bc_range(int64_t a, int64_t b) { BRange r = { a, b }; return r; }

/* ---------------- misc ---------------- */
int64_t bc_pow(int64_t a, int64_t b) {
    int64_t r = 1;
    while (b-- > 0) r *= a;
    return r;
}
int64_t bc_time_ms(void) {
#ifdef _WIN32
    return (int64_t)GetTickCount64();
#else
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
#endif
}
void bc_sleep(int64_t ms) {
    if (ms < 0) return;
#ifdef _WIN32
    Sleep((DWORD)ms);
#else
    struct timespec ts; ts.tv_sec = ms / 1000; ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    nanosleep(&ts, NULL);
#endif
}
BStr bc_file_read(BStr path) {
    char tmp[1024]; int64_t n = path.n < 1020 ? path.n : 1020;
    memcpy(tmp, path.p, (size_t)n); tmp[n] = 0;
    FILE *f = fopen(tmp, "rb");
    if (!f) return bc_lit("", 0);
    fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
    if (sz < 0) { fclose(f); return bc_lit("", 0); }
    BStr r = bc_alloc_str(sz);
    size_t got = fread((char*)r.p, 1, (size_t)sz, f);
    fclose(f);
    r.n = (int64_t)got;
    return r;
}
int64_t bc_file_write(BStr path, BStr data) {
    char tmp[1024]; int64_t n = path.n < 1020 ? path.n : 1020;
    memcpy(tmp, path.p, (size_t)n); tmp[n] = 0;
    FILE *f = fopen(tmp, "wb");
    if (!f) return -1;
    size_t w = fwrite(data.p, 1, (size_t)(data.n > 0 ? data.n : 0), f);
    fclose(f);
    return (int64_t)w;
}
void bc_panic(BStr msg) { fputs("[because] panic: ", stderr); if (msg.n) fwrite(msg.p, 1, (size_t)msg.n, stderr); fputc('\n', stderr); exit(1); }
void bc_assert(int ok, BStr msg) { if (!ok) bc_panic(msg); }

void bc_args_init(int argc, char **argv) { g_argc = argc; g_argv = argv; }
int64_t bc_argc(void) { return g_argc; }
BStr bc_arg(int64_t i) {
    if (!g_argv || i < 0 || i >= g_argc) return bc_lit("", 0);
    return bc_lit(g_argv[i], (int64_t)strlen(g_argv[i]));
}

/* ---------------- v0.2 builtins: string / list / math / system ---------------- */
static int bc_isspace_ch(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; }

BStr bc_upper(BStr s) {
    BStr r = bc_alloc_str(s.n);
    for (int64_t i = 0; i < s.n; i++) {
        char c = s.p[i]; ((char*)r.p)[i] = (c >= 'a' && c <= 'z') ? (char)(c - 32) : c;
    }
    return r;
}
BStr bc_lower(BStr s) {
    BStr r = bc_alloc_str(s.n);
    for (int64_t i = 0; i < s.n; i++) {
        char c = s.p[i]; ((char*)r.p)[i] = (c >= 'A' && c <= 'Z') ? (char)(c + 32) : c;
    }
    return r;
}
BStr bc_trim(BStr s) {
    int64_t a = 0, b = s.n;
    while (a < b && bc_isspace_ch(s.p[a])) a++;
    while (b > a && bc_isspace_ch(s.p[b - 1])) b--;
    return bc_lit(s.p + a, b - a);
}
BStr bc_repeat(BStr s, int64_t n) {
    if (n < 0) n = 0;
    if (n > 1000000) n = 1000000;
    BStr r = bc_alloc_str(s.n * n);
    for (int64_t i = 0; i < n && s.n > 0; i++) memcpy((char*)r.p + i * s.n, s.p, (size_t)s.n);
    return r;
}
int64_t bc_find(BStr s, BStr p) {
    if (p.n <= 0) return 0;
    if (p.n > s.n) return -1;
    for (int64_t i = 0; i <= s.n - p.n; i++)
        if (memcmp(s.p + i, p.p, (size_t)p.n) == 0) return i;
    return -1;
}
int bc_starts(BStr s, BStr p) { return p.n <= s.n && (p.n <= 0 || memcmp(s.p, p.p, (size_t)p.n) == 0); }
int bc_ends(BStr s, BStr p) { return p.n <= s.n && (p.n <= 0 || memcmp(s.p + s.n - p.n, p.p, (size_t)p.n) == 0); }

BStr bc_replace(BStr s, BStr from, BStr to) {
    if (from.n <= 0) return s;
    int64_t cnt = 0;
    for (int64_t i = 0; i <= s.n - from.n;) {
        if (memcmp(s.p + i, from.p, (size_t)from.n) == 0) { cnt++; i += from.n; }
        else i++;
    }
    if (!cnt) return s;
    BStr r = bc_alloc_str(s.n - cnt * from.n + cnt * to.n);
    char *o = (char*)r.p; int64_t d = 0, i = 0;
    while (i <= s.n - from.n) {
        if (memcmp(s.p + i, from.p, (size_t)from.n) == 0) {
            if (to.n) memcpy(o + d, to.p, (size_t)to.n);
            d += to.n; i += from.n;
        } else o[d++] = s.p[i++];
    }
    while (i < s.n) o[d++] = s.p[i++];
    r.n = d;
    return r;
}
BList bc_split(BStr s, BStr sep) {
    BList l = bc_list_make(NULL, 0);
    if (sep.n <= 0) { bc_list_push(&l, BC_S(s)); return l; }
    int64_t start = 0;
    for (int64_t i = 0; i <= s.n - sep.n;) {
        if (memcmp(s.p + i, sep.p, (size_t)sep.n) == 0) {
            bc_list_push(&l, BC_S(bc_lit(s.p + start, i - start)));
            i += sep.n; start = i;
        } else i++;
    }
    bc_list_push(&l, BC_S(bc_lit(s.p + start, s.n - start)));
    return l;
}
BStr bc_join(BList l, BStr sep) {
    int64_t total = 0;
    for (int64_t i = 0; i < l.n; i++) { total += l.v[i].s.n; if (i) total += sep.n; }
    BStr r = bc_alloc_str(total);
    char *o = (char*)r.p; int64_t d = 0;
    for (int64_t i = 0; i < l.n; i++) {
        if (i && sep.n) { memcpy(o + d, sep.p, (size_t)sep.n); d += sep.n; }
        BStr s = l.v[i].s;
        if (s.n && s.p) { memcpy(o + d, s.p, (size_t)s.n); d += s.n; }
    }
    r.n = d;
    return r;
}
BList bc_list_append(BList l, BVal v) {
    int64_t cap = l.cap > 0 ? l.cap : 4;
    while (cap < l.n + 1) cap *= 2;
    BVal *nv = (BVal*)bc_alloc((size_t)cap * sizeof(BVal));
    if (l.n && l.v) memcpy(nv, l.v, (size_t)l.n * sizeof(BVal));
    nv[l.n] = v;
    BList r; r.v = nv; r.n = l.n + 1; r.cap = cap;
    return r;
}

int64_t bc_abs(int64_t v)   { return v < 0 ? -v : v; }
int64_t bc_min(int64_t a, int64_t b)  { return a < b ? a : b; }
int64_t bc_max(int64_t a, int64_t b)  { return a > b ? a : b; }
int64_t bc_clamp(int64_t v, int64_t lo, int64_t hi) { return v < lo ? lo : (v > hi ? hi : v); }
double  bc_sqrt(double v)   { return sqrt(v); }
static uint64_t bc_rng = 88172645463325252ull;
void    bc_seed(int64_t s)  { bc_rng = (uint64_t)s | 1u; }
int64_t bc_rand(void) {
    bc_rng ^= bc_rng << 13; bc_rng ^= bc_rng >> 7; bc_rng ^= bc_rng << 17;
    return (int64_t)(bc_rng >> 11);
}
BStr bc_env(BStr name) {
    char tmp[1024]; int64_t n = name.n < 1020 ? name.n : 1020;
    if (n < 0) n = 0;
    memcpy(tmp, name.p, (size_t)n); tmp[n] = 0;
    const char *v = getenv(tmp);
    return v ? bc_lit(v, (int64_t)strlen(v)) : bc_lit("", 0);
}
void bc_exit(int64_t code) { exit((int)code); }

/* ---------------- HTTP ---------------- */
BStr bc_req_path(BReq r)   { return r.path; }
BStr bc_req_method(BReq r) { return r.method; }
BStr bc_req_body(BReq r)   { return r.body; }
#define BC_TEXT_TYPE "text/plain; charset=utf-8"
#define BC_JSON_TYPE "application/json; charset=utf-8"
BRes bc_res_text(int code, BStr body) { BRes r; r.code = code; r.body = body; r.type = bc_lit(BC_TEXT_TYPE, (int64_t)(sizeof(BC_TEXT_TYPE) - 1)); return r; }
BRes bc_res_json(int code, BStr body) { BRes r; r.code = code; r.body = body; r.type = bc_lit(BC_JSON_TYPE, (int64_t)(sizeof(BC_JSON_TYPE) - 1)); return r; }

void bc_serve(int port, BcHandler handler) {
#ifdef _WIN32
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) { fprintf(stderr, "[because] WSAStartup failed\n"); return; }
#endif
    bc_sock srv = socket(AF_INET, SOCK_STREAM, 0);
    if (srv == BC_INVALID) { fprintf(stderr, "[because] socket failed\n"); return; }
    int one = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, (const char*)&one, sizeof(one));
    struct sockaddr_in addr; memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((unsigned short)port);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(srv, (struct sockaddr*)&addr, sizeof(addr)) < 0) {
        fprintf(stderr, "[because] cannot bind port %d\n", port);
        bc_close(srv);
        return;
    }
    listen(srv, 64);
    printf("[because] listening on http://127.0.0.1:%d\n", port);
    fflush(stdout);

    for (;;) {
        bc_sock c = accept(srv, NULL, NULL);
        if (c == BC_INVALID) continue;
        char buf[65536];
        int total = 0;
        for (;;) {
            int room = (int)sizeof(buf) - total - 1;
            if (room <= 0) break;
            int n = (int)recv(c, buf + total, (size_t)room, 0);
            if (n <= 0) break;
            total += n;
            buf[total] = 0;
            if (strstr(buf, "\r\n\r\n")) break;
        }
        buf[total] = 0;

        char *sp1 = strchr(buf, ' ');
        char *sp2 = sp1 ? strchr(sp1 + 1, ' ') : NULL;
        char *hdr = strstr(buf, "\r\n\r\n");
        BReq req;
        req.method = bc_lit(buf, sp1 ? (int64_t)(sp1 - buf) : 0);
        req.path   = bc_lit(sp1 ? sp1 + 1 : buf, (sp1 && sp2) ? (int64_t)(sp2 - sp1 - 1) : 0);
        req.body   = bc_lit(hdr ? hdr + 4 : buf, hdr ? (int64_t)(total - (int)(hdr + 4 - buf)) : 0);

        size_t mark = bc_arena_mark();
        BRes res = handler(req);
        if (!res.type.p) res.type = bc_lit(BC_TEXT_TYPE, (int64_t)(sizeof(BC_TEXT_TYPE) - 1));
        char head[512];
        int hn = snprintf(head, sizeof(head),
                          "HTTP/1.1 %d OK\r\nContent-Type: %.*s\r\nContent-Length: %lld\r\nConnection: close\r\n\r\n",
                          res.code, (int)res.type.n, res.type.p ? res.type.p : "",
                          (long long)(res.body.n > 0 ? res.body.n : 0));
        if (hn > 0) (void)send(c, head, (size_t)hn, 0);
        if (res.body.n > 0 && res.body.p) (void)send(c, res.body.p, (size_t)res.body.n, 0);
        bc_close(c);
        bc_arena_reset(mark);
    }
    bc_close(srv);
#ifdef _WIN32
    WSACleanup();
#endif
}
