"""目标进程内通用运行时：引导导入路径、加载功能模块、同步状态并上报结果。

线程契约：Hook 回调运行在游戏线程；状态接收线程执行 on_state 并同步启停 Hook；
ctx.state 只整体替换不原地修改，功能模块的内部状态只在游戏线程读写。
"""
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.dirname(HERE)
for _p in (HERE, CORE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from host import capability, config
from host.bridge import StateClient
from payload import main_thread
from win.winffi import ffi

_KEEPALIVE = []


def _default_return(cdecl):
    """按函数指针声明返回安全的零值，用于 Hook 异常兜底。"""
    try:
        result = ffi.typeof(cdecl).result
    except Exception:
        return None
    kind = getattr(result, "kind", None)
    if kind == "void":
        return None
    if kind == "pointer":
        return ffi.NULL
    if kind == "primitive":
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

    def keep(self, *hooks):
        for hook in hooks:
            if not any(item is hook for item in self.hooks):
                self.hooks.append(hook)
        return hooks[0] if len(hooks) == 1 else hooks

    def _defer_enable(self, handle, enable, disable):
        key = id(handle)
        if key in self._pending_ids:
            return
        self._pending_ids.add(key)
        self._pending_enable.append((key, handle, enable, disable))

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
        """在全部功能 setup 完成后统一启用延迟的 Hook 与订阅。"""
        if self._setup_finished:
            return
        self._setup_finished = True
        pending, self._pending_enable = self._pending_enable, []
        self._pending_ids.clear()
        activated = []
        try:
            for _key, _handle, enable, disable in pending:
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
            name = getattr(fn, "__name__", "hook")

            def guarded(*args):
                try:
                    return fn(*args)
                except Exception as exc:
                    self.report_error(f"inline:{name}", exc)
                    hook = hook_box[0]
                    original = getattr(hook, "original", None) if hook is not None else None
                    if original is not None:
                        try:
                            return original(*args)
                        except Exception as inner:
                            self.report_error(f"inline_fallback:{name}", inner)
                    return _default_return(signature)

            guarded.__name__ = name
            hook = sh.inline_hook(
                target_addr, signature, flags=sh.SH_INLINE_START_DISABLED)(guarded)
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
        """把状态键绑定到一组 Hook/订阅的启停，随状态变化同步并隔离上报异常。"""
        desired = [False]

        def sync():
            active = bool(self.state.get(key))
            if desired[0] == active:
                return
            desired[0] = active
            for handle in handles:
                try:
                    handle.enable() if active else handle.disable()
                except Exception as exc:
                    name = getattr(handle, "name", None) or getattr(handle, "__name__", key)
                    self.report_error(f"hook:{name}", exc)

        self.keep(*handles)
        self.add_state_listener(sync)

    def resolve(self, sig):
        """在当前目标模块中定位并缓存特征码地址。"""
        cached = self._resolved.get(sig)
        if cached:
            return cached
        from win import winmem
        addr = winmem.find(sig, module=self.module, executable_only=True)
        if not addr:
            base = winmem.module_base(self.module)
            try:
                global_hit = winmem.find(sig, executable_only=True) or 0
            except Exception:
                global_hit = 0
            raise RuntimeError(
                f"特征码未命中: {sig[:36]}... "
                f"(module={self.module!r}, base={base:#x}, global_hit={global_hit:#x})")
        self._resolved[sig] = addr
        return addr

    def run_on_main_thread(self, task, timeout_ms=2000):
        """把任务投递到目标窗口线程同步执行并返回结果。"""
        main_thread.start()
        return main_thread.run(task, timeout_ms)

    def add_state_listener(self, listener):
        self._state_listeners.append(listener)

    def register_action(self, action_id, handler):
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
        self.state = dict(state or {})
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
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        if not exc.__traceback__:
            text = f"[{where}]\n{text}"
        now = time.monotonic()
        if text == self._last_error and now - self._last_error_time < 5.0:
            return
        self._last_error, self._last_error_time = text, now
        if self._client is not None:
            self._client.send_error(text)
        elif len(self._pending_errors) < 5:
            self._pending_errors.append(text)


def run():
    ctx = RuntimeContext(config.TARGET)
    _KEEPALIVE.append(ctx)
    error = ""
    try:
        main_thread.start()
        registry = capability.load_features(config.FEATURES_DIR)
        for _name, module in registry.modules:
            setup = getattr(module, "setup", None)
            if callable(setup):
                setup(ctx)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        ctx.report_error("setup", exc)
    if error:
        try:
            client = StateClient(ctx.on_state, ctx.on_action)
            ctx.attach_client(client)
            try:
                client.send_result(False, error)
            finally:
                client.close()
        except OSError:
            pass
        return
    try:
        client = StateClient(ctx.on_state, ctx.on_action)
        ctx.attach_client(client)
    except OSError:
        return
    try:
        ctx.finish_setup()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        ctx.report_error("activate", exc)
        try:
            client.send_result(False, error)
        except (OSError, EOFError, ValueError):
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass
        return
    try:
        client.send_result(True, "")
        client.start()
    except (OSError, EOFError, ValueError):
        try:
            client.close()
        except OSError:
            pass


run()