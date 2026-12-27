"""原神功能共用底层：cffi 结构体布局、内存读取与 Unity 对象辅助。"""
from win.winffi import ffi
from win import winmem

ffi.cdef(r"""
typedef struct UnityString {
    void *klass;
    void *monitor;
    int length;
    wchar_t chars[1];
} UnityString;

typedef struct NativeObjectVTable {
    void *slots[11];
    const char *(*get_name)(void *self);
} NativeObjectVTable;

typedef struct NativeObject {
    NativeObjectVTable *vtable;
    void *_reserved_08;
    void *_reserved_10;
    void *_reserved_18;
    void *_reserved_20;
    void *managed;
    void *_reserved_30;
    void *_reserved_38;
    void *components[64];
} NativeObject;

typedef struct ManagedObject {
    void *klass;
    void *monitor;
    NativeObject *native_ptr;
} ManagedObject;

typedef struct TextComponent {
    void *klass;
    void *monitor;
    NativeObject *native_ptr;
    unsigned char _reserved_18[0xC8];
    UnityString *text;
} TextComponent;
""")

SIG = {
    "set_text": "56 57 48 83 EC 28 48 89 CE 48 85 D2 74 ? 8B 42 10 48 8B 8E E0 00 00 00 85 C0 74 ? 48 39 D1 74 ? 48 85 C9 74 ? 39 41 10 0F 84 ? ? ? ? 48 89 96 E0 00 00 00",
    "change_fov": "40 53 48 83 EC ?? 0F 29 74 24 ?? 48 8B D9 0F 28 F1 E8 ?? ?? ?? ?? 48 85 C0 0F 84 ?? ?? ?? ?? E8 ?? ?? ?? ?? 48 8B C8 48 8B 10 FF 92 ?? ?? ?? ?? 84 C0 74 ??",
    "get_frame_count": "8B 05 ?? ?? ?? ?? C3 CC CC CC CC CC CC CC CC CC 89 0D ?? ?? ?? ?? C3 CC CC CC CC CC CC CC CC CC",
    "set_frame_count": "89 0D ?? ?? ?? ?? C3 CC CC CC CC CC CC CC CC CC 0F B6 05 ?? ?? ?? ?? C3",
    "set_sync_count": "40 53 48 83 EC 20 8B D9 E8 A3 78 E3 00 8B D3 48 8B C8 48 83 C4 20 5B E9",
    "string_new": "48 85 C9 0F 85 D7 FC 87 EB 31 C0 C3",
    "find_game_object": "40 53 48 83 EC ?? 48 89 4C 24 ?? 48 8D 54 24 ?? 48 8D 4C 24 ?? E8 ?? ?? ?? ?? 48 8B 08 48 85 C9 75 ?? 48 8D 48 ?? E8 ?? ?? ?? ?? 48 8B 4C 24 ??",
    "set_active": "48 89 5C 24 08 57 48 83 EC 20 0F B6 FA 48 8B D9 48 85 C9 74 22 E8 36 36",
    "allow_out_of_bounds": (
        "0F 28 C6 0F 28 75 ?? 0F 28 7D ?? 44 0F 28 45 ?? 44 0F 28 4D ??"
    ),
}

API = {}


def ptr_int(value):
    if not value:
        return 0
    if isinstance(value, int):
        return value
    return int(ffi.cast("uintptr_t", value))


def as_ptr(value):
    return ffi.cast("void *", int(value))


def readable(addr, size):
    return winmem.is_readable(addr, size)


def _field_ptr(struct_name, addr, field):
    if not addr:
        return 0
    offset = ffi.offsetof(struct_name, field)
    if not readable(int(addr) + offset, ffi.sizeof("void *")):
        return 0
    return ptr_int(getattr(ffi.cast(f"{struct_name} *", int(addr)), field))


def _string_chars(s):
    return ffi.cast("wchar_t *", ffi.addressof(s[0], "chars"))


def string_length(addr):
    if not addr or not readable(int(addr), ffi.offsetof("UnityString", "chars")):
        return -1
    return ffi.cast("UnityString *", int(addr)).length


def get_str(addr, limit=200):
    if not addr or not readable(int(addr), ffi.offsetof("UnityString", "chars")):
        return ""
    s = ffi.cast("UnityString *", int(addr))
    n = s.length
    chars = _string_chars(s)
    if not 0 < n <= limit or not readable(ptr_int(chars), (n + 1) * 2):
        return ""
    return ffi.unpack(chars, n)


def write_string(addr, text):
    s = ffi.cast("UnityString *", int(addr))
    raw = text.encode("utf-16-le")
    ffi.memmove(_string_chars(s), raw + b"\x00\x00", len(raw) + 2)


def text_ptr(component_addr):
    return _field_ptr("TextComponent", component_addr, "text")


def get_text(component_addr, limit=200):
    return get_str(text_ptr(component_addr), limit)


def native_ptr(managed_addr):
    return _field_ptr("ManagedObject", managed_addr, "native_ptr")


def native_managed(native_addr):
    return _field_ptr("NativeObject", native_addr, "managed")


def comp_name(obj):
    native_addr = native_ptr(obj)
    if not native_addr:
        return ""
    vtable_addr = _field_ptr("NativeObject", native_addr, "vtable")
    if not vtable_addr:
        return ""
    offset = ffi.offsetof("NativeObjectVTable", "get_name")
    if not readable(vtable_addr + offset, ffi.sizeof("void *")):
        return ""
    fn = ffi.cast("NativeObjectVTable *", vtable_addr).get_name
    if not fn:
        return ""
    raw = fn(as_ptr(native_addr))
    return ffi.string(raw).decode("ascii", "ignore") if raw else ""


def gameobject(path):
    s = API["new"](path)
    if not s:
        return 0
    return ptr_int(API["find"](s))


def find_component(go, match):
    native_addr = native_ptr(go)
    if not native_addr or not readable(native_addr, ffi.sizeof("NativeObject")):
        return 0
    native = ffi.cast("NativeObject *", native_addr)
    for comp in native.components:
        comp_addr = ptr_int(comp)
        if not (0x10000 < comp_addr < 0x7FFFFFFFFFFF):
            continue
        managed_addr = native_managed(comp_addr)
        if managed_addr >= 0x10000 and native_ptr(managed_addr) == comp_addr and match(managed_addr):
            return managed_addr
    return 0