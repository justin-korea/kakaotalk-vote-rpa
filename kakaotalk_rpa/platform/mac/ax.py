"""macOS Accessibility API (AXUIElement) 백엔드."""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, List, Optional, Sequence

from AppKit import NSWorkspace
from ApplicationServices import (
    AXUIElementCopyAttributeNames,
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    kAXErrorSuccess,
    kAXPressAction,
)
from Quartz import (
    CGEventCreate,
    CGEventCreateKeyboardEvent,
    CGEventCreateMouseEvent,
    CGEventCreateScrollWheelEvent,
    CGEventGetLocation,
    CGEventKeyboardSetUnicodeString,
    CGEventPost,
    CGEventSetFlags,
    CGEventSetIntegerValueField,
    CGPoint,
    kCGEventFlagMaskCommand,
    kCGEventKeyDown,
    kCGEventKeyUp,
    kCGEventLeftMouseDown,
    kCGEventLeftMouseUp,
    kCGEventMouseMoved,
    kCGHIDEventTap,
    kCGMouseEventClickState,
    kCGScrollEventUnitLine,
)

from kakaotalk_rpa.platform.base import (
    AXNode,
    AccessibilityError,
    CLICKABLE_ROLES,
    SCROLL_ROLES,
    TEXT_ROLES,
    SearchUIElements,
)


def _ax_get(element: Any, attr: str) -> Any:
    err, value = AXUIElementCopyAttributeValue(element, attr, None)
    if err != kAXErrorSuccess:
        return None
    return value


def _ax_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def find_kakaotalk_pid(app_name: str = "KakaoTalk") -> int:
    workspace = NSWorkspace.sharedWorkspace()
    kakao_bundle = "com.kakao.KakaoTalkMac"
    exact_names = {app_name, "카카오톡", "KakaoTalk"}

    # 1) 공식 번들 ID 우선
    for app in workspace.runningApplications():
        bundle = app.bundleIdentifier() or ""
        if bundle == kakao_bundle:
            return int(app.processIdentifier())

    # 2) 정확한 앱 이름 일치
    for app in workspace.runningApplications():
        name = app.localizedName() or ""
        if name in exact_names:
            return int(app.processIdentifier())

    raise AccessibilityError(
        f"'{app_name}' 앱이 실행 중이 아닙니다. 카카오톡을 먼저 실행하세요."
    )


def activate_app(pid: int) -> None:
    workspace = NSWorkspace.sharedWorkspace()
    for app in workspace.runningApplications():
        if int(app.processIdentifier()) == pid:
            app.activateWithOptions_(1 << 1)  # NSApplicationActivateIgnoringOtherApps
            time.sleep(0.15)
            return


def _read_role(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXRole"))


def _read_identifier(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXIdentifier"))


def _read_description(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXDescription"))


def _read_value(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXValue"))


def find_element(
    root: Any,
    *,
    identifier: Optional[str] = None,
    role: Optional[str] = None,
    description: Optional[str] = None,
    max_depth: int = 8,
) -> Optional[Any]:
    """필요한 속성만 읽는 경량 요소 탐색."""
    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        el_role = _read_role(element)
        if role and el_role != role:
            pass
        elif identifier is not None and _read_identifier(element) != identifier:
            pass
        elif description is not None and _read_description(element) != description:
            pass
        else:
            if identifier is None and description is None and role is None:
                pass
            elif identifier is not None or description is not None or role is not None:
                return element

        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))
    return None


_search_ui_cache: dict[int, SearchUIElements] = {}


def invalidate_search_ui_cache(pid: Optional[int] = None) -> None:
    if pid is None:
        _search_ui_cache.clear()
    else:
        _search_ui_cache.pop(pid, None)


def locate_search_ui(root: Any, *, max_depth: int = 8) -> SearchUIElements:
    """검색 입력창·돋보기·결과 테이블을 한 번의 DFS로 찾는다."""
    ui = SearchUIElements()
    need = 3
    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        el_role = _read_role(element)

        if ui.search_field is None and el_role == "AXTextField":
            if _read_identifier(element) == "_SC_SEARCH_FIELD":
                ui.search_field = element
                need -= 1
        elif ui.search_button is None and el_role == "AXButton":
            if _read_description(element) == "검색":
                ui.search_button = element
                need -= 1
        elif ui.results_table is None and el_role == "AXTable":
            ident = _read_identifier(element)
            if ident == "_SC_RESULTS_TABLE" or _read_description(element) == "검색 결과":
                ui.results_table = element
                need -= 1

        if need == 0:
            break

        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))
    return ui


def get_search_ui(root: Any, pid: int, *, refresh: bool = False) -> SearchUIElements:
    if not refresh and pid in _search_ui_cache:
        return _search_ui_cache[pid]
    ui = locate_search_ui(root)
    if ui.search_field and ui.search_button:
        _search_ui_cache[pid] = ui
    return ui


def iter_subtree(element: Any, *, max_depth: int = 6) -> Iterator[AXNode]:
    """특정 요소 하위만 탐색 (전체 앱 트리 대비 훨씬 빠름)."""
    stack: List[tuple[Any, int]] = [(element, 0)]
    while stack:
        el, depth = stack.pop()
        node = read_node(el, depth)
        yield node
        if depth >= max_depth:
            continue
        children = _ax_get(el, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))


def iter_static_text_values(
    root: Any,
    *,
    max_depth: int = 9,
) -> Iterator[tuple[Any, str]]:
    """AXStaticText value만 경량 순회 (read_node 없음, 조기 종료 가능)."""
    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        if _read_role(element) == "AXStaticText":
            val = _ax_str(_ax_get(element, "AXValue")).strip()
            if val:
                yield element, val
        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))


def app_root(pid: int) -> Any:
    return AXUIElementCreateApplication(pid)


def read_node(element: Any, depth: int = 0) -> AXNode:
    return AXNode(
        element=element,
        role=_ax_str(_ax_get(element, "AXRole")),
        title=_ax_str(_ax_get(element, "AXTitle")),
        value=_ax_str(_ax_get(element, "AXValue")),
        description=_ax_str(_ax_get(element, "AXDescription")),
        identifier=_ax_str(_ax_get(element, "AXIdentifier")),
        depth=depth,
    )


def iter_tree(
    root: Any,
    *,
    max_depth: int = 20,
) -> Iterator[AXNode]:
    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        node = read_node(element, depth)
        yield node
        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))


def dump_tree(
    root: Any,
    *,
    max_depth: int = 8,
    filter_text: Optional[str] = None,
) -> str:
    lines: List[str] = []
    needle = (filter_text or "").lower()
    for node in iter_tree(root, max_depth=max_depth):
        if needle:
            blob = " ".join(
                [node.role, node.title, node.value, node.description, node.identifier]
            ).lower()
            if needle not in blob:
                continue
        lines.append(f"{'  ' * node.depth}{node.summary()}")
    return "\n".join(lines)


def _matches(
    node: AXNode,
    *,
    title: Optional[str] = None,
    title_contains: Optional[str] = None,
    value_contains: Optional[str] = None,
    role: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
) -> bool:
    if role and node.role != role:
        return False
    if roles and node.role not in roles:
        return False
    if title is not None and node.title != title:
        return False
    if title_contains and title_contains not in node.title:
        # 버튼이 아닌 StaticText에 라벨이 있는 경우도 있음
        if title_contains not in node.value and title_contains not in node.description:
            return False
    if value_contains and value_contains not in node.value:
        return False
    return True


def find_first(
    root: Any,
    *,
    title: Optional[str] = None,
    title_contains: Optional[str] = None,
    value_contains: Optional[str] = None,
    role: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
    max_depth: int = 20,
) -> Optional[AXNode]:
    for node in iter_tree(root, max_depth=max_depth):
        if _matches(
            node,
            title=title,
            title_contains=title_contains,
            value_contains=value_contains,
            role=role,
            roles=roles,
        ):
            return node
    return None


def find_all(
    root: Any,
    *,
    title_contains: Optional[str] = None,
    value_contains: Optional[str] = None,
    role: Optional[str] = None,
    roles: Optional[Sequence[str]] = None,
    predicate: Optional[Callable[[AXNode], bool]] = None,
    max_depth: int = 20,
) -> List[AXNode]:
    found: List[AXNode] = []
    for node in iter_tree(root, max_depth=max_depth):
        if predicate and predicate(node):
            found.append(node)
            continue
        if _matches(
            node,
            title_contains=title_contains,
            value_contains=value_contains,
            role=role,
            roles=roles,
        ):
            found.append(node)
    return found


def wait_for(
    root_factory: Callable[[], Any],
    *,
    timeout_sec: float = 15.0,
    interval_sec: float = 0.5,
    **criteria: Any,
) -> AXNode:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        root = root_factory()
        node = find_first(root, **criteria)
        if node:
            return node
        time.sleep(interval_sec)
    label = criteria.get("title_contains") or criteria.get("title") or criteria
    raise AccessibilityError(f"요소를 찾지 못했습니다: {label} (timeout={timeout_sec}s)")


def get_actions(element: Any) -> List[str]:
    actions = _ax_get(element, "AXActions") or []
    return [_ax_str(a) for a in actions]


def _parse_ax_point(value: Any) -> Optional[tuple[float, float]]:
    text = _ax_str(value)
    m = re.search(r"x:([-\d.]+)\s+y:([-\d.]+)", text)
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def _parse_ax_size(value: Any) -> Optional[tuple[float, float]]:
    text = _ax_str(value)
    m = re.search(r"w:([-\d.]+)\s+h:([-\d.]+)", text)
    if not m:
        return None
    return float(m.group(1)), float(m.group(2))


def element_center(element: Any) -> Optional[tuple[float, float]]:
    pos_val = _ax_get(element, "AXPosition")
    size_val = _ax_get(element, "AXSize")
    if not pos_val or not size_val:
        return None

    point = _parse_ax_point(pos_val)
    size = _parse_ax_size(size_val)
    if not point or not size:
        return None

    return point[0] + size[0] / 2, point[1] + size[1] / 2


def click_at(x: float, y: float, *, clicks: int = 1) -> None:
    point = CGPoint(x, y)
    for click_state in range(1, clicks + 1):
        down = CGEventCreateMouseEvent(None, kCGEventLeftMouseDown, point, 0)
        up = CGEventCreateMouseEvent(None, kCGEventLeftMouseUp, point, 0)
        if clicks > 1:
            CGEventSetIntegerValueField(down, kCGMouseEventClickState, click_state)
            CGEventSetIntegerValueField(up, kCGMouseEventClickState, click_state)
        CGEventPost(kCGHIDEventTap, down)
        CGEventPost(kCGHIDEventTap, up)
        if click_state < clicks:
            time.sleep(0.08)


def move_mouse(x: float, y: float) -> None:
    point = CGPoint(x, y)
    event = CGEventCreateMouseEvent(None, kCGEventMouseMoved, point, 0)
    CGEventPost(kCGHIDEventTap, event)


def mouse_scroll_at(x: float, y: float, *, lines: int = -4, times: int = 1) -> None:
    """마우스 휠 스크롤. lines>0 위로, lines<0 아래로."""
    move_mouse(x, y)
    time.sleep(0.02)
    for _ in range(max(1, times)):
        event = CGEventCreateScrollWheelEvent(None, kCGScrollEventUnitLine, 1, lines)
        CGEventPost(kCGHIDEventTap, event)
        time.sleep(0.03)


def get_value(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXValue"))


def element_size(element: Any) -> Optional[tuple[float, float]]:
    return _parse_ax_size(_ax_get(element, "AXSize"))


def is_element_visible(element: Any, *, min_size: float = 4.0) -> bool:
    """AX 트리에 있어도 크기 0이면 숨김 상태로 간주."""
    size = element_size(element)
    if not size:
        return False
    width, height = size
    return width >= min_size and height >= min_size


def type_text(text: str, *, delay: float = 0.03) -> None:
    """유니코드 키 이벤트로 문자열 입력."""
    for ch in text:
        down = CGEventCreateKeyboardEvent(None, 0, True)
        up = CGEventCreateKeyboardEvent(None, 0, False)
        CGEventKeyboardSetUnicodeString(down, len(ch), ch)
        CGEventKeyboardSetUnicodeString(up, len(ch), ch)
        CGEventPost(kCGHIDEventTap, down)
        CGEventPost(kCGHIDEventTap, up)
        time.sleep(delay)


def press_shortcut(key_code: int, *, flags: int = 0) -> None:
    down = CGEventCreateKeyboardEvent(None, key_code, True)
    up = CGEventCreateKeyboardEvent(None, key_code, False)
    if flags:
        CGEventSetFlags(down, flags)
        CGEventSetFlags(up, flags)
    CGEventPost(kCGHIDEventTap, down)
    CGEventPost(kCGHIDEventTap, up)
    time.sleep(0.05)


def _kakaotalk_process_name() -> str:
    return "KakaoTalk"


def open_kakaotalk_search() -> None:
    """Cmd+F — 카카오톡 검색창 열기/포커스 (KakaoTalk 프로세스에 직접 전달)."""
    proc = _kakaotalk_process_name()
    script = f'''
tell application "KakaoTalk" to activate
delay 0.3
tell application "System Events"
    tell process "{proc}"
        set frontmost to true
        keystroke "f" using command down
    end tell
end tell
'''
    subprocess.run(["osascript", "-e", script], check=True)
    time.sleep(0.4)


def paste_search_query(text: str) -> None:
    """pbcopy 후 KakaoTalk 검색창에 Cmd+A → Cmd+V."""
    saved = subprocess.run(["pbpaste"], capture_output=True).stdout
    subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
    proc = _kakaotalk_process_name()
    try:
        script = f'''
tell application "KakaoTalk" to activate
delay 0.2
tell application "System Events"
    tell process "{proc}"
        set frontmost to true
        keystroke "a" using command down
        delay 0.1
        keystroke "v" using command down
    end tell
end tell
'''
        subprocess.run(["osascript", "-e", script], check=True)
        time.sleep(0.3)
    finally:
        if saved:
            subprocess.run(["pbcopy"], input=saved, check=False)


def fill_kakaotalk_search(query: str, pid: Optional[int] = None) -> None:
    """
    검색어 입력 — 이미 열린 검색창이 있으면 Cmd+F 생략(토글로 닫힘 방지).
    클릭 → Cmd+A → Cmd+V, 실패 시 AXValue 폴백.
    """
    from ApplicationServices import AXUIElementSetAttributeValue

    saved = subprocess.run(["pbpaste"], capture_output=True).stdout
    subprocess.run(["pbcopy"], input=query.encode("utf-8"), check=True)
    proc = _kakaotalk_process_name()

    field = None
    if pid is not None:
        ui = locate_search_ui(app_root(pid), max_depth=8)
        field = ui.search_field
        if field:
            center = element_center(field)
            if center:
                activate_app(pid)
                click_at(center[0], center[1])
                time.sleep(0.12)

    try:
        open_line = ""
        if field is None:
            open_line = '        keystroke "f" using command down\n        delay 0.2\n'

        script = f'''
tell application "KakaoTalk" to activate
delay 0.2
tell application "System Events"
    tell process "{proc}"
        set frontmost to true
{open_line}        keystroke "a" using command down
        delay 0.08
        keystroke "v" using command down
    end tell
end tell
'''
        subprocess.run(["osascript", "-e", script], check=True)
        time.sleep(0.2)

        if pid is not None and field is not None:
            current = get_value(field)
            if not current or (query not in current and current not in query):
                AXUIElementSetAttributeValue(field, "AXValue", query)
                time.sleep(0.15)
    finally:
        if saved:
            subprocess.run(["pbcopy"], input=saved, check=False)


def fill_search_via_keyboard(query: str, *, open_search: bool = True, pid: Optional[int] = None) -> None:
    """검색창에 클립보드 붙여넣기."""
    if open_search:
        fill_kakaotalk_search(query, pid=pid)
    else:
        paste_search_query(query)


def paste_text(text: str) -> None:
    """클립보드 + Cmd+V (KakaoTalk 포커스)."""
    paste_search_query(text)


def clear_field() -> None:
    """Cmd+A → Delete."""
    press_shortcut(0, flags=kCGEventFlagMaskCommand)  # a
    press_shortcut(51)  # backspace
    time.sleep(0.1)


def focus_element(element: Any, *, click: bool = True) -> None:
    """입력창 포커스. AXValue 직접 설정 시 클릭 생략 가능."""
    try:
        AXUIElementSetAttributeValue(element, "AXFocused", True)
    except Exception:
        pass
    if not click:
        return
    center = element_center(element)
    if center:
        click_at(center[0], center[1])
        time.sleep(0.1)


def clear_search_field(element: Any) -> None:
    """검색창 초기화 — AXValue만 사용 (키보드 불필요)."""
    AXUIElementSetAttributeValue(element, "AXValue", "")
    time.sleep(0.05)


def clear_text_field(element: Any) -> None:
    """AXValue 초기화 후 키보드로 잔여 텍스트 삭제."""
    AXUIElementSetAttributeValue(element, "AXValue", "")
    time.sleep(0.15)
    if not get_value(element):
        return

    focus_element(element)
    center = element_center(element)
    if center:
        click_at(center[0], center[1], clicks=3)
        time.sleep(0.1)
    clear_field()
    time.sleep(0.15)
    if get_value(element):
        AXUIElementSetAttributeValue(element, "AXValue", "")
        time.sleep(0.1)


def fill_text_field(element: Any, value: str, *, force_keyboard: bool = False) -> str:
    """
    텍스트 필드에 값 입력.
    force_keyboard=True면 AXValue 직접 설정을 건너뛰고 클릭+붙여넣기만 사용.
    """
    if not force_keyboard:
        focus_element(element)
        err = AXUIElementSetAttributeValue(element, "AXValue", value)
        time.sleep(0.25)
        current = get_value(element)
        if err == kAXErrorSuccess and current and (value in current or current in value):
            return current

    focus_element(element)
    clear_text_field(element)
    paste_text(value)
    time.sleep(0.4)
    current = get_value(element)

    if not current or (value not in current and current not in value):
        focus_element(element)
        clear_text_field(element)
        type_text(value, delay=0.03)
        time.sleep(0.4)
        current = get_value(element)

    return current


def set_value(element: Any, value: str) -> None:
    fill_text_field(element, value)


def find_search_field_node(root: Any, *, max_depth: int = 8) -> Optional[AXNode]:
    element = find_element(
        root,
        role="AXTextField",
        identifier="_SC_SEARCH_FIELD",
        max_depth=max_depth,
    )
    if element:
        return read_node(element)
    return None


def is_search_panel_open(root: Any) -> bool:
    """돋보기 토글로 열린 하단 검색 입력창이 보이는지 확인."""
    field = find_search_field_node(root, max_depth=8)
    return bool(field and is_element_visible(field.element))


def click_search_button(root: Any, *, button: Optional[Any] = None) -> None:
    target = button
    if target is None:
        target = find_element(root, role="AXButton", description="검색", max_depth=8)
    if not target:
        raise AccessibilityError("상단 검색 버튼을 찾지 못했습니다.")
    center = element_center(target)
    if not center:
        raise AccessibilityError("검색 버튼 좌표를 찾지 못했습니다.")
    click_at(center[0], center[1])


def open_search_panel(
    root: Any,
    pid: int,
    *,
    timeout_sec: float = 2.0,
    interval_sec: float = 0.1,
) -> Any:
    """검색 입력창 요소를 반환한다."""
    ui = get_search_ui(root, pid)
    if ui.search_field:
        return ui.search_field

    click_search_button(root, button=ui.search_button)
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        time.sleep(interval_sec)
        ui = get_search_ui(root, pid, refresh=True)
        if ui.search_field:
            time.sleep(0.15)
            return ui.search_field

    raise AccessibilityError("검색 입력창을 찾지 못했습니다.")


def find_clickable_ancestor(element: Any, *, prefer_roles: Optional[Sequence[str]] = None) -> Any:
    roles = prefer_roles or ("AXRow", "AXCell", "AXButton", "AXMenuItem", "AXLink")
    current = element
    fallback = element
    for _ in range(10):
        parent = _ax_get(current, "AXParent")
        if not parent:
            break
        node = read_node(parent)
        if node.role in roles:
            return parent
        if node.role in CLICKABLE_ROLES or element_center(parent):
            fallback = parent
        current = parent
    return fallback


def press(element: Any) -> None:
    err = AXUIElementPerformAction(element, kAXPressAction)
    if err == kAXErrorSuccess:
        return
    actions = get_actions(element)
    if "AXPress" in actions:
        AXUIElementPerformAction(element, "AXPress")
        return
    raise AccessibilityError(f"클릭 실패 (AXPress). 사용 가능한 액션: {actions}")


def click(element: Any) -> str:
    """AXPress 우선, 실패 시 요소 중심 좌표로 마우스 클릭."""
    try:
        press(element)
        return "axpress"
    except AccessibilityError:
        target = find_clickable_ancestor(element)
        try:
            press(target)
            return "axpress-ancestor"
        except AccessibilityError:
            center = element_center(target)
            if not center:
                raise AccessibilityError("클릭 좌표를 계산할 수 없습니다.")
            click_at(center[0], center[1])
            return f"mouse@{center[0]:.0f},{center[1]:.0f}"


def scroll_down(element: Any) -> bool:
    for action in ("AXScrollDownByPage", "AXScrollDown", "AXPageDown"):
        if action in get_actions(element):
            AXUIElementPerformAction(element, action)
            return True
    return False


def find_scroll_container(root: Any, near: Optional[AXNode] = None) -> Optional[AXNode]:
    if near:
        current = near.element
        for _ in range(12):
            parent = _ax_get(current, "AXParent")
            if not parent:
                break
            node = read_node(parent)
            if node.role in SCROLL_ROLES:
                return node
            current = parent

    for node in iter_tree(root, max_depth=15):
        if node.role in SCROLL_ROLES:
            return node
    return None


def collect_text_nodes(root: Any, *, min_length: int = 2) -> List[str]:
    texts: List[str] = []
    seen = set()
    for node in iter_tree(root, max_depth=25):
        chunks: Iterable[str] = []
        if node.role in TEXT_ROLES:
            chunks = [node.value, node.title, node.description]
        else:
            chunks = [node.value] if node.value else []

        for chunk in chunks:
            text = chunk.strip()
            if len(text) < min_length:
                continue
            if text in seen:
                continue
            seen.add(text)
            texts.append(text)
    return texts


def list_attribute_names(element: Any) -> List[str]:
    err, names = AXUIElementCopyAttributeNames(element, None)
    if err != kAXErrorSuccess or not names:
        return []
    return [_ax_str(n) for n in names]


def get_mouse_pos() -> tuple[float, float]:
    """현재 마우스 커서 화면 좌표."""
    point = CGEventGetLocation(CGEventCreate(None))
    return float(point.x), float(point.y)
