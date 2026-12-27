/*
 * safetyhook_c.h - safetyhook v0.8.0 的 C ABI 封装（x86 / x86_64）
 * 句柄不透明；所有导出函数不抛异常，错误通过返回值 + sh_error 报告。
 */
#ifndef SAFETYHOOK_C_H
#define SAFETYHOOK_C_H

#include <stdint.h>

#if defined(_WIN32)
#  if defined(SH_STATIC)
#    define SH_API
#  elif defined(SH_BUILD_DLL)
#    define SH_API __declspec(dllexport)
#  else
#    define SH_API __declspec(dllimport)
#  endif
#else
#  define SH_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define SH_ABI_VERSION 1

typedef struct sh_inline_hook* sh_inline_handle;
typedef struct sh_mid_hook* sh_mid_handle;

typedef struct sh_error {
    int32_t   code;
    uintptr_t ip;
} sh_error;

enum sh_status {
    SH_OK = 0,
    SH_ERR_BAD_ALLOCATION               = 1,
    SH_ERR_FAILED_TO_DECODE_INSTRUCTION = 2,
    SH_ERR_SHORT_JUMP_IN_TRAMPOLINE     = 3,
    SH_ERR_IP_RELATIVE_OUT_OF_RANGE     = 4,
    SH_ERR_UNSUPPORTED_INSTRUCTION      = 5,
    SH_ERR_FAILED_TO_UNPROTECT          = 6,
    SH_ERR_NOT_ENOUGH_SPACE             = 7,
    SH_ERR_INVALID_ARG                  = -1,
    SH_ERR_EXCEPTION                    = -2
};

enum sh_inline_flags {
    SH_INLINE_DEFAULT        = 0,
    SH_INLINE_START_DISABLED = 1
};

enum sh_mid_flags {
    SH_MID_DEFAULT        = 0,
    SH_MID_START_DISABLED = 1
};

SH_API uint32_t sh_abi_version(void);

/* ---- inline hook ---- */

/* 创建后默认已启用；detour 为任意可调用地址（可为 C 函数或 ctypes 回调 thunk）。 */
SH_API int   sh_inline_create(void* target, void* detour, uint32_t flags, sh_inline_handle* out, sh_error* err);
/* 返回 trampoline 地址：按目标函数原签名调用即为“调原函数”。 */
SH_API void* sh_inline_original(sh_inline_handle h);
SH_API void* sh_inline_target(sh_inline_handle h);
SH_API void* sh_inline_detour(sh_inline_handle h);
SH_API int   sh_inline_enable(sh_inline_handle h, sh_error* err);
SH_API int   sh_inline_disable(sh_inline_handle h, sh_error* err);
SH_API int   sh_inline_enabled(sh_inline_handle h);
SH_API void  sh_inline_destroy(sh_inline_handle h);

/* ---- mid hook ---- */

typedef union sh_xmm {
    uint8_t  u8[16];
    uint16_t u16[8];
    uint32_t u32[4];
    uint64_t u64[2];
    float    f32[4];
    double   f64[2];
} sh_xmm;

#if defined(_M_X64) || defined(__x86_64__)
typedef struct sh_context {
    sh_xmm    xmm[16];
    uintptr_t rflags;
    uintptr_t r15, r14, r13, r12, r11, r10, r9, r8;
    uintptr_t rdi, rsi, rdx, rcx, rbx, rax, rbp, rsp, trampoline_rsp, rip;
} sh_context;
#elif defined(_M_IX86) || defined(__i386__)
typedef struct sh_context {
    sh_xmm    xmm[8];
    uintptr_t eflags;
    uintptr_t edi, esi, edx, ecx, ebx, eax, ebp, esp, trampoline_esp, eip;
} sh_context;
#else
#  error "safetyhook supports x86 / x86_64 only"
#endif

typedef void (*sh_mid_fn)(sh_context* ctx);

/* 回调在目标地址处、被替换指令执行前触发，可直接修改 ctx 中的寄存器。 */
SH_API int  sh_mid_create(void* target, sh_mid_fn fn, uint32_t flags, sh_mid_handle* out, sh_error* err);
SH_API int  sh_mid_enable(sh_mid_handle h, sh_error* err);
SH_API int  sh_mid_disable(sh_mid_handle h, sh_error* err);
SH_API int  sh_mid_enabled(sh_mid_handle h);
SH_API void sh_mid_destroy(sh_mid_handle h);

#ifdef __cplusplus
}
#endif

#endif