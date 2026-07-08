"""플랫폼별 접근성·입력 백엔드 진입점.

macOS: kakaotalk_rpa.platform.mac.ax (AXUIElement)
Windows: kakaotalk_rpa.platform.win.ax (UIA / Win32, 구현 중)

기존 `from kakaotalk_rpa.ax import ...` 호환을 유지합니다.
"""

from __future__ import annotations

from kakaotalk_rpa.platform.loader import current_platform, get_ax_module

_ax = get_ax_module()

# 공개 API — 플랫폼 모듈에서 re-export
AccessibilityError = _ax.AccessibilityError
AXNode = _ax.AXNode
SearchUIElements = _ax.SearchUIElements
TEXT_ROLES = _ax.TEXT_ROLES
CLICKABLE_ROLES = _ax.CLICKABLE_ROLES
SCROLL_ROLES = _ax.SCROLL_ROLES

find_kakaotalk_pid = _ax.find_kakaotalk_pid
# Windows 전용 — mac 백엔드엔 없으므로 안전하게 getattr(없으면 None)
restart_kakaotalk = getattr(_ax, "restart_kakaotalk", None)
activate_app = _ax.activate_app
app_root = _ax.app_root
_ax_get = _ax._ax_get
_ax_str = _ax._ax_str
_read_role = _ax._read_role
_read_identifier = _ax._read_identifier
_read_value = _ax._read_value
_read_description = getattr(_ax, "_read_description", lambda e: "")
_parse_ax_point = _ax._parse_ax_point
_parse_ax_size = _ax._parse_ax_size
element_center = _ax.element_center
element_size = _ax.element_size
is_element_visible = _ax.is_element_visible
get_mouse_pos = _ax.get_mouse_pos
click_at = _ax.click_at
move_mouse = _ax.move_mouse
mouse_scroll_at = _ax.mouse_scroll_at
type_text = _ax.type_text
press_shortcut = _ax.press_shortcut
click = _ax.click
press = _ax.press
get_value = _ax.get_value
get_actions = _ax.get_actions
find_element = _ax.find_element
find_first = _ax.find_first
find_all = _ax.find_all
find_clickable_ancestor = _ax.find_clickable_ancestor
find_scroll_container = _ax.find_scroll_container
scroll_down = _ax.scroll_down
read_node = _ax.read_node
iter_tree = _ax.iter_tree
iter_subtree = _ax.iter_subtree
iter_static_text_values = _ax.iter_static_text_values
wait_for = _ax.wait_for
dump_tree = _ax.dump_tree
collect_text_nodes = _ax.collect_text_nodes
list_attribute_names = _ax.list_attribute_names
locate_search_ui = _ax.locate_search_ui
get_search_ui = _ax.get_search_ui
invalidate_search_ui_cache = _ax.invalidate_search_ui_cache
open_kakaotalk_search = _ax.open_kakaotalk_search
paste_search_query = _ax.paste_search_query
fill_kakaotalk_search = _ax.fill_kakaotalk_search
fill_search_via_keyboard = _ax.fill_search_via_keyboard
paste_text = _ax.paste_text
clear_field = _ax.clear_field
focus_element = _ax.focus_element
clear_search_field = _ax.clear_search_field
clear_text_field = _ax.clear_text_field
fill_text_field = _ax.fill_text_field
set_value = _ax.set_value
find_search_field_node = _ax.find_search_field_node
is_search_panel_open = _ax.is_search_panel_open
click_search_button = _ax.click_search_button
open_search_panel = _ax.open_search_panel

__all__ = [
    "current_platform",
    "AccessibilityError",
    "AXNode",
    "SearchUIElements",
    "TEXT_ROLES",
    "CLICKABLE_ROLES",
    "SCROLL_ROLES",
    "find_kakaotalk_pid",
    "restart_kakaotalk",
    "activate_app",
    "app_root",
    "_ax_get",
    "_ax_str",
    "_read_role",
    "_read_identifier",
    "_read_value",
    "_read_description",
    "_parse_ax_point",
    "_parse_ax_size",
    "element_center",
    "element_size",
    "is_element_visible",
    "get_mouse_pos",
    "click_at",
    "move_mouse",
    "mouse_scroll_at",
    "type_text",
    "press_shortcut",
    "click",
    "press",
    "get_value",
    "get_actions",
    "find_element",
    "find_first",
    "find_all",
    "find_clickable_ancestor",
    "find_scroll_container",
    "scroll_down",
    "read_node",
    "iter_tree",
    "iter_subtree",
    "iter_static_text_values",
    "wait_for",
    "dump_tree",
    "collect_text_nodes",
    "list_attribute_names",
    "locate_search_ui",
    "get_search_ui",
    "invalidate_search_ui_cache",
    "open_kakaotalk_search",
    "paste_search_query",
    "fill_kakaotalk_search",
    "fill_search_via_keyboard",
    "paste_text",
    "clear_field",
    "focus_element",
    "clear_search_field",
    "clear_text_field",
    "fill_text_field",
    "set_value",
    "find_search_field_node",
    "is_search_panel_open",
    "click_search_button",
    "open_search_panel",
]
