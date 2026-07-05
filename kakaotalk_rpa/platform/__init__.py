"""플랫폼 어댑터 — macOS AX / Windows UIA·Win32."""

from kakaotalk_rpa.platform.base import (
    AXNode,
    AccessibilityError,
    CLICKABLE_ROLES,
    SCROLL_ROLES,
    TEXT_ROLES,
    SearchUIElements,
)
from kakaotalk_rpa.platform.loader import current_platform, detect_platform, get_ax_module

__all__ = [
    "AXNode",
    "AccessibilityError",
    "CLICKABLE_ROLES",
    "SCROLL_ROLES",
    "TEXT_ROLES",
    "SearchUIElements",
    "current_platform",
    "detect_platform",
    "get_ax_module",
]
