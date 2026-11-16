"""Windows UI Automation / Win32 하이브리드 백엔드."""

from __future__ import annotations

import ctypes
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, List, Optional, Sequence, Union

from kakaotalk_rpa.platform.base import (
    AXNode,
    AccessibilityError,
    CLICKABLE_ROLES,
    SCROLL_ROLES,
    TEXT_ROLES,
    SearchUIElements,
)
from kakaotalk_rpa.platform.keys import MOD_CTRL

try:
    import uiautomation as auto
except ImportError as exc:
    raise AccessibilityError(
        "Windows RPA에 uiautomation 이 필요합니다: pip install -r requirements-win.txt"
    ) from exc

# Win32 mouse_event flags
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_WHEEL = 0x0800
_WHEEL_DELTA = 120
_KEYEVENTF_KEYUP = 0x0002
_VK_A = 0x41
_VK_BACK = 0x08
_VK_CONTROL = 0x11

_user32 = ctypes.windll.user32  # type: ignore[attr-defined]

_CONTROL_TYPE_TO_AX: dict[Any, str] = {
    auto.ControlType.TextControl: "AXStaticText",
    auto.ControlType.EditControl: "AXTextField",
    auto.ControlType.DocumentControl: "AXTextArea",
    auto.ControlType.ButtonControl: "AXButton",
    auto.ControlType.WindowControl: "AXWindow",
    auto.ControlType.TableControl: "AXTable",
    auto.ControlType.ListControl: "AXList",
    auto.ControlType.ListItemControl: "AXRow",
    auto.ControlType.DataItemControl: "AXCell",
    auto.ControlType.HyperlinkControl: "AXLink",
    auto.ControlType.TabItemControl: "AXTab",
    auto.ControlType.MenuItemControl: "AXMenuItem",
    auto.ControlType.ScrollBarControl: "AXScrollBar",
    auto.ControlType.PaneControl: "AXScrollArea",
    auto.ControlType.GroupControl: "AXGroup",
    auto.ControlType.ComboBoxControl: "AXComboBox",
    auto.ControlType.CheckBoxControl: "AXCheckBox",
    auto.ControlType.RadioButtonControl: "AXRadioButton",
}

_TEXT_CONTROL_TYPES = frozenset(
    {
        auto.ControlType.TextControl,
        auto.ControlType.EditControl,
        auto.ControlType.DocumentControl,
        auto.ControlType.HyperlinkControl,
    }
)


@dataclass
class HwndElement:
    """UIA가 비어 있을 때 Win32 HWND 래퍼."""

    hwnd: int
    _label: str = ""
    _role: str = "AXStaticText"
    _automation_id: str = ""
    _value: str = ""
    _parent: Optional[Any] = None


def _is_hwnd_element(element: Any) -> bool:
    return isinstance(element, HwndElement)


def _is_uia_control(element: Any) -> bool:
    return hasattr(element, "ControlType") and hasattr(element, "BoundingRectangle")


def _hwnd_text(hwnd: int) -> str:
    try:
        import win32gui

        return (win32gui.GetWindowText(hwnd) or "").strip()
    except Exception:
        return ""


def _enum_process_hwnds(pid: int) -> List[int]:
    try:
        import win32gui
        import win32process
    except ImportError as exc:
        raise AccessibilityError("pywin32 필요") from exc

    found: List[int] = []

    def _callback(hwnd: int, _: Any) -> bool:
        if not win32gui.IsWindowVisible(hwnd):
            return True
        _, win_pid = win32process.GetWindowThreadProcessId(hwnd)
        if win_pid == pid:
            found.append(hwnd)
        return True

    win32gui.EnumWindows(_callback, None)
    return found


def _element_hwnd(element: Any) -> Optional[int]:
    if _is_hwnd_element(element):
        return element.hwnd
    if not _is_uia_control(element):
        return None
    try:
        handle = element.NativeWindowHandle
        if handle:
            return int(handle)
    except Exception:
        pass
    return None


def _hwnd_rect(hwnd: int) -> Optional[tuple[float, float, float, float]]:
    try:
        import win32gui

        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        width = float(right - left)
        height = float(bottom - top)
        if width <= 0 or height <= 0:
            return None
        return float(left), float(top), width, height
    except Exception:
        return None


def _enum_hwnd_children(
    hwnd: int,
    *,
    parent: Optional[Any] = None,
    max_depth: int = 8,
    depth: int = 0,
) -> List[Any]:
    if depth >= max_depth:
        return []
    try:
        import win32gui
    except ImportError:
        return []

    children: List[Any] = []

    def _callback(child_hwnd: int, _: Any) -> bool:
        label = _hwnd_text(child_hwnd)
        cls = ""
        try:
            cls = win32gui.GetClassName(child_hwnd) or ""
        except Exception:
            pass
        role = "AXStaticText"
        if cls in ("Edit", "RICHEDIT50W"):
            role = "AXTextField"
        elif "Button" in cls:
            role = "AXButton"
        children.append(
            HwndElement(
                hwnd=child_hwnd,
                _label=label,
                _role=role,
                _value=label,
                _parent=parent or HwndElement(hwnd=hwnd, _role="AXWindow"),
            )
        )
        return True

    try:
        win32gui.EnumChildWindows(hwnd, _callback, None)
    except Exception:
        pass
    return children


def _uia_role(element: Any) -> str:
    if _is_hwnd_element(element):
        return element._role
    try:
        return _CONTROL_TYPE_TO_AX.get(element.ControlType, "AXUnknown")
    except Exception:
        return "AXUnknown"


def _uia_title(element: Any) -> str:
    if _is_hwnd_element(element):
        return element._label
    try:
        return (element.Name or "").strip()
    except Exception:
        return ""


def _uia_value(element: Any) -> str:
    if _is_hwnd_element(element):
        return element._value or element._label
    try:
        pattern = element.GetValuePattern()
        if pattern:
            val = pattern.Value
            if val:
                return str(val).strip()
    except Exception:
        pass
    try:
        legacy = element.GetLegacyIAccessiblePattern()
        if legacy and legacy.Value:
            return str(legacy.Value).strip()
    except Exception:
        pass
    return _uia_title(element)


def _uia_description(element: Any) -> str:
    if _is_hwnd_element(element):
        return ""
    try:
        return (element.HelpText or element.LocalizedControlType or "").strip()
    except Exception:
        return ""


def _uia_identifier(element: Any) -> str:
    if _is_hwnd_element(element):
        return element._automation_id
    try:
        return (element.AutomationId or "").strip()
    except Exception:
        return ""


def _uia_parent(element: Any) -> Optional[Any]:
    if _is_hwnd_element(element):
        return element._parent
    try:
        parent = element.GetParentControl()
        return parent
    except Exception:
        return None


def _get_children(element: Any, *, max_depth: int = 1) -> List[Any]:
    if _is_hwnd_element(element):
        return _enum_hwnd_children(element.hwnd, parent=element, max_depth=max_depth)
    children: List[Any] = []
    if _is_uia_control(element):
        try:
            children = list(element.GetChildren() or [])
        except Exception:
            children = []
    if children:
        return children
    hwnd = _element_hwnd(element)
    if hwnd:
        return _enum_hwnd_children(hwnd, parent=element, max_depth=max_depth)
    return []


def _position_str(element: Any) -> Optional[str]:
    if _is_hwnd_element(element):
        rect = _hwnd_rect(element.hwnd)
        if rect:
            return f"x:{rect[0]} y:{rect[1]}"
        return None
    try:
        rect = element.BoundingRectangle
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        return f"x:{rect.left} y:{rect.top}"
    except Exception:
        hwnd = _element_hwnd(element)
        if hwnd:
            rect = _hwnd_rect(hwnd)
            if rect:
                return f"x:{rect[0]} y:{rect[1]}"
    return None


def _size_str(element: Any) -> Optional[str]:
    if _is_hwnd_element(element):
        rect = _hwnd_rect(element.hwnd)
        if rect:
            return f"w:{rect[2]} h:{rect[3]}"
        return None
    try:
        rect = element.BoundingRectangle
        if rect.width() <= 0 or rect.height() <= 0:
            return None
        return f"w:{rect.width()} h:{rect.height()}"
    except Exception:
        hwnd = _element_hwnd(element)
        if hwnd:
            rect = _hwnd_rect(hwnd)
            if rect:
                return f"w:{rect[2]} h:{rect[3]}"
    return None


def _ax_get(element: Any, attr: str) -> Any:
    if attr == "AXChildren":
        return _get_children(element, max_depth=12)
    if attr == "AXRole":
        return _uia_role(element)
    if attr == "AXTitle":
        return _uia_title(element)
    if attr == "AXValue":
        return _uia_value(element)
    if attr == "AXDescription":
        return _uia_description(element)
    if attr == "AXIdentifier":
        return _uia_identifier(element)
    if attr == "AXPosition":
        return _position_str(element)
    if attr == "AXSize":
        return _size_str(element)
    if attr == "AXParent":
        return _uia_parent(element)
    if attr == "AXSelected":
        try:
            if _is_uia_control(element):
                return bool(element.GetSelectionItemPattern())
        except Exception:
            pass
        return False
    if attr == "AXURL":
        val = _uia_value(element)
        if val.startswith("http"):
            return val
        return ""
    if attr == "AXActions":
        actions: List[str] = []
        if _is_uia_control(element):
            try:
                if element.GetInvokePattern():
                    actions.append("AXPress")
            except Exception:
                pass
            try:
                if element.GetScrollPattern():
                    actions.extend(["AXScrollDown", "AXScrollDownByPage"])
            except Exception:
                pass
        if element_center(element):
            actions.append("AXClick")
        return actions
    if attr == "AXFocused":
        return False
    return None


def _ax_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _read_role(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXRole"))


def _read_identifier(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXIdentifier"))


def _read_description(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXDescription"))


def _read_value(element: Any) -> str:
    return _ax_str(_ax_get(element, "AXValue"))


def find_kakaotalk_pid(app_name: str = "KakaoTalk") -> int:
    try:
        import win32gui
        import win32process
    except ImportError as exc:
        raise AccessibilityError(
            "Windows RPA에 pywin32 가 필요합니다: pip install -r requirements-win.txt"
        ) from exc

    for title in ("카카오톡", app_name, "KakaoTalk"):
        hwnd = win32gui.FindWindow(None, title)
        if hwnd:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return int(pid)

    names = {app_name, "카카오톡", "KakaoTalk"}
    found_pid: Optional[int] = None

    def _callback(hwnd: int, _: Any) -> bool:
        nonlocal found_pid
        if not win32gui.IsWindowVisible(hwnd):
            return True
        if _hwnd_text(hwnd) in names:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            found_pid = int(pid)
            return False
        return True

    win32gui.EnumWindows(_callback, None)
    if found_pid is not None:
        return found_pid

    raise AccessibilityError(
        f"'{app_name}' 앱이 실행 중이 아닙니다. 카카오톡을 먼저 실행하세요."
    )


# 흔한 설치 경로 — Chrome 실행 파일을 찾는 link_resolver._find_browser_exe와
# 같은 패턴(고정 경로 → App Paths 레지스트리 순).
_KAKAOTALK_EXE_CANDIDATES = (
    r"%LOCALAPPDATA%\Kakao\KakaoTalk\KakaoTalk.exe",
    r"C:\Program Files (x86)\Kakao\KakaoTalk\KakaoTalk.exe",
    r"C:\Program Files\Kakao\KakaoTalk\KakaoTalk.exe",
)


def _find_kakaotalk_exe() -> Optional[str]:
    import os

    for path in _KAKAOTALK_EXE_CANDIDATES:
        expanded = os.path.expandvars(path)
        if os.path.isfile(expanded):
            return expanded
    try:
        import winreg

        key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\KakaoTalk.exe"
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, key_path) as key:
                    value, _ = winreg.QueryValueEx(key, None)
                    if value and os.path.isfile(value):
                        return value
            except OSError:
                continue
    except Exception:
        pass
    return None


def restart_kakaotalk(*, wait_sec: float = 25.0) -> int:
    """
    카카오톡이 응답하지 않을 때(2026-07-07 사용자 요청 — PID/UI 루트를 계속
    못 찾는 상황이 반복되면 자동으로 재시작) 강제 종료 후 다시 실행하고, 뜬
    뒤의 새 PID를 반환한다.

    실행 파일을 못 찾거나 재시작 후에도 창이 안 뜨면 AccessibilityError.
    """
    import subprocess

    exe = _find_kakaotalk_exe()
    if not exe:
        raise AccessibilityError(
            "카카오톡 실행 파일을 찾지 못해 자동 재시작할 수 없습니다 — 직접 실행해 주세요."
        )

    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "KakaoTalk.exe"],
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass
    time.sleep(2.0)

    subprocess.Popen([exe], shell=False)

    deadline = time.time() + wait_sec
    while time.time() < deadline:
        try:
            return find_kakaotalk_pid()
        except AccessibilityError:
            time.sleep(1.0)
    raise AccessibilityError("카카오톡을 재시작했지만 창을 찾지 못했습니다.")


def activate_app(pid: int) -> None:
    try:
        import win32gui
        import win32process
    except ImportError as exc:
        raise AccessibilityError("pywin32 필요") from exc

    hwnds = _enum_process_hwnds(pid)
    if not hwnds:
        raise AccessibilityError(f"PID {pid} 창을 찾지 못했습니다.")

    hwnd = hwnds[0]
    for h in hwnds:
        if _hwnd_text(h) == "카카오톡":
            hwnd = h
            break

    win32gui.ShowWindow(hwnd, 9)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.15)
    _ensure_foreground(hwnd)


def _ensure_foreground(hwnd: int) -> bool:
    """
    hwnd가 실제로 맨 앞(키 입력을 받는) 창이 됐는지 확인하고, 아니면 더 강한
    방법으로 다시 시도한다.

    SetForegroundWindow는 우리 프로세스가 앞에 있지 않으면 Windows가 조용히
    거부한다. 그 상태로 Ctrl+F·붙여넣기를 보내면 메인 창이 아니라 그때 앞에
    있던 다른 대화창으로 들어가, 방 검색이 전부 실패한다(2026-11-16 실사용
    로그 — 다른 대화창이 열려 있던 실행에서 7개 방이 모두 "채팅방을 찾지
    못했습니다"로 끝남, 포커스는 내내 그 대화창에 있었음).
    """
    import win32api
    import win32gui
    import win32process

    def is_fg() -> bool:
        try:
            return win32gui.GetForegroundWindow() == hwnd
        except Exception:
            return False

    if is_fg():
        return True

    # 1) 지금 앞에 있는 창의 스레드에 우리 스레드를 붙이면 전환 권한이 생긴다.
    try:
        fg = win32gui.GetForegroundWindow()
        fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        cur_tid = win32api.GetCurrentThreadId()
        if fg_tid and fg_tid != cur_tid:
            _user32.AttachThreadInput(cur_tid, fg_tid, True)
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            finally:
                _user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass
    time.sleep(0.1)
    if is_fg():
        return True

    # 2) Alt 키를 한 번 눌렀다 떼면 전환 잠금이 풀린다.
    try:
        _user32.keybd_event(0x12, 0, 0, 0)
        _user32.keybd_event(0x12, 0, 0x0002, 0)
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.1)
    return is_fg()


def app_root(pid: int) -> Any:
    windows: List[Any] = []
    try:
        desktop = auto.GetRootControl()
        for win in desktop.GetChildren():
            try:
                if win.ProcessId == pid and win.ControlType == auto.ControlType.WindowControl:
                    windows.append(win)
            except Exception:
                continue
    except Exception:
        windows = []

    if windows:
        for w in windows:
            if (w.Name or "").strip() == "카카오톡":
                return w
        for w in windows:
            if not (w.Name or "").strip():
                return w
        return windows[0]

    hwnds = _enum_process_hwnds(pid)
    if not hwnds:
        raise AccessibilityError(
            f"PID {pid} UI 루트를 찾지 못했습니다. "
            "카카오톡 창이 보이는지 확인하세요."
        )
    hwnd = hwnds[0]
    for h in hwnds:
        if _hwnd_text(h) == "카카오톡":
            hwnd = h
            break
    return HwndElement(hwnd=hwnd, _role="AXWindow", _label=_hwnd_text(hwnd))


def read_node(element: Any, depth: int = 0) -> AXNode:
    return AXNode(
        element=element,
        role=_read_role(element),
        title=_uia_title(element),
        value=_uia_value(element),
        description=_uia_description(element),
        identifier=_uia_identifier(element),
        depth=depth,
    )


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
    point = _parse_ax_point(pos_val)
    size = _parse_ax_size(size_val)
    if not point or not size:
        return None
    return point[0] + size[0] / 2, point[1] + size[1] / 2


def element_size(element: Any) -> Optional[tuple[float, float]]:
    return _parse_ax_size(_ax_get(element, "AXSize"))


def is_element_visible(element: Any, *, min_size: float = 4.0) -> bool:
    size = element_size(element)
    if not size:
        return False
    width, height = size
    return width >= min_size and height >= min_size


def get_mouse_pos() -> tuple[float, float]:
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    pt = POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return float(pt.x), float(pt.y)


def click_at(x: float, y: float, *, clicks: int = 1) -> None:
    _user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    n = max(1, clicks)
    for i in range(n):
        _user32.mouse_event(_MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        _user32.mouse_event(_MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        if i + 1 < n:
            time.sleep(0.12)
        else:
            time.sleep(0.05)


def move_mouse(x: float, y: float) -> None:
    _user32.SetCursorPos(int(x), int(y))


def mouse_scroll_at(x: float, y: float, *, lines: int = -4, times: int = 1) -> None:
    move_mouse(x, y)
    time.sleep(0.02)
    delta = int(lines * _WHEEL_DELTA)
    for _ in range(max(1, times)):
        _user32.mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
        time.sleep(0.03)


def _key_down(vk: int) -> None:
    _user32.keybd_event(vk & 0xFF, 0, 0, 0)


def _key_up(vk: int) -> None:
    _user32.keybd_event(vk & 0xFF, 0, _KEYEVENTF_KEYUP, 0)


def press_shortcut(key_code: int, *, flags: int = 0) -> None:
    if flags & MOD_CTRL:
        _key_down(_VK_CONTROL)
    _key_down(key_code)
    time.sleep(0.03)
    _key_up(key_code)
    if flags & MOD_CTRL:
        _key_up(_VK_CONTROL)
    time.sleep(0.05)


def type_text(text: str, *, delay: float = 0.03) -> None:
    auto.SetClipboardText(text)
    time.sleep(0.05)
    auto.SendKeys("{Ctrl}v")
    time.sleep(delay)


def iter_tree(
    root: Any,
    *,
    max_depth: int = 20,
) -> Iterator[AXNode]:
    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        yield read_node(element, depth)
        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))


def iter_subtree(element: Any, *, max_depth: int = 6) -> Iterator[AXNode]:
    stack: List[tuple[Any, int]] = [(element, 0)]
    while stack:
        el, depth = stack.pop()
        yield read_node(el, depth)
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
    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        role = _read_role(element)
        if role == "AXStaticText" or (
            _is_uia_control(element) and element.ControlType in _TEXT_CONTROL_TYPES
        ):
            val = _read_value(element).strip() or _uia_title(element).strip()
            if val:
                yield element, val
        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))

    # Win32 EVA 방 이름 (열린 채팅창·일부 목록 항목)
    try:
        pid = int(find_kakaotalk_pid())
    except Exception:
        return
    from kakaotalk_rpa.platform.win.win32_ui import iter_win32_room_labels

    for hwnd, text in iter_win32_room_labels(pid):
        yield HwndElement(
            hwnd=hwnd,
            _label=text,
            _role="AXStaticText",
            _value=text,
        ), text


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


def find_element(
    root: Any,
    *,
    identifier: Optional[str] = None,
    role: Optional[str] = None,
    description: Optional[str] = None,
    max_depth: int = 8,
) -> Optional[Any]:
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
            if identifier is not None or description is not None or role is not None:
                return element

        if depth >= max_depth:
            continue
        children = _ax_get(element, "AXChildren") or []
        for child in reversed(list(children)):
            stack.append((child, depth + 1))
    return None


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


def get_value(element: Any) -> str:
    return _read_value(element)


def get_actions(element: Any) -> List[str]:
    actions = _ax_get(element, "AXActions") or []
    return [_ax_str(a) for a in actions]


def find_clickable_ancestor(
    element: Any, *, prefer_roles: Optional[Sequence[str]] = None
) -> Any:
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
    if _is_uia_control(element):
        try:
            element.Invoke()
            return
        except Exception:
            pass
        try:
            element.Click()
            return
        except Exception:
            pass
    center = element_center(element)
    if center:
        click_at(center[0], center[1])
        return
    raise AccessibilityError("클릭 실패")


def click(element: Any) -> str:
    try:
        press(element)
        return "invoke"
    except AccessibilityError:
        target = find_clickable_ancestor(element)
        center = element_center(target)
        if not center:
            raise AccessibilityError("클릭 좌표를 계산할 수 없습니다.")
        click_at(center[0], center[1])
        return f"mouse@{center[0]:.0f},{center[1]:.0f}"


def scroll_down(element: Any) -> bool:
    if _is_uia_control(element):
        try:
            pattern = element.GetScrollPattern()
            if pattern:
                pattern.Scroll(auto.ScrollAmount.SmallIncrement, auto.ScrollAmount.NoAmount)
                return True
        except Exception:
            pass
    center = element_center(element)
    if center:
        mouse_scroll_at(center[0], center[1], lines=-4, times=1)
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


def collect_text_nodes(root: Any, *, min_length: int = 2) -> List[str]:
    texts: List[str] = []
    seen: set[str] = set()
    for node in iter_tree(root, max_depth=25):
        chunks: Iterable[str]
        if node.role in TEXT_ROLES:
            chunks = [node.value, node.title, node.description]
        else:
            chunks = [node.value] if node.value else []

        for chunk in chunks:
            text = chunk.strip()
            if len(text) < min_length or text in seen:
                continue
            seen.add(text)
            texts.append(text)
    return texts


def list_attribute_names(element: Any) -> List[str]:
    return [
        "AXRole",
        "AXTitle",
        "AXValue",
        "AXDescription",
        "AXIdentifier",
        "AXPosition",
        "AXSize",
        "AXChildren",
        "AXParent",
    ]


_search_ui_cache: dict[int, SearchUIElements] = {}


def invalidate_search_ui_cache(pid: Optional[int] = None) -> None:
    if pid is None:
        _search_ui_cache.clear()
    else:
        _search_ui_cache.pop(pid, None)


def locate_search_ui(root: Any, *, max_depth: int = 8) -> SearchUIElements:
    ui = SearchUIElements()
    try:
        pid = int(find_kakaotalk_pid())
        from kakaotalk_rpa.platform.win.win32_ui import ensure_chat_tab, find_chat_filter_edit

        ensure_chat_tab(pid)
        edit = find_chat_filter_edit(pid)
        ui.search_field = HwndElement(
            hwnd=edit.hwnd,
            _role="AXTextField",
            _label="채팅방 검색",
            _value=edit.text,
            _automation_id="_SC_SEARCH_FIELD",
        )
        return ui
    except Exception:
        pass

    stack: List[tuple[Any, int]] = [(root, 0)]
    while stack:
        element, depth = stack.pop()
        el_role = _read_role(element)
        ident = _read_identifier(element)
        title = _uia_title(element)
        desc = _read_description(element)

        if ui.search_field is None and el_role == "AXTextField":
            if ident == "_SC_SEARCH_FIELD" or "검색" in title or "search" in ident.lower():
                ui.search_field = element
        elif ui.search_button is None and el_role == "AXButton":
            if desc == "검색" or title == "검색":
                ui.search_button = element
        elif ui.results_table is None and el_role == "AXTable":
            if ident == "_SC_RESULTS_TABLE" or "검색 결과" in desc:
                ui.results_table = element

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
    if ui.search_field or ui.search_button:
        _search_ui_cache[pid] = ui
    return ui


def open_kakaotalk_search() -> None:
    """채팅 탭에서 Ctrl+F (채팅방 목록 검색)."""
    pid = find_kakaotalk_pid()
    from kakaotalk_rpa.platform.win.win32_ui import open_chat_list_search

    open_chat_list_search(pid)


def paste_search_query(text: str) -> None:
    """검색창 포커스된 상태에서 붙여넣기 (Ctrl+A 없음)."""
    from kakaotalk_rpa.platform.win.win32_ui import _paste_into_focused_field

    _paste_into_focused_field(text)


def fill_kakaotalk_search(query: str, pid: Optional[int] = None) -> None:
    """
    채팅 탭 → Ctrl+F → 채팅방 검색어 입력.
    """
    if pid is None:
        pid = find_kakaotalk_pid()
    from kakaotalk_rpa.platform.win.win32_ui import fill_chat_filter

    fill_chat_filter(pid, query)


def fill_search_via_keyboard(
    query: str, *, open_search: bool = True, pid: Optional[int] = None
) -> None:
    if open_search:
        fill_kakaotalk_search(query, pid=pid)
    else:
        paste_search_query(query)


def paste_text(text: str) -> None:
    paste_search_query(text)


def clear_field() -> None:
    press_shortcut(_VK_A, flags=MOD_CTRL)
    press_shortcut(_VK_BACK)
    time.sleep(0.1)


def focus_element(element: Any, *, click: bool = True) -> None:
    if _is_uia_control(element):
        try:
            element.SetFocus()
        except Exception:
            pass
    if not click:
        return
    center = element_center(element)
    if center:
        click_at(center[0], center[1])
        time.sleep(0.1)


def clear_search_field(element: Any) -> None:
    if _is_uia_control(element):
        try:
            element.GetValuePattern().SetValue("")
            return
        except Exception:
            pass
    focus_element(element, click=True)
    clear_field()


def clear_text_field(element: Any) -> None:
    clear_search_field(element)


def fill_text_field(element: Any, value: str, *, force_keyboard: bool = False) -> str:
    if not force_keyboard and _is_uia_control(element):
        try:
            focus_element(element)
            element.GetValuePattern().SetValue(value)
            time.sleep(0.25)
            current = get_value(element)
            if current and (value in current or current in value):
                return current
        except Exception:
            pass

    focus_element(element)
    clear_text_field(element)
    paste_text(value)
    time.sleep(0.4)
    current = get_value(element)
    if not current or (value not in current and current not in value):
        type_text(value)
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
    for node in iter_tree(root, max_depth=max_depth):
        if node.role == "AXTextField" and (
            node.identifier == "_SC_SEARCH_FIELD" or "검색" in node.title
        ):
            return node
    return None


def is_search_panel_open(root: Any) -> bool:
    field = find_search_field_node(root, max_depth=8)
    return bool(field and is_element_visible(field.element))


def click_search_button(root: Any, *, button: Optional[Any] = None) -> None:
    target = button
    if target is None:
        target = find_element(root, role="AXButton", description="검색", max_depth=8)
        if target is None:
            target = find_element(root, role="AXButton", max_depth=8)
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
    ui = get_search_ui(root, pid)
    if ui.search_field:
        return ui.search_field

    try:
        click_search_button(root, button=ui.search_button)
    except AccessibilityError:
        open_kakaotalk_search()

    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        time.sleep(interval_sec)
        ui = get_search_ui(root, pid, refresh=True)
        if ui.search_field:
            time.sleep(0.15)
            return ui.search_field

    raise AccessibilityError("검색 입력창을 찾지 못했습니다.")
