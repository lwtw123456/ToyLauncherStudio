"""统一错误日志：宿主、Python 载荷、启动失败与 native AV 现场统一追加写入日志文件。"""
import os
import time

from . import config

BOOT_ERROR_MARKER = "[ToyLauncher boot error]"
NATIVE_AV_MARKER = "ToyLauncher native AV"


def _append(text):
    try:
        os.makedirs(config.LOG_DIR, exist_ok=True)
        data = text.encode("utf-8", errors="replace")
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
        fd = os.open(config.ERROR_LOG_FILE, flags, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except OSError:
        pass


def append_error(source, text):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    _append(f"\n[{stamp}] [{source}] pid={os.getpid()}\n{str(text).rstrip()}\n")


def append_boot_error(message):
    text = " ".join(str(message).splitlines()).strip()
    _append(f"\n{BOOT_ERROR_MARKER} pid={os.getpid()} {text}\n")


def log_size():
    try:
        return os.path.getsize(config.ERROR_LOG_FILE)
    except OSError:
        return 0


def read_since(offset):
    try:
        with open(config.ERROR_LOG_FILE, "rb") as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            if offset < 0 or offset > end:
                offset = 0
            f.seek(offset)
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def find_boot_error(text, pid):
    prefix = f"{BOOT_ERROR_MARKER} pid={pid} "
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            return stripped[len(prefix):].strip() or "未知 boot 初始化错误"
    return ""


def native_av_since(offset):
    return NATIVE_AV_MARKER in read_since(offset)