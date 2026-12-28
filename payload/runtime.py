"""目标进程内通用运行时：引导导入路径、加载功能模块、同步状态并上报结果。

线程契约：Hook 回调运行在游戏线程；状态接收线程执行 on_state 并同步启停 Hook；
ctx.state 只整体替换不原地修改，功能模块的内部状态只在游戏线程读写。
"""
import asyncio
import concurrent.futures
import os
import queue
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
from payload import main_thread, scheduler
from win.winffi import ffi

_KEEPALIVE = []
_setup_queue = queue.Queue()
_setup_thread = None
_setup_thread_lock = threading.Lock()


class _FeatureScope:
    """单功能初始化作用域：记录该功能创建的资源、监听器与动作，失败时回滚。"""

    def __init__(self, name):
        self.name = name
        self.resources = []
        self.kept = []
        self.listeners = []
        self.actions = []
        self.failed = False
        self.error = None
        self.setup_done = False
        self.activated = False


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
        self._state_listeners = []
        self._actions = {}
        self._resolved = {}
        self._setup_finished = False
        self._pending_enable = []
        self._pending_ids = set()
        self._switch_lock = threading.RLock()
        self._scope = None
        self._scopes = []

    def keep(self, *hooks):
        for hook in hooks:
            if not any(item is hook for item in self.hooks):
                self.hooks.append(hook)
        return hooks[0] if len(hooks) == 1 else hooks

    def _own(self, handle, *, closable=True):
        if not any(item is handle for item in self.hooks):
            self.hooks.append(handle)
            scope = self._scope
            if scope is not None:
                (scope.resources if closable else scope.kept).append(handle)

    def _new_scope(self, name):
        scope = _FeatureScope(name)
        self._scopes.append(scope)
        return scope

    def _rollback_scope(self, scope):
        scope.failed = True
        with self._switch_lock:
            kept = [item for item in self._pending_enable if item[4] is not scope]
            if len(kept) != len(self._pending_enable):
                self._pending_enable = kept
                self._pending_ids = {item[0] for item in kept}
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
        owned.update(id(handle) for handle in scope.kept)
        self.hooks[:] = [item for item in self.hooks if id(item) not in owned]

    def _defer_enable(self, handle, enable, disable, scope):
        key = id(handle)
        if key in self._pending_ids:
            return
        self._pending_ids.add(key)
        self._pending_enable.append((key, handle, enable, disable, scope))

    def _cancel_deferred(self, handle):
        key = id(handle)
        if key in self._pending_ids:
            self._pending_ids.discard(key)
            self._pending_enable = [item for item in self._pending_enable if item[0] != key]

    def _bind_deferred_switches(self, handle):
        raw_enable = handle.enable
        raw_disable = handle.disable
        scope = self._scope

        def pending():
            if scope is not None:
                return not scope.activated
            return not self._setup_finished

        def enable():
            with self._switch_lock:
                if pending():
                    self._defer_enable(handle, raw_enable, raw_disable, scope)
                    return handle
                return raw_enable()

        def disable():
            with self._switch_lock:
                if pending():
                    self._cancel_deferred(handle)
                    return handle
                return raw_disable()

        handle.enable = enable
        handle.disable = disable
        raw_remove = getattr(handle, "remove", None)
        if raw_remove is not None:
            def remove():
                with self._switch_lock:
                    if pending():
                        self._cancel_deferred(handle)
                    return raw_remove()

            handle.remove = remove
        return handle

    def _activate_scope(self, scope):
        if scope.failed or scope.activated:
            return not scope.failed
        with self._switch_lock:
            if scope.failed or scope.activated:
                return not scope.failed
            entries = [item for item in self._pending_enable if item[4] is scope]
            if entries:
                self._pending_enable = [
                    item for item in self._pending_enable if item[4] is not scope]
                for item in entries:
                    self._pending_ids.discard(item[0])
            scope.activated = True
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
                return False
            return True

    def finish_setup(self):
        """按功能作用域启用延迟的 Hook 与订阅，单个功能失败时回滚该功能。"""
        if self._setup_finished:
            return
        self._setup_finished = True
        for scope in list(self._scopes):
            if scope.setup_done and not scope.failed and not scope.activated:
                self._activate_scope(scope)
        with self._switch_lock:
            leftover = [item for item in self._pending_enable if item[4] is None]
            if leftover:
                self._pending_enable = [
                    item for item in self._pending_enable if item[4] is not None]
                for item in leftover:
                    self._pending_ids.discard(item[0])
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
            self._own(hook)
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
            self._own(hook)
            self._bind_deferred_switches(hook)
            if not start_disabled:
                hook.enable()
            return hook

        return decorator

    def shared_inline(self, name, target, signature):
        """创建并保活共享 inline Hook Hub。"""
        import safetyhook_c as sh
        hub = sh.SharedInlineHook(name, target, signature)
        self._own(hub, closable=False)
        return hub

    def shared_mid(self, name, target):
        """创建并保活共享 Mid Hook Hub。"""
        import safetyhook_c as sh
        hub = sh.SharedMidHook(name, target)
        self._own(hub, closable=False)
        return hub

    def subscribe(self, hub, name, handler, *, enabled=False):
        """订阅共享 Hook：自动保活，异常按 shared:<name> 上报；启用动作延迟到 setup 结束后。"""
        def on_error(sub_name, exc):
            self.report_error(f"shared:{sub_name}", exc)

        sub = hub.subscribe(name, handler, on_error=on_error)
        self._own(sub)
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
        sync()

    def resolve(self, sig, module=None):
        """在目标模块或指定模块中定位并缓存特征码地址。"""
        from win import winmem
        target_module = self.module if module is None else module
        base = winmem._normalize_module(target_module)
        if not base:
            raise ValueError(f"模块未加载: {target_module!r}")
        key = (sig, base)
        cached = self._resolved.get(key)
        if cached:
            return cached
        addr = winmem.find(sig, module=base, executable_only=True)
        if addr:
            self._resolved[key] = addr
            return addr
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
        self._own(loop)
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


def _format_traceback(where, exc):
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if not exc.__traceback__:
        text = f"[{where}]\n{text}"
    return text


def _send_failure(client, error):
    try:
        client.send_result(False, error)
    except (OSError, EOFError, ValueError):
        pass
    finally:
        client.close()
    error_log.append_boot_error(error)


def _fail_before_client(traceback_text, error):
    try:
        client = StateClient(lambda state: None, lambda action_id: None)
    except OSError:
        error_log.append_boot_error(error)
        return
    client.send_error(traceback_text)
    _send_failure(client, error)


def _setup_ready(ctx, name, module):
    predicate = getattr(module, "setup_ready", None)
    if predicate is None:
        predicate = getattr(ctx.target, "setup_ready", None)
    if predicate is None:
        return True
    if not callable(predicate):
        raise TypeError(f"{name}: setup_ready 必须可调用")
    return bool(predicate(ctx))


def _run_setup(ctx, scope, name, module, activate):
    ctx._scope = scope
    setup = getattr(module, "setup", None)
    try:
        if callable(setup):
            setup(ctx)
    except Exception as exc:
        ctx._scope = None
        scope.error = exc
        ctx.report_error(f"setup:{name}", exc)
        ctx._rollback_scope(scope)
        return exc
    ctx._scope = None
    scope.setup_done = True
    if activate and not ctx._activate_scope(scope):
        return scope.error
    return None


def _setup_worker():
    while True:
        future, args = _setup_queue.get()
        try:
            result = _run_setup(*args)
        except BaseException as exc:
            future.set_exception(exc)
        else:
            future.set_result(result)


def _ensure_setup_thread():
    global _setup_thread
    with _setup_thread_lock:
        if _setup_thread is not None and _setup_thread.is_alive():
            return
        _setup_thread = threading.Thread(
            target=_setup_worker, name="ToyLauncherSetup", daemon=True)
        _setup_thread.start()


async def _run_pending_setups(ctx, pending):
    try:
        loop = asyncio.get_running_loop()
        remaining = list(pending)
        while remaining:
            next_remaining = []
            for name, module, scope in remaining:
                try:
                    ready = _setup_ready(ctx, name, module)
                except Exception as exc:
                    scope.error = exc
                    ctx.report_error(f"setup_ready:{name}", exc)
                    ctx._rollback_scope(scope)
                    continue
                if not ready:
                    next_remaining.append((name, module, scope))
                    continue
                future = concurrent.futures.Future()
                _setup_queue.put(
                    (future, (ctx, scope, name, module, True)))
                await asyncio.wrap_future(future, loop=loop)
            if len(next_remaining) == len(remaining):
                await asyncio.sleep(0.05)
            remaining = next_remaining
    except Exception as exc:
        ctx.report_error("setup_scheduler", exc)


def run():
    try:
        main_thread.start()
        registry = capability.load_features(config.FEATURES_DIR)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        _fail_before_client(_format_traceback("setup", exc), error)
        return
    ctx = RuntimeContext(registry.target)
    _KEEPALIVE.append(ctx)
    try:
        client = StateClient(ctx.on_state, ctx.on_action)
    except OSError as exc:
        error_log.append_boot_error(f"连接主机桥接失败: {type(exc).__name__}: {exc}")
        return
    ctx.attach_client(client)
    client.start()
    load_errors = registry.load_errors
    for name, exc in load_errors:
        ctx.report_error(f"load:{name}", exc)
    scopes = []
    pending = []
    first_error = None
    for name, module in registry.modules:
        scope = ctx._new_scope(name)
        scopes.append(scope)
        setup = getattr(module, "setup", None)
        if not callable(setup):
            scope.setup_done = True
            continue
        try:
            ready = _setup_ready(ctx, name, module)
        except Exception as exc:
            if first_error is None:
                first_error = f"{type(exc).__name__}: {exc}"
            scope.error = exc
            ctx.report_error(f"setup_ready:{name}", exc)
            ctx._rollback_scope(scope)
            continue
        if not ready:
            pending.append((name, module, scope))
            continue
        error = _run_setup(ctx, scope, name, module, False)
        if error is not None and first_error is None:
            first_error = f"{type(error).__name__}: {error}"
    if first_error is None and load_errors:
        _name, exc = load_errors[0]
        first_error = f"{type(exc).__name__}: {exc}"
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
    succeeded = sum(1 for scope in scopes if not scope.failed and scope.setup_done)
    if attempted and succeeded == 0 and not pending:
        _send_failure(client, first_error or "所有功能初始化失败")
        return
    try:
        client.send_result(True, "")
    except (OSError, EOFError, ValueError) as exc:
        client.close()
        error_log.append_boot_error(f"发送初始化结果失败: {type(exc).__name__}: {exc}")
        return
    if pending:
        _ensure_setup_thread()
        scheduler.submit(_run_pending_setups(ctx, pending))


run()