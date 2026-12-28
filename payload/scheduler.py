"""目标进程共享 asyncio 调度器：独立事件循环线程，线程安全地投递回调与协程。"""
from __future__ import annotations

import asyncio
import threading

__all__ = ["call_soon", "submit"]


class _Scheduler:
    def __init__(self):
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._loop = None
        self._thread = None
        self._error = None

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

    def submit(self, coro):
        loop = self._ensure_loop()
        return asyncio.run_coroutine_threadsafe(coro, loop)


_scheduler = _Scheduler()


def call_soon(callback, *args):
    _scheduler.call_soon(callback, *args)


def submit(coro):
    return _scheduler.submit(coro)