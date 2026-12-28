"""注入控制器：注入流程与通用能力状态管理，不感知任何具体功能。"""
from __future__ import annotations

import os
import threading
import traceback

from . import capability, config, error_log, protocol
from .bridge import StateServer
from .hotkeys import HotkeyManager
from win import early_apc, swh_inject


class InjectController:
    """GUI 无关的控制器：通过 on_event 输出 phase / state / status / error 事件。"""

    def __init__(self, on_event=None, target=None, host=config.BRIDGE_HOST,
                 port=config.BRIDGE_PORT, bridge_file=config.BRIDGE_FILE):
        self.on_event = on_event
        self.registry = capability.load_features(config.FEATURES_DIR)
        if target is None:
            target = self.registry.target
        if target is None:
            raise ValueError("功能目录缺少有效的目标声明")
        self.target = target
        self.state = self.registry.default_state()
        self.connected = False
        self._injecting = False
        self._closed = False
        self._lock = threading.Lock()
        self._push_lock = threading.RLock()
        self._ready_event = threading.Event()
        self._ready_result = None
        self._ready_epoch = 0
        self._expected_pid = 0
        self._target_pid = 0
        self._log_offset = error_log.log_size()
        self.server = StateServer(
            on_ready=self._on_ready,
            on_message=self._on_message,
            on_disconnect=self._on_disconnect,
            host=host, port=port, bridge_file=bridge_file)
        self.hotkeys = None
        bindings = [(cap.id, cap.hotkey) for cap in self.registry.items if cap.hotkey]
        if bindings:
            try:
                self.hotkeys = HotkeyManager(
                    bindings, self._hotkey_active, self._dispatch_hotkey)
                self.hotkeys.start()
            except Exception:
                self.server.close()
                raise
        for name, exc in self.registry.load_errors:
            text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            error_log.append_error("host", f"load:{name}\n{text}")
            self._emit({"event": "error", "text": text})

    def _emit(self, event: dict):
        if self.on_event is not None and not self._closed:
            self.on_event(event)

    def _emit_phase(self, phase: str):
        self._emit({"event": "phase", "phase": phase})

    def _emit_state(self):
        with self._lock:
            state = dict(self.state)
        self._emit({"event": "state", "state": state})

    def _status(self, text: str, level: str = "neutral"):
        if level == "error":
            error_log.append_error("host", text)
        self._emit({"event": "status", "text": text, "level": level})

    def _reset_ready(self):
        self._ready_event.clear()
        with self._lock:
            self._ready_result = None
            self._ready_epoch = 0
            self._expected_pid = 0

    def _attach(self, pid, raw_state=None, expected_epoch=None):
        if not protocol.pid_ok(pid):
            return False, False
        reject = 0
        newly = False
        disconnected = False
        with self._lock:
            if self._closed:
                return False, False
            conn_ok, epoch = self.server.connection_state()
            if not conn_ok or (expected_epoch is not None and epoch != expected_epoch):
                disconnected = True
            else:
                expected = self._expected_pid
                if expected and expected != pid:
                    reject = expected
                elif self.connected and self._target_pid and self._target_pid != pid:
                    reject = self._target_pid
                elif not (self.connected and self._target_pid == pid):
                    self._target_pid = pid
                    if raw_state is not None:
                        self.state = self.registry.normalize_state(raw_state)
                    self.connected = True
                    self._log_offset = error_log.log_size()
                    newly = True
        if disconnected:
            self._status("连接已断开，无法完成握手", "error")
            return False, False
        if reject:
            self._status(
                f"连接被拒绝：对端 PID 不匹配（期望 {reject}，收到 {pid}）", "error")
            return False, False
        if newly:
            self._emit_phase("attached")
            self._emit_state()
        return True, newly

    def _on_ready(self, result):
        _conn_ok, epoch = self.server.connection_state()
        with self._lock:
            self._ready_result = result
            self._ready_epoch = epoch
            self._ready_event.set()
            injecting = self._injecting
        if injecting or not result.get("ok"):
            return
        with self._push_lock:
            accepted, newly = self._attach(result.get("pid"), expected_epoch=epoch)
            if accepted and newly:
                self._push_locked("已连接")

    def _on_message(self, msg):
        event = msg.get("event")
        if event == protocol.EVENT_ATTACHED:
            pid = msg.get("pid")
            if not protocol.pid_ok(pid):
                self._status("连接被拒绝：attached 缺少有效 PID", "error")
                return False
            _conn_ok, epoch = self.server.connection_state()
            with self._push_lock:
                accepted, _newly = self._attach(
                    pid, msg.get("state"), expected_epoch=epoch)
                if not accepted:
                    return False
                self._push_locked("已连接")
            return True
        if event == protocol.EVENT_ERROR:
            self._emit({"event": "error", "text": str(msg.get("text") or "")})
        return True

    def _mark_disconnected(self, reason=None, *, check_native_av=False):
        with self._push_lock:
            with self._lock:
                was_connected = self.connected
                self.connected = False
                self._target_pid = 0
                if was_connected:
                    self.state = self.registry.default_state()
                had_pending_ready = self._ready_result is not None
                self._ready_result = None
                self._ready_epoch = 0
                self._expected_pid = 0
            self._ready_event.clear()
            if had_pending_ready:
                self._ready_event.set()
            if not was_connected:
                return False
            self._emit_phase("idle")
            self._emit_state()
            if reason is None:
                if check_native_av and error_log.native_av_since(self._log_offset):
                    reason = (
                        f"目标进程已退出：检测到 native AV（详情已保存到 {config.ERROR_LOG_FILE}）")
                else:
                    reason = "连接已断开"
            self._status(reason, "error")
            return True

    def _on_disconnect(self):
        self._mark_disconnected(check_native_av=True)

    def _hotkey_active(self, foreground_pid: int) -> bool:
        if not foreground_pid:
            return False
        with self._lock:
            if self._closed:
                return False
            if foreground_pid == os.getpid():
                return True
            return bool(self.connected and foreground_pid == self._target_pid)

    def _dispatch_hotkey(self, cap_id: str):
        cap = self.registry.get(cap_id)
        with self._lock:
            if self._closed:
                return
            connected = self.connected
            active = bool(self.state.get(cap_id))
        if cap.kind == capability.KIND_FEATURE:
            self.set_value(cap_id, not active)
        elif cap.kind == capability.KIND_ACTION and connected:
            self.run_action(cap_id)

    def _push_locked(self, prefix: str) -> bool:
        with self._lock:
            if not self.connected:
                return False
            state = dict(self.state)
        error = self.registry.validate(state)
        if error:
            self._status(error, "error")
            return False
        if not self.server.send_state(state):
            self._mark_disconnected("同步失败：连接已断开")
            return False
        summary = self.registry.summarize(state)
        self._status(f"{prefix} · {summary}", "ok")
        return True

    def set_value(self, cap_id: str, raw):
        cap = self.registry.get(cap_id)
        if cap is None or cap.kind == capability.KIND_ACTION:
            return None
        with self._push_lock:
            value, error = self.registry.coerce(cap, raw)
            if error:
                with self._lock:
                    connected = self.connected
                if connected:
                    self._status(error, "error")
                return None
            with self._lock:
                connected = self.connected
                candidate = dict(self.state)
            candidate[cap_id] = value
            error = self.registry.validate(candidate)
            if error:
                if connected:
                    self._status(error, "error")
                    self._emit_state()
                return None
            with self._lock:
                self.state[cap_id] = value
                connected = self.connected
            self._emit_state()
            if connected:
                self._push_locked("已注入")
        return value

    def run_action(self, cap_id: str):
        cap = self.registry.get(cap_id)
        if cap is None or cap.kind != capability.KIND_ACTION:
            return False
        with self._push_lock:
            with self._lock:
                if not self.connected:
                    return False
            if self.server.send_action(cap_id):
                return True
            self._mark_disconnected("动作发送失败：连接已断开")
            return False

    def start_inject(self):
        with self._lock:
            if self.connected or self._injecting:
                return
            self._injecting = True
        threading.Thread(target=self._inject_worker, daemon=True).start()

    def _inject_worker(self):
        connected = False
        handled_ready = False
        try:
            target = self.target
            self._status(f"查找 {target.exe_name}...", "neutral")
            try:
                existing_pid = early_apc.find_process(target.exe_name)
            except Exception as exc:
                self._status(f"查找失败: {exc}", "error")
                return
            launched = existing_pid is None
            if launched:
                try:
                    exe_path = target.resolve_exe_path()
                except Exception as exc:
                    self._status(f"解析启动路径失败: {exc}", "error")
                    return
                if not exe_path:
                    self._status(f"未能解析 {target.exe_name} 的启动路径", "error")
                    return
                self._emit_phase("starting")
                self._status(f"未找到 {target.exe_name} · 启动中", "neutral")
                self._reset_ready()
                self._log_offset = error_log.log_size()
                try:
                    pid = early_apc.launch_and_inject(
                        exe_path, config.BOOT_DLL, config.READY_EVENT_FMT)
                except Exception as exc:
                    self._status(f"启动失败: {exc}", "error")
                    return
                module_name = os.path.basename(config.BOOT_DLL)
            else:
                self._emit_phase("injecting")
                self._status(f"PID {existing_pid} · 注入中", "neutral")
                try:
                    pid = swh_inject.find_target_process(target.exe_name, target.window_title)
                except Exception as exc:
                    self._status(f"查找失败: {exc}", "error")
                    return
                if not pid:
                    self._status(
                        f"目标进程已运行，但未找到窗口「{target.window_title}」", "error")
                    return
                self._reset_ready()
                self._log_offset = error_log.log_size()
                try:
                    module = swh_inject.inject(
                        pid, config.BOOT_DLL, config.READY_EVENT_FMT, config.LOADED_EVENT_FMT)
                except swh_inject.AlreadyLoadedError as exc:
                    self._status(f"{exc}", "neutral")
                    return
                except Exception as exc:
                    self._status(f"注入失败: {exc}", "error")
                    return
                module_name = module["name"]
            with self._lock:
                self._expected_pid = pid
            boot_error = error_log.find_boot_error(
                error_log.read_since(self._log_offset), pid)
            if boot_error:
                self._status(f"初始化失败: {boot_error}", "error")
                return
            self._ready_event.wait(2.5)
            with self._lock:
                result = self._ready_result
                ready_epoch = self._ready_epoch
            if result is not None:
                handled_ready = True
            if result is not None and result.get("ok"):
                if result.get("pid") != pid:
                    self._status(
                        f"初始化失败: 对端 PID 不匹配（期望 {pid}，收到 {result.get('pid')!r}）",
                        "error")
                    return
                with self._push_lock:
                    accepted, newly = self._attach(pid, expected_epoch=ready_epoch)
                    if not accepted:
                        return
                    connected = True
                    pushed = self._push_locked("已注入") if newly else True
                    if pushed:
                        prefix = "启动并注入成功" if launched else "注入成功"
                        self._status(f"{prefix} · PID {pid} · {module_name}", "ok")
                return
            if result is not None:
                msg = result.get("error") or "未知错误"
                self._status(f"初始化失败: {msg}", "error")
            else:
                self._status("未收到初始化确认", "error")
        finally:
            with self._push_lock:
                with self._lock:
                    self._injecting = False
                    still_connected = self.connected
                    late = None if handled_ready else self._ready_result
                    late_epoch = self._ready_epoch
                if not still_connected and late is not None and late.get("ok"):
                    accepted, newly = self._attach(
                        late.get("pid"), expected_epoch=late_epoch)
                    if accepted and newly:
                        self._push_locked("已连接")
                    with self._lock:
                        still_connected = self.connected
                if not connected and not still_connected:
                    self._emit_phase("idle")

    def close(self):
        self._closed = True
        if self.hotkeys is not None:
            self.hotkeys.stop()
        self.server.close()

    def target_running(self) -> bool:
        try:
            return early_apc.find_process(self.target.exe_name) is not None
        except Exception:
            return False