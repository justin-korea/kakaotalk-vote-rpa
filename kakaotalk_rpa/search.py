"""상단 검색으로 채팅방 찾기·열기."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any, List, Optional

from kakaotalk_rpa.ax import (
    AccessibilityError,
    SearchUIElements,
    _ax_get,
    _read_identifier,
    _read_role,
    _read_value,
    activate_app,
    app_root,
    click,
    click_at,
    element_center,
    fill_kakaotalk_search,
    find_clickable_ancestor,
    find_element,
    get_value,
    iter_subtree,
    locate_search_ui,
    move_mouse,
    press_shortcut,
    read_node,
)

# 전체 플로우 목표: ~10초
RESULT_WAIT_SEC = 3.0
RESULT_POLL_SEC = 0.2
AFTER_CLICK_SEC = 0.3

_AUTOMATION_HINT = (
    "시스템 설정 → 개인정보 보호 및 보안 → 자동화 → "
    "터미널(또는 Cursor) → KakaoTalk 허용"
)

_ui_cache: dict[int, SearchUIElements] = {}


@dataclass
class SearchMatch:
    label: str
    element: Any
    chat_id: Optional[str] = None
    link_id: Optional[str] = None
    ax_identifier: Optional[str] = None


@dataclass
class SearchOutcome:
    typed: str
    matches: List[SearchMatch]
    ui: SearchUIElements


@dataclass
class OpenRoomResult:
    search_query: str
    matched_label: str
    window_title: Optional[str]
    opened: bool
    search_matched: bool = False
    chat_id: Optional[str] = None
    link_id: Optional[str] = None
    method: Optional[str] = None
    method_label: Optional[str] = None
    elapsed_sec: Optional[float] = None


def _load_ui(pid: int, *, refresh: bool = False) -> SearchUIElements:
    if not refresh and pid in _ui_cache:
        cached = _ui_cache[pid]
        if cached.search_field and cached.results_table:
            return cached
    ui = locate_search_ui(app_root(pid), max_depth=8)
    if ui.search_field:
        _ui_cache[pid] = ui
    return ui


def _ensure_chat_tab(root: Any) -> None:
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import ensure_chat_tab
        from kakaotalk_rpa.ax import find_kakaotalk_pid

        ensure_chat_tab(find_kakaotalk_pid())
        return

    btn = find_element(root, role="AXButton", identifier="chatrooms", max_depth=6)
    if not btn:
        return
    if _ax_get(btn, "AXSelected"):
        return
    center = element_center(btn)
    if center:
        click_at(center[0], center[1])
        time.sleep(0.1)


def _fresh_results_table(pid: int) -> Any:
    """검색 후 테이블이 교체되므로 캐시 없이 매번 새로 찾는다."""
    root = app_root(pid)
    table = find_element(root, role="AXTable", identifier="_SC_RESULTS_TABLE", max_depth=10)
    if table:
        return table
    return find_element(root, role="AXTable", description="검색 결과", max_depth=10)


def _is_no_result_label(label: str) -> bool:
    return label.strip().lower() in ("결과 없음", "no results", "")


def _label_from_element(element: Any) -> str:
    node = read_node(element)
    return (node.value or node.title or node.description or "").strip()


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _query_match(label: str, query: str) -> bool:
    if _is_no_result_label(label):
        return False
    needle = _normalize_text(query)
    blob = _normalize_text(label)
    if not blob:
        return False
    if blob == needle or needle in blob or blob in needle:
        return True
    primary = needle.split(",")[0].strip()
    if len(primary) >= 2 and primary in blob:
        return True
    # 이모지·기호 제거 후 부분 일치
    loose_q = re.sub(r"[^\w\s가-힣]", "", needle)
    loose_l = re.sub(r"[^\w\s가-힣]", "", blob)
    if len(loose_q) >= 3 and loose_q in loose_l:
        return True
    return False


def _match_score(label: str, query: str) -> int:
    if not _query_match(label, query):
        return 0
    needle = _normalize_text(query)
    blob = _normalize_text(label)
    q_raw = query.strip()
    l_raw = label.strip()
    if blob == needle or l_raw == q_raw:
        return 100
    if l_raw.startswith(q_raw) or q_raw in l_raw:
        return 85
    if needle in blob:
        return 75
    return 40


def _collect_all_result_labels(table: Any) -> List[tuple[Any, str]]:
    """테이블에서 '결과 없음'이 아닌 모든 라벨 수집."""
    found: List[tuple[Any, str]] = []
    seen: set[str] = set()
    stack: List[tuple[Any, int]] = [(table, 0)]
    while stack:
        element, depth = stack.pop()
        role = _read_role(element)
        if role in ("AXStaticText", "AXCell", "AXRow", "AXGroup"):
            label = _label_from_element(element)
            if label and not _is_no_result_label(label) and label not in seen:
                seen.add(label)
                row_el = element
                if role == "AXStaticText":
                    row_el = find_clickable_ancestor(element, prefer_roles=("AXRow", "AXCell"))
                found.append((row_el, label))
        if depth >= 8:
            continue
        for child in reversed(list(_ax_get(element, "AXChildren") or [])):
            stack.append((child, depth + 1))
    return found


def _input_query_for_search(query: str) -> str:
    """
    검색창 입력 — 방 이름 전체를 그대로 검색어로 쓴다.

    예전엔 쉼표 앞 짧은 접두어만 잘라 썼는데("🔥블로그, 클립, 티스토리🔥 ..."
    → "🔥블로그"), 이런 짧은 접두어는 이름이 비슷한 다른 방과 겹쳐 검색
    결과가 모호해지고 채팅창이 안 열리는 사례가 실측 확인됐다(2026-07-06
    사용자 지적). 방 이름 전체를 넣으면 그 방만 정확히 걸러진다.
    """
    return query.strip()


def _is_likely_room_title(label: str) -> bool:
    t = label.strip()
    if len(t) < 4:
        return False
    if t.isdigit() or re.fullmatch(r"[\d,]+", t):
        return False
    if t.startswith("@"):
        return False
    if re.match(r"^(오전|오후)\s*\d", t):
        return False
    return True


def _search_min_y(search_field: Optional[Any]) -> float:
    """검색창 아래 영역만 보려면 이 y보다 큰 요소만 사용 (화면 좌표)."""
    if not search_field:
        return 0.0
    center = element_center(search_field)
    return (center[1] + 15.0) if center else 0.0


def _collect_matches_from_chat_list(
    pid: int,
    query: str,
    search_field: Optional[Any],
    *,
    with_ids: bool = False,
) -> List[SearchMatch]:
    """
    Mac 카카오톡은 검색 결과가 _SC_RESULTS_TABLE이 아니라
    채팅 목록(필터된 AXStaticText)에 표시되는 경우가 많음.
    """
    min_y = _search_min_y(search_field)
    root = app_root(pid)

    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        from kakaotalk_rpa.platform.win.win32_ui import find_rooms_matching
        from kakaotalk_rpa.platform.win.ax import HwndElement

        scored: List[tuple[int, SearchMatch]] = []
        for hwnd, label in find_rooms_matching(pid, query):
            row_el = HwndElement(
                hwnd=hwnd, _label=label, _role="AXStaticText", _value=label
            )
            score = _match_score(label, query)
            if score > 0:
                m = SearchMatch(label=label, element=row_el)
                if with_ids:
                    m = _enrich_match_ids(m, row_el)
                scored.append((score, m))
        if scored:
            scored.sort(key=lambda item: (-item[0], abs(len(item[1].label) - len(query))))
            return [m for _, m in scored]

    seen: set[str] = set()
    scored: List[tuple[int, SearchMatch]] = []
    stack: List[tuple[Any, int]] = [(root, 0)]

    while stack:
        element, depth = stack.pop()
        if depth > 11:
            continue
        if _read_role(element) == "AXStaticText":
            label = _label_from_element(element)
            if (
                label
                and label not in seen
                and _is_likely_room_title(label)
                and _query_match(label, query)
            ):
                pos = element_center(element)
                if min_y and pos and pos[1] < min_y:
                    continue
                seen.add(label)
                row_el = find_clickable_ancestor(
                    element, prefer_roles=("AXRow", "AXCell")
                )
                score = _match_score(label, query)
                m = SearchMatch(label=label, element=row_el)
                if with_ids:
                    m = _enrich_match_ids(m, row_el)
                scored.append((score, m))
        for child in reversed(list(_ax_get(element, "AXChildren") or [])):
            stack.append((child, depth + 1))

    if not scored:
        return []

    scored.sort(key=lambda item: (-item[0], abs(len(item[1].label) - len(query))))
    return [m for _, m in scored]


def _collect_matches(
    pid: int,
    query: str,
    ui: SearchUIElements,
    *,
    with_ids: bool = False,
) -> List[SearchMatch]:
    """검색 결과 테이블 → 채팅 목록 순으로 탐색."""
    table = _fresh_results_table(pid)
    if table:
        matches = _collect_matches_from_table(table, query, with_ids=with_ids)
        if matches:
            return matches

    field = ui.search_field or find_element(
        app_root(pid), role="AXTextField", identifier="_SC_SEARCH_FIELD", max_depth=10
    )
    return _collect_matches_from_chat_list(pid, query, field, with_ids=with_ids)


def _collect_matches_from_table(table: Any, query: str, *, with_ids: bool = False) -> List[SearchMatch]:
    """결과 테이블 하위만 탐색."""
    entries = _collect_all_result_labels(table)
    if not entries:
        return []

    scored: List[tuple[int, SearchMatch]] = []
    for row_el, label in entries:
        score = _match_score(label, query)
        if score > 0:
            m = SearchMatch(label=label, element=row_el)
            if with_ids:
                m = _enrich_match_ids(m, row_el)
            scored.append((score, m))

    if scored:
        scored.sort(key=lambda item: (-item[0], abs(len(item[1].label) - len(query))))
        return [m for _, m in scored]

    # 화면에 결과 1개만 보일 때 — 검색어와 무관하게 AX 매칭 실패하는 경우 폴백
    if len(entries) == 1:
        row_el, label = entries[0]
        m = SearchMatch(label=label, element=row_el)
        if with_ids:
            m = _enrich_match_ids(m, row_el)
        return [m]

    return []


def _enrich_match_ids(match: SearchMatch, element: Any) -> SearchMatch:
    from kakaotalk_rpa.ax import list_attribute_names

    chat_id = match.chat_id
    link_id = match.link_id
    ax_id = match.ax_identifier
    for node in iter_subtree(element, max_depth=3):
        if node.identifier:
            ax_id = ax_id or node.identifier
            for token in node.identifier.replace(":", "_").split("_"):
                if token.isdigit() and len(token) >= 5:
                    chat_id = chat_id or token
        if chat_id and link_id:
            break
    if not chat_id:
        for attr in list_attribute_names(element):
            val = _ax_get(element, attr)
            if val and "chat" in attr.lower() and str(val).isdigit():
                chat_id = str(val)
                break
    return SearchMatch(
        label=match.label,
        element=match.element,
        chat_id=chat_id,
        link_id=link_id,
        ax_identifier=ax_id,
    )


def execute_search(
    pid: int,
    query: str,
    *,
    match_query: Optional[str] = None,
) -> SearchOutcome:
    """검색 1회 실행. 입력은 짧은 접두어, 매칭은 전체 방 이름 기준."""
    match_q = match_query or query
    input_q = _input_query_for_search(query)

    activate_app(pid)
    root = app_root(pid)
    _ensure_chat_tab(root)

    _ui_cache.pop(pid, None)
    fill_kakaotalk_search(input_q, pid=pid)

    ui = _load_ui(pid, refresh=True)
    field = ui.search_field
    typed = get_value(field) if field else ""

    matches: List[SearchMatch] = []
    deadline = time.time() + RESULT_WAIT_SEC
    while time.time() < deadline:
        matches = _collect_matches(pid, match_q, ui)
        if matches:
            break
        time.sleep(RESULT_POLL_SEC)

    if not matches:
        matches = _collect_matches(pid, match_q, ui)

    return SearchOutcome(typed=typed, matches=matches, ui=ui)


def search_room(
    pid: int,
    query: str,
    *,
    result_wait_sec: float = RESULT_WAIT_SEC,
) -> OpenRoomResult:
    del result_wait_sec
    outcome = execute_search(pid, query, match_query=query)

    if not outcome.matches:
        table = _fresh_results_table(pid)
        table_labels = (
            [label for _, label in _collect_all_result_labels(table)] if table else []
        )
        ui = outcome.ui
        list_labels = [
            m.label
            for m in _collect_matches_from_chat_list(
                pid, query, ui.search_field, with_ids=False
            )
        ]
        hint_parts = []
        if table_labels:
            hint_parts.append(f"AX테이블={table_labels!r}")
        if list_labels:
            hint_parts.append(f"채팅목록={list_labels!r}")
        hint = " ".join(hint_parts) if hint_parts else "AX에서 결과 텍스트를 찾지 못함"
        raise AccessibilityError(
            f"검색 결과 없음: {query!r}.{hint}\n"
            f"카카오톡 검색창에 글자가 보이는지 확인하세요. "
            f"키 입력이 안 되면: {_AUTOMATION_HINT}"
        )

    best = _enrich_match_ids(outcome.matches[0], outcome.matches[0].element)
    return OpenRoomResult(
        search_query=query,
        matched_label=best.label,
        window_title=best.label,
        opened=False,
        search_matched=True,
        chat_id=best.chat_id,
        link_id=best.link_id,
    )


def _has_search_results(ui: SearchUIElements, query: str, pid: int) -> bool:
    return bool(_collect_matches(pid, query, ui))


def open_room_by_search(
    pid: int,
    query: str,
    *,
    result_wait_sec: float = RESULT_WAIT_SEC,
    expected_name: Optional[str] = None,
    click_result: bool = True,
) -> OpenRoomResult:
    del result_wait_sec
    found = search_room(pid, query)

    if not click_result:
        return found

    ui = _load_ui(pid, refresh=True)
    matches = _collect_matches(pid, query, ui, with_ids=True)
    if not matches:
        raise AccessibilityError(f"검색 결과에서 방을 찾지 못했습니다: {query!r}")

    best = matches[0]
    row = find_clickable_ancestor(best.element, prefer_roles=("AXRow", "AXCell"))
    center = element_center(row)
    if not center:
        raise AccessibilityError("검색 결과 클릭 좌표를 계산하지 못했습니다.")
    
    # 방법 1: AXPress (Accessibility API 클릭)
    try:
        from kakaotalk_rpa.ax import click
        method = click(row)
        print(f"[검색결과클릭] AXPress ({method})")
        time.sleep(AFTER_CLICK_SEC)
    except Exception as e1:
        # 방법 2: 마우스 클릭 + Enter 키
        try:
            move_mouse(center[0], center[1])
            time.sleep(0.1)
            from kakaotalk_rpa.platform.keys import KEY_RETURN
            press_shortcut(KEY_RETURN)
            print(f"[검색결과클릭] 마우스이동+Enter")
            time.sleep(AFTER_CLICK_SEC * 2)
        except Exception as e2:
            # 방법 3: 단순 마우스 클릭
            click_at(center[0], center[1])
            print(f"[검색결과클릭] 마우스클릭만")
            time.sleep(AFTER_CLICK_SEC)

    title = find_chat_window_title(pid, expected_name or query)
    return OpenRoomResult(
        search_query=query,
        matched_label=best.label,
        window_title=title or best.label,
        opened=bool(title),
        search_matched=True,
        chat_id=best.chat_id or found.chat_id,
        link_id=best.link_id or found.link_id,
    )


def list_chat_windows(pid: int) -> List[str]:
    from kakaotalk_rpa.platform.loader import current_platform

    if current_platform() == "win":
        import win32gui

        from kakaotalk_rpa.platform.win.win32_ui import iter_win32_room_labels

        titles: List[str] = []
        for hwnd, text in iter_win32_room_labels(pid):
            if win32gui.GetClassName(hwnd) == "EVA_Window_Dblclk":
                titles.append(text)
        return titles

    titles: List[str] = []
    for ch in (_ax_get(app_root(pid), "AXChildren") or []):
        node = read_node(ch)
        if node.role == "AXWindow" and node.title and node.title != "카카오톡":
            titles.append(node.title)
    return titles


def find_chat_window_title(pid: int, expected_name: str) -> Optional[str]:
    needle = expected_name.strip().lower()
    primary = needle.split(",")[0].strip()
    best: Optional[str] = None
    for title in list_chat_windows(pid):
        t = title.lower()
        if t == needle:
            return title
        if primary and primary in t:
            if not best or len(title) < len(best):
                best = title
    return best
