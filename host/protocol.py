"""桥接协议：消息信封、事件名与协议版本的唯一定义。"""
PROTOCOL_VERSION = 1

EVENT_READY = "ready"
EVENT_ATTACHED = "attached"
EVENT_ERROR = "error"
EVENT_PING = "ping"
EVENT_STATE = "state"
EVENT_ACTION = "action"


def version_ok(msg):
    return isinstance(msg, dict) and msg.get("protocol") == PROTOCOL_VERSION


def pid_ok(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def ready_message(ok, error="", pid=None):
    msg = {
        "event": EVENT_READY,
        "protocol": PROTOCOL_VERSION,
        "ok": bool(ok),
        "error": str(error or ""),
    }
    if pid is not None:
        msg["pid"] = int(pid)
    return msg


def attached_message(state, pid=None):
    msg = {
        "event": EVENT_ATTACHED,
        "protocol": PROTOCOL_VERSION,
        "state": dict(state or {}),
    }
    if pid is not None:
        msg["pid"] = int(pid)
    return msg


def state_message(state):
    return {"event": EVENT_STATE, "state": dict(state or {})}


def action_message(action_id):
    return {"event": EVENT_ACTION, "id": str(action_id)}


def error_message(text):
    return {"event": EVENT_ERROR, "text": str(text)}


def ping_message():
    return {"event": EVENT_PING}