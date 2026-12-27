"""框架配置：载荷入口、注入参数与桥接端口的单一来源。"""
import os

from .profile import TargetSpec, TARGET

CORE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAYLOAD_DIR = os.path.join(CORE_DIR, "payload")
FEATURES_DIR = os.path.join(PAYLOAD_DIR, "features")
BIN_DIR = os.path.join(CORE_DIR, "bin")
BOOT_DLL = os.path.join(BIN_DIR, "python_bootstrap.dll")

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 52123
BRIDGE_KEY_FILE = os.path.join(CORE_DIR, ".bridge_key")

READY_EVENT_FMT = "Local\\PythonBootstrap.Ready.{pid}"
LOADED_EVENT_FMT = "Local\\PythonBootstrap.Loaded.{pid}"

__all__ = [
    "CORE_DIR", "PAYLOAD_DIR", "FEATURES_DIR", "BIN_DIR", "BOOT_DLL",
    "BRIDGE_HOST", "BRIDGE_PORT", "BRIDGE_KEY_FILE",
    "READY_EVENT_FMT", "LOADED_EVENT_FMT", "TargetSpec", "TARGET",
]