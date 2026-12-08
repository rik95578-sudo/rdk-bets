"""Give freed memory back to the OS (the free plan has 512 MB)."""

from __future__ import annotations

import ctypes
import gc


def trim() -> None:
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:  # noqa: BLE001  (not glibc, e.g. macOS)
        pass
