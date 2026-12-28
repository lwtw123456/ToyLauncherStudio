"""启动期注入模块：挂起创建目标进程，向主线程队列写入 LoadLibraryW APC 后恢复执行。

对外提供 launch_and_inject(exe_path, boot_dll, ready_event_fmt, ready_timeout_ms)
与 find_process(exe_name)。
"""
import os
from pathlib import Path

from .winffi import ffi

k32 = ffi.dlopen("kernel32.dll")

CREATE_SUSPENDED = 0x00000004
MEM_COMMIT = 0x00001000
MEM_RESERVE = 0x00002000
MEM_RELEASE = 0x00008000
PAGE_READWRITE = 0x04
TH32CS_SNAPPROCESS = 0x00000002
WAIT_TIMEOUT = 0x00000102
INVALID_HANDLE = 0xFFFFFFFFFFFFFFFF


def _ptr_int(value):
    return int(ffi.cast("uintptr_t", value)) if value else 0


def _wide(text: str):
    return ffi.new("wchar_t[]", text)


def find_process(exe_name: str):
    target = os.path.basename(str(exe_name)).lower()
    snapshot = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    handle = _ptr_int(snapshot)
    if not handle or handle == INVALID_HANDLE:
        return None
    try:
        entry = ffi.new("PROCESSENTRY32W *")
        entry.dwSize = ffi.sizeof("PROCESSENTRY32W")
        ok = k32.Process32FirstW(snapshot, entry)
        while ok:
            if ffi.string(entry.szExeFile).lower() == target:
                return int(entry.th32ProcessID)
            ok = k32.Process32NextW(snapshot, entry)
        return None
    finally:
        k32.CloseHandle(snapshot)


def launch_and_inject(exe_path, boot_dll, ready_event_fmt: str, ready_timeout_ms: int = 15000):
    exe = Path(exe_path)
    boot = Path(boot_dll)
    if not exe.is_file():
        raise FileNotFoundError(str(exe))
    if not boot.is_file():
        raise FileNotFoundError(str(boot))

    command_line = _wide(f'"{exe}"')
    startup = ffi.new("STARTUPINFOW *")
    startup.cb = ffi.sizeof("STARTUPINFOW")
    info = ffi.new("PROCESS_INFORMATION *")
    created = k32.CreateProcessW(
        _wide(str(exe)), command_line, ffi.NULL, ffi.NULL, False,
        CREATE_SUSPENDED, ffi.NULL, _wide(str(exe.parent)), startup, info)
    if not created:
        raise OSError(f"CreateProcessW({exe}) failed: {k32.GetLastError()}")

    process = info.hProcess
    thread = info.hThread
    pid = int(info.dwProcessId)
    event = None
    remote = ffi.NULL
    resumed = False
    loaded = False
    try:
        boot_text = str(boot)
        boot_buffer = _wide(boot_text)
        address_size = (len(boot_text) + 1) * ffi.sizeof("wchar_t")
        remote = k32.VirtualAllocEx(
            process, ffi.NULL, address_size, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
        if not remote:
            raise OSError(f"VirtualAllocEx failed: {k32.GetLastError()}")
        written = ffi.new("size_t *")
        if not k32.WriteProcessMemory(
                process, remote, boot_buffer, address_size, written) or written[0] != address_size:
            raise OSError(f"WriteProcessMemory failed: {k32.GetLastError()}")

        kernel = k32.GetModuleHandleW(_wide("kernel32.dll"))
        if not kernel:
            raise OSError(f"GetModuleHandleW(kernel32.dll) failed: {k32.GetLastError()}")
        load_library = k32.GetProcAddress(kernel, b"LoadLibraryW")
        if not load_library:
            raise RuntimeError("LoadLibraryW not found")
        if not k32.QueueUserAPC(
                load_library, thread, int(ffi.cast("uintptr_t", remote))):
            raise OSError(f"QueueUserAPC failed: {k32.GetLastError()}")

        ready_name = ready_event_fmt.format(pid=pid)
        event = k32.CreateEventW(ffi.NULL, False, False, _wide(ready_name))
        if not event:
            raise OSError(f"CreateEventW({ready_name}) failed: {k32.GetLastError()}")
        if k32.ResumeThread(thread) == 0xFFFFFFFF:
            raise OSError(f"ResumeThread failed: {k32.GetLastError()}")
        resumed = True

        handles = ffi.new("HANDLE[2]")
        handles[0] = process
        handles[1] = event
        waited = k32.WaitForMultipleObjects(2, handles, False, ready_timeout_ms)
        if waited == 0:
            raise RuntimeError("目标进程在启动期注入完成前退出")
        if waited == 1:
            loaded = True
            return pid
        if waited == WAIT_TIMEOUT:
            raise TimeoutError(f"等待启动期注入完成事件超时: {ready_name}")
        raise OSError(f"WaitForMultipleObjects failed: {k32.GetLastError()}")
    finally:
        if remote and (loaded or not resumed):
            k32.VirtualFreeEx(process, remote, 0, MEM_RELEASE)
        if event:
            k32.CloseHandle(event)
        if not resumed:
            k32.TerminateProcess(process, 1)
        k32.CloseHandle(thread)
        k32.CloseHandle(process)