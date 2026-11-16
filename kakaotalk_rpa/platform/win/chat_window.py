"""Windows — 채팅방 별도 창 (EVA_Window_Dblclk) 탐색·포커스·헤더 메뉴."""

from __future__ import annotations

import time
from typing import Optional, Tuple

import win32con
import win32gui

from kakaotalk_rpa.platform.win.ax import HwndElement
from kakaotalk_rpa.platform.win.layout import (
    DEFAULT_HEADER_MENU_OFFSET,
    POINT_CHAT_HEADER_MENU,
    get_top_right_point,
    screen_point_top_right,
)
from kakaotalk_rpa.platform.win.win32_ui import _get_text, iter_win32_room_labels


def find_chat_hwnd(pid: int, room_name: str) -> Optional[int]:
    needle = room_name.strip()
    matches: list[int] = []
    for hwnd, text in iter_win32_room_labels(pid):
        if text.strip() != needle:
            continue
        if win32gui.GetClassName(hwnd) != "EVA_Window_Dblclk":
            continue
        if win32gui.IsWindowVisible(hwnd):
            matches.append(hwnd)
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    try:
        fg = win32gui.GetForegroundWindow()
        if fg in matches:
            return fg
    except Exception:
        pass

    def _right_edge(hwnd: int) -> int:
        try:
            return win32gui.GetWindowRect(hwnd)[2]
        except Exception:
            return 0

    matches.sort(key=_right_edge, reverse=True)
    return matches[0]


def find_chat_hwnd_fuzzy(pid: int, room_query: str) -> Optional[int]:
    """정확한 방 이름 → 검색어 부분 일치 → 우측 채팅창 순으로 HWND 탐색."""
    needle = room_query.strip()
    if not needle:
        return None

    hwnd = find_chat_hwnd(pid, needle)
    if hwnd:
        return hwnd

    from kakaotalk_rpa.search import find_chat_window_title

    resolved = find_chat_window_title(pid, needle)
    if resolved:
        hwnd = find_chat_hwnd(pid, resolved)
        if hwnd:
            return hwnd

    matches: list[tuple[int, int]] = []
    for h, text in iter_win32_room_labels(pid):
        if win32gui.GetClassName(h) != "EVA_Window_Dblclk":
            continue
        if not win32gui.IsWindowVisible(h):
            continue
        # 이름 검증: 라벨에 검색어가 부분 포함될 때만 후보로 인정
        if needle not in text.strip():
            continue
        try:
            right = win32gui.GetWindowRect(h)[2]
        except Exception:
            continue
        matches.append((right, h))
    if not matches:
        return None
    matches.sort(key=lambda x: -x[0])
    return matches[0][1]


def find_chat_window_element(
    pid: int, room_name: str
) -> Tuple[Optional[HwndElement], Optional[str]]:
    hwnd = find_chat_hwnd(pid, room_name)
    if not hwnd:
        return None, None
    title = _get_text(hwnd) or room_name.strip()
    return (
        HwndElement(hwnd=hwnd, _label=title, _role="AXWindow", _value=title),
        title,
    )


def chat_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    return win32gui.GetWindowRect(hwnd)


def find_open_chat_rect(pid: int) -> Optional[tuple[int, int, int, int]]:
    """열린 채팅방 창 rect (메인 '카카오톡' 제외)."""
    best: Optional[tuple[int, tuple[int, int, int, int]]] = None
    for hwnd, text in iter_win32_room_labels(pid):
        if text.strip() == "카카오톡":
            continue
        if win32gui.GetClassName(hwnd) != "EVA_Window_Dblclk":
            continue
        if not win32gui.IsWindowVisible(hwnd):
            continue
        try:
            rect = win32gui.GetWindowRect(hwnd)
        except Exception:
            continue
        area = (rect[2] - rect[0]) * (rect[3] - rect[1])
        if best is None or area > best[0]:
            best = (area, rect)
    return best[1] if best else None


def _root_hwnd(hwnd: int) -> int:
    try:
        return win32gui.GetAncestor(hwnd, win32con.GA_ROOT)
    except Exception:
        return hwnd


def is_chat_window_focused(chat_hwnd: int) -> bool:
    """전경 창이 채팅방 창(또는 그 자식)인지."""
    try:
        fg = win32gui.GetForegroundWindow()
    except Exception:
        return False
    if not fg:
        return False
    return _root_hwnd(fg) == _root_hwnd(chat_hwnd)


def foreground_window_title() -> str:
    """현재 전경(포커스) 창 제목."""
    try:
        fg = win32gui.GetForegroundWindow()
        return _get_text(fg) if fg else ""
    except Exception:
        return ""


def _force_foreground(hwnd: int) -> None:
    """SetForegroundWindow + 스레드 입력 연결 (메인 창이 잡고 있을 때)."""
    import ctypes
    import win32process

    try:
        if win32gui.GetForegroundWindow() == hwnd:
            return
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        win32gui.BringWindowToTop(hwnd)
    except Exception:
        pass

    try:
        fg = win32gui.GetForegroundWindow()
        fg_tid, _ = win32process.GetWindowThreadProcessId(fg)
        target_tid, _ = win32process.GetWindowThreadProcessId(hwnd)
        if fg_tid != target_tid:
            ctypes.windll.user32.AttachThreadInput(fg_tid, target_tid, True)
            try:
                win32gui.SetForegroundWindow(hwnd)
            finally:
                ctypes.windll.user32.AttachThreadInput(fg_tid, target_tid, False)
        else:
            win32gui.SetForegroundWindow(hwnd)
    except Exception:
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass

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


def ensure_chat_window_focused(
    pid: int,
    chat_hwnd: int,
    *,
    room_name: str | None = None,
    max_attempts: int = 5,
    reposition: bool = True,
) -> bool:
    """
    채팅방 창에 포커스가 올 때까지 시도.
    reposition=False 이면 창 위치·크기는 건드리지 않음 (톡게시판 기본 레이아웃 유지).
    """
    from kakaotalk_rpa.ax import click_at

    if reposition:
        from kakaotalk_rpa.platform.win.win32_ui import normalize_chat_window

        normalize_chat_window(chat_hwnd)
    else:
        win32gui.ShowWindow(chat_hwnd, win32con.SW_RESTORE)

    for _ in range(max_attempts):
        _force_foreground(chat_hwnd)
        time.sleep(0.12)
        if is_chat_window_focused(chat_hwnd):
            return True
        l, t, r, b = chat_window_rect(chat_hwnd)
        w = max(1, r - l)
        # 헤더(방 이름) 영역 — 삼선 메뉴·메인 창과 겹치지 않는 쪽
        click_at(l + w * 0.35, t + 28)
        time.sleep(0.15)

    return is_chat_window_focused(chat_hwnd)


def focus_chat_window_win(pid: int, chat_root: HwndElement, room_name: str) -> None:
    from kakaotalk_rpa.platform.win.win32_ui import normalize_chat_window

    hwnd = chat_root.hwnd
    normalize_chat_window(hwnd)
    ensure_chat_window_focused(pid, hwnd, room_name=room_name)


def resolve_header_menu_pos(
    chat_rect: tuple[int, int, int, int],
) -> tuple[float, float, str]:
    """채팅창 우상단 기준 삼선 메뉴 클릭 좌표."""
    pt = screen_point_top_right(POINT_CHAT_HEADER_MENU, chat_rect)
    if pt:
        return pt[0], pt[1], "calibrated_top_right"
    x, y = DEFAULT_HEADER_MENU_OFFSET.to_screen(chat_rect)
    return x, y, "default_top_right"


def click_chat_header_menu(chat_root: HwndElement) -> dict:
    """채팅창 우상단 삼선(메뉴) 클릭."""
    from kakaotalk_rpa.ax import click_at, find_kakaotalk_pid

    hwnd = chat_root.hwnd
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError(f"채팅창 HWND 무효: {hwnd}")
    pid = find_kakaotalk_pid()
    room_name = (chat_root._label or "").strip() or None
    focused = ensure_chat_window_focused(pid, hwnd, room_name=room_name)
    if not focused:
        fg_title = foreground_window_title()
        raise RuntimeError(
            f"채팅창 포커스 실패 (전경 창: {fg_title!r}). "
            "메인 창이 활성화된 상태에서는 메뉴 클릭이 빗나갈 수 있습니다."
        )
    rect = chat_window_rect(hwnd)
    hx, hy, source = resolve_header_menu_pos(rect)
    click_at(hx, hy)
    return {
        "method": f"win_{source}",
        "channel": "mouse",
        "label": "메뉴",
        "pos": (hx, hy),
        "focused": True,
        "foreground": foreground_window_title(),
    }


def ensure_room_open_for_calibration(pid: int, room_name: str) -> tuple[int, tuple[int, int, int, int]]:
    """보정용: 방이 열려 있지 않으면 연 뒤 (hwnd, rect) 반환."""
    from kakaotalk_rpa.room_finder import open_room

    hwnd = find_chat_hwnd(pid, room_name)
    if not hwnd:
        open_room(pid, room_name, expected_name=room_name, click=True)
        time.sleep(0.8)
        hwnd = find_chat_hwnd(pid, room_name)
    if not hwnd:
        raise RuntimeError(f"채팅방 창을 찾지 못함: {room_name!r}")
    from kakaotalk_rpa.platform.win.win32_ui import normalize_chat_window

    normalize_chat_window(hwnd)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.2)
    return hwnd, chat_window_rect(hwnd)


def list_open_chat_window_titles(pid: int) -> list[str]:
    """
    지금 열려 있는 대화창·톡게시판 창의 제목들(메인 "카카오톡" 창과 제목 없는
    보조 창은 제외). 자동 실행을 시작하기 전에 닫혀 있어야 하는 창들이다 —
    열려 있으면 방 검색용 키 입력이 그 창으로 들어갈 수 있다.
    """
    import win32process

    titles: list[str] = []

    def cb(hwnd: int, _: object) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            if win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
                return True
            if win32gui.GetClassName(hwnd) != "EVA_Window_Dblclk":
                return True
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if title and title != "카카오톡":
                titles.append(title)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return titles
