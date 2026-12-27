"""框架配置：载荷入口、注入参数与桥接地址的单一来源。"""
import os

CORE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAYLOAD_DIR = os.path.join(CORE_DIR, "payload")
FEATURES_DIR = os.path.join(PAYLOAD_DIR, "features")
BIN_DIR = os.path.join(CORE_DIR, "bin")
BOOT_DLL = os.path.join(BIN_DIR, "python_bootstrap.dll")

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 0
BRIDGE_FILE = os.path.join(CORE_DIR, ".bridge.json")
LOG_DIR = os.path.join(CORE_DIR, "logs")
ERROR_LOG_FILE = os.path.join(LOG_DIR, "error.log")

READY_EVENT_FMT = "Local\\PythonBootstrap.Ready.{pid}"
LOADED_EVENT_FMT = "Local\\PythonBootstrap.Loaded.{pid}"

__all__ = [
    "CORE_DIR", "PAYLOAD_DIR", "FEATURES_DIR", "BIN_DIR", "BOOT_DLL",
    "BRIDGE_HOST", "BRIDGE_PORT", "BRIDGE_FILE", "LOG_DIR", "ERROR_LOG_FILE",
    "READY_EVENT_FMT", "LOADED_EVENT_FMT",
]