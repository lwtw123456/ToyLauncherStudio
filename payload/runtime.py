"""目标进程内通用运行时：引导导入路径、加载功能模块、同步状态并上报结果。

线程契约：Hook 回调运行在游戏线程；状态接收线程执行 on_state 并同步启停 Hook；
ctx.state 只整体替换不原地修改，功能模块的内部状态只在游戏线程读写。
"""
import os
import sys
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for _p in (HERE, CORE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from host import capability, config, error_log
from host.bridge import StateClient
from payload import main_thread
from win.winffi import ffi

_KEEPALIVE = []


class _FeatureScope:
    """单功能初始化作用域：记录该功能创建的资源、监听器与动作，失败时回滚。"""

    def __init__(self, name):
        self.name = name
        self.resources = []
        self.listeners = []
        self.actions = []
        self.failed = False
        self.error = None


def _default_return(cdecl):
    """按函数指针声明返回安全的零值，用于 Hook 异常兜底。"""
    result = ffi.typeof(cdecl).result
    if result.kind == "void":
        return None
    if result.kind == "pointer":
        return ffi.NULL
    if result.kind == "primitive":
        if result.cname in ("float", "double"):
            return 0.0
        return 0
    return 0


class RuntimeContext:
    """暴露给功能模块的上下文：目标信息、状态字典、错误上报与 hook 保活。"""

    def __init__(self, target):
        self.target = target
        self.module = target.exe_name
        self.state = {}
        self.hooks = []
        self._client = None
        self._last_error = None
        self._last_error_time = 0.0
        self._pending_errors = []
        self._state_listeners = []
        self._actions = {}
        self._resolved = {}
        self._setup_finished = False
        self._pending_enable = []
        self._pending_ids = set()
        self._scope = None
        self._scopes = []

    def keep(self, *hooks):
        for hook in hooks:
            if not any(item is hook for item in self.hooks):
                self.hooks.append(hook)
                self._record_resource(hook)
        return hooks[0] if len(hooks) == 1 else hooks

    def _record_resource(self, handle):
        scope = self._scope
        if scope is not None:
            scope.resources.append(handle)

    def _begin_scope(self, name):
        scope = _FeatureScope(name)
        self._scopes.append(scope)
        self._scope = scope
        return scope

    def _end_scope(self, scope):
        if self._scope is scope:
            self._scope = None

    def _rollback_scope(self, scope):
        scope.failed = True
        self._pending_enable = [item for item in self._pending_enable if item[4] is not scope]
        self._pending_ids = {item[0] for item in self._pending_enable}
        for listener in reversed(scope.listeners):
            for index, item in enumerate(self._state_listeners):
                if item is listener:
                    del self._state_listeners[index]
                    break
        for action_id, handler, had_prev, prev in reversed(scope.actions):
            if self._actions.get(action_id) is handler:
                if had_prev:
                    self._actions[action_id] = prev
                else:
                    self._actions.pop(action_id, None)
        for handle in reversed(scope.resources):
            try:
                close = getattr(handle, "close", None)
                if callable(close):
                    close()
                    continue
                remove = getattr(handle, "remove", None)
                if callable(remove):
                    remove()
                    continue
                disable = getattr(handle, "disable", None)
                if callable(disable):
                    disable()
            except Exception as exc:
                self.report_error(f"cleanup:{scope.name}", exc)
        owned = {id(handle) for handle in scope.resources}
        self.hooks[:] = [item for item in self.hooks if id(item) not in owned]

    def _defer_enable(self, handle, enable, disable):
        key = id(handle)
        if key in self._pending_ids:
            return
        self._pending_ids.add(key)
        self._pending_enable.append((key, handle, enable, disable, self._scope))

    def _cancel_deferred(self, handle):
        key = id(handle)
        if key in self._pending_ids:
            self._pending_ids.discard(key)
            self._pending_enable = [item for item in self._pending_enable if item[0] != key]

    def _bind_deferred_switches(self, handle):
        raw_enable = handle.enable
        raw_disable = handle.disable

        def enable():
            if not self._setup_finished:
                self._defer_enable(handle, raw_enable, raw_disable)
                return handle
            return raw_enable()

        def disable():
            if not self._setup_finished:
                self._cancel_deferred(handle)
                return handle
            return raw_disable()

        handle.enable = enable
        handle.disable = disable
        raw_remove = getattr(handle, "remove", None)
        if raw_remove is not None:
            def remove():
                if not self._setup_finished:
                    self._cancel_deferred(handle)
                return raw_remove()

            handle.remove = remove
        return handle

    def finish_setup(self):
        """按功能作用域启用延迟的 Hook 与订阅，单个功能失败时回滚该功能。"""
        if self._setup_finished:
            return
        self._setup_finished = True
        pending, self._pending_enable = self._pending_enable, []
        self._pending_ids.clear()
        grouped = {}
        loose = []
        for item in pending:
            scope = item[4]
            if scope is None:
                loose.append(item)
            else:
                grouped.setdefault(id(scope), []).append(item)
        for scope in self._scopes:
            entries = grouped.pop(id(scope), [])
            if scope.failed:
                continue
            activated = []
            try:
                for _key, _handle, enable, disable, _scope in entries:
                    enable()
                    activated.append(disable)
            except Exception as exc:
                for disable in reversed(activated):
                    try:
                        disable()
                    except Exception as inner:
                        self.report_error(f"cleanup:{scope.name}", inner)
                scope.error = exc
                self.report_error(f"activate:{scope.name}", exc)
                self._rollback_scope(scope)
        leftover = list(loose)
        for entries in grouped.values():
            leftover.extend(entries)
        activated = []
        try:
            for _key, _handle, enable, disable, _scope in leftover:
                enable()
                activated.append(disable)
        except Exception:
            for disable in reversed(activated):
                try:
                    disable()
                except Exception:
                    pass
            raise

    def inline_hook(self, target_addr, signature, *, start_disabled=False):
        """装饰器：安装普通 inline Hook，自动保活、异常兜底并延迟到 setup 结束后启用。"""
        import safetyhook_c as sh

        def decorator(fn):
            hook_box = [None]
            frames = threading.local()
            name = getattr(fn, "__name__", "hook")

            def frame_stack():
                stack = getattr(frames, "stack", None)
                if stack is None:
                    stack = []
                    frames.stack = stack
                return stack

            def guarded(*args):
                stack = frame_stack()
                frame = {"called": False, "result": None}
                stack.append(frame)
                try:
                    return fn(*args)
                except Exception as exc:
                    self.report_error(f"inline:{name}", exc)
                    if frame["called"]:
                        return frame["result"]
                    hook = hook_box[0]
                    original = hook.original
                    if original is not None:
                        try:
                            return original(*args)
                        except Exception as inner:
                            self.report_error(f"inline_fallback:{name}", inner)
                    return _default_return(signature)
                finally:
                    stack.pop()

            guarded.__name__ = name
            hook = sh.inline_hook(
                target_addr, signature, flags=sh.SH_INLINE_START_DISABLED)(guarded)
            raw_original = hook.original

            def original(*args):
                stack = getattr(frames, "stack", None)
                frame = stack[-1] if stack else None
                result = raw_original(*args)
                if frame is not None:
                    frame["called"] = True
                    frame["result"] = result
                return result

            hook.original = original
            hook_box[0] = hook
            self.keep(hook)
            self._bind_deferred_switches(hook)
            if not start_disabled:
                hook.enable()
            return hook

        return decorator

    def mid_hook(self, target_addr, *, start_disabled=False):
        """装饰器：安装普通 Mid Hook，自动保活、异常兜底并延迟到 setup 结束后启用。"""
        import safetyhook_c as sh

        def decorator(fn):
            name = getattr(fn, "__name__", "midhook")

            def guarded(*args):
                try:
                    return fn(*args)
                except Exception as exc:
                    self.report_error(f"mid:{name}", exc)

            guarded.__name__ = name
            hook = sh.mid_hook(
                target_addr, flags=sh.SH_MID_START_DISABLED)(guarded)
            self.keep(hook)
            self._bind_deferred_switches(hook)
            if not start_disabled:
                hook.enable()
            return hook

        return decorator

    def shared_inline(self, name, target, signature):
        """创建并保活共享 inline Hook Hub。"""
        import safetyhook_c as sh
        hub = sh.SharedInlineHook(name, target, signature)
        self.keep(hub)
        return hub

    def shared_mid(self, name, target):
        """创建并保活共享 Mid Hook Hub。"""
        import safetyhook_c as sh
        hub = sh.SharedMidHook(name, target)
        self.keep(hub)
        return hub

    def subscribe(self, hub, name, handler, *, enabled=False):
        """订阅共享 Hook：自动保活，异常按 shared:<name> 上报；启用动作延迟到 setup 结束后。"""
        def on_error(sub_name, exc):
            self.report_error(f"shared:{sub_name}", exc)

        sub = hub.subscribe(name, handler, on_error=on_error)
        self.keep(sub)
        self._bind_deferred_switches(sub)
        if enabled:
            sub.enable()
        return sub

    def bind_toggle(self, key, *handles):
        """把状态键绑定到一组 Hook/订阅的启停，按 handle 记录生效状态并允许重试。"""
        applied = [None] * len(handles)

        def sync():
            active = bool(self.state.get(key))
            for index, handle in enumerate(handles):
                if applied[index] == active:
                    continue
                try:
                    handle.enable() if active else handle.disable()
                except Exception as exc:
                    applied[index] = None
                    name = getattr(handle, "name", None) or getattr(handle, "__name__", key)
                    self.report_error(f"hook:{name}", exc)
                else:
                    applied[index] = active

        self.keep(*handles)
        self.add_state_listener(sync)

    def resolve(self, sig, module=None):
        """在目标模块或指定模块中定位并缓存特征码地址。"""
        target_module = self.module if module is None else module
        key = (sig, target_module)
        cached = self._resolved.get(key)
        if cached:
            return cached
        from win import winmem
        addr = winmem.find(sig, module=target_module, executable_only=True)
        if addr:
            self._resolved[key] = addr
            return addr
        base = target_module if isinstance(target_module, int) else winmem.module_base(target_module)
        global_hit = winmem.find(sig, executable_only=True) or 0
        label = sig if isinstance(sig, (str, bytes)) else str(sig)
        raise RuntimeError(
            f"特征码未命中: {label[:36]}... "
            f"(module={target_module!r}, base={base:#x}, global_hit={global_hit:#x})")

    def run_on_main_thread(self, task, timeout_ms=2000):
        """把任务投递到目标窗口线程同步执行并返回结果。"""
        return main_thread.run(task, timeout_ms)

    def loop_task(self, task, *, interval_ms=50, main_thread=False, start_disabled=False):
        """创建并保活循环任务，按间隔在后台调度线程或目标窗口线程重复执行。"""
        from payload.loop_task import LoopTask
        loop = LoopTask(
            task, interval_ms, main_thread=main_thread,
            on_error=lambda name, exc: self.report_error(f"loop:{name}", exc))
        self.keep(loop)
        self._bind_deferred_switches(loop)
        if not start_disabled:
            loop.enable()
        return loop

    def add_state_listener(self, listener):
        self._state_listeners.append(listener)
        scope = self._scope
        if scope is not None:
            scope.listeners.append(listener)

    def register_action(self, action_id, handler):
        scope = self._scope
        if scope is not None:
            scope.actions.append((
                action_id, handler, action_id in self._actions, self._actions.get(action_id)))
        self._actions[action_id] = handler

    def on_action(self, action_id):
        handler = self._actions.get(action_id)
        if handler is None:
            self.report_error(f"action:{action_id}", KeyError(f"未注册动作: {action_id}"))
            return
        try:
            handler(self)
        except Exception as exc:
            self.report_error(f"action:{action_id}", exc)

    def on_state(self, state):
        self.state = dict(state)
        for listener in list(self._state_listeners):
            try:
                listener()
            except Exception as exc:
                self.report_error("state_listener", exc)

    def attach_client(self, client):
        self._client = client
        pending, self._pending_errors = self._pending_errors, []
        for text in pending:
            client.send_error(text)

    def report_error(self, where, exc):
        """把原始完整 traceback 经桥接回传给 GUI，保留文件名、行号和调用栈。"""
        text = _format_traceback(where, exc)
        now = time.monotonic()
        if text == self._last_error and now - self._last_error_time < 5.0:
            return
        self._last_error, self._last_error_time = text, now
        error_log.append_error("python", f"{where}\n{text}")
        if self._client is not None:
            self._client.send_error(text)
        elif len(self._pending_errors) < 5:
            self._pending_errors.append(text)


def _format_traceback(where, exc):
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if not exc.__traceback__:
        text = f"[{where}]\n{text}"
    return text


def _write_boot_status(error):
    error_log.append_boot_error(error)


def _send_failure(client, error):
    try:
        client.send_result(False, error)
    except (OSError, EOFError, ValueError):
        pass
    finally:
        try:
            client.close()
        except OSError:
            pass
    _write_boot_status(error)


def _fail_before_client(errors, error):
    try:
        client = StateClient(lambda state: None, lambda action_id: None)
    except OSError:
        _write_boot_status(error)
        return
    for text in errors[:5]:
        client.send_error(text)
    _send_failure(client, error)


def run():
    try:
        main_thread.start()
        registry = capability.load_features(config.FEATURES_DIR)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        _fail_before_client([_format_traceback("setup", exc)], error)
        return
    ctx = RuntimeContext(registry.target)
    _KEEPALIVE.append(ctx)
    load_errors = registry.load_errors
    for name, exc in load_errors:
        ctx.report_error(f"load:{name}", exc)
    scopes = []
    first_error = None
    for name, module in registry.modules:
        scope = ctx._begin_scope(name)
        scopes.append(scope)
        setup = getattr(module, "setup", None)
        try:
            if callable(setup):
                setup(ctx)
        except Exception as exc:
            if first_error is None:
                first_error = f"{type(exc).__name__}: {exc}"
            scope.error = exc
            ctx._end_scope(scope)
            ctx.report_error(f"setup:{name}", exc)
            ctx._rollback_scope(scope)
        else:
            ctx._end_scope(scope)
    if first_error is None and load_errors:
        _name, exc = load_errors[0]
        first_error = f"{type(exc).__name__}: {exc}"
    try:
        client = StateClient(ctx.on_state, ctx.on_action)
        ctx.attach_client(client)
    except OSError as exc:
        _write_boot_status(f"连接主机桥接失败: {type(exc).__name__}: {exc}")
        return
    try:
        ctx.finish_setup()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        ctx.report_error("activate", exc)
        _send_failure(client, error)
        return
    for scope in scopes:
        if scope.failed and first_error is None and scope.error is not None:
            first_error = f"{type(scope.error).__name__}: {scope.error}"
    attempted = len(load_errors) + len(scopes)
    succeeded = sum(1 for scope in scopes if not scope.failed)
    if attempted and succeeded == 0:
        _send_failure(client, first_error or "所有功能初始化失败")
        return
    try:
        client.send_result(True, "")
        client.start()
    except (OSError, EOFError, ValueError) as exc:
        try:
            client.close()
        except OSError:
            pass
        _write_boot_status(f"发送初始化结果失败: {type(exc).__name__}: {exc}")


run()