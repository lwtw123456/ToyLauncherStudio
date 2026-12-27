"""弹窗组件：完整 Traceback 查看器与危险动作确认。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import tkwebui as ui


class TracebackDialog(ui.Modal):
    def __init__(self, master, content=""):
        super().__init__(master, "Traceback", width=760, height=500)
        self.primary.configure(text="复制", style="Primary.TButton", command=self._copy)
        self.secondary.configure(text="关闭", command=self.close)
        self.secondary.pack(side="right", padx=8)
        frame = tk.Frame(self.body, bg="#0F172A", highlightthickness=0, bd=0)
        frame.pack(fill="both", expand=True)
        self.text = tk.Text(
            frame,
            wrap="word",
            bg="#0F172A",
            fg="#E5E7EB",
            insertbackground="#E5E7EB",
            selectbackground="#1D4ED8",
            selectforeground="#FFFFFF",
            relief="flat",
            bd=0,
            padx=16,
            pady=14,
            font=("Consolas", 9),
            height=18,
        )
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._content = ""
        self.set_content(content)

    def set_content(self, content):
        self._content = str(content or "")
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self._content)
        self.text.yview_moveto(0.0)
        self.text.configure(state="disabled")

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append(self._content)
        ui.notify(self.host, "已复制", title="Traceback", kind="success", duration=1600)


def confirm(master, cap):
    if not cap.confirm_message:
        return True
    return ui.Dialogs.confirm(
        master,
        cap.confirm_message,
        title=cap.confirm_title or cap.label,
        danger=bool(cap.danger),
    )