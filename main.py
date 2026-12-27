"""入口：初始化 TkWebUI 主题，装配控制器与主窗口。"""
from __future__ import annotations

import queue
import sys
import tkinter as tk
from tkinter import messagebox

import tkwebui as ui

from app import theme
from app.shell import LauncherWindow
from host.controller import InjectController


def main():
    ui.enable_dpi_awareness()
    try:
        root = tk.Tk()
    except Exception as exc:
        messagebox.showerror("ToyLauncher", f"{type(exc).__name__}: {exc}")
        return 1
    root.withdraw()
    events = queue.Queue()
    controller = None
    try:
        theme.apply(root)
        controller = InjectController(on_event=events.put)
        LauncherWindow(root, controller, events)
    except Exception as exc:
        try:
            messagebox.showerror("ToyLauncher", f"{type(exc).__name__}: {exc}", parent=root)
        finally:
            if controller is not None:
                try:
                    controller.close()
                except Exception:
                    pass
            root.destroy()
        return 1
    ui.reveal_window(root)
    try:
        root.mainloop()
    finally:
        if controller is not None:
            try:
                controller.close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())