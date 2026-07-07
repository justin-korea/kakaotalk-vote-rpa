"""Windows — 톡게시판 패널·드롭다운 메뉴 감지."""

from __future__ import annotations

import re
import time
from typing import Optional, Sequence

import win32gui

from kakaotalk_rpa.platform.win.ax import HwndElement
from kakaotalk_rpa.platform.win.win32_ui import _get_text, _process_hwnds

MENU_MARKERS = ("채팅방 URL 복사", "채팅방 서랍", "톡게시판", "채팅방 설정")

_VOTE_TITLE_SKIP = frozenset(
    {
        "투표",
        "공지",
        "일정",
        "퀴즈",
        "참여",
        "투표하러 가기",
        "상세보기",
        "진행 중인 투표",
        "종료된 투표",
    }
)

_VOTE_DETAIL_MARKERS = (
    "이전 댓글 보기",
    "다시 투표하기",
    "투표 마감",
    "종료된 투표입니다",
)
_VOTE_LIST_MARKERS = (
    "진행 중인 투표",
    "종료된 투표",
    "공개투표로 확인",
)
_VOTE_DATE_IN_TITLE = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})")
# 목록 행 구분 (사용자 실측): 댓글 수 → 공지, 참여상태 → 투표
_COMMENT_COUNT_RE = re.compile(r"댓글\s*\d+|\d+\s*댓글")
_VOTE_PARTICIPATION_MARKERS = (
    "참여완료",
    "참여 미완료",
    "참여미완료",
    "미참여",
    "미완료",
    "종료됨",
    "종료",
    "진행 중",
)


def is_dropdown_menu_open(pid: int, menu_pos: tuple[float, float]) -> bool:
    """드롭다운 메뉴 열림 여부 (UIA/Win32 텍스트)."""
    from kakaotalk_rpa.ax import app_root, iter_static_text_values

    mx, my = menu_pos
    try:
        root = app_root(pid)
        for _el, text in iter_static_text_values(root, max_depth=24):
            if text in MENU_MARKERS:
                return True
            if "톡게시판" in text or "채팅방 서랍" in text:
                return True
    except Exception:
        pass
    # Win32: 팝업 메뉴·EVA 자식 창 텍스트
    for hwnd in _process_hwnds(pid):
        if not win32gui.IsWindowVisible(hwnd):
            continue
        t = _get_text(hwnd)
        if t in MENU_MARKERS:
            return True
        if any(m in t for m in ("톡게시판", "채팅방 서랍", "채팅방 설정")):
            return True
        try:
            cls = win32gui.GetClassName(hwnd)
        except Exception:
            cls = ""
        if cls in ("#32768", "EVA_Window_Dblclk", "EVA_ChildWindow"):
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                continue
            if not (mx - 80 <= (l + r) / 2 <= mx + 120 and my - 30 <= t <= my + 450):
                continue
            for child in _child_texts(hwnd):
                if child in MENU_MARKERS or "톡게시판" in child:
                    return True
    return False


def _child_texts(hwnd: int, depth: int = 4) -> list[str]:
    out: list[str] = []

    def walk(h: int, d: int) -> None:
        if d > depth:
            return
        t = _get_text(h)
        if t:
            out.append(t)
        try:
            win32gui.EnumChildWindows(
                h,
                lambda c, _: (walk(c, d + 1), True)[1],
                None,
            )
        except Exception:
            pass

    walk(hwnd, 0)
    return out


def _panel_texts(panel_hwnd: int) -> list[str]:
    """톡게시판 패널 내 텍스트 (Win32 재귀 + UIA + OCR 폴백).

    MoimFeedView는 커스텀 렌더링이라 Win32/UIA로는 패널 라벨·방 이름 정도만
    잡히고 실제 목록/상세 내용은 전혀 노출되지 않는다(2026-07-06 실측 확인).
    그 경우에만 화면을 캡처해 OCR로 보충한다(항상 OCR 하지 않는 이유는 비용 —
    이 함수는 폴링 루프에서 자주 호출됨).
    """
    seen: set[str] = set()
    out: list[str] = []
    for t in _child_texts(panel_hwnd, depth=10):
        t = t.strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    try:
        import uiautomation as auto
        from kakaotalk_rpa.platform.win.ax import iter_static_text_values

        ctrl = auto.ControlFromHandle(panel_hwnd)
        if ctrl:
            for _el, val in iter_static_text_values(ctrl, max_depth=14):
                val = val.strip()
                if val and val not in seen:
                    seen.add(val)
                    out.append(val)
    except Exception:
        pass

    if len([t for t in out if len(t) > 1]) <= 2:
        from kakaotalk_rpa.platform.win.ocr import invalidate, ocr_lines_hwnd

        ocr_lines = ocr_lines_hwnd(panel_hwnd)
        if not ocr_lines:
            # OCR도 아무 텍스트를 못 찾으면 검은 화면(리사이즈 후 커스텀 렌더링이
            # 다시 그려지지 않는 경우)일 가능성이 높다(2026-07-06 실측 확인).
            # 이 복구는 verify_talkboard_notice_screen 하나에만 있었는데, 목록
            # 조회·탭 전환 등 _panel_texts를 쓰는 모든 호출부에서 똑같이 겪는
            # 문제라 여기(공통 진입점)에서 한 번 더 강제 리페인트 후 재시도한다.
            from kakaotalk_rpa.platform.win.win32_ui import _force_repaint

            _force_repaint(panel_hwnd)
            shell = _top_level_eva_hwnd(panel_hwnd)
            if shell and shell != panel_hwnd:
                _force_repaint(shell)
            invalidate(panel_hwnd)
            ocr_lines = ocr_lines_hwnd(panel_hwnd)

        for t in ocr_lines:
            t = t.strip()
            if t and t not in seen:
                seen.add(t)
                out.append(t)
    return out


def _normalize_mm_dd(month: int, day: int) -> str:
    return f"{month:02d}/{day:02d}"


def _extract_vote_title_dates(texts: Sequence[str]) -> list[str]:
    dates: list[str] = []
    seen: set[str] = set()
    for raw in texts:
        t = raw.strip()
        if not _VOTE_DATE_IN_TITLE.search(t):
            continue
        if "공감" not in t and "투표" not in t:
            continue
        if len(t) > 90:
            continue
        m = _VOTE_DATE_IN_TITLE.search(t)
        if not m:
            continue
        label = _normalize_mm_dd(int(m.group(1)), int(m.group(2)))
        if label not in seen:
            seen.add(label)
            dates.append(label)
    return dates


def _count_notice_list_markers(texts: Sequence[str]) -> int:
    """공지 목록 — 행마다 댓글 수가 보이면 히트."""
    hits = 0
    for raw in texts:
        t = raw.strip()
        if not t or len(t) > 40:
            continue
        if _COMMENT_COUNT_RE.search(t):
            hits += 1
            continue
        # Win32/UIA가 "댓글" "3" 으로 쪼개는 경우
        if t == "댓글":
            hits += 1
    return hits


def _count_vote_list_markers(texts: Sequence[str]) -> int:
    """
    투표 목록 — 참여완료·미완료·종료 배지.
    OCR이 "참여완료"를 "참여 완료"처럼 중간에 공백을 넣어 인식하는 경우가
    있어(2026-07-06 실측) 공백을 제거한 문자열로도 매칭한다.
    """
    hits = 0
    for raw in texts:
        t = raw.strip()
        if not t or len(t) > 24:
            continue
        t_nospace = re.sub(r"\s+", "", t)
        if any(m in t or m in t_nospace for m in _VOTE_PARTICIPATION_MARKERS):
            hits += 1
    return hits


def infer_feed_list_kind(texts: Sequence[str]) -> Optional[str]:
    """
    MoimFeedView 목록이 공지 탭인지 투표 탭인지.
    - 댓글 수 표시 → notice
    - 참여완료/미완료/종료 표시 → vote_list
    """
    comment_hits = _count_notice_list_markers(texts)
    vote_hits = _count_vote_list_markers(texts)
    if vote_hits > 0 and vote_hits >= comment_hits:
        return "vote_list"
    if comment_hits > 0 and comment_hits > vote_hits:
        return "notice"
    if vote_hits > 0:
        return "vote_list"
    if comment_hits > 0:
        return "notice"
    return None


def _panel_content_score(panel_hwnd: int) -> float:
    """톡게시판 본문이 실제로 보이는 패널인지 점수."""
    texts = _panel_texts(panel_hwnd)
    joined = " ".join(texts)
    score = 0.0
    if "진행 중인 투표" in joined:
        score += 12.0
    if "상세보기" in joined:
        score += 10.0
    if "이전 댓글 보기" in joined:
        score += 8.0
    if "다시 투표하기" in joined:
        score += 6.0
    if "공감&투표" in joined:
        score += 4.0
    if "공개투표로 확인" in joined:
        score += 2.0
    if "명 읽음" in joined or "📢" in joined:
        score += 2.0
    return score


def talkboard_screen_state_win(panel_hwnd: int) -> dict:
    """
    톡게시판 화면 상태 (Win32+UIA 텍스트 기반).
    screen: notice | vote_list | vote_detail | unknown
    """
    texts = _panel_texts(panel_hwnd)
    joined = " ".join(texts)
    vote_dates = _extract_vote_title_dates(texts)
    primary_date: Optional[str] = None
    for t in texts:
        if "공감&투표" in t or (
            len(t) < 80 and _VOTE_DATE_IN_TITLE.search(t) and "공감" in t
        ):
            m = _VOTE_DATE_IN_TITLE.search(t)
            if m:
                primary_date = _normalize_mm_dd(int(m.group(1)), int(m.group(2)))
                break
    if primary_date is None and vote_dates:
        primary_date = vote_dates[0]

    screen = "unknown"
    comment_hits = _count_notice_list_markers(texts)
    vote_status_hits = _count_vote_list_markers(texts)
    feed_kind = infer_feed_list_kind(texts)

    if vote_detail_open_win(panel_hwnd):
        screen = "vote_detail"
    elif feed_kind == "vote_list":
        screen = "vote_list"
    elif feed_kind == "notice":
        screen = "notice"
    elif vote_list_visible_win(panel_hwnd):
        screen = "vote_list"
    elif "진행 중인 투표" in joined or (
        "종료된 투표" in joined and "상세보기" not in joined
    ):
        screen = "vote_list"
    elif any(k in joined for k in ("📢", "명 읽음")) or (
        "공지" in joined and "진행 중인 투표" not in joined
    ):
        screen = "notice"

    try:
        panel_rect = win32gui.GetWindowRect(panel_hwnd)
    except Exception:
        panel_rect = None

    return {
        "screen": screen,
        "primary_date": primary_date,
        "vote_dates": vote_dates,
        "comment_hits": comment_hits,
        "vote_status_hits": vote_status_hits,
        "feed_kind": feed_kind,
        "text_sample": texts[:12],
        "panel_rect": panel_rect,
        "content_score": _panel_content_score(panel_hwnd),
        "has_panel": True,
    }


def detail_matches_target_date(
    panel_hwnd: int,
    target_labels: Sequence[str],
) -> bool:
    if not target_labels:
        return True
    state = talkboard_screen_state_win(panel_hwnd)
    if state.get("screen") != "vote_detail":
        return False
    primary = state.get("primary_date")
    if primary and any(lbl in primary or primary in lbl for lbl in target_labels):
        return True
    for d in state.get("vote_dates") or []:
        if any(lbl in d or d in lbl for lbl in target_labels):
            return True
    return False


def resolve_detail_back_click_pos(panel_hwnd: int) -> tuple[float, float]:
    """상세 화면 왼쪽 위 뒤로가기(←) 버튼."""
    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    w, h = max(1, pr - pl), max(1, pb - pt)
    return pl + w * 0.06, pt + h * 0.045


def click_detail_back_win(
    panel_hwnd: int,
    *,
    pid: Optional[int] = None,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """상세 → 목록(또는 이전) 복귀."""
    from kakaotalk_rpa.ax import click_at, find_kakaotalk_pid, press_shortcut
    from kakaotalk_rpa.platform.keys import ESCAPE_KEY

    if chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid or find_kakaotalk_pid(), chat_hwnd, reposition=False)
        except Exception:
            pass

    bx, by = resolve_detail_back_click_pos(panel_hwnd)
    click_at(bx, by)
    time.sleep(0.45)
    if vote_detail_open_win(panel_hwnd):
        click_at(bx, by)
        time.sleep(0.35)
    if vote_detail_open_win(panel_hwnd):
        press_shortcut(ESCAPE_KEY)
        time.sleep(0.35)
    return not vote_detail_open_win(panel_hwnd)


def _clamp_to_panel(panel_hwnd: int, x: float, y: float) -> tuple[float, float]:
    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    return max(pl + 8, min(x, pr - 8)), max(pt + 8, min(y, pb - 8))


def is_on_vote_tab_win(
    panel_hwnd: int,
    *,
    pid: int = 0,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """투표 탭(목록·상세) 화면인지."""
    _ = pid
    _ = chat_hwnd
    return talkboard_screen_state_win(panel_hwnd).get("screen") in (
        "vote_list",
        "vote_detail",
    )


def is_on_notice_tab_win(panel_hwnd: int) -> bool:
    """공지 탭 화면인지."""
    return talkboard_screen_state_win(panel_hwnd).get("screen") == "notice"


def panel_tab_signature_win(panel_hwnd: int, *, pid: int = 0) -> dict:
    """공지/투표 탭 구분용 패널 텍스트 요약 (Windows)."""
    _ = pid
    state = talkboard_screen_state_win(panel_hwnd)
    screen = state.get("screen") or "unknown"
    on_vote_tab = screen in ("vote_list", "vote_detail")

    notice_hits = int(state.get("comment_hits") or 0)
    vote_status_hits = int(state.get("vote_status_hits") or 0)
    vote_titles: list[str] = []
    seen: set[str] = set()
    for text in _panel_texts(panel_hwnd):
        if text in seen or len(text) < 2:
            continue
        seen.add(text)
        # 구버전 폴백 마커
        if notice_hits == 0 and any(k in text for k in ("📢", "명 읽음", "읽음")):
            notice_hits += 1
        if notice_hits == 0 and "공지" in text and "공감&투표" not in text:
            notice_hits += 1
        if screen in ("vote_list", "vote_detail") and is_vote_list_title(text):
            vote_titles.append(text[:60])

    return {
        "notice_hits": notice_hits,
        "vote_status_hits": vote_status_hits,
        "vote_titles": vote_titles,
        "vote_count": len(vote_titles),
        "has_panel": True,
        "screen": screen,
        "on_vote_tab": on_vote_tab,
        "feed_kind": state.get("feed_kind"),
        "primary_date": state.get("primary_date"),
        "vote_dates": state.get("vote_dates"),
        "panel_rect": state.get("panel_rect"),
    }


def is_vote_list_title(text: str, title_patterns: Sequence[str] = ()) -> bool:
    """투표 목록 카드 제목인지 (MM/DD + 공감&투표 등)."""
    text = text.strip()
    if len(text) < 4 or len(text) > 80:
        return False
    if text in _VOTE_TITLE_SKIP:
        return False
    if "톡게시판" in text or "공개투표로 확인" in text:
        return False
    if not re.search(r"\d{1,2}/\d{1,2}", text):
        return False
    if "공감" not in text and "투표" not in text:
        return False
    if title_patterns and not any(p in text for p in title_patterns):
        return False
    return True


def _vote_title_date_key(title: str) -> tuple[int, int]:
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", title)
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2)))


_VOTE_ROW_HEIGHT_DEFAULT = 86.0


def _vote_row_height_px(panel_rect: tuple[int, int, int, int]) -> float:
    from kakaotalk_rpa.platform.win.layout import (
        POINT_VOTE_FIRST_ROW,
        POINT_VOTE_SECOND_ROW,
        screen_point_in_rect,
    )

    p1 = screen_point_in_rect(POINT_VOTE_FIRST_ROW, panel_rect)
    p2 = screen_point_in_rect(POINT_VOTE_SECOND_ROW, panel_rect)
    if p1 and p2 and p2[1] > p1[1]:
        return max(70.0, p2[1] - p1[1])
    return _VOTE_ROW_HEIGHT_DEFAULT


def _vote_row_geometry(
    panel_hwnd: int,
    *,
    max_rows: int = 12,
) -> list[tuple[float, float]]:
    """패널 내 투표 목록 행 클릭 좌표 (x, y)."""
    from kakaotalk_rpa.platform.win.layout import (
        POINT_VOTE_FIRST_ROW,
        POINT_VOTE_SECOND_ROW,
        screen_point_in_rect,
    )

    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    panel_rect = (pl, pt, pr, pb)
    w = max(1, pr - pl)
    row_h = _vote_row_height_px(panel_rect)
    first = screen_point_in_rect(POINT_VOTE_FIRST_ROW, panel_rect)
    second = screen_point_in_rect(POINT_VOTE_SECOND_ROW, panel_rect)
    if first:
        x0, y0 = first
    else:
        x0 = pl + w * 0.38
        y0 = pt + 148.0

    rows: list[tuple[float, float]] = []
    for i in range(max_rows):
        if i == 1 and second:
            rows.append(second)
            continue
        if i == 0 and first:
            rows.append(first)
            continue
        cy = y0 + i * row_h
        if cy > pb - 24:
            break
        rows.append((x0, cy))
    return rows


def list_talkboard_vote_cards_win(
    panel_hwnd: int,
    title_patterns: Sequence[str] = (),
) -> list[tuple[tuple[float, float], str, float]]:
    """
    투표 목록 (click_pos, title, y) — y 작을수록 위(최신).
    UIA 좌표 없으면 패널 높이로 행 위치 추정.
    """
    from kakaotalk_rpa.ax import element_center

    patterns = tuple(title_patterns)
    pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    w, h = max(1, pr - pl), max(1, pb - pt)
    found: list[tuple[str, float, float]] = []

    try:
        import uiautomation as auto
        from kakaotalk_rpa.platform.win.ax import iter_static_text_values

        ctrl = auto.ControlFromHandle(panel_hwnd)
        if ctrl:
            for el, val in iter_static_text_values(ctrl, max_depth=16):
                if not is_vote_list_title(val, patterns):
                    continue
                center = element_center(el)
                if not center:
                    continue
                cx, cy = center
                if pl <= cx <= pr and pt + 40 <= cy <= pb:
                    found.append((val.strip(), cx, cy))
    except Exception:
        pass

    if not found:
        titles: list[str] = []
        seen: set[str] = set()
        for text in _panel_texts(panel_hwnd):
            t = text.strip()
            if not is_vote_list_title(t, patterns):
                continue
            if t in seen:
                continue
            seen.add(t)
            titles.append(t)
        titles.sort(key=_vote_title_date_key, reverse=True)
        row_h = max(56.0, min(78.0, h / max(4, len(titles) + 2)))
        start_y = pt + min(95.0, h * 0.11)
        cx = pl + w * 0.42
        for i, title in enumerate(titles):
            cy = start_y + i * row_h + row_h * 0.5
            found.append((title, cx, cy))

    if not found:
        for i, (cx, cy) in enumerate(_vote_row_geometry(panel_hwnd)):
            found.append((f"__row_{i}", cx, cy))

    by_title: dict[str, tuple[str, float, float]] = {}
    for title, cx, cy in found:
        prev = by_title.get(title)
        if prev is None or cy < prev[2]:
            by_title[title] = (title, cx, cy)

    cards: list[tuple[tuple[float, float], str, float]] = []
    for title, cx, cy in sorted(by_title.values(), key=lambda v: v[2]):
        cards.append(((cx, cy), title, cy))
    return cards


def vote_list_visible_win(panel_hwnd: int) -> bool:
    """투표 탭 목록 화면인지."""
    texts = _panel_texts(panel_hwnd)
    if infer_feed_list_kind(texts) == "vote_list":
        return True
    for text in texts:
        if any(m in text for m in _VOTE_LIST_MARKERS):
            return True
        if any(m in text for m in _VOTE_PARTICIPATION_MARKERS) and len(text.strip()) <= 24:
            return True
    return False


def notice_list_visible_win(panel_hwnd: int) -> bool:
    """공지 탭 목록 화면인지."""
    texts = _panel_texts(panel_hwnd)
    if infer_feed_list_kind(texts) == "notice":
        return True
    joined = " ".join(texts)
    return any(k in joined for k in ("📢", "명 읽음")) or (
        "공지" in joined and infer_feed_list_kind(texts) != "vote_list"
    )


def vote_detail_open_win(
    panel_hwnd: int,
    *,
    pid: int = 0,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """투표 상세(댓글) 화면인지."""
    _ = pid
    _ = chat_hwnd
    texts = _panel_texts(panel_hwnd)
    joined = " ".join(texts)
    if any(m in joined for m in _VOTE_DETAIL_MARKERS):
        return True
    if "상세보기" in joined and not any(m in joined for m in _VOTE_LIST_MARKERS):
        return True
    return False


def ensure_talkboard_vote_tab_win(
    pid: int,
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> bool:
    """투표 탭으로 전환 — 마우스 이동·클릭 우선, 공지/투표 탭 AX 구분 검증."""
    from kakaotalk_rpa.ax import activate_app, click_at, move_mouse, press_shortcut
    from kakaotalk_rpa.platform.keys import ESCAPE_KEY, KEY_RIGHT

    # chat_hwnd가 있으면 그 창을 바로 포커스한다. activate_app(pid)는 항상
    # "카카오톡" 메인 창을 우선 포커스하므로, 특정 방의 톡게시판을 다루는
    # 중에 이걸 먼저 부르면 화면이 메인 창으로 튀었다가 다시 돌아오는
    # 불필요한 포커스 이동이 생긴다(2026-07-06 사용자 관찰로 확인).
    if chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, chat_hwnd, reposition=False)
        except Exception:
            activate_app(pid)
    else:
        activate_app(pid)

    if vote_detail_open_win(panel_hwnd):
        for _ in range(4):
            if not vote_detail_open_win(panel_hwnd):
                break
            press_shortcut(ESCAPE_KEY)
            time.sleep(0.35)

    if is_on_vote_tab_win(panel_hwnd):
        return True

    from kakaotalk_rpa.platform.win.ocr import invalidate as _ocr_invalidate

    for attempt in range(3):
        tx, ty, _src = resolve_vote_tab_click_pos(
            panel_hwnd, chat_hwnd=chat_hwnd, pid=pid
        )
        move_mouse(tx, ty)
        time.sleep(0.12)
        click_at(tx, ty)
        _ocr_invalidate(panel_hwnd)
        time.sleep(0.35)
        if is_on_vote_tab_win(panel_hwnd):
            return True

        nx, ny, _nsrc = resolve_notice_tab_click_pos(
            panel_hwnd, chat_hwnd=chat_hwnd, pid=pid
        )
        move_mouse(nx, ny)
        time.sleep(0.08)
        click_at(nx, ny)
        _ocr_invalidate(panel_hwnd)
        for _ in range(2):
            press_shortcut(KEY_RIGHT)
            time.sleep(0.05)
        time.sleep(0.35)
        if is_on_vote_tab_win(panel_hwnd):
            return True

    return is_on_vote_tab_win(panel_hwnd)


def is_talkboard_open(pid: int, *, chat_hwnd: Optional[int] = None) -> bool:
    """해당 채팅창에 톡게시판 패널이 열려 있는지."""
    panel = find_talkboard_panel(pid, chat_hwnd=chat_hwnd)
    if not panel:
        return False
    try:
        if not win32gui.IsWindowVisible(panel.hwnd):
            return False
        l, t, r, b = win32gui.GetWindowRect(panel.hwnd)
        return (r - l) >= 120 and (b - t) >= 150
    except Exception:
        return False


def _talkboard_tab_layout_rect(
    panel_hwnd: int,
    *,
    pid: int = 0,
    chat_hwnd: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """탭 행 좌표용 — MoimFeedView 본문이 아닌 톡게시판 **셸** 창 기준."""
    shell = None
    if pid:
        shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
    if not shell:
        shell = _top_level_eva_hwnd(panel_hwnd)
    if shell:
        try:
            return win32gui.GetWindowRect(shell)
        except Exception:
            pass
    return win32gui.GetWindowRect(panel_hwnd)


def _is_valid_hwnd(hwnd: int) -> bool:
    try:
        return bool(hwnd) and win32gui.IsWindow(hwnd)
    except Exception:
        return False


def resolve_notice_tab_click_pos(
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
    pid: int = 0,
) -> tuple[float, float, str]:
    """톡게시판 공지(1번째) 탭 클릭 좌표 — 셸 창 기준 px."""
    try:
        from kakaotalk_rpa.platform.win.ocr import find_label_pos

        shell = None
        if pid:
            shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
        if not shell:
            shell = _top_level_eva_hwnd(panel_hwnd) or panel_hwnd
        ocr_pos = find_label_pos(shell, "공지", y_max_frac=0.15)
        if ocr_pos:
            return ocr_pos[0], ocr_pos[1], "ocr_label"
    except Exception:
        pass

    tx, ty, source = resolve_vote_tab_click_pos(
        panel_hwnd, chat_hwnd=chat_hwnd, pid=pid
    )
    try:
        pl, _pt, _pr, _pb = _talkboard_tab_layout_rect(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
        return pl + 60.0, ty, f"notice_from_{source}"
    except Exception:
        pass
    return tx - 250.0, ty, f"notice_offset_{source}"


def resolve_vote_row_click_pos(
    panel_hwnd: int,
    row_index: int,
) -> Optional[tuple[float, float]]:
    """보정된 투표 목록 N번째 행 클릭 좌표 (0=맨 위) — **현재 패널 rect** 기준."""
    from kakaotalk_rpa.platform.win.layout import (
        POINT_VOTE_FIRST_ROW,
        POINT_VOTE_SECOND_ROW,
        screen_point_in_rect,
    )

    if not _is_valid_hwnd(panel_hwnd):
        return None
    try:
        pl, pt, pr, pb = win32gui.GetWindowRect(panel_hwnd)
    except Exception:
        return None
    panel_rect = (pl, pt, pr, pb)
    first = screen_point_in_rect(POINT_VOTE_FIRST_ROW, panel_rect)
    second = screen_point_in_rect(POINT_VOTE_SECOND_ROW, panel_rect)
    if row_index == 0 and first:
        return _clamp_to_panel(panel_hwnd, *first)
    if row_index == 1 and second:
        return _clamp_to_panel(panel_hwnd, *second)
    rows = _vote_row_geometry(panel_hwnd)
    if 0 <= row_index < len(rows):
        x, y = rows[row_index]
        return _clamp_to_panel(panel_hwnd, x, y)
    return None


def click_talkboard_vote_title_win(
    pid: int,
    vote_title: str,
    *,
    title_patterns: Sequence[str] = (),
    target_date_labels: Sequence[str] = (),
    row_index: Optional[int] = None,
    click_pos: Optional[tuple[float, float]] = None,
) -> dict:
    """톡게시판 목록에서 투표 클릭 → 상세 진입 (날짜 검증·뒤로가기 재시도)."""
    from kakaotalk_rpa.ax import activate_app, click_at

    try:
        from kakaotalk_rpa.chat_harvest import _session_chat_hwnd
    except Exception:
        _session_chat_hwnd = None  # type: ignore[misc, assignment]

    # 특정 채팅창(chat_hwnd)이 있으면 그 창을 바로 포커스한다. activate_app(pid)를
    # 먼저 부르면 항상 "카카오톡" 메인 창으로 포커스가 튀었다가 다시 돌아오는
    # 불필요한 화면 전환이 생긴다(2026-07-06 사용자 관찰로 확인).
    if _session_chat_hwnd:
        try:
            from kakaotalk_rpa.platform.win.chat_window import ensure_chat_window_focused

            ensure_chat_window_focused(pid, _session_chat_hwnd, reposition=False)
        except Exception:
            activate_app(pid)
    else:
        activate_app(pid)

    panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd)
    if not panel:
        return {
            "ok": False,
            "channel": "mouse",
            "method": "none",
            "detail": "패널 없음",
            "opened": False,
        }

    ensure_talkboard_vote_tab_win(
        pid, panel.hwnd, chat_hwnd=_session_chat_hwnd
    )
    time.sleep(0.35)

    panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd) or panel
    if not panel or not _is_valid_hwnd(panel.hwnd):
        return {
            "ok": False,
            "channel": "mouse",
            "method": "none",
            "detail": "패널 없음",
            "opened": False,
        }

    if is_on_notice_tab_win(panel.hwnd) or not is_on_vote_tab_win(panel.hwnd):
        return {
            "ok": False,
            "channel": "mouse",
            "method": "none",
            "detail": "투표 탭 미전환 (공지 탭 상태)",
            "opened": False,
            "screen": talkboard_screen_state_win(panel.hwnd),
        }

    time.sleep(0.15)

    needle = vote_title.strip()
    row_match = re.match(r"__row_(\d+)", needle)
    base_row = int(row_match.group(1)) if row_match else (row_index if row_index is not None else 0)
    row_candidates = [base_row]
    for d in (1, -1, 2, -2, 3):
        alt = base_row + d
        if alt >= 0 and alt not in row_candidates:
            row_candidates.append(alt)

    labels = tuple(target_date_labels)
    last_detail: dict = {
        "ok": False,
        "channel": "mouse",
        "method": "none",
        "detail": "시도 없음",
        "opened": False,
    }

    # (라벨, 클릭좌표) 후보 목록 — click_pos(목록 텍스트를 실제로 찾아낸
    # 좌표)가 있으면 row_index 기반 추정보다 먼저 시도한다. row_index 추정은
    # "목록 맨 위 행 = 내일 날짜"라는 가정에 의존하는데, 실제 화면이 그 가정과
    # 다르면(2026-07-06 실측: 맨 위 행이 오늘 날짜였는데도 row_index=1로 계산돼
    # 3행 아래 카드를 클릭) 엉뚱한 행을 클릭하게 된다. 텍스트로 이미 제목을
    # 맞춰 찾은 좌표가 있다면 그게 훨씬 신뢰도가 높다.
    pos_candidates: list[tuple[str, tuple[float, float]]] = []
    if click_pos is not None:
        pos_candidates.append(("text_pos", (click_pos[0], click_pos[1])))
    for row_i in row_candidates[:5]:
        panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd) or panel
        if not panel or not _is_valid_hwnd(panel.hwnd):
            continue
        row_pos = resolve_vote_row_click_pos(panel.hwnd, row_i)
        if row_pos:
            pos_candidates.append((f"row_{row_i}", row_pos))

    for label, (cx, cy) in pos_candidates:
        panel = find_talkboard_panel(pid, chat_hwnd=_session_chat_hwnd) or panel
        if not panel or not _is_valid_hwnd(panel.hwnd):
            continue
        try:
            pl, pt, pr, pb = win32gui.GetWindowRect(panel.hwnd)
        except Exception:
            continue
        w = max(1, pr - pl)
        attempts: list[tuple[str, tuple[float, float], int]] = [
            ("row_title", (cx, cy), 1),
            ("card_body", (pl + w * 0.32, cy + 8), 1),
            ("title_dbl", (cx, cy), 2),
        ]

        wrong_date = False
        method_used = "none"
        last_pos = (cx, cy)
        for method, (x, y), clicks in attempts:
            click_at(x, y, clicks=clicks)
            method_used = f"{label}:{method}"
            last_pos = (x, y)
            for _ in range(14):
                time.sleep(0.12)
                state = talkboard_screen_state_win(panel.hwnd)
                if state.get("screen") != "vote_detail":
                    continue
                if not labels or detail_matches_target_date(panel.hwnd, labels):
                    return {
                        "ok": True,
                        "channel": "mouse",
                        "method": method_used,
                        "pos": last_pos,
                        "opened": True,
                        "screen": state,
                        "detail": (
                            f"상세 OK {label} date={state.get('primary_date')!r} "
                            f"({method_used}) pos={last_pos}"
                        ),
                    }
                wrong_date = True
                got = state.get("primary_date")
                click_detail_back_win(
                    panel.hwnd, pid=pid, chat_hwnd=_session_chat_hwnd
                )
                ensure_talkboard_vote_tab_win(
                    pid, panel.hwnd, chat_hwnd=_session_chat_hwnd
                )
                time.sleep(0.35)
                last_detail = {
                    "ok": False,
                    "channel": "mouse",
                    "method": method_used,
                    "pos": last_pos,
                    "opened": True,
                    "screen": state,
                    "detail": (
                        f"날짜 불일치 {label} got={got!r} want={list(labels)} "
                        f"→ 뒤로가기"
                    ),
                }
                break
            if wrong_date:
                break

    state = talkboard_screen_state_win(panel.hwnd)
    return {
        **last_detail,
        "ok": False,
        "opened": state.get("screen") == "vote_detail",
        "screen": state,
        "detail": last_detail.get("detail", "상세 진입 실패"),
    }


def resolve_vote_tab_click_pos(
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
    pid: int = 0,
) -> tuple[float, float, str]:
    """투표 탭 클릭 좌표.

    1순위: OCR로 탭 바("투표" 라벨)를 직접 찾음 — 창 크기/레이아웃이 달라져도
    항상 맞는 위치를 찾을 수 있어 정적 좌표 캘리브레이션보다 신뢰도가 높다.
    2순위: "투표" 글자가 작아 OCR이 깨뜨리는 경우가 있어(2026-07-06 실측),
    양 끝 "공지"·"퀴즈" 라벨로 3번째 탭 위치를 보간.
    3순위(OCR 모두 실패 시): 톡게시판 **셸** 창 왼쪽 위 기준 정적 px 캘리브레이션.
    """
    try:
        layout_rect = _talkboard_tab_layout_rect(
            panel_hwnd, pid=pid, chat_hwnd=chat_hwnd
        )
    except Exception:
        layout_rect = (0, 0, 1, 1)

    try:
        from kakaotalk_rpa.platform.win.ocr import (
            find_label_pos,
            find_vote_tab_pos_by_interpolation,
        )

        shell = None
        if pid:
            shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
        if not shell:
            shell = _top_level_eva_hwnd(panel_hwnd) or panel_hwnd
        ocr_pos = find_label_pos(shell, "투표", y_max_frac=0.15)
        if ocr_pos:
            return ocr_pos[0], ocr_pos[1], "ocr_label"
        interp_pos = find_vote_tab_pos_by_interpolation(shell, y_max_frac=0.15)
        if interp_pos:
            return interp_pos[0], interp_pos[1], "ocr_interpolated"
    except Exception:
        pass

    from kakaotalk_rpa.platform.win.layout import (
        DEFAULT_VOTE_TAB_PIXEL,
        POINT_VOTE_TAB,
        get_pixel_point,
        screen_point_pixel,
    )

    pt = get_pixel_point(POINT_VOTE_TAB)
    if pt is None:
        x, y = DEFAULT_VOTE_TAB_PIXEL.to_screen(layout_rect)
        return x, y, "default_shell_px"

    pos = screen_point_pixel(POINT_VOTE_TAB, layout_rect)
    if pos is None:
        x, y = DEFAULT_VOTE_TAB_PIXEL.to_screen(layout_rect)
        return x, y, "default_shell_px"
    return pos[0], pos[1], "calibrated_px"


def _has_window_ancestor(hwnd: int, ancestor: int, *, depth: int = 12) -> bool:
    cur = hwnd
    for _ in range(depth):
        try:
            parent = win32gui.GetParent(cur)
        except Exception:
            return False
        if not parent:
            return False
        if parent == ancestor:
            return True
        cur = parent
    return False


def _top_level_eva_hwnd(hwnd: int) -> Optional[int]:
    cur = hwnd
    last_dblclk: Optional[int] = None
    for _ in range(16):
        try:
            cls = win32gui.GetClassName(cur)
            if cls == "EVA_Window_Dblclk":
                last_dblclk = cur
            parent = win32gui.GetParent(cur)
        except Exception:
            break
        if not parent:
            break
        cur = parent
    return last_dblclk


def is_talkboard_panel_hwnd(hwnd: int) -> bool:
    try:
        text = _get_text(hwnd)
    except Exception:
        return False
    return any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd"))


def find_talkboard_shell_hwnd(
    pid: int,
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> Optional[int]:
    """
    MoimFeedView를 담는 top-level 톡게시판 창.
    대화창 왼쪽에 붙어 열리는 별도 EVA_Window_Dblclk.
    """
    shell = _top_level_eva_hwnd(panel_hwnd)
    if not shell:
        return None
    if not chat_hwnd or shell != chat_hwnd:
        return shell

    room = (_get_text(chat_hwnd) or "").strip()
    if not room:
        return shell

    from kakaotalk_rpa.platform.win.win32_ui import iter_win32_room_labels

    try:
        chat_left = win32gui.GetWindowRect(chat_hwnd)[0]
    except Exception:
        return shell

    best: Optional[int] = None
    best_right = -1
    for hwnd, text in iter_win32_room_labels(pid):
        if text.strip() != room or hwnd == chat_hwnd:
            continue
        if win32gui.GetClassName(hwnd) != "EVA_Window_Dblclk":
            continue
        if not win32gui.IsWindowVisible(hwnd):
            continue
        try:
            l, _t, r, _b = win32gui.GetWindowRect(hwnd)
        except Exception:
            continue
        if r <= chat_left + 12 and r > best_right:
            best_right = r
            best = hwnd
    # 채팅창과 구분되는 별도 셸을 못 찾으면 채팅창 자신(shell)을 반환하지 않는다 —
    # 호출부가 이를 "셸"로 오인해 채팅창 자신에게 "채팅창 왼쪽에 붙이기" 좌표
    # 계산을 적용하면 호출할 때마다 왼쪽으로 계속 밀려나는 버그가 된다.
    return best


def _panel_prefers_chat(
    pid: int,
    panel_hwnd: int,
    chat_hwnd: int,
) -> bool:
    if _has_window_ancestor(panel_hwnd, chat_hwnd):
        return True
    shell = find_talkboard_shell_hwnd(pid, panel_hwnd, chat_hwnd=chat_hwnd)
    if not shell or shell == chat_hwnd:
        return False
    try:
        shell_right = win32gui.GetWindowRect(shell)[2]
        chat_left = win32gui.GetWindowRect(chat_hwnd)[0]
        return shell_right <= chat_left + 12
    except Exception:
        return False

    cur = hwnd
    for _ in range(depth):
        try:
            parent = win32gui.GetParent(cur)
        except Exception:
            return False
        if not parent:
            return False
        if parent == ancestor:
            return True
        cur = parent
    return False


def find_talkboard_panel(
    pid: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> Optional[HwndElement]:
    """
    톡게시판 패널 HWND.
    MoimFeedView / MoimContentWnd / MoimPostWnd 등 EVA 자식 창.
    동일 방 채팅창이 여러 개면 chat_hwnd·전경·우측 창 기준으로 고름.
    """
    preferred_chat = chat_hwnd
    if not preferred_chat:
        try:
            fg = win32gui.GetForegroundWindow()
            if fg and win32gui.GetClassName(fg) == "EVA_Window_Dblclk":
                preferred_chat = fg
        except Exception:
            pass

    candidates: list[tuple[float, int, str]] = []
    for hwnd in _process_hwnds(pid):
        text = _get_text(hwnd)
        if not any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")):
            continue
        if not win32gui.IsWindowVisible(hwnd):
            continue
        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            parent = win32gui.GetParent(hwnd)
        except Exception:
            continue
        w, h = r - l, b - t
        if w < 120 or h < 150:
            continue
        score = float(w * h)
        if "MoimFeedView" in text:
            score *= 1.2
        score += _panel_content_score(hwnd) * 80.0
        if preferred_chat:
            if _panel_prefers_chat(pid, hwnd, preferred_chat):
                score *= 100.0
            else:
                score *= 0.25
        else:
            try:
                pr = win32gui.GetWindowRect(parent)[2]
                score += pr * 0.5
            except Exception:
                pass
        candidates.append((score, hwnd, text))

    if not candidates and preferred_chat:
        try:
            chat_rect = win32gui.GetWindowRect(preferred_chat)
        except Exception:
            chat_rect = None
        for hwnd in _process_hwnds(pid):
            text = _get_text(hwnd)
            if not any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")):
                continue
            if not win32gui.IsWindowVisible(hwnd):
                continue
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                continue
            w, h = r - l, b - t
            if w < 120 or h < 150:
                continue
            if chat_rect:
                cl, ct, cr, cb = chat_rect
                inside_chat = l >= cl - 40 and r <= cr + 40 and t >= ct - 80
                left_docked = r <= cr + 12 and l < cl - 40
                if not (inside_chat or left_docked):
                    continue
            score = float(w * h)
            if "MoimFeedView" in text:
                score *= 1.2
            score += r * 0.5
            candidates.append((score, hwnd, text))

    if not candidates:
        for hwnd in _process_hwnds(pid):
            text = _get_text(hwnd)
            if not any(k in text for k in ("MoimFeedView", "MoimContentWnd", "MoimPostWnd")):
                continue
            if not win32gui.IsWindowVisible(hwnd):
                continue
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
            except Exception:
                continue
            w, h = r - l, b - t
            if w < 120 or h < 150:
                continue
            score = float(w * h) + r * 0.5
            if "MoimFeedView" in text:
                score *= 1.2
            candidates.append((score, hwnd, text))

    if not candidates:
        return None
    candidates.sort(key=lambda x: -x[0])
    _score, hwnd, text = candidates[0]
    return HwndElement(hwnd=hwnd, _label=text, _role="AXWindow", _value=text)


def normalize_talkboard_panel(
    pid: int,
    panel_hwnd: int,
    *,
    chat_hwnd: Optional[int] = None,
) -> tuple[int, int, int, int]:
    """
    톡게시판 셸: left·top 유지 + 목표 크기 조정.
    패널(MoimFeedView) rect는 클릭 좌표 기준으로 반환.
    """
    from kakaotalk_rpa.platform.win.win32_ui import normalize_talkboard_window

    resolved_chat_hwnd = chat_hwnd
    if not resolved_chat_hwnd:
        from kakaotalk_rpa.platform.win.chat_window import find_open_chat_rect
        from kakaotalk_rpa.platform.win.win32_ui import iter_win32_room_labels

        rect = find_open_chat_rect(pid)
        if rect:
            for hwnd, text in iter_win32_room_labels(pid):
                if text.strip() == "카카오톡":
                    continue
                try:
                    if win32gui.GetWindowRect(hwnd) == rect:
                        resolved_chat_hwnd = hwnd
                        break
                except Exception:
                    continue

    return normalize_talkboard_window(
        panel_hwnd,
        chat_hwnd=resolved_chat_hwnd,
        pid=pid,
    )
