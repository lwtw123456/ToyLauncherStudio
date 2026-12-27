"""原神帧率功能：解锁帧率与目标帧率的界面元数据及目标进程内 Hook。"""
from win.winffi import ffi

from ._common import SIG

ORDER = 20


def register(registry):
    registry.add_feature(
        "fps_unlock", "解锁帧率", group="功能", section="帧率",
        hint="关闭垂直同步并写入目标帧率", short_label="解锁帧率")
    registry.add_value(
        "target_fps", "int", "目标帧率", group="功能", section="帧率",
        default=120, minimum=1, maximum=100000, step=1)


def summary(state):
    if state.get("fps_unlock"):
        return f"解锁帧率({state.get('target_fps', 120)})"
    return ""


def setup(ctx):
    addrs = {k: ctx.resolve(SIG[k]) for k in (
        "get_frame_count", "set_sync_count", "set_frame_count")}
    set_sync = ffi.cast("void (*)(int)", addrs["set_sync_count"])
    set_frame = ffi.cast("void (*)(int)", addrs["set_frame_count"])

    def apply_fps():
        set_sync(0)
        set_frame(int(ctx.state.get("target_fps", 120)))

    fps_task = ctx.loop_task(apply_fps, interval_ms=50, main_thread=True, start_disabled=True)

    @ctx.inline_hook(addrs["get_frame_count"], "int (*)(void)", start_disabled=True)
    def get_frame_count():
        try:
            ret = get_frame_count.original()
        except Exception as exc:
            ctx.report_error("getFrameCount", exc)
            return 0
        for cap in (60, 45, 30):
            if ret >= cap:
                return cap
        return ret

    ctx.bind_toggle("fps_unlock", fps_task, get_frame_count)