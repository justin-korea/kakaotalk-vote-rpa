#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import win32gui
import win32process
from kakaotalk_rpa.ax import activate_app, find_kakaotalk_pid, open_kakaotalk_search

WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


def get_text(hwnd: int) -> str:
    length = win32gui.SendMessage(hwnd, WM_GETTEXTLENGTH, 0, 0)
    if length <= 0:
        return (win32gui.GetWindowText(hwnd) or "").strip()
    buf = ctypes.create_unicode_buffer(length + 1)
    win32gui.SendMessage(hwnd, WM_GETTEXT, length + 1, buf)
    return buf.value.strip()


def all_hwnds(pid: int) -> list[tuple[int, str, str]]:
    rows: list[tuple[int, str, str]] = []

    def walk(hwnd: int) -> None:
        try:
            _, p = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if p != pid:
            return
        cls = win32gui.GetClassName(hwnd) or ""
        text = get_text(hwnd)
        rows.append((hwnd, cls, text))

        def cb(child: int, _: object) -> bool:
            walk(child)
            return True

        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except Exception:
            pass

    def enum_top(hwnd: int, _: object) -> bool:
        walk(hwnd)
        return True

    win32gui.EnumWindows(enum_top, None)
    return rows


def main() -> int:
    pid = find_kakaotalk_pid()
    lines = [f"pid={pid}"]

    lines.append("\n=== BEFORE search: Edit/RICHEDIT/Search ===")
    for hwnd, cls, text in all_hwnds(pid):
        if any(k in cls for k in ("Edit", "RICHEDIT", "Search", "Combo")) or "검색" in text:
            lines.append(f"{cls!r} hwnd={hwnd} text={text!r}")

    activate_app(pid)
    open_kakaotalk_search()
    time.sleep(0.8)

    lines.append("\n=== AFTER Ctrl+F ===")
    for hwnd, cls, text in all_hwnds(pid):
        if any(k in cls for k in ("Edit", "RICHEDIT", "Search", "Combo")) or "검색" in text:
            lines.append(f"{cls!r} hwnd={hwnd} text={text!r}")

    from kakaotalk_rpa.ax import paste_search_query, app_root, locate_search_ui, iter_static_text_values

    paste_search_query("블로그")
    time.sleep(1.0)

    lines.append("\n=== AFTER paste 블로그 ===")
    for hwnd, cls, text in all_hwnds(pid):
        if "블로그" in text or "Edit" in cls or "Search" in cls:
            lines.append(f"{cls!r} hwnd={hwnd} text={text!r}")

    ui = locate_search_ui(app_root(pid), max_depth=14)
    lines.append(f"\nlocate_search_ui field={ui.search_field} button={ui.search_button} table={ui.results_table}")

    static = [v for _, v in iter_static_text_values(app_root(pid), max_depth=14)]
    lines.append("\nstatic texts with 블로그:")
    for v in static:
        if "블로그" in v or "공감" in v:
            lines.append(repr(v))

    out = ROOT / "probe_search.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
