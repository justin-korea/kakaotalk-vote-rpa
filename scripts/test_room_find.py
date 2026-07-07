#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kakaotalk_rpa.ax import find_kakaotalk_pid
from kakaotalk_rpa.room_finder import find_room, list_visible_rooms
from kakaotalk_rpa.room_registry import RoomRegistry


def main() -> int:
    registry = RoomRegistry.load(ROOT / "rooms.json")
    room = registry.rooms[0]
    pid = find_kakaotalk_pid()
    out: dict = {"room": room.name, "pid": pid}

    try:
        out["visible"] = list_visible_rooms(pid, timeout=3.0)
    except Exception as exc:
        out["visible_error"] = str(exc)

    try:
        found = find_room(pid, room.name, chatlist_timeout=4.0, search_timeout=6.0)
        out["found"] = {
            "method": found.method,
            "label": found.matched_label,
            "elapsed": found.elapsed_sec,
        }
    except Exception as exc:
        out["find_error"] = str(exc)

    path = ROOT / "room_find_test.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
