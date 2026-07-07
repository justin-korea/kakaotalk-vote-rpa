#!/usr/bin/env python3
"""Windows 카카오톡 UI 프로브 — UTF-8 파일로 출력."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kakaotalk_rpa.ax import (  # noqa: E402
    activate_app,
    app_root,
    collect_text_nodes,
    dump_tree,
    find_kakaotalk_pid,
    iter_static_text_values,
    iter_tree,
)
from kakaotalk_rpa.room_finder import list_visible_rooms  # noqa: E402


def main() -> int:
    out = ROOT / "probe_ui_result.txt"
    lines: list[str] = []

    pid = find_kakaotalk_pid()
    lines.append(f"PID: {pid}")
    activate_app(pid)
    root = app_root(pid)

    lines.append("\n=== iter_static_text_values (depth 15) ===")
    for _, val in iter_static_text_values(root, max_depth=15):
        lines.append(repr(val))

    lines.append("\n=== collect_text_nodes ===")
    for t in collect_text_nodes(root, min_length=2):
        lines.append(repr(t))

    lines.append("\n=== iter_tree roles (depth 12, non-empty title/value) ===")
    for node in iter_tree(root, max_depth=12):
        if node.title or node.value:
            if node.title != node.value or len(node.title) < 80:
                lines.append(f"{'  '*node.depth}[{node.role}] t={node.title!r} v={node.value!r}")

    lines.append("\n=== dump_tree filter 블로그 ===")
    lines.append(dump_tree(root, max_depth=12, filter_text="블로그") or "(empty)")

    lines.append("\n=== list_visible_rooms ===")
    try:
        rooms = list_visible_rooms(pid)
        for r in rooms:
            lines.append(repr(r))
    except Exception as exc:
        lines.append(f"ERROR: {exc}")

    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
