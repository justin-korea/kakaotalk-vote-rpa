"""채팅창 열기·투표 카드·이전 댓글 로드·URL 수집."""

from __future__ import annotations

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
from kakaotalk_rpa.room_finder import (
    click_room_in_chatlist_now,
    click_room_via_search_now,
)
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
WAIT_PREV_COMMENT = 0.3
WAIT_AFTER_ESC = 0.35
WAIT_ROOM = 0.55
# 투표 목록 네트워크 로딩 — 안 보이면 탭 좌우 이동으로 재요청
WAIT_VOTE_LIST_SEC = 2.5
VOTE_LIST_REFRESH_MAX = 2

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
        entry: dict = {
            "step": name,
            "ok": ok,
            "channel": channel,
            "channel_label": CHANNEL_LABELS.get(channel, channel),
            "detail": detail,
        }
        if extra:
            entry.update(extra)
        self.entries.append(entry)
        mark = "OK" if ok else "FAIL"
        print(
            f"[단계] {mark} | {entry['channel_label']} | {name}"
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
    activate_app(pid)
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
    목록에서 찾을 때는 이름 인식 즉시 더블클릭 (새 글로 목록 위치가 바뀌기 전).
    """
    # 1) 이미 해당 방 창이 열려 있으면 목록 클릭 없이 포커스만
    root, scope, title = find_chat_root(pid, room_name)
    if scope == "window" and _room_name_matches(title, room_name):
        _focus_chat_window(pid, root, room_name)
        _win_normalize_chat_room(pid, room_name)
        return root, scope, title

    # 2) 목록에서 이름 인식 즉시 더블클릭 (새 글로 위치 바뀌기 전)
    activate_app(pid)
    _ensure_chat_tab(app_root(pid))
    try:
        click_room_in_chatlist_now(pid, room_name)
    except Exception:
        # 목록에 안 보이면 검색 — 결과도 발견 즉시 클릭
        click_room_via_search_now(pid, room_name)

    time.sleep(pause_sec)
    root, scope, title = find_chat_root(pid, room_name)
    if scope != "window" or not _room_name_matches(title, room_name):
        # 목록이 밀렸을 수 있음 → 다시 찾아 즉시 클릭
        try:
            click_room_in_chatlist_now(pid, room_name)
        except Exception:
            click_room_via_search_now(pid, room_name)
        time.sleep(pause_sec)
        root, scope, title = find_chat_root(pid, room_name)

    if scope != "window" or not _room_name_matches(title, room_name):
        raise RuntimeError(
            f"잘못된 방 열림: 기대={room_name!r} 실제={title!r}"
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
    if not path.exists():
        return None
    try:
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


def _click_talkboard_vote_tab_win(pid: int, panel: Any, before: dict) -> Optional[dict]:
    """Windows: 투표 탭 마우스 이동·클릭 + 공지/투표 탭 검증."""
    from kakaotalk_rpa.platform.win.ax import HwndElement
    from kakaotalk_rpa.platform.win.talkboard import (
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
    switched = ensure_talkboard_vote_tab_win(pid, panel.hwnd, chat_hwnd=chat_hwnd)
    after = _panel_tab_signature(pid)
    verified = switched and is_on_vote_tab_win(
        panel.hwnd, pid=pid, chat_hwnd=chat_hwnd
    )
    source = "mouse_vote_tab"
    tx, ty = 0.0, 0.0
    resolved = resolve_vote_tab_pos(pid)
    if resolved:
        tx, ty, mouse_source = resolved
        source = mouse_source
    if not verified and resolved:
        tx, ty, mouse_source = resolved
        move_mouse(tx, ty)
        time.sleep(0.12)
        click_at(tx, ty)
        time.sleep(WAIT_TAB)
        after = _panel_tab_signature(pid)
        verified = is_on_vote_tab_win(panel.hwnd, pid=pid, chat_hwnd=chat_hwnd)
        source = mouse_source
    return {
        "method": f"win_mouse_{source}",
        "channel": CHANNEL_MOUSE,
        "label": "투표",
        "pos": (tx, ty),
        "index": 3,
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
        "error": None if verified else "투표 탭 클릭 후 검증 실패 (공지 탭?)",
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
    """
    nudges = 0
    directions = ("left", "right")
    for attempt in range(max_nudges + 1):
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            sig = _panel_tab_signature(pid)
            if sig.get("vote_count", 0) >= 1:
                detail = f"투표제목={sig['vote_count']}"
                if nudges:
                    detail += f" (탭새로고침 {nudges}회)"
                return {
                    "ok": True,
                    "signature": sig,
                    "nudges": nudges,
                    "detail": detail,
                }
            time.sleep(0.2)
        if attempt < max_nudges:
            via = directions[attempt % len(directions)]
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


def _click_talkboard_vote_tab(pid: int) -> dict:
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
        win_info = _click_talkboard_vote_tab_win(pid, panel, before)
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
    repainted = False
    state: dict = {}
    for i in range(10):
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
        # 절반 지점까지 내용이 안 보이면 — 커스텀 렌더링이 검은 화면으로 남는
        # 경우가 있어(2026-07-06 실측) 강제 리페인트 후 계속 폴링한다.
        if i == 4 and not repainted:
            repainted = True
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
        time.sleep(0.12)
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

    notice_ok = (
        on_notice
        or screen == "notice"
        or feed_kind == "notice"
    ) and not is_on_vote_tab_win(panel.hwnd)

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


def open_talkboard_vote_tab(pid: int, room_name: str, *, click_vote_tab: bool = True) -> dict:
    """
    STEP 3~5 — 톡게시판(공지) 진입 후 (선택) 투표 탭.
    click_vote_tab=False 이면 3+4단계만 수행.
    """
    board = open_talkboard(pid, room_name)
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

    tab_info = _click_talkboard_vote_tab(pid)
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
            f"(상단 3번째 탭) 검증="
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

    panel_votes = [t for _e, t, _y in list_talkboard_votes(pid, title_patterns=())]
    if not panel_votes:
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

    # 탭은 맞는데 목록만 비면(네트워크) 한 번 더 대기·탭 새로고침
    if not panel_votes:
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
                    t for _e, t, _y in list_talkboard_votes(pid, title_patterns=())
                ]

    geo_cards = list_talkboard_votes(pid, title_patterns=())
    has_geo = any(str(t).startswith("__row_") for _e, t, _y in geo_cards)
    list_ok = bool(panel_votes) or has_geo
    log.add(
        "투표_목록_조회",
        list_ok,
        CHANNEL_AX,
        f"텍스트 {len(panel_votes)}건 · geometry {len(geo_cards)}행",
    )

    return {
        "status": "ok",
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


def _matches_patterns(text: str, patterns: Sequence[str]) -> bool:
    if not patterns:
        return any(h in text for h in VOTE_CARD_HINTS)
    return any(p in text for p in patterns)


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


def select_vote_cards(
    cards: List[tuple[Any, str, float]],
    settings: VoteSettings,
) -> List[tuple[Any, str]]:
    """
    패턴·개수 규칙으로 대상 투표 선정. cards 는 이미 최근(상단) 순.
    title_patterns 가 여러 개면 패턴마다 최신 1개씩 (공감1·공감2 등).
    """
    if cards and str(cards[0][1]).startswith("__row_"):
        idx = settings.effective_row_index()
        if idx < len(cards):
            el, title, _y = cards[idx]
            return [(el, title)]
        return []

    date_labels = settings.target_date_labels()
    if date_labels:
        patterns = settings.title_patterns
        for el, title, _y in cards:
            if not any(lbl in title for lbl in date_labels):
                continue
            if patterns and not _matches_patterns(title, patterns):
                continue
            return [(el, title)]

    patterns = settings.title_patterns
    if not patterns:
        return [(c[0], c[1]) for c in cards[:1]]

    count = settings.effective_count()
    selected: List[tuple[Any, str]] = []
    used: set[str] = set()

    for pattern in patterns:
        if len(selected) >= count:
            break
        for el, title, _y in cards:
            if title in used:
                continue
            if pattern in title:
                selected.append((el, title))
                used.add(title)
                break

    if len(selected) < count:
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


def close_vote_detail_to_list(pid: int, *, max_esc: int = 3) -> bool:
    """투표 상세 → 목록 복귀 (톡게시판 유지). Esc 반복."""
    # activate_app(pid)는 항상 "카카오톡" 메인 창을 우선 포커스해 불필요하게
    # 화면이 튀게 만든다(2026-07-06 사용자 관찰로 확인) — 현재 방 채팅창이
    # 있으면 그 창만 포커스한다.
    if _session_chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
        except Exception:
            activate_app(pid)
    else:
        activate_app(pid)
    for _ in range(max_esc):
        if not _vote_detail_open(pid):
            return True
        press_shortcut(ESCAPE_KEY)
        time.sleep(WAIT_AFTER_ESC)
    return not _vote_detail_open(pid)


def _ensure_on_vote_list(
    pid: int,
    room_name: str,
    title_patterns: Sequence[str],
    log: StepLog,
    prefix: str,
) -> bool:
    """다음 투표 클릭 전 목록 화면 보장."""
    if _is_vote_list_visible(pid, title_patterns):
        return True

    if _vote_detail_open(pid):
        ok = close_vote_detail_to_list(pid)
        log.add(
            f"{prefix}_목록_복귀",
            ok and _is_vote_list_visible(pid, title_patterns),
            CHANNEL_KEYBOARD,
            "Esc로 상세→목록",
        )
        if _is_vote_list_visible(pid, title_patterns):
            return True

    board = open_talkboard_vote_tab(pid, room_name)
    log.entries.extend(board.get("steps") or [])
    ok = board.get("status") == "ok" and _is_vote_list_visible(pid, title_patterns)
    log.add(
        f"{prefix}_목록_재진입",
        ok,
        CHANNEL_LOGIC,
        "톡게시판·투표탭 재오픈" if ok else (board.get("error") or "목록 미표시"),
    )
    return ok


def close_vote_panel(pid: int) -> None:
    close_vote_detail_to_list(pid)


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
    """
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() != "win":
        return {"closed": False, "method": "skip"}

    import win32con
    import win32gui

    from kakaotalk_rpa.platform.win.talkboard import (
        _top_level_eva_hwnd,
        find_talkboard_panel,
    )

    resolved_chat = _session_chat_hwnd
    talkboard_closed = False
    chat_closed = False

    try:
        panel = find_talkboard_panel(pid, chat_hwnd=resolved_chat)
        if panel and hasattr(panel, "hwnd"):
            shell = _top_level_eva_hwnd(panel.hwnd)
            if shell and win32gui.IsWindow(shell):
                win32gui.PostMessage(shell, win32con.WM_CLOSE, 0, 0)
                time.sleep(0.3)
                talkboard_closed = True
    except Exception:
        pass

    try:
        if resolved_chat and win32gui.IsWindow(resolved_chat):
            win32gui.PostMessage(resolved_chat, win32con.WM_CLOSE, 0, 0)
            time.sleep(0.3)
            chat_closed = True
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
            from kakaotalk_rpa.platform.win.ocr import find_phrase_pos

            pos = find_phrase_pos(hwnd, PREV_COMMENT_LABEL)
            if pos:
                return None, pos
        except Exception:
            pass
    return None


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
    """순번 1이 '댓글 순번'으로 보이는지 — 주변에 2,3 등 연속 순번이 있을 때만."""
    nums = sorted(set(_comment_seq_numbers(pid)))
    if 1 not in nums:
        return False
    # 1만 단독으로 보이면(투표 항목 등) 오탐 — 2 또는 3도 같이 있을 때 인정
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
_DIGITS_RE = re.compile(r"\d+")


def _extract_trailing_post_id(words: List[str]) -> Optional[str]:
    """
    OCR 단어 목록에서 마지막 게시글 번호(순수 숫자, 정확히 12자리)를 추출한다.

    text를 통째로 이어붙인 뒤 정규식으로 숫자를 뽑으면, 중간의 "/"·"_" 같은
    구분자를 OCR이 놓쳤을 때 blogId 속 숫자(예: "sunny1982_"의 "1982")와 실제
    게시글 번호가 이어져 "1982223355323"(13자리, 완전히 다른 값)처럼 되어버리는
    사례를 실측으로 확인했다. 그래서 이어붙이지 않고 **개별 단어** 단위로 정확히
    12자리인 순수 숫자만 찾는다 — 맞는 게 없으면(OCR이 번호를 여러 조각으로
    쪼갰거나 붙여버린 경우) None을 반환해 호출부가 안전하게 클릭 확인으로
    넘어가게 한다(틀린 번호를 만드는 것보다 안전).
    """
    for raw in reversed(words):
        for m in _DIGITS_RE.findall(raw):
            if len(m) == _POST_ID_LEN:
                return m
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
    같은 작성자(카카오톡 닉네임)는 매번 같은 blogId로 글을 올린다는 점을
    이용한다:
      - 처음 보는 닉네임 → 링크를 클릭해 정확한 URL을 확인하고, (닉네임 →
        도메인+blogId)를 `blogger_cache.json`에 저장 (kakaotalk_rpa.blogger_cache).
      - 이미 아는 닉네임 → 클릭하지 않고, 그 줄에서 마지막 숫자열(postId, 숫자만
        이라 OCR이 꽤 정확함)만 읽어 캐시된 blogId와 조합해 URL을 재구성한다.
    캐시가 쌓일수록(반복 참여자가 많은 방일수록) 클릭 횟수가 줄어 갈수록
    빨라진다. 브라우저는 실제로 클릭이 필요할 때만 지연 실행으로 띄운다 —
    전부 캐시로 해결되면 브라우저를 아예 열지 않는다.

    카카오톡이 링크를 열 때 새 창이 아니라 "가장 최근에 사용된" 브라우저 창을
    재사용하므로(2026-07-06 실측), 클릭이 필요해지는 시점에 전용 브라우저 창을
    새로 띄워 그 창이 재사용 대상이 되게 하고 끝나면 닫는다 — 사용자의 기존
    브라우저 탭은 건드리지 않는다.

    「이전 댓글 보기」를 반복 클릭해 전체 댓글을 로드하면서, 매 배치마다 화면에
    보이는 링크 후보를 즉시 처리한다 — 카카오톡은 가상 스크롤이라 이전 배치가
    화면(따라서 OCR)에서 사라지므로 그때그때 처리해야 전체를 놓치지 않는다.
    """
    from kakaotalk_rpa.blogger_cache import BloggerCache
    from kakaotalk_rpa.platform.win.link_resolver import (
        close_window,
        click_link_and_resolve_url,
        open_dedicated_browser_window,
    )
    from kakaotalk_rpa.platform.win.ocr import (
        find_comment_seq_numbers,
        find_url_rows_with_nickname,
        invalidate,
    )

    cache = BloggerCache()
    activate_app(pid)
    ordered: List[str] = []
    seen: set[str] = set()
    clicks = 0
    min_seq: Optional[int] = None
    miss = 0
    cache_hits = 0
    clicked_new = 0
    browser_hwnd: Optional[int] = None
    all_seqs_seen: set[int] = set()

    panel = _talkboard_panel(pid)

    def ocr_seqs_in_view() -> List[int]:
        """현재 화면에 보이는 댓글 순번(OCR, 참고용) — 커버리지 확인에만 사용."""
        seqs: List[int] = []
        for root in _vote_harvest_roots(pid):
            hwnd = getattr(root, "hwnd", None)
            if not hwnd:
                continue
            seqs.extend(find_comment_seq_numbers(hwnd))
        return seqs

    def ensure_browser() -> Optional[int]:
        nonlocal browser_hwnd
        if browser_hwnd is None:
            browser_hwnd = open_dedicated_browser_window()
        return browser_hwnd

    def refocus_kakao() -> None:
        if _session_chat_hwnd:
            try:
                from kakaotalk_rpa.platform.win.chat_window import (
                    ensure_chat_window_focused,
                )

                ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
                return
            except Exception:
                pass
        activate_app(pid)

    def harvest_links_in_view() -> int:
        nonlocal cache_hits, clicked_new
        added = 0
        for root in _vote_harvest_roots(pid):
            hwnd = getattr(root, "hwnd", None)
            if not hwnd:
                continue
            invalidate(hwnd)
            for cand in find_url_rows_with_nickname(hwnd)[:max_links_per_view]:
                nickname = cand.get("nickname")
                text = cand.get("text") or ""
                words = cand.get("words") or []
                pos = cand.get("pos")
                url: Optional[str] = None
                force_click = _must_click_url_text(text)

                entry = None if force_click else (cache.get(nickname) if nickname else None)
                if entry:
                    post_id = _extract_trailing_post_id(words)
                    if post_id:
                        url = cache.build_url(entry, post_id)
                        cache_hits += 1

                if not url and pos:
                    bh = ensure_browser()
                    if bh:
                        resolved = click_link_and_resolve_url(
                            pos, bh, click_fn=click_at, timeout=link_click_timeout
                        )
                        refocus_kakao()
                        if resolved:
                            if not resolved.startswith("http"):
                                resolved = "https://" + resolved.lstrip("/")
                            url = resolved
                            clicked_new += 1
                            if nickname:
                                cache.remember(nickname, url=resolved)

                if not url:
                    continue
                key = url.lower()
                if key in seen:
                    continue
                seen.add(key)
                ordered.append(url)
                added += 1

        all_seqs_seen.update(ocr_seqs_in_view())
        return added

    def harvest_batch_with_scroll() -> None:
        """
        「이전 댓글 보기」로 새로 불러온 배치(~20개, 화면엔 5~6개만 보임)를
        끝까지 스크롤하며 훑는다 — 한 화면만 보면 대부분 놓친다(사용자 지적).
        """
        harvest_links_in_view()
        center = _vote_comment_scroll_center(pid)
        if not center:
            return
        no_new_seq_rounds = 0
        prev_seq_count = len(all_seqs_seen)
        for _ in range(scroll_steps_per_batch):
            mouse_scroll_at(center[0], center[1], lines=-3, times=2)
            time.sleep(scroll_pause_sec)
            harvest_links_in_view()
            # 새 순번이 하나도 안 늘면(=더 내려도 새 내용이 없으면) 일찍 멈춘다.
            if len(all_seqs_seen) == prev_seq_count:
                no_new_seq_rounds += 1
                if no_new_seq_rounds >= 3:
                    break
            else:
                no_new_seq_rounds = 0
                prev_seq_count = len(all_seqs_seen)

    try:
        harvest_batch_with_scroll()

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
            time.sleep(pause_sec)

            # 클릭 직후 화면 맨 위(새로 로드된 배치의 시작)부터 끝까지 스크롤하며 수집
            harvest_batch_with_scroll()

            if all_seqs_seen:
                min_seq = min(all_seqs_seen)

            if 1 in all_seqs_seen and not _find_prev_comment_button(root):
                break

        harvest_batch_with_scroll()

        if all_seqs_seen:
            min_seq = min(all_seqs_seen)
    finally:
        close_window(browser_hwnd)
        refocus_kakao()

    seq_gaps: List[List[int]] = []
    if all_seqs_seen:
        lo, hi = min(all_seqs_seen), max(all_seqs_seen)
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
        "seq_range": [min(all_seqs_seen), max(all_seqs_seen)] if all_seqs_seen else None,
        "seq_gaps": seq_gaps,
    }


def _read_link_url(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXURL")) or _ax_str(_ax_get(element, "AXValue")) or ""


URL_DOMAIN_PAT = re.compile(
    r"(?:https?://|www\.)[^\s<>\"')\]]+"
    r"|(?:https?://)?(?:[\w.-]+\.)?(?:naver\.com|naver\.me|tistory\.com|blog\.me|"
    r"clip\.naver\.com|blog\.naver\.com)[^\s\])<>\"']*",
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


def _vote_comment_scroll_center(pid: int) -> Optional[tuple[float, float]]:
    """톡게시판 패널 댓글 영역 중심 (휠 스크롤용)."""
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    panel = _talkboard_panel(pid)
    if panel:
        pos = _parse_ax_point(_ax_get(panel, "AXPosition"))
        size = _parse_ax_size(_ax_get(panel, "AXSize"))
        if pos and size:
            return pos[0] + size[0] * 0.5, pos[1] + size[1] * 0.62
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
            return []

        cards = list_talkboard_vote_cards_win(panel.hwnd, title_patterns)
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
        # 날짜 포함 투표 제목만 (목록 UI 문구 제외)
        if not re.search(r"\d{1,2}/\d{1,2}", text):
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


def extract_vote_urls_for_room(
    pid: int,
    room_name: str,
    *,
    vote_settings: Optional[VoteSettings] = None,
    chat_scroll_rounds: int = 18,
    vote_scroll_rounds: int = 20,
) -> dict:
    """
    방 열기 → 메뉴 → 톡게시판 → 투표 탭 → 투표 N개
    → 이전 댓글 전체 로드 → URL.
    """
    del chat_scroll_rounds
    settings = vote_settings or VoteSettings()
    log = StepLog()
    votes_out: List[dict] = []

    patterns = settings.title_patterns
    if patterns:
        log.add(
            "투표_설정",
            True,
            CHANNEL_LOGIC,
            f"count={settings.effective_count()}, patterns={list(patterns)}",
        )
    else:
        log.add(
            "투표_설정",
            True,
            CHANNEL_LOGIC,
            "title_patterns 미지정 → 최근 1개",
        )

    board = open_talkboard_vote_tab(pid, room_name)
    # open_talkboard 가 이미 [단계] 출력함 — 항목만 병합
    log.entries.extend(board.get("steps") or [])
    if board.get("status") != "ok":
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
        log.add(
            "투표_상세_단축",
            True,
            CHANNEL_LOGIC,
            f"지정 투표 상세 이미 열림 → 목록·클릭 생략 title={vote_title!r}",
        )
        load_info = load_comments_and_harvest_urls_via_click(pid)
        urls = list(load_info.get("urls") or [])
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
                "url_count": len(urls),
                "urls": urls,
                "prev_comment_clicks": load_info["prev_comment_clicks"],
                "min_seq_seen": load_info["min_seq_seen"],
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
            "steps": log.entries,
            "error": None if urls else "URL 없음",
            "vote_detail_ready": True,
        }

    cards = list_talkboard_votes(pid, title_patterns=patterns)
    all_titles = [t for _e, t, _y in cards]
    selected = select_vote_cards(cards, settings)
    selected_titles = [t for _e, t in selected]
    log.add(
        "투표_후보_선정",
        bool(selected),
        CHANNEL_AX,
        f"목록(최신순) {all_titles[:8]} → 선택 {selected_titles}",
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

        if not _ensure_on_vote_list(pid, room_name, patterns, log, prefix):
            log.add(
                f"{prefix}_제목_클릭",
                False,
                CHANNEL_LOGIC,
                "투표 목록 화면 복귀 실패",
            )
            continue

        cards_now = list_talkboard_votes(pid, title_patterns=patterns)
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
        )
        log.add(
            f"{prefix}_제목_클릭",
            click_info["ok"],
            click_info["channel"],
            f"{vote_title[:50]!r} | {click_info.get('detail') or click_info.get('method')}",
        )
        if not click_info["ok"]:
            continue

        load_info = load_comments_and_harvest_urls_via_click(pid)
        urls = list(load_info.get("urls") or [])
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
            f"{len(urls)}개 (링크 클릭 확인 + 캐시 하이브리드)",
        )
        votes_out.append(
            {
                "vote_title": vote_title,
                "url_count": len(urls),
                "urls": urls,
                "prev_comment_clicks": load_info["prev_comment_clicks"],
                "min_seq_seen": load_info["min_seq_seen"],
            }
        )

        close_vote_panel(pid)
        log.add(
            f"{prefix}_상세_닫기",
            True,
            CHANNEL_KEYBOARD,
            "Esc",
        )
        time.sleep(WAIT_AFTER_ESC)

    total = sum(v["url_count"] for v in votes_out)
    ok = bool(votes_out) and total > 0
    log.add(
        "방_추출_완료",
        ok,
        CHANNEL_LOGIC,
        f"투표 {len(votes_out)}개, URL {total}개",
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
        "steps": log.entries,
        "error": None if ok else "URL 없음",
    }
