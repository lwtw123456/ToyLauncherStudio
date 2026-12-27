"""原神 UID 功能：隐藏/伪装 UID 的界面元数据与目标进程内 Hook。"""
import time

from win.winffi import ffi

from ._common import (
    API, SIG, as_ptr, comp_name, find_component, gameobject, get_str,
    get_text, native_managed, native_ptr, ptr_int, string_length, write_string,
)

ORDER = 10

UID_PATH = b"/BetaWatermarkCanvas(Clone)/Panel/TxtUID"
PROFILE_PATHS = (
    b"/Canvas/Pages/PlayerProfilePage/GrpProfile/Right/GrpPlayerCard/UID",
    b"/Canvas/Pages/PlayerProfilePage/GrpProfile/Right/GrpPlayerCard/PlayerID",
)
PREFIX = "UID: "
originals = {"TxtUID": "", "PlayerID": ""}
pid_text = 0
last_key = (False, False, "")
last_refresh = last_hide = 0.0
watermark_go = 0


def register(registry):
    registry.add_feature(
        "hide_uid", "隐藏 UID", group="功能", section="UID",
        hint="隐藏水印与个人资料页 UID", short_label="隐藏UID", hotkey="Ctrl+F6")
    registry.add_feature(
        "spoof_uid", "伪装 UID", group="功能", section="UID",
        hint="把显示的 UID 替换为指定文本", short_label="伪装UID")
    registry.add_value(
        "spoof_uid_value", "string", "伪装为", group="功能", section="UID",
        default="123456789", hint="伪装 UID 开启后显示的 UID 文本")


def validate(state):
    if state.get("spoof_uid") and not str(state.get("spoof_uid_value", "") or "").strip():
        return "伪装 UID 已勾选，但还没填写要显示的 UID 值"
    return None


def summary(state):
    active = []
    if state.get("hide_uid"):
        active.append("隐藏UID")
    if state.get("spoof_uid"):
        active.append(f"伪装UID({str(state.get('spoof_uid_value', '') or '').strip()})")
    return "、".join(active)


def watermark_ptr():
    go = gameobject(UID_PATH)
    return find_component(go, lambda m: get_text(m).startswith("UID")) if go else 0


def find_playerid():
    global pid_text
    p = pid_text
    native = native_ptr(p) if p else 0
    if p and native and native_managed(native) == p and comp_name(p) == "PlayerID":
        return p
    pid_text = 0
    for path in PROFILE_PATHS:
        go = gameobject(path)
        if go:
            p = find_component(go, lambda m: comp_name(m) == "PlayerID")
            if p:
                pid_text = p
                return p
    return 0


def apply_text(kind, text):
    ptr = watermark_ptr() if kind == "TxtUID" else find_playerid()
    if not ptr:
        return
    cur = get_text(ptr)
    if not originals[kind]:
        if (cur.isdigit() if kind == "PlayerID" else cur.startswith("UID")):
            originals[kind] = cur
    if cur == text or "orig_set_text" not in API:
        return
    new = API["new"](text.encode("utf-8"))
    if new:
        API["orig_set_text"](as_ptr(ptr), new, ffi.NULL)


def replace_value(value, text):
    if string_length(value) == len(text.encode("utf-16-le")) // 2:
        write_string(value, text)
        return value
    new = API["new"](text.encode("utf-8"))
    return ptr_int(new) or value


def process_set_text(self_ptr, value, state):
    global pid_text
    name = comp_name(self_ptr)
    if name == "PlayerID":
        pid_text = self_ptr
        cur = get_str(value)
        if not originals["PlayerID"] and cur.isdigit():
            originals["PlayerID"] = cur
    hide = bool(state.get("hide_uid"))
    uid = str(state.get("spoof_uid_value", "") or "").strip()
    spoof = bool(state.get("spoof_uid")) and bool(uid)
    if name == "PlayerID":
        if hide:
            return replace_value(value, "")
        if spoof:
            return replace_value(value, uid)
    elif name == "TxtUID" and not hide and spoof:
        return replace_value(value, PREFIX + uid)
    return value


def refresh_uid(now, state):
    global last_key, last_refresh, last_hide, watermark_go
    hide = bool(state.get("hide_uid"))
    uid = str(state.get("spoof_uid_value", "") or "").strip()
    spoof = bool(state.get("spoof_uid")) and bool(uid)
    key = (hide, spoof, uid if spoof else "")
    prev, last_key = last_key, key
    changed = key != prev
    if not changed and not (hide or spoof):
        return
    if not changed and now - last_refresh < 1.0:
        return
    last_refresh = now
    was_active = bool(prev and (prev[0] or prev[1]))

    if hide:
        if changed or now - last_hide >= 2.0:
            go = gameobject(UID_PATH)
            if go:
                API["active"](as_ptr(go), False)
                watermark_go, last_hide = go, now
    else:
        if watermark_go:
            native = native_ptr(watermark_go)
            if native and native_managed(native) == watermark_go:
                API["active"](as_ptr(watermark_go), True)
            watermark_go = 0
        if spoof:
            apply_text("TxtUID", PREFIX + uid)
        elif was_active and originals["TxtUID"]:
            apply_text("TxtUID", originals["TxtUID"])

    if hide:
        apply_text("PlayerID", "")
    elif spoof:
        apply_text("PlayerID", uid)
    elif was_active and originals["PlayerID"]:
        apply_text("PlayerID", originals["PlayerID"])


def setup(ctx):
    addrs = {k: ctx.resolve(SIG[k]) for k in (
        "change_fov", "set_text", "string_new", "find_game_object", "set_active")}
    API["new"] = ffi.cast("void *(*)(const char *)", addrs["string_new"])
    API["find"] = ffi.cast("void *(*)(void *)", addrs["find_game_object"])
    API["active"] = ffi.cast("void (*)(void *, _Bool)", addrs["set_active"])

    change_fov_hub = ctx.shared_inline(
        "changeFov", addrs["change_fov"], "void (*)(void *, float)")

    def on_change_fov(next_fn, self_ptr, value):
        refresh_uid(time.monotonic(), ctx.state)
        return next_fn(self_ptr, value)

    @ctx.inline_hook(addrs["set_text"], "void (*)(void *, void *, void *)")
    def set_text(self_ptr, value, method):
        global pid_text
        self_addr = ptr_int(self_ptr)
        value_addr = ptr_int(value)
        method_addr = ptr_int(method)
        try:
            if self_addr and value_addr:
                state = ctx.state
                if state.get("hide_uid") or state.get("spoof_uid"):
                    value_addr = process_set_text(self_addr, value_addr, state)
                elif not pid_text:
                    cur = get_str(value_addr, limit=32)
                    if 5 <= len(cur) <= 15 and cur.isdigit() and comp_name(self_addr) == "PlayerID":
                        pid_text = self_addr
                        originals["PlayerID"] = originals["PlayerID"] or cur
        except Exception as exc:
            ctx.report_error("setText", exc)
        return set_text.original(as_ptr(self_addr), as_ptr(value_addr), as_ptr(method_addr))

    API["orig_set_text"] = set_text.original
    uid_tick = ctx.subscribe(change_fov_hub, "uidTick", on_change_fov, enabled=True)