"""本机进程间传输：StateServer（主机侧）与 StateClient（载荷侧）。
只负责监听、认证、心跳、重连与消息投递；消息结构与语义由 protocol 定义。"""
import json
import os
import queue
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener

from . import config, protocol

HOST = config.BRIDGE_HOST
PORT = config.BRIDGE_PORT
BRIDGE_FILE = config.BRIDGE_FILE

_POLL_INTERVAL = 0.25
_HEARTBEAT_INTERVAL = 1.0
_HEARTBEAT_TIMEOUT = 3.5
_RECONNECT_INTERVAL = 0.5


def _read_endpoint():
    with open(BRIDGE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["host"], int(data["port"]), bytes.fromhex(data["authkey"])


class StateServer:
    """主机侧：监听本机端口，将 ready / attached / error 消息分发给回调。"""

    def __init__(self, on_ready=None, on_message=None, on_disconnect=None,
                 host=HOST, port=PORT, bridge_file=BRIDGE_FILE):
        self.on_ready = on_ready
        self.on_message = on_message
        self.on_disconnect = on_disconnect
        self._bridge_file = os.fspath(bridge_file)
        self._conn = None
        self._conn_lock = threading.Lock()
        self._conn_epoch = 0
        self._send_lock = threading.Lock()
        self._closed = False
        self._authkey = os.urandom(32)
        self._listener = Listener((host, port), family="AF_INET", authkey=self._authkey)
        bound_host, bound_port = self._listener.address
        tmp = self._bridge_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(
                {"host": bound_host, "port": bound_port, "authkey": self._authkey.hex()}, f)
        os.replace(tmp, self._bridge_file)
        threading.Thread(target=self._accept, daemon=True).start()

    def _send(self, conn, msg) -> bool:
        try:
            with self._send_lock:
                conn.send(msg)
            return True
        except (OSError, EOFError, ValueError):
            return False

    def _dispatch(self, conn, msg) -> bool:
        event = msg.get("event")
        if event in (protocol.EVENT_READY, protocol.EVENT_ATTACHED) and not protocol.version_ok(msg):
            if self.on_message:
                self.on_message(protocol.error_message(
                    f"协议版本不匹配：需要 {protocol.PROTOCOL_VERSION}，收到 {msg.get('protocol')!r}"))
            return False
        if event == protocol.EVENT_READY:
            pid = msg.get("pid")
            if not protocol.pid_ok(pid):
                if self.on_ready:
                    self.on_ready({"ok": False, "error": "协议错误：ready 缺少有效 PID", "pid": None})
                return False
            if self.on_ready:
                self.on_ready({
                    "ok": bool(msg.get("ok")),
                    "error": str(msg.get("error") or ""),
                    "pid": pid,
                })
        elif self.on_message:
            if self.on_message(msg) is False:
                return False
        return True

    def _accept(self):
        while not self._closed:
            try:
                conn = self._listener.accept()
            except AuthenticationError:
                continue
            except (OSError, EOFError):
                return
            with self._conn_lock:
                self._conn = conn
                self._conn_epoch += 1
            last_rx = last_tx = time.monotonic()
            try:
                while not self._closed:
                    if conn.poll(_POLL_INTERVAL):
                        msg = conn.recv()
                        last_rx = time.monotonic()
                        if not isinstance(msg, dict) or msg.get("event") == protocol.EVENT_PING:
                            continue
                        if not self._dispatch(conn, msg):
                            break
                    else:
                        now = time.monotonic()
                        if now - last_rx > _HEARTBEAT_TIMEOUT:
                            break
                        if now - last_tx >= _HEARTBEAT_INTERVAL:
                            if not self._send(conn, protocol.ping_message()):
                                break
                            last_tx = now
            except (EOFError, OSError, ValueError):
                pass
            finally:
                with self._conn_lock:
                    if self._conn is conn:
                        self._conn = None
                        self._conn_epoch += 1
                try:
                    conn.close()
                except OSError:
                    pass
                if not self._closed and self.on_disconnect:
                    self.on_disconnect()

    def _drop_connection(self, conn):
        with self._conn_lock:
            if self._conn is conn:
                self._conn = None
                self._conn_epoch += 1
        try:
            conn.close()
        except OSError:
            pass

    def connection_state(self):
        with self._conn_lock:
            return self._conn is not None, self._conn_epoch

    def _send_message(self, msg) -> bool:
        with self._conn_lock:
            conn = self._conn
        if conn is None:
            return False
        if not self._send(conn, msg):
            self._drop_connection(conn)
            return False
        return True

    def send_state(self, state: dict) -> bool:
        return self._send_message(protocol.state_message(state))

    def send_action(self, action_id: str) -> bool:
        return self._send_message(protocol.action_message(action_id))

    def close(self):
        self._closed = True
        try:
            self._listener.close()
        except OSError:
            pass
        with self._conn_lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                self._conn_epoch += 1
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
        try:
            os.remove(self._bridge_file)
        except OSError:
            pass


class StateClient:
    """载荷侧：上报 ready / error / attached，接收主机推送的 state；断线后自动重连。"""

    def __init__(self, on_state, on_action=None):
        self.on_state = on_state
        self.on_action = on_action
        self._pid = os.getpid()
        self._send_lock = threading.Lock()
        self._closed = False
        self._stop = threading.Event()
        self._tasks = queue.Queue()
        self._worker = None
        self._ready_sent = False
        self._last_state = {}
        host, port, authkey = _read_endpoint()
        try:
            self._conn = Client((host, port), family="AF_INET", authkey=authkey)
        except AuthenticationError as exc:
            raise OSError(f"bridge auth failed: {exc}") from exc

    def _send_locked(self, msg):
        if self._closed or self._conn is None:
            raise OSError("bridge closed")
        self._conn.send(msg)

    def _send(self, msg):
        with self._send_lock:
            self._send_locked(msg)

    def close(self):
        with self._send_lock:
            self._closed = True
            conn, self._conn = self._conn, None
        self._stop.set()
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def send_result(self, ok: bool, error: str = ""):
        with self._send_lock:
            self._send_locked(protocol.ready_message(ok, error, self._pid))
            if ok:
                self._ready_sent = True

    def send_error(self, text: str):
        try:
            self._send(protocol.error_message(text))
        except (OSError, EOFError, ValueError):
            pass

    def start(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, daemon=True)
            self._worker.start()
        threading.Thread(target=self._recv, daemon=True).start()

    def _work(self):
        while not self._stop.is_set():
            try:
                task = self._tasks.get(timeout=0.2)
            except queue.Empty:
                continue
            kind, payload = task
            try:
                if kind == "state":
                    self.on_state(payload)
                elif kind == "action":
                    self.on_action(payload)
            except Exception:
                pass

    def _reconnect(self):
        while True:
            time.sleep(_RECONNECT_INTERVAL)
            with self._send_lock:
                if self._closed:
                    return False
            try:
                host, port, authkey = _read_endpoint()
                conn = Client((host, port), family="AF_INET", authkey=authkey)
            except (OSError, AuthenticationError):
                continue
            with self._send_lock:
                if self._closed:
                    try:
                        conn.close()
                    except OSError:
                        pass
                    return False
                if self._ready_sent:
                    try:
                        conn.send(protocol.attached_message(self._last_state, self._pid))
                    except (OSError, EOFError, ValueError):
                        try:
                            conn.close()
                        except OSError:
                            pass
                        continue
                self._conn = conn
                return True

    def _recv(self):
        while True:
            with self._send_lock:
                if self._closed:
                    return
                conn = self._conn
            last_rx = last_tx = time.monotonic()
            try:
                while True:
                    if conn.poll(_POLL_INTERVAL):
                        msg = conn.recv()
                        last_rx = time.monotonic()
                        if not isinstance(msg, dict) or msg.get("event") == protocol.EVENT_PING:
                            continue
                        if msg.get("event") == protocol.EVENT_STATE:
                            state = msg.get("state")
                            if isinstance(state, dict):
                                self._last_state = state
                                self._tasks.put(("state", state))
                        elif msg.get("event") == protocol.EVENT_ACTION:
                            action_id = msg.get("id")
                            if isinstance(action_id, str) and action_id and self.on_action is not None:
                                self._tasks.put(("action", action_id))
                    else:
                        now = time.monotonic()
                        if now - last_rx > _HEARTBEAT_TIMEOUT:
                            raise EOFError("heartbeat timeout")
                        if now - last_tx >= _HEARTBEAT_INTERVAL:
                            with self._send_lock:
                                conn.send(protocol.ping_message())
                            last_tx = now
            except (EOFError, OSError, ValueError):
                pass
            finally:
                with self._send_lock:
                    if self._conn is conn:
                        self._conn = None
                try:
                    conn.close()
                except OSError:
                    pass
            if not self._reconnect():
                return