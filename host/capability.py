"""能力注册表：功能元数据、默认状态、类型归一化与功能模块加载。"""
from __future__ import annotations

import hashlib
import importlib.util
import math
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .hotkeys import parse_hotkey

KIND_FEATURE = "feature"
KIND_VALUE = "value"
KIND_ACTION = "action"
VALUE_TYPES = ("int", "float", "string", "select")


@dataclass
class TargetSpec:
    exe_name: str
    window_title: str
    exe_path: str = ""
    exe_path_resolver: Callable[[], str] | None = None
    setup_ready: Callable[[object], bool] | None = None

    def resolve_exe_path(self) -> str:
        if self.exe_path_resolver is not None:
            resolved = self.exe_path_resolver()
            if not isinstance(resolved, str):
                raise ValueError("resolve_exe_path() 必须返回字符串")
            resolved = resolved.strip()
            if resolved:
                return resolved
        return self.exe_path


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


def _validate_number(cap_id, value_type, value, field):
    word = "整数" if value_type == "int" else "数值"
    if isinstance(value, bool):
        raise ValueError(f"{cap_id}: {field}必须是{word}")
    if value_type == "int":
        if not isinstance(value, int):
            raise ValueError(f"{cap_id}: {field}必须是整数")
        return value
    if not isinstance(value, (int, float)):
        raise ValueError(f"{cap_id}: {field}必须是数值")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{cap_id}: {field}必须是有限数值")
    return number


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
        if not isinstance(default, bool):
            raise ValueError(f"{cap_id}: 默认值必须是布尔值")
        self._add(Capability(
            id=cap_id, kind=KIND_FEATURE, value_type="bool", label=label,
            group=group, section=section, hint=hint, short_label=short_label,
            default=default, hotkey=str(hotkey or "")))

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
        elif value_type in ("int", "float"):
            if minimum is not None:
                minimum = _validate_number(cap_id, value_type, minimum, "minimum")
            if maximum is not None:
                maximum = _validate_number(cap_id, value_type, maximum, "maximum")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ValueError(f"{cap_id}: minimum 不能大于 maximum")
            if default is None:
                default = 0 if value_type == "int" else 0.0
            default = _validate_number(cap_id, value_type, default, "默认值")
            if ((minimum is not None and default < minimum)
                    or (maximum is not None and default > maximum)):
                raise ValueError(f"{cap_id}: 默认值超出范围: {default}")
        elif default is None:
            default = ""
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
        if danger and not str(confirm_message or "").strip():
            raise ValueError(f"{cap_id}: danger=True 时必须提供 confirm_message")
        if hotkey and str(confirm_message or ""):
            raise ValueError(f"{cap_id}: 需要确认的动作不能绑定快捷键")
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
            if isinstance(raw, bool):
                return raw, None
            if isinstance(raw, (int, float)) and raw in (0, 1):
                return bool(raw), None
            if isinstance(raw, str):
                value = raw.strip().lower()
                if value in ("true", "1", "on", "yes"):
                    return True, None
                if value in ("false", "0", "off", "no", ""):
                    return False, None
            return None, f"{cap.label}需要是布尔值"
        if cap.value_type == "string":
            return ("" if raw is None else str(raw)), None
        if cap.value_type == "select":
            value = "" if raw is None else str(raw)
            if value not in {item[0] for item in cap.options}:
                return None, f"{cap.label}不在可选项中"
            return value, None
        if cap.value_type == "int":
            try:
                if isinstance(raw, (bool, float)):
                    raise ValueError
                value = int(raw)
            except (TypeError, ValueError, OverflowError):
                return None, self._number_error(cap, "整数")
            return self._clamp(cap, value), None
        if isinstance(raw, bool):
            return None, self._number_error(cap, "数值")
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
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


def _package_for(directory):
    name = "_toy_features_" + hashlib.sha1(directory.encode("utf-8")).hexdigest()[:12]
    if name not in sys.modules:
        spec = importlib.util.spec_from_loader(name, loader=None, is_package=True)
        package = importlib.util.module_from_spec(spec)
        package.__path__ = [directory]
        sys.modules[name] = package
    return name


def _load_module(path, package_name):
    name = f"{package_name}.{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载功能模块: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def _load_target(directory, package_name):
    path = Path(directory) / "_target.py"
    if not path.is_file():
        raise FileNotFoundError(f"缺少目标声明: {path}")
    module = _load_module(path, package_name)
    exe_name = getattr(module, "EXE_NAME", None)
    window_title = getattr(module, "WINDOW_TITLE", None)
    exe_path = getattr(module, "EXE_PATH", "")
    resolver = getattr(module, "resolve_exe_path", None)
    setup_ready = getattr(module, "setup_ready", None)
    if not isinstance(exe_name, str) or not exe_name.strip():
        raise ValueError("目标声明缺少 EXE_NAME")
    if not isinstance(window_title, str) or not window_title.strip():
        raise ValueError("目标声明缺少 WINDOW_TITLE")
    if not isinstance(exe_path, str):
        raise ValueError("目标声明中的 EXE_PATH 必须是字符串")
    if resolver is not None and not callable(resolver):
        raise ValueError("目标声明中的 resolve_exe_path 必须是可调用函数")
    if setup_ready is not None and not callable(setup_ready):
        raise ValueError("目标声明中的 setup_ready 必须是可调用函数")
    exe_path = exe_path.strip()
    if resolver is None and not exe_path:
        raise ValueError("目标声明缺少 EXE_PATH 或 resolve_exe_path")
    return TargetSpec(
        exe_name.strip(), window_title.strip(), exe_path, resolver, setup_ready)


def load_features(directory):
    directory = os.path.abspath(os.fspath(directory))
    if not os.path.isdir(directory):
        raise FileNotFoundError(f"功能目录不存在: {directory}")
    core_dir = os.path.dirname(os.path.dirname(directory))
    if core_dir not in sys.path:
        sys.path.insert(0, core_dir)
    package_name = _package_for(directory)
    target = _load_target(directory, package_name)
    entries = []
    load_errors = []
    for path in sorted(Path(directory).glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            module = _load_module(path, package_name)
            order = getattr(module, "ORDER", 100)
        except Exception as exc:
            load_errors.append((path.name, exc))
            continue
        entries.append((order, path.name, module))
    entries.sort(key=lambda item: (item[0], item[1]))
    registry = CapabilityRegistry(target=target)
    registry.load_errors = load_errors
    seen_hotkeys = {}
    for _order, name, module in entries:
        temp = CapabilityRegistry()
        hotkey_keys = {}
        try:
            register = getattr(module, "register", None)
            if not callable(register):
                raise AttributeError(f"功能模块缺少 register(registry): {name}")
            register(temp)
            existing = set(registry._by_id)
            for cap in temp._items:
                if cap.id in existing:
                    raise ValueError(f"重复的能力 id: {cap.id}")
                if cap.hotkey:
                    hotkey = parse_hotkey(cap.hotkey)
                    key = (hotkey.key, hotkey.modifiers)
                    if key in seen_hotkeys:
                        raise ValueError(
                            f"热键冲突: {cap.hotkey} ({seen_hotkeys[key]} / {cap.id})")
                    if key in hotkey_keys:
                        raise ValueError(
                            f"热键冲突: {cap.hotkey} ({hotkey_keys[key]} / {cap.id})")
                    hotkey_keys[key] = cap.id
        except Exception as exc:
            load_errors.append((name, exc))
            continue
        for cap in temp._items:
            registry._add(cap)
        seen_hotkeys.update(hotkey_keys)
        registry.modules.append((name, module))
    return registry