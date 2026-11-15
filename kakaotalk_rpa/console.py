from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

_T0 = time.monotonic()


def elapsed_sec() -> float:
    return time.monotonic() - _T0


def trace(msg: str) -> None:
    now = datetime.now().strftime("%H:%M:%S.%f")[:-3]
    print(f"[\uCD94\uC801 {now} +{elapsed_sec():7.3f}s] {msg}", flush=True)


def ensure_utf8_stdout() -> None:
    import io

    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name)
        encoding = getattr(stream, "encoding", None)
        if encoding and encoding.lower() == "utf-8":
            continue
        buffer = getattr(stream, "buffer", None)
        if buffer is None:
            continue
        setattr(sys, stream_name, io.TextIOWrapper(buffer, encoding="utf-8", errors="replace"))


class _Tee:
    def __init__(self, *streams) -> None:
        self._streams = streams

    def write(self, data: str) -> int:
        for s in self._streams:
            try:
                s.write(data)
            except Exception:
                pass
        return len(data)

    def flush(self) -> None:
        for s in self._streams:
            try:
                s.flush()
            except Exception:
                pass

    def __getattr__(self, name):
        return getattr(self._streams[0], name)


def enable_file_logging(path: Optional[Path] = None, *, log_dir: Path = Path("logs")) -> Path:
    if path is None:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    f = open(path, "w", encoding="utf-8")
    sys.stdout = _Tee(sys.stdout, f)
    sys.stderr = _Tee(sys.stderr, f)
    return path
