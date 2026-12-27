r"""winmem - Windows 进程内内存底层能力（cffi ABI，64 位）

公开接口：
    module_base(name=None)                    模块基址；None 为当前进程主模块
    find(sig, module=None, executable_only=False)  找第一个特征码命中地址
    scan(sig, module=None, executable_only=False)  找全部命中地址
    is_readable(address, size)                地址范围是否可读
    read_bytes(address, size)                 读内存字节
    write_bytes(address, data, size=None)     写内存字节
    patch(address, data, *, enable=True)      创建可启停/回滚的补丁对象
    PatchError                                操作失败异常

特征码支持空格分隔或连续 hex，`?`/`??` 与半字节通配（如 `4?`）。
补丁数据支持 bytes、bytearray、memoryview 或 "90 90" 这类 hex 字符串
（hex token 允许 `+5` / `-0` 简写）。

用法::

    from win.winmem import find, patch

    addr = find("48 8B 05 ? ? ? ? 48 85 C0", module="YuanShen.exe", executable_only=True)
    p = patch(addr, "90 90")            # 默认立即生效
    p.disable()                         # 还原
    p.enable()                          # 再打上

    with patch(addr, b"\x90\x90"):      # 离开自动还原
        ...
"""

from __future__ import annotations

import re
import threading

from .winffi import ffi

__all__ = [
    "module_base",
    "find",
    "scan",
    "is_readable",
    "read_bytes",
    "write_bytes",
    "patch",
    "PatchError",
]

# ---------------------------------------------------------------------------
# 常量与 Win32 绑定
# ---------------------------------------------------------------------------

MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE = 0x10
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_GUARD = 0x100

_READABLE_PROTECTIONS = frozenset((
    PAGE_READONLY, PAGE_READWRITE, PAGE_WRITECOPY,
    PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY,
))
_EXECUTABLE = frozenset((PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY))
_EXECUTABLE_PROTECTIONS = frozenset((
    PAGE_EXECUTE, PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY,
))
_WRITABLE_PROTECTIONS = frozenset((
    PAGE_READWRITE, PAGE_WRITECOPY, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY,
))
_HEX = frozenset("0123456789ABCDEF")
_CHUNK = 1 << 16
_MAX_ADDRESS = 0xFFFFFFFFFFFFFFFF

if ffi.sizeof("void *") != 8:
    raise ImportError("winmem only supports 64-bit Windows")

_k32 = ffi.dlopen("kernel32.dll")


def _ptr_int(value):
    return int(ffi.cast("uintptr_t", value)) if value else 0


class PatchError(RuntimeError):
    """内存读取、写入或补丁操作失败。"""


def _base_protection(protection: int) -> int:
    return protection & 0xFF


def _is_executable_protection(protection: int) -> bool:
    if protection & (PAGE_GUARD | PAGE_NOACCESS):
        return False
    return _base_protection(protection) in _EXECUTABLE_PROTECTIONS


def _is_writable_protection(protection: int) -> bool:
    return _base_protection(protection) in _WRITABLE_PROTECTIONS


def _query(address: int) -> object | None:
    mbi = ffi.new("MEMORY_BASIC_INFORMATION *")
    if not _k32.VirtualQuery(ffi.cast("void *", int(address)), mbi,
                             ffi.sizeof("MEMORY_BASIC_INFORMATION")):
        return None
    return mbi


def _check_accessible(address: int, size: int) -> object | None:
    """校验 [address, address+size) 落在单个可读、已提交、非 GUARD 的 region 内。"""
    if address <= 0 or size <= 0:
        return None
    mbi = _query(address)
    if mbi is None or mbi.State != MEM_COMMIT:
        return None
    if mbi.Protect & PAGE_GUARD:
        return None
    if _base_protection(mbi.Protect) not in _READABLE_PROTECTIONS:
        return None
    base = _ptr_int(mbi.BaseAddress)
    offset = address - base
    if offset < 0 or offset > mbi.RegionSize or size > mbi.RegionSize - offset:
        return None
    return mbi


# ---------------------------------------------------------------------------
# 模块基址 / 内存区域
# ---------------------------------------------------------------------------


def module_base(name: str | None = None) -> int:
    """返回已加载模块基址；name=None 返回当前进程主模块；找不到返回 0。"""
    if name is None:
        handle = _k32.GetModuleHandleW(ffi.NULL)
    else:
        handle = _k32.GetModuleHandleW(ffi.new("wchar_t[]", name))
        if not handle and not name.lower().endswith(".dll"):
            handle = _k32.GetModuleHandleW(ffi.new("wchar_t[]", name + ".dll"))
    return _ptr_int(handle)


def _iter_regions(module=None, executable_only=False):
    """枚举可扫描区域，产出 (base, size)。"""
    hmod = None
    if module is not None:
        hmod = module if isinstance(module, int) else module_base(module)
        if not hmod:
            raise ValueError(f"模块未加载: {module!r}")
    addr = 0
    while True:
        m = ffi.new("MEMORY_BASIC_INFORMATION *")
        if not _k32.VirtualQuery(ffi.cast("void *", addr), m,
                                 ffi.sizeof("MEMORY_BASIC_INFORMATION")):
            break
        base = _ptr_int(m.BaseAddress)
        nxt = base + m.RegionSize
        if nxt <= addr:
            break
        addr = nxt
        prot = _base_protection(m.Protect)
        if m.State != MEM_COMMIT or prot not in _READABLE_PROTECTIONS or (m.Protect & PAGE_GUARD):
            continue
        if executable_only and prot not in _EXECUTABLE:
            continue
        if hmod is not None and _ptr_int(m.AllocationBase) != hmod:
            continue
        yield base, m.RegionSize


# ---------------------------------------------------------------------------
# 特征码扫描
# ---------------------------------------------------------------------------


def _nibble_class(tok: str) -> bytes:
    hi, lo = tok[0], tok[1]
    if hi == "?":
        vals = [(h << 4) | int(lo, 16) for h in range(16)]
    else:
        base = int(hi, 16) << 4
        vals = [base | l for l in range(16)]
    return b"[" + b"".join(re.escape(bytes([v])) for v in vals) + b"]"


def _parse_pattern(sig: str) -> list[str]:
    s = sig.strip()
    if not s:
        raise ValueError("特征码为空")
    if any(c.isspace() for c in s):
        toks = s.split()
    else:
        if len(s) % 2:
            raise ValueError(f"hex 串长度必须是偶数: {sig!r}")
        toks = [s[i:i + 2] for i in range(0, len(s), 2)]
    out = []
    for t in toks:
        t = t.upper()
        if t == "?":
            t = "??"
        if len(t) != 2 or any(c not in _HEX and c != "?" for c in t):
            raise ValueError(f"非法 token {t!r}: {sig!r}")
        out.append(t)
    return out


def _compile_sig(sig):
    if isinstance(sig, (bytes, bytearray, memoryview)):
        pat = bytes(sig)
        if not pat:
            raise ValueError("特征码为空")
        return re.compile(re.escape(pat), re.DOTALL), len(pat)
    if not isinstance(sig, str):
        raise TypeError("sig 必须是 str 或 bytes")
    toks = _parse_pattern(sig)
    parts = []
    for t in toks:
        if t == "??":
            parts.append(b".")
        elif "?" not in t:
            parts.append(re.escape(bytes([int(t, 16)])))
        else:
            parts.append(_nibble_class(t))
    return re.compile(b"".join(parts), re.DOTALL), len(toks)


def _finditer_overlap(rx, buf):
    pos = 0
    while True:
        m = rx.search(buf, pos)
        if m is None:
            return
        yield m.start()
        pos = m.start() + 1


def _read_chunks(base, size, length):
    """按块读取并留 overlap 防跨块漏；读取失败则跳过该块。"""
    chunk = max(_CHUNK, length)
    off = 0
    while off < size:
        n = min(chunk, size - off)
        try:
            buf = bytes(ffi.buffer(ffi.cast("char *", base + off), n))
        except (OSError, ValueError):
            off += n
            continue
        yield off, buf
        if off + n >= size:
            break
        off += max(1, n - (length - 1))


def scan(sig, module=None, executable_only=False) -> list[int]:
    """扫描进程内存（或指定模块），返回全部命中地址（升序、去重）。"""
    rx, length = sig if isinstance(sig, tuple) else _compile_sig(sig)
    hits = set()
    for base, size in _iter_regions(module, executable_only):
        for off, buf in _read_chunks(base, size, length):
            for pos in _finditer_overlap(rx, buf):
                hits.add(base + off + pos)
    return sorted(hits)


def find(sig, module=None, executable_only=False) -> int | None:
    """返回第一个命中的绝对地址（按地址升序），没有返回 None。"""
    rx, length = sig if isinstance(sig, tuple) else _compile_sig(sig)
    for base, size in _iter_regions(module, executable_only):
        for off, buf in _read_chunks(base, size, length):
            m = rx.search(buf)
            if m:
                return base + off + m.start()
    return None


# ---------------------------------------------------------------------------
# 内存读取 / 写入
# ---------------------------------------------------------------------------


def _read_bytes(address: int, size: int) -> bytes | None:
    if _check_accessible(address, size) is None:
        return None
    try:
        return bytes(ffi.buffer(ffi.cast("char *", address), size))
    except (OSError, ValueError):
        return None


def is_readable(address: int, size: int) -> bool:
    """[address, address+size) 是否可安全读取。"""
    return _check_accessible(int(address or 0), int(size or 0)) is not None


def read_bytes(address: int, size: int) -> bytes:
    """读取本进程内存，失败抛 PatchError。"""
    data = _read_bytes(int(address), int(size))
    if data is None:
        raise PatchError(f"failed to read {size} bytes at {int(address):#x}")
    return data


def _hex_digit(char: str) -> int:
    if "0" <= char <= "9":
        return ord(char) - ord("0")
    if "A" <= char <= "F":
        return ord(char) - ord("A") + 10
    if "a" <= char <= "f":
        return ord(char) - ord("a") + 10
    return -1


def _parse_hex(text: str) -> bytes:
    out = bytearray()
    for token in text.split():
        if len(token) != 2:
            raise PatchError(f"invalid hex token: {token!r}")
        first, second = token[0], token[1]
        if first in "+-":
            value = _hex_digit(second)
            if value < 0 or (first == "-" and value != 0):
                raise PatchError(f"invalid hex token: {token!r}")
            out.append(value)
        else:
            high = _hex_digit(first)
            low = _hex_digit(second)
            if high < 0 or low < 0:
                raise PatchError(f"invalid hex token: {token!r}")
            out.append(high * 16 + low)
    return bytes(out)


def _coerce_bytes(value: bytes | bytearray | memoryview | str) -> bytes:
    if isinstance(value, str):
        return _parse_hex(value)
    if isinstance(value, bytes):
        return value
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    raise TypeError("expected bytes-like object or hex string")


def _safe_write(address: int, data: bytes | bytearray | memoryview | str) -> tuple[bool, bool]:
    """写入内存，返回 (是否已尝试拷贝, 是否完全成功)。"""
    payload = _coerce_bytes(data)
    size = len(payload)
    address = int(address or 0)
    if address <= 0 or size == 0:
        return False, False

    mbi = _check_accessible(address, size)
    if mbi is None:
        return False, False

    executable = _is_executable_protection(mbi.Protect)
    change_required = not _is_writable_protection(mbi.Protect)
    old_protection = mbi.Protect

    if change_required:
        temporary = PAGE_EXECUTE_READWRITE if executable else PAGE_READWRITE
        previous = ffi.new("DWORD *")
        if not _k32.VirtualProtect(ffi.cast("void *", address), size, temporary, previous):
            return False, False
        old_protection = previous[0]

    ffi.memmove(ffi.cast("void *", address), payload, size)

    if change_required:
        ignored = ffi.new("DWORD *")
        if not _k32.VirtualProtect(ffi.cast("void *", address), size, old_protection, ignored):
            return True, False
    if executable and not _k32.FlushInstructionCache(
            _k32.GetCurrentProcess(), ffi.cast("void *", address), size):
        return True, False
    return True, True


def write_bytes(address: int, data: bytes | bytearray | memoryview | str) -> bool:
    """写入本进程内存，自动处理页保护与指令缓存；返回是否成功。"""
    return _safe_write(address, data)[1]


# ---------------------------------------------------------------------------
# 可回滚补丁
# ---------------------------------------------------------------------------


class _Patch:
    """一块内存补丁：备份原字节，可反复 enable / disable，支持 with 自动还原。"""

    __slots__ = ("_lock", "_target", "_replacement", "_original", "_enabled", "_restore")

    def __init__(self, address: int, replacement, *, enable: bool = True) -> None:
        self._lock = threading.RLock()
        self._target = 0
        self._replacement = b""
        self._original = b""
        self._enabled = False
        self._restore = False

        try:
            target = int(address) if address else 0
        except (TypeError, ValueError):
            target = 0
        if target <= 0 or target > _MAX_ADDRESS:
            raise ValueError("patch target is null")

        data = _coerce_bytes(replacement)
        if not data:
            raise ValueError("patch bytes are empty")

        mbi = _query(target)
        if mbi is None or mbi.State != MEM_COMMIT:
            raise PatchError("patch target is not committed memory")

        region_base = _ptr_int(mbi.BaseAddress)
        region_end = region_base + mbi.RegionSize
        if target > region_end or len(data) > region_end - target:
            raise PatchError("patch crosses memory region boundary")

        original = _read_bytes(target, len(data))
        if original is None:
            raise PatchError("failed to read original patch bytes")

        self._target = target
        self._replacement = data
        self._original = original

        if enable and not self.enable():
            self.disable()
            raise PatchError("failed to enable patch")

    def enable(self) -> bool:
        """写入替换字节；成功或已启用返回 True。"""
        with self._lock:
            if self._enabled:
                return True
            attempted, ok = _safe_write(self._target, self._replacement)
            if attempted:
                self._restore = True
            if not ok:
                return False
            self._enabled = True
            self._restore = True
            return True

    def disable(self) -> bool:
        """写回原始字节；成功或本来就无需还原返回 True。"""
        with self._lock:
            if not self._restore:
                self._enabled = False
                return True
            _attempted, ok = _safe_write(self._target, self._original)
            if not ok:
                return False
            self._restore = False
            self._enabled = False
            return True

    @property
    def address(self) -> int:
        return self._target

    @property
    def size(self) -> int:
        return len(self._replacement)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def __enter__(self) -> "_Patch":
        if not self.enable():
            raise PatchError(f"failed to enable patch at {self._target:#x}")
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.disable()
        return False

    def __repr__(self) -> str:
        state = "enabled" if self._enabled else "disabled"
        return f"<Patch {self._target:#x} size={len(self._replacement)} state={state}>"


def patch(address: int, replacement, *, enable: bool = True) -> _Patch:
    """创建并（默认立即）启用一个补丁；返回对象支持 enable()/disable() 与 with。"""
    return _Patch(address, replacement, enable=enable)
