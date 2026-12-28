"""Hook 能力统一封装：safetyhook_c.dll 的 cffi ABI 绑定、普通 inline/mid Hook 装饰器，以及同地址共享 Hub。

SharedInlineHook 采用中间件链，订阅者签名 handler(next, *args) -> result；
SharedMidHook 支持多个订阅者依次修改上下文。物理钩子在首个订阅者激活时
创建并启用，最后一个订阅者正常关闭时停用并释放地址；异常按订阅者隔离并自动熔断。
熔断发生在钩子回调内，先做逻辑停用，物理钩子留到后续正常停用或重新激活时回收。

用法:
    import safetyhook_c as sh

    @sh.inline_hook(target_addr, "int (*)(int, int)")
    def my_detour(a, b):
        return my_detour.original(a * 2, b * 2)

    @sh.mid_hook(address)
    def my_mid(ctx):          # ctx: cdata ShContext *
        ctx.rcx += 1

    hub = sh.SharedInlineHook("sharedHook", address, "void (*)(void *, float)")
"""
from __future__ import annotations

import itertools
import os
import threading
from pathlib import Path

from win.winffi import ffi

__all__ = [
    "ShError", "ShXmm", "ShContext", "abi_version", "SH_ABI_VERSION",
    "inline_hook", "mid_hook",
    "SH_INLINE_DEFAULT", "SH_INLINE_START_DISABLED",
    "SH_MID_DEFAULT", "SH_MID_START_DISABLED",
    "ErrorCode",
    "SharedHookError", "HookConflictError", "Subscriber",
    "SharedInlineHook", "SharedMidHook", "MAX_FAULTS",
]

SH_ABI_VERSION = 1
SH_INLINE_DEFAULT = 0
SH_INLINE_START_DISABLED = 1
SH_MID_DEFAULT = 0
SH_MID_START_DISABLED = 1

ErrorCode = {
    0: "SH_OK",
    1: "SH_ERR_BAD_ALLOCATION",
    2: "SH_ERR_FAILED_TO_DECODE_INSTRUCTION",
    3: "SH_ERR_SHORT_JUMP_IN_TRAMPOLINE",
    4: "SH_ERR_IP_RELATIVE_OUT_OF_RANGE",
    5: "SH_ERR_UNSUPPORTED_INSTRUCTION",
    6: "SH_ERR_FAILED_TO_UNPROTECT",
    7: "SH_ERR_NOT_ENOUGH_SPACE",
    -1: "SH_ERR_INVALID_ARG",
    -2: "SH_ERR_EXCEPTION",
}


def _find_dll() -> Path:
    env = os.environ.get("SAFETYHOOK_C_DLL")
    candidates = []
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve().parent
    candidates += [here.parent / "bin" / "safetyhook_c.dll"]
    for p in candidates:
        if p.is_file():
            return p
    raise FileNotFoundError("safetyhook_c.dll not found; set SAFETYHOOK_C_DLL")


if ffi.sizeof("void *") != 8:
    raise ImportError("safetyhook_c only supports 64-bit Windows")

ShError = ffi.typeof("ShError")
ShXmm = ffi.typeof("ShXmm")
ShContext = ffi.typeof("ShContext")
assert ffi.sizeof(ShContext) == 408, ffi.sizeof(ShContext)

_lib = ffi.dlopen(str(_find_dll()))


def abi_version() -> int:
    return _lib.sh_abi_version()


_actual_abi = abi_version()
if _actual_abi != SH_ABI_VERSION:
    raise OSError(
        f"safetyhook_c.dll ABI mismatch: expected {SH_ABI_VERSION}, got {_actual_abi}")


def _check(rc: int, err, what: str) -> None:
    if rc == 0:
        return
    name = ErrorCode.get(rc, f"UNKNOWN({rc})")
    raise OSError(f"{what} failed: {name}, ip={err.ip:#x}")


_hub_counter = itertools.count()
_address_lock = threading.RLock()
_inline_states = {}
_mid_states = {}
_direct_inline = {}
_direct_mid = {}
_retired = []


def _check_direct_address_locked(address, owner):
    if address in _direct_inline or address in _inline_states:
        raise HookConflictError(f"{owner}: 地址 {address:#x} 已被 inline 钩子占用")
    if address in _direct_mid or address in _mid_states:
        raise HookConflictError(f"{owner}: 地址 {address:#x} 已被 mid 钩子占用")


def _create_inline_hook(target_addr, cdecl, flags, fn):
    cb = ffi.callback(cdecl, fn)
    err = ffi.new("ShError *")
    out = ffi.new("void **")
    rc = _lib.sh_inline_create(
        ffi.cast("void *", int(target_addr)), ffi.cast("void *", cb),
        flags, out, err)
    _check(rc, err, "sh_inline_create")
    fn._cb, fn._handle = cb, out[0]
    fn.original = ffi.cast(cdecl, _lib.sh_inline_original(fn._handle))

    def enable():
        e = ffi.new("ShError *")
        _check(_lib.sh_inline_enable(fn._handle, e), e, "sh_inline_enable")

    def disable():
        e = ffi.new("ShError *")
        _check(_lib.sh_inline_disable(fn._handle, e), e, "sh_inline_disable")

    def enabled():
        return bool(_lib.sh_inline_enabled(fn._handle))

    def remove():
        if fn._handle:
            if enabled():
                disable()
            _retired.append((fn._handle, fn._cb, fn.original, fn))
            fn._handle = None
            fn._cb = None

    fn.enable, fn.disable, fn.enabled, fn.remove = enable, disable, enabled, remove
    return fn._handle


def inline_hook(target_addr: int, cdecl: str, flags: int = 0):
    """装饰器：安装 inline hook，被装饰函数即 detour。

    cdecl 为函数指针 C 声明，例如 "void (*)(void *, float)"。
    被装饰函数会获得:
      .original  - 同签名的可调用 cdata，调用它即调原函数（trampoline）
      .enable() / .disable() / .enabled() / .remove()
    """

    def deco(fn):
        address = int(target_addr)
        owner = getattr(fn, "__name__", "inline")
        with _address_lock:
            _check_direct_address_locked(address, owner)
            handle = _create_inline_hook(address, cdecl, flags, fn)
            _direct_inline[address] = handle
        raw_remove = fn.remove

        def remove():
            with _address_lock:
                raw_remove()
                _direct_inline.pop(address, None)

        fn.remove = remove
        return fn

    return deco


def _create_mid_hook(target_addr, flags, fn):
    cb = ffi.callback("void (*)(ShContext *)", fn)
    err = ffi.new("ShError *")
    out = ffi.new("void **")
    rc = _lib.sh_mid_create(
        ffi.cast("void *", int(target_addr)), ffi.cast("void *", cb),
        flags, out, err)
    _check(rc, err, "sh_mid_create")
    fn._cb, fn._handle = cb, out[0]

    def enable():
        e = ffi.new("ShError *")
        _check(_lib.sh_mid_enable(fn._handle, e), e, "sh_mid_enable")

    def disable():
        e = ffi.new("ShError *")
        _check(_lib.sh_mid_disable(fn._handle, e), e, "sh_mid_disable")

    def enabled():
        return bool(_lib.sh_mid_enabled(fn._handle))

    def remove():
        if fn._handle:
            if enabled():
                disable()
            _retired.append((fn._handle, fn._cb, fn))
            fn._handle = None
            fn._cb = None

    fn.enable, fn.disable, fn.enabled, fn.remove = enable, disable, enabled, remove
    return fn._handle


def mid_hook(target_addr: int, flags: int = 0):
    """装饰器：在 target_addr 处安装 mid hook，回调接收 cdata ShContext *。

    被装饰函数会获得 .enable() / .disable() / .enabled() / .remove()。
    """

    def deco(fn):
        address = int(target_addr)
        owner = getattr(fn, "__name__", "mid")
        with _address_lock:
            _check_direct_address_locked(address, owner)
            handle = _create_mid_hook(address, flags, fn)
            _direct_mid[address] = handle
        raw_remove = fn.remove

        def remove():
            with _address_lock:
                raw_remove()
                _direct_mid.pop(address, None)

        fn.remove = remove
        return fn

    return deco


MAX_FAULTS = 3


class SharedHookError(RuntimeError):
    pass


class HookConflictError(SharedHookError):
    pass


class Subscriber:
    """单个功能对共享钩子的订阅，可独立开关。"""

    def __init__(self, hub, name, handler, on_error=None):
        self.hub = hub
        self.name = name
        self.handler = handler
        self.on_error = on_error
        self.active = False
        self.faulted = False
        self.faults = 0
        self._closed = False

    @property
    def is_active(self):
        return self.active and not self.faulted

    def enable(self):
        self.hub._activate(self)
        return self

    def disable(self):
        self.hub._deactivate(self, reset_faults=True)
        return self

    def set_active(self, active):
        return self.enable() if active else self.disable()

    def close(self):
        self.hub._close_subscriber(self)
        return self


class _HubBase:
    def __init__(self, name, target):
        self.name = name
        self._target = target
        self._order = next(_hub_counter)
        self._lock = threading.RLock()
        self._subscribers = ()
        self._state = None
        self._active_count = 0

    def _resolve_address(self):
        try:
            value = self._target() if callable(self._target) else self._target
        except Exception as exc:
            raise SharedHookError(f"{self.name}: 解析钩子地址失败: {exc}") from exc
        if not value:
            raise SharedHookError(f"{self.name}: 钩子地址未找到")
        return int(value)

    def subscribe(self, name, handler, on_error=None):
        if not callable(handler):
            raise TypeError("handler 必须可调用")
        sub = Subscriber(self, name, handler, on_error)
        with self._lock:
            self._subscribers = self._subscribers + (sub,)
        return sub

    def close(self):
        with self._lock:
            subscribers = self._subscribers
        for sub in subscribers:
            sub.close()

    def _release_state_locked(self):
        state = self._state
        if state is None:
            return
        with _address_lock:
            state.remove_hub(self)
            self._state = None
            if not state.hubs:
                if self._state_map.get(state.address) is state:
                    self._state_map.pop(state.address, None)
                try:
                    state.close_hook()
                finally:
                    _retired.append(state)

    def _remove_subscriber(self, sub):
        with self._lock:
            self._subscribers = tuple(x for x in self._subscribers if x is not sub)
            if not self._subscribers:
                self._release_state_locked()

    def _close_subscriber(self, sub):
        with self._lock:
            if sub._closed:
                return
            sub._closed = True
            try:
                self._deactivate(sub, reset_faults=True)
            finally:
                self._remove_subscriber(sub)

    @property
    def subscribers(self):
        return self._subscribers

    @property
    def subscriber_count(self):
        with self._lock:
            return len(self._subscribers)

    @property
    def address(self):
        state = self._state
        return state.address if state is not None else 0

    @property
    def is_enabled(self):
        return self._active_count > 0

    def _activate(self, sub):
        with self._lock:
            if sub._closed:
                raise RuntimeError(f"订阅已关闭: {sub.name}")
            sub.faulted = False
            sub.faults = 0
            if sub.active:
                return
            with _address_lock:
                state = self._ensure_state_locked()
                state.ensure_hook(self.name)
                sub.active = True
                self._active_count += 1
                state.active_total += 1

    def _deactivate(self, sub, *, faulted=False, reset_faults=False, disable_physical=True):
        with self._lock:
            if reset_faults:
                sub.faulted = False
                sub.faults = 0
            if faulted:
                if sub.faults < MAX_FAULTS:
                    return
                sub.faulted = True
            with _address_lock:
                if sub.active:
                    sub.active = False
                    self._active_count -= 1
                    state = self._state
                    if state is not None:
                        state.active_total -= 1
                state = self._state
                if disable_physical and state is not None and state.active_total == 0:
                    state.disable_hook(self.name)


class _SharedStateBase:
    def __init__(self, address):
        self.address = address
        self.hubs = ()
        self.active_total = 0
        self.hook = None

    def add_hub(self, hub):
        hubs = list(self.hubs)
        if hub not in hubs:
            hubs.append(hub)
        hubs.sort(key=lambda item: item._order)
        self.hubs = tuple(hubs)

    def remove_hub(self, hub):
        self.hubs = tuple(item for item in self.hubs if item is not hub)

    def close_hook(self):
        if self.hook is not None:
            self.disable_hook(f"{self.address:#x}")

    def _entries(self):
        entries = []
        for hub in self.hubs:
            for sub in hub._subscribers:
                if sub.active and not sub.faulted:
                    entries.append((hub, sub))
        return entries

    def _record_fault(self, hub, sub, exc):
        with hub._lock:
            sub.faults += 1
            reached_limit = sub.faults >= MAX_FAULTS
        if sub.on_error is not None:
            try:
                sub.on_error(sub.name, exc)
            except Exception:
                pass
        if reached_limit:
            hub._deactivate(sub, faulted=True, disable_physical=False)


class _InlineSharedState(_SharedStateBase):
    def __init__(self, address, signature):
        super().__init__(address)
        self.signature = signature
        self.original = None

    def ensure_hook(self, label):
        if self.hook is None:
            def detour(*args):
                return self.dispatch(args)

            try:
                _create_inline_hook(
                    self.address, self.signature, SH_INLINE_START_DISABLED, detour)
            except Exception as exc:
                raise SharedHookError(f"{label}: 创建 inline 钩子失败: {exc}") from exc
            self.hook = detour
            self.original = detour.original
        if not self.hook.enabled():
            try:
                self.hook.enable()
            except Exception as exc:
                raise SharedHookError(f"{label}: 启用 inline 钩子失败: {exc}") from exc

    def disable_hook(self, label):
        if self.hook is not None and self.hook.enabled():
            try:
                self.hook.disable()
            except Exception as exc:
                raise SharedHookError(f"{label}: 停用 inline 钩子失败: {exc}") from exc

    def dispatch(self, args):
        return self._invoke(self._entries(), 0, args)

    def _invoke(self, entries, index, args):
        while index < len(entries):
            hub, sub = entries[index]
            if not sub.active or sub.faulted:
                index += 1
                continue
            next_index = index + 1
            next_called = False
            next_result = None

            def next_fn(*next_args, _index=next_index):
                nonlocal next_called, next_result
                next_result = self._invoke(entries, _index, next_args)
                next_called = True
                return next_result

            try:
                result = sub.handler(next_fn, *args)
            except Exception as exc:
                self._record_fault(hub, sub, exc)
                if next_called:
                    return next_result
                index += 1
                continue
            sub.faults = 0
            return result
        return self.original(*args)


class _MidSharedState(_SharedStateBase):
    def ensure_hook(self, label):
        if self.hook is None:
            def detour(ctx):
                self.dispatch(ctx)

            try:
                _create_mid_hook(self.address, SH_MID_START_DISABLED, detour)
            except Exception as exc:
                raise SharedHookError(f"{label}: 创建 mid 钩子失败: {exc}") from exc
            self.hook = detour
        if not self.hook.enabled():
            try:
                self.hook.enable()
            except Exception as exc:
                raise SharedHookError(f"{label}: 启用 mid 钩子失败: {exc}") from exc

    def disable_hook(self, label):
        if self.hook is not None and self.hook.enabled():
            try:
                self.hook.disable()
            except Exception as exc:
                raise SharedHookError(f"{label}: 停用 mid 钩子失败: {exc}") from exc

    def dispatch(self, ctx):
        for hub, sub in self._entries():
            try:
                sub.handler(ctx)
            except Exception as exc:
                self._record_fault(hub, sub, exc)
            else:
                sub.faults = 0


class SharedInlineHook(_HubBase):
    """共享 inline 钩子 Hub；target 可为地址或延迟解析地址的函数，signature 为 C 函数指针声明。"""

    _state_map = _inline_states

    def __init__(self, name, target, signature):
        super().__init__(name, target)
        self.signature = signature

    @property
    def original(self):
        state = self._state
        return state.original if state is not None else None

    def _ensure_state_locked(self):
        address = self._resolve_address()
        if address in _mid_states or address in _direct_mid:
            raise HookConflictError(f"{self.name}: 地址 {address:#x} 已被 mid 钩子占用")
        if address in _direct_inline:
            raise HookConflictError(f"{self.name}: 地址 {address:#x} 已被独立 inline 钩子占用")
        state = _inline_states.get(address)
        if state is None:
            state = _InlineSharedState(address, self.signature)
            _inline_states[address] = state
        elif state.signature != self.signature:
            raise SharedHookError(f"{self.name}: 地址 {address:#x} 的 inline 钩子签名不一致")
        if self._state is not state:
            state.add_hub(self)
            self._state = state
        return state


class SharedMidHook(_HubBase):
    """共享 mid 钩子 Hub；target 可为地址或延迟解析地址的函数。"""

    _state_map = _mid_states

    def __init__(self, name, target):
        super().__init__(name, target)

    def _ensure_state_locked(self):
        address = self._resolve_address()
        if address in _inline_states or address in _direct_inline:
            raise HookConflictError(f"{self.name}: 地址 {address:#x} 已被 inline 钩子占用")
        if address in _direct_mid:
            raise HookConflictError(f"{self.name}: 地址 {address:#x} 已被独立 mid 钩子占用")
        state = _mid_states.get(address)
        if state is None:
            state = _MidSharedState(address)
            _mid_states[address] = state
        if self._state is not state:
            state.add_hub(self)
            self._state = state
        return state