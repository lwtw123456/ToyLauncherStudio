"""目标进程循环任务：基于单 asyncio 调度线程按固定间隔执行无参回调，可选投递到目标窗口主线程。

支持后台调度与主线程两种执行方式，提供启停与关闭接口，异常通过回调上报。
"""
from __future__ import annotations

import asyncio
import math
import threading

from payload import main_thread as main_thread_scheduler

__all__ = ["LoopTask", "DEFAULT_INTERVAL_MS"]

DEFAULT_INTERVAL_MS = 50
_main_thread_lock = threading.Lock()


class _Scheduler:
    def __init__(self):
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._loop = None
        self._thread = None
        self._error = None
        self.main_thread_async_lock = None

    def _run(self):
        loop = None
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
        except BaseException as exc:
            self._error = exc
            self._ready.set()
            if loop is not None:
                loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            loop.close()

    def _ensure_loop(self):
        with self._lock:
            thread = self._thread
            if thread is None:
                self._ready.clear()
                self._error = None
                thread = threading.Thread(
                    target=self._run, name="ToyLauncherLoopScheduler", daemon=True)
                self._thread = thread
                try:
                    thread.start()
                except Exception:
                    self._thread = None
                    self._ready.clear()
                    raise
        self._ready.wait()
        if self._loop is None:
            with self._lock:
                self._thread = None
                self._ready.clear()
            raise RuntimeError("循环任务调度器启动失败") from self._error
        return self._loop

    def call_soon(self, callback, *args):
        self._ensure_loop().call_soon_threadsafe(callback, *args)


_scheduler = _Scheduler()


class LoopTask:
    """可启停的循环任务句柄。"""

    def __init__(self, task, interval_ms=DEFAULT_INTERVAL_MS, *, main_thread=False, on_error=None):
        if not callable(task):
            raise TypeError("task 必须可调用")
        try:
            interval = float(interval_ms)
        except (TypeError, ValueError):
            raise TypeError("interval_ms 必须为数字") from None
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("interval_ms 必须为大于 0 的有限数值")
        self.name = getattr(task, "__name__", "loop")
        self.interval_ms = interval
        self._interval = interval / 1000.0
        self._task = task
        self._main_thread = bool(main_thread)
        self._on_error = on_error
        self._lock = threading.Lock()
        self._enabled = False
        self._closed = False
        self._generation = 0
        self._loop_token = 0
        self._async_task = None

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    def enable(self):
        with self._lock:
            if self._closed:
                raise RuntimeError("循环任务已关闭")
            if self._enabled:
                return self
            self._enabled = True
            self._generation += 1
            token = self._generation
        try:
            _scheduler.call_soon(self._start_on_loop, token)
        except Exception:
            with self._lock:
                if self._generation == token:
                    self._enabled = False
            raise
        return self

    def disable(self):
        with self._lock:
            if not self._enabled:
                return self
            self._enabled = False
            token = self._generation
            self._generation += 1
        _scheduler.call_soon(self._stop_on_loop, token)
        return self

    def close(self):
        self.disable()
        with self._lock:
            if self._closed:
                return self
            self._closed = True
            self._enabled = False
            self._generation += 1
        return self

    def _is_active(self, token):
        with self._lock:
            return self._enabled and not self._closed and self._generation == token

    def _report_error(self, exc):
        on_error = self._on_error
        if on_error is None:
            return
        try:
            on_error(self.name, exc)
        except Exception:
            pass

    def _start_on_loop(self, token):
        if not self._is_active(token):
            return
        previous = self._async_task
        if previous is not None and not previous.done():
            previous.cancel()
        self._loop_token = token
        self._async_task = asyncio.create_task(
            self._run(token), name=f"ToyLauncherLoop-{self.name}")

    def _stop_on_loop(self, token):
        if self._loop_token != token:
            return
        task = self._async_task
        self._loop_token = 0
        self._async_task = None
        if task is not None and not task.done():
            task.cancel()

    def _dispatch_main_thread(self, token):
        if not self._is_active(token):
            return
        with _main_thread_lock:
            if not self._is_active(token):
                return
            main_thread_scheduler.run(self._task)

    async def _invoke(self, token):
        try:
            if self._main_thread:
                if not self._is_active(token):
                    return
                lock = _scheduler.main_thread_async_lock
                if lock is None:
                    lock = asyncio.Lock()
                    _scheduler.main_thread_async_lock = lock
                async with lock:
                    if not self._is_active(token):
                        return
                    await asyncio.to_thread(self._dispatch_main_thread, token)
            else:
                if not self._is_active(token):
                    return
                self._task()
        except main_thread_scheduler.MainThreadError as exc:
            if exc.code != "unavailable":
                self._report_error(exc)
        except Exception as exc:
            self._report_error(exc)

    async def _run(self, token):
        try:
            while self._is_active(token):
                await self._invoke(token)
                if not self._is_active(token):
                    return
                await asyncio.sleep(self._interval)
        finally:
            if self._loop_token == token:
                self._loop_token = 0
                self._async_task = None