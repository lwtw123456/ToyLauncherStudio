"""能力注册表：功能元数据、默认状态、类型归一化与功能模块加载。"""
from __future__ import annotations

import importlib
import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import payload.features
    import payload.runtime
    import payload.safetyhook_c

KIND_FEATURE = "feature"
KIND_VALUE = "value"
KIND_ACTION = "action"
VALUE_TYPES = ("int", "float", "string", "select")


@dataclass
class TargetSpec:
    exe_name: str
    window_title: str


@dataclass
class Capability:
    id: str
    kind: str
    value_type: str
    label: str
    group: str = "功能"
    section: str = ""
    hint: str = ""
    short_label: str = ""
    default: object = None
    minimum: object = None
    maximum: object = None
    step: object = None
    options: tuple = ()
    confirm_title: str = ""
    confirm_message: str = ""
    danger: bool = False
    hotkey: str = ""


def _normalize_options(options):
    if isinstance(options, Mapping):
        entries = list(options.items())
    else:
        entries = list(options or ())
    if not entries:
        raise ValueError("select 至少需要一个选项")
    normalized = []
    seen = set()
    for item in entries:
        if isinstance(item, str):
            value = label = item
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            value, label = item
        else:
            raise ValueError(f"无法识别的选项: {item!r}")
        value, label = str(value), str(label)
        if value in seen:
            raise ValueError(f"选项值重复: {value}")
        seen.add(value)
        normalized.append((value, label))
    return tuple(normalized)


class CapabilityRegistry:
    def __init__(self, target=None):
        self._items = []
        self._by_id = {}
        self.modules = []
        self.load_errors = []
        self.target = target

    @property
    def items(self):
        return list(self._items)

    def get(self, cap_id):
        return self._by_id.get(cap_id)

    def _add(self, cap):
        if cap.id in self._by_id:
            raise ValueError(f"重复的能力 id: {cap.id}")
        self._items.append(cap)
        self._by_id[cap.id] = cap

    def add_feature(self, cap_id, label, *, group="功能", section="", hint="",
                    short_label="", default=False, hotkey=""):
        self._add(Capability(
            id=cap_id, kind=KIND_FEATURE, value_type="bool", label=label,
            group=group, section=section, hint=hint, short_label=short_label,
            default=bool(default), hotkey=str(hotkey or "")))

    def add_value(self, cap_id, value_type, label, *, default=None, options=None,
                  group="功能", section="", hint="", minimum=None, maximum=None, step=None):
        if value_type not in VALUE_TYPES:
            raise ValueError(f"不支持的数值类型: {value_type}")
        normalized_options = ()
        if value_type == "select":
            normalized_options = _normalize_options(options)
            allowed = [value for value, _label in normalized_options]
            default = allowed[0] if default is None else str(default)
            if default not in allowed:
                raise ValueError(f"{cap_id}: 默认值不在选项中: {default}")
        elif default is None:
            default = {"int": 0, "float": 0.0, "string": ""}[value_type]
        self._add(Capability(
            id=cap_id, kind=KIND_VALUE, value_type=value_type, label=label,
            group=group, section=section, hint=hint, default=default,
            minimum=minimum, maximum=maximum, step=step, options=normalized_options))

    def add_select(self, cap_id, label, options, *, default=None, group="功能",
                   section="", hint=""):
        self.add_value(cap_id, "select", label, default=default, options=options,
                       group=group, section=section, hint=hint)

    def add_action(self, cap_id, label, *, group="功能", section="", hint="",
                   short_label="", confirm_title="", confirm_message="", danger=False,
                   hotkey=""):
        self._add(Capability(
            id=cap_id, kind=KIND_ACTION, value_type="", label=label,
            group=group, section=section, hint=hint, short_label=short_label,
            confirm_title=confirm_title, confirm_message=confirm_message,
            danger=bool(danger), hotkey=str(hotkey or "")))

    def grouped(self):
        groups = []
        index = {}
        for cap in self._items:
            if cap.group not in index:
                index[cap.group] = len(groups)
                groups.append((cap.group, []))
            groups[index[cap.group]][1].append(cap)
        return groups

    def default_state(self):
        return {cap.id: cap.default for cap in self._items
                if cap.kind != KIND_ACTION}

    def coerce(self, cap, raw):
        if cap.kind == KIND_ACTION:
            return None, f"{cap.label}是动作，不能作为状态设置"
        if cap.kind == KIND_FEATURE:
            return bool(raw), None
        if cap.value_type == "string":
            return ("" if raw is None else str(raw)), None
        if cap.value_type == "select":
            value = "" if raw is None else str(raw)
            if value not in {item[0] for item in cap.options}:
                return None, f"{cap.label}不在可选项中"
            return value, None
        if cap.value_type == "int":
            try:
                if isinstance(raw, bool):
                    raise ValueError
                value = int(str(raw).strip()) if isinstance(raw, str) else int(raw)
            except (TypeError, ValueError):
                return None, self._number_error(cap, "整数")
            return self._clamp(cap, value), None
        try:
            value = float(str(raw).strip()) if isinstance(raw, str) else float(raw)
        except (TypeError, ValueError):
            return None, self._number_error(cap, "数值")
        if not math.isfinite(value):
            return None, self._number_error(cap, "数值")
        return self._clamp(cap, value), None

    @staticmethod
    def _clamp(cap, value):
        if cap.minimum is not None and value < cap.minimum:
            value = cap.minimum
        if cap.maximum is not None and value > cap.maximum:
            value = cap.maximum
        return value

    @staticmethod
    def _number_error(cap, word):
        if cap.minimum is not None and cap.maximum is not None:
            return f"{cap.label}需要是 {cap.minimum}~{cap.maximum} 的{word}"
        return f"{cap.label}需要是{word}"

    def normalize_state(self, raw):
        state = self.default_state()
        if isinstance(raw, dict):
            for cap in self._items:
                if cap.kind == KIND_ACTION:
                    continue
                if cap.id in raw:
                    value, error = self.coerce(cap, raw[cap.id])
                    if error is None:
                        state[cap.id] = value
        return state

    def validate(self, state):
        for _name, module in self.modules:
            fn = getattr(module, "validate", None)
            if callable(fn):
                message = fn(state)
                if message:
                    return str(message)
        return None

    def summarize(self, state):
        parts = []
        for _name, module in self.modules:
            fn = getattr(module, "summary", None)
            if callable(fn):
                text = fn(state)
                if text:
                    parts.append(str(text))
        if parts:
            return "、".join(parts)
        labels = [cap.short_label or cap.label for cap in self._items
                  if cap.kind == KIND_FEATURE and state.get(cap.id)]
        return "、".join(labels) if labels else "均未开启"


def _load_module(path):
    return importlib.import_module(f"payload.features.{path.stem}")


def _load_target():
    module = importlib.import_module("payload.features._target")
    exe_name = getattr(module, "EXE_NAME", None)
    window_title = getattr(module, "WINDOW_TITLE", None)
    if not isinstance(exe_name, str) or not exe_name.strip():
        raise ValueError("目标声明缺少 EXE_NAME")
    if not isinstance(window_title, str) or not window_title.strip():
        raise ValueError("目标声明缺少 WINDOW_TITLE")
    return TargetSpec(exe_name.strip(), window_title.strip())


def load_features(directory):
    directory = os.path.abspath(os.fspath(directory))
    if not os.path.isdir(directory):
        raise FileNotFoundError(f"功能目录不存在: {directory}")
    core_dir = os.path.dirname(os.path.dirname(directory))
    if core_dir not in sys.path:
        sys.path.insert(0, core_dir)
    target = _load_target()
    entries = []
    load_errors = []
    for path in sorted(Path(directory).glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            module = _load_module(path)
            order = getattr(module, "ORDER", 100)
        except Exception as exc:
            load_errors.append((path.name, exc))
            continue
        entries.append((order, path.name, module))
    entries.sort(key=lambda item: (item[0], item[1]))
    registry = CapabilityRegistry(target=target)
    registry.load_errors = load_errors
    for _order, name, module in entries:
        temp = CapabilityRegistry()
        try:
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError(f"功能模块缺少 register(registry): {name}")
            register(temp)
            existing = set(registry._by_id)
            for cap in temp._items:
                if cap.id in existing:
                    raise ValueError(f"重复的能力 id: {cap.id}")
        except Exception as exc:
            load_errors.append((name, exc))
            continue
        for cap in temp._items:
            registry._add(cap)
        registry.modules.append((name, module))
    return registry