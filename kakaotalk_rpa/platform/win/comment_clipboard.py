"""Windows — 톡게시판 댓글 원문을 우클릭 메뉴(전체선택 → 복사)로 읽는다.

톡게시판(MoimPostWnd)은 접근성 트리에 내용을 전혀 내보내지 않지만
(2026-11-15 재실측: UIA Raw 뷰·ElementFromPoint·MSAA·WM_GETOBJECT 전부 빈 값),
댓글 본문을 우클릭하면 뜨는 `EVA_Menu`의 "전체선택" → "복사"로 그 댓글 하나의
텍스트가 클립보드에 한 글자도 틀리지 않고 들어온다(같은 날 실측, 여러 줄짜리
클립 URL 포함). OCR과 달리 URL이 정확하므로 링크 클릭·캐시 재구성이 필요 없다.

메뉴는 댓글 본문 위에서만 뜬다(닉네임·시간·댓글 사이 빈칸·투표 영역·
"이전 댓글 보기" 줄에서는 안 뜸) — 그래서 본문 열을 위에서 아래로 일정
간격으로 우클릭해 보는 것만으로 화면 캡처 없이 댓글 위치를 찾을 수 있다.
"""

from __future__ import annotations

import ctypes
import re
import time
from typing import Collection, List, Optional

import win32clipboard
import win32con
import win32gui

from kakaotalk_rpa.url_extractor import extract_urls

_user32 = ctypes.windll.user32
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_C = 0x43

_MENU_CLASS = "EVA_Menu"
_POST_WINDOW_TEXT = "MoimPostWnd"
# 메뉴 창(실측 157x56px) 안에서 두 항목의 세로 위치 비율 — 위가 "복사", 아래가 "전체선택".
_COPY_ITEM_Y = 0.27
_SELECT_ALL_ITEM_Y = 0.73
_MENU_ITEM_X = 40

# 댓글이 없는 자리에서는 메뉴를 기다리다 포기한다 — 화면당 수십 번 빗나가므로
# 이 대기 시간이 곧 훑기 속도다. 처음에는 넉넉히(MAX) 기다리고, 메뉴가 실제로
# 뜨는 데 걸린 시간(실측 23~28ms)을 몇 번 재고 나면 그 2배로 줄인다 — PC가
# 느리면 알아서 길어진다.
_MENU_APPEAR_TIMEOUT_MAX = 0.12
_MENU_APPEAR_TIMEOUT_MIN = 0.05
_appear_latencies: list[float] = []
_MENU_REOPEN_TIMEOUT = 0.8
_MENU_CLOSE_TIMEOUT = 0.5
_COPY_TIMEOUT = 0.6

_PROBE_STEP_PX = 12  # 본문 한 줄(약 15px)보다 촘촘하게
_LINE_STEP_PX = 15
# 본문과 본문 사이에는 닉네임·시간 줄이 끼어 있다 — 두 방에서 잰 간격은 60px
# 초과 72px 미만. 본문을 벗어난 첫 빈 자리(본문 끝에서 15px 이내)에서 이만큼
# 건너뛰면 대개 바로 위 댓글의 마지막 줄 근처에 닿고, 한 줄짜리 본문을
# 지나치지도 않는다(15 + 57 = 72 < 60 + 15).
_HEADER_SKIP_PX = 57

_CLIP_MARK = "__kakaotalk_rpa_clip_mark__"
# "45 1 …", "12-1 …", "43.   1 …"(실측) 형태의 맨 앞 순번
_LEADING_SEQ_RE = re.compile(r"^\s*(\d{1,4})(?:-\d{1,2})?\.?(?=\s|$)")


def parse_comment(text: str) -> tuple[Optional[int], List[str]]:
    """복사한 댓글 원문 → (맨 앞 순번 또는 None, URL 목록)."""
    seq: Optional[int] = None
    m = _LEADING_SEQ_RE.match(text or "")
    if m:
        n = int(m.group(1))
        if 1 <= n <= 9999:
            seq = n
    return seq, extract_urls(text or "")


def _clip_get() -> Optional[str]:
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
        except Exception:
            time.sleep(0.03)
            continue
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            return None
        finally:
            win32clipboard.CloseClipboard()
    return None


def _clip_set(text: Optional[str]) -> None:
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
        except Exception:
            time.sleep(0.03)
            continue
        try:
            win32clipboard.EmptyClipboard()
            if text is not None:
                win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return


def _mouse_click(x: int, y: int, *, right: bool = False) -> None:
    _user32.SetCursorPos(int(x), int(y))
    time.sleep(0.01)
    down, up = (
        (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP)
        if right
        else (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP)
    )
    _user32.mouse_event(down, 0, 0, 0, 0)
    _user32.mouse_event(up, 0, 0, 0, 0)


def _menu_rect() -> Optional[tuple[int, int, int, int]]:
    found: list[tuple[int, int, int, int]] = []

    def cb(hwnd: int, _: object) -> bool:
        try:
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == _MENU_CLASS:
                found.append(win32gui.GetWindowRect(hwnd))
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return found[0] if found else None


def _wait_menu(timeout: float) -> Optional[tuple[int, int, int, int]]:
    deadline = time.monotonic() + timeout
    while True:
        rect = _menu_rect()
        if rect or time.monotonic() >= deadline:
            return rect
        time.sleep(0.01)


def _appear_timeout() -> float:
    if len(_appear_latencies) < 3:
        return _MENU_APPEAR_TIMEOUT_MAX
    return min(
        _MENU_APPEAR_TIMEOUT_MAX,
        max(_MENU_APPEAR_TIMEOUT_MIN, 2.0 * max(_appear_latencies)),
    )


def _press_ctrl_c() -> None:
    _user32.keybd_event(_VK_CONTROL, 0, 0, 0)
    _user32.keybd_event(_VK_C, 0, 0, 0)
    time.sleep(0.02)
    _user32.keybd_event(_VK_C, 0, _KEYEVENTF_KEYUP, 0)
    _user32.keybd_event(_VK_CONTROL, 0, _KEYEVENTF_KEYUP, 0)


def _wait_clipboard(timeout: float) -> Optional[str]:
    """클립보드가 표식(_CLIP_MARK)에서 바뀌면 그 값, 시간 안에 안 바뀌면 None."""
    deadline = time.monotonic() + timeout
    while True:
        text = _clip_get()
        if text != _CLIP_MARK:
            return (text or "").strip()
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.005)


def _wait_menu_closed(timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while _menu_rect() and time.monotonic() < deadline:
        time.sleep(0.01)


def _click_menu_item(rect: tuple[int, int, int, int], y_ratio: float) -> None:
    left, top, _right, bottom = rect
    _mouse_click(left + _MENU_ITEM_X, int(top + (bottom - top) * y_ratio))
    _wait_menu_closed(_MENU_CLOSE_TIMEOUT)


def _is_post_window_at(x: int, y: int) -> bool:
    """(x, y)에 실제로 보이는 창이 투표 상세(MoimPostWnd)일 때만 True.

    다른 창이 톡게시판을 가리고 있거나 댓글 입력창(RichEdit) 위라면 우클릭하지
    않는다 — 엉뚱한 창에 우클릭 메뉴를 띄워 두는 사고를 막는다.
    """
    try:
        hwnd = win32gui.WindowFromPoint((int(x), int(y)))
        return bool(hwnd) and win32gui.GetWindowText(hwnd) == _POST_WINDOW_TEXT
    except Exception:
        return False


_late_texts: List[str] = []


def _select_all_and_copy(menu: tuple[int, int, int, int]) -> Optional[str]:
    """열려 있는 메뉴에서 "전체선택"을 누르고 Ctrl+C. 복사가 안 되면 None."""
    _clip_set(_CLIP_MARK)
    _click_menu_item(menu, _SELECT_ALL_ITEM_Y)
    _press_ctrl_c()
    return _wait_clipboard(0.15)


def copy_comment_at(x: int, y: int) -> Optional[str]:
    """
    (x, y)의 댓글 원문. 그 자리에 댓글 본문이 없으면(메뉴가 안 뜨면) None,
    본문은 있는데 복사에 실패하면 "".
    클립보드를 덮어쓴다 — 보존은 호출부(`scan_comments_in_view`)가 한다.

    메뉴에서 "전체선택"을 누른 뒤 복사는 Ctrl+C로 한다(메뉴를 한 번만 여니
    댓글당 약 230ms → 150ms, 2026-11-15 실측). Ctrl+C가 안 먹히면 메뉴를 다시
    열어 "복사"를 누른다. Ctrl+A는 쓰지 않는다 — 선택이 풀려 아무것도 복사되지
    않았다(같은 날 실측).
    """
    late = _menu_rect()
    if late:
        # 직전 자리에서 대기 시간을 넘겨 뒤늦게 뜬 메뉴 — 그 댓글을 놓치지 않게
        # 여기서 읽어 두고(`scan_comments_in_view`가 가져간다), 대기 시간도
        # 다시 늘린다.
        _appear_latencies.append(_MENU_APPEAR_TIMEOUT_MAX)
        late_text = _select_all_and_copy(late)
        if late_text:
            _late_texts.append(late_text)

    _mouse_click(x, y, right=True)
    t0 = time.monotonic()
    menu = _wait_menu(_appear_timeout())
    if not menu:
        return None
    if len(_appear_latencies) < 20:
        _appear_latencies.append(time.monotonic() - t0)
    text = _select_all_and_copy(menu)
    if text is not None:
        return text

    _mouse_click(x, y, right=True)
    menu = _wait_menu(_MENU_REOPEN_TIMEOUT)
    if not menu:
        return ""
    _click_menu_item(menu, _COPY_ITEM_Y)
    return _wait_clipboard(_COPY_TIMEOUT) or ""


def scan_comments_in_view(
    panel_hwnd: int,
    *,
    known: Collection[str] = (),
    stop_after_known: int = 2,
) -> List[str]:
    """
    지금 화면에 보이는 댓글들의 원문(위 → 아래 순, 중복 제거).

    화면은 아래에서 위로 훑는다 — 아래로 스크롤하며 수집하므로 새 댓글은 항상
    화면 아래쪽에 있다. 이미 읽은 댓글(`known`)이 `stop_after_known`개 연속으로
    나오면 그 위는 전부 읽은 구간이므로 거기서 멈춘다(2026-11-15 실측: 화면이
    안 바뀐 걸 확인하는 데만 매번 7초씩 다시 복사하고 있었음).
    """
    try:
        left, top, right, bottom = win32gui.GetWindowRect(panel_hwnd)
    except Exception:
        return []
    x = left + int((right - left) * 0.45)
    saved = _clip_get()
    out: List[str] = []
    seen: set[str] = set()
    in_comment = False
    known_run = 0
    y = bottom - 6
    try:
        while y > top + 4:
            text = copy_comment_at(x, y) if _is_post_window_at(x, y) else None
            while _late_texts:
                late_text = _late_texts.pop(0)
                if late_text not in seen:
                    seen.add(late_text)
                    out.append(late_text)
            if text is None:
                y -= _HEADER_SKIP_PX if in_comment else _PROBE_STEP_PX
                in_comment = False
                continue
            in_comment = True
            first_hit = text not in seen
            if text and first_hit:
                seen.add(text)
                out.append(text)
                known_run = known_run + 1 if text in known else 0
                if known_run >= stop_after_known:
                    break
            # 방금 처음 읽은 본문은 적어도 (줄 수 × 한 줄 높이)만큼 이어지므로 그
            # 안을 줄마다 다시 복사하지 않고 첫 줄 근처로 건너뛴다. 같은 댓글을
            # 또 만났을 때는 한 줄씩만 올라간다 — 또 크게 뛰면 본문을 한참
            # 벗어나 바로 위의 한 줄짜리 댓글을 지나칠 수 있다.
            y -= _LINE_STEP_PX * (max(1, text.count("\n")) if first_hit else 1)
        late = _menu_rect()
        if late:  # 마지막 자리에서 뒤늦게 뜬 메뉴를 열어둔 채 끝내지 않는다
            late_text = _select_all_and_copy(late)
            if late_text and late_text not in seen:
                out.append(late_text)
    finally:
        _clip_set(saved)
    out.reverse()
    return out
