"""主题配置：统一 TkWebUI 色板、字体与语义色。"""
from __future__ import annotations

import tkwebui as ui

ACCENT = "#087DFF"
ACCENT_HOVER = "#066BDB"
SUCCESS = "#159576"
DANGER = "#D54B58"
WARNING = "#B77717"
INFO = "#197FA8"
NEUTRAL = "#657080"
BORDER = "#E6E8EE"


def apply(root):
    ui.apply_theme(
        root,
        font_family="Microsoft YaHei UI",
        font_size=10,
        accent=ACCENT,
        accent_hover=ACCENT_HOVER,
        auto_hide_scrollbars=True,
    )
    return ui.PALETTE.copy()


def family(root):
    return getattr(root, "_tkwebui_family", "Microsoft YaHei UI")


def font(widget, size=10, bold=False):
    root = widget._root()
    return (family(root), size, "bold") if bold else (family(root), size)