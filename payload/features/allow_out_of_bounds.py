"""原神出圈功能：直接用 MidHook 让 xmm6 为 0 时变为 0.1，从而允许角色走出边界。"""
from ._common import SIG

ORDER = 30


def register(registry):
    registry.add_feature(
        "allow_out_of_bounds", "允许出圈", group="功能", section="移动",
        hint="勾选后角色可以离开常规移动范围", short_label="允许出圈",
        hotkey="Ctrl+F7")


def summary(state):
    return "允许出圈" if state.get("allow_out_of_bounds") else ""


def setup(ctx):
    addr = ctx.resolve(SIG["allow_out_of_bounds"])

    @ctx.mid_hook(addr, start_disabled=True)
    def out_of_bounds_mid(hook_ctx):
        try:
            xmm6 = hook_ctx.xmm[6]
            if xmm6.f32[0] == 0.0:
                xmm6.f32[0] = 0.1
        except Exception as exc:
            ctx.report_error("midhook:allowOutOfBounds", exc)

    ctx.bind_toggle("allow_out_of_bounds", out_of_bounds_mid)