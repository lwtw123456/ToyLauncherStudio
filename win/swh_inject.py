"""SWH 运行时注入模块：只做 Win32/cffi ABI 的 SetWinEventHook(INCONTEXT) 注入。
不感知目标与载荷，boot DLL、完成事件格式均由调用方显式传入；
对外提供 inject(pid, boot_dll, ready_event_fmt)、find_target_process() 和 list_window_processes()。
"""
import os
import time
from pathlib import Path

from .winffi import ffi

k32 = ffi.dlopen("kernel32.dll")
u32 = ffi.dlopen("user32.dll")
win32u = ffi.dlopen("win32u.dll")

EVENT_MIN = 0x00000001
EVENT_MAX = 0x7FFFFFFF
WINEVENT_INCONTEXT = 0x00000004
DONT_RESOLVE_DLL_REFERENCES = 0x00000001
WM_SETTEXT = 0x000C
SMTO_ABORTIFHUNG = 0x0002
GW_OWNER = 4
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0
ERROR_ACCESS_DENIED = 5


class AlreadyLoadedError(RuntimeError):
    """目标进程内已经存在已启动的 boot 载荷。"""


class BootPayloadError(RuntimeError):
    """目标进程中的 boot 在运行入口脚本前启动失败。"""


def _ptr_int(value):
    return int(ffi.cast("uintptr_t", value)) if value else 0


def _wide(text: str):
    return ffi.new("wchar_t[]", text)


def make_unicode_string(path: str):
    buf = _wide(path)
    name = ffi.new("UNICODE_STRING *")
    name.Length = len(path) * 2
    name.MaximumLength = (len(path) + 1) * 2
    name.Buffer = ffi.cast("void *", buf)
    return name, buf


def enum_windows(pid: int):
    """目标进程的顶层可见无 owner 窗口（SWH 的 WM_SETTEXT 触发目标）。"""
    hwnds = []

    def enum_cb(hwnd, lparam):
        wpid = ffi.new("DWORD *")
        u32.GetWindowThreadProcessId(hwnd, wpid)
        if wpid[0] != pid or not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, GW_OWNER):
            return True
        hwnds.append(_ptr_int(hwnd))
        return True

    cb = ffi.callback("BOOL(void *, long long)", enum_cb)
    u32.EnumWindows(cb, 0)
    return hwnds


def trigger_title_event(pid: int):
    """给目标顶层窗口发 WM_SETTEXT（原样标题）触发 SWH 回调。返回 (窗口数, 是否触发)。"""
    hwnds = enum_windows(pid)
    for hwnd in hwnds:
        title = ffi.new("wchar_t[512]")
        n = u32.GetWindowTextW(ffi.cast("void *", hwnd), title, 512)
        if n == 0:
            continue
        result = ffi.new("ULONG_PTR *")
        lparam = int(ffi.cast("uintptr_t", title))
        ok = u32.SendMessageTimeoutW(
            ffi.cast("void *", hwnd), WM_SETTEXT, 0, lparam,
            SMTO_ABORTIFHUNG, 1000, result)
        if ok:
            return len(hwnds), True
    return len(hwnds), False


def swh_inject(pid: int, boot_dll, ready_event_fmt: str, timeout: float = 3.0,
               ready_timeout_ms: int = 15000):
    """唯一一次 SWH：映射 boot payload 并触发，等完成事件确认 payload 执行结束。"""
    boot_path = Path(boot_dll)
    if not boot_path.is_file():
        raise FileNotFoundError(str(boot_path))

    ready_name = ready_event_fmt.format(pid=pid)
    event_name = _wide(ready_name)
    ready = k32.CreateEventW(ffi.NULL, False, False, event_name)
    if not ready:
        raise OSError(f"CreateEventW failed: {k32.GetLastError()}")
    try:
        boot_text = _wide(str(boot_path))
        hmod = k32.LoadLibraryExW(boot_text, ffi.NULL, DONT_RESOLVE_DLL_REFERENCES)
        if not hmod:
            raise OSError(f"LoadLibraryExW({boot_path}) failed: {k32.GetLastError()}")
        hook_proc = k32.GetProcAddress(hmod, b"WinEventProc")
        if not hook_proc:
            raise RuntimeError("payload export WinEventProc not found")

        name, path_buf = make_unicode_string(str(boot_path))
        hook = win32u.NtUserSetWinEventHook(
            EVENT_MIN, EVENT_MAX, hmod, ffi.cast("void *", name), hook_proc, pid, 0,
            WINEVENT_INCONTEXT)
        if not hook:
            raise OSError(f"NtUserSetWinEventHook(boot) failed: {k32.GetLastError()}")
        try:
            triggered = False
            windows = 0
            deadline = time.time() + timeout
            while time.time() < deadline:
                windows, triggered = trigger_title_event(pid)
                if triggered:
                    break
                time.sleep(0.05)

            if not triggered:
                if windows == 0:
                    raise RuntimeError("目标进程没有带标题的顶层可见窗口")
                raise TimeoutError("触发失败：未找到可发送 WM_SETTEXT 的窗口")

            if k32.WaitForSingleObject(ready, ready_timeout_ms) != WAIT_OBJECT_0:
                raise TimeoutError(f"等待注入完成事件超时: {ready_name}")
        finally:
            win32u.NtUserUnhookWinEvent(hook)
    finally:
        k32.CloseHandle(ready)


def payload_loaded(pid: int, loaded_event_fmt: str) -> bool:
    """检查目标进程内是否已有 boot 载荷哨兵事件。"""
    name = _wide(loaded_event_fmt.format(pid=pid))
    handle = k32.OpenEventW(SYNCHRONIZE, False, name)
    if not handle:
        return k32.GetLastError() == ERROR_ACCESS_DENIED
    k32.CloseHandle(handle)
    return True


def boot_status_path(boot_dll, pid: int) -> Path:
    """boot 失败状态文件路径，与 native/python_bootstrap.cpp 中的约定一致。"""
    return Path(str(Path(boot_dll)) + f".status.{pid}")


def _read_boot_error(status_path: Path) -> str:
    try:
        text = status_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        text = ""
    return text or "未知 boot 初始化错误"


def inject(pid: int, boot_dll, ready_event_fmt: str, loaded_event_fmt: str | None = None):
    """对 pid 做一次 SWH 注入；检查已有载荷和 boot 失败状态后执行注入。"""
    boot_path = Path(boot_dll)
    status_path = boot_status_path(boot_path, pid)
    if loaded_event_fmt and payload_loaded(pid, loaded_event_fmt):
        if status_path.exists():
            raise BootPayloadError(
                f"目标进程载荷启动失败: {_read_boot_error(status_path)}；请重启目标进程")
        raise AlreadyLoadedError("目标进程已存在载荷，等待现有载荷自动连接")
    if status_path.exists():
        try:
            status_path.unlink()
        except OSError:
            pass
    swh_inject(pid, boot_path, ready_event_fmt)
    if status_path.exists():
        raise BootPayloadError(f"boot 初始化失败: {_read_boot_error(status_path)}")
    return {"name": boot_path.name}


def _process_image_name(handle) -> str:
    buf = ffi.new("wchar_t[1024]")
    size = ffi.new("DWORD *")
    size[0] = 1024
    if not k32.QueryFullProcessImageNameW(handle, 0, buf, size):
        return ""
    return ffi.unpack(buf, size[0])


def find_target_process(exe_name: str, window_title: str):
    """查找进程名为 exe_name 且存在指定标题可见顶层窗口的进程，返回 pid 或 None。"""
    target = None

    def enum_cb(hwnd, lparam):
        nonlocal target
        if target is not None:
            return False
        if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, GW_OWNER):
            return True
        title = ffi.new("wchar_t[256]")
        n = u32.GetWindowTextW(hwnd, title, 256)
        if n == 0 or ffi.unpack(title, n).strip() != window_title:
            return True
        pid = ffi.new("DWORD *")
        u32.GetWindowThreadProcessId(hwnd, pid)
        if not pid[0]:
            return True
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid[0])
        if not h:
            return True
        try:
            image = _process_image_name(h)
            if os.path.basename(image).lower() == exe_name.lower():
                target = pid[0]
                return False
        finally:
            k32.CloseHandle(h)
        return True

    cb = ffi.callback("BOOL(void *, long long)", enum_cb)
    u32.EnumWindows(cb, 0)
    return target


def list_window_processes():
    """枚举带标题的顶层可见窗口，按 pid 合并，返回 [(pid, exe, title), ...]。"""
    found = {}

    def enum_cb(hwnd, lparam):
        if not u32.IsWindowVisible(hwnd):
            return True
        title = ffi.new("wchar_t[512]")
        n = u32.GetWindowTextW(hwnd, title, 512)
        if n == 0:
            return True
        pid = ffi.new("DWORD *")
        u32.GetWindowThreadProcessId(hwnd, pid)
        if pid[0] and pid[0] not in found:
            found[pid[0]] = ffi.unpack(title, n)
        return True

    cb = ffi.callback("BOOL(void *, long long)", enum_cb)
    u32.EnumWindows(cb, 0)

    rows = []
    for pid, title in found.items():
        exe = ""
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if h:
            try:
                image = _process_image_name(h)
                if image:
                    exe = os.path.basename(image)
            finally:
                k32.CloseHandle(h)
        rows.append((pid, exe, title))
    rows.sort(key=lambda r: (r[1].lower(), r[0]))
    return rows