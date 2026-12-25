"""Isolated entry point. The parent owns ChatGPT credentials, never this process."""
import ctypes
import os
import re
import sys
from pathlib import Path


def start():
    if os.environ.get("HALLFLAME_CHATGPT_BETA") != "1" or not sys.stdin:
        return 2
    mutex = ctypes.WinDLL("kernel32", use_last_error=True).CreateMutexW
    mutex.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    mutex.restype = ctypes.c_void_p
    handle = mutex(None, False, r"Local\HallflameChatGPT.Beta")
    if not handle or ctypes.get_last_error() == 183:
        return 73
    secret = sys.stdin.readline(68).strip()
    if not re.fullmatch("[a-f0-9]{64}", secret):
        return 2
    os.environ["HALLFLAME_BRIDGE_SECRET"] = secret
    source = Path(__file__).resolve().parents[1] / "hallflame-src" / "src"
    sys.path.insert(0, str(source))
    sys.path.append(str(Path(__file__).resolve().parents[1] / ".beta" / "island-libs"))
    from hallflame.__main__ import main

    main()


if __name__ == "__main__":
    sys.exit(start())
