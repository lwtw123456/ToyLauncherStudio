"""目标进程主线程任务调度：把任务投递到目标窗口消息循环执行并同步等待结果。

对应参考实现的主线程调度语义：窗口枚举与 WndProc 子类化、按需窗口发现、
单槽位任务状态、序号丢弃过期消息、调用线程与窗口线程相同时直接执行。
"""
from __future__ import annotations

import asyncio
import itertools
import threading

from payload import scheduler
from win.winffi import ffi

__all__ = ["MainThreadError", "DEFAULT_TIMEOUT_MS", "start", "ready", "run"]

WM_NCDESTROY = 0x0082
GA_ROOT = 2
GW_OWNER = 4
GWL_EXSTYLE = -20
GWLP_WNDPROC = -4
WS_EX_TOOLWINDOW = 0x80
DEFAULT_TIMEOUT_MS = 2000

_k32 = ffi.dlopen("kernel32.dll")
_u32 = ffi.dlopen("user32.dll")
_current_pid = int(_k32.GetCurrentProcessId())

_run_message_name = ffi.new("wchar_t[]", "ToyLauncher.MainThread.Run.v1")
_old_proc_prop = ffi.new("wchar_t[]", "ToyLauncher.MainThread.OldProc")
_hooked_prop = ffi.new("wchar_t[]", "ToyLauncher.MainThread.Hooked")

_start_lock = threading.Lock()
_state_lock = threading.Lock()
_scan_lock = threading.Lock()

_started = False
_run_message = 0
_slot = None
_sequence_counter = itertools.count(1)
_target_hwnd = 0
_wndproc_cb = None
_wndproc_addr = 0


class MainThreadError(RuntimeError):
    """主线程任务调度失败；code 为 unavailable / busy / timeout。"""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(message or code)


def _ptr_int(value) -> int:
    return int(ffi.cast("uintptr_t", value)) if value else 0


def _old_proc(hwnd) -> int:
    return _ptr_int(_u32.GetPropW(hwnd, _old_proc_prop))


def _complete_pending(error, hwnd_key):
    done = None
    with _state_lock:
        slot = _slot
        if slot is not None and slot["phase"] == "queued" and slot["hwnd"] == hwnd_key:
            slot["phase"] = "done"
            slot["task"] = None
            slot["value"] = None
            slot["error"] = error
            done = slot["done"]
    if done is not None:
        done.set()


def _run_queued(sequence: int):
    with _state_lock:
        slot = _slot
        if slot is None or slot["phase"] != "queued" or slot["sequence"] != sequence:
            return
        slot["phase"] = "running"
        task = slot["task"]
        slot["task"] = None

    value = None
    error = None
    try:
        value = task()
    except BaseException as exc:
        error = exc

    with _state_lock:
        slot["phase"] = "done"
        slot["value"] = value
        slot["error"] = error
        done = slot["done"]
    done.set()


def _wndproc(hwnd, message: int, wparam: int, lparam: int):
    if _run_message and message == _run_message:
        _run_queued(wparam)
        return 0

    old = _old_proc(hwnd)
    if message == WM_NCDESTROY:
        key = _ptr_int(hwnd)
        with _state_lock:
            global _target_hwnd
            if _target_hwnd == key:
                _target_hwnd = 0
        _complete_pending(MainThreadError("unavailable", "目标窗口已销毁"), key)
        _u32.RemovePropW(hwnd, _hooked_prop)
        _u32.RemovePropW(hwnd, _old_proc_prop)
        if old:
            _u32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, old)
            return _u32.CallWindowProcW(ffi.cast("void *", old), hwnd, message, wparam, lparam)
        return _u32.DefWindowProcW(hwnd, message, wparam, lparam)

    if old:
        return _u32.CallWindowProcW(ffi.cast("void *", old), hwnd, message, wparam, lparam)
    return _u32.DefWindowProcW(hwnd, message, wparam, lparam)


def _wndproc_entry(hwnd, message, wparam, lparam):
    try:
        return _wndproc(hwnd, int(message), int(wparam), int(lparam))
    except Exception:
        old = _old_proc(hwnd)
        if old:
            return _u32.CallWindowProcW(ffi.cast("void *", old), hwnd, message, wparam, lparam)
        return _u32.DefWindowProcW(hwnd, message, wparam, lparam)


def _hook_window(hwnd_key: int) -> bool:
    hwnd = ffi.cast("void *", hwnd_key)
    if not hwnd_key or not _u32.IsWindow(hwnd):
        return False
    if _u32.GetPropW(hwnd, _hooked_prop):
        return True

    current = int(_u32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC))
    if current <= 0:
        return False
    if current == _wndproc_addr:
        return True

    if not _u32.SetPropW(hwnd, _old_proc_prop, ffi.cast("void *", current)):
        return False

    _k32.SetLastError(0)
    replaced = int(_u32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, _wndproc_addr))
    if replaced <= 0 and _k32.GetLastError() != 0:
        _u32.RemovePropW(hwnd, _old_proc_prop)
        return False

    _u32.SetPropW(hwnd, _hooked_prop, ffi.cast("void *", 1))
    return True


def _refresh_windows():
    global _target_hwnd
    with _scan_lock:
        candidates = []

        def enum_cb(hwnd, lparam):
            try:
                key = _ptr_int(hwnd)
                if not key:
                    return True
                pid = ffi.new("DWORD *")
                _u32.GetWindowThreadProcessId(hwnd, pid)
                if pid[0] != _current_pid:
                    return True
                if _ptr_int(_u32.GetAncestor(hwnd, GA_ROOT)) != key:
                    return True
                if not _u32.IsWindowVisible(hwnd):
                    return True
                if _u32.GetWindow(hwnd, GW_OWNER):
                    return True
                exstyle = int(_u32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)) & 0xFFFFFFFF
                if exstyle & WS_EX_TOOLWINDOW:
                    return True
                if _u32.IsIconic(hwnd):
                    area = 0
                else:
                    rect = ffi.new("RECT *")
                    if not _u32.GetClientRect(hwnd, rect):
                        return True
                    width = rect.right - rect.left
                    height = rect.bottom - rect.top
                    if width <= 0 or height <= 0:
                        return True
                    area = width * height
                candidates.append((key, area))
            except Exception:
                pass
            return True

        cb = ffi.callback("BOOL(void *, long long)", enum_cb)
        _u32.EnumWindows(cb, 0)

        best = 0
        best_area = -1
        best_direct = False
        for hwnd_key, area in candidates:
            if not _hook_window(hwnd_key):
                continue
            hwnd = ffi.cast("void *", hwnd_key)
            direct = int(_u32.GetWindowLongPtrW(hwnd, GWLP_WNDPROC)) == _wndproc_addr
            if best == 0 or (direct and not best_direct) or (direct == best_direct and area > best_area):
                best = hwnd_key
                best_area = area
                best_direct = direct

        with _state_lock:
            _target_hwnd = best


async def _scan_until_window():
    while True:
        _refresh_windows()
        with _state_lock:
            if _target_hwnd:
                return
        await asyncio.sleep(0.05)


def start() -> bool:
    global _started, _run_message, _wndproc_cb, _wndproc_addr
    with _start_lock:
        if _started:
            return True
        message = _u32.RegisterWindowMessageW(_run_message_name)
        if not message:
            raise OSError(f"RegisterWindowMessageW failed: {_k32.GetLastError()}")
        _wndproc_cb = ffi.callback(
            "long long(void *, unsigned int, unsigned long long, long long)",
            _wndproc_entry)
        _wndproc_addr = int(ffi.cast("uintptr_t", _wndproc_cb))
        _run_message = int(message)
        _started = True
        try:
            _refresh_windows()
        except Exception:
            _started = False
            _run_message = 0
            raise
        with _state_lock:
            found = bool(_target_hwnd)
        if not found:
            scheduler.submit(_scan_until_window())
        return True


def ready() -> bool:
    if not _started or not _run_message:
        return False
    with _state_lock:
        hwnd_key = _target_hwnd
    if hwnd_key and _u32.IsWindow(ffi.cast("void *", hwnd_key)):
        return True
    _refresh_windows()
    with _state_lock:
        return bool(_target_hwnd)


def run(task, timeout_ms: int = DEFAULT_TIMEOUT_MS):
    if not callable(task):
        raise TypeError("task must be callable")
    if not _started or not _run_message:
        raise MainThreadError("unavailable", "主线程调度尚未启动")

    try:
        timeout_s = max(0.0, float(timeout_ms) / 1000.0)
    except (TypeError, ValueError):
        raise TypeError("timeout_ms must be a number") from None

    with _state_lock:
        hwnd_key = _target_hwnd
    if not hwnd_key or not _u32.IsWindow(ffi.cast("void *", hwnd_key)):
        _refresh_windows()
        with _state_lock:
            hwnd_key = _target_hwnd
    if not hwnd_key:
        raise MainThreadError("unavailable", "没有可用的目标窗口")

    hwnd = ffi.cast("void *", hwnd_key)
    window_thread = int(_u32.GetWindowThreadProcessId(hwnd, ffi.NULL))
    if window_thread and window_thread == int(_k32.GetCurrentThreadId()):
        return task()

    sequence = next(_sequence_counter) & 0xFFFFFFFF
    done = threading.Event()
    with _state_lock:
        global _slot
        if _slot is not None:
            if _slot["phase"] == "done":
                _slot = None
            else:
                raise MainThreadError("busy", "主线程已有任务正在执行")
        _slot = {
            "phase": "queued",
            "sequence": sequence,
            "hwnd": hwnd_key,
            "task": task,
            "done": done,
            "value": None,
            "error": None,
        }

    if not _u32.PostMessageW(hwnd, _run_message, sequence, 0):
        with _state_lock:
            if _slot is not None and _slot["sequence"] == sequence:
                _slot = None
        raise MainThreadError("unavailable", "投递主线程任务失败")

    try:
        signaled = done.wait(timeout_s)
    except BaseException:
        with _state_lock:
            slot = _slot
            if slot is not None and slot["sequence"] == sequence and slot["phase"] == "queued":
                _slot = None
        raise

    with _state_lock:
        slot = _slot
        if signaled and slot is not None and slot["sequence"] == sequence and slot["phase"] == "done":
            value = slot["value"]
            error = slot["error"]
            _slot = None
            completed = True
        else:
            if slot is not None and slot["sequence"] == sequence and slot["phase"] == "queued":
                _slot = None
            completed = False

    if completed:
        if error is not None:
            raise error
        return value
    raise MainThreadError("timeout", "等待主线程任务超时")