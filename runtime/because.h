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

typedef union BVal {
    int64_t i;
    double  f;
    BStr    s;
    void   *p;
} BVal;
#define BC_I(x) ((BVal){ .i = (int64_t)(x) })
#define BC_F(x) ((BVal){ .f = (double)(x) })
#define BC_S(x) ((BVal){ .s = (x) })
#define BC_P(x) ((BVal){ .p = (void*)(x) })

typedef struct BList { BVal *v; int64_t n, cap; } BList;
typedef struct BRange { int64_t a, b; } BRange;

typedef struct BReq { BStr method, path, body; } BReq;
typedef struct BRes { int code; BStr body, type; } BRes;
typedef BRes (*BcHandler)(BReq);

/* ---- runtime init / allocation ---- */
enum { BC_ALLOC_ARENA = 0, BC_ALLOC_MANUAL = 1, BC_ALLOC_LIBC = 2 };
void     bc_init(int alloc_mode, int checks, size_t stack_size);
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

/* ---- math / time / files ---- */
int64_t  bc_pow(int64_t a, int64_t b);
int64_t  bc_time_ms(void);
void     bc_sleep(int64_t ms);
BStr     bc_file_read(BStr path);
int64_t  bc_file_write(BStr path, BStr data);
void     bc_panic(BStr msg);
void     bc_assert(int ok, BStr msg);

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
