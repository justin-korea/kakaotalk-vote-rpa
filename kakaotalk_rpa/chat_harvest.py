"""채팅창 열기·투표 카드·이전 댓글 로드·URL 수집."""

from __future__ import annotations

import difflib
import json
import re
import time
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

from kakaotalk_rpa.ax import (
    _ax_get,
    _ax_str,
    activate_app,
    app_root,
    click,
    click_at,
    element_center,
    find_all,
    find_clickable_ancestor,
    find_scroll_container,
    iter_static_text_values,
    mouse_scroll_at,
    move_mouse,
    press_shortcut,
    read_node,
    scroll_down,
)
from kakaotalk_rpa.room_finder import click_room_via_search_now
from kakaotalk_rpa.room_registry import VoteSettings
from kakaotalk_rpa.search import _ensure_chat_tab, find_chat_window_title
from kakaotalk_rpa.platform.keys import (
    ESCAPE_KEY,
    KEY_DOWN,
    KEY_LEFT,
    KEY_RETURN,
    KEY_RIGHT,
    KEY_UP,
)
from kakaotalk_rpa.url_extractor import extract_urls_from_texts

SKIP_URL_PARTS = (
    "cloudfront.net/contract/track",
    "d3i7y4ugnppb9p.cloudfront.net",
)

# 투표 카드로 보이는 기본 힌트 (패턴 미지정 시 최근 1개 선정용)
VOTE_CARD_HINTS = ("투표", "공감&투표", "공감")

PREV_COMMENT_LABEL = "이전 댓글 보기"
SEQ_ONLY = re.compile(r"^\d{1,4}$")
MAX_PREV_COMMENT_CLICKS = 30

# 단계 대기(초) — 짧게 유지
WAIT_MENU = 0.08
WAIT_KEY = 0.03
WAIT_TALKBOARD = 0.4
WAIT_TAB = 0.35
WAIT_VOTE_OPEN = 0.45
WAIT_PREV_COMMENT = 0.6
WAIT_AFTER_ESC = 0.35
WAIT_ROOM = 0.55
# 투표 목록 네트워크 로딩 — 안 보이면 탭 좌우 이동으로 재요청
# 2026-07-06: 이 대기가 다른 대기(ensure_talkboard_vote_tab_win 등)와 겹쳐
# 톡게시판 진입~투표 상세 진입까지 2분 가까이 걸리는 문제가 있어(사용자 지적)
# 값을 줄임 — 기존 2.5초 × 최대 2회 새로고침(총 7.5초)에서 축소.
WAIT_VOTE_LIST_SEC = 1.5
VOTE_LIST_REFRESH_MAX = 1

# 톡게시판 상단 탭: 창 너비는 달라도 상단 높이는 일정 (캡처 기준)
# 탭 순서: 공지(1) 일정(2) 투표(3) 퀴즈(4) → x = pos + width * 2.5/4
# 캡처·성공 로그 기준: 패널 상단에서 탭 행까지 (제목 아래)
VOTE_TAB_Y_FROM_TOP = 72.0
VOTE_TAB_X_FRACTION = 2.5 / 4.0

# 사용자가 마우스로 지정한 투표 탭 (패널 상대 좌표, calibrate_vote_tab.py)
VOTE_TAB_POS_FILE = Path("vote_tab_pos.json")

# open_talkboard_vote_tab 이후 투표 탭·목록 클릭에 사용할 채팅창 HWND
_session_chat_hwnd: Optional[int] = None


def _set_session_chat_hwnd(hwnd: Optional[int]) -> None:
    global _session_chat_hwnd
    _session_chat_hwnd = hwnd


def _chat_hwnd_for_panel(panel_hwnd: int) -> Optional[int]:
    import win32gui

    hwnd = panel_hwnd
    for _ in range(8):
        try:
            parent = win32gui.GetParent(hwnd)
        except Exception:
            break
        if not parent:
            break
        try:
            if win32gui.GetClassName(parent) == "EVA_Window_Dblclk":
                return parent
        except Exception:
            pass
        hwnd = parent
    return None

# 수행 방식 (트래킹 로그용)
CHANNEL_AX = "ax"  # Accessibility로 UI 트리/속성 조회·AXPress
CHANNEL_MOUSE = "mouse"  # 화면 좌표 마우스 이동·클릭·휠
CHANNEL_AX_MOUSE = "ax+mouse"  # AX로 위치 파악 후 마우스 클릭
CHANNEL_APPLESCRIPT = "applescript"  # System Events
CHANNEL_KEYBOARD = "keyboard"  # 키보드(Esc 등)
CHANNEL_LOGIC = "logic"  # 설정·패턴 매칭 등 순수 로직

CHANNEL_LABELS = {
    CHANNEL_AX: "AX(카카오톡 UI 내부정보)",
    CHANNEL_MOUSE: "마우스(화면 커서)",
    CHANNEL_AX_MOUSE: "AX조회+마우스클릭",
    CHANNEL_APPLESCRIPT: "AppleScript(시스템 이벤트)",
    CHANNEL_KEYBOARD: "키보드",
    CHANNEL_LOGIC: "내부로직",
}


class StepLog:
    """단계별 성공/실패·수행방식 트래킹."""

    def __init__(self) -> None:
        self.entries: List[dict] = []

    def add(
        self,
        name: str,
        ok: bool,
        channel: str,
        detail: str = "",
        **extra: Any,
    ) -> dict:
        from kakaotalk_rpa.console import elapsed_sec

        # 프로세스 시작 후 경과 초를 함께 남긴다 — 어느 단계가 실제로 얼마나
        # 걸렸는지 사용자가 로그만 보고 바로 분석할 수 있게(2026-07-06 사용자
        # 요청). 여러 StepLog 인스턴스가 병합(extend)돼도 기준 시계가 하나라
        # 전체 타임라인에서 비교 가능하다.
        elapsed = elapsed_sec()
        entry: dict = {
            "step": name,
            "ok": ok,
            "channel": channel,
            "channel_label": CHANNEL_LABELS.get(channel, channel),
            "detail": detail,
            "elapsed_sec": round(elapsed, 3),
        }
        if extra:
            entry.update(extra)
        self.entries.append(entry)
        mark = "OK" if ok else "FAIL"
        print(
            f"[단계 +{elapsed:7.3f}s] {mark} | {entry['channel_label']} | {name}"
            + (f" | {detail}" if detail else ""),
            flush=True,
        )
        return entry

    def extend(self, other: "StepLog") -> None:
        for e in other.entries:
            self.entries.append(e)
            mark = "OK" if e.get("ok") else "FAIL"
            print(
                f"[단계] {mark} | {e.get('channel_label', e.get('channel'))} | {e.get('step')}"
                + (f" | {e.get('detail')}" if e.get("detail") else ""),
                flush=True,
            )


def _channel_from_click_method(method: str) -> str:
    """click/menu method 문자열 → channel."""
    m = (method or "").lower()
    if "applescript" in m:
        return CHANNEL_APPLESCRIPT
    if m.startswith("coord"):
        return CHANNEL_MOUSE
    # AXPress만 (마우스 좌표 이동 없음)
    if m in ("ax_label", "ax_tab_index", "ax_tab_label", "ax_press", "ax_menuitem"):
        return CHANNEL_AX
    # AX로 요소/좌표 파악 후 click_at
    if m in ("ax_menu", "ax_label_click", "ax_tab_index_click", "ax_tab_label_click", "ax_menuitem_mouse"):
        return CHANNEL_AX_MOUSE
    return CHANNEL_AX_MOUSE


def _main_window(root: Any) -> Optional[Any]:
    for ch in (_ax_get(root, "AXChildren") or []):
        if read_node(ch).role == "AXWindow":
            return ch
    return None


def find_chat_root(pid: int, room_name: str) -> Tuple[Optional[Any], str, Optional[str]]:
    """방 이름과 창 title 이 정확히 일치하는 채팅창만 반환."""
    from kakaotalk_rpa.platform.loader import current_platform

    needle = room_name.strip()
    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.chat_window import find_chat_window_element

        el, title = find_chat_window_element(pid, room_name)
        if el and title and _room_name_matches(title, room_name):
            return el, "window", title
        return None, "none", None

    for ch in (_ax_get(app_root(pid), "AXChildren") or []):
        node = read_node(ch)
        if node.role != "AXWindow" or not node.title or node.title == "카카오톡":
            continue
        if node.title.strip() == needle:
            return ch, "window", node.title
    return None, "none", None


def _room_name_matches(title: Optional[str], room_name: str) -> bool:
    """창 title 과 등록/검색 방 이름 일치 (정확 또는 검색어 부분 일치)."""
    if not title:
        return False
    from kakaotalk_rpa.search import _query_match

    t = title.strip()
    q = room_name.strip()
    if t == q:
        return True
    return _query_match(t, q)


def _focus_chat_window(pid: int, chat_root: Any, room_name: str) -> None:
    """해당 채팅창에 포커스 (↓/Enter 가 채팅 목록으로 가지 않게)."""
    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    if current_platform() == "win" and isinstance(chat_root, HwndElement):
        from kakaotalk_rpa.platform.win.chat_window import focus_chat_window_win

        focus_chat_window_win(pid, chat_root, room_name)
        return

    activate_app(pid)
    # 창 헤더의 방 이름 텍스트 중심만 클릭 (임의 오프셋 금지)
    for role, blob, center, el in _iter_ax(chat_root, max_depth=5, limit=200):
        if role == "AXStaticText" and blob.strip() == room_name.strip() and center:
            click_at(center[0], center[1])
            time.sleep(0.1)
            return
    # fallback: 창 정중앙 (창 밖을 찍지 않음)
    center = element_center(chat_root)
    if center:
        click_at(center[0], center[1])
        time.sleep(0.1)


def focus_main_chat_list(pid: int) -> None:
    from kakaotalk_rpa.platform.loader import current_platform

    activate_app(pid)

    # 검색창을 Esc로 닫는 방식(이슈 110)이 카카오톡 크래시의 직접 방아쇠로
    # 확인됨(이슈 117/118) — 대신 Ctrl+F로 검색창에 포커스를 이동한 뒤
    # Ctrl+H(한 글자 지우기)로 남은 검색어만 지운다(이슈 119).
    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import clear_chat_list_search_text

        clear_chat_list_search_text(pid)

    _ensure_chat_tab(app_root(pid))
    time.sleep(0.2)


def _win_normalize_chat_room(pid: int, room_name: str) -> None:
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return
    from kakaotalk_rpa.platform.win.win32_ui import normalize_chat_window_for_room

    normalize_chat_window_for_room(pid, room_name)


def open_room_window(
    pid: int, room_name: str, *, pause_sec: float = WAIT_ROOM
) -> Tuple[Optional[Any], str, Optional[str]]:
    """
    등록된 방 이름과 title 이 정확히 같은 채팅창만 사용.
    채팅 목록을 훑어 클릭하는 경로는 쓰지 않는다 — 실측에서 방마다 약 13초를
    쓰고 전부 실패한 뒤 검색으로 열렸다.
    """
    # 1) 이미 해당 방 창이 열려 있으면 검색 없이 포커스만
    root, scope, title = find_chat_root(pid, room_name)
    if scope == "window" and _room_name_matches(title, room_name):
        _focus_chat_window(pid, root, room_name)
        _win_normalize_chat_room(pid, room_name)
        return root, scope, title

    from kakaotalk_rpa.console import trace

    activate_app(pid)
    _ensure_chat_tab(app_root(pid))
    matched = click_room_via_search_now(pid, room_name)
    trace(f"방열기_검색클릭 matched={matched!r}")

    time.sleep(pause_sec)
    root, scope, title = find_chat_root(pid, room_name)
    trace(f"방열기_1차검증 scope={scope!r} title={title!r}")
    if scope != "window" or not _room_name_matches(title, room_name):
        matched = click_room_via_search_now(pid, room_name)
        trace(f"방열기_재시도_검색클릭 matched={matched!r}")
        time.sleep(pause_sec)
        root, scope, title = find_chat_root(pid, room_name)
        trace(f"방열기_2차검증 scope={scope!r} title={title!r}")

    if scope != "window" or not _room_name_matches(title, room_name):
        raise RuntimeError(
            f"잘못된 방 열림: 기대={room_name!r} 실제={title!r} "
            "— 카카오톡에서 방 이름이 실제로 바뀌었을 수 있습니다. "
            "채팅방 목록에서 이 방의 실제 제목을 확인하고 rooms.json의 "
            "name과 정확히 일치하는지 확인하세요."
        )

    _focus_chat_window(pid, root, room_name)
    _win_normalize_chat_room(pid, room_name)
    return root, scope, title


def _iter_ax(
    root: Any, *, max_depth: int = 6, limit: int = 600
) -> List[tuple[str, str, Optional[tuple[float, float]], Any]]:
    """경량 AX 순회 (role, blob, center, element)."""
    out: List[tuple[str, str, Optional[tuple[float, float]], Any]] = []
    stack: List[tuple[Any, int]] = [(root, 0)]
    n = 0
    while stack:
        el, depth = stack.pop()
        n += 1
        if n > limit:
            break
        role = _ax_str(_ax_get(el, "AXRole")) or ""
        blob = " ".join(
            filter(
                None,
                [
                    _ax_str(_ax_get(el, "AXTitle")),
                    _ax_str(_ax_get(el, "AXDescription")),
                    _ax_str(_ax_get(el, "AXValue")),
                ],
            )
        ).strip()
        out.append((role, blob, element_center(el), el))
        if depth < max_depth:
            for ch in list(_ax_get(el, "AXChildren") or [])[:25]:
                stack.append((ch, depth + 1))
    return out


def _all_windows(pid: int) -> List[Any]:
    return [
        ch
        for ch in (_ax_get(app_root(pid), "AXChildren") or [])
        if read_node(ch).role == "AXWindow"
    ]


def _app_roots(pid: int) -> List[Any]:
    """창 + 메뉴/팝오버(앱 루트 직계)까지 탐색."""
    root = app_root(pid)
    roots: List[Any] = [root]
    for ch in (_ax_get(root, "AXChildren") or []):
        role = read_node(ch).role
        if role in ("AXWindow", "AXMenu", "AXMenuBar", "AXPopover", "AXGroup"):
            roots.append(ch)
    return roots


def _close_talkboard_if_open(
    pid: int,
    chat_root: Any,
    room_name: str,
    *,
    chat_hwnd: Optional[int] = None,
) -> dict:
    """열린 톡게시판(상세·투표탭 포함)을 닫고 채팅 본문 상태로 복귀."""
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return {"was_open": False, "closed": True, "method": "skip"}

    from kakaotalk_rpa.platform.win.talkboard import (
        find_talkboard_panel,
        is_talkboard_open,
        vote_detail_open_win,
    )
    from kakaotalk_rpa.platform.win.ax import HwndElement
    import win32gui

    resolved_chat = chat_hwnd or getattr(chat_root, "hwnd", None) or _session_chat_hwnd
    if not is_talkboard_open(pid, chat_hwnd=resolved_chat):
        return {"was_open": False, "closed": True, "method": "none"}

    # 직전 단계(메뉴 진입 등)의 애니메이션/창 전환이 아직 끝나지 않은 상태에서
    # 바로 포커스 전환 + Esc 연타를 보내면 카카오톡 클라이언트가 불안정해져
    # 프로세스가 죽었다 재시작되는 사례를 실측으로 반복 확인했다(2026-07-06,
    # 4회 재현 — 타이밍을 늘려도 재현됨). Esc 연타 자체가 원인으로 보여,
    # 마우스로 메뉴에서 "톡게시판"을 한 번 클릭해 토글 닫는 방식을 우선 사용하고,
    # Esc는 그 방식이 실패했을 때만 최소 횟수로 보조 수단으로만 쓴다.
    time.sleep(0.4)
    _focus_chat_window(pid, chat_root, room_name)

    try:
        menu_info = _click_header_menu(chat_root)
        menu_pos = tuple(menu_info["pos"])
        time.sleep(WAIT_MENU)
        toggle = _click_menu_item(pid, "톡게시판", menu_pos)
        if toggle:
            time.sleep(WAIT_TALKBOARD + 0.3)
    except Exception:
        toggle = None

    if not is_talkboard_open(pid, chat_hwnd=resolved_chat):
        return {
            "was_open": True,
            "closed": True,
            "method": "menu_toggle" if toggle else "menu_toggle_unverified",
        }

    panel = find_talkboard_panel(pid, chat_hwnd=resolved_chat)
    if panel and isinstance(panel, HwndElement):
        try:
            win32gui.SetForegroundWindow(panel.hwnd)
            time.sleep(0.25)
        except Exception:
            pass
    for _ in range(2):
        if not is_talkboard_open(pid, chat_hwnd=resolved_chat):
            return {"was_open": True, "closed": True, "method": "esc"}
        press_shortcut(ESCAPE_KEY)
        time.sleep(WAIT_AFTER_ESC + 0.3)

    closed = not is_talkboard_open(pid, chat_hwnd=resolved_chat)
    return {
        "was_open": True,
        "closed": closed,
        "method": "esc" if closed else "esc_failed",
    }


def _click_header_menu(chat_root: Any) -> dict:
    """채팅창 오른쪽 상단 삼선(메뉴) 클릭."""
    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    if current_platform() == "win" and isinstance(chat_root, HwndElement):
        from kakaotalk_rpa.platform.win.chat_window import click_chat_header_menu

        info = click_chat_header_menu(chat_root)
        info["channel"] = CHANNEL_MOUSE
        return info

    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    # 메뉴 버튼은 창 좌표 없이도 탐색
    menu = None
    menu_candidates: List[tuple[float, str, tuple[float, float], Any]] = []
    for role, blob, center, el in _iter_ax(chat_root, max_depth=5, limit=400):
        if role != "AXButton" or not center or center[1] < 0:
            continue
        if blob.strip() == "메뉴" or blob.startswith("메뉴"):
            menu_candidates.append((center[1], blob, center, el))
    if menu_candidates:
        menu_candidates.sort(key=lambda x: x[0])  # 가장 위
        _y, blob, center, el = menu_candidates[0]
        # 메뉴 버튼 요소 중심만 클릭 (계산 오프셋 없음)
        try:
            if _ax_press(el):
                return {
                    "method": "ax_menu",
                    "channel": CHANNEL_AX,
                    "label": blob,
                    "pos": center,
                }
        except Exception:
            pass
        click_at(center[0], center[1])
        return {
            "method": "ax_menu",
            "channel": CHANNEL_AX_MOUSE,
            "label": blob,
            "pos": center,
        }

    pos = _parse_ax_point(_ax_get(chat_root, "AXPosition"))
    size = _parse_ax_size(_ax_get(chat_root, "AXSize"))
    if not pos or not size:
        center = element_center(chat_root)
        if not center:
            raise RuntimeError("채팅창 위치/크기 없음")
        hx, hy = center[0] + 150, center[1] - 280
        click_at(hx, hy)
        return {
            "method": "coord",
            "channel": CHANNEL_MOUSE,
            "label": "approx-top-right",
            "pos": (hx, hy),
        }

    hx = pos[0] + size[0] - 22
    hy = pos[1] + 28
    click_at(hx, hy)
    return {
        "method": "coord",
        "channel": CHANNEL_MOUSE,
        "label": "top-right",
        "pos": (hx, hy),
    }


def _window_pos_size(win: Any) -> tuple[Optional[tuple[float, float]], Optional[tuple[float, float]]]:
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    pos = _parse_ax_point(_ax_get(win, "AXPosition"))
    size = _parse_ax_size(_ax_get(win, "AXSize"))
    if (not pos or not size) and element_center(win):
        # AXPosition 파싱 실패 시 중심·크기로 추정하지 않고 None
        pass
    return pos, size


def _talkboard_panel(pid: int, *, chat_hwnd: Optional[int] = None) -> Optional[Any]:
    """톡게시판 패널 창 (title 비어 있는 세로 패널)."""
    from kakaotalk_rpa.platform.loader import current_platform

    resolved_chat = chat_hwnd or _session_chat_hwnd
    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.talkboard import find_talkboard_panel

        panel = find_talkboard_panel(pid, chat_hwnd=resolved_chat)
        if panel:
            return panel

    candidates: List[tuple[float, Any]] = []
    empty_fallback: List[Any] = []
    for win in _all_windows(pid):
        t = (read_node(win).title or "").strip()
        if t != "":
            continue
        empty_fallback.append(win)
        pos, size = _window_pos_size(win)
        if not pos or not size:
            # 크기 파싱 실패해도 빈 title 창은 후보
            candidates.append((1.0, win))
            continue
        if 160 <= size[0] <= 560 and size[1] >= 200:
            score = size[1] / max(size[0], 1.0)
            candidates.append((score + 10.0, win))

    if candidates:
        candidates.sort(key=lambda x: -x[0])
        return candidates[0][1]
    return empty_fallback[0] if empty_fallback else None


def _is_tab_label(blob: str) -> bool:
    t = blob.strip()
    return t in ("공지", "일정", "투표", "퀴즈")


def _is_content_not_tab(blob: str) -> bool:
    """투표 제목·본문 등 탭이 아닌 UI."""
    t = blob.strip()
    if not t:
        return False
    if _is_tab_label(t):
        return False
    if any(k in t for k in ("공감&투표", "참여", "Q.", "이전 댓글", "상세보기", "공개투표")):
        return True
    if re.search(r"\d{1,2}/\d{1,2}", t):
        return True
    return len(t) > 8


def _panel_tab_signature(pid: int) -> dict:
    """
    톡게시판 패널 내용 요약 — 공지 탭 vs 투표 탭 구분용.
    Windows: 댓글 수(공지) vs 참여완료·미완료·종료(투표) 배지로 판별.
    """
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    panel = _talkboard_panel(pid)
    notice_hits = 0
    vote_titles: List[str] = []
    if not panel:
        return {"notice_hits": 0, "vote_titles": [], "vote_count": 0, "has_panel": False}

    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    if current_platform() == "win" and isinstance(panel, HwndElement):
        from kakaotalk_rpa.platform.win.talkboard import panel_tab_signature_win

        return panel_tab_signature_win(panel.hwnd, pid=pid)

    pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    size = _parse_ax_size(_ax_get(panel, "AXSize"))
    seen: set[str] = set()

    for _role, blob, center, _el in _iter_ax(panel, max_depth=6, limit=500):
        if not center or not blob:
            continue
        if pos and size:
            if not (pos[0] <= center[0] <= pos[0] + size[0]):
                continue
            if not (pos[1] + 45 <= center[1] <= pos[1] + size[1]):
                continue
        text = blob.strip()
        if text in seen or len(text) < 2:
            continue
        seen.add(text)

        if any(k in text for k in ("📢", "명 읽음", "읽음")):
            notice_hits += 1
        # '공지' 단독/본문 (탭 라벨 '공지'는 상단이라 y 필터로 제외됨)
        if "공지" in text and "공감&투표" not in text:
            notice_hits += 1

        # 투표 제목: 날짜 + 공감/투표
        if (
            len(text) <= 80
            and re.search(r"\d{1,2}/\d{1,2}", text)
            and ("공감" in text or "투표" in text)
            and "톡게시판" not in text
        ):
            vote_titles.append(text[:60])

    return {
        "notice_hits": notice_hits,
        "vote_titles": vote_titles,
        "vote_count": len(vote_titles),
        "has_panel": True,
    }


def get_mouse_pos() -> tuple[float, float]:
    """현재 마우스 커서 화면 좌표 (AX/click_at 과 동일 좌표계)."""
    from kakaotalk_rpa.ax import get_mouse_pos as _get_mouse_pos

    return _get_mouse_pos()


def load_vote_tab_layout(path: Path = VOTE_TAB_POS_FILE) -> Optional[dict]:
    """패널 상대 좌표: y_from_top, x_fraction (창 크기 달라도 동일)."""
    # OneDrive 등 클라우드 동기화 폴더에서 파일이 잠깐 "장치 없음" 상태로
    # 보일 때가 있다(2026-07-11 실사용자 실측, win_layout.json에서 같은
    # OSError [WinError 433] 확인) — exists() 호출 자체도 read_text와 함께
    # 보호해야 이 함수를 쓰는 호출부가 연쇄로 죽지 않는다.
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if "y_from_top" in data and "x_fraction" in data:
            return {
                "y_from_top": float(data["y_from_top"]),
                "x_fraction": float(data["x_fraction"]),
            }
        # 구형식 절대좌표는 무시 (창 이동 시 무효)
        return None
    except Exception:
        return None


def save_vote_tab_layout(
    *,
    y_from_top: float,
    x_fraction: float,
    path: Path = VOTE_TAB_POS_FILE,
    note: str = "",
    abs_pos: Optional[tuple[float, float]] = None,
) -> Path:
    payload: dict = {
        "y_from_top": y_from_top,
        "x_fraction": x_fraction,
        "note": note or "투표 탭 (패널 상단 기준 상대 좌표)",
    }
    if abs_pos:
        payload["last_abs_x"] = abs_pos[0]
        payload["last_abs_y"] = abs_pos[1]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def resolve_vote_tab_pos(pid: int) -> Optional[tuple[float, float, str]]:
    """
    투표 탭 절대 좌표. (x, y, source)
    가로는 패널 너비의 62.5%(3번째 탭).
    세로는 캘리브레이션 값, 없으면 헤더(방이름)와 본문 첫 줄 사이 중점.
    """
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    panel = _talkboard_panel(pid)
    if not panel:
        return None
    pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    size = _parse_ax_size(_ax_get(panel, "AXSize"))
    if not pos:
        c = element_center(panel)
        if not c:
            return None
        w = 340.0
        pos = (c[0] - w / 2, c[1] - 300)
        size = (w, 600.0)
    elif not size or size[0] < 100:
        size = (340.0, 600.0)

    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    if current_platform() == "win" and isinstance(panel, HwndElement):
        from kakaotalk_rpa.platform.win.talkboard import resolve_vote_tab_click_pos

        chat_hwnd = _session_chat_hwnd
        if not chat_hwnd:
            chat_hwnd = _chat_hwnd_for_panel(panel.hwnd)
        return resolve_vote_tab_click_pos(panel.hwnd, chat_hwnd=chat_hwnd, pid=pid)

    layout = load_vote_tab_layout()
    x_frac = (layout or {}).get("x_fraction", VOTE_TAB_X_FRACTION)
    tx = pos[0] + size[0] * x_frac

    if layout and "y_from_top" in layout:
        ty = pos[1] + layout["y_from_top"]
        return tx, ty, "calibrated"

    # 헤더(방 이름/프로필) y 와 본문 첫 항목 y 사이 = 탭 행
    header_y: Optional[float] = None
    content_y: Optional[float] = None
    for role, blob, center, _el in _iter_ax(panel, max_depth=5, limit=300):
        if not center or not blob:
            continue
        if not (pos[0] <= center[0] <= pos[0] + size[0]):
            continue
        if not (pos[1] <= center[1] <= pos[1] + size[1]):
            continue
        text = blob.strip()
        # 헤더: 프로필 버튼 또는 상단 짧은 방이름
        if role == "AXButton" and "프로필" in text and center[1] < pos[1] + 120:
            header_y = center[1] if header_y is None else min(header_y, center[1])
        if role == "AXStaticText" and center[1] < pos[1] + 120 and len(text) < 40:
            if not re.search(r"\d{1,2}/\d{1,2}", text) and "공지" not in text[:2]:
                header_y = center[1] if header_y is None else min(header_y, center[1])
        # 본문: 날짜 투표 제목 / 공지 / 공개투표 배너
        if center[1] > pos[1] + 100:
            if (
                re.search(r"\d{1,2}/\d{1,2}", text)
                or "📢" in text
                or "공개투표" in text
                or "댓글" in text
            ):
                content_y = center[1] if content_y is None else min(content_y, center[1])

    if header_y is not None and content_y is not None and content_y > header_y + 10:
        ty = (header_y + content_y) / 2.0
        return tx, ty, "header_content_mid"
    if header_y is not None:
        ty = header_y + 28.0
        return tx, ty, "below_header"

    ty = pos[1] + VOTE_TAB_Y_FROM_TOP
    return tx, ty, "capture_default"


def _already_on_vote_tab(sig: dict) -> bool:
    """이미 투표 탭(목록·상세)인지 — 공지 탭의 공감&투표 목록과 구분."""
    if not sig.get("has_panel"):
        return False
    if sig.get("on_vote_tab"):
        return True
    if sig.get("screen") in ("vote_list", "vote_detail"):
        return True
    return False


def _dismiss_network_error_win(pid: int, panel_hwnd: int) -> bool:
    """
    톡게시판에 뜬 네트워크 오류 알림("네트워크 연결상태를 확인하거나 잠시 후
    다시 시도해 주세요. (504)" 등)을 닫는다.

    2026-07-06엔 이 알림이 "확인" 버튼 하나짜리 표준 모달이라 Enter만으로
    충분하다고 판단했었다(OCR로 버튼 좌표를 찾는 것보다 간단하다는 이유).
    그런데 2026-07-13 실사용자 재현 — "주소추출을 위해 클릭하거나 이전
    댓글 보기를 클릭할 때 응답이 지연되면 이 팝업이 뜨는데" 그대로 막혀
    진행이 안 되는 경우가 있었다. Enter 단독은 이 알림에 실제 키보드
    포커스가 가 있지 않으면(다른 창이 계속 포커스를 쥐고 있으면) 안
    먹힐 수 있다 — 그래서 이제 (1) 창을 먼저 전면으로 올리고(2) "확인"
    버튼을 OCR로 찾아 직접 클릭, (3) 그래도 안 닫혀 있으면 스페이스바까지
    순서대로 시도한다(2026-07-13 사용자 요청 — "확인 버튼을 클릭하거나
    포커스를 팝업에 위치시키고 스페이스바를 눌러서 닫고 진행"). 같은
    문제가 반복되면 감지 하나에만 의존하지 말고 복구 경로를 다각화한다.
    """
    from kakaotalk_rpa.platform.win.talkboard import has_network_error_win

    if not has_network_error_win(panel_hwnd):
        return False
    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.keys import KEY_SPACE

    trace("네트워크 오류 알림 감지 → 닫기 시도")
    try:
        from kakaotalk_rpa.platform.win.chat_window import _force_foreground

        _force_foreground(panel_hwnd)
        time.sleep(0.15)
    except Exception:
        pass

    press_shortcut(KEY_RETURN)
    time.sleep(0.3)
    if not has_network_error_win(panel_hwnd):
        return True

    try:
        from kakaotalk_rpa.platform.win.ocr import find_label_pos

        pos = find_label_pos(panel_hwnd, "확인")
        if pos:
            trace(f"Enter로 안 닫힘 → '확인' 버튼 위치({pos}) 직접 클릭")
            click_at(pos[0], pos[1])
            time.sleep(0.3)
            if not has_network_error_win(panel_hwnd):
                return True
    except Exception:
        pass

    trace("'확인' 버튼 클릭도 안 됨 → 포커스 위치에서 스페이스바로 재시도")
    press_shortcut(KEY_SPACE)
    time.sleep(0.3)
    return True


def _click_talkboard_vote_tab_win(
    pid: int,
    panel: Any,
    before: dict,
    *,
    board_tab: str = "vote",
    title_patterns: Sequence[str] = (),
) -> Optional[dict]:
    """Windows: 투표 또는 일정 탭 마우스 이동·클릭 + 화면 검증."""
    from kakaotalk_rpa.platform.win.ax import HwndElement
    from kakaotalk_rpa.platform.win.talkboard import (
        ensure_talkboard_schedule_tab_win,
        ensure_talkboard_vote_tab_win,
        is_on_vote_tab_win,
    )

    if panel is None:
        panel = _talkboard_panel(pid)
        if not panel and _session_chat_hwnd:
            panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
    if not isinstance(panel, HwndElement):
        return None

    chat_hwnd = _session_chat_hwnd
    if not chat_hwnd:
        chat_hwnd = _chat_hwnd_for_panel(panel.hwnd)

    before = _panel_tab_signature(pid)
    schedule = board_tab == "schedule"
    if schedule:
        switched = ensure_talkboard_schedule_tab_win(
            pid,
            panel.hwnd,
            title_patterns=title_patterns,
            chat_hwnd=chat_hwnd,
        )
        verified = bool(switched)
    else:
        switched = ensure_talkboard_vote_tab_win(pid, panel.hwnd, chat_hwnd=chat_hwnd)
        verified = switched and is_on_vote_tab_win(
            panel.hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
    source = "mouse_schedule_tab" if schedule else "mouse_vote_tab"
    tx, ty = 0.0, 0.0
    resolved = None if schedule else resolve_vote_tab_pos(pid)
    if resolved:
        tx, ty, source = resolved

    # ensure_talkboard_vote_tab_win이 이미 클릭 1회 + 자체 대기를 다 했으므로,
    # 여기서 또 클릭하고 몇 초씩 기다리는 걸 반복하면 대기가 여러 겹으로
    # 쌓여 과도하게 느려진다(2026-07-06 사용자 지적: 톡게시판 진입~투표 상세
    # 진입까지 2분 소요). 실패 원인이 네트워크 오류 알림일 때만 한 번 더
    # 확인하고 재시도한다 — 그 외에는 바로 실패로 보고한다.
    if not verified and not schedule and _dismiss_network_error_win(pid, panel.hwnd):
        _reload_vote_list_by_tab_nudge(pid)
        switched = ensure_talkboard_vote_tab_win(pid, panel.hwnd, chat_hwnd=chat_hwnd)
        verified = switched and is_on_vote_tab_win(
            panel.hwnd, pid=pid, chat_hwnd=chat_hwnd
        )

    after = _panel_tab_signature(pid)

    return {
        "method": f"win_mouse_{source}",
        "channel": CHANNEL_MOUSE,
        "label": "일정" if schedule else "투표",
        "pos": (tx, ty),
        "index": 2 if schedule else 3,
        "verified": verified,
        "before": {
            "notice_hits": before.get("notice_hits", 0),
            "vote_count": before.get("vote_count", 0),
            "vote_titles": list(before.get("vote_titles") or [])[:20],
        },
        "after": {
            "notice_hits": after.get("notice_hits", 0),
            "vote_count": after.get("vote_count", 0),
            "vote_titles": list(after.get("vote_titles") or [])[:20],
            "screen": after.get("screen"),
            "on_vote_tab": after.get("on_vote_tab"),
        },
        "error": None
        if verified
        else ("일정 탭 클릭 후 검증 실패 (공지 탭?)" if schedule else "투표 탭 클릭 후 검증 실패 (공지 탭?)"),
    }


def _is_vote_tab_active(before: dict, after: dict) -> bool:
    """클릭 전(공지) vs 후 시그니처로 투표 탭 진입 여부 판정."""
    if not after.get("has_panel"):
        return False
    if after.get("screen") in ("vote_list", "vote_detail"):
        return True
    if after.get("on_vote_tab"):
        return True
    if after.get("feed_kind") == "vote":
        return True
    b_n, a_n = before.get("notice_hits", 0), after.get("notice_hits", 0)
    b_v, a_v = before.get("vote_count", 0), after.get("vote_count", 0)
    changed = (a_v != b_v) or (a_n != b_n)

    # 이미 투표 탭인 상태(재진입) — 투표 다수·공지 적음이 유지
    if b_v >= 2 and b_n <= 1 and a_v >= 2 and a_n <= 1:
        return True
    # 클릭 전후 동일하게 투표 목록이 보이면 성공 (이미 투표 탭)
    if b_v >= 1 and a_v >= 1 and a_n <= 2:
        return True

    # 공지 마커 감소 + 투표 제목 유지/증가 (공지 탭을 벗어남)
    if changed and a_n < b_n and a_v >= 1:
        return True
    if b_n >= 2 and a_n == 0 and a_v >= 1:
        return True
    # 투표 제목이 명확히 증가 (공지 탭에 1개만 보이던 경우)
    if a_v >= b_v + 2:
        return True
    # 변화 후 투표 위주 화면
    if changed and a_v >= 2 and a_n <= 1:
        return True
    return False


def _focus_talkboard_tab_bar(pid: int) -> bool:
    """탭 바에 포커스 — 방향키로 탭 전환 가능하게."""
    panel = _talkboard_panel(pid)
    if not panel:
        return False
    for label in ("투표", "공지", "일정", "퀴즈"):
        found = _find_talkboard_tab_label(panel, label)
        if found:
            _el, center = found
            click_at(center[0], center[1])
            time.sleep(WAIT_KEY)
            return True
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    ppos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    psize = _parse_ax_size(_ax_get(panel, "AXSize"))
    if not ppos or not psize:
        return False
    click_at(ppos[0] + psize[0] * VOTE_TAB_X_FRACTION, ppos[1] + VOTE_TAB_Y_FROM_TOP)
    time.sleep(WAIT_KEY)
    return True


def _reload_vote_list_by_tab_nudge(pid: int, *, via: str = "left") -> None:
    """
    투표 탭에서 좌/우 다른 탭으로 잠깐 이동 후 복귀.
    네트워크로 목록이 안 뜰 때 재로딩 유도.
    via='left': ←(일정) →(투표) / via='right': →(퀴즈) ←(투표)
    """
    activate_app(pid)
    _focus_talkboard_tab_bar(pid)
    if via == "right":
        press_shortcut(KEY_RIGHT)
        time.sleep(WAIT_TAB)
        press_shortcut(KEY_LEFT)
    else:
        press_shortcut(KEY_LEFT)
        time.sleep(WAIT_TAB)
        press_shortcut(KEY_RIGHT)
    time.sleep(WAIT_TAB)
    # 복귀 후 투표 탭 라벨이 있으면 한 번 더 클릭해 위치 고정
    panel = _talkboard_panel(pid)
    if panel:
        found = _find_talkboard_tab_label(panel, "투표")
        if found:
            _el, center = found
            click_at(center[0], center[1])
            time.sleep(WAIT_TAB)


def _wait_vote_list(
    pid: int,
    *,
    wait_sec: float = WAIT_VOTE_LIST_SEC,
    max_nudges: int = VOTE_LIST_REFRESH_MAX,
) -> dict:
    """
    투표 목록이 보일 때까지 대기.
    wait_sec 동안 없으면 탭 좌우 이동으로 새로고침 후 재대기.

    매 회차 진입 전 OCR 캐시를 무효화한다(2026-07-13 실사용자 실측 —
    `ensure_talkboard_vote_tab_win`에서 같은 원인으로 확정된 버그와 동일:
    OCR 캐시 TTL이 0.35초인데 이 while 루프는 0.2초 간격으로 도는데도
    한 번도 invalidate를 안 해서, 캐시 창 안에 들어오는 반복은 화면을
    다시 캡처하지 않고 예전 결과를 그대로 재사용했다).
    """
    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.win.ocr import invalidate as _ocr_invalidate

    nudges = 0
    directions = ("left", "right")
    for attempt in range(max_nudges + 1):
        trace(f"투표목록 대기 {attempt + 1}/{max_nudges + 1}회차 시작 (최대 {wait_sec}초)")
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
            panel_hwnd = getattr(panel, "hwnd", None)
            if panel_hwnd:
                _ocr_invalidate(panel_hwnd)
            sig = _panel_tab_signature(pid)
            if sig.get("vote_count", 0) >= 1:
                detail = f"투표제목={sig['vote_count']}"
                if nudges:
                    detail += f" (탭새로고침 {nudges}회)"
                trace(f"투표목록 확인됨 ({detail})")
                return {
                    "ok": True,
                    "signature": sig,
                    "nudges": nudges,
                    "detail": detail,
                }
            if panel_hwnd and _dismiss_network_error_win(pid, panel_hwnd):
                # 오류 알림을 확인했으면 즉시 새로고침을 유도한다
                trace("네트워크 오류 알림 감지 → Enter로 확인 후 탭 새로고침")
                _reload_vote_list_by_tab_nudge(pid)
            time.sleep(0.2)
        if attempt < max_nudges:
            via = directions[attempt % len(directions)]
            trace(f"투표목록 {wait_sec}초 미확인 → 탭 {via} 방향 새로고침")
            _reload_vote_list_by_tab_nudge(pid, via=via)
            nudges += 1

    sig = _panel_tab_signature(pid)
    return {
        "ok": sig.get("vote_count", 0) >= 1,
        "signature": sig,
        "nudges": nudges,
        "detail": (
            f"목록 미로딩 (탭새로고침 {nudges}회, "
            f"투표제목={sig.get('vote_count', 0)})"
        ),
    }


def _find_talkboard_tab_label(
    panel: Any, label: str
) -> Optional[tuple[Any, tuple[float, float]]]:
    """탭 바의 '공지'/'일정'/'투표'/'퀴즈' 라벨 (패널 상단)."""
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    size = _parse_ax_size(_ax_get(panel, "AXSize"))
    if not pos or not size:
        return None
    tab_bottom = pos[1] + min(130.0, size[1] * 0.28)
    best: Optional[tuple[Any, tuple[float, float], float]] = None
    for role, blob, center, el in _iter_ax(panel, max_depth=5, limit=300):
        if not center or blob.strip() != label:
            continue
        if not (pos[0] <= center[0] <= pos[0] + size[0]):
            continue
        if not (pos[1] <= center[1] <= tab_bottom):
            continue
        if role not in ("AXStaticText", "AXButton", "AXRadioButton", "AXCheckBox", "AXTab"):
            continue
        # 탭 바는 상단에 가깝고, 가로로 나열
        score = center[1]
        if best is None or score < best[2]:
            best = (el, center, score)
    if not best:
        return None
    return best[0], best[1]


def _click_talkboard_vote_tab(
    pid: int,
    *,
    board_tab: str = "vote",
    title_patterns: Sequence[str] = (),
) -> dict:
    """
    톡게시판 기본 탭은 공지. 투표는 3번째 탭.
    1순위: AX '투표' 탭 라벨 클릭
    2순위: 키보드 →×2 (공지→일정→투표)
    3순위: 패널 상대 좌표 클릭
    클릭·키 입력 후 화면 변화로 검증.
    """
    before = _panel_tab_signature(pid)

    def _verify(info: dict) -> dict:
        # 탭 전환 후 목록 로딩 여유
        time.sleep(WAIT_TAB)
        after = _panel_tab_signature(pid)
        # 공지 탭을 벗어났는데 투표 목록이 비면(네트워크) 대기 + 탭 좌우 새로고침
        left_notice = after.get("notice_hits", 0) < before.get("notice_hits", 0)
        empty_body = (
            after.get("vote_count", 0) == 0
            and after.get("notice_hits", 0) <= 1
            and after.get("has_panel")
        )
        if after.get("vote_count", 0) == 0 and (left_notice or empty_body):
            waited = _wait_vote_list(pid)
            after = waited["signature"]
            info["list_refresh"] = waited
        info["verified"] = _is_vote_tab_active(before, after)
        info["before"] = {
            "notice_hits": before.get("notice_hits", 0),
            "vote_count": before.get("vote_count", 0),
            "vote_titles": list(before.get("vote_titles") or [])[:20],
        }
        info["after"] = {
            "notice_hits": after.get("notice_hits", 0),
            "vote_count": after.get("vote_count", 0),
            "vote_titles": list(after.get("vote_titles") or [])[:20],
        }
        return info

    attempts: List[dict] = []
    panel = _talkboard_panel(pid)

    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        win_info = _click_talkboard_vote_tab_win(
            pid,
            panel,
            before,
            board_tab=board_tab,
            title_patterns=title_patterns,
        )
        if win_info is not None:
            return win_info
        return {
            "method": "win_no_panel",
            "channel": CHANNEL_LOGIC,
            "verified": False,
            "error": "톡게시판 패널 없음",
            "before": {
                "notice_hits": before.get("notice_hits", 0),
                "vote_count": before.get("vote_count", 0),
            },
            "after": {
                "notice_hits": before.get("notice_hits", 0),
                "vote_count": before.get("vote_count", 0),
            },
        }

    # 1) AX 탭 라벨 '투표' 직접 클릭 (macOS 등)
    if panel:
        found = _find_talkboard_tab_label(panel, "투표")
        if found:
            el, center = found
            from kakaotalk_rpa.platform.loader import current_platform

            if current_platform() != "win":
                activate_app(pid)
            try:
                click(el)
            except Exception:
                click_at(center[0], center[1])
            info = _verify(
                {
                    "method": "ax_tab_label",
                    "channel": CHANNEL_AX_MOUSE,
                    "label": "투표",
                    "pos": center,
                    "detail": "탭 바 '투표' 라벨",
                }
            )
            if info["verified"]:
                return info
            attempts.append(info)

    # 2) 키보드: 공지 탭 라벨 포커스 후 →×2 (Windows 제외)
    if panel and current_platform() != "win":
        notice = _find_talkboard_tab_label(panel, "공지")
        if notice:
            _nel, ncenter = notice
            click_at(ncenter[0], ncenter[1])
            time.sleep(WAIT_KEY)
        else:
            from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

            ppos = _parse_ax_point(_ax_get(panel, "AXPosition"))
            psize = _parse_ax_size(_ax_get(panel, "AXSize"))
            if ppos and psize:
                click_at(ppos[0] + psize[0] * 0.125, ppos[1] + VOTE_TAB_Y_FROM_TOP)
                time.sleep(WAIT_KEY)
        for _ in range(2):
            press_shortcut(KEY_RIGHT)
            time.sleep(WAIT_KEY)
        info = _verify(
            {
                "method": "keyboard_right_x2",
                "channel": CHANNEL_KEYBOARD,
                "label": "투표",
                "detail": "공지 탭 포커스 후 →×2",
            }
        )
        if info["verified"]:
            return info
        attempts.append(info)

    # 3) 패널 상대 좌표 (3번째 탭) — 캘리브레이션 우선
    resolved = resolve_vote_tab_pos(pid)
    if resolved:
        tx, ty, source = resolved
        # below_header 는 오클릭(일정/본문) 위험이 커서 캘리브레이션만 허용
        if source in ("calibrated", "header_content_mid", "capture_default"):
            click_at(tx, ty)
            info = _verify(
                {
                    "method": source,
                    "channel": CHANNEL_MOUSE,
                    "label": "투표",
                    "pos": (tx, ty),
                    "index": 3,
                }
            )
            if info["verified"]:
                return info
            attempts.append(info)
        else:
            attempts.append(
                {
                    "method": source,
                    "channel": CHANNEL_MOUSE,
                    "verified": False,
                    "pos": (tx, ty),
                    "error": f"불안정 좌표 소스 스킵: {source}",
                    "before": {
                        "notice_hits": before.get("notice_hits", 0),
                        "vote_count": before.get("vote_count", 0),
                    },
                    "after": {
                        "notice_hits": before.get("notice_hits", 0),
                        "vote_count": before.get("vote_count", 0),
                    },
                }
            )
    else:
        attempts.append(
            {
                "method": "none",
                "channel": CHANNEL_LOGIC,
                "verified": False,
                "error": "톡게시판 패널을 찾지 못해 투표 탭 좌표 계산 불가",
                "before": {
                    "notice_hits": before.get("notice_hits", 0),
                    "vote_count": before.get("vote_count", 0),
                },
            }
        )

    last = attempts[-1]
    last["verified"] = False
    last["error"] = last.get("error") or (
        "투표 탭 진입 실패 "
        f"(공지마커 {before.get('notice_hits')}→"
        f"{last.get('after', {}).get('notice_hits', '?')}, "
        f"투표제목 {before.get('vote_count')}→"
        f"{last.get('after', {}).get('vote_count', '?')})"
    )
    last["attempts"] = len(attempts)
    return last


def _find_label_near(
    pid: int,
    labels: Sequence[str],
    *,
    near: Optional[tuple[float, float]] = None,
    max_dist: float = 400.0,
    y_min: float = 0.0,
    y_max: float = 2000.0,
    prefer_roles: Optional[Sequence[str]] = None,
) -> Optional[tuple[str, tuple[float, float], Any]]:
    """라벨 정확 일치. near가 있으면 가까운 항목 우선."""
    prefer = set(prefer_roles or ())
    candidates: List[tuple[float, str, tuple[float, float], Any]] = []
    for root in _app_roots(pid):
        for role, blob, center, el in _iter_ax(root, max_depth=8, limit=900):
            if not center or center[0] < 5:
                continue
            if not (y_min <= center[1] <= y_max):
                continue
            text = blob.strip()
            for lab in labels:
                if text != lab:
                    continue
                if near:
                    dist = abs(center[0] - near[0]) + abs(center[1] - near[1])
                    if dist > max_dist:
                        continue
                else:
                    dist = 0.0
                # 메뉴 항목 우선
                if prefer and role in prefer:
                    dist -= 50
                if role in ("AXMenuItem", "AXButton", "AXStaticText", "AXCell"):
                    dist -= 5
                candidates.append((dist, lab, center, el))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    _dist, lab, center, el = candidates[0]
    return lab, center, el


MENU_MARKERS = ("채팅방 URL 복사", "채팅방 서랍", "톡게시판", "채팅방 설정")


def _menu_open(pid: int, menu_pos: tuple[float, float]) -> bool:
    """드롭다운 메뉴가 열렸는지 — 메뉴 버튼 근처만 가볍게 스캔."""
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.talkboard import is_dropdown_menu_open

        if is_dropdown_menu_open(pid, menu_pos):
            return True

    markers = set(MENU_MARKERS)
    for root in _app_roots(pid):
        for role, blob, center, _el in _iter_ax(root, max_depth=5, limit=250):
            if not center or center[0] < 10:
                continue
            if abs(center[0] - menu_pos[0]) > 280:
                continue
            if not (menu_pos[1] - 20 <= center[1] <= menu_pos[1] + 420):
                continue
            text = blob.strip()
            if role == "AXMenuItem" or text in markers:
                return True
            if text in ("톡게시판", "채팅방 서랍", "채팅방 설정"):
                return True
    return False


# 메뉴 드롭다운 항목 순서 (스크린샷 기준)
DROPDOWN_ITEMS = (
    "채팅방 URL 복사",
    "채팅방 서랍",
    "톡게시판",
    "입장/퇴장 표시",
    "알림",
    "즐겨찾기",
    "채팅방 설정",
)


def _click_menu_item_applescript(label: str) -> bool:
    """System Events로 메뉴 항목 클릭 (AX 미노출 대비)."""
    import subprocess

    script = f'''
tell application "KakaoTalk" to activate
delay 0.15
tell application "System Events"
  tell process "KakaoTalk"
    set frontmost to true
    try
      click (first menu item of menu 1 of menu bar item 1 of menu bar 1 whose name is "{label}")
      return "ok-menubar"
    end try
    -- 팝업 메뉴 / 윈도우 하위
    repeat with w in windows
      try
        set ms to menus of w
        repeat with m in ms
          try
            click menu item "{label}" of m
            return "ok-window-menu"
          end try
        end repeat
      end try
      try
        click (first UI element of w whose name is "{label}" or value is "{label}" or description is "{label}")
        return "ok-uielement"
      end try
    end repeat
    return "fail"
  end tell
end tell
'''
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=8,
        )
        return (r.stdout or "").strip().startswith("ok")
    except Exception:
        return False


def _click_menu_item_by_index(
    menu_pos: tuple[float, float],
    label: str,
    *,
    items: Optional[Sequence[str]] = None,
) -> Optional[tuple[float, float]]:
    """드롭다운 항목 순서로 좌표 클릭 (AX 미노출 시)."""
    seq = list(items) if items else list(DROPDOWN_ITEMS)
    idx = -1
    for i, item in enumerate(seq):
        if item == label or label in item:
            idx = i
            break
    if idx < 0:
        try:
            idx = DROPDOWN_ITEMS.index(label)
        except ValueError:
            return None
    # 메뉴는 삼선 아래, 왼쪽으로 펼쳐짐. 항목 높이 ~28px
    item_h = 28.0
    # 첫 항목 중심: 메뉴 버튼 아래 ~40px, 왼쪽 ~90px
    x = menu_pos[0] - 90
    y = menu_pos[1] + 40 + idx * item_h
    click_at(x, y)
    return (x, y)


def _find_menu_item(pid: int, label: str, menu_pos: tuple[float, float]) -> Optional[tuple[Any, tuple[float, float]]]:
    """드롭다운 AXMenuItem (유효 좌표만)."""
    for root in _app_roots(pid):
        for role, blob, center, el in _iter_ax(root, max_depth=5, limit=250):
            if role not in ("AXMenuItem", "AXStaticText", "AXButton"):
                continue
            text = blob.strip()
            if text != label:
                title = _ax_str(_ax_get(el, "AXTitle")).strip()
                if title != label:
                    continue
            if not center or center[0] < 10:
                continue
            # 메뉴 버튼 근처
            if abs(center[0] - menu_pos[0]) > 250:
                continue
            if not (menu_pos[1] - 20 <= center[1] <= menu_pos[1] + 400):
                continue
            return el, center
    return None


def _ax_press(element: Any) -> bool:
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        center = element_center(element)
        if center:
            click_at(center[0], center[1])
            return True
        return False

    from ApplicationServices import AXUIElementPerformAction, kAXPressAction

    try:
        return AXUIElementPerformAction(element, kAXPressAction) == 0
    except Exception:
        return False


def _click_menu_item(pid: int, label: str, menu_pos: tuple[float, float]) -> Optional[dict]:
    """드롭다운 항목 클릭. AXMenuItem+AXPress 우선. {pos, method, channel}."""
    found = _find_menu_item(pid, label, menu_pos)
    if found:
        el, center = found
        if _ax_press(el):
            return {
                "pos": center,
                "method": "ax_menuitem",
                "channel": CHANNEL_AX,
            }
        click_at(center[0], center[1])
        return {
            "pos": center,
            "method": "ax_menuitem_mouse",
            "channel": CHANNEL_AX_MOUSE,
        }

    # AppleScript(System Events)는 응답 지연이 커서 기본 경로에서 제외

    pos = _click_menu_item_by_index(menu_pos, label)
    if not pos:
        return None
    return {"pos": pos, "method": "coord", "channel": CHANNEL_MOUSE}


def _collect_vote_previews(pid: int) -> List[str]:
    previews: List[str] = []
    for win in _all_windows(pid):
        for _role, blob, center, _el in _iter_ax(win, max_depth=5, limit=400):
            if not center or center[1] < 0 or not blob:
                continue
            if any(k in blob for k in ("공감", "투표", "Q.", "진행", "종료")):
                previews.append(blob[:60])
    return previews


def _vote_settings_for_room(room_name: str) -> VoteSettings:
    try:
        from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry

        rec = RoomRegistry.load(DEFAULT_REGISTRY).get_by_name(room_name)
        if rec:
            return rec.votes
    except Exception:
        pass
    return VoteSettings()


def _open_vote_detail_is_target(
    pid: int,
    *,
    chat_hwnd: Optional[int],
    settings: VoteSettings,
) -> dict:
    """톡게시판에 투표 **상세**가 열려 있으면 rooms.json 기준 지정 투표인지 판별."""
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return {"open": False}

    from kakaotalk_rpa.platform.win.ax import HwndElement
    from kakaotalk_rpa.platform.win.talkboard import (
        _panel_texts,
        detail_matches_target_date,
        find_talkboard_panel,
        talkboard_screen_state_win,
        vote_detail_open_win,
    )

    panel = find_talkboard_panel(pid, chat_hwnd=chat_hwnd)
    if not panel or not isinstance(panel, HwndElement):
        return {"open": False}

    if not vote_detail_open_win(panel.hwnd, pid=pid, chat_hwnd=chat_hwnd):
        state = talkboard_screen_state_win(panel.hwnd)
        return {
            "open": False,
            "panel_open": True,
            "screen": state.get("screen"),
        }

    state = talkboard_screen_state_win(panel.hwnd)
    patterns = list(settings.title_patterns or ())
    if not patterns:
        patterns = list(VOTE_CARD_HINTS)
    date_labels = settings.target_date_labels()

    blob = " ".join(_panel_texts(panel.hwnd))
    title_ok = any(p in blob for p in patterns)
    date_ok = (
        detail_matches_target_date(panel.hwnd, date_labels)
        if date_labels
        else True
    )

    return {
        "open": True,
        "is_target": bool(title_ok and date_ok),
        "title_ok": title_ok,
        "date_ok": date_ok,
        "screen": state.get("screen"),
        "primary_date": state.get("primary_date"),
        "patterns": patterns,
        "date_labels": list(date_labels),
        "text_sample": (state.get("text_sample") or [])[:6],
    }


def _reconcile_wrong_vote_detail_before_menu(
    pid: int,
    chat_root: Any,
    room_name: str,
    log: StepLog,
    *,
    chat_hwnd: Optional[int],
) -> dict:
    """
    채팅방 연 직후 — 최근 투표 카드 등으로 상세가 열렸을 때 지정 투표인지 확인.
    지정 투표가 아니면 닫고 삼선→톡게시판(3단계) 경로로 진행.
    """
    settings = _vote_settings_for_room(room_name)
    inspect = _open_vote_detail_is_target(pid, chat_hwnd=chat_hwnd, settings=settings)

    if not inspect.get("open"):
        return {"action": "none", **inspect}

    if inspect.get("is_target"):
        log.add(
            "투표상세_확인",
            True,
            CHANNEL_AX,
            (
                f"지정 투표 상세 OK date={inspect.get('primary_date')!r} "
                f"patterns={inspect.get('patterns')}"
            ),
        )
        return {"action": "keep_target_detail", **inspect}

    log.add(
        "투표상세_확인",
        False,
        CHANNEL_AX,
        (
            f"지정 투표 아님 date={inspect.get('primary_date')!r} "
            f"title_ok={inspect.get('title_ok')} date_ok={inspect.get('date_ok')} "
            f"sample={inspect.get('text_sample')} → 닫고 메뉴 경로"
        ),
    )
    close_info = _close_talkboard_if_open(
        pid, chat_root, room_name, chat_hwnd=chat_hwnd
    )
    log.add(
        "잘못된_투표상세_닫기",
        bool(close_info.get("closed")),
        CHANNEL_KEYBOARD,
        f"method={close_info.get('method')}",
    )
    time.sleep(WAIT_AFTER_ESC)
    return {"action": "closed_wrong_detail", "close": close_info, **inspect}


def enter_talkboard_via_menu(pid: int, room_name: str) -> dict:
    """
    STEP 3 — 채팅방 → 삼선 메뉴 클릭 → ↓×3 + Enter (톡게시판 선택).

    win_steps_lock.json 3단계 확정 후 메뉴·키보드 진입 흐름을 변경하지 마세요.
    패널·공지 목록 확인은 verify_talkboard_notice_screen(4단계).
    """
    log = StepLog()

    try:
        chat_root, scope, title = open_room_window(pid, room_name)
    except Exception as exc:
        log.add("채팅방_열기", False, CHANNEL_AX_MOUSE, str(exc))
        return {"status": "error", "error": str(exc), "steps": log.entries}

    if not chat_root:
        log.add("채팅방_열기", False, CHANNEL_AX_MOUSE, "채팅창 없음")
        return {"status": "error", "error": "채팅창 없음", "steps": log.entries}

    if not _room_name_matches(title, room_name):
        log.add(
            "채팅방_열기",
            False,
            CHANNEL_AX_MOUSE,
            f"방 이름 불일치 기대={room_name!r} 실제={title!r}",
        )
        return {
            "status": "error",
            "error": f"잘못된 방: 기대={room_name!r} 실제={title!r}",
            "steps": log.entries,
        }

    resolved_title = (title or room_name).strip()
    log.add(
        "채팅방_열기",
        True,
        CHANNEL_AX_MOUSE,
        f"title={resolved_title!r}",
    )

    # 반드시 해당 채팅창에 포커스 (↓/Enter 가 채팅목록으로 가면 엉뚱한 방 열림)
    _focus_chat_window(pid, chat_root, resolved_title)
    log.add("채팅방_포커스", True, CHANNEL_AX_MOUSE, f"{resolved_title!r} 창 활성화")

    chat_hwnd = getattr(chat_root, "hwnd", None)
    _set_session_chat_hwnd(chat_hwnd)

    reconcile = _reconcile_wrong_vote_detail_before_menu(
        pid, chat_root, resolved_title, log, chat_hwnd=chat_hwnd
    )
    if reconcile.get("action") == "keep_target_detail":
        return {
            "status": "ok",
            "steps": log.entries,
            "menu": {"pos": (0.0, 0.0)},
            "menu_open": False,
            "menu_pos": (0.0, 0.0),
            "skipped_menu": True,
            "keyboard_entered": False,
            "window_title": resolved_title,
            "chat_hwnd": chat_hwnd,
            "vote_detail_ready": True,
            "vote_detail": reconcile,
        }

    if reconcile.get("action") == "closed_wrong_detail":
        root2, scope2, title2 = find_chat_root(pid, resolved_title)
        if scope2 == "window" and root2 and _room_name_matches(title2, resolved_title):
            chat_root = root2
            chat_hwnd = getattr(chat_root, "hwnd", None)
            _set_session_chat_hwnd(chat_hwnd)
            _focus_chat_window(pid, chat_root, resolved_title)

    close_info = _close_talkboard_if_open(
        pid, chat_root, resolved_title, chat_hwnd=chat_hwnd
    )
    if close_info.get("was_open"):
        log.add(
            "톡게시판_기존_닫기",
            bool(close_info.get("closed")),
            CHANNEL_KEYBOARD,
            f"method={close_info.get('method')}",
        )
        time.sleep(WAIT_AFTER_ESC)
        root2, scope2, title2 = find_chat_root(pid, resolved_title)
        if scope2 == "window" and root2 and _room_name_matches(title2, resolved_title):
            chat_root = root2
            chat_hwnd = getattr(chat_root, "hwnd", None)
            _set_session_chat_hwnd(chat_hwnd)
            _focus_chat_window(pid, chat_root, resolved_title)

    def _enter_talkboard_by_keyboard(
        menu_pos: tuple[float, float],
        *,
        down_count: int = 3,
    ) -> None:
        # 커서가 메뉴 위에 있으면 ↓가 아래 항목을 고름 → 메뉴 밖으로 이동 후 진입
        move_mouse(menu_pos[0] + 48, menu_pos[1] - 40)
        time.sleep(WAIT_KEY)
        log.add(
            "메뉴_커서_이탈",
            True,
            CHANNEL_MOUSE,
            f"메뉴 밖으로 이동 pos=({menu_pos[0] + 48:.0f},{menu_pos[1] - 40:.0f})",
        )
        for _ in range(max(0, down_count)):
            press_shortcut(KEY_DOWN)
            time.sleep(WAIT_KEY)
        press_shortcut(KEY_RETURN)
        log.add(
            "톡게시판_진입",
            True,
            CHANNEL_KEYBOARD,
            f"커서 이탈 후 ↓×{down_count} + Enter (톡게시판)",
        )

    def _enter_talkboard_from_menu(menu_pos: tuple[float, float]) -> bool:
        """메뉴 열림 상태 — ↓×3 + Enter (검증된 경로)."""
        _enter_talkboard_by_keyboard(menu_pos, down_count=3)
        return True

    def _try_talkboard_entry_click() -> bool:
        from kakaotalk_rpa.platform.win.chat_window import chat_window_rect
        from kakaotalk_rpa.platform.win.layout import get_top_right_point
        from kakaotalk_rpa.platform.win.talkboard import is_talkboard_open

        if not chat_hwnd:
            return False
        pt = get_top_right_point("talkboard_entry")
        if not pt:
            return False
        pos = pt.to_screen(chat_window_rect(chat_hwnd))
        click_at(pos[0], pos[1])
        time.sleep(WAIT_TALKBOARD)
        if is_talkboard_open(pid, chat_hwnd=chat_hwnd):
            log.add(
                "톡게시판_바로가기",
                True,
                CHANNEL_MOUSE,
                f"talkboard_entry pos={pos}",
            )
            return True
        log.add("톡게시판_바로가기", False, CHANNEL_MOUSE, "클릭 후 패널 미감지")
        return False

    menu_info: dict = {"pos": (0.0, 0.0), "focused": False}
    menu_pos = (0.0, 0.0)
    menu_open = False
    skipped_menu = False

    def _refresh_chat_hwnd() -> bool:
        nonlocal chat_root, chat_hwnd
        import win32gui
        from kakaotalk_rpa.platform.win.ax import HwndElement
        from kakaotalk_rpa.platform.win.chat_window import find_chat_hwnd_fuzzy

        def _apply(fresh: int, label: str) -> bool:
            nonlocal chat_root, chat_hwnd
            if not fresh or not win32gui.IsWindow(fresh):
                return False
            chat_hwnd = fresh
            chat_root = HwndElement(hwnd=fresh, _label=label, _role="AXWindow", _value=label)
            _set_session_chat_hwnd(chat_hwnd)
            _focus_chat_window(pid, chat_root, resolved_title)
            return True

        fresh = find_chat_hwnd_fuzzy(pid, resolved_title)
        if _apply(fresh or 0, resolved_title):
            return True

        root2, scope2, title2 = find_chat_root(pid, resolved_title)
        if scope2 == "window" and root2:
            fresh2 = getattr(root2, "hwnd", None)
            if _apply(fresh2 or 0, title2 or resolved_title):
                return True

        try:
            root3, _scope3, title3 = open_room_window(pid, resolved_title)
            fresh3 = getattr(root3, "hwnd", None) if root3 else None
            if _apply(fresh3 or 0, title3 or resolved_title):
                return True
        except Exception:
            pass
        return False

    if _try_talkboard_entry_click():
        skipped_menu = True
    else:
        if not _refresh_chat_hwnd():
            log.add("채팅방_포커스", False, CHANNEL_AX_MOUSE, "HWND 갱신 실패")
            return {
                "status": "error",
                "error": "채팅창 HWND 갱신 실패",
                "steps": log.entries,
            }
        try:
            menu_info = _click_header_menu(chat_root)
        except Exception as exc:
            log.add("메뉴_삼선_클릭", False, CHANNEL_AX_MOUSE, str(exc))
            return {
                "status": "error",
                "error": str(exc),
                "steps": log.entries,
            }

        menu_pos = tuple(menu_info["pos"])
        log.add(
            "메뉴_삼선_클릭",
            True,
            menu_info.get("channel") or _channel_from_click_method(menu_info["method"]),
            f"method={menu_info['method']} label={menu_info.get('label', '메뉴')!r} pos={menu_pos}",
        )
        time.sleep(WAIT_MENU)

        from kakaotalk_rpa.platform.loader import current_platform

        win_menu_trusted = (
            current_platform() == "win" and bool(menu_info.get("focused"))
        )
        if win_menu_trusted:
            menu_open = True
            log.add(
                "메뉴_열림_확인",
                True,
                CHANNEL_MOUSE,
                "Windows: 메뉴 클릭 직후 진행",
            )
        else:
            for _ in range(6):
                if _menu_open(pid, menu_pos) or _find_menu_item(pid, "톡게시판", menu_pos):
                    menu_open = True
                    break
                time.sleep(0.05)

            if not menu_open:
                click_at(menu_pos[0], menu_pos[1])
                time.sleep(WAIT_MENU)
                for _ in range(5):
                    if _menu_open(pid, menu_pos) or _find_menu_item(
                        pid, "톡게시판", menu_pos
                    ):
                        menu_open = True
                        break
                    time.sleep(0.05)

        if menu_open:
            _enter_talkboard_from_menu(menu_pos)
        else:
            board_info = _click_menu_item(pid, "톡게시판", menu_pos)
            if not board_info:
                log.add(
                    "톡게시판_진입",
                    False,
                    CHANNEL_AX,
                    "메뉴 미오픈 — 항목 클릭도 실패",
                )
                return {
                    "status": "error",
                    "error": "톡게시판 진입 실패 (메뉴 미확인)",
                    "steps": log.entries,
                    "menu": menu_info,
                }
            log.add(
                "톡게시판_진입",
                True,
                board_info["channel"],
                f"메뉴 미확인 → 폴백 method={board_info['method']}",
            )

    time.sleep(WAIT_TALKBOARD)
    keyboard_entered = skipped_menu or menu_open

    return {
        "status": "ok" if keyboard_entered else "error",
        "error": None if keyboard_entered else "메뉴·키보드 톡게시판 선택 실패",
        "steps": log.entries,
        "menu": menu_info,
        "menu_open": menu_open,
        "menu_pos": menu_pos,
        "skipped_menu": skipped_menu,
        "keyboard_entered": keyboard_entered,
        "window_title": resolved_title,
        "chat_hwnd": chat_hwnd,
    }


def verify_talkboard_notice_screen(
    pid: int,
    *,
    chat_hwnd: Optional[int] = None,
    menu_info: Optional[dict] = None,
    menu_pos: Optional[tuple[float, float]] = None,
    skipped_menu: bool = False,
) -> dict:
    """
    STEP 4 — 톡게시판 창 표시 + 공지 목록(첫 화면) 확인.

    win_steps_lock.json 4단계 확정 후 공지 화면 판별 로직을 변경하지 마세요.
    """
    log = StepLog()
    chat_hwnd = chat_hwnd or _session_chat_hwnd
    menu_info = menu_info or {"pos": (0.0, 0.0)}
    menu_pos = menu_pos or tuple(menu_info.get("pos") or (0.0, 0.0))

    def _poll_panel(*, rounds: int = 10) -> Any:
        for _ in range(rounds):
            p = _talkboard_panel(pid, chat_hwnd=chat_hwnd)
            if p:
                return p
            time.sleep(0.12)
        return None

    def _enter_talkboard_from_menu(pos: tuple[float, float]) -> None:
        move_mouse(pos[0] + 48, pos[1] - 40)
        time.sleep(WAIT_KEY)
        for _ in range(3):
            press_shortcut(KEY_DOWN)
            time.sleep(WAIT_KEY)
        press_shortcut(KEY_RETURN)

    panel = _poll_panel()

    if not panel and not skipped_menu:
        log.add(
            "톡게시판_패널_확인",
            False,
            CHANNEL_AX,
            "패널 미감지 → 메뉴 재오픈 후 재시도",
        )
        click_at(menu_pos[0], menu_pos[1])
        time.sleep(WAIT_MENU)
        if _menu_open(pid, menu_pos):
            _enter_talkboard_from_menu(menu_pos)
            time.sleep(WAIT_TALKBOARD)
            panel = _poll_panel()
        if not panel:
            board_info = _click_menu_item(pid, "톡게시판", menu_pos)
            if board_info:
                log.add(
                    "톡게시판_재시도",
                    True,
                    board_info["channel"],
                    f"method={board_info['method']} pos={board_info['pos']}",
                )
                time.sleep(WAIT_TALKBOARD)
                panel = _poll_panel()
    elif not panel:
        log.add(
            "톡게시판_패널_확인",
            False,
            CHANNEL_AX,
            "패널 미감지 → 메뉴 AX 클릭 재시도",
        )
        click_at(menu_pos[0], menu_pos[1])
        time.sleep(WAIT_MENU)
        board_info = _click_menu_item(pid, "톡게시판", menu_pos)
        if board_info:
            log.add(
                "톡게시판_재시도",
                True,
                board_info["channel"],
                f"method={board_info['method']} pos={board_info['pos']}",
            )
            time.sleep(WAIT_TALKBOARD)
            panel = _poll_panel()

    if not panel:
        log.add("톡게시판_패널_확인", False, CHANNEL_AX, "패널 없음")
        return {
            "status": "error",
            "error": "톡게시판 패널 창을 찾지 못함",
            "steps": log.entries,
            "panel_found": False,
            "on_notice_tab": False,
        }

    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement
    from kakaotalk_rpa.platform.win.talkboard import (
        is_on_notice_tab_win,
        is_on_vote_tab_win,
        normalize_talkboard_panel,
        talkboard_screen_state_win,
    )

    if current_platform() == "win" and isinstance(panel, HwndElement):
        tb_rect = normalize_talkboard_panel(pid, panel.hwnd, chat_hwnd=chat_hwnd)
        log.add(
            "톡게시판_창_배치",
            True,
            CHANNEL_MOUSE,
            f"톡게시판 크기 조정(위치 유지) rect={tb_rect}",
        )
        panel = _talkboard_panel(pid, chat_hwnd=chat_hwnd) or panel

    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    ppos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    psize = _parse_ax_size(_ax_get(panel, "AXSize"))
    log.add(
        "톡게시판_패널_확인",
        True,
        CHANNEL_AX,
        f"pos={ppos} size={psize}",
    )

    content_ready = False
    repaint_rounds = {2, 5}
    state: dict = {}
    # 방마다 네트워크 상태에 따라 목록 로딩이 느릴 수 있어(2026-07-06 실측:
    # 화면엔 이미 공지 목록이 떠 있었는데 판별이 로딩 지연으로 오판해 에러
    # 처리하고 다음 방으로 건너뜀) 어느 정도 기다린다. 매 라운드마다
    # talkboard_screen_state_win/_panel_tab_signature가 OCR을 새로 돌리는데,
    # 이 OCR 한 번이 시스템에 따라 1초 이상 걸릴 수 있어(2026-07-06 실측)
    # 라운드 수를 과하게 늘리면 체감보다 훨씬 오래 걸린다. 다만 리페인트를
    # 딱 1회만 시도했다가 그래도 검은 화면(공지마커·투표제목 0, screen도
    # 계속 unknown)이 계속되는 경우가 실측됐다(2026-07-06) — 리페인트를
    # 2번(라운드 2, 5) 시도하도록 절충.
    for i in range(7):
        state = talkboard_screen_state_win(panel.hwnd)
        sig0 = _panel_tab_signature(pid)
        if sig0.get("notice_hits", 0) > 0 or sig0.get("vote_count", 0) > 0:
            content_ready = True
            log.add(
                "톡게시판_본문_대기",
                True,
                CHANNEL_AX,
                f"공지마커={sig0['notice_hits']} 투표제목={sig0['vote_count']}",
            )
            break
        if state.get("screen") in ("notice", "vote_list"):
            content_ready = True
            break
        if i in repaint_rounds:
            try:
                from kakaotalk_rpa.platform.win.ocr import invalidate as _ocr_invalidate
                from kakaotalk_rpa.platform.win.win32_ui import _force_repaint
                from kakaotalk_rpa.platform.win.talkboard import _top_level_eva_hwnd

                _force_repaint(panel.hwnd)
                shell = _top_level_eva_hwnd(panel.hwnd)
                if shell and shell != panel.hwnd:
                    _force_repaint(shell)
                _ocr_invalidate(panel.hwnd)
                log.add(
                    "톡게시판_강제_리페인트",
                    True,
                    CHANNEL_MOUSE,
                    "본문 미로딩 — 검은 화면 의심, 리사이즈로 강제 리페인트",
                )
            except Exception as exc:
                log.add("톡게시판_강제_리페인트", False, CHANNEL_MOUSE, str(exc))
        time.sleep(0.4)
    if not content_ready:
        log.add(
            "톡게시판_본문_대기",
            False,
            CHANNEL_AX,
            "본문 미로딩 — 화면 판별만 시도",
        )
        state = talkboard_screen_state_win(panel.hwnd)

    on_notice = is_on_notice_tab_win(panel.hwnd)
    screen = state.get("screen") or "unknown"
    feed_kind = state.get("feed_kind")
    comment_hits = int(state.get("comment_hits") or 0)
    vote_status_hits = int(state.get("vote_status_hits") or 0)
    on_vote_tab = is_on_vote_tab_win(panel.hwnd)

    notice_ok = (
        on_notice
        or screen == "notice"
        or feed_kind == "notice"
    ) and not on_vote_tab

    if not notice_ok and not skipped_menu and screen == "unknown" and not on_vote_tab:
        # 메뉴를 거쳐 톡게시판에 들어왔다면 카카오톡 UI 규칙상 첫 화면은 항상
        # 공지 탭이다. 화면 판별(OCR)이 로딩 지연 등으로 아직 신호를 못 찾았을
        # 뿐 투표 탭이 아님은 확인됐으므로(2026-07-06 실측: 실제로는 공지 목록이
        # 이미 열려 있었는데 판별 실패로 에러 처리돼 방을 건너뜀), 에러 대신
        # 공지 탭으로 간주하고 통과시킨다.
        notice_ok = True
        log.add(
            "톡게시판_공지탭_기본값_인정",
            True,
            CHANNEL_LOGIC,
            "화면 판별 실패했지만 메뉴로 진입했고 투표 탭도 아니므로 공지 탭으로 간주",
        )

    return {
        "status": "ok" if notice_ok else "error",
        "error": None if notice_ok else "공지 목록(첫 화면)이 아님 — 투표 탭이거나 미로딩",
        "steps": log.entries,
        "panel_found": True,
        "on_notice_tab": on_notice,
        "screen": screen,
        "feed_kind": feed_kind,
        "comment_hits": comment_hits,
        "vote_status_hits": vote_status_hits,
        "panel_label": getattr(panel, "_label", None),
    }


def open_talkboard(pid: int, room_name: str) -> dict:
    """STEP 3 + 4 — 톡게시판 진입 후 공지 목록 확인."""
    s3 = enter_talkboard_via_menu(pid, room_name)
    if s3.get("status") != "ok":
        return s3
    if s3.get("vote_detail_ready"):
        return {
            **s3,
            "steps": s3.get("steps") or [],
            "on_notice_tab": False,
            "screen": "vote_detail",
        }
    s4 = verify_talkboard_notice_screen(
        pid,
        chat_hwnd=s3.get("chat_hwnd"),
        menu_info=s3.get("menu"),
        menu_pos=s3.get("menu_pos"),
        skipped_menu=bool(s3.get("skipped_menu")),
    )
    steps = list(s3.get("steps") or []) + list(s4.get("steps") or [])
    if s4.get("status") != "ok":
        return {
            **s3,
            **s4,
            "status": "error",
            "steps": steps,
        }
    return {
        "status": "ok",
        "steps": steps,
        "menu": s3.get("menu"),
        "window_title": s3.get("window_title"),
        "on_notice_tab": s4.get("on_notice_tab"),
        "screen": s4.get("screen"),
        "comment_hits": s4.get("comment_hits"),
    }


def open_talkboard_vote_tab(
    pid: int,
    room_name: str,
    *,
    click_vote_tab: bool = True,
    board: Optional[dict] = None,
    board_tab: str = "vote",
    title_patterns: Sequence[str] = (),
) -> dict:
    """
    STEP 3~5 — 톡게시판(공지) 진입 후 (선택) 투표 탭.
    click_vote_tab=False 이면 3+4단계만 수행.
    board를 주면(이미 톡게시판을 열어둔 결과) 3+4단계를 다시 하지 않는다.
    """
    board = board or open_talkboard(pid, room_name)
    if board.get("status") != "ok":
        return board

    if not click_vote_tab:
        return {**board, "vote_tab_clicked": False}

    if board.get("vote_detail_ready"):
        return {
            **board,
            "vote_tab_clicked": False,
            "vote_tab_verified": False,
            "vote_detail_ready": True,
            "status": "ok",
        }

    log = StepLog()
    log.entries = list(board.get("steps") or [])
    menu_info = board.get("menu") or {"pos": (0.0, 0.0)}
    title = board.get("window_title") or room_name

    tab_info = _click_talkboard_vote_tab(
        pid, board_tab=board_tab, title_patterns=title_patterns
    )
    # 클릭 시도만으로는 OK 아님 — 화면이 투표 목록으로 바뀌었는지 검증
    tab_ok = bool(tab_info.get("verified"))
    after = tab_info.get("after") or {}
    before = tab_info.get("before") or {}
    refresh = tab_info.get("list_refresh") or {}
    refresh_note = ""
    if refresh:
        refresh_note = f" | 목록대기={refresh.get('detail')}"
    log.add(
        "투표_탭_클릭",
        tab_ok,
        tab_info.get("channel") or _channel_from_click_method(tab_info.get("method", "")),
        (
            f"method={tab_info.get('method')} pos={tab_info.get('pos')} "
            f"(탭={tab_info.get('label') or '투표'}) 검증="
            f"공지마커 {before.get('notice_hits')}→{after.get('notice_hits')}, "
            f"투표제목 {before.get('vote_count')}→{after.get('vote_count')}"
            + refresh_note
            + (f" | {tab_info.get('error')}" if not tab_ok and tab_info.get("error") else "")
        ),
    )
    if not tab_ok:
        log.add(
            "투표_탭_검증",
            False,
            CHANNEL_LOGIC,
            tab_info.get("error") or "UIA 검증 실패 — 클릭은 계속 진행",
        )

    # 일정 제목에는 '공감'/'투표'가 없다(하트방 '11/20 하트만 링크는 최대 2개').
    # 패턴 없이 읽으면 목록이 빈 것으로 보고 탭을 좌우로 옮겨 일정에서 벗어난다.
    lookup_patterns: Sequence[str] = tuple(title_patterns)
    panel_votes = [
        t for _e, t, _y in list_talkboard_votes(pid, title_patterns=lookup_patterns)
    ]
    if not panel_votes and not lookup_patterns:
        panel_votes = [
            t
            for _e, t, _y in list_talkboard_votes(
                pid, title_patterns=list(VOTE_CARD_HINTS)
            )
        ]

    # 검증된 투표 탭 시그니처의 제목 목록 우선
    sig_titles = (tab_info.get("after") or {}).get("vote_titles") or []
    if not panel_votes and sig_titles:
        panel_votes = list(sig_titles)

    # 탭은 맞는데 목록만 비면(네트워크) 한 번 더 대기·탭 새로고침.
    # 일정 탭에서 왼쪽 키는 공지로 돌아가므로 여기서는 누르지 않는다.
    if not panel_votes and board_tab != "schedule":
        waited = _wait_vote_list(pid)
        log.add(
            "투표_목록_새로고침",
            waited["ok"],
            CHANNEL_KEYBOARD,
            waited.get("detail") or "",
        )
        if waited["ok"]:
            tab_info["after"] = {
                "notice_hits": waited["signature"].get("notice_hits", 0),
                "vote_count": waited["signature"].get("vote_count", 0),
                "vote_titles": list(waited["signature"].get("vote_titles") or [])[:20],
            }
            panel_votes = list(waited["signature"].get("vote_titles") or [])
            if not panel_votes:
                panel_votes = [
                    t
                    for _e, t, _y in list_talkboard_votes(
                        pid, title_patterns=lookup_patterns
                    )
                ]

    geo_cards = list_talkboard_votes(pid, title_patterns=lookup_patterns)
    has_geo = any(str(t).startswith("__row_") for _e, t, _y in geo_cards)
    list_ok = bool(panel_votes) or has_geo
    log.add(
        "투표_목록_조회",
        list_ok,
        CHANNEL_AX,
        f"텍스트 {len(panel_votes)}건 · geometry {len(geo_cards)}행",
    )

    # 탭 전환 검증도 실패하고 투표 목록도 못 찾았다면 여전히 공지 탭일 위험 — 에러로 보고
    status = "ok" if (tab_ok or list_ok) else "error"
    if status == "error":
        log.add(
            "투표_탭_최종판정",
            False,
            CHANNEL_LOGIC,
            "탭 전환 검증 실패 + 투표 목록도 비어 있음 — 공지 탭에 머물러 있을 가능성",
        )

    return {
        "status": status,
        "steps": log.entries,
        "menu": menu_info,
        "tab": tab_info,
        "vote_tab_clicked": True,
        "vote_tab_verified": tab_ok,
        "vote_previews": panel_votes[:20] if panel_votes else [c[1] for c in geo_cards[:8]],
        "window_title": title,
    }


def _message_scroll(chat_root: Any) -> Optional[Any]:
    scrolls = find_all(chat_root, roles=["AXScrollArea"], max_depth=10)
    for n in scrolls:
        for ch in (_ax_get(n.element, "AXChildren") or []):
            if read_node(ch).role in ("AXTable", "AXOutline", "AXList"):
                return n
    return scrolls[0] if scrolls else None


def _scroll_chat(chat_root: Any, rounds: int, pause: float) -> None:
    scroll = _message_scroll(chat_root)
    if not scroll:
        return
    for _ in range(rounds):
        scroll_down(scroll.element)
        time.sleep(pause)


def _element_y(element: Any) -> float:
    center = element_center(element)
    return center[1] if center else 0.0


# OCR이 title_patterns에 흔히 쓰이는 "★"를 "*"·"十"·"☆" 등으로 다르게
# 읽는 경우가 있어(2026-07-07 실사용자 로그 확인), 비교 전에 정규화한다 —
# `platform/win/talkboard._normalize_stars`와 동일한 규칙.
_STAR_CONFUSION_MAP = str.maketrans({"★": "*", "☆": "*", "✻": "*", "✳": "*", "十": "*"})


def _normalize_stars(text: str) -> str:
    return text.translate(_STAR_CONFUSION_MAP)


# count>1(다중 투표 카드) 방 중 OCR 품질이 유독 나쁜 화면에서는 "★" 외에도
# "체류"→"제류" 처럼 문자 단위 오독이 곳곳에서 산발적으로 나타나(2026-07-07
# 실사용자 로그), 정규화한 정확 일치로도 계속 실패했다. difflib 기반 퍼지
# 매칭으로 바꿔 이런 산발적 오독을 통째로 흡수한다 —
# `platform/win/talkboard._TITLE_MATCH_MIN_RATIO`와 동일하게 0.6을 기준으로
# 삼음(`find_phrase_pos`의 기존 관례 min_ratio=0.6과 동일).
_PATTERN_MATCH_MIN_RATIO = 0.6


def _pattern_match_ratio(pattern: str, text: str) -> float:
    """
    패턴이 text 안에 (오독을 감안해) 얼마나 들어있는지 0~1로 반환.

    2026-07-08 실사용자 로그로 회귀 발견: 최초 구현은 `SequenceMatcher(pattern,
    text).ratio()` — 두 문자열 **전체**의 유사도라, text가 "07/08 수요일
    공감&투표"처럼 패턴("공감&투표") 앞에 날짜·요일이 붙어 길어지기만 해도
    비율이 낮아져(실측 0.5) 완전히 정확한 매칭인데도 임계값 미달로 탈락했다.
    "text가 pattern을 포함하는가"를 보려는 것이므로 **패턴 글자 수 대비
    매칭된 글자 수의 비율**로 바꾼다 — 자세한 설명은
    `platform/win/talkboard._pattern_match_ratio` 참고(동일 로직).
    """
    np_ = _normalize_stars(pattern)
    if not np_:
        return 0.0
    nt = _normalize_stars(text)
    matcher = difflib.SequenceMatcher(None, np_, nt)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return matched / len(np_)


def _matches_patterns(text: str, patterns: Sequence[str]) -> bool:
    if not patterns:
        return any(h in text for h in VOTE_CARD_HINTS)
    return any(
        _pattern_match_ratio(p, text) >= _PATTERN_MATCH_MIN_RATIO for p in patterns
    )


def list_vote_cards(
    chat_root: Any,
    *,
    title_patterns: Sequence[str],
    chat_scroll_rounds: int = 18,
    chat_scroll_pause: float = 0.15,
) -> List[tuple[Any, str, float]]:
    """채팅에서 투표 카드 (element, title, y) 목록. y 큰 쪽 = 화면 아래 = 최근."""
    _scroll_chat(chat_root, chat_scroll_rounds, chat_scroll_pause)

    seen: set[str] = set()
    cards: List[tuple[Any, str, float]] = []
    for element, val in iter_static_text_values(chat_root, max_depth=14):
        text = val.strip()
        if len(text) < 3 or text in seen:
            continue
        if text in ("투표하러 가기", "참여", "투표"):
            continue
        if not _matches_patterns(text, title_patterns):
            continue
        # 제목 형태: Q. … / 공감&투표 / 패턴 포함 긴 제목
        if title_patterns:
            if not any(p in text for p in title_patterns):
                continue
        elif not any(h in text for h in VOTE_CARD_HINTS):
            continue

        seen.add(text)
        cards.append((element, text, _element_y(element)))

    # 최근(화면 위, y 작음) 우선
    cards.sort(key=lambda c: c[2])
    return cards


_VOTE_TITLE_DATE_RE = re.compile(
    r"(\d{1,2})\s*/\s*(\d{1,2})"
    r"|(\d{1,2})\s*월\s*(\d{1,2})(?!\d)"
    r"|(?<!\d)(\d{1,2})\s*\.\s*(\d{1,2})(?!\d)"
)


def _vote_title_date(title: str) -> Optional[str]:
    """투표 제목의 날짜를 "MM/DD"로. "11/15"·"11월 15일"·"11.15". 없으면 None."""
    m = _VOTE_TITLE_DATE_RE.search(title or "")
    if not m:
        return None
    month, day = next(
        (m.group(i), m.group(i + 1)) for i in (1, 3, 5) if m.group(i)
    )
    return f"{int(month):02d}/{int(day):02d}"


def _title_has_target_date(title: str, date_labels: Sequence[str]) -> bool:
    """'11/23'과 '11월 23일'을 같은 날로 본다."""
    if any(lbl in (title or "") for lbl in date_labels):
        return True
    found = _vote_title_date(title)
    if not found:
        return False

    def key(label: str) -> str:
        m = re.match(r"(\d{1,2})/(\d{1,2})$", label.strip())
        if not m:
            return label.strip()
        return f"{int(m.group(1)):02d}/{int(m.group(2)):02d}"

    found_key = key(found)
    return any(key(lbl) == found_key for lbl in date_labels)


def select_vote_cards(
    cards: List[tuple[Any, str, float]],
    settings: VoteSettings,
    *,
    newest_at_bottom: bool = False,
) -> List[tuple[Any, str]]:
    """
    패턴·개수 규칙으로 대상 투표 선정. cards 는 화면 위→아래 순.
    투표 탭은 위가 최신이다. 일정 탭은 아래가 최신이라 newest_at_bottom 을 켠다.
    title_patterns 가 여러 개면 패턴마다 최신 1개씩 (공감1·공감2 등).
    """
    if cards and str(cards[0][1]).startswith("__row_"):
        if newest_at_bottom:
            el, title, _y = cards[-1]
            return [(el, title)]
        idx = settings.effective_row_index()
        if idx < len(cards):
            el, title, _y = cards[idx]
            return [(el, title)]
        return []

    # count>1(다중 패턴) 방에서는 이 지름길을 타면 안 된다 — 패턴 중
    # 아무거나 하나만 맞아도 화면에서 가장 먼저 보이는 카드 1개만 반환해
    # 버려서, 예를 들어 patterns=['공감1','공감2']인 방에서 화면상 더
    # 위에 있는 카드가 우연히 '공감2'면 '공감1' 대신 '공감2'가 뽑히는
    # 사고가 있었다(2026-07-10 실사용자 로그로 확인 — 51번 방에서 공감1을
    # 요청했는데 공감2 상세로 들어감). count==1일 때만(기존 1~4번방처럼
    # 패턴 하나·투표 하나인 경우) 이 지름길을 쓰고, 그 외엔 아래 패턴별
    # 최적 매칭 로직으로 넘어간다.
    date_labels = settings.target_date_labels()
    if date_labels and settings.effective_count() == 1:
        patterns = settings.title_patterns
        ordered = list(reversed(cards)) if newest_at_bottom else cards
        date_only = None
        for el, title, _y in ordered:
            if not _title_has_target_date(title, date_labels):
                continue
            if patterns and not _matches_patterns(title, patterns):
                # 1·2·3포 일정은 '11월 23일 월요일'처럼 이름 없이 날짜만 있다.
                if newest_at_bottom and date_only is None:
                    date_only = (el, title)
                continue
            return [(el, title)]
        if date_only is not None:
            return [date_only]

    patterns = settings.title_patterns
    if not patterns:
        return [(c[0], c[1]) for c in cards[:1]]

    count = settings.effective_count()
    selected: List[tuple[Any, str]] = []
    used: set[str] = set()

    # 대상 날짜가 정해져 있으면 제목의 날짜가 그 날짜인 카드에서만 고른다.
    # 같은 이름의 투표가 날마다 올라오고(전날 밤이면 내일 투표가 목록 맨 위),
    # 이름이 거의 같은 다른 종류(「…공감+2분체류」와 「…공감+댓글」)도 섞여
    # 있어, 날짜를 안 보면 가장 위에 있는 다른 날 투표가 뽑혔다(2026-11-15
    # 실측·사용자 확인). 다른 날짜로 읽힌 카드는 후보에서 뺀다. 날짜를 못
    # 읽은 카드는 남겨 두되(상세 화면에서 날짜를 다시 확인한다), 패턴 유사도가
    # 같으면 대상 날짜가 확인된 카드를 먼저 고른다.
    dated = {title: _vote_title_date(title) for _el, title, _y in cards}
    use_date = bool(date_labels) and any(dated.values())
    pool = [c for c in cards if not use_date or dated[c[1]] is None or dated[c[1]] in date_labels]

    for pattern in patterns:
        if len(selected) >= count:
            break
        # 정확 일치(정규화 포함) 대신 유사도 기반 최적 매칭을 쓴다 — OCR이
        # "체류"→"제류"처럼 산발적으로 오독하는 화면에서는 정확 일치가
        # 계속 실패했다(2026-07-07 실사용자 로그). 후보 중 이 패턴과 가장
        # 비슷한 것을 고르고, 임계값을 못 넘으면 이 패턴은 매칭 없음으로
        # 둔다(오답을 억지로 고르는 것보다 안전).
        best_el = None
        best_title: Optional[str] = None
        best_key = (0.0, False)
        for el, title, _y in pool:
            if title in used:
                continue
            key = (_pattern_match_ratio(pattern, title), dated[title] is not None)
            if key > best_key:
                best_key = key
                best_el, best_title = el, title
        if best_title is not None and best_key[0] >= _PATTERN_MATCH_MIN_RATIO:
            selected.append((best_el, best_title))
            used.add(best_title)

    if len(selected) < count and not use_date:
        for el, title, _y in cards:
            if title in used:
                continue
            if _matches_patterns(title, patterns):
                selected.append((el, title))
                used.add(title)
                if len(selected) >= count:
                    break

    return selected[:count]


def _is_vote_list_visible(pid: int, title_patterns: Sequence[str]) -> bool:
    """투표 상세가 아니고 톡게시판 투표 목록이 보이는지."""
    if _vote_detail_open(pid):
        return False
    cards = list_talkboard_votes(pid, title_patterns=title_patterns or ())
    return bool(cards)


def _click_detail_back(pid: int) -> bool:
    """상세 ← 를 Tab×3 다음 Space로 누른다. 상세 OCR 성공 여부와 무관하다."""
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return False
    panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
    hwnd = getattr(panel, "hwnd", None) if panel else None
    if not hwnd:
        return False
    from kakaotalk_rpa.platform.win.talkboard import click_detail_back_win

    return click_detail_back_win(
        hwnd,
        pid=pid,
        chat_hwnd=_session_chat_hwnd,
        allow_esc=False,
    )


def close_vote_detail_to_list(pid: int, *, max_esc: int = 3) -> bool:
    """투표 상세 → 목록 복귀 (톡게시판 유지).

    댓글을 끝까지 불러온 뒤에는 '이전 댓글 보기'가 화면에 없어 상세로
    인식되지 않는다. 그때는 Esc가 나가지 않고 상세에 남는다(2026-11-16
    15:59 로그). 왼쪽 위 ← 는 그 화면에서도 목록으로 돌아간다.
    """
    if _click_detail_back(pid):
        _invalidate_talkboard_ocr(pid)
        return True
    # Windows가 아니거나 패널 hwnd를 못 찾을 때만 Esc.
    if _session_chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
        except Exception:
            pass
    else:
        activate_app(pid)
    for _ in range(max_esc):
        if not _vote_detail_open(pid):
            return True
        press_shortcut(ESCAPE_KEY)
        time.sleep(WAIT_AFTER_ESC)
    return not _vote_detail_open(pid)


def _invalidate_talkboard_ocr(pid: int) -> None:
    panel = _talkboard_panel(pid)
    hwnd = getattr(panel, "hwnd", None) if panel else None
    if not hwnd:
        return
    try:
        from kakaotalk_rpa.platform.win.ocr import invalidate

        invalidate(hwnd)
    except Exception:
        pass


def _talkboard_still_open(pid: int) -> bool:
    try:
        from kakaotalk_rpa.platform.win.talkboard import is_talkboard_open

        return is_talkboard_open(pid, chat_hwnd=_session_chat_hwnd)
    except Exception:
        return False


def _ensure_on_vote_list(
    pid: int,
    room_name: str,
    title_patterns: Sequence[str],
    log: StepLog,
    prefix: str,
    *,
    board_tab: str = "vote",
) -> bool:
    """다음 투표 클릭 전 목록 화면 보장.

    상세를 닫은 직후 OCR이 목록을 한 번 놓치면, 예전에는 톡게시판을 Esc로
    닫고 채팅방부터 다시 열었다. 게시판이 열려 있으면 왼쪽 위 ← 로 목록에
    돌아간다. 상세 OCR은 댓글을 다 연 뒤에 실패하므로, 목록이 아니면
    인식 결과와 상관없이 ← 를 누른다.
    """
    from kakaotalk_rpa.console import trace

    _invalidate_talkboard_ocr(pid)
    if _is_vote_list_visible(pid, title_patterns):
        return True
    # 직전 투표의 뒤로가기 클릭이 목록 렌더보다 빠를 수 있다. 한 번 더 보고 누른다.
    time.sleep(0.4)
    _invalidate_talkboard_ocr(pid)
    if _is_vote_list_visible(pid, title_patterns):
        return True

    trace(f"{prefix} 목록이 아님 — 상세 뒤로가기로 목록 복귀")
    close_vote_detail_to_list(pid)
    _invalidate_talkboard_ocr(pid)
    if _is_vote_list_visible(pid, title_patterns):
        log.add(
            f"{prefix}_목록_복귀",
            True,
            CHANNEL_MOUSE,
            "뒤로가기로 상세→목록",
        )
        return True

    if _talkboard_still_open(pid):
        panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
        hwnd = getattr(panel, "hwnd", None) if panel else None
        screen = ""
        if hwnd:
            try:
                from kakaotalk_rpa.platform.win.talkboard import (
                    talkboard_screen_state_win,
                )

                screen = talkboard_screen_state_win(hwnd).get("screen") or ""
            except Exception:
                screen = ""
        # 공지 탭에 있을 때만 투표 탭을 누른다. 상세 헤더의 '상세보기' 글자를
        # 투표 탭 좌표로 찍으면 목록으로 돌아가지 않는다(2026-11-16 16:01 로그).
        # 일정 탭 방은 댓글 수 때문에 공지로 보여도 일정 탭을 다시 누른다.
        if hwnd and (board_tab == "schedule" or screen == "notice"):
            tab_name = "일정" if board_tab == "schedule" else "투표"
            trace(f"{prefix} 톡게시판 목록이 아님 — 닫지 않고 {tab_name} 탭만 누름")
            if board_tab == "schedule":
                from kakaotalk_rpa.platform.win.talkboard import (
                    ensure_talkboard_schedule_tab_win,
                )

                ensure_talkboard_schedule_tab_win(
                    pid,
                    hwnd,
                    title_patterns=title_patterns,
                    chat_hwnd=_session_chat_hwnd,
                )
            else:
                from kakaotalk_rpa.platform.win.talkboard import (
                    ensure_talkboard_vote_tab_win,
                )

                ensure_talkboard_vote_tab_win(pid, hwnd, chat_hwnd=_session_chat_hwnd)
            _invalidate_talkboard_ocr(pid)
            if _is_vote_list_visible(pid, title_patterns):
                log.add(
                    f"{prefix}_목록_유지",
                    True,
                    CHANNEL_LOGIC,
                    f"{tab_name} 탭에서 목록 확인",
                )
                return True
        log.add(
            f"{prefix}_목록_유지",
            False,
            CHANNEL_MOUSE,
            "뒤로가기 후에도 목록 OCR 실패 — 재오픈 생략",
        )
        return False

    board = open_talkboard_vote_tab(
        pid,
        room_name,
        board_tab=board_tab,
        title_patterns=title_patterns,
    )
    log.entries.extend(board.get("steps") or [])
    ok = board.get("status") == "ok" and _is_vote_list_visible(pid, title_patterns)
    tab_name = "일정탭" if board_tab == "schedule" else "투표탭"
    log.add(
        f"{prefix}_목록_재진입",
        ok,
        CHANNEL_LOGIC,
        f"톡게시판·{tab_name} 재오픈" if ok else (board.get("error") or "목록 미표시"),
    )
    return ok


def close_vote_panel(pid: int) -> bool:
    return close_vote_detail_to_list(pid)


def _close_room_after_extraction(pid: int, room_name: str) -> dict:
    """
    한 방의 투표 URL 추출이 끝난 뒤 톡게시판·채팅창을 안전하게 닫는다
    (2026-07-06, 사용자 제안).

    다음 방에 들어갈 때 `enter_talkboard_via_menu`가 "이미 열려 있는 톡게시판을
    정리"해야 하는 상황을 만나면, Esc 연타 등 위험한 경로를 타면서 카카오톡이
    죽는 사례를 실측으로 여러 번 확인했다(2026-07-06). 방을 다 처리한 직후
    바로 정리해두면 다음 방은 항상 깨끗한 상태에서 시작해 그 위험한 경로 자체를
    안 타게 된다.

    포커스 스틸링이나 키 입력 없이 WM_CLOSE만 사용 — 가장 안전한 방식이다
    (실제로 창의 X 버튼을 누르는 것과 동일).

    닫기 전에 실제 포커스된 창이 뭔지 로그로 남기고(2026-07-09 사용자 요청
    — "닫기 전에 포커스된 창이 어떤 창인지 확인하고 닫으면 좋을 듯"), 닫으려는
    hwnd가 혹시라도 "카카오톡" 메인 창 자신으로 잘못 판별됐으면 닫지 않고
    건너뛴다 — WM_CLOSE는 포커스와 무관하게 지정한 hwnd에만 가므로 이 함수
    자체가 엉뚱한 창을 닫을 위험은 낮지만, `find_talkboard_panel`이
    `_session_chat_hwnd`가 없을 때 현재 포커스(GetForegroundWindow)를 힌트로
    쓰는 폴백이 있어(예: 메인 창에 포커스가 가 있는 상태로 호출되면) 최후의
    안전장치로 둔다.
    """
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return {"closed": False, "method": "skip"}

    import win32con
    import win32gui

    from kakaotalk_rpa.console import trace
    from kakaotalk_rpa.platform.win.talkboard import (
        _top_level_eva_hwnd,
        find_talkboard_panel,
    )

    def _is_main_window(hwnd: Optional[int]) -> bool:
        if not hwnd:
            return False
        try:
            return win32gui.GetWindowText(hwnd).strip() == "카카오톡"
        except Exception:
            return False

    def _wait_until_closed(hwnd: int, *, timeout: float = 1.5) -> bool:
        """
        WM_CLOSE는 비동기라, 보내자마자 고정 sleep만 하고 넘어가면 창이 실제로
        사라지기 전에 다음 방 처리가 시작될 수 있다(2026-07-10 실사용자 로그 —
        이 방 정리 직후 다음 방의 목록 더블클릭이 아직 안 사라진 이전 창에
        먹혀 새 방이 전혀 안 열리는 사고로 이어짐). 실제로 창이 사라질 때까지
        폴링한다.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not win32gui.IsWindow(hwnd):
                return True
            time.sleep(0.05)
        return not win32gui.IsWindow(hwnd)

    try:
        fg = win32gui.GetForegroundWindow()
        fg_text = win32gui.GetWindowText(fg) if fg else ""
    except Exception:
        fg, fg_text = None, ""
    trace(f"방_정리 시작 — 현재 포커스된 창='{fg_text}'(hwnd={fg})")

    resolved_chat = _session_chat_hwnd
    talkboard_closed = False
    chat_closed = False

    try:
        panel = find_talkboard_panel(pid, chat_hwnd=resolved_chat)
        if panel and hasattr(panel, "hwnd"):
            shell = _top_level_eva_hwnd(panel.hwnd)
            if shell and win32gui.IsWindow(shell):
                if _is_main_window(shell):
                    trace("방_정리 — 톡게시판으로 판별된 hwnd가 메인 창이라 닫지 않고 건너뜀")
                else:
                    win32gui.PostMessage(shell, win32con.WM_CLOSE, 0, 0)
                    talkboard_closed = _wait_until_closed(shell)
    except Exception:
        pass

    try:
        if resolved_chat and win32gui.IsWindow(resolved_chat):
            if _is_main_window(resolved_chat):
                trace("방_정리 — 채팅창으로 판별된 hwnd가 메인 창이라 닫지 않고 건너뜀")
            else:
                win32gui.PostMessage(resolved_chat, win32con.WM_CLOSE, 0, 0)
                chat_closed = _wait_until_closed(resolved_chat)
    except Exception:
        pass

    _set_session_chat_hwnd(None)
    return {"closed": True, "talkboard_closed": talkboard_closed, "chat_closed": chat_closed}


def _find_prev_comment_button(root: Any) -> Optional[tuple[Any, tuple[float, float]]]:
    """이전 댓글 보기 — (element, center). 경량 스캔."""
    for _role, blob, center, el in _iter_ax(root, max_depth=6, limit=300):
        if not center or PREV_COMMENT_LABEL not in blob:
            continue
        return el, center

    # Windows: 톡게시판은 커스텀 렌더링이라 AX로는 버튼을 못 찾는 경우가
    # 대부분이다(2026-07-06 실측 확인). 그 상태로 계속 진행하면 버튼을
    # 못 찾았다는 걸 모른 채 화면 중앙 등 엉뚱한 위치(댓글 속 링크 등)를
    # 클릭하게 되는 위험이 있어, OCR로 "이전 댓글 보기" 문구 위치를 찾는다.
    hwnd = getattr(root, "hwnd", None)
    if hwnd:
        try:
            from kakaotalk_rpa.platform.win.ocr import find_prev_comment_button_pos

            # find_phrase_pos(문구 전체 퍼지 매칭)는 winocr이 시각적으로 한
            # 줄인 텍스트를 두 조각으로 쪼개는 경우(2026-07-06 실측) 부분
            # 매칭만 되어 클릭 좌표가 어긋날 수 있었다(사용자 관찰: 버튼이
            # 매번 위/아래로 튀는 것처럼 보임, "다시 투표하기" 등 엉뚱한
            # 요소가 클릭됨). "댓글"·"보기"가 같은/인접 줄에 함께 있는지로
            # 판별하는 find_prev_comment_button_pos가 더 안정적이다.
            found = find_prev_comment_button_pos(hwnd)
            if found:
                pos, _count = found
                return None, pos
        except Exception:
            pass
    return None


def _find_prev_comment_button_with_count(
    root: Any,
) -> tuple[Optional[tuple[Any, tuple[float, float]]], Optional[int]]:
    """
    이전 댓글 보기 버튼 (element_or_None, center) + 남은 개수(읽을 수 있으면).

    1단계("이전 댓글 보기" 전체 로드) 종료 판단에 쓴다 — 버튼을 못 찾은 게
    "다 로드됨"인지 "일시적으로 인식만 실패"인지, 남은 개수를 알면 훨씬
    확실하게 구분할 수 있다(2026-07-06 사용자 지적: 46→6까지만 클릭되고
    한 번 더 클릭됐어야 하는 사례).
    """
    hwnd = getattr(root, "hwnd", None)
    if hwnd:
        try:
            from kakaotalk_rpa.platform.win.ocr import find_prev_comment_button_pos

            found = find_prev_comment_button_pos(hwnd)
            if found:
                pos, count = found
                return (None, pos), count
        except Exception:
            pass
    return _find_prev_comment_button(root), None


def _click_prev_comment_button(pid: int) -> bool:
    """이전 댓글 보기 — 좌표 클릭만 (AXPress/ancestor 탐색은 지연 큼)."""
    activate_app(pid)
    for root in _vote_harvest_roots(pid):
        found = _find_prev_comment_button(root)
        if not found:
            continue
        _btn, center = found
        click_at(center[0], center[1])
        return True
    return False


def _comment_seq_numbers(pid: int) -> List[int]:
    """댓글 순번 후보 (투표 패널/창만)."""
    nums: List[int] = []
    for root in _vote_harvest_roots(pid):
        for _role, blob, _center, _el in _iter_ax(root, max_depth=7, limit=400):
            t = blob.strip()
            if SEQ_ONLY.match(t):
                n = int(t)
                if 1 <= n <= 9999:
                    nums.append(n)
    return nums


def _has_comment_seq_one(pid: int) -> bool:
    """순번 1이 '댓글 순번'으로 보이는지 — 주변에 2,3 등 연속 순번이 있을 때만.

    단, 화면에 보이는 순번이 1 하나뿐이면(nums == [1]) 댓글이 정확히 1개인
    경우일 수 있으므로 인정한다 — 호출부에서 '이전 댓글 보기' 버튼도 없을 때만
    같이 확인하므로, 이 경우 오탐(투표 항목 등)이어도 안전하게 걸러진다.
    """
    nums = sorted(set(_comment_seq_numbers(pid)))
    if 1 not in nums:
        return False
    if len(nums) == 1:
        return True
    # 1과 함께 다른 숫자가 보이면 2~5(연속 순번)일 때만 인정
    return any(n in nums for n in (2, 3, 4, 5))


def _has_prev_comment_button(pid: int) -> bool:
    return any(_find_prev_comment_button(r) for r in _vote_harvest_roots(pid))


def _vote_panel_center(pid: int) -> Optional[tuple[float, float]]:
    """투표/톡게시판 패널 중앙 (마우스 스크롤용)."""
    panel = _talkboard_panel(pid)
    if panel:
        c = element_center(panel)
        if c:
            return c
    for win in _all_windows(pid):
        title = _ax_str(_ax_get(win, "AXTitle")).strip()
        if not title or title == "카카오톡":
            continue
        center = element_center(win)
        if center:
            return center
    return None


def _merge_urls_into(
    ordered: List[str], seen: set[str], urls: Sequence[str]
) -> int:
    added = 0
    for u in urls:
        key = u.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(u)
        added += 1
    return added


def _harvest_urls_snapshot(pid: int) -> List[str]:
    """현재 AX 트리에 보이는 URL만 (가상 스크롤 — 한 시점 스냅샷)."""
    urls: List[str] = []
    for root in _vote_harvest_roots(pid):
        urls.extend(_collect_urls_from_root(root))
    return urls


def load_comments_and_harvest_urls(
    pid: int,
    *,
    max_clicks: int = MAX_PREV_COMMENT_CLICKS,
    pause_sec: float = WAIT_PREV_COMMENT,
) -> dict:
    """
    이전 댓글 로드 + URL 수집을 동시에.
    카카오톡 AX는 '이전 댓글 보기' 클릭마다 새로 불러온 배치만 남기므로,
    클릭 직후 매번 스냅샷을 누적해야 전체 URL을 모을 수 있음.
    """
    activate_app(pid)
    ordered: List[str] = []
    seen: set[str] = set()
    video_by_key: dict[str, str] = {}
    clip_history: List[str] = []
    clicks = 0
    harvest_passes = 0
    min_seq: Optional[int] = None
    miss = 0

    panel = _talkboard_panel(pid)

    def absorb(*, waits: Sequence[float] = ()) -> int:
        nonlocal harvest_passes
        added = 0
        delays = waits or (0.0,)
        for delay in delays:
            if delay > 0:
                time.sleep(delay)
            harvest_passes += 1
            added += _merge_urls_into(ordered, seen, _harvest_urls_snapshot(pid))
        return added

    # 최신 댓글(첫 화면) — 클릭 전에 수집
    absorb(waits=(0.18, 0.12))

    for i in range(max_clicks):
        if panel is None or i % 5 == 0:
            panel = _talkboard_panel(pid)
        root = panel
        if not root:
            break

        found = _find_prev_comment_button(root)
        if not found:
            center = _vote_comment_scroll_center(pid)
            if center:
                mouse_scroll_at(center[0], center[1], lines=4, times=2)
                time.sleep(0.08)
            found = _find_prev_comment_button(root)
        if not found:
            miss += 1
            if miss >= 4:
                break
            continue
        miss = 0

        _btn, pos = found
        click_at(pos[0], pos[1])
        clicks += 1

        # 클릭 직후 AX에 새 배치만 잠깐 노출 → 즉시 여러 번 스냅샷
        absorb(waits=(pause_sec, 0.12, 0.1))

        seqs = _comment_seq_numbers(pid)
        if seqs:
            cur_min = min(seqs)
            min_seq = cur_min if min_seq is None else min(min_seq, cur_min)

        if _has_comment_seq_one(pid) and not _find_prev_comment_button(root):
            break

    # 마지막 배치(순번 1 근처) 한 번 더
    absorb(waits=(0.15,))

    seqs = _comment_seq_numbers(pid)
    if seqs:
        min_seq = min(seqs) if min_seq is None else min(min_seq, min(seqs))

    return {
        "prev_comment_clicks": clicks,
        "min_seq_seen": min_seq,
        "urls": ordered,
        "harvest_passes": harvest_passes,
        "url_count": len(ordered),
    }


def load_all_comments(
    pid: int,
    *,
    max_clicks: int = MAX_PREV_COMMENT_CLICKS,
    pause_sec: float = WAIT_PREV_COMMENT,
) -> dict:
    """「이전 댓글 보기」 클릭만 (URL 수집 없음)."""
    info = load_comments_and_harvest_urls(
        pid, max_clicks=max_clicks, pause_sec=pause_sec
    )
    return {
        "prev_comment_clicks": info["prev_comment_clicks"],
        "min_seq_seen": info["min_seq_seen"],
    }


# 실측(2026-07-06, 클릭으로 정확히 확인된 URL 20여 건 전수 확인)한 네이버
# 게시글 번호(postId)는 예외 없이 전부 정확히 12자리였다. 범위를 넉넉하게
# 두면 blogId 숫자와 합쳐진 값(예: "1982"+"223355323" = 13자리)을 그럴듯한
# 번호로 오인할 위험이 있어, 정확히 12자리인 경우만 신뢰한다.
_POST_ID_LEN = 12
# "클립"(짧은 폼) 게시글(.../{blogId}/clip/{번호} 형태, 2026-07-08 사용자
# 제보)의 번호는 실측 소수 표본(클릭으로 확인된 7건)상 전부 정확히 8자리
# 였다 — 12자리만큼 표본이 많지 않아 확신은 덜하지만, 이 형태를 아예 인식
# 못 하면(이전 버그) 캐시 학습·조회가 전혀 안 되므로 우선 지원한다. "clip"
# 표시가 text에 있을 때만 시도해 일반 12자리 판정과 섞이지 않게 한다.
_CLIP_POST_ID_LEN = 8
_DIGITS_RE = re.compile(r"\d+")
# "clip"의 l이 OCR에서 대문자 I로 자주 오인식된다(l/I 혼동, 이 세션 내내
# 확인된 패턴) — "cIip"처럼 나와도 "클립" 글로 인식하도록 관대하게 잡는다.
_CLIP_MARKER_RE = re.compile(r"c[lI]ip", re.I)


def _extract_trailing_post_id(words: List[str], *, text: str = "") -> tuple[Optional[str], bool]:
    """
    OCR 단어 목록에서 마지막 게시글 번호를 추출한다. (post_id, is_clip) 반환.

    text를 통째로 이어붙인 뒤 정규식으로 숫자를 뽑으면, 중간의 "/"·"_" 같은
    구분자를 OCR이 놓쳤을 때 blogId 속 숫자(예: "sunny1982_"의 "1982")와 실제
    게시글 번호가 이어져 "1982223355323"(13자리, 완전히 다른 값)처럼 되어버리는
    사례를 실측으로 확인했다. 그래서 이어붙이지 않고 **개별 단어** 단위로 정확히
    12자리(일반 글)/8자리("클립" 글, text에 "clip"이 보일 때만)인 순수 숫자만
    찾는다 — 맞는 게 없으면(OCR이 번호를 여러 조각으로 쪼갰거나 붙여버린 경우)
    None을 반환해 호출부가 안전하게 클릭 확인으로 넘어가게 한다(틀린 번호를
    만드는 것보다 안전).

    쿼리스트링형(`PostView.naver?blogId=...&logNo=...`, 2026-07-13 사용자
    제보)은 게시글 번호가 `logNo=` 파라미터로 명시돼 있어, 자릿수를 추정할
    필요 없이 그대로 뽑을 수 있다 — 길이 가정(12자리/8자리)보다 더
    정확하므로 이 형태부터 우선 확인한다.
    """
    m = _URL_QUERY_POST_ID_RE.search(text)
    if m:
        return m.group(1), False

    for raw in reversed(words):
        for m in _DIGITS_RE.findall(raw):
            if len(m) == _POST_ID_LEN:
                return m, False
    if _CLIP_MARKER_RE.search(text):
        for raw in reversed(words):
            for m in _DIGITS_RE.findall(raw):
                if len(m) == _CLIP_POST_ID_LEN:
                    return m, True
    return None, False


# OCR이 "naver.com"을 알아보기 힘든 문자로 깨뜨려 읽는 경우가 실측으로
# 반복 확인됨(2026-07-08 사용자 제보) — 예: "na`.『e貳이TI", "nave貳이TI",
# "na`.ge貳이TI", "na`.『er.c이TI" 등, 항상 "na"로 시작해 "이TI"로 끝나는
# 사이에 알아볼 수 없는 문자가 낀다(처음엔 "貳이TI"로 좁게 잡았다가, 새
# 변형("er.c이TI")이 실측으로 또 확인돼 공통부인 "이TI"로 넓힘). blog_id를
# 추출하기 전에 이 패턴을 "naver.com"으로 미리 정규화해두면 (원래는
# "URL_ID_추출_실패"로 끝나 무조건 클릭했을 행도) 캐시 조회를 시도할 수
# 있게 된다. 새로운 오인식 패턴이 확인되면 이 표에 추가하면 된다.
_OCR_MISREAD_PATTERNS: List[tuple] = [
    (re.compile(r"na[^/\s]*이TI"), "naver.com"),
]


def _normalize_ocr_misreads(text: str) -> str:
    for pattern, repl in _OCR_MISREAD_PATTERNS:
        text = pattern.sub(repl, text)
    return text


# blog_id는 postId와 달리 위치(도메인 뒤·postId 앞)로만 구분 가능해 단어
# 단위로는 뽑을 수 없다 — 이어붙인 text에서 정규식으로 찾는다. OCR 오독으로
# 100% 정확하진 않지만(l/I/1, O/o/0 등), 클릭 없이 캐시(blogger_cache)와
# 대조하는 참고용 후보로만 쓴다(사용자 설명: "OCR 인식률을 높이면서 모든
# URL을 OCR로 처리하지 않기 위한 로직"). "클립" 글(.../{id}/clip/{번호})도
# blog_id 자체는 동일한 위치에 있으므로 "clip/" 접두어를 선택적으로 허용
# 한다(2026-07-08 사용자 제보 — 이 접두어가 없으면 blog_id 추출 자체가
# 실패해 캐시 조회를 아예 시도조차 못 하고 있었음). l/I 혼동으로 "cIip"
# 처럼 나오는 경우도 함께 허용.
_URL_BLOG_ID_RE = re.compile(r"naver\.com/([A-Za-z0-9_.\-]+)/(?:c[lI]ip/)?\d{6,}", re.I)

# 쿼리스트링형(`.../PostView.naver?blogId=xxx&logNo=1234...`, 2026-07-13
# 사용자 제보)은 blog_id가 경로가 아니라 `blogId=` 파라미터 값이라 위
# 경로형 정규식으로는 못 잡는다(경로형은 "naver.com/{id}/숫자" 형태를
# 요구하는데, 쿼리형은 "naver.com/PostView.naver?blogId=..."라 "/" 뒤에
# 숫자가 바로 안 와 매칭 자체가 실패) — 그 결과 blog_id 추출이 실패해
# 캐시 조회를 아예 못 하고 항상 클릭으로 넘어가고 있었다.
_URL_QUERY_BLOG_ID_RE = re.compile(r"blogid=([^&\s]+)", re.I)
_URL_QUERY_POST_ID_RE = re.compile(r"logno=(\d+)", re.I)


def _extract_url_blog_id(text: str) -> Optional[str]:
    """댓글 링크 텍스트(OCR 이어붙임)에서 blog_id 후보를 추출(참고용, 부정확 가능)."""
    normalized = _normalize_ocr_misreads(text)
    m = _URL_BLOG_ID_RE.search(normalized)
    if m:
        return m.group(1)
    m = _URL_QUERY_BLOG_ID_RE.search(normalized)
    return m.group(1) if m else None


# 방마다 댓글 작성 규칙이 다르지만("{url순번} {url}", "{url순번} {본인글
# 순번} {url}", "{앞순번의 닉네임} {url순번} {url}" 등, 2026-07-09 사용자
# 제공), 저장하려는 "url순번"은 어느 방식이든 URL 앞에 오는 필드 중 항상
# **가장 먼저 나오는 순수 숫자**다 — 닉네임은 숫자가 아니라 자연히
# 건너뛰고, "본인글 순번"(1~3)은 항상 url순번 *뒤*에 오므로 먼저 나오는
# 숫자를 집으면 항상 url순번과 일치한다. "104-1"처럼 순번과 본인글 순번을
# "-"로 붙여 쓴 경우(공백 대신)도 대비해 뒤에 오는 "-숫자"는 선택적으로
# 허용하고 앞부분만 취한다.
_URL_SEQ_TOKEN_RE = re.compile(r"^(\d{1,4})(?:-\d{1,2})?$")


def _extract_url_seq(prefix_words: Sequence[str]) -> Optional[int]:
    """URL 앞쪽 필드(같은 줄의 앞 토큰 + 필요시 윗줄)에서 url순번을 찾는다."""
    for raw in prefix_words:
        m = _URL_SEQ_TOKEN_RE.match(raw.strip())
        if m:
            n = int(m.group(1))
            if 1 <= n <= 9999:
                return n
    return None


# naver.me(단축 URL)·m.naver.com/shorts(숏폼)는 뒤에 붙는 값이 "글쓴이 고유 ID"가
# 아니라 콘텐츠마다 무작위인 코드/mediaId라서 (닉네임→blogId) 캐시로 재구성할
# 수 없다 — 항상 실제로 클릭해서 확인한다(2026-07-06, 사용자 요청).
_ALWAYS_CLICK_MARKERS = (
    "naver.me",
    "/shorts",
    "shorts?",
    "shorts/",
    "servicetype=clip",
    "mediatype=vod",
    "mediaid=",
)
# naver.me 등은 다단계 리다이렉트·연속 클릭 시 브라우저 응답이 느려질 수 있다.
_SHORT_URL_CLICK_TIMEOUT_SEC = 12.0


def _must_click_url_text(text: str) -> bool:
    low = text.lower().replace(" ", "")
    return any(marker.replace(" ", "") in low for marker in _ALWAYS_CLICK_MARKERS)


def load_comments_and_harvest_urls_via_click(
    pid: int,
    *,
    max_clicks: int = MAX_PREV_COMMENT_CLICKS,
    pause_sec: float = WAIT_PREV_COMMENT,
    max_links_per_view: int = 30,
    link_click_timeout: float = 4.0,
    scroll_steps_per_batch: int = 8,
    scroll_pause_sec: float = 0.2,
    skip_prep: bool = False,
    resume_from_seq: Optional[int] = None,
    known_urls: Optional[Sequence[str]] = None,
) -> dict:
    """
    댓글 URL을 하이브리드 방식으로 수집한다 (2026-07-06, 사용자 요청).

    「이전 댓글 보기」 1회 클릭은 댓글을 약 20개 불러오지만 화면에는 5~6개만
    보인다 — 새로 불러온 배치를 끝까지 스크롤하며 훑지 않으면 대부분 놓친다
    (2026-07-06, 사용자 지적). 그래서 클릭할 때마다 화면을 아래로 여러 번
    스크롤하면서 매번 화면에 보이는 링크를 처리한다.

    댓글마다 있는 순번(작은 숫자)을 OCR로 모아 커버리지를 참고 확인한다 —
    다만 순번은 OCR 오독으로 틀리거나(오탐), 실제로 중복·결번이 있을 수 있어
    (2026-07-06, 사용자 확인) **참고 지표일 뿐** 완전성을 보장하진 않는다.
    결과의 `seq_gaps`로 확인 가능.

    OCR로 URL 전체를 직접 읽으면 blogId 부분(영문+숫자, l/I/1·blog/bloq 등
    혼동)이 자주 틀린다. 반대로 실제로 링크를 클릭해 브라우저 주소창에서 읽으면
    100% 정확하지만, 하루 수천 개를 전부 클릭하면 너무 오래 걸린다.

    네이버 블로그/클립 URL은 `https://{domain}/{blogId}/{postId}` 형태이고,
    같은 작성자는 매번 같은 blogId로 글을 올린다는 점을 이용한다. 매칭은
    닉네임이 아니라 **blogId 대 blogId**로 한다 — 닉네임은 OCR로 읽은
    표기라 같은 사람이라도 매번 다르게 보일 수 있어 믿을 수 없다
    (2026-07-07 사용자 정정):
      - 처음 보는 blogId(댓글의 URL 텍스트에서 OCR로 읽은 후보) → 링크를
        클릭해 정확한 URL을 확인하고, (검증된 blogId, 그 클릭을 유발한 당시
        OCR이 읽은 id 텍스트)를 `blogger_cache.json`에 저장
        (kakaotalk_rpa.blogger_cache).
      - 이미 아는 blogId(검증된 blogId 또는 과거 ocr_id와 일치) → 클릭하지
        않고, 그 줄에서 마지막 숫자열(postId, 숫자만이라 OCR이 꽤 정확함)만
        읽어 캐시된 blogId와 조합해 URL을 재구성한다.
    캐시가 쌓일수록(반복 참여자가 많은 방일수록) 클릭 횟수가 줄어 갈수록
    빨라진다. 브라우저는 실제로 클릭이 필요할 때만 지연 실행으로 띄운다 —
    전부 캐시로 해결되면 브라우저를 아예 열지 않는다.

    카카오톡이 링크를 열 때 새 창이 아니라 "가장 최근에 사용된" 브라우저 창을
    재사용하므로(2026-07-06 실측), 클릭이 필요해지는 시점에 전용 브라우저 창을
    새로 띄워 그 창이 재사용 대상이 되게 하고 끝나면 닫는다 — 사용자의 기존
    브라우저 탭은 건드리지 않는다.

    「이전 댓글 보기」는 **먼저 버튼이 없어질 때까지 전부 클릭해 전체 이력을
    로드**한 다음(1단계), 맨 위(가장 오래된 글)까지 스크롤한 뒤 그 지점부터
    끝까지 훑으며 링크를 처리한다(2단계) — 이전에는 클릭마다 즉시 훑었는데,
    아직 이 버튼이 남아 있는(=전체를 다 못 불러온) 상태에서 바로 링크를
    클릭/추출해버리는 문제가 있었다(사용자 지적, 2026-07-06).

    skip_prep=True면 1·2단계를 건너뛰고 곧바로 3단계(현재 위치부터 훑기)만
    한다 — 방 열기~투표 상세 진입~이전 댓글 전체 로드~맨 위 스크롤까지 이어지는
    자동화 경로가 길어 중간 한 곳만 실패해도 방 전체가 0건으로 끝나는 문제의
    대안으로, 그 준비 과정을 사용자가 직접 수동으로 끝내고 Enter로 신호를 준
    뒤 호출하는 반자동 모드에 쓴다(2026-07-07 사용자 요청,
    `extract_all_rooms_manual`).

    카카오톡은 가상 스크롤이라 스크롤이 정확히 한 배치만큼 넘어가지 않을 때가
    있어 같은 댓글 줄이 다시 화면에 보일 수 있다 — 이미 처리한 (닉네임, OCR
    원문) 조합은 `processed_rows`에 기억해 두 번째부터는 재클릭하지 않는다
    (사용자 지적, 2026-07-06).

    resume_from_seq를 주면(2026-07-09 사용자 요청) — 이미 저장해둔 URL의
    최대 url순번+1을 넘겨받아, 화면에 보이는 행의 url순번(`_extract_url_seq`)이
    그보다 작으면 클릭/캐시 조회 없이 즉시 건너뛴다. "이어서 추출" 시
    사용자가 최근 댓글 근처로 스크롤해 Enter를 눌러도 정확히 그 지점에
    맞추긴 어려운데, 이미 확보한 순번 구간이 화면에 섞여 있어도 그 구간은
    비용 드는 처리(클릭/캐시조회) 없이 훑고 지나가고 새 구간(순번이 임계값
    이상)부터만 실제로 추출한다 — 스크롤 자체는 기존 로직(coverage 기반
    완료 판단) 그대로라 별도 상태 전환 없이 자연히 "몇 스텝은 스킵만 하다
    새 구간부터 쌓이기 시작"하는 동작이 나온다. url순번을 못 읽은 행은
    안전하게(놓치지 않도록) 그냥 처리한다.
    """
    from kakaotalk_rpa.blogger_cache import BloggerCache
    from kakaotalk_rpa.naver_clip_url import (
        add_url_with_clip_dedup,
        choose_history_url,
        clip_video_identity_key,
        normalize_harvested_url,
        prefer_richer_clip_url,
    )
    from kakaotalk_rpa.platform.win.link_resolver import (
        close_window,
        click_link_and_resolve_url,
        open_comment_link_at,
        open_dedicated_browser_window,
    )
    from kakaotalk_rpa.platform.win.ocr import (
        find_comment_seq_numbers,
        find_url_rows,
        invalidate,
    )

    cache = BloggerCache()

    # 이어서 추출에서 "이 댓글은 이미 받은 것인가"를 순번이 아니라 URL로 판단하기
    # 위한 집합 — 댓글에 순번을 안 쓰는 방(4번 방 등)에서는 순번 기준이 아예
    # 통하지 않아, 불러온 범위가 지난번 수집분과 이어지는지 알 길이 없었다
    # (2026-11-16 실사용 로그: 그런 방은 OCR이 읽은 엉뚱한 숫자로 판단하고 있었음).
    def _known_key(url: str) -> str:
        normalized = normalize_harvested_url(url)
        vid = clip_video_identity_key(normalized)
        return f"vid:{vid}" if vid else normalized.lower()

    known_keys: set[str] = (
        {_known_key(u) for u in known_urls} if (known_urls and resume_from_seq is not None) else set()
    )

    def _already_collected(text: str) -> Optional[bool]:
        """댓글의 URL이 전부 이미 받은 것이면 True, 새 것이 있으면 False, 판단 불가면 None."""
        if not known_keys:
            return None
        from kakaotalk_rpa.platform.win.comment_clipboard import parse_comment
        from kakaotalk_rpa.platform.win.link_resolver import _is_transient_redirect

        _seq, urls = parse_comment(text)
        plain = [u for u in _filter_urls(urls) if not _is_transient_redirect(u)]
        if not plain:
            return None  # URL이 없거나 단축 주소뿐 — 풀어 보기 전에는 알 수 없다
        return all(_known_key(u) in known_keys for u in plain)
    # activate_app(pid)는 항상 "카카오톡" 메인 창을 우선 포커스한다 — 이
    # 함수는 이미 특정 방의 톡게시판(투표 상세)을 열어둔 상태에서 호출되는데,
    # 여기서 무조건 activate_app을 부르면 작업 중이던 톡게시판에서 메인
    # 창으로 포커스가 튀었다가 돌아오는 불필요한 전환이 매 투표마다
    # 생긴다(2026-07-09 사용자 관찰 — "톡게시판 창에서 동작 중인데 갑자기
    # 메인이 포커스되는 경우가 있다", 자동 모드에서 방마다 이 함수가 호출될
    # 때마다 재현). 이미 아는 채팅창이 있으면 그 창만 포커스하고, 없을
    # 때만(최초 진입 등) activate_app으로 폴백한다 — 같은 패턴을
    # `close_vote_detail_to_list`/`ensure_talkboard_vote_tab_win` 등에서도 씀.
    if _session_chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
        except Exception:
            activate_app(pid)
    else:
        activate_app(pid)
    ordered: List[str] = []
    seen: set[str] = set()
    video_by_key: dict[str, str] = {}
    clip_history: List[str] = []
    skipped_before_resume = 0
    clicks = 0
    min_seq: Optional[int] = None
    miss = 0
    cache_hits = 0
    clicked_new = 0
    clipboard_rows = 0
    browser_hwnd: Optional[int] = None
    all_seqs_seen: set[int] = set()
    # 마지막으로 새 내용을 찾아낸 스크롤 비율과, 4개 비율 전체를 훑어보는
    # "안전장치" 탐색을 이미 한 번 해봤는지를 기억한다(완료 판단 지연
    # 최적화, 2026-07-08 사용자 지적 — 아래 harvest_batch_with_scroll
    # 참고).
    last_good_fraction: Optional[float] = None
    full_search_done = False
    # 스크롤이 정확히 한 배치만큼 넘어가지 않아 같은 댓글 줄이 다시 화면에
    # 보이는 경우(2026-07-06 사용자 지적) — (닉네임, OCR 원문)으로 이미 처리한
    # 줄을 기억해 두 번째부터는 클릭/캐시 조회 자체를 하지 않고 건너뛴다.
    # URL이 확정되기 전(클릭하기 전)에 걸러내야 불필요한 재클릭을 막을 수 있다.
    processed_rows: set[tuple[Optional[str], str]] = set()

    panel = _talkboard_panel(pid)
    # 병목 진단(2026-07-13 실측 로그) — 톡게시판 패널을 찾는
    # find_talkboard_panel은 MoimFeedView가 네이티브 접근성 트리에 내용을
    # 거의 안 드러내(<=2개, `_panel_texts` 참고) 매번 OCR로 보충하는데, 이
    # 탐색이 스크롤 스텝마다(harvest_links_in_view·ocr_seqs_in_view) +
    # 클릭마다(refocus_kakao) 전부 새로 실행되고 있었다 — 로그 계산 결과
    # 전체 시간의 63%(재포커스 31.9% + OCR_ko 31.3%)가 여기 들어갔다. 패널
    # hwnd는 이 함수 호출 내내(방을 새로 열지 않는 한) 그대로이므로, 마지막
    # 으로 찾은 hwnd가 아직 유효한 창이면(win32gui.IsWindow) 다시 찾지 않고
    # 재사용한다 — 창이 닫히는 등 무효해졌을 때만 전체 탐색으로 복귀한다.
    # 위 `panel`(1단계 루프가 자체적으로 주기 재조회하며 계속 갱신하는
    # 값)에서 미리 채워두지 않는다 — 1단계가 그 사이 다른 hwnd로 갱신했을
    # 수 있어, 여기서도 첫 실제 사용 시점에 새로 확인하는 편이 안전하다.
    _cached_panel_hwnd: Optional[int] = None

    def _resolve_panel_hwnd() -> Optional[int]:
        nonlocal _cached_panel_hwnd
        if _cached_panel_hwnd is not None:
            try:
                import win32gui

                if win32gui.IsWindow(_cached_panel_hwnd):
                    return _cached_panel_hwnd
            except Exception:
                pass
        p = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
        hwnd = getattr(p, "hwnd", None) if p else None
        if hwnd:
            _cached_panel_hwnd = hwnd
        return hwnd

    def _current_harvest_roots() -> List[Any]:
        """_vote_harvest_roots(pid)의 캐시 버전 — 위 _resolve_panel_hwnd 참고."""
        hwnd = _resolve_panel_hwnd()
        if hwnd:
            from kakaotalk_rpa.platform.win.ax import HwndElement

            return [HwndElement(hwnd)]
        return _vote_harvest_roots(pid)  # 폴백(패널 못 찾을 때)

    if resume_from_seq is not None:
        from kakaotalk_rpa.console import trace

        trace(f"이어서 추출: url순번 {resume_from_seq} 미만은 스킵")

    def ocr_seqs_in_view() -> List[int]:
        """현재 화면에 보이는 댓글 순번(OCR, 참고용) — 커버리지 확인에만 사용."""
        seqs: List[int] = []
        for root in _current_harvest_roots():
            hwnd = getattr(root, "hwnd", None)
            if not hwnd:
                continue
            seqs.extend(find_comment_seq_numbers(hwnd))
        return seqs

    def resume_seqs_in_view() -> List[int]:
        """
        이어서 추출에서 "이전 댓글 보기를 더 눌러야 하나"를 판단할 순번 —
        지금 불러와져 있는 댓글 중 가장 오래된 것들(화면 위쪽)의 순번을
        클립보드로 정확히 읽는다.

        예전엔 OCR 순번(`ocr_seqs_in_view`)으로 판단했는데, OCR은 투표 항목의
        "(1)" 같은 다른 숫자를 순번 1로 읽는 일이 잦아 거의 항상 "이미 확보한
        구간까지 보인다"로 판정해 클릭을 생략했다. 상세 화면은 처음에 최근
        20개만 불러오므로, 지난 실행 이후 새 댓글이 20개를 넘으면 그 앞부분이
        불러와지지 않은 채 지나간다(2026-11-16 실사용 로그 — 한 방은 새 댓글이
        정확히 20개여서 가까스로 이어졌음). 댓글에 순번이 없어 하나도 못
        읽는 방에서만 OCR 값으로 폴백한다.
        """
        hwnd = _resolve_panel_hwnd()
        if hwnd:
            try:
                from kakaotalk_rpa.platform.win.comment_clipboard import (
                    parse_comment,
                    scan_comments_in_view,
                )

                center = _vote_comment_scroll_center(pid)
                for attempt in range(3):
                    texts = scan_comments_in_view(hwnd)
                    # 화면 맨 위(= 불러와진 것 중 가장 오래된 댓글)부터 보아, 처음으로
                    # 판단 가능한 댓글이 이미 받은 것이면 지난번 수집분과 이어진
                    # 것이고, 새 것이면 그 위에 아직 안 불러온 새 댓글이 더 있을 수
                    # 있다. 호출부는 순번 목록의 최솟값을 시작 순번과 비교하므로,
                    # 그 판단을 "시작 순번(이어짐) / 시작 순번+1(더 불러와야 함)"로
                    # 돌려준다.
                    for text in texts:
                        collected = _already_collected(text)
                        if collected is None:
                            continue
                        trace(
                            "이어서 추출 — 불러와진 가장 오래된 댓글이 "
                            + ("이미 받은 것(이어짐)" if collected else "새 댓글(더 불러와야 함)")
                            + f": {text[:40]!r}"
                        )
                        return [resume_from_seq if collected else resume_from_seq + 1]
                    seqs = [s for s in (parse_comment(t)[0] for t in texts) if s is not None]
                    if seqs:
                        return seqs
                    if texts or not center:
                        break
                    # 화면에 댓글이 아직 안 보이면(투표 본문이 길 때) 조금 내려 다시 본다.
                    mouse_scroll_at(center[0], center[1], lines=-3, times=1)
                    time.sleep(0.3)
            except Exception:
                pass
        return ocr_seqs_in_view()

    def ensure_browser() -> Optional[int]:
        nonlocal browser_hwnd
        import win32gui

        # hwnd가 이미 죽어있으면(탭 정리로 창 자체가 닫혔을 수 있음) 새로 띄운다.
        # 위치·크기(화면 왼쪽 위, 카톡과 안 겹치는 작은 창)는
        # open_dedicated_browser_window 안에서 처리된다.
        if browser_hwnd is None or not win32gui.IsWindow(browser_hwnd):
            browser_hwnd = open_dedicated_browser_window()
        return browser_hwnd

    def refocus_kakao() -> None:
        # 링크 클릭 후에는 채팅창이 아니라 지금 작업 중인 톡게시판(투표 상세)
        # 창으로 바로 포커스를 돌려준다 — 예전에는 채팅창 포커스만 시도하고
        # 실패(예외)하면 activate_app(pid)로 넘어갔는데, activate_app은 항상
        # "카카오톡" 메인 창을 먼저 포커스해 메인 창의 채팅 검색란이 투표
        # 화면 일부를 가리는 문제가 있었다(2026-07-06 사용자 관찰). 두
        # 시도가 모두 실패해도(2026-07-09 사용자 관찰 — 이 activate_app
        # 폴백이 톡게시판 작업 중 메인 창으로 포커스가 튀는 원인이었고, 방
        # 정리 시점까지 그 상태가 이어지면서 엉뚱한 창을 닫는 사고로도
        # 번졌다) 더 이상 activate_app로 폴백하지 않는다 — 포커스를 그대로
        # 두면(화면 캡처 기반 OCR은 포커스가 없어도 동작) 다음 라운드에서
        # 다시 시도할 기회가 있다.
        from kakaotalk_rpa.console import trace

        try:
            from kakaotalk_rpa.platform.win.chat_window import _force_foreground
            from kakaotalk_rpa.platform.win.talkboard import find_talkboard_shell_hwnd

            panel_hwnd = _resolve_panel_hwnd()
            if panel_hwnd:
                shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=_session_chat_hwnd)
                _force_foreground(shell or panel_hwnd)
                return
        except Exception:
            pass

        if _session_chat_hwnd:
            try:
                from kakaotalk_rpa.platform.win.chat_window import (
                    ensure_chat_window_focused,
                )

                ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
                return
            except Exception:
                pass
        trace("refocus_kakao 실패 — 메인 창으로 폴백하지 않고 포커스 유지")

    def _progress_count() -> int:
        """
        "스크롤했더니 새 내용이 나왔는가"를 재는 값. OCR 경로는 순번 개수만
        세지만, 클립보드 경로는 읽은 댓글 수도 더한다 — 댓글에 순번을 안 쓰는
        방에서는 순번 개수가 늘지 않아, 새 댓글이 계속 나오는데도 "새 내용
        없음"으로 일찍 끝났다(2026-11-15 실측: 140여 개 중 47개만 수집).
        """
        return len(all_seqs_seen) + clipboard_rows

    def harvest_comments_via_clipboard() -> Optional[int]:
        """
        화면에 보이는 댓글 원문을 우클릭 메뉴(전체선택 → 복사)로 읽어 URL을
        모은다(2026-11-15, `platform/win/comment_clipboard.py` 참고). 텍스트가
        정확하므로 링크 클릭·캐시 재구성·OCR 순번 판독이 필요 없다.

        댓글을 하나도 못 읽으면 None을 돌려줘 호출부가 기존 OCR 경로로
        폴백하게 한다.
        """
        nonlocal clicked_new, clipboard_rows, skipped_before_resume
        from kakaotalk_rpa.console import trace
        from kakaotalk_rpa.platform.win.comment_clipboard import (
            parse_comment,
            scan_comments_in_view,
        )
        from kakaotalk_rpa.platform.win.link_resolver import (
            _is_transient_redirect,
            open_url_in_browser,
            resolve_redirect_url,
        )

        hwnd = _resolve_panel_hwnd()
        if not hwnd:
            return None
        t0 = time.monotonic()
        is_old = None
        if resume_from_seq is not None:
            # 이어서 추출 — 이미 받은 순번 구간의 댓글이 연속으로 보이면 그
            # 화면의 위쪽은 하나씩 복사해 보지 않고 넘어간다.
            def is_old(text: str) -> bool:
                # URL로 판단할 수 있으면 그게 우선이다 — 순번은 앞 구간이어도
                # URL이 아직 안 받은 것이면 "이미 받은 댓글"이 아니다.
                collected = _already_collected(text)
                if collected is not None:
                    return collected
                seq, _urls = parse_comment(text)
                return seq is not None and seq < resume_from_seq

        # 직전 화면에서 복사에 실패한 댓글이 있었으면, 이번 화면은 이미 읽은
        # 댓글에서 멈추지 않고 끝까지 훑어 그 댓글을 다시 읽을 기회를 준다.
        from kakaotalk_rpa.platform.win import comment_clipboard as _clip_mod

        retry_full = _clip_mod.last_scan_had_copy_failure
        if retry_full:
            trace("직전 화면에 복사 실패한 댓글이 있어 이번 화면은 끝까지 다시 훑음")
        texts = scan_comments_in_view(
            hwnd,
            known=processed_rows,
            is_old=is_old,
            stop_after_known=10**6 if retry_full else 2,
        )
        if not texts:
            return None
        added = 0
        new_rows = 0
        for text in texts:
            if text in processed_rows:
                continue
            processed_rows.add(text)
            new_rows += 1
            clipboard_rows += 1
            seq, urls = parse_comment(text)
            if seq is not None:
                all_seqs_seen.add(seq)
                # 순번이 이미 받은 구간이어도, URL이 아직 안 받은 것으로 확인되면
                # 건너뛰지 않는다(지난 실행에서 빠진 댓글을 다시 만나면 채운다).
                if (
                    resume_from_seq is not None
                    and seq < resume_from_seq
                    and _already_collected(text) is not False
                ):
                    skipped_before_resume += 1
                    continue
            for url in _filter_urls(urls):
                via_browser = False
                if _is_transient_redirect(url):
                    # HTTP 리다이렉트가 되면 브라우저를 열지 않는다.
                    # 중간 페이지에서 멈추거나 실패하면 전용 브라우저로 넘긴다.
                    resolved = resolve_redirect_url(url)
                    if resolved:
                        trace(f"단축 주소 HTTP {url!r} -> {resolved!r}")
                    else:
                        bh = ensure_browser()
                        if bh:
                            resolved = click_link_and_resolve_url(
                                (0.0, 0.0),
                                bh,
                                click_fn=lambda _x, _y, u=url: open_url_in_browser(u),
                                timeout=_SHORT_URL_CLICK_TIMEOUT_SEC,
                                expect_transient_redirect=True,
                            )
                            refocus_kakao()
                        trace(f"단축 주소 해석 {url!r} -> {resolved!r}")
                    if resolved and not _is_transient_redirect(resolved):
                        if not resolved.startswith("http"):
                            resolved = "https://" + resolved.lstrip("/")
                        url = resolved
                        via_browser = True
                if add_url_with_clip_dedup(ordered, video_by_key, seen, url):
                    added += 1
                    if via_browser:
                        clicked_new += 1
        trace(
            f"클립보드 수집 — {time.monotonic() - t0:.1f}s 소요, 화면 댓글 {len(texts)}개"
            f"(신규 {new_rows}개), 신규 URL {added}개"
        )
        return added

    def harvest_links_in_view() -> int:
        nonlocal cache_hits, clicked_new, skipped_before_resume
        from kakaotalk_rpa.console import trace

        via_clipboard = harvest_comments_via_clipboard()
        if via_clipboard is not None:
            return via_clipboard

        t0 = time.monotonic()
        added = 0
        skipped_this_call = 0
        # 병목 진단용 세부 시간(2026-07-13 사용자 요청 — 106개 추출에 걸린
        # 시간을 로그로 분석했더니, 클릭 시간(전체의 ~11%)은 병목이 아니고
        # harvest_links_in_view 안의 나머지 ~89%가 뭔지가 더 궁금해짐). OCR
        # 캡처(en/ko 두 번)·클릭 후 재포커스(refocus_kakao)에 실제로 얼마나
        # 쓰이는지 나눠서 남긴다 — 다음 실행 로그로 정확한 원인을 좁힌다.
        ocr_en_time = 0.0
        ocr_ko_time = 0.0
        refocus_time = 0.0
        click_time = 0.0
        for root in _current_harvest_roots():
            hwnd = getattr(root, "hwnd", None)
            if not hwnd:
                continue
            invalidate(hwnd)
            t_ocr_en = time.monotonic()
            rows = find_url_rows(hwnd)[:max_links_per_view]
            ocr_en_time += time.monotonic() - t_ocr_en
            for cand in rows:
                text = cand.get("text") or ""
                words = cand.get("words") or []
                pos = cand.get("pos")
                prefix_words = cand.get("prefix_words") or []

                row_key = text
                if row_key in processed_rows:
                    continue

                row_url_seq = _extract_url_seq(prefix_words)
                if (
                    resume_from_seq is not None
                    and row_url_seq is not None
                    and row_url_seq < resume_from_seq
                ):
                    # 이미 확보해둔 순번 구간 — 클릭/캐시 조회 없이 건너뛴다
                    # (2026-07-09 사용자 요청, "이어서 추출" 시 사용자가
                    # 스크롤한 위치가 정확히 새 구간 시작점이 아니어도 됨).
                    processed_rows.add(row_key)
                    skipped_before_resume += 1
                    skipped_this_call += 1
                    continue

                url: Optional[str] = None
                # 이 행이 실제로 새 URL로 이어졌을 때만(중복 아닐 때만)
                # cache_hits/clicked_new를 늘리기 위해, 어느 방식으로
                # 풀렸는지만 기록해두고 카운트는 dedup 통과 후로 미룬다
                # (2026-07-13 사용자 지적 — "추출수는 169인데 클릭+캐시가
                # 185" — 같은 URL을 여러 댓글이 각각 언급하면 그때마다
                # 해석은 하되 dedup으로 걸러지는데, 예전엔 그 해석 시점에
                # 바로 카운트해서 dedup으로 버려진 것까지 세고 있었다).
                resolved_via: Optional[str] = None
                force_click = _must_click_url_text(text)
                url_id = _extract_url_blog_id(text)

                # url_id 추출 실패(=캐시에 물어볼 검색어 자체가 없어 무조건
                # 클릭하게 되는 경우)를 판별할 수 있도록, 그 줄에서 OCR이
                # 실제로 읽은 원문 전체를 남긴다(2026-07-08 사용자 요청 —
                # "ocr_id가 인식이 안되면 해당 ocr로 인식한 주소 전체를
                # 로그에 뿌려줘"). force_click 대상(clip/shorts 등)이라도
                # url_id가 왜 None인지 눈으로 확인할 수 있어야 하므로
                # 제외하지 않는다(제외했다가 정작 사용자가 본 ID=None
                # 케이스에서 로그가 안 나온 사례가 있어 조건을 뺌).
                if not url_id:
                    from kakaotalk_rpa.console import trace

                    trace(f"URL_ID_추출_실패 text={text!r} words={words!r}")

                # 닉네임은 URL 행 바로 위쪽 텍스트로 추정한 값인데, 실제로는
                # 그 자리가 보통 다른 사람이 쓴 앞 댓글의 마지막 줄이라 "이
                # URL을 쓴 사람"과 무관해 완전히 제거했다(2026-07-08 사용자
                # 지적 — "주소 앞의 닉네임은 본인의 닉네임이 아니라 앞글의
                # 작성자 닉네임이라서 의미가 전혀 없어", `find_url_rows`(옛
                # `find_url_rows_with_nickname`)도 더 이상 nickname을 반환하지
                # 않도록 개명·정리함). 대신 URL 텍스트에
                # 보이는 아이디(OCR로 읽어 l/I/1·O/o/0 혼동이 있을 수 있음)를,
                # 이미 클릭으로 검증해 둔 blog_id 또는 그 검증 당시 OCR이
                # 읽었던 ocr_id와 대조해서 찾는다.
                if not force_click and url_id:
                    id_entry = cache.find_by_url_id(url_id)
                    if id_entry:
                        post_id, is_clip = _extract_trailing_post_id(words, text=text)
                        if post_id:
                            url = cache.build_url(
                                id_entry, f"clip/{post_id}" if is_clip else post_id
                            )
                            resolved_via = "cache"
                            # 이슈 62(2026-07-07, 실사용자 검수로 발견) 진단용 —
                            # 캐시 재구성이 실제와 다른 postId를 만들어내는
                            # 사례가 있었는데, winocr이 서로 다른 두 댓글 행을
                            # 하나로 잘못 묶었을 가능성이 유력해 words 원본을
                            # 남겨 다음 재현 시 바로 확인할 수 있게 한다.
                            from kakaotalk_rpa.console import trace

                            trace(
                                f"캐시_재구성 url_id={url_id!r} blog_id={id_entry.blog_id!r} "
                                f"post_id={post_id!r} words={words!r} -> {url}"
                            )

                if not url and pos:
                    bh = ensure_browser()
                    if bh:
                        from kakaotalk_rpa.console import trace

                        click_timeout = (
                            max(link_click_timeout, _SHORT_URL_CLICK_TIMEOUT_SEC)
                            if force_click
                            else link_click_timeout
                        )
                        trace(
                            f"신규 ID 링크 클릭 시도 (ID={url_id!r})"
                            + (f" text={text!r}" if not url_id else "")
                            + (f" timeout={click_timeout:.0f}s" if force_click else "")
                        )
                        t_click = time.monotonic()
                        for attempt in range(2 if force_click else 1):
                            if attempt:
                                trace("단축 URL 클릭 재시도 (이전 시도 타임아웃/실패)")
                                time.sleep(0.4)
                            resolved = click_link_and_resolve_url(
                                pos,
                                bh,
                                click_fn=open_comment_link_at,
                                timeout=click_timeout,
                                expect_transient_redirect=force_click,
                            )
                            if resolved:
                                break
                        click_elapsed = time.monotonic() - t_click
                        click_time += click_elapsed
                        trace(
                            f"신규 ID 링크 클릭 결과 resolved={resolved!r} "
                            f"({click_elapsed:.1f}s 소요)"
                        )
                        t_refocus = time.monotonic()
                        refocus_kakao()
                        refocus_time += time.monotonic() - t_refocus
                        if resolved:
                            if not resolved.startswith("http"):
                                resolved = "https://" + resolved.lstrip("/")
                            url = normalize_harvested_url(resolved)
                            vid = clip_video_identity_key(url)
                            if vid:
                                clip_history.append(url)
                                richer = choose_history_url(
                                    clip_history, seed_media_id=vid
                                )
                                if richer:
                                    url = richer
                                if vid in video_by_key:
                                    url = prefer_richer_clip_url(video_by_key[vid], url)
                            resolved_via = "click"
                            cache.remember(url, ocr_id=url_id)

                if not url:
                    continue
                processed_rows.add(row_key)
                if add_url_with_clip_dedup(ordered, video_by_key, seen, url):
                    added += 1
                    if resolved_via == "cache":
                        cache_hits += 1
                    elif resolved_via == "click":
                        clicked_new += 1

        t_ocr_ko = time.monotonic()
        all_seqs_seen.update(ocr_seqs_in_view())
        ocr_ko_time += time.monotonic() - t_ocr_ko
        elapsed = time.monotonic() - t0
        if elapsed > 0.5 or skipped_this_call:
            other_time = elapsed - ocr_en_time - ocr_ko_time - click_time - refocus_time
            trace(
                f"harvest_links_in_view 완료 — {elapsed:.1f}s 소요"
                f"(OCR_en={ocr_en_time:.1f}s OCR_ko={ocr_ko_time:.1f}s "
                f"클릭={click_time:.1f}s 재포커스={refocus_time:.1f}s "
                f"기타={other_time:.1f}s), 신규 {added}개"
                + (
                    f", 이어서추출 스킵 {skipped_this_call}개(누적 {skipped_before_resume}개)"
                    if skipped_this_call
                    else ""
                )
            )
        return added

    # 자동 모드 창 크기 기준으로 튜닝된 스크롤 지점(패널 높이의 62%) —
    # 실패 시 재시도할 대체 비율들(2026-07-07 실사용자 관찰: 수동 모드에서
    # 창 크기·위치가 달라 62% 지점이 댓글 영역을 완전히 벗어나 스크롤이
    # 3회 연속 아예 안 먹힌 사례 확인).
    _SCROLL_Y_FRACTIONS = (0.62, 0.5, 0.75, 0.4)

    def harvest_batch_with_scroll() -> None:
        """
        「이전 댓글 보기」로 새로 불러온 배치(~20개, 화면엔 5~6개만 보임)를
        끝까지 스크롤하며 훑는다 — 한 화면만 보면 대부분 놓친다(사용자 지적).

        스크롤 클릭 지점(`_vote_comment_scroll_center`)이 댓글 영역을 벗어나
        있으면 아무리 스크롤해도 내용이 안 바뀐다 — 한 비율로 스크롤했는데도
        URL·순번이 전혀 안 늘면, 그 지점이 잘못됐다고 보고 다른 높이 비율로
        바꿔가며 재시도한다(4개 비율 × 3스텝 "전체 탐색").

        이 전체 탐색은 스크롤 지점 자체가 어긋난 경우를 걸러내기 위한
        안전장치일 뿐이라(이슈 41), **세션당 딱 한 번만** 하면 충분하다
        (`full_search_done`) — 한 번 확인해서 "마지막으로 통했던 비율
        (`last_good_fraction`) 말고는 다른 비율이 도움 안 된다"는 게 밝혀지면
        그 뒤로는 매번 다시 4개를 전부 훑을 이유가 없다. 그래서 매 라운드
        **항상 `last_good_fraction`부터 빠르게(미확인 1회) 먼저 확인**하고,
        그게 실패했을 때만 — 그리고 전체 탐색을 아직 한 번도 안 해봤을
        때만 — 나머지 비율을 안전하게 확인한다.

        이전 버전은 "직전 라운드가 성공했으면 다음 라운드는 다시 전체
        탐색"이었는데, 콘텐츠가 계속 조금씩 나오는 동안은 매 라운드 성공→
        리셋이 반복돼 정지 시점마다 매번 전체 탐색(60~100초)을 다시
        치르고 있었다(2026-07-08 사용자 재지적: "완료를 감지하는 게 가능할
        것 같은데 왜 못하고 있지?" — 마지막 신규 발견 이후 100초를 더
        기다린 실측 로그로 확인됨). 전체 탐색을 세션당 한 번으로 제한하면
        이 재반복이 사라진다.

        그 "세션당 한 번"짜리 전체 탐색 자체도 여전히 60~70초 걸린다는
        재지적(2026-07-08: "정상적인 경우에도 100초가 걸리는 건 설계
        문제") — 확인해보니 대체 비율 3개(0.5/0.75/0.4) × 미확인 3회
        기준이라 OCR 1회당 ~5초 × 최대 9번(3비율×3스텝)이 그대로 쌓이는
        구조였다. 이미 검증된 위치(`last_good_fraction`)가 실패해서
        들어오는 "예외적인 한 번뿐인" 확인이라, 대체 비율의 개수(범위
        커버리지)는 그대로 유지하면서 "미확인 3회"만 **2회**로 낮췄다 —
        각 대체 비율이 여전히 2번 연속 확인해야 포기하므로(빠른 경로의
        1회보다는 신중함) 오탐 위험은 낮게 유지하면서, 최대 9스텝 → 최대
        6스텝으로 약 1/3을 줄인다.
        """
        from kakaotalk_rpa.console import trace

        t_batch = time.monotonic()
        harvest_links_in_view()
        prev_seq_count = _progress_count()

        def try_fraction(y_fraction: float, miss_limit: int) -> bool:
            nonlocal prev_seq_count
            # _vote_comment_scroll_center는 패널을 매번 새로 찾느라(OCR 포함)
            # 약 2.5초가 걸린다(2026-11-15 실측) — 이미 찾아둔 패널 hwnd가
            # 살아 있으면 그 창의 위치·크기로 같은 지점을 바로 계산한다.
            center = None
            cached_hwnd = _resolve_panel_hwnd()
            if cached_hwnd:
                try:
                    import win32gui

                    pl, pt, pr, pb = win32gui.GetWindowRect(cached_hwnd)
                    center = (pl + (pr - pl) * 0.5, pt + (pb - pt) * y_fraction)
                except Exception:
                    center = None
            if not center:
                center = _vote_comment_scroll_center(pid, y_fraction=y_fraction)
            if not center:
                trace(f"스크롤 지점 없음(y_fraction={y_fraction}) → 건너뜀")
                return False
            trace(f"스크롤 비율 y_fraction={y_fraction} 시도 시작 (지금까지 {time.monotonic() - t_batch:.1f}s)")
            no_new_seq_rounds = 0
            moved = False
            for step in range(scroll_steps_per_batch):
                mouse_scroll_at(center[0], center[1], lines=-3, times=2)
                time.sleep(scroll_pause_sec)
                harvest_links_in_view()
                # 새 순번이 하나도 안 늘면(=더 내려도 새 내용이 없으면) 일찍 멈춘다.
                if _progress_count() == prev_seq_count:
                    no_new_seq_rounds += 1
                    if no_new_seq_rounds >= miss_limit:
                        trace(
                            f"y_fraction={y_fraction} step={step + 1} 새 내용 없음 "
                            f"{miss_limit}회 연속 → 이 비율 포기 (누적 {time.monotonic() - t_batch:.1f}s)"
                        )
                        break
                else:
                    moved = True
                    no_new_seq_rounds = 0
                    prev_seq_count = _progress_count()
            return moved

        nonlocal last_good_fraction, full_search_done

        if last_good_fraction is not None and try_fraction(last_good_fraction, miss_limit=1):
            trace(
                f"y_fraction={last_good_fraction}에서 새 내용 확인(빠른 경로) → 종료 "
                f"(총 {time.monotonic() - t_batch:.1f}s)"
            )
            return

        # 클립보드 경로에서 이 비율로 이미 새 댓글을 읽어왔다면 스크롤 지점은
        # 검증된 것이고, 읽은 내용도 정확하다 — "새 댓글 없음"은 끝에 닿았다는
        # 뜻이므로 다른 비율을 돌아가며 다시 확인하지 않는다(약 15초 절약).
        if clipboard_rows and last_good_fraction is not None:
            full_search_done = True

        if not full_search_done:
            for y_fraction in _SCROLL_Y_FRACTIONS:
                if y_fraction == last_good_fraction:
                    continue  # 위에서 이미 실패 확인함
                if try_fraction(y_fraction, miss_limit=2):
                    last_good_fraction = y_fraction
                    trace(
                        f"y_fraction={y_fraction}에서 새 내용 확인 → 종료 "
                        f"(총 {time.monotonic() - t_batch:.1f}s)"
                    )
                    return
            full_search_done = True

        trace(f"새 내용 없음 (총 {time.monotonic() - t_batch:.1f}s)")

    from kakaotalk_rpa.console import trace

    try:
        if not skip_prep:
            # 사용자가 미리 방을 열고 상세·전체 로드·맨 위 스크롤까지
            # 준비해둔 반자동 모드에서는 1·2단계를 건너뛴다.
            # 1단계 — 「이전 댓글 보기」가 더 이상 없을 때까지 먼저 전부 클릭해
            # 전체 이력을 로드한다. 이 버튼이 남아 있다는 건 아직 다 못 불러온
            # 상태라는 뜻이라, 그 상태에서 바로 링크를 클릭/추출하면 안 된다
            # (사용자 지적, 2026-07-06). 이 단계에서는 클릭만 하고 훑지 않는다.
            trace("1단계 시작 — '이전 댓글 보기' 전체 로드")
            # 투표 상세 진입 확인(_wait_vote_detail)은 텍스트 신호 하나만
            # 보이면 곧바로 True를 반환하는데, 그 시점에 화면 전체(특히
            # "이전 댓글 보기" 버튼 위치)가 다 자리잡았다는 보장은 없다 —
            # PC 성능·네트워크 상황에 따라 버튼이 자리잡기 전에 캡처해서
            # 실제와 다른 위치로 인식되는 사례가 실측 확인됨(2026-07-09
            # 사용자 지적). 자동 모드(skip_prep=False)로 막 진입한
            # 직후에만 짧게 대기 후 첫 캡처를 한다 — 수동 모드는 사용자가
            # 이미 화면을 확인하고 Enter를 눌러 준비된 상태라 불필요.
            time.sleep(0.5)
            last_click_pos: Optional[tuple[float, float]] = None
            last_known_count: Optional[int] = None
            phase1_min_seq: Optional[int] = None
            extra_verify_used = 0
            max_extra_verify = 3

            # 이어서 추출할 때, 화면이 열리자마자(클릭 전에) 이미 보이는
            # 댓글 순번이 확보해둔 구간까지 내려와 있으면 "이전 댓글 보기"를
            # 단 한 번도 클릭할 필요가 없다 — 이전에는 이 확인이 클릭 *후*
            # 에만 이뤄져서 매번 최소 1회는 무조건 클릭하고 있었다(2026-07-10
            # 사용자 지적 — "이어서 하는 경우 굳이 클릭 안 해도 되는데
            # 무조건 1번은 클릭하는 것 같다").
            already_covers_resume_point = False
            if resume_from_seq is not None:
                initial_seqs = resume_seqs_in_view()
                if initial_seqs:
                    phase1_min_seq = min(initial_seqs)
                    if phase1_min_seq <= resume_from_seq:
                        trace(
                            f"이어서 추출 — 클릭 전부터 이미 최소 순번={phase1_min_seq}이 "
                            f"확보한 구간(< {resume_from_seq})까지 보여 '이전 댓글 보기' "
                            "클릭 생략"
                        )
                        already_covers_resume_point = True

            for i in range(max_clicks) if not already_covers_resume_point else ():
                if panel is None or i % 5 == 0:
                    panel = _talkboard_panel(pid)
                root = panel
                if not root:
                    trace("패널을 잃어버려 1단계 중단")
                    break

                found, remaining = _find_prev_comment_button_with_count(root)
                if not found:
                    # "이전 댓글 보기" 버튼을 못 찾은 게 실제로 전부 로드돼서가
                    # 아니라, 네트워크 오류 알림이 패널을 덮어서 못 찾는
                    # 경우가 간헐적으로 있다(2026-07-08 사용자 지적 — 이걸
                    # 놓치면 "전체 로드 완료"로 잘못 판단해 데이터가 조용히
                    # 잘려나간다). 스크롤 재시도 전에 먼저 확인하고 닫는다.
                    if root.hwnd and _dismiss_network_error_win(pid, root.hwnd):
                        trace("'이전 댓글 보기' 미발견 중 네트워크 오류 알림 감지 → 확인 후 재시도")
                        time.sleep(0.3)
                        found, remaining = _find_prev_comment_button_with_count(root)
                if not found:
                    center = _vote_comment_scroll_center(pid)
                    if center:
                        mouse_scroll_at(center[0], center[1], lines=4, times=2)
                        time.sleep(0.08)
                    found, remaining = _find_prev_comment_button_with_count(root)
                if not found:
                    miss += 1
                    # 마지막으로 읽은 "남은 댓글 수"가 0보다 컸다면(아직 더
                    # 있다는 게 확실하면) 인식 실패로 몇 번 놓쳐도 조금 더
                    # 버틴다 — 46→6까지만 클릭되고 한 번 더 클릭됐어야 하는
                    # 사례가 실측 확인됨(2026-07-06 사용자 지적).
                    miss_limit = 7 if (last_known_count or 0) > 0 else 4
                    # 버튼에 적힌 남은 수가 20 이하였다면(한 번 클릭에 20개씩
                    # 불러옴 — 111→91→…→11 실측) 그 직후 클릭으로 전부 불러와
                    # 버튼이 사라지는 게 정상이다. 이때까지 7번(약 40초)을
                    # 버티는 건 낭비라 3번만 확인한다(2026-11-15 실측).
                    if 0 < (last_known_count or 0) <= 20:
                        miss_limit = 3
                    if miss >= miss_limit:
                        seqs_now = ocr_seqs_in_view()
                        if seqs_now:
                            cur_min = min(seqs_now)
                            phase1_min_seq = (
                                cur_min if phase1_min_seq is None else min(phase1_min_seq, cur_min)
                            )
                        reached_first = phase1_min_seq == 1
                        if not reached_first and extra_verify_used < max_extra_verify:
                            # 순번 1(맨 처음 글)에 도달했다는 확인이 아직 안 됐다 —
                            # 네트워크 상황에 따라 로딩이 늦을 수 있으니(사용자
                            # 요청, 2026-07-07) 바로 포기하지 않고 더 기다렸다가
                            # 다시 찾아본다.
                            extra_verify_used += 1
                            trace(
                                f"'이전 댓글 보기' {miss}회 연속 미발견이지만 순번1 미확인"
                                f"(현재 최소 순번={phase1_min_seq}) → 대기 후 재확인 "
                                f"{extra_verify_used}/{max_extra_verify}"
                            )
                            time.sleep(1.5)
                            center = _vote_comment_scroll_center(pid)
                            if center:
                                mouse_scroll_at(center[0], center[1], lines=4, times=3)
                            miss = 0
                            continue
                        trace(
                            f"'이전 댓글 보기' {miss}회 연속 미발견 → 전체 로드 완료로 간주"
                            f"(클릭 {clicks}회, 마지막 확인된 남은 수={last_known_count}, "
                            f"최소 순번={phase1_min_seq})"
                        )
                        break
                    continue
                miss = 0
                if remaining is not None:
                    last_known_count = remaining

                _btn, pos = found
                # 버튼 위치가 클릭마다 크게 튀는지 직접 확인할 수 있게, 이전 클릭
                # 위치 대비 변화량을 함께 남긴다(2026-07-06 사용자 관찰: 버튼이
                # 매번 위/아래로 ~300px씩 튀는 것처럼 보인다는 보고).
                delta = ""
                if last_click_pos is not None:
                    dx, dy = pos[0] - last_click_pos[0], pos[1] - last_click_pos[1]
                    delta = f" (이전 대비 dx={dx:+.0f} dy={dy:+.0f})"
                trace(f"'이전 댓글 보기' 발견 pos=({pos[0]:.0f},{pos[1]:.0f}) 남은={remaining}{delta}")
                click_at(pos[0], pos[1])
                last_click_pos = pos
                clicks += 1
                trace(f"'이전 댓글 보기' {clicks}번째 클릭")
                # 네트워크 상황에 따라 로딩이 늦을 수 있어 대기 시간을 늘렸다
                # (0.3초 → 0.6초, 사용자 요청 2026-07-07).
                time.sleep(pause_sec)
                # 클릭 직후 네트워크 오류 알림이 뜰 수 있다(2026-07-13
                # 사용자 재현 — "클릭할 때 응답이 지연되면 이런 팝업이
                # 뜬다"). 예전엔 다음 스캔에서 버튼을 못 찾아야만(한 스텝
                # 늦게) 감지했는데, 클릭 직후 바로 확인하면 그만큼 빨리
                # 잡아 불필요한 재시도 스텝을 줄인다.
                if root.hwnd:
                    _dismiss_network_error_win(pid, root.hwnd)
                seqs_now = (
                    resume_seqs_in_view()
                    if resume_from_seq is not None
                    else ocr_seqs_in_view()
                )
                if seqs_now:
                    cur_min = min(seqs_now)
                    phase1_min_seq = (
                        cur_min if phase1_min_seq is None else min(phase1_min_seq, cur_min)
                    )
                # 이어서 추출(resume_from_seq)할 때는 맨 처음 글(순번 1)까지
                # 전부 불러올 필요가 없다 — 이미 확보해둔 구간까지만 불러오면
                # 충분하다(2026-07-10 사용자 요청 — "이전 댓글 보기도 무조건
                # 맨 위로 올라가는게 아니라 이어서 하는 번호까지만 클릭하게
                # 해줘"). 방금 불러온 배치에 이미 우리가 아는 순번(또는 그보다
                # 이전)이 보이면, 그 아래로는 전부 이미 저장돼 있으므로 더
                # 클릭할 이유가 없다.
                if (
                    resume_from_seq is not None
                    and phase1_min_seq is not None
                    and phase1_min_seq <= resume_from_seq
                ):
                    trace(
                        f"이어서 추출 — 최소 순번={phase1_min_seq}이 이미 확보한 구간"
                        f"(< {resume_from_seq})까지 내려와 '이전 댓글 보기' 그만 누름"
                        f"(클릭 {clicks}회)"
                    )
                    break

            # 2단계 — 전체 이력이 로드된 상태에서, 맨 위(가장 오래된 글)까지
            # 스크롤해 처음 글이 상단에 오게 만든 뒤(사용자 지시) 그 지점부터
            # 끝까지 훑는다. 훑기 전용 함수(harvest_links_in_view)가 아니라
            # 가벼운 순번 판독(ocr_seqs_in_view)만으로 "더 스크롤해도 안 바뀜"을
            # 확인하므로, 맨 위로 올라가는 동안에는 링크를 클릭하지 않는다.
            trace("2단계 시작 — 맨 위(가장 오래된 글)까지 스크롤")
            center = _vote_comment_scroll_center(pid)
            # "이전 댓글 보기"가 없어질 때까지 클릭이 다 끝났으면 화면은 이미
            # 맨 위(가장 오래된 글)에 가 있는 게 보통이다 — 매번 스크롤을 다시
            # 시도할 필요 없이, 지금 화면에 순번 1~3처럼 이른 번호가 보이면
            # 그걸로 "이미 맨 위"라고 바로 판단한다(사용자 지적, 2026-07-07).
            already_at_top = False
            if center:
                seqs_now = set(ocr_seqs_in_view())
                if seqs_now and min(seqs_now) <= 3:
                    already_at_top = True
                    trace(f"이미 맨 위로 보임(순번 {sorted(seqs_now)[:3]} 확인) → 스크롤 생략")
            if center and not already_at_top:
                # ocr_seqs_in_view()도 매 회 OCR을 새로 돌리는데, 시스템에 따라
                # 1초 이상 걸릴 수 있어(2026-07-06 실측) 라운드 수를 과하게 잡으면
                # 체감보다 훨씬 오래 걸린다.
                stable_rounds = 0
                prev_seq_count = -1
                for i in range(12):
                    mouse_scroll_at(center[0], center[1], lines=4, times=3)
                    time.sleep(0.15)
                    cur_seq_count = len(set(ocr_seqs_in_view()))
                    if cur_seq_count == prev_seq_count:
                        stable_rounds += 1
                        if stable_rounds >= 3:
                            trace(f"맨 위 도달로 판단 (스크롤 {i + 1}회, 안정 {stable_rounds}회)")
                            break
                    else:
                        stable_rounds = 0
                        prev_seq_count = cur_seq_count

        # 맨 위부터 끝까지(최신 방향으로) 훑는다 — 한 번의 배치 스크롤로는
        # 전체 이력을 다 못 훑으므로, 더 이상 새 URL·순번이 안 나올 때까지
        # 반복한다.
        trace("3단계 시작 — 맨 위부터 끝까지 훑으며 링크 수집")
        stable_passes = 0
        prev_url_count = -1
        prev_seq_total = -1
        for pass_i in range(max_clicks * 2):
            harvest_batch_with_scroll()
            trace(
                f"훑기 {pass_i + 1}회차 — URL {len(ordered)}개 누적, "
                f"순번 {len(all_seqs_seen)}개 확인, 클릭(캐시 {cache_hits}/신규 {clicked_new})"
            )
            if len(ordered) == prev_url_count and _progress_count() == prev_seq_total:
                stable_passes += 1
                if stable_passes >= 2:
                    trace("더 이상 새 URL·순번 없음 → 수집 종료")
                    break
            else:
                stable_passes = 0
                prev_url_count = len(ordered)
                prev_seq_total = _progress_count()

        if all_seqs_seen:
            min_seq = min(all_seqs_seen)
    finally:
        close_window(browser_hwnd)
        refocus_kakao()

    seq_gaps: List[List[int]] = []
    if all_seqs_seen:
        lo, hi = min(all_seqs_seen), max(all_seqs_seen)
        if resume_from_seq is not None:
            # 이어서 추출에서는 이미 받은 구간을 일부러 건너뛰며 읽으므로, 그
            # 구간의 빈 번호를 누락으로 보고하지 않는다.
            lo = max(lo, resume_from_seq)
        gap_start: Optional[int] = None
        for n in range(lo, hi + 1):
            if n in all_seqs_seen:
                if gap_start is not None:
                    seq_gaps.append([gap_start, n - 1])
                    gap_start = None
            elif gap_start is None:
                gap_start = n
        if gap_start is not None:
            seq_gaps.append([gap_start, hi])

    return {
        "prev_comment_clicks": clicks,
        "min_seq_seen": min_seq,
        "urls": ordered,
        "url_count": len(ordered),
        "cache_hits": cache_hits,
        "clicked_new": clicked_new,
        "clipboard_rows": clipboard_rows,
        "skipped_before_resume": skipped_before_resume,
        "seq_range": [min(all_seqs_seen), max(all_seqs_seen)] if all_seqs_seen else None,
        "seq_gaps": seq_gaps,
    }


def _read_link_url(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXURL")) or _ax_str(_ax_get(element, "AXValue")) or ""


URL_DOMAIN_PAT = re.compile(
    r"(?:https?://|www\.)[^\s<>]+"
    r"|(?:https?://)?(?:[\w.-]+\.)?(?:naver\.com|naver\.me|tistory\.com|blog\.me|"
    r"clip\.naver\.com|blog\.naver\.com)[^\s<>]*",
    re.I,
)


_DOMAIN_OCR_FIXES = tuple(
    (re.compile(pat + r"(?=\.naver\.com)", re.I), "blog")
    for pat in ("bloq", "bI0g", "bI0q", "bIoq", "bl0g", "bl0q")
)


def _fix_ocr_domain_typos(url: str) -> str:
    """URL 도메인 부분만 골라 OCR 흔한 오인식을 보정 (경로/쿼리는 원본 유지).

    2026-07-06 실측: OCR로 읽은 "blog.naver.com"이 g/q, l/I 혼동으로
    bloq/bIoq/bI0g 등으로 깨지는 사례 확인. 경로·쿼리는 사용자가 정한
    임의 문자열이라 신뢰 있게 보정할 방법이 없어 건드리지 않는다.
    """
    idx = url.find("://")
    if idx < 0:
        return url
    scheme_end = idx + 3
    slash = url.find("/", scheme_end)
    domain = url[scheme_end:] if slash < 0 else url[scheme_end:slash]
    rest = "" if slash < 0 else url[slash:]
    for pat, repl in _DOMAIN_OCR_FIXES:
        domain = pat.sub(repl, domain)
    return url[:scheme_end] + domain + rest


def _filter_urls(urls: List[str]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for url in urls:
        url = _fix_ocr_domain_typos(url.strip().rstrip(".,;:)]}>\"'"))
        if not url:
            continue
        if url.startswith("www."):
            url = "https://" + url
        if not url.startswith("http"):
            if any(d in url.lower() for d in ("naver.", "tistory.", "blog.me")):
                url = "https://" + url.lstrip("/")
            else:
                continue
        low = url.lower()
        if any(skip in low for skip in SKIP_URL_PARTS):
            continue
        if url.endswith("…") or url.endswith("..."):
            continue
        if low in seen:
            continue
        seen.add(low)
        out.append(url)
    return out


def _collect_urls_from_root(root: Any, *, limit: int = 1200) -> List[str]:
    """경량 AX 순회로 URL 수집 (가상 스크롤 — 한 화면씩). Windows는 OCR도 보강."""
    texts: List[str] = []
    links: List[str] = []
    for role, blob, _center, el in _iter_ax(root, max_depth=9, limit=limit):
        if role == "AXLink":
            u = _read_link_url(el) or blob
            if u:
                links.append(u.strip())
        if blob:
            texts.append(blob)

    # Windows: 톡게시판은 커스텀 렌더링이라 AX로는 댓글 내용이 거의 안 보인다
    # (2026-07-06 실측 확인). 화면 캡처 OCR로 보이는 텍스트를 추가로 긁는다.
    # OCR은 URL 문자를 오인식할 수 있어(예: "l"↔"1", "0"↔"o") 이 값은 참고용
    # 보강일 뿐, 정확도가 중요하면 별도 검증이 필요하다.
    hwnd = getattr(root, "hwnd", None)
    if hwnd:
        try:
            from kakaotalk_rpa.platform.win.ocr import ocr_lines_hwnd

            texts.extend(ocr_lines_hwnd(hwnd))
        except Exception:
            pass

    extra: List[str] = []
    for text in texts:
        extra.extend(URL_DOMAIN_PAT.findall(text))

    return _filter_urls(list(dict.fromkeys(links + extract_urls_from_texts(texts) + extra)))


def _vote_harvest_roots(pid: int) -> List[Any]:
    """톡게시판 패널만 스캔 — 채팅창 전체(메시지 수천)는 제외."""
    panel = _talkboard_panel(pid)
    if panel:
        return [panel]
    # 패널 AX 미노출 시에만 방 창 1개 (메인 '카카오톡' 제외)
    for win in _all_windows(pid):
        title = _ax_str(_ax_get(win, "AXTitle")).strip()
        if title and title != "카카오톡":
            return [win]
    return []


def _vote_comment_scroll_center(
    pid: int, *, y_fraction: float = 0.62
) -> Optional[tuple[float, float]]:
    """
    톡게시판 패널 댓글 영역 중심 (휠 스크롤용).

    y_fraction(기본 0.62)은 패널 높이에서 댓글 영역이 시작되는 지점의
    비율 — 자동 모드는 창 크기·위치가 고정(`win32_ui.prepare_kakaotalk_window`)
    이라 이 값 하나로 항상 댓글 영역 안에 들어오지만, 수동 모드는 사용자가
    임의 크기로 남겨둔 창을 그대로 쓰므로 같은 비율이 댓글 영역을 벗어날 수
    있다(2026-07-07 실사용자 관찰). 호출부(`harvest_batch_with_scroll`)가
    필요시 다른 비율로 재시도할 수 있도록 파라미터화.
    """
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    panel = _talkboard_panel(pid)
    if panel:
        pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
        size = _parse_ax_size(_ax_get(panel, "AXSize"))
        if pos and size:
            return pos[0] + size[0] * 0.5, pos[1] + size[1] * y_fraction
    return _vote_panel_center(pid)


def harvest_vote_panel(
    pid: int,
    *,
    prev_comment_clicks: int = 0,
    scroll_rounds: int = 40,
    scroll_pause: float = 0.12,
) -> List[str]:
    """
    댓글 영역을 위→아래로 스크롤하며 URL 누적 수집.
    카카오톡은 가상 스크롤이라 로드된 댓글도 화면에 보일 때만 AX에 노출됨.
    """
    activate_app(pid)
    seen: set[str] = set()
    ordered: List[str] = []

    def merge(urls: List[str]) -> int:
        added = 0
        for u in urls:
            key = u.lower()
            if key in seen:
                continue
            seen.add(key)
            ordered.append(u)
            added += 1
        return added

    def scan() -> int:
        added = 0
        for root in _vote_harvest_roots(pid):
            added += merge(_collect_urls_from_root(root))
        return added

    center = _vote_comment_scroll_center(pid)
    if not center:
        scan()
        return ordered

    click_at(center[0], center[1])
    time.sleep(0.1)

    # 맨 위(순번 1 근처)부터
    for _ in range(10):
        mouse_scroll_at(center[0], center[1], lines=8, times=2)
        time.sleep(0.05)
    scan()

    # 페이지당 ~20댓글 × (이전댓글 클릭+1) 페이지분 스크롤
    pages = max(1, int(prev_comment_clicks) + 1)
    min_rounds = max(scroll_rounds, pages * 14)
    max_rounds = min_rounds + 24

    no_new = 0
    for i in range(max_rounds):
        mouse_scroll_at(center[0], center[1], lines=-3, times=2)
        time.sleep(scroll_pause)
        added = scan()
        if added == 0:
            no_new += 1
            if i >= min_rounds and no_new >= 10:
                break
        else:
            no_new = 0

    return ordered


def list_talkboard_votes(
    pid: int,
    *,
    title_patterns: Sequence[str],
    include_date_only: bool = False,
) -> List[tuple[Any, str, float]]:
    """톡게시판 패널의 투표 제목 목록. y 큰 쪽 = 아래 = 최근."""
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    panel = _talkboard_panel(pid)
    if not panel:
        return []

    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    if current_platform() == "win" and isinstance(panel, HwndElement):
        from kakaotalk_rpa.platform.win.talkboard import (
            is_on_vote_tab_win,
            list_talkboard_vote_cards_win,
        )

        if not is_on_vote_tab_win(panel.hwnd, pid=pid):
            # 하트 일정은 제목에 '공감'/'투표'가 없고 왼쪽 날짜가 '11.19'라
            # 화면 상태가 unknown으로 남는다. 공지(덧글 수)가 아니면 카드를 읽는다.
            from kakaotalk_rpa.platform.win.talkboard import (
                _schedule_cards_visible,
            )

            if not title_patterns or not _schedule_cards_visible(
                panel.hwnd, title_patterns
            ):
                return []

        cards = list_talkboard_vote_cards_win(
            panel.hwnd, title_patterns, include_date_only=include_date_only
        )
        if not title_patterns:
            # Mac 과 동일: 패턴 없으면 VOTE_CARD_HINTS 매칭만
            cards = [
                c for c in cards if _matches_patterns(c[1], title_patterns)
            ]
        return cards

    seen: set[str] = set()
    cards: List[tuple[Any, str, float]] = []
    pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
    size = _parse_ax_size(_ax_get(panel, "AXSize"))

    for role, blob, center, el in _iter_ax(panel, max_depth=6, limit=600):
        if role not in ("AXStaticText", "AXTextArea", "AXButton", "AXCell"):
            continue
        if not center or center[0] < 10 or center[1] < 0:
            continue
        if pos and size:
            if not (pos[0] <= center[0] <= pos[0] + size[0]):
                continue
            if not (pos[1] + 50 <= center[1] <= pos[1] + size[1]):  # 탭 바 아래
                continue
        text = blob.strip()
        if len(text) < 4 or text in seen:
            continue
        if text in (
            "투표",
            "공지",
            "일정",
            "퀴즈",
            "참여",
            "투표하러 가기",
            "상세보기",
            "진행 중인 투표",
            "종료된 투표",
        ):
            continue
        if "톡게시판" in text or "공개투표로 확인" in text:
            continue
        if len(text) > 80:
            continue
        # 날짜 포함 투표 제목만 (목록 UI 문구 제외) — 슬래시("07/06")뿐 아니라
        # 한글 표기("7월 7일")도 인정(2026-07-08, platform/win/talkboard.py의
        # _VOTE_DATE_IN_TITLE과 동일하게 맞춤).
        if not re.search(r"\d{1,2}/\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일", text):
            continue
        if not _matches_patterns(text, title_patterns):
            continue
        if title_patterns and not any(p in text for p in title_patterns):
            continue
        seen.add(text)
        cards.append((el, text, center[1]))

    # 최근 = 화면 위쪽 (y 작음)
    cards.sort(key=lambda c: c[2])
    return cards


# 목록 카드에만 있고 상세에는 없는 문구는 제외
_VOTE_DETAIL_MARKERS = (
    "이전 댓글 보기",
    "다시 투표하기",
    "투표 마감",
    "종료된 투표입니다",
)
# 목록 카드 행에서 상세 진입용 (제목보다 우선)
_VOTE_ROW_ACTIONS = ("상세보기", "투표하러 가기", "참여")


def _vote_detail_open(pid: int) -> bool:
    """투표 상세(댓글) 화면인지 — 목록이 아님."""
    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    panel = _talkboard_panel(pid)
    if current_platform() == "win" and panel and isinstance(panel, HwndElement):
        from kakaotalk_rpa.platform.win.talkboard import vote_detail_open_win

        return vote_detail_open_win(panel.hwnd, pid=pid)

    for root in _vote_harvest_roots(pid):
        for _role, blob, center, _el in _iter_ax(root, max_depth=5, limit=250):
            if not center or center[1] < 0 or not blob:
                continue
            if any(m in blob for m in _VOTE_DETAIL_MARKERS):
                return True
    return False


def _wait_vote_detail(pid: int, *, timeout: float = 1.6) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _vote_detail_open(pid):
            return True
        time.sleep(0.12)
    return False


def _find_vote_row_action(
    panel: Any, title_center: tuple[float, float]
) -> Optional[tuple[Any, tuple[float, float], str]]:
    """제목과 같은 카드 행의 상세보기/참여 버튼."""
    tx, ty = title_center
    best: Optional[tuple[Any, tuple[float, float], str, float]] = None
    for _role, blob, center, el in _iter_ax(panel, max_depth=6, limit=600):
        if not center or center[0] < 10:
            continue
        text = blob.strip()
        if text not in _VOTE_ROW_ACTIONS:
            continue
        # 같은 행: y 가깝고, 제목보다 오른쪽(또는 카드 안)
        if abs(center[1] - ty) > 55:
            continue
        if center[0] < tx - 40:
            continue
        score = abs(center[1] - ty) + (0 if text == "상세보기" else 20)
        if best is None or score < best[3]:
            best = (el, center, text, score)
    if not best:
        return None
    return best[0], best[1], best[2]


def _click_talkboard_vote_title(
    pid: int,
    vote_title: str,
    *,
    title_element: Any = None,
    target_date_labels: Sequence[str] = (),
    row_index: Optional[int] = None,
    board_tab: str = "vote",
) -> dict:
    """톡게시판 목록에서 투표 카드 클릭 후 상세 진입 검증."""
    from kakaotalk_rpa.platform.loader import current_platform
    from kakaotalk_rpa.platform.win.ax import HwndElement

    panel = _talkboard_panel(pid)
    if not panel:
        return {
            "ok": False,
            "channel": CHANNEL_AX,
            "method": "none",
            "detail": "패널 없음",
            "opened": False,
        }

    if current_platform() == "win" and isinstance(panel, HwndElement):
        from kakaotalk_rpa.platform.win.talkboard import click_talkboard_vote_title_win

        click_pos = title_element if isinstance(title_element, tuple) else None
        return click_talkboard_vote_title_win(
            pid,
            vote_title,
            target_date_labels=target_date_labels,
            row_index=row_index,
            click_pos=click_pos,
            board_tab=board_tab,
        )

    el = title_element
    center = element_center(el) if el is not None else None
    if not center:
        for _role, blob, c, node in _iter_ax(panel, max_depth=6, limit=600):
            if not c or c[0] < 10:
                continue
            if blob.strip() != vote_title:
                continue
            el, center = node, c
            break

    if not center:
        return {
            "ok": False,
            "channel": CHANNEL_AX,
            "method": "none",
            "detail": f"목록에서 제목 미발견: {vote_title[:40]!r}",
            "opened": False,
        }

    attempts: List[tuple[str, Any]] = []

    action = _find_vote_row_action(panel, center)
    if action:
        a_el, a_center, a_label = action
        attempts.append((f"row_{a_label}", (a_el, a_center)))

    attempts.append(("title_ax", (el, center)))
    attempts.append(("title_mouse", (el, center)))
    # 카드 본문(제목 왼쪽·아래) — 아이콘/뱃지 피함
    attempts.append(("card_body", (None, (center[0] - 12, center[1] + 14))))

    method_used = "none"
    pos = center
    for method, (target_el, pos) in attempts:
        activate_app(pid)
        if method == "title_ax" and target_el is not None:
            try:
                click(target_el)
            except Exception:
                click_at(pos[0], pos[1])
        elif method.startswith("row_") and target_el is not None:
            try:
                click(target_el)
            except Exception:
                click_at(pos[0], pos[1])
        elif method == "title_mouse":
            click_at(pos[0], pos[1], clicks=2)
        else:
            click_at(pos[0], pos[1])

        method_used = method
        if _wait_vote_detail(pid):
            return {
                "ok": True,
                "channel": CHANNEL_AX_MOUSE,
                "method": method_used,
                "pos": pos,
                "opened": True,
                "detail": f"상세 진입 확인 ({method_used})",
            }

    return {
        "ok": False,
        "channel": CHANNEL_AX_MOUSE,
        "method": method_used,
        "pos": pos,
        "opened": False,
        "detail": f"클릭했으나 상세 미표시 (last={method_used})",
    }


def check_current_screen_vote_title(pid: int, title_patterns: list) -> tuple[bool, str]:
    """
    현재 화면(톡게시판 패널)에 보이는 텍스트가 기대하는 투표 제목 패턴 중
    하나라도 포함하는지 확인한다(반환값: (일치 여부, 확인에 쓴 텍스트 일부)).

    수동 모드는 사용자가 화면을 직접 준비하고 Enter만 누르면 그 화면을
    그대로 믿고 수집을 시작한다 — 방을 제대로 안 바꾸고(또는 이전 방을
    그대로 열어둔 채) Enter를 눌러버리면, 완전히 다른 방으로 안내됐는데도
    이전 방과 똑같은 내용을 또 수집해버리는 사고가 날 수 있다(2026-07-07
    실사용자 사례: 서로 다른 두 방을 준비하라고 안내했는데, 두 번째 방
    실행 결과가 첫 번째 방과 URL 192개까지 완전히 동일하게 나옴 — 같은
    화면을 두 번 스캔한 것으로 추정). 확인 자체가 불확실하면(패널을 못
    찾음 등) 과탐보다 통과가 안전하므로 True를 반환한다.
    """
    if not title_patterns:
        return True, ""
    try:
        panel = _talkboard_panel(pid)
        hwnd = getattr(panel, "hwnd", None)
        if not hwnd:
            return True, ""
        from kakaotalk_rpa.platform.win.talkboard import _panel_texts

        texts = _panel_texts(hwnd)
        joined = " ".join(texts)
    except Exception:
        return True, ""
    matched = any(p in joined for p in title_patterns)
    return matched, joined[:200]


def harvest_urls_from_current_screen(
    pid: int,
    room_name: str,
    *,
    resume_from_seq: Optional[int] = None,
    known_urls: Optional[Sequence[str]] = None,
) -> dict:
    """
    반자동 모드(2026-07-07 사용자 요청) — 방 열기~톡게시판 진입~투표 탭~투표
    카드 클릭~이전 댓글 전체 로드~맨 위 스크롤까지 이어지는 자동화 경로가
    길어서, 중간 어느 한 곳만 실패해도 방 전체가 0건으로 끝나버리는 문제가
    반복됐다. 이 함수는 그 준비 과정 전부를 생략하고 — 사용자가 이미 투표
    상세 화면을 열어 이전 댓글을 전부 로드하고 맨 위(첫 댓글)까지 스크롤해둔
    상태라고 가정한 뒤 — 그 지점부터 링크만 훑는다(STEP1~6 없음).

    자동 모드와 달리 방 정리(톡게시판/채팅창 닫기)도 하지 않는다 — 다음 방도
    사용자가 직접 준비하는 방식이라, 창을 계속 열어두거나 닫는 건 사용자의
    판단에 맡긴다.

    resume_from_seq는 "이어서 추출"(이미 저장된 URL이 있는 방)에서만 넘어온다
    — `load_comments_and_harvest_urls_via_click`에 그대로 전달해 이미 확보한
    순번 구간을 스킵하게 한다(2026-07-09 사용자 요청).
    """
    from kakaotalk_rpa.vote_merge import merged_max_seq

    log = StepLog()
    load_info = load_comments_and_harvest_urls_via_click(
        pid, skip_prep=True, resume_from_seq=resume_from_seq, known_urls=known_urls
    )
    urls = list(load_info.get("urls") or [])
    log.entries = list(load_info.get("steps") or [])
    log.add(
        "수동모드_URL_수집",
        bool(urls),
        CHANNEL_AX_MOUSE,
        f"{len(urls)}개 (클릭 없이 현재 화면부터 수동 준비 모드로 수집)",
    )
    vote_title = f"{room_name} (수동)"
    return {
        "status": "ok" if urls else "error",
        "method": "manual",
        "scope": "window",
        "window_title": room_name,
        "votes": [
            {
                "vote_title": vote_title,
                "url_count": len(urls),
                "urls": urls,
                "prev_comment_clicks": load_info.get("prev_comment_clicks", 0),
                "min_seq_seen": load_info.get("min_seq_seen"),
                "max_seq_seen": merged_max_seq(None, load_info, accumulate=False),
                "cache_hits": load_info.get("cache_hits", 0),
                "clicked_new": load_info.get("clicked_new", 0),
            }
        ],
        "url_count": len(urls),
        "steps": log.entries,
        "error": None if urls else "URL 없음",
        "votes_requested": 1,
        "votes_succeeded": 1 if urls else 0,
    }


def _schedule_list_fingerprint(pid: int) -> str:
    panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
    hwnd = getattr(panel, "hwnd", None) if panel else None
    if not hwnd:
        return ""
    from kakaotalk_rpa.platform.win.talkboard import _panel_texts

    return "\n".join(t.strip() for t in _panel_texts(hwnd) if t.strip())


def _scroll_schedule_list_to_bottom(pid: int, *, max_steps: int = 8) -> None:
    """일정 목록은 날짜순이라 최신이 맨 아래다. 화면이 더 안 바뀔 때까지 내린다."""
    from kakaotalk_rpa.console import trace

    prev = _schedule_list_fingerprint(pid)
    for step in range(max_steps):
        center = _vote_comment_scroll_center(pid, y_fraction=0.55)
        if not center:
            trace("일정목록 스크롤 위치 없음")
            return
        mouse_scroll_at(center[0], center[1], lines=-6, times=2)
        time.sleep(0.4)
        _invalidate_talkboard_ocr(pid)
        current = _schedule_list_fingerprint(pid)
        if current and current == prev:
            trace(f"일정목록 맨 아래 도달 (스크롤 {step + 1}회)")
            return
        prev = current
    trace(f"일정목록 스크롤 {max_steps}회 후 중단")


def _list_votes_until(
    pid: int,
    patterns: Sequence[str],
    accept: Any,
    *,
    max_scrolls: int = 3,
    newest_at_bottom: bool = False,
) -> List[tuple[Any, str, float]]:
    """
    투표 목록을 읽되, accept(cards)가 참이 될 때까지 목록을 아래로 조금씩
    스크롤하며 다시 읽는다. 내일 투표가 이미 올라온 밤 시간에는 오늘 투표가
    "종료된 투표" 아래로 밀려 첫 화면에 안 보인다(2026-11-15 실측).
    끝까지 못 찾으면 마지막으로 읽은 목록을 그대로 돌려준다.

    일정 탭은 최신이 아래라, 찾기 전에 목록 맨 아래까지 내린다.
    """
    if newest_at_bottom:
        _scroll_schedule_list_to_bottom(pid)
        return list_talkboard_votes(
            pid, title_patterns=patterns, include_date_only=True
        )
    cards = list_talkboard_votes(pid, title_patterns=patterns)
    for _ in range(max_scrolls):
        if accept(cards):
            break
        center = _vote_comment_scroll_center(pid, y_fraction=0.5)
        if not center:
            break
        mouse_scroll_at(center[0], center[1], lines=-3, times=1)
        time.sleep(0.5)
        cards = list_talkboard_votes(pid, title_patterns=patterns)
    return cards


def _open_vote_detail_from_notice(
    pid: int,
    patterns: Sequence[str],
    target_labels: Sequence[str],
    log: StepLog,
) -> Optional[str]:
    """
    공지 목록에서 대상 날짜의 투표 제목을 찾아 클릭하고, 열린 상세 화면의
    날짜가 맞는지 확인한다. 성공하면 날짜 라벨("MM/DD"), 아니면 None
    (상세가 잘못 열렸으면 뒤로 돌아간 뒤 None).
    """
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return None
    from kakaotalk_rpa.platform.win.talkboard import (
        click_detail_back_win,
        detail_matches_target_date,
        find_notice_vote_title_pos,
        vote_detail_open_win,
    )

    panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
    hwnd = getattr(panel, "hwnd", None) if panel else None
    if not hwnd:
        return None
    found = find_notice_vote_title_pos(hwnd, patterns, target_labels)
    if not found:
        log.add("공지에서_투표_진입", False, CHANNEL_AX, "공지 목록에 대상 투표 제목 없음 → 투표 탭 경로")
        return None
    text, cx, cy = found
    # 한 번 클릭으로는 상세가 열리지 않고 더블클릭해야 열린다(2026-11-15 실측).
    click_at(cx, cy, clicks=2)

    ok = False
    deadline = time.time() + 5.0
    while time.time() < deadline:
        time.sleep(0.3)
        panel = _talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
        hwnd = getattr(panel, "hwnd", None) or hwnd
        if detail_matches_target_date(hwnd, target_labels):
            ok = True
            break
    log.add(
        "공지에서_투표_진입",
        ok,
        CHANNEL_MOUSE,
        f"{text[:50]!r} pos=({cx:.0f},{cy:.0f})"
        + ("" if ok else " | 상세 날짜 확인 실패 → 투표 탭 경로"),
    )
    if ok:
        return target_labels[0]
    if vote_detail_open_win(hwnd, pid=pid):
        click_detail_back_win(hwnd, pid=pid, chat_hwnd=_session_chat_hwnd)
    return None


def extract_vote_urls_for_room(
    pid: int,
    room_name: str,
    *,
    vote_settings: Optional[VoteSettings] = None,
    chat_scroll_rounds: int = 18,
    vote_scroll_rounds: int = 20,
    prior_room: Optional[dict] = None,
) -> dict:
    """
    방 열기 → 메뉴 → 톡게시판 → 투표 탭 → 투표 N개
    → 이전 댓글 전체 로드 → URL.

    prior_room을 주면(2026-07-10 사용자 요청 — "자동모드에서도 투표완료가
    아니면 이어서 하게 해줘") 이전에 저장된 이 방의 결과(RoomExtractResult.
    to_dict() 형태)와 대조한다 — 종료시간이 설정된 패턴은 마지막 추출이
    종료시간 이후에 끝났을 때만(수동 모드와 동일한 판단,
    `vote_extractor`의 이슈 99 참고) "완료"로 보고 클릭 자체를 건너뛰어
    저장된 결과를 그대로 재사용하고, 아직 안 끝났으면 다시 클릭해서
    이전 URL에 이어붙인다. 예전엔 자동 모드가 "오늘 이미 데이터가 있으면
    방 전체를 통째로 스킵"만 했었는데(`_room_is_done`), 이 때문에 종료시간
    전에 다시 실행해도 그냥 다음 방으로 넘어가 버려 새 댓글을 놓치고
    있었다.
    """
    from datetime import date, datetime as _dt

    from kakaotalk_rpa.vote_merge import (
        _find_prior_vote,
        _is_after_end_time,
        _merge_urls,
        merged_max_seq,
        resume_start_seq,
    )

    del chat_scroll_rounds
    settings = vote_settings or VoteSettings()
    log = StepLog()
    votes_out: List[dict] = []

    patterns = settings.title_patterns
    end_times = list(settings.end_times or [])
    prior_votes = list((prior_room or {}).get("votes") or [])
    today = date.today().isoformat()
    pattern_count = len(patterns) or 1
    board_tabs = [settings.board_tab_for_index(i) for i in range(pattern_count)]
    primary_tab = board_tabs[0]
    if patterns:
        log.add(
            "투표_설정",
            True,
            CHANNEL_LOGIC,
            f"count={settings.effective_count()}, patterns={list(patterns)}, "
            f"tabs={board_tabs}",
        )
    else:
        log.add(
            "투표_설정",
            True,
            CHANNEL_LOGIC,
            "title_patterns 미지정 → 최근 1개",
        )

    # 투표가 하나뿐인 방은 그 투표 글이 공지 목록에도 올라와 있어, 투표 탭을
    # 누르고 목록을 다시 읽는 단계 없이 공지에서 바로 상세로 들어갈 수 있다
    # (2026-11-15 사용자 제안). 못 찾으면 기존 투표 탭 경로로 이어간다.
    #
    # 투표가 여러 개인 방(4·5번 방)은 반드시 투표 탭으로 간다. 그런 방을 패턴
    # 하나로 좁혀 실행하면(투표고유번호 42 등) count·patterns가 1개로 보이지만
    # room_ids는 방 전체 투표 수만큼 그대로 남아 있어 그걸로 구분한다.
    target_labels = settings.target_date_labels()
    # 일정 탭으로 지정된 방은 공지 목록을 거치지 않는다.
    if (
        primary_tab == "vote"
        and all(tab == "vote" for tab in board_tabs)
        and settings.effective_count() == 1
        and len(patterns) == 1
        and len(settings.room_ids or []) <= 1
        and target_labels
    ):
        board = open_talkboard_vote_tab(pid, room_name, click_vote_tab=False)
        if board.get("status") == "ok" and not board.get("vote_detail_ready"):
            notice_date = _open_vote_detail_from_notice(pid, patterns, target_labels, log)
            if notice_date:
                board = {
                    **board,
                    "vote_detail_ready": True,
                    "vote_detail": {"primary_date": notice_date},
                }
            else:
                board = open_talkboard_vote_tab(
                    pid, room_name, board=board, title_patterns=patterns
                )
    else:
        board = open_talkboard_vote_tab(
            pid,
            room_name,
            board_tab=primary_tab,
            title_patterns=patterns,
        )
    # open_talkboard 가 이미 [단계] 출력함 — 항목만 병합
    log.entries.extend(board.get("steps") or [])
    if board.get("status") != "ok":
        # 이 방을 포기하고 넘어가기 전에 톡게시판·채팅창을 반드시 정리한다.
        # 예전엔 여기서 정리 없이 바로 return해, 이 방의 톡게시판/채팅창이
        # 열린 채로 남아 다음 방 검색·오픈이 엉뚱한(이전 방의) 창을 건드리는
        # 연쇄 실패로 이어졌다(2026-07-06 실측: 톡게시판 실패 방 다음의 방
        # 2개가 연달아 "검색 후 채팅창이 열리지 않음"으로 실패).
        close_info = _close_room_after_extraction(pid, room_name)
        log.add(
            "방_정리",
            close_info.get("closed", False),
            CHANNEL_MOUSE,
            f"톡게시판={close_info.get('talkboard_closed')} 채팅창={close_info.get('chat_closed')}",
        )
        return {
            "status": "error",
            "error": board.get("error") or "톡게시판 접근 실패",
            "steps": log.entries,
            "votes": [],
            "url_count": 0,
            "method": "talkboard",
            "window_title": board.get("window_title"),
        }

    title = board.get("window_title") or room_name

    if board.get("vote_detail_ready"):
        vd = board.get("vote_detail") or {}
        primary = vd.get("primary_date") or ""
        pat = (patterns[0] if patterns else "공감&투표")
        vote_title = f"{primary} {pat}".strip() if primary else pat
        end_time_str = end_times[0] if end_times else None

        prior_vote = _find_prior_vote(prior_votes, pattern=pat, vote_title=vote_title)
        if prior_vote and prior_vote.get("date") not in (None, today):
            prior_vote = None
        prior_urls = list((prior_vote or {}).get("urls") or [])

        already_covered_deadline = False
        if end_time_str and prior_vote and prior_vote.get("last_extracted_at"):
            try:
                already_covered_deadline = _is_after_end_time(
                    end_time_str, now=_dt.fromisoformat(prior_vote["last_extracted_at"])
                )
            except Exception:
                already_covered_deadline = False

        if end_time_str and already_covered_deadline and prior_urls:
            log.add(
                "투표[1/1]_투표완료",
                True,
                CHANNEL_LOGIC,
                f"마지막 추출({prior_vote.get('last_extracted_at')})이 종료시간 "
                f"{end_time_str} 이후라 재추출 생략, URL {len(prior_urls)}개 유지",
            )
            votes_out.append(dict(prior_vote))
            total = len(prior_urls)
            close_info = _close_room_after_extraction(pid, room_name)
            log.add(
                "방_정리",
                close_info.get("closed", False),
                CHANNEL_MOUSE,
                f"톡게시판={close_info.get('talkboard_closed')} 채팅창={close_info.get('chat_closed')}",
            )
            return {
                "status": "ok",
                "method": "talkboard",
                "scope": "window",
                "window_title": title,
                "votes": votes_out,
                "url_count": total,
                "votes_requested": 1,
                "votes_succeeded": 1,
                "steps": log.entries,
                "error": None,
                "vote_detail_ready": True,
            }

        log.add(
            "투표_상세_단축",
            True,
            CHANNEL_LOGIC,
            f"지정 투표 상세 이미 열림 → 목록·클릭 생략 title={vote_title!r}",
        )
        resume_from_seq = (
            resume_start_seq(prior_vote, prior_urls) if (end_time_str and prior_urls) else None
        )
        load_info = load_comments_and_harvest_urls_via_click(
            pid, resume_from_seq=resume_from_seq, known_urls=prior_urls
        )
        new_urls = list(load_info.get("urls") or [])
        urls = _merge_urls(prior_urls, new_urls) if end_time_str else new_urls
        log.add(
            "투표[1/1]_이전댓글_로드",
            True,
            CHANNEL_AX_MOUSE,
            f"클릭 {load_info['prev_comment_clicks']}회 "
            f"min_seq={load_info['min_seq_seen']} "
            f"캐시히트={load_info.get('cache_hits', 0)} "
            f"신규클릭={load_info.get('clicked_new', 0)} "
            f"순번누락구간={load_info.get('seq_gaps')}",
        )
        log.add(
            "투표[1/1]_URL_수집",
            bool(urls),
            CHANNEL_AX_MOUSE,
            f"{len(urls)}개",
        )
        votes_out.append(
            {
                "vote_title": vote_title,
                "title_pattern": pat,
                "url_count": len(urls),
                "urls": urls,
                "prev_comment_clicks": load_info["prev_comment_clicks"],
                "min_seq_seen": load_info["min_seq_seen"],
                "max_seq_seen": merged_max_seq(
                    prior_vote, load_info, accumulate=bool(end_time_str)
                ),
                # url_count가 이어서 추출 시 이전 회차분까지 누적하므로(위
                # urls=_merge_urls), 클릭/캐시 통계도 같은 방식으로 누적해야
                # "URL 개수 = 클릭 + 캐시"가 항상 성립한다(2026-07-13 사용자
                # 지적).
                "cache_hits": (
                    int((prior_vote or {}).get("cache_hits") or 0) if end_time_str else 0
                )
                + int(load_info.get("cache_hits") or 0),
                "clicked_new": (
                    int((prior_vote or {}).get("clicked_new") or 0) if end_time_str else 0
                )
                + int(load_info.get("clicked_new") or 0),
                "last_extracted_at": _dt.now().isoformat(),
            }
        )
        total = len(urls)
        close_info = _close_room_after_extraction(pid, room_name)
        log.add(
            "방_정리",
            close_info.get("closed", False),
            CHANNEL_MOUSE,
            f"톡게시판={close_info.get('talkboard_closed')} 채팅창={close_info.get('chat_closed')}",
        )
        return {
            "status": "ok" if urls else "error",
            "method": "talkboard",
            "scope": "window",
            "window_title": title,
            "votes": votes_out,
            "url_count": total,
            "votes_requested": 1,
            "votes_succeeded": 1 if urls else 0,
            "steps": log.entries,
            "error": None if urls else "URL 없음",
            "vote_detail_ready": True,
        }

    schedule_list = bool(board_tabs) and all(tab == "schedule" for tab in board_tabs)
    cards = _list_votes_until(
        pid,
        patterns,
        lambda c: len(select_vote_cards(c, settings)) >= settings.effective_count(),
        newest_at_bottom=schedule_list,
    )
    all_titles = [t for _e, t, _y in cards]
    selected = select_vote_cards(cards, settings, newest_at_bottom=schedule_list)
    selected_titles = [t for _e, t in selected]
    order_label = "아래가 최신" if schedule_list else "최신순"
    log.add(
        "투표_후보_선정",
        bool(selected),
        CHANNEL_AX,
        f"목록({order_label}) {all_titles[:8]} → 선택 {selected_titles}",
    )

    if not selected:
        close_info = _close_room_after_extraction(pid, room_name)
        log.add(
            "방_정리",
            close_info.get("closed", False),
            CHANNEL_MOUSE,
            f"톡게시판={close_info.get('talkboard_closed')} 채팅창={close_info.get('chat_closed')}",
        )
        return {
            "status": "error",
            "error": "조건에 맞는 투표 없음",
            "steps": log.entries,
            "votes": [],
            "url_count": 0,
            "method": "talkboard",
            "window_title": title,
        }

    for idx, (title_element, vote_title) in enumerate(selected):
        prefix = f"투표[{idx + 1}/{len(selected)}]"
        pattern = patterns[idx] if idx < len(patterns) else None
        end_time_str = end_times[idx] if idx < len(end_times) else None

        prior_vote = _find_prior_vote(prior_votes, pattern=pattern, vote_title=vote_title)
        if prior_vote and prior_vote.get("date") not in (None, today):
            prior_vote = None
        prior_urls = list((prior_vote or {}).get("urls") or [])

        already_covered_deadline = False
        if end_time_str and prior_vote and prior_vote.get("last_extracted_at"):
            try:
                already_covered_deadline = _is_after_end_time(
                    end_time_str, now=_dt.fromisoformat(prior_vote["last_extracted_at"])
                )
            except Exception:
                already_covered_deadline = False

        if end_time_str and already_covered_deadline and prior_urls:
            # 종료시간이 지났고, 그 이후에 이미 한 번 더 추출까지 끝냈다면
            # 클릭 자체를 생략하고 저장된 결과를 그대로 쓴다(2026-07-10
            # 사용자 요청 — "자동모드에서도 투표완료가 아니면 이어서 하게").
            log.add(
                f"{prefix}_투표완료",
                True,
                CHANNEL_LOGIC,
                f"{vote_title[:50]!r} — 마지막 추출({prior_vote.get('last_extracted_at')})이 "
                f"종료시간 {end_time_str} 이후라 재추출 생략, URL {len(prior_urls)}개 유지",
            )
            votes_out.append(dict(prior_vote))
            continue

        vote_tab = settings.board_tab_for_index(idx) if patterns else primary_tab
        list_patterns = [pattern] if pattern else patterns
        if not _ensure_on_vote_list(
            pid, room_name, list_patterns, log, prefix, board_tab=vote_tab
        ):
            log.add(
                f"{prefix}_제목_클릭",
                False,
                CHANNEL_LOGIC,
                "투표 목록 화면 복귀 실패",
            )
            continue

        cards_now = _list_votes_until(
            pid,
            patterns,
            lambda c, wanted=vote_title: any(t == wanted for _e, t, _y in c),
            newest_at_bottom=vote_tab == "schedule",
        )
        title_el_now = next(
            (e for e, t, _y in cards_now if t == vote_title),
            title_element,
        )
        if not any(t == vote_title for _e, t, _y in cards_now):
            log.add(
                f"{prefix}_목록_미발견",
                False,
                CHANNEL_AX,
                f"{vote_title[:40]!r} 현재 목록에 없음",
            )
            continue

        click_info = _click_talkboard_vote_title(
            pid,
            vote_title,
            title_element=title_el_now,
            target_date_labels=settings.target_date_labels(),
            row_index=settings.effective_row_index(),
            board_tab=vote_tab,
        )
        log.add(
            f"{prefix}_제목_클릭",
            click_info["ok"],
            click_info["channel"],
            f"{vote_title[:50]!r} | {click_info.get('detail') or click_info.get('method')}",
        )
        if not click_info["ok"]:
            continue

        resume_from_seq = (
            resume_start_seq(prior_vote, prior_urls) if (end_time_str and prior_urls) else None
        )
        load_info = load_comments_and_harvest_urls_via_click(
            pid, resume_from_seq=resume_from_seq, known_urls=prior_urls
        )
        new_urls = list(load_info.get("urls") or [])
        urls = _merge_urls(prior_urls, new_urls) if end_time_str else new_urls
        log.add(
            f"{prefix}_이전댓글_로드",
            True,
            CHANNEL_AX_MOUSE,
            f"클릭 {load_info['prev_comment_clicks']}회 "
            f"min_seq={load_info['min_seq_seen']} "
            f"캐시히트={load_info.get('cache_hits', 0)} "
            f"신규클릭={load_info.get('clicked_new', 0)} "
            f"순번누락구간={load_info.get('seq_gaps')}",
        )
        log.add(
            f"{prefix}_URL_수집",
            bool(urls),
            CHANNEL_AX_MOUSE,
            f"{len(urls)}개 (링크 클릭 확인 + 캐시 하이브리드)"
            + (f" (이전 {len(prior_urls)}개 + 신규 {len(urls) - len(prior_urls)}개)" if end_time_str else ""),
        )
        votes_out.append(
            {
                "vote_title": vote_title,
                "title_pattern": pattern,
                "url_count": len(urls),
                "urls": urls,
                "prev_comment_clicks": load_info["prev_comment_clicks"],
                "min_seq_seen": load_info["min_seq_seen"],
                "max_seq_seen": merged_max_seq(
                    prior_vote, load_info, accumulate=bool(end_time_str)
                ),
                # url_count가 이어서 추출 시 이전 회차분까지 누적하므로(위
                # urls=_merge_urls), 클릭/캐시 통계도 같은 방식으로 누적해야
                # "URL 개수 = 클릭 + 캐시"가 항상 성립한다(2026-07-13 사용자
                # 지적).
                "cache_hits": (
                    int((prior_vote or {}).get("cache_hits") or 0) if end_time_str else 0
                )
                + int(load_info.get("cache_hits") or 0),
                "clicked_new": (
                    int((prior_vote or {}).get("clicked_new") or 0) if end_time_str else 0
                )
                + int(load_info.get("clicked_new") or 0),
                "last_extracted_at": _dt.now().isoformat(),
            }
        )

        back_ok = close_vote_panel(pid)
        log.add(
            f"{prefix}_상세_닫기",
            back_ok,
            CHANNEL_MOUSE,
            "Tab×3 Space",
        )
        time.sleep(WAIT_AFTER_ESC)

    total = sum(v["url_count"] for v in votes_out)
    votes_requested = len(selected)
    votes_succeeded = sum(1 for v in votes_out if v["url_count"] > 0)
    ok = bool(votes_out) and total > 0
    partial = ok and votes_succeeded < votes_requested
    log.add(
        "방_추출_완료",
        ok,
        CHANNEL_LOGIC,
        f"투표 {votes_succeeded}/{votes_requested}개 성공, URL {total}개"
        + (" (부분 성공)" if partial else ""),
    )
    close_info = _close_room_after_extraction(pid, room_name)
    log.add(
        "방_정리",
        close_info.get("closed", False),
        CHANNEL_MOUSE,
        f"톡게시판={close_info.get('talkboard_closed')} 채팅창={close_info.get('chat_closed')}",
    )
    return {
        "status": "ok" if ok else "error",
        "method": "talkboard",
        "scope": "window",
        "window_title": title,
        "votes": votes_out,
        "url_count": total,
        "votes_requested": votes_requested,
        "votes_succeeded": votes_succeeded,
        "steps": log.entries,
        "error": None if ok else "URL 없음",
    }
