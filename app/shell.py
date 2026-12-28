"""主窗口：侧边栏、页面路由、状态反馈与控制器事件桥接。"""
from __future__ import annotations

import queue
import tkinter as tk
import traceback
from collections import deque
from datetime import datetime
from tkinter import ttk

import tkwebui as ui

from host import error_log

from . import theme, widgets
from .dialogs import TracebackDialog, confirm
from .settings_view import SectionCardView

SIDEBAR_WIDTH = 236
EVENT_BATCH_LIMIT = 64
ICON_CYCLE = ("text", "speed", "navigation", "layers", "controls", "settings", "list", "timer", "chart", "folder")


class LauncherWindow:
    def __init__(self, root, controller, events):
        self.root = root
        self.controller = controller
        self.events = events
        self._closing = False
        self._poll_job = None
        self._presence_job = None
        self._phase = "idle"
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
        self._presence_job = self.root.after(1000, self._poll_presence)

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
        width, height, x, y = ui.initial_window_bounds(self.root, 1040, 680)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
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
            drag_widgets=(
                toolbar, drag_region, self.title_label, *self.sidebar_brand_widgets
            ),
            on_close=self.close,
            sidebar=self.sidebar,
        )
        self.inject_btn = ttk.Button(
            toolbar, text="注入", style="Primary.TButton", command=self._on_inject, takefocus=False
        )
        self.inject_btn.pack(side="right")
        widgets.divider(self.main).pack(side="top", fill="x")
        self.page_host = ttk.Frame(self.main)
        self.page_host.pack(fill="both", expand=True)

    def _build_sidebar(self, items):
        first_button = self.sidebar.buttons[items[0][0]][0]
        brand = ttk.Frame(self.sidebar, style="Sidebar.TFrame", padding=(18, 16, 14, 10))
        brand.pack(side="top", fill="x", before=first_button)
        logo = widgets.LogoMark(brand, bg=ui.PALETTE["sidebar"])
        logo.pack(side="left")
        title_box = ttk.Frame(brand, style="Sidebar.TFrame")
        title_box.pack(side="left", padx=(10, 0))
        title = ttk.Label(
            title_box, text="ToyLauncher", style="Sidebar.Strong.TLabel",
            font=theme.font(self.root, 12, True)
        )
        title.pack(anchor="w")
        version = ttk.Label(title_box, text="1.0", style="Sidebar.Muted.TLabel")
        version.pack(anchor="w", pady=(1, 0))
        self.sidebar_brand_widgets = (brand, logo, title_box, title, version)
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
        self._phase = phase
        if phase == "attached":
            text, color = "已连接", theme.SUCCESS
            self.inject_btn.configure(text="已注入", state="disabled")
            enabled = True
        elif phase in ("starting", "injecting"):
            label = "启动中" if phase == "starting" else "注入中"
            text, color = label, theme.INFO
            self.inject_btn.configure(text=label, state="disabled")
            enabled = False
        else:
            text, color = "未连接", theme.NEUTRAL
            self._refresh_action_button()
            enabled = False
        self.card_phase.set_value(text, color)
        self.target_card.set_status(text, color)
        for card in self._section_cards.values():
            card.set_enabled(enabled)

    def _refresh_action_button(self):
        if self._phase != "idle":
            return
        label = "注入" if self.controller.target_running() else "启动"
        if str(self.inject_btn.cget("text")) != label:
            self.inject_btn.configure(text=label)
        if str(self.inject_btn.cget("state")) != "normal":
            self.inject_btn.configure(state="normal")

    def _poll_presence(self):
        if self._closing:
            return
        try:
            self._refresh_action_button()
        except Exception:
            error_log.append_error("gui", f"presence\n{traceback.format_exc()}")
        finally:
            if not self._closing:
                self._presence_job = self.root.after(1000, self._poll_presence)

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
        if dialog is None or dialog._closed:
            self._traceback_dialog = TracebackDialog(self.root, text)
            return
        dialog.set_content(text)
        dialog.lift()

    def _handle_event(self, event):
        kind = event["event"]
        if kind == "phase":
            self._render_phase(event["phase"])
        elif kind == "state":
            self._apply_state(event["state"])
        elif kind == "status":
            self._append_event(event["text"], event["level"])
        elif kind == "error":
            self._append_event("Traceback", "error")
            self._show_traceback(event["text"])

    def _poll(self):
        if self._closing:
            return
        try:
            for _ in range(EVENT_BATCH_LIMIT):
                try:
                    event = self.events.get_nowait()
                except queue.Empty:
                    break
                try:
                    self._handle_event(event)
                except Exception:
                    kind = event.get("event") if isinstance(event, dict) else type(event).__name__
                    error_log.append_error("gui", f"event={kind}\n{traceback.format_exc()}")
        finally:
            if not self._closing:
                self._poll_job = self.root.after(50, self._poll)

    def close(self):
        if self._closing:
            return
        self._closing = True
        if self._poll_job is not None:
            self.root.after_cancel(self._poll_job)
            self._poll_job = None
        if self._presence_job is not None:
            self.root.after_cancel(self._presence_job)
            self._presence_job = None
        self.root.destroy()