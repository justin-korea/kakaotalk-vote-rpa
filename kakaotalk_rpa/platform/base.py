"""플랫폼 공통 타입·예외 (macOS AX / Windows UIA 공유)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


class AccessibilityError(RuntimeError):
    """접근성·UI 자동화 실패."""


@dataclass(frozen=True)
class AXNode:
    """접근성/UI 요소 스냅샷 (플랫폼 무관)."""

    element: Any
    role: str
    title: str
    value: str
    description: str
    identifier: str
    depth: int

    def summary(self) -> str:
        parts = [f"[{self.role}]"]
        if self.title:
            parts.append(f"title={self.title!r}")
        if self.value:
            preview = self.value if len(self.value) <= 120 else self.value[:117] + "..."
            parts.append(f"value={preview!r}")
        if self.description:
            parts.append(f"desc={self.description!r}")
        if self.identifier:
            parts.append(f"id={self.identifier!r}")
        return " ".join(parts)


@dataclass
class SearchUIElements:
    search_field: Optional[Any] = None
    search_button: Optional[Any] = None
    results_table: Optional[Any] = None


# macOS AX 역할명 (Windows UIA 구현 시 ControlType 매핑 참고)
TEXT_ROLES = frozenset(
    {
        "AXStaticText",
        "AXTextField",
        "AXTextArea",
        "AXComboBox",
    }
)

CLICKABLE_ROLES = frozenset(
    {
        "AXButton",
        "AXMenuItem",
        "AXLink",
        "AXCell",
        "AXRow",
        "AXList",
        "AXTab",
        "AXRadioButton",
        "AXCheckBox",
        "AXPopUpButton",
    }
)

SCROLL_ROLES = frozenset(
    {
        "AXScrollArea",
        "AXScrollBar",
        "AXTable",
        "AXOutline",
        "AXList",
    }
)
