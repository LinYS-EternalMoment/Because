/* Because runtime implementation.
 * Small, dependency-free, C11. Linked directly into every generated binary.
 */
#include "because.h"
#include <time.h>
#include <errno.h>
#include <math.h>
#include <limits.h>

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

/* v0.4: one place for every ceiling. All of them come from `set` keys in the
 * source file (see bc_limits), so the language has no hidden editor settings.
 * Defaults are "practically unlimited" - memory is the real limit. */
typedef struct {
    int64_t max_str;      /* rep() / lpad() / rpad() result */
    int64_t max_list;     /* range() list length */
    int64_t max_input;    /* input() line */
    int64_t max_http;     /* one HTTP request */
    int64_t max_path;     /* path / env / system scratch buffer */
    int64_t max_try;      /* nested try depth */
    int64_t max_arena;    /* arena growth cap */
} BcLimits;
static BcLimits g_lim = {
    (int64_t)1 << 34,   /* max_str    16 GiB */
    (int64_t)1 << 30,   /* max_list   1 G items */
    (int64_t)1 << 28,   /* max_input  256 MiB */
    (int64_t)1 << 32,   /* max_http   4 GiB */
    (int64_t)1 << 22,   /* max_path   4 MiB */
    (int64_t)1 << 18,   /* max_try    262144 nested try */
    (int64_t)1 << 40    /* max_arena  1 TiB */
};

void bc_limits(int64_t max_str, int64_t max_list, int64_t max_input,
               int64_t max_http, int64_t max_path, int64_t max_try,
               int64_t max_arena) {
    if (max_str   > 0) g_lim.max_str   = max_str;
    if (max_list  > 0) g_lim.max_list  = max_list;
    if (max_input > 0) g_lim.max_input = max_input;
    if (max_http  > 0) g_lim.max_http  = max_http;
    if (max_path  > 0) g_lim.max_path  = max_path;
    if (max_try   > 0) g_lim.max_try   = max_try;
    if (max_arena > 0) g_lim.max_arena = max_arena;
}

/* NUL-terminated scratch copy of a BStr, sized by `set maxpath`, not 1024. */
static char *bc_cstr(BStr s) {
    int64_t n = s.n < 0 ? 0 : s.n;
    int64_t cap = g_lim.max_path;
    if (cap > (int64_t)1 << 30) cap = (int64_t)1 << 30;   /* keep size_t sane */
    if (n > cap - 1) n = cap - 1;
    char *p = (char*)bc_raw_alloc((size_t)n + 1);
    if (n && s.p) memcpy(p, s.p, (size_t)n);
    p[n] = 0;
    return p;
}

#define BC_BIG_BASE 1000000000u
#define BC_BIG_BASE64 1000000000ull

void bc_init(int alloc_mode, int checks, size_t stack_size) {
#ifdef _WIN32
    SetConsoleOutputCP(65001);   /* UTF-8 console output */
#endif
    g_alloc_mode = alloc_mode;
    g_checks     = checks;
    if (stack_size == 0) stack_size = (size_t)64 << 20;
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
        size_t need = g_arena_used + n;
        size_t nc = g_arena_cap ? g_arena_cap : 1;
        while (nc < need) {
            if (nc > ((size_t)-1) / 2) { nc = need; break; }
            nc *= 2;
        }
        if (g_lim.max_arena > 0 && g_lim.max_arena < INT64_MAX / 2 &&
            nc > (size_t)g_lim.max_arena) {
            fprintf(stderr, "[because] arena cap exceeded (set maxarena to raise)\n");
            exit(1);
        }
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
    char tmp[256];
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
    char tmp[256]; int n = snprintf(tmp, sizeof(tmp), "%p", v);
    BStr r = bc_alloc_str(n); memcpy((char*)r.p, tmp, (size_t)n); return r;
}
int64_t bc_parse_i(BStr s) {
    /* Full-length decimal string: no 62-character truncation any more. */
    return bc_big_to_i(bc_big_parse(s));
}
double bc_parse_f(BStr s) {
    char *tmp = bc_cstr(s);
    double v = strtod(tmp, NULL);
    bc_raw_free(tmp);
    return v;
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
    char *tmp = bc_cstr(path);
    FILE *f = fopen(tmp, "rb");
    bc_raw_free(tmp);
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
    char *tmp = bc_cstr(path);
    FILE *f = fopen(tmp, "wb");
    bc_raw_free(tmp);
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
    if (n < 0 || s.n <= 0) return bc_lit("", 0);
    if (n > g_lim.max_str) n = g_lim.max_str;
    if (s.n && n > g_lim.max_str / s.n) n = g_lim.max_str / s.n;
    BStr r = bc_alloc_str(s.n * n);
    for (int64_t i = 0; i < n; i++) memcpy((char*)r.p + i * s.n, s.p, (size_t)s.n);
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
    for (int64_t i = 0; i < l.n; i++) { total += bc_val_str(l.v[i]).n; if (i) total += sep.n; }
    BStr r = bc_alloc_str(total);
    char *o = (char*)r.p; int64_t d = 0;
    for (int64_t i = 0; i < l.n; i++) {
        if (i && sep.n) { memcpy(o + d, sep.p, (size_t)sep.n); d += sep.n; }
        BStr s = bc_val_str(l.v[i]);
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
    char *tmp = bc_cstr(name);
    const char *v = getenv(tmp);
    bc_raw_free(tmp);
    return v ? bc_lit(v, (int64_t)strlen(v)) : bc_lit("", 0);
}
void bc_exit(int64_t code) { exit((int)code); }

/* ---------------- v0.3: tagged values / maps / slices / fmt / exceptions ---------------- */
BStr bc_val_str(BVal v) {
    switch (v.t) {
        case BC_T_S:   return v.v.s;
        case BC_T_F:   return bc_str_f(v.v.f);
        case BC_T_P:   return bc_str_ptr(v.v.p);
        case BC_T_BIG: return bc_big_str(v.v.big);
        default:       return bc_str_i(v.v.i);
    }
}
static int64_t bc_val_i(BVal v) {
    switch (v.t) {
        case BC_T_F:   return (int64_t)v.v.f;
        case BC_T_S:   return bc_parse_i(v.v.s);
        case BC_T_BIG: return bc_big_to_i(v.v.big);
        default:       return v.v.i;
    }
}
int bc_val_eq(BVal a, BVal b) {
    if (a.t == BC_T_BIG || b.t == BC_T_BIG) {
        if ((a.t == BC_T_F || b.t == BC_T_F) && a.t != b.t)
            return bc_big_to_f(bc_val_big(a)) == bc_big_to_f(bc_val_big(b));
        return bc_big_cmp(bc_val_big(a), bc_val_big(b)) == 0;
    }
    if (a.t != b.t) return 0;
    switch (a.t) {
        case BC_T_S: return bc_eq(a.v.s, b.v.s);
        case BC_T_F: return a.v.f == b.v.f;
        case BC_T_P: return a.v.p == b.v.p;
        default:     return a.v.i == b.v.i;
    }
}

static int64_t bc_map_find(BMap m, BVal k) {
    for (int64_t i = 0; i < m.n; i++) if (bc_val_eq(m.k[i], k)) return i;
    return -1;
}
BMap bc_map_make(BVal *keys, BVal *vals, int64_t n) {
    BMap m; m.cap = n > 4 ? n : 4; m.n = n;
    m.k = (BVal*)bc_alloc((size_t)m.cap * sizeof(BVal));
    m.v = (BVal*)bc_alloc((size_t)m.cap * sizeof(BVal));
    if (n && keys) memcpy(m.k, keys, (size_t)n * sizeof(BVal));
    if (n && vals) memcpy(m.v, vals, (size_t)n * sizeof(BVal));
    return m;
}
int bc_map_has(BMap m, BVal k) { return bc_map_find(m, k) >= 0; }
BStr bc_map_get_s(BMap m, BVal k) {
    int64_t i = bc_map_find(m, k);
    return i < 0 ? bc_lit("", 0) : bc_val_str(m.v[i]);
}
int64_t bc_map_get_i(BMap m, BVal k) {
    int64_t i = bc_map_find(m, k);
    return i < 0 ? 0 : bc_val_i(m.v[i]);
}
BMap bc_map_put(BMap m, BVal k, BVal v) {
    int64_t at = bc_map_find(m, k);
    int64_t n = at < 0 ? m.n + 1 : m.n;
    int64_t cap = m.cap > 0 ? m.cap : 4;
    while (cap < n) cap *= 2;
    BMap r; r.n = n; r.cap = cap;
    r.k = (BVal*)bc_alloc((size_t)cap * sizeof(BVal));
    r.v = (BVal*)bc_alloc((size_t)cap * sizeof(BVal));
    if (m.n) { memcpy(r.k, m.k, (size_t)m.n * sizeof(BVal)); memcpy(r.v, m.v, (size_t)m.n * sizeof(BVal)); }
    int64_t i = at < 0 ? m.n : at;
    r.k[i] = k; r.v[i] = v;
    return r;
}
BList bc_map_keys(BMap m) {
    BList l = bc_list_make(NULL, 0);
    for (int64_t i = 0; i < m.n; i++) bc_list_push(&l, BC_S(bc_val_str(m.k[i])));
    return l;
}

BStr bc_char_at(BStr s, int64_t i) {
    if (i < 0 || i >= s.n) return bc_lit("", 0);
    return bc_lit(s.p + i, 1);
}
int64_t bc_ord(BStr s) {
    if (s.n <= 0 || !s.p) return 0;
    const unsigned char *p = (const unsigned char*)s.p;
    if (p[0] < 0x80) return p[0];
    if (p[0] < 0xE0 && s.n >= 2) return ((p[0] & 0x1F) << 6) | (p[1] & 0x3F);
    if (p[0] < 0xF0 && s.n >= 3) return ((p[0] & 0x0F) << 12) | ((p[1] & 0x3F) << 6) | (p[2] & 0x3F);
    if (s.n >= 4) return ((p[0] & 7) << 18) | ((p[1] & 0x3F) << 12) | ((p[2] & 0x3F) << 6) | (p[3] & 0x3F);
    return p[0];
}
BStr bc_chr(int64_t n) {
    BStr r = bc_alloc_str(4);
    char *o = (char*)r.p; int64_t k = 0;
    if (n < 0x80) o[k++] = (char)n;
    else if (n < 0x800) { o[k++] = (char)(0xC0 | (n >> 6)); o[k++] = (char)(0x80 | (n & 0x3F)); }
    else if (n < 0x10000) { o[k++] = (char)(0xE0 | (n >> 12)); o[k++] = (char)(0x80 | ((n >> 6) & 0x3F)); o[k++] = (char)(0x80 | (n & 0x3F)); }
    else { o[k++] = (char)(0xF0 | (n >> 18)); o[k++] = (char)(0x80 | ((n >> 12) & 0x3F)); o[k++] = (char)(0x80 | ((n >> 6) & 0x3F)); o[k++] = (char)(0x80 | (n & 0x3F)); }
    r.n = k;
    return r;
}
BStr bc_hex(int64_t n) {
    char tmp[64]; int k = snprintf(tmp, sizeof(tmp), "0x%llx", (unsigned long long)n);
    BStr r = bc_alloc_str(k); memcpy((char*)r.p, tmp, (size_t)k); return r;
}
BStr bc_bin(int64_t n) {
    char tmp[96]; int k = 0; uint64_t v = (uint64_t)n;
    tmp[k++] = '0'; tmp[k++] = 'b';
    int started = 0;
    for (int b = 63; b >= 0; b--) {
        if ((v >> b) & 1) started = 1;
        if (started) tmp[k++] = (char)('0' + ((v >> b) & 1));
    }
    if (!started) tmp[k++] = '0';
    BStr r = bc_alloc_str(k); memcpy((char*)r.p, tmp, (size_t)k); return r;
}
BStr bc_rev(BStr s) {
    BStr r = bc_alloc_str(s.n);
    for (int64_t i = 0; i < s.n; i++) ((char*)r.p)[i] = s.p[s.n - 1 - i];
    return r;
}
int64_t bc_count(BStr s, BStr p) {
    if (p.n <= 0) return 0;
    int64_t c = 0;
    for (int64_t i = 0; i <= s.n - p.n;) {
        if (memcmp(s.p + i, p.p, (size_t)p.n) == 0) { c++; i += p.n; }
        else i++;
    }
    return c;
}
BStr bc_pad(BStr s, int64_t n, BStr c, int left) {
    if (n > g_lim.max_str) n = g_lim.max_str;
    if (n <= s.n) return s;
    char ch = (c.n > 0 && c.p) ? c.p[0] : ' ';
    int64_t fill = n - s.n;
    BStr r = bc_alloc_str(n); char *o = (char*)r.p;
    if (left) { memset(o, ch, (size_t)fill); memcpy(o + fill, s.p, (size_t)s.n); }
    else { memcpy(o, s.p, (size_t)s.n); memset(o + s.n, ch, (size_t)fill); }
    return r;
}
int64_t bc_cmp(BStr a, BStr b) {
    int64_t n = a.n < b.n ? a.n : b.n;
    int c = n ? memcmp(a.p, b.p, (size_t)n) : 0;
    return c ? c : (a.n > b.n ? 1 : (a.n < b.n ? -1 : 0));
}

int64_t bc_list_get_i(BList l, int64_t i) { return bc_val_i(bc_list_get(l, i)); }
BStr bc_list_get_s(BList l, int64_t i)   { return bc_val_str(bc_list_get(l, i)); }
BList bc_list_slice(BList l, int64_t a, int64_t b) {
    if (a < 0) a = 0;
    if (b > l.n || b < 0) b = l.n;
    if (b < a) b = a;
    BList r = bc_list_make(NULL, 0);
    for (int64_t i = a; i < b; i++) bc_list_push(&r, l.v[i]);
    return r;
}
BStr bc_list_first_s(BList l) { return l.n > 0 ? bc_val_str(l.v[0]) : bc_lit("", 0); }
BStr bc_list_last_s(BList l)  { return l.n > 0 ? bc_val_str(l.v[l.n - 1]) : bc_lit("", 0); }
BList bc_list_pop(BList l)    { return bc_list_slice(l, 0, l.n > 0 ? l.n - 1 : 0); }
int64_t bc_list_sum_i(BList l) { int64_t s = 0; for (int64_t i = 0; i < l.n; i++) s += bc_val_i(l.v[i]); return s; }
BList bc_list_sort_s(BList l) {
    BList r = bc_list_make(NULL, 0);
    for (int64_t i = 0; i < l.n; i++) bc_list_push(&r, BC_S(bc_val_str(l.v[i])));
    for (int64_t i = 1; i < r.n; i++) {           /* insertion sort, stable */
        BVal cur = r.v[i]; int64_t j = i - 1;
        while (j >= 0 && bc_cmp(r.v[j].v.s, cur.v.s) > 0) { r.v[j + 1] = r.v[j]; j--; }
        r.v[j + 1] = cur;
    }
    return r;
}
BList bc_list_range(int64_t a, int64_t b) {
    if (b > a && b - a > g_lim.max_list) b = a + g_lim.max_list;
    BList l = bc_list_make(NULL, 0);
    for (int64_t i = a; i < b; i++) bc_list_push(&l, BC_I(i));
    return l;
}
int bc_list_has_i(BList l, int64_t v) {
    for (int64_t i = 0; i < l.n; i++) if (bc_val_i(l.v[i]) == v) return 1;
    return 0;
}
int bc_list_has_s(BList l, BStr v) {
    for (int64_t i = 0; i < l.n; i++) if (bc_eq(bc_val_str(l.v[i]), v)) return 1;
    return 0;
}
int bc_in_str(BStr s, BStr p) { return bc_find(s, p) >= 0; }
int64_t bc_coalesce_i(int64_t a, int64_t b) { return a ? a : b; }
BStr bc_coalesce_s(BStr a, BStr b) { return a.n ? a : b; }
BStr bc_input(void) {
    /* Grow until newline or `set maxinput`; no fixed 4 KiB line buffer. */
    int64_t cap = 65536, n = 0;
    if (cap > g_lim.max_input) cap = g_lim.max_input;
    char *buf = (char*)bc_raw_alloc((size_t)(cap > 0 ? cap : 1));
    for (;;) {
        if (n + 1 >= cap) {
            if (cap >= g_lim.max_input) break;
            int64_t nc = cap * 2;
            if (nc > g_lim.max_input) nc = g_lim.max_input;
            char *p = (char*)bc_raw_alloc((size_t)nc);
            memcpy(p, buf, (size_t)n);
            bc_raw_free(buf); buf = p; cap = nc;
        }
        int c = fgetc(stdin);
        if (c == EOF || c == '\n') break;
        buf[n++] = (char)c;
    }
    while (n > 0 && buf[n - 1] == '\r') n--;
    BStr r = bc_alloc_str(n);
    if (n) memcpy((char*)r.p, buf, (size_t)n);
    bc_raw_free(buf);
    return r;
}
int64_t bc_system(BStr cmd) {
    char *tmp = bc_cstr(cmd);
    int rc = system(tmp);
    bc_raw_free(tmp);
    return (int64_t)rc;
}
BStr bc_fmt(BStr f, BVal *args, int64_t n) {
    int64_t total = 0, used = 0;
    for (int64_t i = 0; i < f.n; i++) {
        if (f.p[i] == '{' && i + 1 < f.n && f.p[i + 1] == '}') {
            if (used < n) total += bc_val_str(args[used]).n;
            used++; i++;
        } else if (f.p[i] == '{' && i + 1 < f.n && f.p[i + 1] == '{') { total++; i++; }
        else if (f.p[i] == '}' && i + 1 < f.n && f.p[i + 1] == '}') { total++; i++; }
        else total++;
    }
    BStr r = bc_alloc_str(total); char *o = (char*)r.p;
    int64_t d = 0; used = 0;
    for (int64_t i = 0; i < f.n; i++) {
        if (f.p[i] == '{' && i + 1 < f.n && f.p[i + 1] == '}') {
            if (used < n) { BStr s = bc_val_str(args[used]); if (s.n) memcpy(o + d, s.p, (size_t)s.n); d += s.n; }
            used++; i++;
        } else if ((f.p[i] == '{' || f.p[i] == '}') && i + 1 < f.n && f.p[i + 1] == f.p[i]) { o[d++] = f.p[i]; i++; }
        else o[d++] = f.p[i];
    }
    r.n = d;
    return r;
}

static jmp_buf *g_jmp = NULL;      /* grows on demand up to `set maxtry` */
static int64_t g_jmp_cap = 0, g_depth = 0;
static BStr g_error = { "", 0 };
jmp_buf *bc_try_buf(void) {
    if (g_depth >= g_lim.max_try) bc_panic(bc_lit("try nesting too deep (set maxtry)", 33));
    if (g_depth >= g_jmp_cap) {
        int64_t nc = g_jmp_cap ? g_jmp_cap * 2 : 64;
        if (nc > g_lim.max_try) nc = g_lim.max_try;
        jmp_buf *p = (jmp_buf*)bc_raw_alloc((size_t)nc * sizeof(jmp_buf));
        if (g_jmp) { memcpy(p, g_jmp, (size_t)g_jmp_cap * sizeof(jmp_buf)); bc_raw_free(g_jmp); }
        g_jmp = p; g_jmp_cap = nc;
    }
    return &g_jmp[g_depth++];
}
void bc_try_leave(void) { if (g_depth > 0) g_depth--; }
void bc_throw(BStr msg) {
    g_error = msg;
    if (g_depth > 0) longjmp(g_jmp[g_depth - 1], 1);
    bc_panic(msg);
}
BStr bc_error(void) { return g_error; }

/* ---- v0.5: the "because" of the last branch that actually held ---- */
static BStr g_reason = { "", 0 };
BStr bc_reason(void) { return g_reason; }
BStr bc_set_reason(BStr s) { g_reason = s; return s; }

/* ---------------- HTTP ---------------- */
static char *bc_find_header_end(char *buf, int64_t n) {
    for (int64_t i = 0; i + 4 <= n; i++)
        if (buf[i] == '\r' && buf[i+1] == '\n' && buf[i+2] == '\r' && buf[i+3] == '\n') return buf + i;
    return NULL;
}
static int64_t bc_content_length(char *buf, int64_t n) {
    static const char key[] = "content-length:";
    const int64_t kn = (int64_t)(sizeof(key) - 1);
    for (int64_t i = 0; i + kn <= n; i++) {
        int match = 1;
        for (int64_t j = 0; j < kn; j++) {
            char c = buf[i + j];
            if (c >= 'A' && c <= 'Z') c = (char)(c + 32);
            if (c != key[j]) { match = 0; break; }
        }
        if (!match) continue;
        int64_t k = i + kn, v = 0, any = 0;
        while (k < n && (buf[k] == ' ' || buf[k] == '\t')) k++;
        while (k < n && buf[k] >= '0' && buf[k] <= '9') {
            any = 1;
            if (v < ((int64_t)1 << 40)) v = v * 10 + (buf[k] - '0');
            k++;
        }
        return any ? v : 0;
    }
    return 0;
}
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

    /* One reusable, growable request buffer. `set maxhttp` is the ceiling;
     * binary bodies with NUL bytes are handled with length-aware scanning. */
    size_t cap = (size_t)1 << 16;
    if (g_lim.max_http > 0 && (int64_t)cap > g_lim.max_http) cap = (size_t)g_lim.max_http;
    char *buf = (char*)bc_raw_alloc(cap + 1);
    for (;;) {
        bc_sock c = accept(srv, NULL, NULL);
        if (c == BC_INVALID) continue;
        int64_t total = 0, need = -1;
        for (;;) {
            if ((int64_t)cap - total - 1 <= 0) {
                if (g_lim.max_http > 0 && (int64_t)cap >= g_lim.max_http) break;
                int64_t nc = (int64_t)cap * 2;
                if (g_lim.max_http > 0 && nc > g_lim.max_http) nc = g_lim.max_http;
                char *p = (char*)bc_raw_alloc((size_t)nc + 1);
                if (!p) break;
                memcpy(p, buf, (size_t)total);
                bc_raw_free(buf); buf = p; cap = (size_t)nc;
            }
            int64_t room = (int64_t)cap - total - 1;
            int chunk = (int)(room > INT_MAX ? INT_MAX : room);
            int n = (int)recv(c, buf + total, (size_t)chunk, 0);
            if (n <= 0) break;
            total += n;
            buf[total] = 0;
            if (need < 0) {
                char *h = bc_find_header_end(buf, total);
                if (h) need = (int64_t)(h + 4 - buf) + bc_content_length(buf, (int64_t)(h - buf));
            }
            if (need >= 0 && total >= need) break;
        }
        buf[total] = 0;

        char *sp1 = (char*)memchr(buf, ' ', (size_t)total);
        char *sp2 = sp1 ? (char*)memchr(sp1 + 1, ' ', (size_t)(total - (sp1 - buf) - 1)) : NULL;
        char *hdr = bc_find_header_end(buf, total);
        BReq req;
        req.method = bc_lit(buf, sp1 ? (int64_t)(sp1 - buf) : 0);
        req.path   = bc_lit(sp1 ? sp1 + 1 : buf, (sp1 && sp2) ? (int64_t)(sp2 - sp1 - 1) : 0);
        req.body   = bc_lit(hdr ? hdr + 4 : buf, hdr ? (int64_t)(total - (int64_t)(hdr + 4 - buf)) : 0);

        size_t mark = bc_arena_mark();
        BRes res = handler(req);
        if (!res.type.p) res.type = bc_lit(BC_TEXT_TYPE, (int64_t)(sizeof(BC_TEXT_TYPE) - 1));
        char head[1024];
        int hn = snprintf(head, sizeof(head),
                          "HTTP/1.1 %d OK\r\nContent-Type: %.*s\r\nContent-Length: %lld\r\nConnection: close\r\n\r\n",
                          res.code, (int)res.type.n, res.type.p ? res.type.p : "",
                          (long long)(res.body.n > 0 ? res.body.n : 0));
        if (hn > 0) (void)send(c, head, (size_t)hn, 0);
        if (res.body.n > 0 && res.body.p) (void)send(c, res.body.p, (size_t)res.body.n, 0);
        bc_close(c);
        bc_arena_reset(mark);
    }
    bc_raw_free(buf);
    bc_close(srv);
#ifdef _WIN32
    WSACleanup();
#endif
}

/* ---------------- v0.4: arbitrary precision integers ----------------
 * Signed magnitude, base 1e9 little-endian limbs. Only entered when the
 * compiler detects a literal / expression outside the int64 range, or when
 * `set bigint on` asks for overflow-free arithmetic everywhere.
 */
struct bc_big { int sign; int64_t n, cap; uint32_t *v; };

static uint32_t *g_scratch = NULL;
static int64_t   g_scratch_cap = 0;

static uint32_t *big_scratch(int64_t n) {
    if (n > g_scratch_cap) {
        int64_t nc = g_scratch_cap ? g_scratch_cap : 64;
        while (nc < n) nc *= 2;
        uint32_t *p = (uint32_t*)bc_raw_alloc((size_t)nc * sizeof(uint32_t));
        if (g_scratch) bc_raw_free(g_scratch);
        g_scratch = p; g_scratch_cap = nc;
    }
    return g_scratch;
}
static BBig big_alloc(int64_t cap) {
    if (cap < 1) cap = 1;
    BBig b = (BBig)bc_raw_alloc(sizeof(struct bc_big));
    b->sign = 0; b->n = 0; b->cap = cap;
    b->v = (uint32_t*)bc_raw_alloc((size_t)cap * sizeof(uint32_t));
    return b;
}
static void big_fit(BBig b, int64_t need) {
    if (need <= b->cap) return;
    int64_t nc = b->cap > 0 ? b->cap : 1;
    while (nc < need) {
        if (nc > INT64_MAX / 2) { nc = need; break; }
        nc *= 2;
    }
    uint32_t *nv = (uint32_t*)bc_raw_alloc((size_t)nc * sizeof(uint32_t));
    if (b->n) memcpy(nv, b->v, (size_t)b->n * sizeof(uint32_t));
    bc_raw_free(b->v);
    b->v = nv; b->cap = nc;
}
static void big_norm(BBig b) {
    while (b->n > 0 && b->v[b->n - 1] == 0) b->n--;
    if (!b->n) b->sign = 0;
}
static BBig big_clone(BBig a) {
    if (!a) return big_alloc(1);
    BBig r = big_alloc(a->n > 0 ? a->n : 1);
    r->sign = a->sign; r->n = a->n;
    if (a->n) memcpy(r->v, a->v, (size_t)a->n * sizeof(uint32_t));
    return r;
}
static int big_cmp_abs(BBig a, BBig b) {
    if (a->n != b->n) return a->n > b->n ? 1 : -1;
    for (int64_t i = a->n - 1; i >= 0; i--)
        if (a->v[i] != b->v[i]) return a->v[i] > b->v[i] ? 1 : -1;
    return 0;
}
static BBig big_add_abs(BBig a, BBig b) {
    int64_t n = a->n > b->n ? a->n : b->n;
    BBig r = big_alloc(n + 1);
    uint64_t carry = 0;
    for (int64_t i = 0; i < n; i++) {
        uint64_t cur = carry + (i < a->n ? a->v[i] : 0) + (i < b->n ? b->v[i] : 0);
        r->v[i] = (uint32_t)(cur % BC_BIG_BASE64);
        carry = cur / BC_BIG_BASE64;
    }
    r->n = n;
    if (carry) r->v[r->n++] = (uint32_t)carry;
    big_norm(r);
    return r;
}
static void big_sub_abs_inplace(BBig a, BBig b) {   /* |a| >= |b| */
    int64_t borrow = 0;
    for (int64_t i = 0; i < a->n; i++) {
        int64_t cur = (int64_t)a->v[i] - (i < b->n ? (int64_t)b->v[i] : 0) - borrow;
        if (cur < 0) { cur += (int64_t)BC_BIG_BASE64; borrow = 1; } else borrow = 0;
        a->v[i] = (uint32_t)cur;
    }
    big_norm(a);
}
static BBig big_mul_small(BBig a, uint32_t m) {
    BBig r = big_alloc(a->n + 2);
    uint64_t carry = 0;
    for (int64_t i = 0; i < a->n; i++) {
        uint64_t cur = (uint64_t)a->v[i] * m + carry;
        r->v[i] = (uint32_t)(cur % BC_BIG_BASE64);
        carry = cur / BC_BIG_BASE64;
    }
    r->n = a->n;
    while (carry) { r->v[r->n++] = (uint32_t)(carry % BC_BIG_BASE64); carry /= BC_BIG_BASE64; }
    r->sign = a->sign; big_norm(r);
    return r;
}
/* compare |b|*m with |r| without allocating a temporary BBig */
static int big_mul_small_cmp(BBig b, uint32_t m, BBig r) {
    int64_t n = b->n;
    uint32_t *t = big_scratch(n + 2);
    uint64_t carry = 0;
    for (int64_t i = 0; i < n; i++) {
        uint64_t cur = (uint64_t)b->v[i] * m + carry;
        t[i] = (uint32_t)(cur % BC_BIG_BASE64);
        carry = cur / BC_BIG_BASE64;
    }
    int64_t tn = n;
    while (carry) { t[tn++] = (uint32_t)(carry % BC_BIG_BASE64); carry /= BC_BIG_BASE64; }
    while (tn > 0 && t[tn - 1] == 0) tn--;
    if (tn != r->n) return tn > r->n ? 1 : -1;
    for (int64_t i = tn - 1; i >= 0; i--)
        if (t[i] != r->v[i]) return t[i] > r->v[i] ? 1 : -1;
    return 0;
}
/* |r| -= |b|*d, digit by digit (r >= b*d guaranteed by the caller) */
static void big_sub_mul_inplace(BBig r, BBig b, uint32_t d) {
    uint64_t carry = 0;
    int64_t borrow = 0;
    for (int64_t i = 0; i < r->n; i++) {
        uint64_t sub = (i < b->n ? (uint64_t)b->v[i] * d : 0) + carry;
        carry = sub / BC_BIG_BASE64;
        int64_t cur = (int64_t)r->v[i] - (int64_t)(sub % BC_BIG_BASE64) - borrow;
        if (cur < 0) { cur += (int64_t)BC_BIG_BASE64; borrow = 1; } else borrow = 0;
        r->v[i] = (uint32_t)cur;
    }
    big_norm(r);
}
static BBig big_mul(BBig a, BBig b) {
    if (!a->n || !b->n) return big_alloc(1);
    BBig r = big_alloc(a->n + b->n + 2);
    r->n = a->n + b->n + 1;
    memset(r->v, 0, (size_t)r->n * sizeof(uint32_t));
    for (int64_t i = 0; i < a->n; i++) {
        uint64_t carry = 0;
        for (int64_t j = 0; j < b->n; j++) {
            uint64_t cur = (uint64_t)r->v[i + j] + (uint64_t)a->v[i] * b->v[j] + carry;
            r->v[i + j] = (uint32_t)(cur % BC_BIG_BASE64);
            carry = cur / BC_BIG_BASE64;
        }
        int64_t k = i + b->n;
        while (carry) {
            uint64_t cur = (uint64_t)r->v[k] + carry;
            r->v[k] = (uint32_t)(cur % BC_BIG_BASE64);
            carry = cur / BC_BIG_BASE64;
            k++;
        }
    }
    r->sign = a->sign * b->sign;
    big_norm(r);
    return r;
}
static void big_divmod_abs(BBig a, BBig b, BBig *quo, BBig *rem) {
    BBig q = big_alloc(a->n + 1);
    q->n = a->n;
    memset(q->v, 0, (size_t)q->n * sizeof(uint32_t));
    BBig r = big_alloc(b->n + 2);
    for (int64_t i = a->n - 1; i >= 0; i--) {
        /* r = r * BASE + a[i] */
        big_fit(r, r->n + 2);
        for (int64_t k = r->n; k > 0; k--) r->v[k] = r->v[k - 1];
        r->v[0] = a->v[i];
        r->n++;
        big_norm(r);
        uint32_t lo = 0, hi = BC_BIG_BASE - 1, d = 0;
        while (lo <= hi) {
            uint32_t mid = lo + (hi - lo) / 2;
            if (big_mul_small_cmp(b, mid, r) <= 0) { d = mid; lo = mid + 1; }
            else { if (mid == 0) break; hi = mid - 1; }
        }
        q->v[i] = d;
        if (d) big_sub_mul_inplace(r, b, d);
    }
    big_norm(q); big_norm(r);
    *quo = q; *rem = r;
}
static void big_divmod(BBig a, BBig b, BBig *q, BBig *r) {
    if (!b || !b->n) {
        bc_panic(bc_lit("division by zero (big integer)", 30));
        *q = big_alloc(1); *r = big_alloc(1);
        return;
    }
    big_divmod_abs(a, b, q, r);
    if ((*q)->n) (*q)->sign = a->sign * b->sign;
    if ((*r)->n) (*r)->sign = a->sign;
}

BBig bc_big_i(int64_t v) {
    BBig b = big_alloc(3);
    uint64_t u = v < 0 ? (uint64_t)(-(v + 1)) + 1 : (uint64_t)v;
    b->sign = v < 0 ? -1 : (v > 0 ? 1 : 0);
    while (u) { b->v[b->n++] = (uint32_t)(u % BC_BIG_BASE64); u /= BC_BIG_BASE64; }
    big_norm(b);
    return b;
}
BBig bc_big_lit(const char *s, int64_t n) {
    BBig r = big_alloc(n / 9 + 2);
    if (!s || n <= 0) return r;
    int64_t i = 0;
    while (i < n && (s[i] == ' ' || s[i] == '\t')) i++;
    int sign = 1;
    if (i < n && (s[i] == '-' || s[i] == '+')) { if (s[i] == '-') sign = -1; i++; }
    int base = 10;
    if (i + 2 <= n && s[i] == '0') {
        char p = s[i + 1];
        if (p == 'x' || p == 'X') { base = 16; i += 2; }
        else if (p == 'b' || p == 'B') { base = 2; i += 2; }
        else if (p == 'o' || p == 'O') { base = 8; i += 2; }
    }
    if (base != 10) {
        r->sign = sign;
        for (; i < n; i++) {
            char c = s[i];
            if (c == '_') continue;
            int d = (c >= '0' && c <= '9') ? c - '0' :
                    (c >= 'a' && c <= 'f') ? c - 'a' + 10 :
                    (c >= 'A' && c <= 'F') ? c - 'A' + 10 : -1;
            if (d < 0 || d >= base) break;
            /* r = r*base + d : one extra limb, never touches a's storage */
            uint64_t carry = (uint64_t)d;
            for (int64_t k = 0; k < r->n; k++) {
                uint64_t cur = (uint64_t)r->v[k] * (uint32_t)base + carry;
                r->v[k] = (uint32_t)(cur % BC_BIG_BASE64);
                carry = cur / BC_BIG_BASE64;
            }
            big_fit(r, r->n + 2);
            while (carry) { r->v[r->n++] = (uint32_t)(carry % BC_BIG_BASE64); carry /= BC_BIG_BASE64; }
        }
    } else {
        int64_t end = n;
        while (end > i && (s[end - 1] < '0' || s[end - 1] > '9') && s[end - 1] != '_') end--;
        /* strip underscores by packing 9 decimal digits per limb from the right */
        char grp[16]; int64_t gn = 0;
        for (int64_t k = end - 1; k >= i; k--) {
            char c = s[k];
            if (c == '_') continue;
            if (c < '0' || c > '9') break;
            grp[gn++] = c;
            if (gn == 9) {
                uint32_t limb = 0;
                for (int64_t z = gn - 1; z >= 0; z--) limb = limb * 10 + (uint32_t)(grp[z] - '0');
                big_fit(r, r->n + 1);
                r->v[r->n++] = limb;
                gn = 0;
            }
        }
        if (gn) {
            uint32_t limb = 0;
            for (int64_t z = gn - 1; z >= 0; z--) limb = limb * 10 + (uint32_t)(grp[z] - '0');
            big_fit(r, r->n + 1);
            r->v[r->n++] = limb;
        }
        r->sign = sign;
    }
    big_norm(r);
    return r;
}
BBig bc_big_parse(BStr s) { return bc_big_lit(s.p, s.n < 0 ? 0 : s.n); }
BBig bc_big_clone(BBig a) { return big_clone(a); }
BBig bc_big_neg(BBig a) { BBig r = big_clone(a); r->sign = -r->sign; big_norm(r); return r; }
BBig bc_big_abs(BBig a) { BBig r = big_clone(a); if (r->sign < 0) r->sign = 1; return r; }
int bc_big_sign(BBig a) { return a ? a->sign : 0; }
int bc_big_cmp(BBig a, BBig b) {
    if (!a) a = big_alloc(1);
    if (!b) b = big_alloc(1);
    if (a->sign != b->sign) return a->sign > b->sign ? 1 : -1;
    int c = big_cmp_abs(a, b);
    return a->sign < 0 ? -c : c;
}
BBig bc_big_add(BBig a, BBig b) {
    if (!a->n) return big_clone(b);
    if (!b->n) return big_clone(a);
    BBig r;
    if (a->sign == b->sign) { r = big_add_abs(a, b); r->sign = a->sign; }
    else {
        int c = big_cmp_abs(a, b);
        if (c >= 0) { r = big_clone(a); big_sub_abs_inplace(r, b); r->sign = c ? a->sign : 0; }
        else { r = big_clone(b); big_sub_abs_inplace(r, a); r->sign = b->sign; }
    }
    big_norm(r);
    return r;
}
BBig bc_big_sub(BBig a, BBig b) { return bc_big_add(a, bc_big_neg(b)); }
BBig bc_big_mul(BBig a, BBig b) { return big_mul(a, b); }
BBig bc_big_div(BBig a, BBig b) { BBig q, r; big_divmod(a, b, &q, &r); return q; }
BBig bc_big_mod(BBig a, BBig b) { BBig q, r; big_divmod(a, b, &q, &r); return r; }
BBig bc_big_pow(BBig a, int64_t e) {
    BBig r = bc_big_i(1), base = big_clone(a);
    if (e < 0) return r;
    while (e > 0) {
        if (e & 1) r = big_mul(r, base);
        e >>= 1;
        if (e) base = big_mul(base, base);
    }
    return r;
}
BBig bc_big_shl(BBig a, int64_t n) {
    if (n < 0) return bc_big_shr(a, -n);
    if (n > 1000000) n = 1000000;
    return big_mul(a, bc_big_pow(bc_big_i(2), n));
}
BBig bc_big_shr(BBig a, int64_t n) {
    if (n < 0) return bc_big_shl(a, -n);
    if (n > 1000000) n = 1000000;
    return bc_big_div(a, bc_big_pow(bc_big_i(2), n));
}
int64_t bc_big_to_i(BBig a) {
    if (!a || !a->n) return 0;
    uint64_t v = 0;
    for (int64_t i = a->n - 1; i >= 0; i--) {
        if (v > ((uint64_t)INT64_MAX + 1 - a->v[i]) / BC_BIG_BASE64)
            return a->sign < 0 ? INT64_MIN : INT64_MAX;
        v = v * BC_BIG_BASE64 + a->v[i];
    }
    if (a->sign < 0) {
        if (v >= (uint64_t)INT64_MAX + 1) return INT64_MIN;
        return -(int64_t)v;
    }
    return (int64_t)v;
}
double bc_big_to_f(BBig a) {
    if (!a || !a->n) return 0.0;
    double v = 0;
    for (int64_t i = a->n - 1; i >= 0; i--) v = v * (double)BC_BIG_BASE + a->v[i];
    return a->sign < 0 ? -v : v;
}
BStr bc_big_str(BBig a) {
    if (!a || !a->n) return bc_lit("0", 1);
    BStr r = bc_alloc_str(a->n * 9 + 2);
    char *o = (char*)r.p; int64_t k = 0;
    if (a->sign < 0) o[k++] = '-';
    int left = (int)((int64_t)(a->n * 9 + 2) - k);
    k += snprintf(o + k, (size_t)left, "%u", a->v[a->n - 1]);
    for (int64_t i = a->n - 2; i >= 0; i--) {
        left = (int)((int64_t)(a->n * 9 + 2) - k);
        if (left > 0) k += snprintf(o + k, (size_t)left, "%09u", a->v[i]);
    }
    r.n = k;
    return r;
}
void bc_out_big(BBig a) { BStr s = bc_big_str(a); if (s.n) fwrite(s.p, 1, (size_t)s.n, stdout); }
int64_t bc_big_digits(BBig a) { BStr s = bc_big_str(a); return s.n; }
BBig bc_val_big(BVal v) {
    switch (v.t) {
        case BC_T_BIG: return v.v.big ? v.v.big : bc_big_i(0);
        case BC_T_F:   return bc_big_i((int64_t)v.v.f);
        case BC_T_S:   return bc_big_parse(v.v.s);
        default:       return bc_big_i(v.v.i);
    }
}
/* hex / bin of an arbitrary precision value (repeated division) */
BStr bc_big_base(BBig a, int base, BStr prefix) {
    const char *digits = "0123456789abcdef";
    if (base != 2 && base != 8 && base != 16) base = 16;
    BBig x = bc_big_abs(a);
    BBig d = bc_big_i(base);
    char *rev = (char*)bc_raw_alloc(64);
    int64_t rn = 0, cap = 64;
    do {
        BBig q, r; big_divmod(x, d, &q, &r);
        char ch = digits[(int)(r->n ? r->v[0] : 0) % base];
        if (rn + 1 >= cap) {
            int64_t nc = cap * 2;
            char *p = (char*)bc_raw_alloc((size_t)nc);
            memcpy(p, rev, (size_t)rn); bc_raw_free(rev); rev = p; cap = nc;
        }
        rev[rn++] = ch;
        x = q;
    } while (x->n > 0);
    int64_t neg = a->sign < 0 ? 1 : 0;
    BStr out = bc_alloc_str(prefix.n + neg + rn);
    char *o = (char*)out.p; int64_t k = 0;
    if (prefix.n && prefix.p) { memcpy(o, prefix.p, (size_t)prefix.n); k += prefix.n; }
    if (neg) o[k++] = '-';
    for (int64_t i = 0; i < rn; i++) o[k + i] = rev[rn - 1 - i];
    bc_raw_free(rev);
    return out;
}
BStr bc_big_hex(BBig a) { return bc_big_base(a, 16, bc_lit("0x", 2)); }
BStr bc_big_bin(BBig a) { return bc_big_base(a, 2, bc_lit("0b", 2)); }
