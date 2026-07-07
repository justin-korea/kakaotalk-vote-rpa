#!/usr/bin/env python3
"""Win32 / UIA 심층 프로브."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uiautomation as auto
import win32gui
import win32process
from kakaotalk_rpa.ax import find_kakaotalk_pid, app_root, _ax_get, read_node

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


def get_window_text_w(hwnd: int) -> str:
    length = win32gui.SendMessage(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    buf = ctypes.create_unicode_buffer(length + 1)
    win32gui.SendMessage(hwnd, WM_GETTEXT, length + 1, buf)
    return buf.value.strip()


def main() -> int:
    lines: list[str] = []
    pid = find_kakaotalk_pid()
    lines.append(f"pid={pid}")

    hwnds: list[int] = []

    def enum_top(hwnd: int, _: object) -> bool:
        _, p = win32process.GetWindowThreadProcessId(hwnd)
        if p == pid and win32gui.IsWindowVisible(hwnd):
            hwnds.append(hwnd)
        return True

    win32gui.EnumWindows(enum_top, None)
    lines.append(f"visible hwnds: {len(hwnds)}")

    eva_texts: list[tuple[str, str, int]] = []

    def walk(hwnd: int, depth: int = 0) -> None:
        if depth > 14:
            return
        cls = win32gui.GetClassName(hwnd) or ""
        text = get_window_text_w(hwnd)
        if text and len(text) >= 2:
            eva_texts.append((cls, text, hwnd))
        def cb(child: int, _: object) -> bool:
            walk(child, depth + 1)
            return True
        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    for h in hwnds:
        walk(h)

    # dedupe
    seen: set[str] = set()
    lines.append("\n=== Win32 texts (cls, text) ===")
    for cls, text, hwnd in eva_texts:
        if text in seen:
            continue
        seen.add(text)
        if any(k in text for k in ("블로그", "공감", "클립", "카카오", "Chat", "EVA")) or cls.startswith("EVA"):
            lines.append(f"{cls!r} hwnd={hwnd} => {text!r}")

    lines.append(f"\nunique win32 texts: {len(seen)}")

    root = app_root(pid)
    lines.append("\n=== UIA Walk from ChatRoomListCtrl ===")
    target = None

    def find_chat_ctrl(el: auto.Control, depth: int = 0) -> None:
        nonlocal target
        if depth > 15:
            return
        name = (el.Name or "")
        aid = (el.AutomationId or "")
        if "ChatRoomListCtrl" in name or aid == "1003":
            target = el
            return
        for ch in el.GetChildren():
            find_chat_ctrl(ch, depth + 1)

    find_chat_ctrl(root)
    if target:
        lines.append(f"found ChatRoomListCtrl: {target.Name!r} aid={target.AutomationId!r}")
        for i, ch in enumerate(target.GetChildren()[:30]):
            node = read_node(ch, 0)
            lines.append(
                f"  child[{i}] role={node.role} title={node.title!r} value={node.value!r} id={node.identifier!r}"
            )
            try:
                leg = ch.GetLegacyIAccessiblePattern()
                if leg:
                    lines.append(f"    legacy name={leg.Name!r} value={leg.Value!r}")
            except Exception as exc:
                lines.append(f"    legacy err={exc}")
            for j, gc in enumerate(ch.GetChildren()[:8]):
                gn = read_node(gc, 1)
                lines.append(
                    f"    gc[{j}] role={gn.role} t={gn.title!r} v={gn.value!r}"
                )
    else:
        lines.append("ChatRoomListCtrl not found")

    # Ctrl+F search test
    lines.append("\n=== Search UI locate ===")
    from kakaotalk_rpa.ax import locate_search_ui, activate_app, open_kakaotalk_search

    activate_app(pid)
    open_kakaotalk_search()
    import time

    time.sleep(0.5)
    ui = locate_search_ui(app_root(pid), max_depth=12)
    lines.append(f"search_field={ui.search_field is not None}")
    lines.append(f"search_button={ui.search_button is not None}")
    lines.append(f"results_table={ui.results_table is not None}")

    out = ROOT / "probe_ui_deep.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
