"""宿主侧热键：仅在前台窗口属于目标游戏或宿主进程时轮询按键并派发功能切换。"""
from __future__ import annotations

import threading

from win.winffi import ffi

u32 = ffi.dlopen("user32.dll")

_MODIFIER_ALIASES = {
    "CTRL": "CTRL",
    "CONTROL": "CTRL",
    "ALT": "ALT",
    "SHIFT": "SHIFT",
    "WIN": "WIN",
}
_MODIFIER_CODES = {
    "CTRL": (0xA2, 0xA3),
    "ALT": (0xA4, 0xA5),
    "SHIFT": (0xA0, 0xA1),
    "WIN": (0x5B, 0x5C),
}
_KEY_ALIASES = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
}


def _key_code(token):
    if len(token) == 1 and token in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        return ord(token)
    if token.startswith("F") and token[1:].isdigit():
        number = int(token[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    if token in _KEY_ALIASES:
        return _KEY_ALIASES[token]
    raise ValueError(f"不支持的按键: {token}")


class HotkeySpec:
    __slots__ = ("text", "key", "modifiers")

    def __init__(self, text, key, modifiers):
        self.text = text
        self.key = key
        self.modifiers = modifiers

    def down(self, is_down):
        for name, codes in _MODIFIER_CODES.items():
            pressed = any(is_down(code) for code in codes)
            if (name in self.modifiers) != pressed:
                return False
        return is_down(self.key)


def parse_hotkey(spec):
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("热键不能为空")
    text = spec.strip()
    parts = [part.strip() for part in text.split("+")]
    if any(not part for part in parts):
        raise ValueError(f"无效的热键: {spec}")
    modifiers = set()
    key = None
    for part in parts:
        token = part.upper()
        if token in _MODIFIER_ALIASES:
            name = _MODIFIER_ALIASES[token]
            if name in modifiers:
                raise ValueError(f"热键修饰键重复: {spec}")
            modifiers.add(name)
            continue
        if key is not None:
            raise ValueError(f"热键只能包含一个主键: {spec}")
        key = _key_code(token)
    if key is None:
        raise ValueError(f"热键缺少主键: {spec}")
    return HotkeySpec(text, key, frozenset(modifiers))


class HotkeyManager:
    def __init__(self, bindings, is_active, on_trigger, interval=0.02):
        parsed = []
        seen = {}
        for cap_id, spec in bindings:
            hotkey = parse_hotkey(spec)
            key = (hotkey.key, hotkey.modifiers)
            if key in seen:
                raise ValueError(f"热键冲突: {spec} ({seen[key]} / {cap_id})")
            seen[key] = cap_id
            parsed.append((cap_id, hotkey))
        self._bindings = tuple(parsed)
        self._is_active = is_active
        self._on_trigger = on_trigger
        self._interval = float(interval)
        self._stop = threading.Event()
        self._thread = None
        self._was_active = False
        self._states = [False] * len(self._bindings)

    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="hotkeys", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    @staticmethod
    def _foreground_pid():
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return 0
        pid = ffi.new("DWORD *")
        u32.GetWindowThreadProcessId(hwnd, pid)
        return int(pid[0])

    def _poll(self):
        try:
            active = bool(self._is_active(self._foreground_pid()))
        except Exception:
            active = False
        if not active:
            self._was_active = False
            self._states = [False] * len(self._bindings)
            return
        cache = {}

        def is_down(vk):
            if vk not in cache:
                cache[vk] = bool(u32.GetAsyncKeyState(vk) & 0x8000)
            return cache[vk]

        states = [hotkey.down(is_down) for _cap_id, hotkey in self._bindings]
        if self._was_active:
            for index, is_down_now in enumerate(states):
                if is_down_now and not self._states[index]:
                    cap_id = self._bindings[index][0]
                    try:
                        self._on_trigger(cap_id)
                    except Exception:
                        pass
        self._states = states
        self._was_active = True

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._poll()
            except Exception:
                pass
            self._stop.wait(self._interval)