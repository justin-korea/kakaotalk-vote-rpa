"""Windows RPA — 사용자 보정 좌표 (창 기준 비율)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

DEFAULT_LAYOUT = Path("win_layout.json")

# 1단계 기본 키
POINT_CHAT_TAB = "chat_tab"
POINT_CHAT_FILTER = "chat_filter"
POINT_FIRST_ROOM_ROW = "first_room_row"
POINT_FILTERED_ROOM_ROW = "filtered_room_row"
POINT_CHAT_HEADER_MENU = "chat_header_menu"
POINT_TALKBOARD_PANEL = "talkboard_panel"
POINT_VOTE_TAB = "vote_tab"
POINT_VOTE_FIRST_ROW = "vote_first_row"
POINT_VOTE_SECOND_ROW = "vote_second_row"

STEP1_POINTS = (POINT_CHAT_TAB, POINT_FIRST_ROOM_ROW)
STEP3_POINTS = (POINT_FILTERED_ROOM_ROW,)
STEP4_POINTS = (POINT_CHAT_HEADER_MENU, POINT_TALKBOARD_PANEL)
STEP5_POINTS = (POINT_VOTE_TAB,)
STEP6_POINTS = (POINT_VOTE_FIRST_ROW, POINT_VOTE_SECOND_ROW)
STEP1_OPTIONAL = (POINT_CHAT_FILTER,)  # 미사용 — 채팅방 검색은 Ctrl+F

STEP1_LABELS = {
    POINT_CHAT_TAB: "채팅 탭 (왼쪽 아이콘 줄 · 맨 왼쪽 말풍선)",
    POINT_CHAT_FILTER: "(선택·미사용) 예전 보정값",
    POINT_FIRST_ROOM_ROW: "(선택) 필터 없을 때 목록 첫 행",
    POINT_FILTERED_ROOM_ROW: "검색 후 남은 방 한 줄 (Ctrl+F 필터 적용 상태)",
    POINT_CHAT_HEADER_MENU: "채팅창 우상단 삼선(메뉴) 버튼",
    POINT_TALKBOARD_PANEL: "톡게시판 패널(MoimFeedView) 왼쪽 위 모서리",
    POINT_VOTE_TAB: "톡게시판 상단 3번째 탭 (투표) — **셸** 창 기준",
    POINT_VOTE_FIRST_ROW: "투표 목록 맨 위(최신) 한 줄 중앙 — 패널 기준",
    POINT_VOTE_SECOND_ROW: "투표 목록 두 번째 줄 중앙 — 행 간격 보정",
}

STEP1_HINTS = {
    POINT_CHAT_TAB: (
        "왼쪽 세로 탭 중 **맨 위 채팅(말풍선)** 아이콘.\n"
        "  친구·쇼핑 탭이 아닙니다."
    ),
    POINT_CHAT_FILTER: "더 이상 사용하지 않습니다. 채팅방 검색은 Ctrl+F.",
    POINT_FIRST_ROOM_ROW: (
        "필터 **없이** 왼쪽 목록 맨 위 방 한 줄.\n"
        "  3단계는 filtered_room_row 보정을 권장합니다."
    ),
    POINT_FILTERED_ROOM_ROW: (
        "먼저 Ctrl+F 로 방을 검색해 **1개만** 남긴 뒤,\n"
        "  그 방 이름 한 줄 **가운데**에 마우스를 올립니다.\n"
        "  (검색창 아래 첫 행 — 오른쪽 대화 영역 아님)"
    ),
    POINT_CHAT_HEADER_MENU: (
        "채팅방이 **열린 상태**에서 우상단 **≡ 삼선 메뉴** 아이콘.\n"
        "  저장: 창 **오른쪽 위** 모서리에서 안쪽으로 비율(%)"
    ),
    POINT_TALKBOARD_PANEL: (
        "톡게시판이 **열린 상태**에서 MoimFeedView **왼쪽 위** 모서리.\n"
        "  (선택) 패널 위치 미세 조정 — 카카오톡 기본 레이아웃 유지"
    ),
    POINT_VOTE_TAB: (
        "톡게시판이 **열린 상태**에서 상단 탭 중 **투표**(3번째, 4탭 중).\n"
        "  저장: 톡게시판 **셸 창** 왼쪽 위 기준 **px** — 공지(1번째)가 아님"
    ),
    POINT_VOTE_FIRST_ROW: (
        "**투표 탭** 목록에서 **맨 위(최신)** 투표 한 줄 **가운데**.\n"
        "  저장: MoimFeedView 패널 **왼쪽 위** 기준 비율(%)"
    ),
    POINT_VOTE_SECOND_ROW: (
        "맨 위 **바로 아래** 두 번째 투표 줄 **가운데**.\n"
        "  (첫 행과의 간격으로 행 높이 자동 계산)"
    ),
}


def is_likely_friend_search_zone(
    main_rect: tuple[int, int, int, int],
    x: float,
    y: float,
) -> bool:
    """우측 상단 친구 ID 검색창 근처인지 (잘못 보정된 chat_filter)."""
    l, t, r, b = main_rect
    w = max(1, r - l)
    h = max(1, b - t)
    x_frac = (x - l) / w
    y_frac = (y - t) / h
    if x_frac > 0.55 and y_frac < 0.12:
        return True
    if x_frac > 0.45 and y_frac < 0.07:
        return True
    return False


def validate_point(
    name: str,
    point: LayoutPoint,
    *,
    main_rect: Optional[tuple[int, int, int, int]] = None,
) -> list[str]:
    """보정 직후 경고 메시지."""
    warnings: list[str] = []
    if main_rect is None:
        return warnings
    if name == POINT_CHAT_FILTER:
        x, y = point.to_screen(main_rect)
        if is_likely_friend_search_zone(main_rect, x, y):
            warnings.append(
                "⚠ chat_filter가 **친구 추가 검색창(우측 상단)** 쪽입니다. "
                "왼쪽 채팅 목록 위 검색창을 다시 찍어 주세요."
            )
        if point.x_frac > 0.5:
            warnings.append(
                f"⚠ 가로 위치 {point.x_frac*100:.0f}% — 채팅 목록은 보통 창 **왼쪽 40%** 안쪽입니다."
            )
    elif name in (POINT_FIRST_ROOM_ROW, POINT_FILTERED_ROOM_ROW):
        if point.x_frac > 0.45:
            warnings.append(
                f"⚠ 가로 {point.x_frac*100:.0f}% — 채팅 목록은 창 **왼쪽**입니다. "
                "오른쪽 대화 영역이 아닌지 확인하세요."
            )
    elif name == POINT_CHAT_HEADER_MENU and isinstance(point, TopRightLayoutPoint):
        if point.x_from_right_frac > 0.18:
            warnings.append(
                f"⚠ 오른쪽 가장자리에서 {point.x_from_right_frac*100:.1f}% 안쪽 — "
                "삼선 메뉴는 보통 **우측 끝 15%** 이내입니다."
            )
        if point.y_from_top_frac > 0.15:
            warnings.append(
                f"⚠ 위에서 {point.y_from_top_frac*100:.1f}% — 헤더(삼선)는 보통 **상단 15%** 이내입니다."
            )
    return warnings


@dataclass(frozen=True)
class LayoutPoint:
    x_frac: float
    y_frac: float

    def to_screen(self, main_rect: tuple[int, int, int, int]) -> tuple[float, float]:
        l, t, r, b = main_rect
        w = max(1, r - l)
        h = max(1, b - t)
        return l + self.x_frac * w, t + self.y_frac * h

    @classmethod
    def from_screen(
        cls,
        main_rect: tuple[int, int, int, int],
        x: float,
        y: float,
    ) -> "LayoutPoint":
        l, t, r, b = main_rect
        w = max(1, r - l)
        h = max(1, b - t)
        return cls(x_frac=(x - l) / w, y_frac=(y - t) / h)


@dataclass(frozen=True)
class TopRightLayoutPoint:
    """창 **오른쪽 위** 모서리 기준 비율 오프셋."""

    x_from_right_frac: float
    y_from_top_frac: float

    def to_screen(self, window_rect: tuple[int, int, int, int]) -> tuple[float, float]:
        l, t, r, b = window_rect
        w = max(1, r - l)
        h = max(1, b - t)
        x = r - self.x_from_right_frac * w
        y = t + self.y_from_top_frac * h
        return x, y

    @classmethod
    def from_screen(
        cls,
        window_rect: tuple[int, int, int, int],
        x: float,
        y: float,
    ) -> "TopRightLayoutPoint":
        l, t, r, b = window_rect
        w = max(1, r - l)
        h = max(1, b - t)
        return cls(
            x_from_right_frac=(r - x) / w,
            y_from_top_frac=(y - t) / h,
        )


# chat_header_menu 기본값 (우상단에서 안쪽으로)
DEFAULT_HEADER_MENU_OFFSET = TopRightLayoutPoint(
    x_from_right_frac=0.07,
    y_from_top_frac=0.055,
)

@dataclass(frozen=True)
class LayoutPixelPoint:
    """창 **왼쪽 위** 모서리 기준 고정 px 오프셋 (비율 스케일 없음)."""

    x_px: float
    y_px: float

    def to_screen(self, window_rect: tuple[int, int, int, int]) -> tuple[float, float]:
        l, t, _, _ = window_rect
        return l + self.x_px, t + self.y_px

    @classmethod
    def from_screen(
        cls,
        window_rect: tuple[int, int, int, int],
        x: float,
        y: float,
    ) -> "LayoutPixelPoint":
        l, t, _, _ = window_rect
        return cls(x_px=round(x - l, 1), y_px=round(y - t, 1))


# vote_tab 기본값 (톡게시판 셸 기준 — 4탭 중 3번째 «투표» 중앙, 500×1032 셸 기준)
DEFAULT_VOTE_TAB_PIXEL = LayoutPixelPoint(x_px=312.0, y_px=88.0)
# 공지 탭(1번째) 대략 x — 이 값 이하면 투표 탭이 아님
_VOTE_TAB_NOTICE_X_PX_MAX = 175.0
# 구버전 % 보정 — 공지 탭 대략 위치
_NOTICE_TAB_X_FRAC_MAX = 0.35


def load_layout(path: Path = DEFAULT_LAYOUT) -> dict:
    if not path.exists():
        return {"version": 1, "points": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_layout(data: dict, path: Path = DEFAULT_LAYOUT) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_point(name: str, path: Path = DEFAULT_LAYOUT) -> Optional[LayoutPoint]:
    data = load_layout(path)
    raw = (data.get("points") or {}).get(name)
    if not raw:
        return None
    return LayoutPoint(x_frac=float(raw["x_frac"]), y_frac=float(raw["y_frac"]))


def set_point(
    name: str,
    point: LayoutPoint,
    *,
    path: Path = DEFAULT_LAYOUT,
    main_rect: Optional[tuple[int, int, int, int]] = None,
) -> None:
    data = load_layout(path)
    data.setdefault("version", 1)
    points: Dict[str, dict] = data.setdefault("points", {})
    entry: dict = {
        "x_frac": round(point.x_frac, 6),
        "y_frac": round(point.y_frac, 6),
    }
    if main_rect:
        l, t, r, b = main_rect
        entry["calibrated_window"] = {"left": l, "top": t, "right": r, "bottom": b}
    points[name] = entry
    save_layout(data, path)


def get_top_right_point(
    name: str, path: Path = DEFAULT_LAYOUT
) -> Optional[TopRightLayoutPoint]:
    data = load_layout(path)
    raw = (data.get("points") or {}).get(name)
    if not raw:
        return None
    if raw.get("anchor") == "top_right":
        return TopRightLayoutPoint(
            x_from_right_frac=float(raw["x_from_right_frac"]),
            y_from_top_frac=float(raw["y_from_top_frac"]),
        )
    # 구형(왼쪽 위 기준 x_frac/y_frac) → 우상단으로 변환
    if "x_frac" in raw and "y_frac" in raw:
        return TopRightLayoutPoint(
            x_from_right_frac=1.0 - float(raw["x_frac"]),
            y_from_top_frac=float(raw["y_frac"]),
        )
    return None


def set_top_right_point(
    name: str,
    point: TopRightLayoutPoint,
    *,
    path: Path = DEFAULT_LAYOUT,
    window_rect: Optional[tuple[int, int, int, int]] = None,
) -> None:
    data = load_layout(path)
    data.setdefault("version", 1)
    points: Dict[str, dict] = data.setdefault("points", {})
    entry: dict = {
        "anchor": "top_right",
        "x_from_right_frac": round(point.x_from_right_frac, 6),
        "y_from_top_frac": round(point.y_from_top_frac, 6),
    }
    if window_rect:
        l, t, r, b = window_rect
        entry["calibrated_window"] = {"left": l, "top": t, "right": r, "bottom": b}
    points[name] = entry
    save_layout(data, path)


def screen_point_top_right(
    name: str,
    window_rect: tuple[int, int, int, int],
    path: Path = DEFAULT_LAYOUT,
) -> Optional[tuple[float, float]]:
    """우상단 앵커 보정 좌표."""
    pt = get_top_right_point(name, path)
    if pt is None:
        return None
    return pt.to_screen(window_rect)


def screen_point_in_rect(
    name: str,
    outer_rect: tuple[int, int, int, int],
    path: Path = DEFAULT_LAYOUT,
) -> Optional[tuple[float, float]]:
    """임의 창 rect 기준 보정 좌표 (채팅방 창 등)."""
    pt = get_point(name, path)
    if pt is None:
        return None
    return pt.to_screen(outer_rect)


def calibrated_capture_screen_point(
    name: str,
    path: Path = DEFAULT_LAYOUT,
) -> Optional[tuple[float, float]]:
    """보정 당시 창 rect + 비율로 **캡처했던 화면 좌표** 재현."""
    data = load_layout(path)
    raw = (data.get("points") or {}).get(name)
    if not raw or "calibrated_window" not in raw:
        return None
    cal = raw["calibrated_window"]
    rect = (int(cal["left"]), int(cal["top"]), int(cal["right"]), int(cal["bottom"]))
    pt = get_point(name, path)
    if pt is None:
        return None
    return pt.to_screen(rect)


def screen_point(
    name: str,
    main_rect: tuple[int, int, int, int],
    path: Path = DEFAULT_LAYOUT,
) -> Optional[tuple[float, float]]:
    pt = get_point(name, path)
    if pt is None:
        return None
    x, y = pt.to_screen(main_rect)
    if name == POINT_CHAT_FILTER and is_likely_friend_search_zone(main_rect, x, y):
        return _fallback_chat_filter_point(main_rect, path)
    return x, y


def _fallback_chat_filter_point(
    main_rect: tuple[int, int, int, int],
    path: Path = DEFAULT_LAYOUT,
) -> Optional[tuple[float, float]]:
    """chat_filter가 친구창 쪽이면 첫 방 행 바로 위로 폴백."""
    room = get_point(POINT_FIRST_ROOM_ROW, path)
    if room is None:
        return None
    rx, ry = room.to_screen(main_rect)
    l, t, r, b = main_rect
    h = max(1, b - t)
    # 첫 방 행 위 약 3.5% (대략 검색창 한 줄)
    return rx, ry - h * 0.035


def all_screen_points(
    main_rect: tuple[int, int, int, int],
    path: Path = DEFAULT_LAYOUT,
) -> Dict[str, tuple[float, float]]:
    out: Dict[str, tuple[float, float]] = {}
    for key in STEP1_POINTS:
        pos = screen_point(key, main_rect, path)
        if pos:
            out[key] = pos
    return out


def is_step1_complete(path: Path = DEFAULT_LAYOUT) -> bool:
    data = load_layout(path)
    points = data.get("points") or {}
    return all(k in points for k in STEP1_POINTS)


def is_step3_complete(path: Path = DEFAULT_LAYOUT) -> bool:
    data = load_layout(path)
    points = data.get("points") or {}
    return POINT_FILTERED_ROOM_ROW in points or POINT_FIRST_ROOM_ROW in points


def is_step4_complete(path: Path = DEFAULT_LAYOUT) -> bool:
    return get_top_right_point(POINT_CHAT_HEADER_MENU, path) is not None


def get_pixel_point(
    name: str, path: Path = DEFAULT_LAYOUT
) -> Optional[LayoutPixelPoint]:
    """px 앵커 보정 좌표. vote_tab은 구형 x_frac도 px로 변환."""
    data = load_layout(path)
    raw = (data.get("points") or {}).get(name)
    if not raw:
        return None
    if raw.get("anchor") == "top_left_px":
        return LayoutPixelPoint(
            x_px=float(raw["x_px"]),
            y_px=float(raw["y_px"]),
        )
    if name == POINT_VOTE_TAB and "x_frac" in raw:
        cal = raw.get("calibrated_window") or {}
        if cal:
            l, t = int(cal["left"]), int(cal["top"])
            w = max(1, int(cal["right"]) - l)
            h = max(1, int(cal["bottom"]) - t)
            x_px = float(raw["x_frac"]) * w
            y_px = float(raw["y_frac"]) * h
        else:
            x_px = float(raw["x_frac"]) * 500.0
            y_px = float(raw["y_frac"]) * 1032.0
        if x_px <= _VOTE_TAB_NOTICE_X_PX_MAX or float(raw["x_frac"]) <= _NOTICE_TAB_X_FRAC_MAX:
            return None
        return LayoutPixelPoint(x_px=x_px, y_px=y_px)
    return None


def set_pixel_point(
    name: str,
    point: LayoutPixelPoint,
    *,
    path: Path = DEFAULT_LAYOUT,
    window_rect: Optional[tuple[int, int, int, int]] = None,
) -> None:
    data = load_layout(path)
    data.setdefault("version", 1)
    points: Dict[str, dict] = data.setdefault("points", {})
    entry: dict = {
        "anchor": "top_left_px",
        "x_px": round(point.x_px, 1),
        "y_px": round(point.y_px, 1),
    }
    if window_rect:
        l, t, r, b = window_rect
        entry["calibrated_window"] = {"left": l, "top": t, "right": r, "bottom": b}
    points[name] = entry
    save_layout(data, path)


def screen_point_pixel(
    name: str,
    window_rect: tuple[int, int, int, int],
    path: Path = DEFAULT_LAYOUT,
) -> Optional[tuple[float, float]]:
    """창 왼쪽 위 기준 px 보정 → 현재 창 위치에 더해 화면 좌표."""
    pt = get_pixel_point(name, path)
    if pt is None:
        if name == POINT_VOTE_TAB:
            return DEFAULT_VOTE_TAB_PIXEL.to_screen(window_rect)
        return None
    if name == POINT_VOTE_TAB and pt.x_px <= _VOTE_TAB_NOTICE_X_PX_MAX:
        return DEFAULT_VOTE_TAB_PIXEL.to_screen(window_rect)
    return pt.to_screen(window_rect)


def validate_pixel_point(name: str, point: LayoutPixelPoint) -> list[str]:
    """px 보정 직후 경고."""
    warnings: list[str] = []
    if name == POINT_VOTE_TAB:
        if point.x_px <= _VOTE_TAB_NOTICE_X_PX_MAX:
            warnings.append(
                f"⚠ x={point.x_px:.0f}px — **공지 탭** 쪽입니다. "
                "4탭 중 **투표**(3번째) 글자 중앙을 다시 찍어 주세요."
            )
        if point.y_px > 200:
            warnings.append(
                f"⚠ y={point.y_px:.0f}px — 탭 행은 보통 **상단 200px** 이내입니다."
            )
    return warnings


def is_step5_complete(path: Path = DEFAULT_LAYOUT) -> bool:
    return get_pixel_point(POINT_VOTE_TAB, path) is not None
