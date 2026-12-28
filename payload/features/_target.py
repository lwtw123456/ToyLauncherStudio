"""目标进程声明：切换游戏时在此填写进程名、窗口标题与启动路径解析方式。"""
import os
import time

EXE_NAME = "YuanShen.exe"
WINDOW_TITLE = "原神"
WINDOW_READY_DELAY = 3.0
_window_wait_started = False
_window_ready_at = None

HKEY_CURRENT_USER = 0xFFFFFFFF80000001
KEY_READ = 0x20019
REG_SZ = 1
REG_ROOT = r"Software\miHoYo\HYP"
REG_BRANCH = "hk4e_cn"
REG_VALUE = "GameInstallPath"
MAX_DEPTH = 6


def resolve_exe_path():
    from win.winffi import ffi

    advapi32 = ffi.dlopen("advapi32.dll")
    root = ffi.new("HKEY *")
    if advapi32.RegOpenKeyExW(
            ffi.cast("HKEY", HKEY_CURRENT_USER), REG_ROOT, 0, KEY_READ, root) != 0:
        return ""
    best = ["", 0]

    def scan(parent, depth):
        if depth > MAX_DEPTH:
            return
        index = 0
        while True:
            name = ffi.new("wchar_t[]", 256)
            length = ffi.new("DWORD *", 256)
            written = ffi.new("FILETIME *")
            if advapi32.RegEnumKeyExW(
                    parent, index, name, length, ffi.NULL, ffi.NULL, ffi.NULL, written) != 0:
                break
            key_name = ffi.string(name, length[0])
            child = ffi.new("HKEY *")
            if advapi32.RegOpenKeyExW(parent, key_name, 0, KEY_READ, child) == 0:
                if key_name.lower() == REG_BRANCH:
                    data = ffi.new("wchar_t[]", 4096)
                    size = ffi.new("DWORD *", ffi.sizeof(data))
                    value_type = ffi.new("DWORD *")
                    result = advapi32.RegQueryValueExW(
                        child[0], REG_VALUE, ffi.NULL, value_type,
                        ffi.cast("unsigned char *", data), size)
                    if (result == 0 and value_type[0] == REG_SZ
                            and size[0] > ffi.sizeof("wchar_t")):
                        value = ffi.string(data)
                        stamp = ((int(written.dwHighDateTime) << 32)
                                 | int(written.dwLowDateTime))
                        if value and (not best[0] or stamp > best[1]):
                            best[0] = value
                            best[1] = stamp
                scan(child[0], depth + 1)
                advapi32.RegCloseKey(child[0])
            index += 1

    try:
        scan(root[0], 0)
    finally:
        advapi32.RegCloseKey(root[0])
    if not best[0]:
        return ""
    return os.path.join(best[0], EXE_NAME)


def setup_ready(ctx):
    global _window_wait_started, _window_ready_at
    from payload import main_thread

    if not main_thread.ready():
        _window_wait_started = True
        _window_ready_at = None
        return False
    if not _window_wait_started:
        return True
    now = time.monotonic()
    if _window_ready_at is None:
        _window_ready_at = now
        return False
    return now - _window_ready_at >= WINDOW_READY_DELAY