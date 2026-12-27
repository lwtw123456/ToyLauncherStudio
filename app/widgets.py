"""通用界面组件：品牌标识、指标卡片、状态圆点、活动列表与目标卡片。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import tkwebui as ui

from . import theme


def divider(master, *, bg=None):
    return tk.Frame(master, height=1, bg=bg or theme.BORDER, highlightthickness=0, bd=0)


class StatusDot(tk.Canvas):
    def __init__(self, master, *, color=None, size=8, bg=None):
        super().__init__(
            master,
            width=size,
            height=size,
            bg=bg or ui.PALETTE["bg"],
            highlightthickness=0,
            bd=0,
        )
        self._dot = self.create_oval(0, 0, size - 1, size - 1, outline="", fill=color or theme.NEUTRAL)

    def set_color(self, color):
        self.itemconfigure(self._dot, fill=color)


class LogoMark(tk.Canvas):
    def __init__(self, master, *, bg=None, size=34):
        super().__init__(
            master,
            width=size,
            height=size,
            bg=bg or ui.PALETTE["sidebar"],
            highlightthickness=0,
            bd=0,
        )
        r = 8
        x1, y1, x2, y2 = 1, 1, size - 1, size - 1
        points = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        self.create_polygon(points, smooth=True, splinesteps=24, fill=ui.PALETTE["accent"], outline="")
        image = ui.icon(self, "layers", 19, color="#FFFFFF")
        self.create_image(size / 2, size / 2, image=image)
        self._icon_ref = image


class MetricCard(ui.Card):
    def __init__(self, master, caption, value="", *, dot=False):
        super().__init__(master, padding=(18, 15))
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text=caption, style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.value_row = ttk.Frame(self)
        self.value_row.grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.dot = None
        if dot:
            self.dot = StatusDot(self.value_row, color=theme.NEUTRAL, size=9, bg=ui.PALETTE["bg"])
            self.dot.pack(side="left", padx=(0, 8))
        self.value_label = ttk.Label(
            self.value_row, text=str(value), font=theme.font(self, 16, True)
        )
        self.value_label.pack(side="left")

    def set_value(self, text, color=None):
        self.value_label.configure(text=str(text))
        if color is not None:
            self.value_label.configure(foreground=color)
            if self.dot is not None:
                self.dot.set_color(color)


class ActivityCard(ui.Card):
    def __init__(self, master):
        super().__init__(master, padding=0)
        header = ttk.Frame(self, padding=(18, 14, 18, 12))
        header.pack(fill="x")
        ttk.Label(header, text="最近事件", style="Strong.TLabel").pack(side="left")
        divider(self).pack(fill="x")
        self.list = ttk.Frame(self, padding=(18, 12, 18, 14), height=316)
        self.list.pack(fill="both", expand=True)
        self.list.pack_propagate(False)

    def render(self, entries):
        for child in self.list.winfo_children():
            child.destroy()
        if not entries:
            ttk.Label(self.list, text="—", style="Muted.TLabel").pack(anchor="w")
            return
        colors = {"ok": theme.SUCCESS, "error": theme.DANGER}
        for stamp, message, level in entries:
            row = ttk.Frame(self.list)
            row.pack(fill="x", pady=5)
            StatusDot(
                row,
                color=colors.get(level, theme.NEUTRAL),
                size=7,
                bg=ui.PALETTE["bg"],
            ).pack(side="left", padx=(0, 8))
            ttk.Label(row, text=stamp, style="Muted.TLabel").pack(side="left", padx=(0, 10))
            ttk.Label(
                row, text=str(message), wraplength=520, justify="left"
            ).pack(side="left", fill="x", expand=True)


class TargetCard(ui.Card):
    def __init__(self, master, exe_name, status_text="未连接"):
        super().__init__(master, padding=(14, 12))
        head = ttk.Frame(self)
        head.pack(fill="x")
        self.dot = StatusDot(head, color=theme.NEUTRAL, size=8, bg=ui.PALETTE["bg"])
        self.dot.pack(side="left", padx=(0, 8))
        ttk.Label(head, text="目标进程", style="Muted.TLabel").pack(side="left")
        ttk.Label(self, text=exe_name, font=theme.font(self, 10, True)).pack(anchor="w", pady=(7, 0))
        self.status = ttk.Label(self, text=status_text, style="Muted.TLabel")
        self.status.pack(anchor="w", pady=(3, 0))

    def set_status(self, text, color):
        self.status.configure(text=str(text), foreground=color)
        self.dot.set_color(color)