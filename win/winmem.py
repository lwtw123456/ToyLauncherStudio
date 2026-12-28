r"""winmem - 本进程内存读写、补丁与特征码定位（cffi ABI，64 位）。

特征码支持 `?`/`??`/半字节通配；Pattern 支持 offset、follow、deref、
follow_jmp、function_start、cmp、strcmp、wcscmp、push_addr/pop_addr/then。
"""

from __future__ import annotations

import re
import threading

from .winffi import ffi

__all__ = [
    "Pattern",
    "pattern",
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
_CHUNK = 1 << 20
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
    if size > mbi.RegionSize - offset:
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


def _normalize_module(module) -> int:
    if isinstance(module, int) and not isinstance(module, bool):
        return module
    if isinstance(module, str):
        return module_base(module)
    try:
        return _ptr_int(module)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"模块参数必须是模块名、模块基址或 HMODULE: {module!r}") from exc


def _iter_regions(module=None, executable_only=False):
    """枚举可扫描区域，产出 (base, size)。"""
    hmod = None
    if module is not None:
        hmod = _normalize_module(module)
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


class _Matcher:
    __slots__ = ("length", "anchor", "anchor_off", "checks", "nibbles", "regex")

    def __init__(self, length, anchor=b"", anchor_off=0, checks=(), nibbles=(), regex=None):
        self.length = length
        self.anchor = anchor
        self.anchor_off = anchor_off
        self.checks = checks
        self.nibbles = nibbles
        self.regex = regex

    def finditer(self, buf):
        rx = self.regex
        if rx is not None:
            yield from _finditer_overlap(rx, buf)
            return
        anchor = self.anchor
        anchor_off = self.anchor_off
        length = self.length
        checks = self.checks
        nibbles = self.nibbles
        find = buf.find
        size = len(buf)
        start = 0
        while True:
            pos = find(anchor, start)
            if pos < 0:
                return
            start = pos + 1
            offset = pos - anchor_off
            if offset < 0 or offset + length > size:
                continue
            ok = True
            for check_off, data in checks:
                if not buf.startswith(data, offset + check_off):
                    ok = False
                    break
            if not ok:
                continue
            if nibbles:
                for nib_off, mask, value in nibbles:
                    if (buf[offset + nib_off] & mask) != value:
                        ok = False
                        break
                if not ok:
                    continue
            yield offset


def _compile_regex(toks):
    parts = []
    for t in toks:
        if t == "??":
            parts.append(b".")
        elif "?" not in t:
            parts.append(re.escape(bytes([int(t, 16)])))
        else:
            parts.append(_nibble_class(t))
    return re.compile(b"".join(parts), re.DOTALL)


def _compile_sig(sig):
    if isinstance(sig, (bytes, bytearray, memoryview)):
        pat = bytes(sig)
        if not pat:
            raise ValueError("特征码为空")
        return _Matcher(len(pat), pat)
    if not isinstance(sig, str):
        raise TypeError("sig 必须是 str 或 bytes")
    toks = _parse_pattern(sig)
    runs = []
    nibbles = []
    run_start = None
    run_bytes = []
    for index, token in enumerate(toks):
        if "?" not in token:
            if run_start is None:
                run_start = index
                run_bytes = []
            run_bytes.append(int(token, 16))
        else:
            if run_start is not None:
                runs.append((run_start, bytes(run_bytes)))
                run_start = None
            if token != "??":
                hi, lo = token
                mask = 0xFF
                value = 0
                if hi == "?":
                    mask &= 0x0F
                else:
                    value |= int(hi, 16) << 4
                if lo == "?":
                    mask &= 0xF0
                else:
                    value |= int(lo, 16)
                nibbles.append((index, mask, value))
    if run_start is not None:
        runs.append((run_start, bytes(run_bytes)))
    if runs:
        best = max(range(len(runs)), key=lambda index: len(runs[index][1]))
        anchor_off, anchor = runs[best]
        if not nibbles and len(runs) == 1 and len(anchor) == len(toks):
            return _Matcher(len(toks), anchor, anchor_off)
        if len(anchor) >= 3:
            checks = tuple(runs[index] for index in range(len(runs)) if index != best)
            return _Matcher(len(toks), anchor, anchor_off, checks, tuple(nibbles))
    return _Matcher(len(toks), regex=_compile_regex(toks))


def _finditer_overlap(rx, buf):
    pos = 0
    while True:
        m = rx.search(buf, pos)
        if m is None:
            return
        yield m.start()
        pos = m.start() + 1


def _rpm_read(address: int, size: int) -> bytes | None:
    buf = ffi.new("unsigned char[]", size)
    read = ffi.new("size_t *")
    if not _k32.ReadProcessMemory(
            _k32.GetCurrentProcess(), ffi.cast("const void *", address), buf, size, read):
        return None
    return bytes(ffi.buffer(buf, size))


def _read_chunks(base, size, length):
    """按块读取并留 overlap 防跨块漏；读取失败则跳过该块。"""
    chunk = max(_CHUNK, length)
    capacity = min(chunk, max(1, size))
    buf = bytearray(capacity)
    view = ffi.from_buffer("unsigned char[]", buf)
    dst = ffi.cast("void *", view)
    read = ffi.new("size_t *")
    off = 0
    while off < size:
        n = min(chunk, size - off)
        ok = _k32.ReadProcessMemory(
            _k32.GetCurrentProcess(), ffi.cast("const void *", base + off), dst, n, read)
        if not ok or read[0] != n:
            off += n
            continue
        yield off, buf if n == capacity else buf[:n]
        if off + n >= size:
            break
        off += max(1, n - (length - 1))


def _follow_relative(address: int) -> int | None:
    data = _read_bytes(address, 4)
    if data is None:
        return None
    target = address + 4 + int.from_bytes(data, "little", signed=True)
    return target if 0 < target <= _MAX_ADDRESS else None


def _deref_pointer(address: int) -> int | None:
    data = _read_bytes(address, 8)
    if data is None:
        return None
    target = int.from_bytes(data, "little")
    return target if 0 < target <= _MAX_ADDRESS else None


def _follow_jmp_chain(address: int) -> int | None:
    pointer = address
    for _ in range(64):
        if pointer <= 0 or pointer > _MAX_ADDRESS:
            return None
        opcode = _read_bytes(pointer, 1)
        if opcode is None:
            return None
        if opcode[0] == 0xEB:
            rel = _read_bytes(pointer + 1, 1)
            if rel is None:
                return None
            pointer += 2 + int.from_bytes(rel, "little", signed=True)
        elif opcode[0] == 0xE9:
            rel = _read_bytes(pointer + 1, 4)
            if rel is None:
                return None
            pointer += 5 + int.from_bytes(rel, "little", signed=True)
        elif opcode[0] == 0xFF:
            second = _read_bytes(pointer + 1, 1)
            if second is None:
                return None
            if second[0] != 0x25:
                break
            rel = _read_bytes(pointer + 2, 4)
            if rel is None:
                return None
            slot = pointer + 6 + int.from_bytes(rel, "little", signed=True)
            target = _deref_pointer(slot)
            if target is None:
                return None
            pointer = target
        else:
            break
    return pointer if 0 < pointer <= _MAX_ADDRESS else None


def _function_start(address: int) -> int | None:
    if address <= 0 or address > _MAX_ADDRESS:
        return None
    image_base = ffi.new("ULONG_PTR *")
    entry = _k32.RtlLookupFunctionEntry(address, image_base, ffi.NULL)
    if not entry:
        return None
    target = int(image_base[0]) + int(entry.BeginAddress)
    return target if 0 < target <= _MAX_ADDRESS else None


def _valid_address(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        target = value
    else:
        try:
            target = _ptr_int(value)
        except (TypeError, ValueError):
            return None
    return target if 0 < target <= _MAX_ADDRESS else None


def _apply_steps(address: int, steps) -> int | None:
    stack = []
    for step in steps:
        address = _valid_address(step(address, stack))
        if address is None:
            return None
    return address


def _string_step(raw: bytes, wide: bool):
    needle = raw + (b"\x00\x00" if wide else b"\x00")

    def check(address: int, _stack):
        target = _follow_relative(address)
        if target is None:
            return None
        return address if _read_bytes(target, len(needle)) == needle else None

    return check


def _bytes_step(raw: bytes):
    def check(address: int, _stack):
        return address if _read_bytes(address, len(raw)) == raw else None

    return check


def _push_address(address: int, stack: list):
    stack.append(address)
    return address


def _pop_address(_address: int, stack: list):
    return stack.pop() if stack else None


class Pattern:
    """不可变的特征码与地址解析链；每次链式调用返回新对象，可安全复用。"""

    __slots__ = ("_source", "_matcher", "_length", "_steps")

    def __init__(self, sig) -> None:
        self._source = sig
        self._matcher = _compile_sig(sig)
        self._length = self._matcher.length
        self._steps = ()

    def __repr__(self) -> str:
        label = self._source if isinstance(self._source, str) else bytes(self._source).hex(" ")
        return f"Pattern({label!r}, steps={len(self._steps)})"

    def _with(self, step) -> "Pattern":
        clone = object.__new__(Pattern)
        clone._source = self._source
        clone._matcher = self._matcher
        clone._length = self._length
        clone._steps = self._steps + (step,)
        return clone

    def offset(self, delta: int) -> "Pattern":
        """当前地址加上有符号偏移 delta。"""
        delta = int(delta)

        def apply(address: int, _stack):
            target = address + delta
            return target if 0 < target <= _MAX_ADDRESS else None

        return self._with(apply)

    def follow(self) -> "Pattern":
        """从当前地址读取 int32 相对位移，解析为 RIP 相对目标地址。"""
        return self._with(lambda address, _stack: _follow_relative(address))

    def deref(self) -> "Pattern":
        """把当前地址当作指针读出一层（64 位），读到 0 视为失败。"""
        return self._with(lambda address, _stack: _deref_pointer(address))

    def follow_jmp(self) -> "Pattern":
        """沿 EB/E9/FF25 跳转链继续解析，最多 64 跳。"""
        return self._with(lambda address, _stack: _follow_jmp_chain(address))

    def function_start(self) -> "Pattern":
        """通过 RtlLookupFunctionEntry 定位当前地址所在函数的起始地址。"""
        return self._with(lambda address, _stack: _function_start(address))

    def cmp(self, value, size: int = 4) -> "Pattern":
        """校验当前地址处的字节等于 value（整数按小端 size 字节，或直接给 bytes）。"""
        if isinstance(value, (bytes, bytearray, memoryview)):
            raw = bytes(value)
            if not raw:
                raise ValueError("cmp bytes 不能为空")
        elif isinstance(value, int) and not isinstance(value, bool):
            if size not in (1, 2, 4, 8):
                raise ValueError("cmp size 必须是 1/2/4/8")
            raw = (value & ((1 << (size * 8)) - 1)).to_bytes(size, "little")
        else:
            raise TypeError("cmp value 必须是 int 或 bytes-like")
        return self._with(_bytes_step(raw))

    def strcmp(self, text) -> "Pattern":
        """校验当前地址处的 RIP 相对位移所指向的 ASCII/UTF-8 字符串以 NUL 结尾等于 text。"""
        if isinstance(text, str):
            raw = text.encode("utf-8")
        elif isinstance(text, (bytes, bytearray, memoryview)):
            raw = bytes(text)
        else:
            raise TypeError("strcmp text 必须是 str 或 bytes-like")
        return self._with(_string_step(raw, False))

    def wcscmp(self, text) -> "Pattern":
        """校验当前地址处的 RIP 相对位移所指向的 UTF-16LE 宽字符串等于 text。"""
        if isinstance(text, str):
            raw = text.encode("utf-16-le")
        elif isinstance(text, (bytes, bytearray, memoryview)):
            raw = bytes(text)
        else:
            raise TypeError("wcscmp text 必须是 str 或 bytes-like")
        if len(raw) % 2:
            raise ValueError("wcscmp 宽字符串字节长度必须是偶数")
        return self._with(_string_step(raw, True))

    def push_addr(self) -> "Pattern":
        """把当前解析地址压入本次扫描的地址栈。"""
        return self._with(_push_address)

    def pop_addr(self) -> "Pattern":
        """从本次扫描的地址栈弹出地址并恢复为当前地址。"""
        return self._with(_pop_address)

    def then(self, step) -> "Pattern":
        """追加自定义 Python 解析步骤：step(address) 返回新地址或 0/None 表示失败。"""
        if not callable(step):
            raise TypeError("then step 必须是可调用对象")

        def apply(address: int, _stack):
            return step(address)

        return self._with(apply)


def pattern(sig) -> Pattern:
    """创建特征码解析链。"""
    return Pattern(sig)


def _coerce_pattern(sig) -> Pattern:
    return sig if isinstance(sig, Pattern) else Pattern(sig)


def scan(sig, module=None, executable_only=False) -> list[int]:
    """扫描进程内存（或指定模块），返回全部解析后的命中地址（升序、去重）。"""
    pat = _coerce_pattern(sig)
    hits = set()
    for base, size in _iter_regions(module, executable_only):
        for off, buf in _read_chunks(base, size, pat._length):
            for pos in pat._matcher.finditer(buf):
                raw = base + off + pos
                resolved = _apply_steps(raw, pat._steps) if pat._steps else raw
                if resolved is not None:
                    hits.add(resolved)
    return sorted(hits)


def find(sig, module=None, executable_only=False) -> int | None:
    """返回第一个完整通过解析链的绝对地址（按地址升序），没有返回 None。"""
    pat = _coerce_pattern(sig)
    for base, size in _iter_regions(module, executable_only):
        for off, buf in _read_chunks(base, size, pat._length):
            for pos in pat._matcher.finditer(buf):
                raw = base + off + pos
                resolved = _apply_steps(raw, pat._steps) if pat._steps else raw
                if resolved is not None:
                    return resolved
    return None


# ---------------------------------------------------------------------------
# 内存读取 / 写入
# ---------------------------------------------------------------------------


def _read_bytes(address: int, size: int) -> bytes | None:
    if _check_accessible(address, size) is None:
        return None
    return _rpm_read(address, size)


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

    buf = ffi.new("unsigned char[]", payload)
    written = ffi.new("size_t *")
    ok = bool(_k32.WriteProcessMemory(
        _k32.GetCurrentProcess(), ffi.cast("void *", address), buf, size, written))

    if change_required:
        ignored = ffi.new("DWORD *")
        if not _k32.VirtualProtect(ffi.cast("void *", address), size, old_protection, ignored):
            ok = False
    if ok and executable and not _k32.FlushInstructionCache(
            _k32.GetCurrentProcess(), ffi.cast("void *", address), size):
        ok = False
    return True, ok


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

        target = int(address or 0)
        if target <= 0 or target > _MAX_ADDRESS:
            raise ValueError("patch target is null")

        data = _coerce_bytes(replacement)
        if not data:
            raise ValueError("patch bytes are empty")

        if _check_accessible(target, len(data)) is None:
            raise PatchError("patch target is not readable memory")
        original = _rpm_read(target, len(data))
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
            return True

    def disable(self) -> bool:
        """写回原始字节；成功或本来就无需还原返回 True。"""
        with self._lock:
            if not self._restore:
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
