"""目标配置：以数据描述目标进程，使界面层不感知具体游戏。"""
from __future__ import annotations


class TargetSpec:
    __slots__ = ("exe_name", "window_title")

    def __init__(self, exe_name: str, window_title: str):
        self.exe_name = exe_name
        self.window_title = window_title


TARGET = TargetSpec(exe_name="YuanShen.exe", window_title="原神")