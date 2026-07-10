"""플랫폼별 가상 키 코드 (press_shortcut 인자)."""

from __future__ import annotations

import sys

if sys.platform == "win32":
    ESCAPE_KEY = 0x1B
    KEY_HOME = 0x24
    KEY_LEFT = 0x25
    KEY_UP = 0x26
    KEY_RIGHT = 0x27
    KEY_DOWN = 0x28
    KEY_RETURN = 0x0D
    KEY_H = 0x48
    MOD_CTRL = 0x0002
else:
    ESCAPE_KEY = 53
    KEY_HOME = 115
    KEY_LEFT = 123
    KEY_RIGHT = 124
    KEY_DOWN = 125
    KEY_UP = 126
    KEY_RETURN = 36
    KEY_H = 4  # kVK_ANSI_H
    MOD_CTRL = 0x1000  # kCGEventFlagMaskCommand on macOS
