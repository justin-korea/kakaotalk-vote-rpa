"""카카오톡 Windows Win32 UI — 채팅 탭·채팅방 필터 검색."""

from __future__ import annotations

import ctypes
import re
import time
from dataclasses import dataclass
from typing import Any, Iterator, List, Optional, Tuple

import win32con
import win32gui
import win32process

from kakaotalk_rpa.platform.base import AccessibilityError

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E

# 메인 창 기준 상대 비율 (실측 580×1004 창: 탭 131,25 / 필터 124,95 326×23)
_CHAT_TAB_X_FRAC = 131.0 / 580.0
_CHAT_TAB_Y_OFFSET = 25.0
_FILTER_X_FRAC = 124.0 / 580.0
_FILTER_Y_OFFSET = 95.0
_FILTER_W_FRAC = 326.0 / 580.0
_FILTER_HEIGHT = 23.0
_FIRST_ROOM_Y_BELOW_FILTER = 38.0
# Ctrl+F 검색창 **아래** 첫 방 행 — 검색 Edit 하단에서 이 px 아래를 더블클릭
_FILTERED_FIRST_ROW_BELOW_SEARCH_PX = 60.0


def _filtered_room_doubleclick_xy(
    filter_edit: WinEdit,
    x: float,
    y: float,
) -> tuple[float, float]:
    """검색창보다 위쪽(또는 검색창 안)이면 첫 행 위치로 내림."""
    _fl, _ft, _fr, fb = filter_edit.rect
    min_y = fb + _FILTERED_FIRST_ROW_BELOW_SEARCH_PX
    cx = (filter_edit.rect[0] + filter_edit.rect[2]) / 2
    if y < min_y:
        return cx, min_y
    return x, y

SPI_GETWORKAREA = 0x0030
SWP_SHOWWINDOW = 0x0040

# 메인 창: 작업 영역 우측 1/3
# 채팅창: 메인보다 100px 좁게, 메인 **위에** 겹침(우측 정렬 → 메인 왼쪽 100px 노출)
_MAIN_WIDTH_FRAC = 1 / 3
_TALKBOARD_NARROWER_THAN_CHAT_PX = 50
_CHAT_WIDTH_PX = 500
_TALKBOARD_WIDTH_PX = 500
_MIN_MAIN_WIDTH = 400
_MIN_CHAT_WIDTH = 350
_MIN_TALKBOARD_WIDTH = 280


@dataclass(frozen=True)
class WinEdit:
    hwnd: int
    rect: tuple[int, int, int, int]
    text: str

    @property
    def width(self) -> int:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> int:
        return self.rect[3] - self.rect[1]

    @property
    def center(self) -> tuple[float, float]:
        return (self.rect[0] + self.rect[2]) / 2, (self.rect[1] + self.rect[3]) / 2


def _get_text(hwnd: int) -> str:
    length = win32gui.SendMessage(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    buf = ctypes.create_unicode_buffer(length + 1)
    win32gui.SendMessage(hwnd, WM_GETTEXT, length + 1, buf)
    return buf.value.strip()


def _process_hwnds(pid: int) -> List[int]:
    found: List[int] = []

    def walk(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p == pid:
            found.append(hwnd)

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (walk(h), True)[1], None)
    return found


def find_main_hwnd(pid: int) -> int:
    for hwnd in _process_hwnds(pid):
        if _get_text(hwnd) == "카카오톡" and win32gui.GetClassName(hwnd) == "EVA_Window_Dblclk":
            return hwnd
    for hwnd in _process_hwnds(pid):
        if _get_text(hwnd) == "카카오톡":
            return hwnd
    raise AccessibilityError("카카오톡 메인 창 HWND를 찾지 못했습니다.")


def get_work_area() -> tuple[int, int, int, int]:
    """작업 표시줄 제외 화면 영역 (left, top, right, bottom)."""
    from ctypes import wintypes

    rect = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(  # type: ignore[attr-defined]
        SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
    )
    return rect.left, rect.top, rect.right, rect.bottom


def compute_window_layouts() -> dict[str, int]:
    """
    메인·채팅창 배치 (작업 영역 기준).
    - 메인: 우측 1/3 너비, 세로 100%
    - 채팅: **500px** 너비, 세로 100%, 메인과 **우측 정렬** 겹침
    """
    wa_l, wa_t, wa_r, wa_b = get_work_area()
    wa_w = wa_r - wa_l
    wa_h = wa_b - wa_t

    main_w = max(_MIN_MAIN_WIDTH, int(wa_w * _MAIN_WIDTH_FRAC))
    chat_w = _CHAT_WIDTH_PX
    main_left = wa_l + wa_w - main_w
    main_right = main_left + main_w
    chat_right = main_right
    chat_left = chat_right - chat_w
    if chat_left < wa_l:
        chat_left = wa_l
        chat_w = max(_MIN_CHAT_WIDTH, chat_right - wa_l)

    return {
        "wa_left": wa_l,
        "wa_top": wa_t,
        "wa_width": wa_w,
        "wa_height": wa_h,
        "main_left": main_left,
        "main_top": wa_t,
        "main_width": main_w,
        "main_height": wa_h,
        "chat_left": chat_left,
        "chat_top": wa_t,
        "chat_width": chat_w,
        "chat_height": wa_h,
    }


def compute_talkboard_chat_layout() -> dict[str, int]:
    """
    톡게시판 열림 시 **채팅창(top-level)** 배치.
    탭·헤더·본문이 모두 채팅창 안에 그려지므로, 내부 MoimFeedView가 아닌
    채팅창 자체를 일반 채팅보다 50px 좁게 우측 정렬한다.
    → 일반 채팅창 왼쪽 50px(메인 창 등) 노출
    """
    base = compute_window_layouts()
    normal_right = base["chat_left"] + base["chat_width"]
    width = max(_MIN_TALKBOARD_WIDTH, base["chat_width"] - _TALKBOARD_NARROWER_THAN_CHAT_PX)
    left = normal_right - width
    return {
        "left": left,
        "top": base["chat_top"],
        "width": width,
        "height": base["chat_height"],
        "normal_chat_left": base["chat_left"],
        "normal_chat_width": base["chat_width"],
    }


def compute_talkboard_layout(
    chat_rect: Optional[tuple[int, int, int, int]] = None,
    panel_rect: Optional[tuple[int, int, int, int]] = None,
) -> dict[str, int]:
    """호환용 — `compute_talkboard_chat_layout()` 결과를 talkboard_* 키로 반환."""
    _ = chat_rect
    _ = panel_rect
    layout = compute_talkboard_chat_layout()
    return {
        "talkboard_left": layout["left"],
        "talkboard_top": layout["top"],
        "talkboard_width": layout["width"],
        "talkboard_height": layout["height"],
    }


def _force_repaint(hwnd: int) -> None:
    """
    톡게시판(MoimFeedView 등) 커스텀 렌더링 콘텐츠는 리사이즈·표시 후 다시
    그려지지 않고 검은 화면으로 남는 경우가 있다(2026-07-06 실측 확인).
    1px 줄였다 되돌리는 강제 리페인트로 복구된다 — 그 외 일반 창에는 영향 없음.
    """
    try:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
    except Exception:
        return
    w, h = r - l, b - t
    if w <= 1 or h <= 1:
        return
    try:
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, l, t, w - 1, h, SWP_SHOWWINDOW)
        time.sleep(0.05)
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOP, l, t, w, h, SWP_SHOWWINDOW)
        time.sleep(0.15)
    except Exception:
        pass


def _apply_window_rect(hwnd: int, left: int, top: int, width: int, height: int) -> tuple[int, int, int, int]:
    """화면 좌표 기준 배치. 자식 HWND는 부모 클라이언트 좌표로 변환."""
    parent = win32gui.GetParent(hwnd)
    if parent:
        left, top = win32gui.ScreenToClient(parent, (int(left), int(top)))
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.SetWindowPos(
        hwnd,
        win32con.HWND_TOP,
        left,
        top,
        width,
        height,
        SWP_SHOWWINDOW,
    )
    time.sleep(0.3)
    _force_repaint(hwnd)
    return win32gui.GetWindowRect(hwnd)


def normalize_main_window(pid: int) -> tuple[int, int, int, int]:
    """
    카카오톡 메인 창을 작업 영역 기준으로 배치.
    - 가로: 화면 우측 1/3
    - 세로: 작업 영역 전체 높이
    """
    layout = compute_window_layouts()
    hwnd = find_main_hwnd(pid)
    return _apply_window_rect(
        hwnd,
        layout["main_left"],
        layout["main_top"],
        layout["main_width"],
        layout["main_height"],
    )


def normalize_chat_window(hwnd: int) -> tuple[int, int, int, int]:
    """
    채팅방 별도 창 배치.
    - 가로: 500px
    - 세로: 작업 영역 100%
    - 위치: 메인 창과 우측 정렬 겹침
    """
    layout = compute_window_layouts()
    rect = _apply_window_rect(
        hwnd,
        layout["chat_left"],
        layout["chat_top"],
        layout["chat_width"],
        layout["chat_height"],
    )
    try:
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOP,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
        )
    except Exception:
        pass
    return rect


def compute_talkboard_docked_size(
    *,
    chat_hwnd: Optional[int] = None,
) -> tuple[int, int]:
    """톡게시판 목표 너비·높이 — 너비 500px 고정, 높이는 채팅창과 동일."""
    height = compute_window_layouts()["chat_height"]
    if chat_hwnd:
        try:
            _cl, _ct, _cr, cb = win32gui.GetWindowRect(chat_hwnd)
            _cl, ct, _cr, cb = win32gui.GetWindowRect(chat_hwnd)
            height = max(1, cb - ct)
        except Exception:
            pass
    return _TALKBOARD_WIDTH_PX, height


_LAYOUT_TOLERANCE_PX = 8


def _rect_matches_target(
    actual: tuple[int, int, int, int],
    left: int,
    top: int,
    width: int,
    height: int,
    *,
    tolerance: int = _LAYOUT_TOLERANCE_PX,
) -> bool:
    al, at, ar, ab = actual
    aw, ah = max(0, ar - al), max(0, ab - at)
    return (
        abs(al - left) <= tolerance
        and abs(at - top) <= tolerance
        and abs(aw - width) <= tolerance
        and abs(ah - height) <= tolerance
    )


def compute_talkboard_shell_target_rect(
    chat_hwnd: int,
    *,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """톡게시판 셸 목표 (left, top, width, height) — 적용 없이 계산만."""
    tw, th = compute_talkboard_docked_size(chat_hwnd=chat_hwnd)
    if width is not None:
        tw = width
    if height is not None:
        th = height

    cl, ct, _cr, cb = win32gui.GetWindowRect(chat_hwnd)
    th = max(th, max(1, cb - ct))
    left = cl - tw
    top = ct

    wa_l, _wa_t, _wa_r, _wa_b = get_work_area()
    if left < wa_l:
        left = wa_l
        tw = min(tw, cl - wa_l)
    tw = max(_MIN_TALKBOARD_WIDTH, tw)
    return left, top, tw, th


def apply_talkboard_shell_layout(
    shell_hwnd: int,
    chat_hwnd: int,
    *,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> tuple[tuple[int, int, int, int], bool]:
    """
    톡게시판 셸을 채팅창 **왼쪽에 붙여** 배치 (오른쪽으로 밀리지 않게 고정).
    이미 목표 크기·위치와 같으면 SetWindowPos 생략.
    반환: (rect, changed)

    shell_hwnd == chat_hwnd 이면(셸을 채팅창과 구분하지 못한 경우) 절대 이동시키지
    않는다 — target rect가 "채팅창 자신의 현재 위치 - 톡게시판 폭"으로 계산되므로,
    같은 창에 적용하면 호출할 때마다 왼쪽으로 계속 밀려나는 발산 버그가 된다
    (2026-07-06 실측: 반복 호출 후 카카오톡 채팅창이 화면 밖으로 밀려남).
    """
    if shell_hwnd == chat_hwnd:
        try:
            return win32gui.GetWindowRect(shell_hwnd), False
        except Exception:
            return (0, 0, 0, 0), False

    left, top, tw, th = compute_talkboard_shell_target_rect(
        chat_hwnd, width=width, height=height
    )
    try:
        current = win32gui.GetWindowRect(shell_hwnd)
    except Exception:
        current = None
    if current and _rect_matches_target(current, left, top, tw, th):
        # 이미 목표 위치·크기라 SetWindowPos는 생략하지만, 톡게시판 진입 직후
        # 콘텐츠가 검은 화면으로 남는 경우가 있어(2026-07-06 실측) 위치 변경
        # 여부와 무관하게 강제 리페인트는 항상 시도한다.
        _force_repaint(shell_hwnd)
        return current, False
    return _apply_window_rect(shell_hwnd, left, top, tw, th), True


def resize_window_preserve_position(
    hwnd: int,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    """현재 left·top 유지, 너비·높이만 변경."""
    pl, pt, _, _ = win32gui.GetWindowRect(hwnd)
    return _apply_window_rect(hwnd, pl, pt, width, height)


def normalize_talkboard_window(
    hwnd: int,
    *,
    chat_rect: Optional[tuple[int, int, int, int]] = None,
    chat_hwnd: Optional[int] = None,
    pid: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """
    톡게시판 셸: left·top 유지 + 목표 크기로 조정.
    MoimFeedView 패널: z-order만 올림 (좌표 보정 기준 rect).
    """
    from kakaotalk_rpa.platform.win.talkboard import (
        find_talkboard_shell_hwnd,
        is_talkboard_panel_hwnd,
    )

    shell = None
    if pid is not None:
        shell = find_talkboard_shell_hwnd(pid, hwnd, chat_hwnd=chat_hwnd)
    elif chat_hwnd and is_talkboard_panel_hwnd(hwnd):
        shell = find_talkboard_shell_hwnd(0, hwnd, chat_hwnd=chat_hwnd)
    shell = shell or hwnd
    panel_hwnd = hwnd if is_talkboard_panel_hwnd(hwnd) else hwnd

    layout_changed = False
    if shell:
        try:
            if chat_hwnd:
                _, layout_changed = apply_talkboard_shell_layout(shell, chat_hwnd)
            else:
                tw, th = compute_talkboard_docked_size(chat_hwnd=chat_hwnd)
                try:
                    sl, st, sr, sb = win32gui.GetWindowRect(shell)
                    sw, sh = sr - sl, sb - st
                    if not _rect_matches_target((sl, st, sr, sb), sl, st, tw, th):
                        resize_window_preserve_position(shell, tw, th)
                        layout_changed = True
                except Exception:
                    resize_window_preserve_position(shell, tw, th)
                    layout_changed = True
            if layout_changed:
                time.sleep(0.15)
        except Exception:
            pass

    try:
        win32gui.SetWindowPos(
            panel_hwnd,
            win32con.HWND_TOP,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW,
        )
    except Exception:
        pass

    _ = chat_rect
    try:
        return win32gui.GetWindowRect(panel_hwnd)
    except Exception:
        base = compute_window_layouts()
        return (
            base["chat_left"],
            base["chat_top"],
            base["chat_left"] + base["chat_width"],
            base["chat_top"] + base["chat_height"],
        )


def normalize_chat_window_for_room(pid: int, room_name: str) -> Optional[tuple[int, int, int, int]]:
    """방 이름(또는 검색어)으로 채팅창 HWND를 찾아 500×100% 배치."""
    from kakaotalk_rpa.platform.win.chat_window import find_chat_hwnd_fuzzy

    needle = room_name.strip()
    for attempt in range(8):
        hwnd = find_chat_hwnd_fuzzy(pid, needle)
        if hwnd:
            return normalize_chat_window(hwnd)
        time.sleep(0.2)
    return None


def prepare_kakaotalk_window(pid: int, *, switch_chat_tab: bool = True) -> tuple[int, int, int, int]:
    """RPA 시작 전: 활성화 → 창 크기/위치 고정 → (선택) 채팅 탭."""
    from kakaotalk_rpa.ax import activate_app

    activate_app(pid)
    rect = normalize_main_window(pid)
    if switch_chat_tab:
        ensure_chat_tab(pid)
    return rect


def describe_layout_point(
    main_rect: tuple[int, int, int, int],
    point: tuple[float, float],
    label: str,
) -> str:
    l, t, r, b = main_rect
    w, h = r - l, b - t
    x, y = point
    rx = (x - l) / w * 100 if w else 0
    ry = (y - t) / h * 100 if h else 0
    return (
        f"{label}: 화면 ({x:.0f}, {y:.0f}) | "
        f"창 안쪽에서 왼쪽 {rx:.1f}% · 위에서 {ry:.1f}%"
    )


def layout_calibration_points(pid: int) -> dict[str, tuple[float, float]]:
    """보정 파일 우선, 없으면 추정값."""
    from kakaotalk_rpa.platform.win.layout import (
        POINT_CHAT_FILTER,
        POINT_CHAT_TAB,
        POINT_FIRST_ROOM_ROW,
        all_screen_points,
    )

    main = _main_rect(pid)
    calibrated = all_screen_points(main)
    field = find_chat_filter_edit(pid)
    if calibrated:
        return {
            "chat_tab": calibrated.get(POINT_CHAT_TAB) or _chat_tab_point(main),
            "first_room_row": calibrated.get(POINT_FIRST_ROOM_ROW)
            or first_filtered_room_click_point(pid, find_chat_filter_edit(pid)),
        }
    field = find_chat_filter_edit(pid)
    return {
        "chat_tab": _chat_tab_point(main),
        "first_room_row": first_filtered_room_click_point(pid, field),
    }


def _collect_edits(pid: int) -> List[WinEdit]:
    edits: List[WinEdit] = []

    def walk(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p == pid and win32gui.GetClassName(hwnd) == "Edit":
            rect = win32gui.GetWindowRect(hwnd)
            edits.append(WinEdit(hwnd=hwnd, rect=rect, text=_get_text(hwnd)))

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    win32gui.EnumWindows(lambda h, _: (walk(h), True)[1], None)
    seen: set[int] = set()
    unique: List[WinEdit] = []
    for e in edits:
        if e.hwnd in seen:
            continue
        seen.add(e.hwnd)
        unique.append(e)
    return unique


def _tab_edits(edits: List[WinEdit], main_hwnd: int) -> List[WinEdit]:
    """상단 탭 아이콘 행 — 작은 Edit (채팅·친구·…)."""
    main_top = win32gui.GetWindowRect(main_hwnd)[1]
    tabs: List[WinEdit] = []
    for e in edits:
        if e.width > 60 or e.height > 40:
            continue
        if e.rect[1] - main_top > 90:
            continue
        if e.width < 20:
            tabs.append(e)
    tabs.sort(key=lambda x: x.rect[0])
    return tabs


def _main_rect(pid: int) -> tuple[int, int, int, int]:
    return win32gui.GetWindowRect(find_main_hwnd(pid))


def _chat_tab_point(main: tuple[int, int, int, int]) -> tuple[float, float]:
    from kakaotalk_rpa.platform.win.layout import POINT_CHAT_TAB, screen_point

    pt = screen_point(POINT_CHAT_TAB, main)
    if pt:
        return pt
    l, t, r, _ = main
    return l + (r - l) * _CHAT_TAB_X_FRAC, t + _CHAT_TAB_Y_OFFSET


def _virtual_filter_rect(main: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    from kakaotalk_rpa.platform.win.layout import POINT_CHAT_FILTER, screen_point

    center = screen_point(POINT_CHAT_FILTER, main)
    if center:
        cx, cy = center
        l, t, r, _ = main
        w = max(80, int((r - l) * 0.45))
        h = int(_FILTER_HEIGHT)
        return int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2)
    l, t, r, _ = main
    w = int((r - l) * _FILTER_W_FRAC)
    left = int(l + (r - l) * _FILTER_X_FRAC)
    top = int(t + _FILTER_Y_OFFSET)
    return left, top, left + w, top + int(_FILTER_HEIGHT)


def find_chat_filter_edit(pid: int) -> WinEdit:
    """
    채팅 탭의 '채팅방 이름 검색' 필드.
    Edit HWND가 없으면 메인 창 기준 좌표 영역을 반환.
    """
    visible = find_visible_chat_search_edit(pid)
    if visible:
        return visible

    main = find_main_hwnd(pid)
    main_rect = _main_rect(pid)
    main_top = main_rect[1]
    edits = _collect_edits(pid)

    candidates: List[WinEdit] = []
    for e in edits:
        if e.width < 180:
            continue
        if e.height < 16 or e.height > 40:
            continue
        if e.rect[1] < main_top + 70:
            continue
        candidates.append(e)

    if candidates:
        return max(candidates, key=lambda e: e.width)

    rect = _virtual_filter_rect(main_rect)
    return WinEdit(hwnd=main, rect=rect, text="")


def find_visible_chat_search_edit(pid: int) -> Optional[WinEdit]:
    """
    Ctrl+F 채팅방 검색 Edit.
    열려 있을 때만 IsWindowVisible — 닫히면 vis=0 이라 None.
    """
    main_rect = _main_rect(pid)
    main_top = main_rect[1]
    main_h = main_rect[3] - main_rect[1]
    best: Optional[WinEdit] = None
    for e in _collect_edits(pid):
        if not win32gui.IsWindowVisible(e.hwnd):
            continue
        if e.width < 100:
            continue
        if e.height < 14 or e.height > 45:
            continue
        top = e.rect[1]
        if top < main_top + 50:
            continue
        if top > main_top + main_h * 0.22:
            continue
        if best is None or e.width > best.width:
            best = e
    return best


def is_chat_tab_active(pid: int) -> bool:
    """ContactListCtrl만 있고 ChatRoomListCtrl이 없으면 친구 탭."""
    has_chat = False
    has_contact = False
    for hwnd in _process_hwnds(pid):
        text = _get_text(hwnd)
        if "ChatRoomListCtrl" in text:
            has_chat = True
        if "ContactListCtrl" in text:
            has_contact = True
    return has_chat and not has_contact or has_chat


def ensure_chat_tab(pid: int) -> None:
    """채팅 탭 클릭 (보정 좌표 우선)."""
    from kakaotalk_rpa.ax import click_at
    from kakaotalk_rpa.platform.win.layout import POINT_CHAT_TAB, screen_point

    main = _main_rect(pid)
    pt = screen_point(POINT_CHAT_TAB, main)
    if pt:
        click_at(pt[0], pt[1])
        time.sleep(0.35)
        return

    edits = _collect_edits(pid)
    tabs = _tab_edits(edits, find_main_hwnd(pid)) if edits else []
    if tabs:
        cx, cy = tabs[0].center
    else:
        cx, cy = _chat_tab_point(main)
    click_at(cx, cy)
    time.sleep(0.35)


def clear_edit(hwnd: int) -> None:
    win32gui.SendMessage(hwnd, win32con.WM_SETTEXT, 0, "")


def _paste_into_focused_field(query: str) -> None:
    """Ctrl+F 직후 포커스된 검색창에 붙여넣기 (Ctrl+A 사용 금지 — 친구 추가 단축키)."""
    import uiautomation as auto

    auto.SetClipboardText(query)
    time.sleep(0.05)
    auto.SendKeys("{Ctrl}v")
    time.sleep(0.35)


def _point_in_chat_search_zone(
    rect: tuple[int, int, int, int],
    main_rect: tuple[int, int, int, int],
) -> bool:
    """메인 창 상단 — 채팅방 목록 검색창 영역 (탭 행 제외)."""
    l, t, r, b = main_rect
    w = max(1, r - l)
    h = max(1, b - t)
    cx = (rect[0] + rect[2]) / 2
    cy = (rect[1] + rect[3]) / 2
    return l + w * 0.05 < cx < l + w * 0.95 and t + h * 0.05 < cy < t + h * 0.20


def is_chat_list_search_open(pid: int) -> bool:
    """채팅 탭 Ctrl+F 검색 입력창이 열려 있는지 (Win32 Edit visible)."""
    return find_visible_chat_search_edit(pid) is not None


def clear_chat_list_search_text(pid: int, *, times: int = 20) -> None:
    """
    열려 있는 채팅방 목록 검색창의 남은 검색어를 Esc(닫기) 대신 Ctrl+H로
    한 글자씩 지운다.

    예전엔 Esc로 검색창 자체를 닫았는데(Tab×2 → Space는 검색창 오른쪽의
    "통합검색" 버튼에 잘못 포커스가 튀는 부작용이 있어 2026-07-06에 Esc로
    바꾼 것), 그 Esc가 카카오톡 크래시의 직접 방아쇠로 의심되어(이슈 118,
    2026-07-10 사용자 실측 — focus_main_chat_list 안에서 재현) 검색창
    자체는 닫지 않고, Ctrl+F로 포커스를 검색창 안으로 이동시킨 뒤 Ctrl+H
    (한 번에 한 글자 지우기)를 연속으로 눌러 텍스트만 비운다. 검색창이
    열려 있지 않으면 아무 것도 하지 않는다.

    이 함수의 유일한 다른 호출부였던 `ensure_chat_list_search_closed`
    (open_chat_list_search 안에서 새 검색 시작 전 정리용으로 호출)도
    같은 크래시가 재현돼(이슈 121 직후 재실측 — 방을 목록에서 못 찾아
    검색 경로를 탈 때도 동일 지점에서 재현) 이 함수로 통합했다(이슈
    124) — Esc 기반 두 함수(`close_chat_list_search`,
    `ensure_chat_list_search_closed`)는 더 이상 호출하는 곳이 없어 제거함.
    """
    if not is_chat_list_search_open(pid):
        return

    import uiautomation as auto

    from kakaotalk_rpa.ax import press_shortcut
    from kakaotalk_rpa.platform.keys import KEY_H, MOD_CTRL

    auto.SendKeys("{Ctrl}f")
    time.sleep(0.2)

    for _ in range(times):
        press_shortcut(KEY_H, flags=MOD_CTRL)


def open_chat_list_search(pid: int) -> None:
    """채팅 탭에서 Ctrl+F → 채팅방 목록 검색 (이미 열려 있으면 검색어만 지우고 다시 연다)."""
    import uiautomation as auto

    from kakaotalk_rpa.ax import activate_app

    activate_app(pid)
    ensure_chat_tab(pid)
    time.sleep(0.2)

    # 방을 목록에서 못 찾아 검색으로 넘어가는 경로(open_room_window →
    # click_room_via_search_now → open_room_via_chat_filter →
    # fill_chat_filter → 여기)에서도 방 이동 카카오톡 크래시가 재현돼(이슈
    # 124, 2026-07-10) — focus_main_chat_list()에서 이미 확인된 것과
    # 같은 Esc 방아쇠로 보고 동일하게 Ctrl+H 기반으로 정리한다(이슈 118/119).
    clear_chat_list_search_text(pid)

    auto.SendKeys("{Ctrl}f")
    time.sleep(0.4)


def fill_chat_filter(pid: int, query: str) -> WinEdit:
    """
    채팅 탭 → Ctrl+F → 검색어 입력.
    검색창이 이미 열려 있으면 닫은 뒤 Ctrl+F로 새로 연다.
    """
    open_chat_list_search(pid)
    main = _main_rect(pid)

    edit = find_visible_chat_search_edit(pid)
    if edit and edit.hwnd:
        clear_edit(edit.hwnd)
        time.sleep(0.08)

    _paste_into_focused_field(query)
    edit = find_visible_chat_search_edit(pid)
    if edit:
        return edit
    return WinEdit(
        hwnd=find_main_hwnd(pid),
        rect=_virtual_filter_rect(main),
        text=query,
    )


def iter_win32_room_labels(pid: int) -> Iterator[Tuple[int, str]]:
    """
    프로세스 내 EVA 창 텍스트 — 열린 채팅창·목록에 노출된 방 이름.
  """
    skip_prefixes = (
        "ChatRoom",
        "Contact",
        "Search",
        "Online",
        "More",
        "Lock",
        "Moim",
        "MOMENT",
    )
    skip_exact = {"카카오톡", "채팅", "친구", "설정", "더보기"}

    for hwnd in _process_hwnds(pid):
        cls = win32gui.GetClassName(hwnd) or ""
        if not cls.startswith("EVA"):
            continue
        text = _get_text(hwnd)
        if len(text) < 4 or text in skip_exact:
            continue
        if any(text.startswith(p) for p in skip_prefixes):
            continue
        if "View" in text and "Ctrl" in text:
            continue
        if "Ctrl_" in text:
            continue
        yield hwnd, text


def first_filtered_room_click_point(pid: int, filter_edit: WinEdit) -> tuple[float, float]:
    """필터 후 검색 결과 첫 행 — 검색창 Edit 하단 +60px 우선, 보정값은 하한으로만 사용."""
    from kakaotalk_rpa.platform.win.layout import (
        POINT_FILTERED_ROOM_ROW,
        POINT_FIRST_ROOM_ROW,
        screen_point,
    )

    fl, _ft, fr, fb = filter_edit.rect
    cx_filter = (fl + fr) / 2
    cy_from_search = fb + _FILTERED_FIRST_ROW_BELOW_SEARCH_PX

    main = _main_rect(pid)
    pt = screen_point(POINT_FILTERED_ROOM_ROW, main) or screen_point(
        POINT_FIRST_ROOM_ROW, main
    )
    if pt:
        cx_cal, cy_cal = pt
        cx = cx_cal if cx_cal >= fl else cx_filter
        cy = max(cy_cal, cy_from_search)
        return _filtered_room_doubleclick_xy(filter_edit, cx, cy)

    cy = max(fb + _FIRST_ROOM_Y_BELOW_FILTER, cy_from_search)
    return _filtered_room_doubleclick_xy(filter_edit, cx_filter, cy)


def find_room_hwnd(pid: int, room_name: str) -> Optional[int]:
    exact = room_name.strip()
    for hwnd, text in iter_win32_room_labels(pid):
        if text.strip() == exact:
            return hwnd
    return None


def find_best_room_hwnd(pid: int, query: str) -> Optional[tuple[int, str]]:
    """Win32 EVA 텍스트에서 query와 가장 잘 맞는 방 HWND."""
    from kakaotalk_rpa.search import _match_score

    matches = find_rooms_matching(pid, query)
    if not matches:
        return None
    hwnd, label = max(matches, key=lambda item: _match_score(item[1], query))
    return hwnd, label


def find_filtered_room_click_via_uia(
    pid: int,
    query: str,
) -> Optional[tuple[float, float, str]]:
    """
    필터된 채팅 목록에서 방 이름 UIA 텍스트 좌표.
    목록 행은 별도 HWND가 없어 Win32만으로는 못 찾는 경우가 많음.
    """
    from kakaotalk_rpa.ax import app_root, element_center, iter_static_text_values
    from kakaotalk_rpa.search import _is_likely_room_title, _match_score, _query_match

    root = app_root(pid)
    best: Optional[tuple[int, float, float, str]] = None
    for el, val in iter_static_text_values(root, max_depth=18):
        if not _is_likely_room_title(val):
            continue
        if not _query_match(val, query):
            continue
        center = element_center(el)
        if not center:
            continue
        score = _match_score(val, query)
        if best is None or score > best[0]:
            best = (score, center[0], center[1], val.strip())
    if best:
        return best[1], best[2], best[3]
    return None


def _activate_filtered_list_row() -> None:
    """검색창 포커스 → 필터 결과 첫 행으로 ↓ 이동 시도."""
    import uiautomation as auto

    auto.SendKeys("{Down}")
    time.sleep(0.12)


def _open_filtered_list_row_with_enter() -> None:
    """목록에서 첫 행 열기 (Enter). _filtered_list_shows_target()이 True일 때만 호출할 것."""
    import uiautomation as auto

    auto.SendKeys("{Enter}")
    time.sleep(0.45)


def _ocr_normalize_for_match(s: str) -> str:
    """OCR 비교용 — 이모지·기호·공백 제거, 소문자화."""
    return re.sub(r"[^0-9a-zA-Z가-힣]", "", s).lower()


def _filtered_list_shows_target(pid: int, queries: List[str]) -> bool:
    """
    ↓+Enter로 필터 결과를 열기 전에, 실제로 목록에 대상 방이 보이는지 OCR로 확인.

    실측 확인(2026-07-06): 이 검색창은 ↓를 눌러도 UIA 포커스가 Edit 컨트롤을
    벗어나지 않아(카카오톡 자체 키보드 내비게이션이라 UIA에 안 보임) 포커스로는
    선택 여부를 판단할 수 없다. 목록이 비어 있거나 엉뚱한 결과만 보이는
    상태에서 Enter를 누르면 방이 열리는 게 아니라 **통합검색**(카카오톡 전체
    통합검색 창)이 열려버린 사례가 있어, 화면에 보이는 텍스트를 OCR로 먼저
    확인한 뒤에만 Enter를 누른다.

    OCR은 이모지를 못 읽고 글자를 오인식하기도 해서(예: "블"→"巨") 정확한
    부분 문자열 일치 대신 공백·기호 제거 후 유사도 기반으로 비교한다.
    """
    import difflib

    from kakaotalk_rpa.platform.win.ocr import invalidate, ocr_lines_hwnd

    hwnd = find_main_hwnd(pid)
    if not hwnd:
        return False
    invalidate(hwnd)
    norm_lines = [
        _ocr_normalize_for_match(line)
        for line in ocr_lines_hwnd(hwnd)
        if line.strip()
    ]
    norm_lines = [nl for nl in norm_lines if nl]

    for q in queries:
        nq = _ocr_normalize_for_match(q)
        if not nq:
            continue
        for nl in norm_lines:
            if nq in nl or nl in nq:
                return True
            if difflib.SequenceMatcher(None, nq, nl).ratio() >= 0.6:
                return True
    return False


def find_rooms_matching(pid: int, query: str) -> List[Tuple[int, str]]:
    """Win32 EVA 텍스트에서 검색어와 맞는 방 (필터 입력 후·열린 창)."""
    from kakaotalk_rpa.search import _query_match

    found: List[Tuple[int, str]] = []
    seen: set[str] = set()
    for hwnd, text in iter_win32_room_labels(pid):
        if text in seen:
            continue
        if _query_match(text, query):
            seen.add(text)
            found.append((hwnd, text))
    return found


def probe_filter_search(pid: int, query: str) -> dict:
    """2단계 점검: 필터 입력 → Win32/UIA에서 방 이름 탐지."""
    from kakaotalk_rpa.ax import app_root, collect_text_nodes, iter_static_text_values
    from kakaotalk_rpa.search import _input_query_for_search, _query_match

    input_q = _input_query_for_search(query)
    fill_chat_filter(pid, input_q)

    win32 = find_rooms_matching(pid, query)
    uia: list[str] = []
    root = app_root(pid)
    for _, val in iter_static_text_values(root, max_depth=12):
        if _query_match(val, query) and val not in uia:
            uia.append(val)
    for val in collect_text_nodes(root, min_length=4):
        if _query_match(val, query) and val not in uia:
            uia.append(val)

    return {
        "input_query": input_q,
        "win32_matches": win32,
        "uia_matches": uia,
        "click_point": first_filtered_room_click_point(pid, find_chat_filter_edit(pid)),
    }


def open_room_via_chat_filter(pid: int, room_name: str) -> str:
    """
    채팅 필터로 방 찾기 → 더블클릭.
    1) UIA 방 이름 좌표  2) Win32 퍼지 HWND  3) ↓+Enter  4) 보정 좌표 더블클릭
    """
    from kakaotalk_rpa.ax import activate_app, click_at, element_center
    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.win.ax import HwndElement
    from kakaotalk_rpa.search import (
        _input_query_for_search,
        find_chat_window_title,
        list_chat_windows,
    )

    activate_app(pid)
    input_q = _input_query_for_search(room_name)
    field = fill_chat_filter(pid, input_q)
    time.sleep(0.35)

    queries = [room_name.strip()]
    if input_q not in queries:
        queries.append(input_q)

    def _opened(label: str) -> str:
        normalize_chat_window_for_room(pid, label)
        return label

    for q in queries:
        uia_hit = find_filtered_room_click_via_uia(pid, q)
        if uia_hit:
            cx, cy, matched = uia_hit
            cx, cy = _filtered_room_doubleclick_xy(field, cx, cy)
            click_at(cx, cy, clicks=2)
            time.sleep(0.5)
            if find_chat_window_title(pid, matched) or find_chat_window_title(pid, q):
                return _opened(matched)
            trace(f"방찾기_1단계_UIA좌표 매칭={matched!r} 클릭 후 제목검증 실패 (q={q!r})")
        else:
            trace(f"방찾기_1단계_UIA좌표 후보 없음 (q={q!r})")

    for q in queries:
        hwnd_match = find_best_room_hwnd(pid, q)
        if hwnd_match:
            hwnd, matched = hwnd_match
            el = HwndElement(
                hwnd=hwnd, _label=matched, _role="AXStaticText", _value=matched
            )
            center = element_center(el)
            if center:
                click_at(center[0], center[1], clicks=2)
                time.sleep(0.5)
                if find_chat_window_title(pid, matched) or find_chat_window_title(pid, q):
                    return _opened(matched)
                trace(f"방찾기_2단계_Win32hwnd 매칭={matched!r} 클릭 후 제목검증 실패 (q={q!r})")
        else:
            trace(f"방찾기_2단계_Win32hwnd 후보 없음 (q={q!r})")

    if _filtered_list_shows_target(pid, queries):
        _activate_filtered_list_row()
        _open_filtered_list_row_with_enter()
        for q in queries:
            title = find_chat_window_title(pid, q)
            if title:
                return _opened(title)
        trace(f"방찾기_3단계_방향키+Enter 목록엔 있었으나 열기 후 제목검증 실패 (queries={queries!r})")
    else:
        trace(f"방찾기_3단계_필터목록에서 대상 미발견 (queries={queries!r})")

    cx, cy = first_filtered_room_click_point(pid, field)
    click_at(cx, cy, clicks=2)
    time.sleep(0.5)
    for q in queries:
        title = find_chat_window_title(pid, q)
        if title:
            return _opened(title)

    open_titles = list_chat_windows(pid)
    trace(
        f"방찾기_4단계_보정좌표 더블클릭 후에도 제목검증 실패 — "
        f"현재 열린 채팅창 제목들={open_titles!r}"
    )
    raise AccessibilityError(f"채팅방을 찾지 못했습니다(이름 검증 실패): {room_name!r}")
