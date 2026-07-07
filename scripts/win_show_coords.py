#!/usr/bin/env python3
"""저장된 보정 좌표로 마우스 이동."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    script = Path(__file__).resolve().parent / "win_calibrate.py"
    raise SystemExit(subprocess.call([sys.executable, str(script), "--show"]))
