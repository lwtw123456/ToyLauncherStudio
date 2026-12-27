#include "safetyhook_c.h"
#include <safetyhook.hpp>
#include <cstddef>
#include <new>
#include <utility>

struct sh_inline_hook { safetyhook::InlineHook hook; };
struct sh_mid_hook { safetyhook::MidHook hook; };

static_assert(sizeof(sh_xmm) == sizeof(safetyhook::Xmm), "sh_xmm layout mismatch");
#if defined(_M_X64) || defined(__x86_64__)
static_assert(sizeof(sh_context) == sizeof(safetyhook::Context64), "sh_context size mismatch");
static_assert(offsetof(sh_context, r15) == offsetof(safetyhook::Context64, r15), "r15 offset mismatch");
static_assert(offsetof(sh_context, rip) == offsetof(safetyhook::Context64, rip), "rip offset mismatch");
#else
static_assert(sizeof(sh_context) == sizeof(safetyhook::Context32), "sh_context size mismatch");
static_assert(offsetof(sh_context, eip) == offsetof(safetyhook::Context32, eip), "eip offset mismatch");
#endif

static int fail(sh_error* err, int code, uintptr_t ip = 0) noexcept {
    if (err) { err->code = code; err->ip = ip; }
    return code;
}

static int from_error(sh_error* err, const safetyhook::InlineHook::Error& e) noexcept {
    using E = safetyhook::InlineHook::Error;
    uintptr_t ip = 0;
    switch (e.type) {
    case E::FAILED_TO_DECODE_INSTRUCTION:
    case E::SHORT_JUMP_IN_TRAMPOLINE:
    case E::IP_RELATIVE_INSTRUCTION_OUT_OF_RANGE:
    case E::UNSUPPORTED_INSTRUCTION_IN_TRAMPOLINE:
    case E::FAILED_TO_UNPROTECT:
    case E::NOT_ENOUGH_SPACE:
        ip = reinterpret_cast<uintptr_t>(e.ip);
        break;
    default:
        break;
    }
    return fail(err, static_cast<int>(e.type) + 1, ip);
}

static int from_error(sh_error* err, const safetyhook::MidHook::Error& e) noexcept {
    if (e.type == safetyhook::MidHook::Error::BAD_INLINE_HOOK) {
        return from_error(err, e.inline_hook_error);
    }
    return fail(err, SH_ERR_BAD_ALLOCATION);
}

extern "C" {

uint32_t sh_abi_version(void) { return SH_ABI_VERSION; }

int sh_inline_create(void* target, void* detour, uint32_t flags, sh_inline_handle* out, sh_error* err) {
    if (!target || !detour || !out) return fail(err, SH_ERR_INVALID_ARG);
    *out = nullptr;
    try {
        auto result = safetyhook::InlineHook::create(
            target, detour, static_cast<safetyhook::InlineHook::Flags>(flags));
        if (!result) return from_error(err, result.error());
        *out = new sh_inline_hook{std::move(*result)};
        if (err) { err->code = SH_OK; err->ip = 0; }
        return SH_OK;
    } catch (...) {
        return fail(err, SH_ERR_EXCEPTION);
    }
}

void* sh_inline_original(sh_inline_handle h) {
    return (h && h->hook) ? reinterpret_cast<void*>(h->hook.trampoline().address()) : nullptr;
}

void* sh_inline_target(sh_inline_handle h) {
    return h ? static_cast<void*>(h->hook.target()) : nullptr;
}

void* sh_inline_detour(sh_inline_handle h) {
    return h ? static_cast<void*>(h->hook.destination()) : nullptr;
}

int sh_inline_enable(sh_inline_handle h, sh_error* err) {
    if (!h) return fail(err, SH_ERR_INVALID_ARG);
    try {
        auto r = h->hook.enable();
        if (!r) return from_error(err, r.error());
        if (err) { err->code = SH_OK; err->ip = 0; }
        return SH_OK;
    } catch (...) {
        return fail(err, SH_ERR_EXCEPTION);
    }
}

int sh_inline_disable(sh_inline_handle h, sh_error* err) {
    if (!h) return fail(err, SH_ERR_INVALID_ARG);
    try {
        auto r = h->hook.disable();
        if (!r) return from_error(err, r.error());
        if (err) { err->code = SH_OK; err->ip = 0; }
        return SH_OK;
    } catch (...) {
        return fail(err, SH_ERR_EXCEPTION);
    }
}

int sh_inline_enabled(sh_inline_handle h) {
    return h ? (h->hook.enabled() ? 1 : 0) : 0;
}

void sh_inline_destroy(sh_inline_handle h) {
    delete h;
}

int sh_mid_create(void* target, sh_mid_fn fn, uint32_t flags, sh_mid_handle* out, sh_error* err) {
    if (!target || !fn || !out) return fail(err, SH_ERR_INVALID_ARG);
    *out = nullptr;
    try {
        auto result = safetyhook::MidHook::create(
            target, reinterpret_cast<safetyhook::MidHookFn>(fn), static_cast<safetyhook::MidHook::Flags>(flags));
        if (!result) return from_error(err, result.error());
        *out = new sh_mid_hook{std::move(*result)};
        if (err) { err->code = SH_OK; err->ip = 0; }
        return SH_OK;
    } catch (...) {
        return fail(err, SH_ERR_EXCEPTION);
    }
}

int sh_mid_enable(sh_mid_handle h, sh_error* err) {
    if (!h) return fail(err, SH_ERR_INVALID_ARG);
    try {
        auto r = h->hook.enable();
        if (!r) return from_error(err, r.error());
        if (err) { err->code = SH_OK; err->ip = 0; }
        return SH_OK;
    } catch (...) {
        return fail(err, SH_ERR_EXCEPTION);
    }
}

int sh_mid_disable(sh_mid_handle h, sh_error* err) {
    if (!h) return fail(err, SH_ERR_INVALID_ARG);
    try {
        auto r = h->hook.disable();
        if (!r) return from_error(err, r.error());
        if (err) { err->code = SH_OK; err->ip = 0; }
        return SH_OK;
    } catch (...) {
        return fail(err, SH_ERR_EXCEPTION);
    }
}

int sh_mid_enabled(sh_mid_handle h) {
    return h ? (h->hook.enabled() ? 1 : 0) : 0;
}

void sh_mid_destroy(sh_mid_handle h) {
    delete h;
}

}