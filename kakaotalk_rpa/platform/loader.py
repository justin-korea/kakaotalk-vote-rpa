"""실행 OS에 맞는 접근성·입력 백엔드 로드."""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from types import ModuleType
from typing import Literal

PlatformName = Literal["mac", "win"]


def detect_platform() -> PlatformName:
    """KAKAOTALK_PLATFORM 환경변수 우선, 없으면 sys.platform."""
    forced = (os.environ.get("KAKAOTALK_PLATFORM") or "").strip().lower()
    if forced in ("mac", "darwin", "macos"):
        return "mac"
    if forced in ("win", "windows"):
        return "win"
    if sys.platform == "darwin":
        return "mac"
    if sys.platform == "win32":
        return "win"
    raise RuntimeError(
        f"지원하지 않는 OS: {sys.platform!r}. "
        "macOS 또는 Windows에서 실행하거나 KAKAOTALK_PLATFORM=mac|win 을 설정하세요."
    )


@lru_cache(maxsize=1)
def get_ax_module() -> ModuleType:
    """플랫폼별 ax 모듈 (mac: ApplicationServices, win: UIA/Win32)."""
    platform = detect_platform()
    if platform == "mac":
        from kakaotalk_rpa.platform.mac import ax as mod

        return mod
    from kakaotalk_rpa.platform.win import ax as mod

    return mod


def current_platform() -> PlatformName:
    return detect_platform()
