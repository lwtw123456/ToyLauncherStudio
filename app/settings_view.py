"""能力视图：按注册表元数据动态渲染分组卡片与控件，不感知具体业务。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import tkwebui as ui

from . import theme
from .widgets import divider


def _format_value(cap, value):
    if cap.value_type == "int":
        try:
            return str(int(value))
        except (TypeError, ValueError):
            return str(value)
    if cap.value_type == "float":
        try:
            return f"{float(value):g}"
        except (TypeError, ValueError):
            return str(value)
    return "" if value is None else str(value)


class CapabilityRow(ttk.Frame):
    def __init__(self, master, cap, value, on_change, on_action):
        super().__init__(master, padding=(18, 12))
        self.cap = cap
        self.on_change = on_change
        self.on_action = on_action
        self._enabled = False
        self._updating = False
        self._value = value
        self.columnconfigure(0, weight=1)
        title = ttk.Frame(self)
        title.grid(row=0, column=0, sticky="w")
        ttk.Label(title, text=cap.label, style="Strong.TLabel").pack(side="left")
        if cap.hotkey:
            ui.Badge(title, text=cap.hotkey, kind="Neutral").pack(side="left", padx=(8, 0))
        self.control = ttk.Frame(self)
        self.control.grid(row=0, column=1, sticky="e", padx=(16, 0))
        self._build_control()
        self.set_enabled(False)

    def _build_control(self):
        cap = self.cap
        if cap.kind == "feature":
            self.var = tk.BooleanVar(master=self, value=bool(self._value))
            self.widget = ui.SquareSwitch(self.control, variable=self.var, command=self._feature_changed)
            self.widget.pack()
            return
        if cap.kind == "action":
            self.widget = ttk.Button(
                self.control, text="执行", command=lambda: self.on_action(self.cap)
            )
            self.widget.pack()
            return
        if cap.value_type == "select":
            self._values = [item[0] for item in cap.options]
            labels = [item[1] for item in cap.options]
            self.widget = ui.ThemedCombobox(self.control, values=labels, state="readonly", width=18)
            self.widget.bind("<<ComboboxSelected>>", self._select_changed)
            self._select_value(self._value)
            self.widget.pack()
            return
        self.var = tk.StringVar(master=self, value=_format_value(cap, self._value))
        width = 24 if cap.value_type == "string" else 10
        justify = "left" if cap.value_type == "string" else "right"
        self.widget = ttk.Entry(self.control, textvariable=self.var, width=width, justify=justify)
        self.widget.bind("<Return>", self._entry_commit)
        self.widget.bind("<KP_Enter>", self._entry_commit)
        self.widget.bind("<FocusOut>", self._entry_commit)
        self.widget.pack()

    def _select_value(self, value):
        try:
            self.widget.current(self._values.index(value))
        except (ValueError, tk.TclError):
            pass

    def _feature_changed(self):
        if self._updating:
            return
        if not self._enabled:
            self.var.set(bool(self._value))
            return
        requested = bool(self.var.get())
        result = self.on_change(self.cap.id, requested)
        if result is None:
            self.var.set(bool(self._value))
        else:
            self._value = bool(result)

    def _select_changed(self, _event=None):
        index = self.widget.current()
        if index < 0 or index >= len(self._values):
            return
        result = self.on_change(self.cap.id, self._values[index])
        if result is None:
            self._select_value(self._value)
        else:
            self._value = result

    def _entry_commit(self, _event=None):
        if self._updating:
            return
        if not self._enabled:
            self.var.set(_format_value(self.cap, self._value))
            return
        result = self.on_change(self.cap.id, self.var.get())
        if result is None:
            self.var.set(_format_value(self.cap, self._value))
            return
        self._value = result
        text = _format_value(self.cap, result)
        if self.var.get() != text:
            self.var.set(text)

    def set_enabled(self, enabled):
        self._enabled = bool(enabled)
        if self.cap.kind == "action":
            self.widget.configure(state="normal" if enabled else "disabled")
        elif self.cap.kind == "feature":
            self.widget.configure(state="normal" if enabled else "disabled")
        elif self.cap.value_type == "select":
            self.widget.configure(state="readonly" if enabled else "disabled")
        else:
            self.widget.configure(state="normal" if enabled else "disabled")

    def apply_state(self, state):
        value = state.get(self.cap.id, self.cap.default)
        self._value = value
        self._updating = True
        try:
            if self.cap.kind == "feature":
                self.var.set(bool(value))
            elif self.cap.kind == "value":
                if self.cap.value_type == "select":
                    self._select_value(value)
                else:
                    self.var.set(_format_value(self.cap, value))
        finally:
            self._updating = False


class SectionCardView(ui.Card):
    def __init__(self, master, section, caps, state, icon_name, on_change, on_action):
        super().__init__(master, padding=0)
        self.caps = caps
        header = ttk.Frame(self, padding=(18, 14, 18, 12))
        header.pack(fill="x")
        icon_label = ttk.Label(header, image=ui.icon(header, icon_name, 18, color=theme.ACCENT))
        icon_label.pack(side="left")
        ttk.Label(header, text=section, style="Strong.TLabel", font=theme.font(header, 11, True)).pack(
            side="left", padx=(8, 0)
        )
        self.badge = ui.Badge(header, text="0/0", kind="Neutral")
        self.badge.pack(side="right")
        divider(self).pack(fill="x")
        self.rows = {}
        for index, cap in enumerate(caps):
            row = CapabilityRow(self, cap, state.get(cap.id, cap.default), on_change, on_action)
            row.pack(fill="x")
            self.rows[cap.id] = row
            if index < len(caps) - 1:
                divider(self).pack(fill="x", padx=18)
        self.update_counts(state)

    def update_counts(self, state):
        features = [cap for cap in self.caps if cap.kind == "feature"]
        if not features:
            self.badge.configure(text=str(len(self.caps)), style="Neutral.Badge.TLabel")
            return
        active = sum(1 for cap in features if state.get(cap.id))
        kind = "Success" if active else "Neutral"
        self.badge.configure(text=f"{active}/{len(features)}", style=f"{kind}.Badge.TLabel")

    def set_enabled(self, enabled):
        for row in self.rows.values():
            row.set_enabled(enabled)

    def apply_state(self, state):
        for row in self.rows.values():
            row.apply_state(state)
        self.update_counts(state)