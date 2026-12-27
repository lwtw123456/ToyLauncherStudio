"""主窗口：侧边栏、页面路由、状态反馈与控制器事件桥接。"""
from __future__ import annotations

import queue
import tkinter as tk
from collections import deque
from datetime import datetime
from tkinter import ttk

import tkwebui as ui

from . import theme, widgets
from .dialogs import TracebackDialog, confirm
from .settings_view import SectionCardView

SIDEBAR_WIDTH = 236
ICON_CYCLE = ("text", "speed", "navigation", "layers", "controls", "settings", "list", "timer", "chart", "folder")


class LauncherWindow:
    def __init__(self, root, controller, events):
        self.root = root
        self.controller = controller
        self.events = events
        self._closing = False
        self._poll_job = None
        self._pages = {}
        self._current_page = None
        self._section_cards = {}
        self._activity = deque(maxlen=30)
        self._traceback_dialog = None
        self._sections = self._collect_sections()
        self._configure_root()
        self._build_layout()
        self._build_pages()
        self._apply_initial_state()
        self._poll_job = self.root.after(50, self._poll)

    def _collect_sections(self):
        order = []
        mapping = {}
        for cap in self.controller.registry.items:
            name = cap.section or cap.group or "其他"
            if name not in mapping:
                order.append(name)
                mapping[name] = []
            mapping[name].append(cap)
        return [(name, mapping[name]) for name in order]

    def _configure_root(self):
        self.root.title("ToyLauncher")
        self.root.geometry("1040x680")
        self.root.minsize(920, 600)
        self.root.configure(bg=ui.PALETTE["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build_layout(self):
        items = [("overview", "总览", "home")]
        for index, (name, _caps) in enumerate(self._sections):
            items.append((f"section:{name}", name, ICON_CYCLE[index % len(ICON_CYCLE)]))
        self.sidebar = ui.Sidebar(self.root, items, self._show_page, width=SIDEBAR_WIDTH)
        self.sidebar.pack(side="left", fill="y")
        self._build_sidebar(items)

        self.main = ttk.Frame(self.root, style="TFrame")
        self.main.pack(side="left", fill="both", expand=True)
        toolbar = ttk.Frame(self.main, padding=(22, 10, 10, 8))
        toolbar.pack(side="top", fill="x")
        drag_region = ttk.Frame(toolbar)
        drag_region.pack(side="left", fill="x", expand=True)
        self.page_title = tk.StringVar(master=self.root, value="总览")
        self.title_label = ttk.Label(
            drag_region, textvariable=self.page_title, font=theme.font(self.root, 15, True)
        )
        self.title_label.pack(side="left")
        self.chrome = ui.WindowChrome(
            self.root,
            toolbar,
            drag_widgets=(drag_region, self.title_label),
            on_close=self.close,
            sidebar=self.sidebar,
        )
        self.inject_btn = ttk.Button(
            toolbar, text="注入", style="Primary.TButton", command=self._on_inject, takefocus=False
        )
        self.inject_btn.pack(side="right", padx=(8, 0))
        self.phase_badge = ui.Badge(toolbar, text="未连接", kind="Neutral")
        self.phase_badge.pack(side="right", padx=(6, 4))
        widgets.divider(self.main).pack(side="top", fill="x")
        self.page_host = ttk.Frame(self.main)
        self.page_host.pack(fill="both", expand=True)

    def _build_sidebar(self, items):
        first_button = self.sidebar.buttons[items[0][0]][0]
        brand = ttk.Frame(self.sidebar, style="Sidebar.TFrame", padding=(18, 16, 14, 10))
        brand.pack(side="top", fill="x", before=first_button)
        widgets.LogoMark(brand, bg=ui.PALETTE["sidebar"]).pack(side="left")
        title_box = ttk.Frame(brand, style="Sidebar.TFrame")
        title_box.pack(side="left", padx=(10, 0))
        ttk.Label(
            title_box, text="ToyLauncher", style="Sidebar.Strong.TLabel",
            font=theme.font(self.root, 12, True)
        ).pack(anchor="w")
        ttk.Label(title_box, text="2.0", style="Sidebar.Muted.TLabel").pack(anchor="w", pady=(1, 0))
        widgets.divider(self.sidebar, bg=ui.PALETTE["border"]).pack(
            side="top", fill="x", padx=16, pady=(2, 10), before=first_button
        )
        self.target_card = widgets.TargetCard(self.sidebar, self.controller.target.exe_name)
        self.target_card.pack(side="bottom", fill="x", padx=12, pady=(8, 14))

    def _new_page(self, padding):
        page = ui.ScrollArea(self.page_host, reserve_scrollbar=True)
        body = ttk.Frame(page.body, padding=padding)
        body.pack(fill="both", expand=True)
        return page, body

    def _build_pages(self):
        overview, body = self._new_page((24, 18, 16, 24))
        metrics = ttk.Frame(body)
        metrics.pack(fill="x")
        for column in range(3):
            metrics.grid_columnconfigure(column, weight=1, uniform="metrics")
        self.card_phase = widgets.MetricCard(metrics, "状态", "未连接", dot=True)
        self.card_phase.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self.card_active = widgets.MetricCard(metrics, "生效功能", "0 / 0")
        self.card_active.grid(row=0, column=1, sticky="nsew", padx=(0, 10))
        self.card_groups = widgets.MetricCard(metrics, "功能分组", str(len(self._sections)))
        self.card_groups.grid(row=0, column=2, sticky="nsew")
        self.activity_card = widgets.ActivityCard(body)
        self.activity_card.pack(fill="both", expand=True, pady=(14, 0))
        self._pages["overview"] = overview

        for index, (name, caps) in enumerate(self._sections):
            page, body = self._new_page((24, 18, 16, 24))
            icon_name = ICON_CYCLE[index % len(ICON_CYCLE)]
            card = SectionCardView(
                body, name, caps, self.controller.state, icon_name,
                self._on_value_change, self._on_action
            )
            card.pack(fill="x")
            self._section_cards[name] = card
            self._pages[f"section:{name}"] = page

    def _apply_initial_state(self):
        state = dict(self.controller.state)
        self._apply_state(state)
        self._render_phase("idle")
        self._append_event("就绪", "neutral")
        self.sidebar.select("overview")

    def _show_page(self, key):
        page = self._pages.get(key)
        if page is None or page is self._current_page:
            return
        previous = self._current_page
        page.show(previous if previous is not None and previous.master is page.master else None)
        self._current_page = page
        label = "总览" if key == "overview" else key.split(":", 1)[1]
        self.page_title.set(label)

    def _render_phase(self, phase):
        if phase == "attached":
            text, color, kind = "已连接", theme.SUCCESS, "Success"
            self.inject_btn.configure(text="已注入", state="disabled")
            enabled = True
        elif phase == "injecting":
            text, color, kind = "注入中", theme.INFO, "Info"
            self.inject_btn.configure(text="注入中", state="disabled")
            enabled = False
        else:
            text, color, kind = "未连接", theme.NEUTRAL, "Neutral"
            self.inject_btn.configure(text="注入", state="normal")
            enabled = False
        self.phase_badge.configure(text=text, style=f"{kind}.Badge.TLabel")
        self.card_phase.set_value(text, color)
        self.target_card.set_status(text, color)
        for card in self._section_cards.values():
            card.set_enabled(enabled)

    def _apply_state(self, state):
        features = [cap for cap in self.controller.registry.items if cap.kind == "feature"]
        active = sum(1 for cap in features if state.get(cap.id))
        self.card_active.set_value(f"{active} / {len(features)}")
        for name, _caps in self._sections:
            self._section_cards[name].apply_state(state)

    def _on_inject(self):
        self.controller.start_inject()

    def _on_value_change(self, cap_id, raw):
        if not self.controller.connected:
            return None
        value = self.controller.set_value(cap_id, raw)
        if value is None:
            self._apply_state(dict(self.controller.state))
        return value

    def _on_action(self, cap):
        if not self.controller.connected:
            return
        if not confirm(self.root, cap):
            return
        self.controller.run_action(cap.id)

    def _append_event(self, text, level):
        stamp = datetime.now().strftime("%H:%M:%S")
        self._activity.append((stamp, str(text), level))
        entries = list(self._activity)[-8:][::-1]
        self.activity_card.render(entries)

    def _show_traceback(self, text):
        dialog = self._traceback_dialog
        if dialog is None or getattr(dialog, "_closed", True):
            self._traceback_dialog = TracebackDialog(self.root, text)
            return
        dialog.set_content(text)
        try:
            dialog.lift()
        except tk.TclError:
            pass

    def _handle_event(self, event):
        kind = event.get("event")
        if kind == "phase":
            self._render_phase(event.get("phase") or "idle")
        elif kind == "state":
            self._apply_state(event.get("state") or {})
        elif kind == "status":
            self._append_event(str(event.get("text") or ""), event.get("level") or "neutral")
        elif kind == "error":
            text = str(event.get("text") or "")
            self._append_event("Traceback", "error")
            self._show_traceback(text)

    def _poll(self):
        if self._closing:
            return
        try:
            while True:
                self._handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        try:
            self._poll_job = self.root.after(50, self._poll)
        except tk.TclError:
            pass

    def close(self):
        if self._closing:
            return
        self._closing = True
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None
        try:
            self.controller.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass