/* Because runtime - public C ABI.
 * Generated programs are plain C; this header is the only thing they need.
 */
#ifndef BECAUSE_H
#define BECAUSE_H

#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- primitive types (Because -> C, 1:1) ---- */
typedef int8_t   bc_i8;
typedef int16_t  bc_i16;
typedef int32_t  bc_i32;
typedef int64_t  bc_i64;
typedef uint8_t  bc_u8;
typedef uint16_t bc_u16;
typedef uint32_t bc_u32;
typedef uint64_t bc_u64;
typedef float    bc_f32;
typedef double   bc_f64;
typedef uint8_t  bc_byte;

/* ---- strings: pointer + length, no NUL dependency ---- */
typedef struct BStr { const char *p; int64_t n; } BStr;

/* ---- arbitrary precision integer (v0.4) ----
 * BBig is an opaque pointer to a signed base-1e9 limb vector. Native int64
 * arithmetic stays the fast path; the compiler promotes to BBig automatically
 * whenever a literal or a mixed expression leaves the 64-bit range. */
typedef struct bc_big *BBig;

/* Tagged dynamic value: the tag is what makes mixed lists, maps, fmt()
 * and `out` of a container element work without any type erasure at runtime. */
enum { BC_T_I = 1, BC_T_F = 2, BC_T_S = 3, BC_T_P = 4, BC_T_BIG = 5 };
typedef struct BVal {
    unsigned char t;
    union { int64_t i; double f; BStr s; void *p; BBig big; } v;
} BVal;
#define BC_I(x) ((BVal){ .t = BC_T_I, .v.i = (int64_t)(x) })
#define BC_F(x) ((BVal){ .t = BC_T_F, .v.f = (double)(x) })
#define BC_S(x) ((BVal){ .t = BC_T_S, .v.s = (x) })
#define BC_P(x) ((BVal){ .t = BC_T_P, .v.p = (void*)(x) })
#define BC_BIG(x) ((BVal){ .t = BC_T_BIG, .v.big = (BBig)(x) })

typedef struct BList { BVal *v; int64_t n, cap; } BList;
typedef struct BMap  { BVal *k, *v; int64_t n, cap; } BMap;
typedef struct BRange { int64_t a, b; } BRange;

typedef struct BReq { BStr method, path, body; } BReq;
typedef struct BRes { int code; BStr body, type; } BRes;
typedef BRes (*BcHandler)(BReq);

/* ---- runtime init / allocation ---- */
enum { BC_ALLOC_ARENA = 0, BC_ALLOC_MANUAL = 1, BC_ALLOC_LIBC = 2 };
void     bc_init(int alloc_mode, int checks, size_t stack_size);
/* Every runtime ceiling is a `set` key in the source language. The defaults
 * are deliberately enormous; they only exist to stop runaway allocations. */
void     bc_limits(int64_t max_str, int64_t max_list, int64_t max_input,
                   int64_t max_http, int64_t max_path, int64_t max_try,
                   int64_t max_arena);
void    *bc_alloc(size_t n);          /* arena bump (or libc, per config) */
void    *bc_raw_alloc(size_t n);      /* always malloc */
void     bc_raw_free(void *p);
size_t   bc_arena_mark(void);
void     bc_arena_reset(size_t mark);

/* ---- strings ---- */
BStr     bc_lit(const char *s, int64_t n);
BStr     bc_alloc_str(int64_t n);
BStr     bc_cat(BStr a, BStr b);
int      bc_eq(BStr a, BStr b);
BStr     bc_str_i(int64_t v);
BStr     bc_str_f(double v);
BStr     bc_str_b(int v);
BStr     bc_str_ptr(const void *v);
int64_t  bc_parse_i(BStr s);
double   bc_parse_f(BStr s);
int64_t  bc_len(BStr s);
BStr     bc_sub(BStr s, int64_t from, int64_t to);

/* ---- output ---- */
void     bc_out_i(int64_t v);
void     bc_out_f(double v);
void     bc_out_b(int v);
void     bc_out_s(BStr v);
void     bc_out_ptr(const void *v);
void     bc_out_sep(void);
void     bc_out_nl(void);

/* ---- lists / ranges ---- */
BList    bc_list_make(BVal *items, int64_t n);
void     bc_list_push(BList *l, BVal v);
BList    bc_list_append(BList l, BVal v);
BVal     bc_list_get(BList l, int64_t i);
int64_t  bc_list_len(BList l);
BRange   bc_range(int64_t a, int64_t b);

/* ---- v0.2: more string / math / system builtins ---- */
BStr     bc_upper(BStr s);
BStr     bc_lower(BStr s);
BStr     bc_trim(BStr s);
BStr     bc_repeat(BStr s, int64_t n);
BStr     bc_replace(BStr s, BStr from, BStr to);
int64_t  bc_find(BStr s, BStr needle);
int      bc_starts(BStr s, BStr p);
int      bc_ends(BStr s, BStr p);
BList    bc_split(BStr s, BStr sep);
BStr     bc_join(BList l, BStr sep);
int64_t  bc_abs(int64_t v);
int64_t  bc_min(int64_t a, int64_t b);
int64_t  bc_max(int64_t a, int64_t b);
int64_t  bc_clamp(int64_t v, int64_t lo, int64_t hi);
double   bc_sqrt(double v);
int64_t  bc_rand(void);
void     bc_seed(int64_t s);
BStr     bc_env(BStr name);
void     bc_exit(int64_t code);

/* ---- v0.3: tagged values / maps / slices / formatting / exceptions ---- */
BStr     bc_val_str(BVal v);
int      bc_val_eq(BVal a, BVal b);
BMap     bc_map_make(BVal *keys, BVal *vals, int64_t n);
int      bc_map_has(BMap m, BVal k);
BStr     bc_map_get_s(BMap m, BVal k);
int64_t  bc_map_get_i(BMap m, BVal k);
BMap     bc_map_put(BMap m, BVal k, BVal v);
BList    bc_map_keys(BMap m);
BStr     bc_char_at(BStr s, int64_t i);
int64_t  bc_ord(BStr s);
BStr     bc_chr(int64_t n);
BStr     bc_hex(int64_t n);
BStr     bc_bin(int64_t n);
BStr     bc_rev(BStr s);
int64_t  bc_count(BStr s, BStr p);
BStr     bc_pad(BStr s, int64_t n, BStr c, int left);
int64_t  bc_cmp(BStr a, BStr b);
int64_t  bc_list_get_i(BList l, int64_t i);
BStr     bc_list_get_s(BList l, int64_t i);
BList    bc_list_slice(BList l, int64_t a, int64_t b);
BStr     bc_list_first_s(BList l);
BStr     bc_list_last_s(BList l);
BList    bc_list_pop(BList l);
int64_t  bc_list_sum_i(BList l);
BList    bc_list_sort_s(BList l);
BList    bc_list_range(int64_t a, int64_t b);
int      bc_list_has_i(BList l, int64_t v);
int      bc_list_has_s(BList l, BStr v);
int      bc_in_str(BStr s, BStr p);
int64_t  bc_coalesce_i(int64_t a, int64_t b);
BStr     bc_coalesce_s(BStr a, BStr b);
BStr     bc_input(void);
int64_t  bc_system(BStr cmd);
BStr     bc_fmt(BStr f, BVal *args, int64_t n);
jmp_buf *bc_try_buf(void);
void     bc_try_leave(void);
void     bc_throw(BStr msg);
BStr     bc_error(void);
/* ---- v0.5: causal introspection ("why did this happen?") ---- */
BStr     bc_reason(void);            /* most recently established reason */
BStr     bc_set_reason(BStr s);     /* annotate a reason, returns s */
/* setjmp must be invoked in the generated function itself, hence a macro */
#define  BC_TRY (setjmp(*bc_try_buf()))

/* ---- math / time / files ---- */
int64_t  bc_pow(int64_t a, int64_t b);
int64_t  bc_time_ms(void);
void     bc_sleep(int64_t ms);
BStr     bc_file_read(BStr path);
int64_t  bc_file_write(BStr path, BStr data);
void     bc_panic(BStr msg);
void     bc_assert(int ok, BStr msg);

/* ---- v0.4: arbitrary precision integers ---- */
BBig     bc_big_i(int64_t v);
BBig     bc_big_lit(const char *s, int64_t n);   /* signed decimal string */
BBig     bc_big_parse(BStr s);
BBig     bc_big_clone(BBig a);
BBig     bc_big_neg(BBig a);
BBig     bc_big_add(BBig a, BBig b);
BBig     bc_big_sub(BBig a, BBig b);
BBig     bc_big_mul(BBig a, BBig b);
BBig     bc_big_div(BBig a, BBig b);
BBig     bc_big_mod(BBig a, BBig b);
BBig     bc_big_pow(BBig a, int64_t e);
BBig     bc_big_shl(BBig a, int64_t n);
BBig     bc_big_shr(BBig a, int64_t n);
BBig     bc_big_abs(BBig a);
int      bc_big_cmp(BBig a, BBig b);
int      bc_big_sign(BBig a);
int64_t  bc_big_to_i(BBig a);
double   bc_big_to_f(BBig a);
BStr     bc_big_str(BBig a);
void     bc_out_big(BBig a);
BBig     bc_val_big(BVal v);
int64_t  bc_big_digits(BBig a);
BStr     bc_big_base(BBig a, int base, BStr prefix);
BStr     bc_big_hex(BBig a);
BStr     bc_big_bin(BBig a);

/* ---- argv ---- */
void     bc_args_init(int argc, char **argv);
int64_t  bc_argc(void);
BStr     bc_arg(int64_t i);

/* ---- HTTP server (backend) ---- */
BStr     bc_req_path(BReq r);
BStr     bc_req_method(BReq r);
BStr     bc_req_body(BReq r);
BRes     bc_res_text(int code, BStr body);
BRes     bc_res_json(int code, BStr body);
void     bc_serve(int port, BcHandler handler);

#ifdef __cplusplus
}
#endif
#endif /* BECAUSE_H */
