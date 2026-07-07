"""채팅방 찾기 — 채팅 목록 직접 읽기 우선, 목록에 없을 때만 검색."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, List, Optional
import re

# 목록 매칭 최소 점수 (이보다 낮으면 '없음'으로 보고 검색 폴백)
# 방 열기는 이름 정확 일치(100)만 허용 — 부분 일치로 엉뚱한 방 클릭 방지
MIN_MATCH_SCORE = 100

from kakaotalk_rpa.ax import (
    AccessibilityError,
    _ax_get,
    activate_app,
    app_root,
    click_at,
    element_center,
    fill_kakaotalk_search,
    find_clickable_ancestor,
    iter_static_text_values,
    mouse_scroll_at,
    move_mouse,
    press_shortcut,
    read_node,
)
from kakaotalk_rpa.platform.keys import KEY_HOME
from kakaotalk_rpa.search import (
    OpenRoomResult,
    _collect_matches,
    _ensure_chat_tab,
    _input_query_for_search,
    _load_ui,
    _match_score,
    find_chat_window_title,
)

CHATLIST_TIMEOUT_SEC = 10.0  # 목록 스크롤·맨 위 이동 포함
SEARCH_TIMEOUT_SEC = 5.0     # 목록에 없을 때만 검색
STRATEGY_TIMEOUT_SEC = CHATLIST_TIMEOUT_SEC  # 하위 호환

CLICK_WAIT_SEC = 0.3

# 채팅 목록이 중간쯤에 있을 때: 위로 올리며 탐색 → 맨 위 고정
CHATLIST_SCROLL_UP_BATCHES = 6
CHATLIST_SCROLL_TO_TOP_ROUNDS = 14

METHOD_CHATLIST = "chatlist"        # 기본: 채팅 탭 목록 AX 읽기 (검색창 미사용)
METHOD_UI_SEARCH = "ui_search"      # 폴백: Cmd+F 검색 (목록에 없을 때만)
METHOD_OPEN_WINDOW = "open_window"  # 보조: 이미 열린 채팅 창 제목 확인


@dataclass
class StrategyResult:
    method: str
    method_label: str
    matched_label: str
    element: Any
    elapsed_sec: float


def _main_window(root: Any) -> Any:
    node = read_node(root)
    if node.role == "AXWindow" and (node.title or "") in ("카카오톡", "KakaoTalk"):
        return root
    windows = []
    for ch in (_ax_get(root, "AXChildren") or []):
        node = read_node(ch)
        if node.role != "AXWindow":
            continue
        windows.append((node.title or "", ch))
    for title, ch in windows:
        if title == "카카오톡":
            return ch
    for title, ch in windows:
        if title:  # named chat windows are not main
            continue
        return ch
    if windows:
        return windows[0][1]
    raise AccessibilityError("카카오톡 메인 창을 찾지 못했습니다.")


_TIME_LABEL = re.compile(r"^(오전|오후|\d{1,2}월\s*\d{1,2}일)")


def _is_room_title(label: str) -> bool:
    t = label.strip()
    if len(t) < 4 or t in ("결과 없음", "채팅", "친구", "설정"):
        return False
    if t.isdigit() or t.startswith("@"):
        return False
    if _TIME_LABEL.match(t):
        return False
    return True


def _chatlist_center(main: Any) -> Optional[tuple[float, float]]:
    """메인 창 왼쪽 채팅 목록 영역 중심 (방 행 클릭 없이 휠만 쓰기 위함)."""
    from kakaotalk_rpa.ax import _parse_ax_point, _parse_ax_size

    pos = _parse_ax_point(_ax_get(main, "AXPosition"))
    size = _parse_ax_size(_ax_get(main, "AXSize"))
    if pos and size and size[0] > 80 and size[1] > 80:
        # 목록 폭은 보통 260~360px — 왼쪽 중간
        x = pos[0] + min(150.0, size[0] * 0.2)
        y = pos[1] + size[1] * 0.42
        return x, y
    return element_center(main)


def _scroll_chatlist_up(main: Any, *, rounds: int = 4, lines: int = 6) -> None:
    """채팅 목록을 위로 스크롤 (최근 방·상단 목록이 보이도록)."""
    center = _chatlist_center(main)
    if not center:
        return
    # 클릭하지 않음 — 방 오픈 방지. 커서만 목록 위에 두고 휠.
    mouse_scroll_at(center[0], center[1], lines=lines, times=rounds)
    time.sleep(0.1)


def _scroll_chatlist_down(main: Any, *, rounds: int = 2, lines: int = 5) -> None:
    center = _chatlist_center(main)
    if not center:
        return
    mouse_scroll_at(center[0], center[1], lines=-abs(lines), times=rounds)
    time.sleep(0.1)


def _scroll_chatlist_to_top(main: Any) -> None:
    """목록 맨 위로 — Home 키 시도 후 휠로 충분히 올림."""
    center = _chatlist_center(main)
    if center:
        move_mouse(center[0], center[1])
        time.sleep(0.04)
        try:
            press_shortcut(KEY_HOME)
            time.sleep(0.12)
        except Exception:
            pass
    _scroll_chatlist_up(main, rounds=CHATLIST_SCROLL_TO_TOP_ROUNDS, lines=10)
    time.sleep(0.12)


def _find_room_element_in_view(
    main: Any, query_exact: str, *, deadline: float
) -> Optional[tuple[Any, str]]:
    """현재 보이는 목록에서 방 이름 정확 일치 요소."""
    for element, label in iter_static_text_values(main, max_depth=9):
        if time.time() > deadline:
            break
        if label.strip() != query_exact:
            continue
        return element, label
    return None


def _search_chatlist_with_scroll(
    pid: int, query_exact: str, *, deadline: float
) -> Optional[tuple[Any, str]]:
    """
    채팅 목록에서 방 탐색.
    1) 현재 화면 2) 위로 스크롤하며 탐색 3) 맨 위 고정 후 재탐색
    4) 맨 위에서 약간 아래로 (상단 근처 방)
    """
    activate_app(pid)
    root = app_root(pid)
    _ensure_chat_tab(root)
    main = _main_window(root)

    hit = _find_room_element_in_view(main, query_exact, deadline=deadline)
    if hit:
        return hit

    # 중간쯤 보고 있을 때 — 위로 올리며 탐색
    for _ in range(CHATLIST_SCROLL_UP_BATCHES):
        if time.time() > deadline:
            break
        _scroll_chatlist_up(main, rounds=3, lines=6)
        main = _main_window(app_root(pid))
        hit = _find_room_element_in_view(main, query_exact, deadline=deadline)
        if hit:
            return hit

    # 맨 위로 올린 뒤 한 번 더
    if time.time() <= deadline:
        _scroll_chatlist_to_top(main)
        main = _main_window(app_root(pid))
        hit = _find_room_element_in_view(main, query_exact, deadline=deadline)
        if hit:
            return hit

    # 맨 위 근처를 아래로 조금 훑음 (헤더에 가려진 경우 대비)
    for _ in range(4):
        if time.time() > deadline:
            break
        _scroll_chatlist_down(main, rounds=2, lines=4)
        main = _main_window(app_root(pid))
        hit = _find_room_element_in_view(main, query_exact, deadline=deadline)
        if hit:
            return hit

    return None


def list_visible_rooms(pid: int, *, timeout: float = CHATLIST_TIMEOUT_SEC) -> List[str]:
    """채팅 탭에 현재 보이는 방 이름 목록 (검색 없음)."""
    activate_app(pid)
    root = app_root(pid)
    _ensure_chat_tab(root)
    main = _main_window(root)

    deadline = time.time() + timeout
    seen: set[str] = set()
    rooms: List[str] = []
    for _element, label in iter_static_text_values(main, max_depth=9):
        if time.time() > deadline:
            break
        if not _is_room_title(label) or label in seen:
            continue
        seen.add(label)
        rooms.append(label)
    return rooms


def _find_in_chatlist(pid: int, query: str, deadline: float) -> Optional[StrategyResult]:
    """
    채팅 목록에서 방 이름 직접 탐색 (검색창 사용 안 함).
    안 보이면 위로 스크롤·맨 위 이동 후 재탐색.
    정확 일치 발견 즉시 반환 (호출측에서 바로 클릭해야 함 — 목록 위치가 수시로 변함).
    """
    t0 = time.perf_counter()
    query_exact = query.strip()
    hit = _search_chatlist_with_scroll(pid, query_exact, deadline=deadline)
    if not hit:
        return None
    element, label = hit
    return StrategyResult(
        method=METHOD_CHATLIST,
        method_label="채팅 목록 직접 읽기 (스크롤·맨 위 포함)",
        matched_label=label,
        element=element,
        elapsed_sec=time.perf_counter() - t0,
    )


def click_room_in_chatlist_now(pid: int, room_name: str, *, timeout: float = CHATLIST_TIMEOUT_SEC) -> str:
    """
    채팅 목록에서 방 이름 정확 일치 발견 → 방 이름 텍스트 중심을 즉시 더블클릭.
    현재 화면에 없으면 목록을 위로 올리거나 맨 위로 이동한 뒤 다시 찾음.
    행(AXRow) 중앙은 프로필 아이콘이므로 StaticText 좌표만 사용. 임의 오프셋 없음.
    """
    query_exact = room_name.strip()
    deadline = time.time() + timeout
    hit = _search_chatlist_with_scroll(pid, query_exact, deadline=deadline)
    if not hit:
        raise AccessibilityError(f"채팅 목록에서 방을 찾지 못함: {room_name!r}")

    element, label = hit
    center = element_center(element)
    if not center:
        raise AccessibilityError(f"방 이름 텍스트 좌표 없음: {room_name!r}")
    click_at(center[0], center[1], clicks=2)
    return label


def _find_via_ui_search(pid: int, query: str, deadline: float) -> Optional[StrategyResult]:
    """목록에 없을 때만: 채팅 필터 검색."""
    from kakaotalk_rpa.platform.loader import current_platform

    t0 = time.perf_counter()
    activate_app(pid)
    input_q = _input_query_for_search(query)
    fill_kakaotalk_search(input_q, pid=pid)

    query_exact = query.strip()

    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import find_best_room_hwnd
        from kakaotalk_rpa.platform.win.ax import HwndElement

        match = find_best_room_hwnd(pid, query_exact) or find_best_room_hwnd(pid, input_q)
        if match:
            hwnd, label = match
            el = HwndElement(
                hwnd=hwnd,
                _label=label,
                _role="AXStaticText",
                _value=label,
            )
            return StrategyResult(
                method=METHOD_UI_SEARCH,
                method_label="채팅방 필터 Ctrl+F (Win32)",
                matched_label=label,
                element=el,
                elapsed_sec=time.perf_counter() - t0,
            )
        # 필터 후 목록에 1개만 남은 경우 — 필터 아래 첫 행
        from kakaotalk_rpa.platform.win.win32_ui import find_chat_filter_edit

        field = find_chat_filter_edit(pid)
        el = HwndElement(
            hwnd=field.hwnd,
            _label=query_exact,
            _role="AXTextField",
            _value=input_q,
        )
        return StrategyResult(
            method=METHOD_UI_SEARCH,
            method_label="채팅방 필터 검색 (목록 첫 행)",
            matched_label=query_exact,
            element=el,
            elapsed_sec=time.perf_counter() - t0,
        )

    while time.time() < deadline:
        ui = _load_ui(pid, refresh=True)
        matches = _collect_matches(pid, query, ui)
        for m in matches:
            if m.label.strip() == query_exact:
                return StrategyResult(
                    method=METHOD_UI_SEARCH,
                    method_label="상단 검색창 Cmd+F (화면에서 입력)",
                    matched_label=m.label,
                    element=m.element,
                    elapsed_sec=time.perf_counter() - t0,
                )
        time.sleep(0.1)

    return None


def click_room_via_search_now(pid: int, room_name: str, *, timeout: float = SEARCH_TIMEOUT_SEC) -> str:
    """검색(채팅 필터) 결과에서 정확 일치 방 더블클릭."""
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import open_room_via_chat_filter
        from kakaotalk_rpa.search import find_chat_window_title

        activate_app(pid)
        open_room_via_chat_filter(pid, room_name)
        if find_chat_window_title(pid, room_name):
            return room_name.strip()
        raise AccessibilityError(f"검색 후 채팅창이 열리지 않음: {room_name!r}")

    from kakaotalk_rpa.ax import click_at, element_center

    activate_app(pid)
    input_q = _input_query_for_search(room_name)
    fill_kakaotalk_search(input_q, pid=pid)
    query_exact = room_name.strip()
    deadline = time.time() + timeout

    while time.time() < deadline:
        ui = _load_ui(pid, refresh=True)
        matches = _collect_matches(pid, room_name, ui)
        for m in matches:
            if m.label.strip() != query_exact:
                continue
            # 라벨 텍스트 중심 (임의 오프셋 없음 — 어긋난 클릭 방지)
            center = element_center(m.element)
            if not center:
                continue
            click_at(center[0], center[1], clicks=2)
            return m.label
        time.sleep(0.08)

    raise AccessibilityError(f"검색 결과에서 방을 찾지 못함: {room_name!r}")


def _find_open_window(pid: int, query: str, deadline: float) -> Optional[StrategyResult]:
    """전략 3: 이미 열린 채팅 창 — title 정확 일치만."""
    del deadline
    t0 = time.perf_counter()
    query_exact = query.strip()
    from kakaotalk_rpa.search import list_chat_windows

    for title in list_chat_windows(pid):
        if title.strip() == query_exact:
            return StrategyResult(
                method=METHOD_OPEN_WINDOW,
                method_label="이미 열린 채팅 창 (백그라운드 확인)",
                matched_label=title,
                element=None,
                elapsed_sec=time.perf_counter() - t0,
            )
    return None


def find_room(
    pid: int,
    query: str,
    *,
    chatlist_timeout: float = CHATLIST_TIMEOUT_SEC,
    search_timeout: float = SEARCH_TIMEOUT_SEC,
    timeout_per_strategy: Optional[float] = None,
) -> StrategyResult:
    """
    방 찾기.
    1) 채팅 목록 직접 읽기 (기본, 검색 안 함)
    2) 목록에 없으면 → Cmd+F 검색
    3) 그래도 없으면 → 열린 창 확인
    """
    if timeout_per_strategy is not None:
        chatlist_timeout = timeout_per_strategy
        search_timeout = timeout_per_strategy

    errors: List[str] = []

    # 1) 채팅 목록 (검색 없음)
    try:
        result = _find_in_chatlist(pid, query, time.time() + chatlist_timeout)
        if result:
            return result
        visible = list_visible_rooms(pid, timeout=1.0)
        errors.append(
            f"{METHOD_CHATLIST}: 목록에 없음 "
            f"(보이는 방 {len(visible)}개, {chatlist_timeout:.0f}s 이내)"
        )
    except Exception as exc:
        errors.append(f"{METHOD_CHATLIST}: {exc}")

    # 2) 목록에 없을 때만 검색
    try:
        result = _find_via_ui_search(pid, query, time.time() + search_timeout)
        if result:
            return result
        errors.append(f"{METHOD_UI_SEARCH}: 검색 결과 없음 ({search_timeout:.0f}s 이내)")
    except Exception as exc:
        errors.append(f"{METHOD_UI_SEARCH}: {exc}")

    # 3) 이미 열린 창
    try:
        result = _find_open_window(pid, query, time.time())
        if result:
            return result
        errors.append(f"{METHOD_OPEN_WINDOW}: 열린 창 없음")
    except Exception as exc:
        errors.append(f"{METHOD_OPEN_WINDOW}: {exc}")

    raise AccessibilityError(
        f"방을 찾지 못했습니다 ({query!r}):\n" + "\n".join(f"  - {e}" for e in errors)
    )


def open_room(
    pid: int,
    query: str,
    *,
    expected_name: Optional[str] = None,
    chatlist_timeout: float = CHATLIST_TIMEOUT_SEC,
    search_timeout: float = SEARCH_TIMEOUT_SEC,
    timeout_per_strategy: Optional[float] = None,
    click: bool = True,
) -> OpenRoomResult:
    """방 찾기(목록 우선) + 선택적 클릭."""
    match_q = expected_name or query
    kw: dict = {}
    if timeout_per_strategy is not None:
        kw["timeout_per_strategy"] = timeout_per_strategy
    else:
        kw["chatlist_timeout"] = chatlist_timeout
        kw["search_timeout"] = search_timeout
    found = find_room(pid, match_q, **kw)

    opened = found.method == METHOD_OPEN_WINDOW
    if click and found.element and not opened:
        from kakaotalk_rpa.platform.loader import current_platform

        activate_app(pid)
        if current_platform() == "win" and found.method == METHOD_UI_SEARCH:
            from kakaotalk_rpa.platform.win.win32_ui import open_room_via_chat_filter

            open_room_via_chat_filter(pid, match_q)
        else:
            center = element_center(found.element)
            if not center:
                raise AccessibilityError("클릭 좌표를 계산하지 못했습니다.")
            click_at(center[0], center[1])
        time.sleep(CLICK_WAIT_SEC)
        title = find_chat_window_title(pid, match_q)
        opened = bool(title)

    return OpenRoomResult(
        search_query=query,
        matched_label=found.matched_label,
        window_title=found.matched_label if not opened else (find_chat_window_title(pid, match_q) or found.matched_label),
        opened=opened,
        search_matched=True,
        chat_id=None,
        link_id=None,
        method=found.method,
        method_label=found.method_label,
        elapsed_sec=found.elapsed_sec,
    )
