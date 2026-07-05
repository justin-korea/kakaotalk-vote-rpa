#!/usr/bin/env python3
"""방 찾기 테스트 — 목록 직접 읽기 우선, 없을 때만 검색."""

from __future__ import annotations

import argparse
import time

from kakaotalk_rpa.ax import find_kakaotalk_pid
from kakaotalk_rpa.room_finder import STRATEGY_TIMEOUT_SEC, find_room


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("query", help="방 이름")
    p.add_argument("--timeout", type=float, default=STRATEGY_TIMEOUT_SEC)
    args = p.parse_args()

    pid = find_kakaotalk_pid()
    t0 = time.perf_counter()
    try:
        found = find_room(pid, args.query, timeout_per_strategy=args.timeout)
    except Exception as exc:
        print(f"실패 ({time.perf_counter()-t0:.1f}s): {exc}")
        return 1

    total = time.perf_counter() - t0
    print(f"성공: {found.matched_label!r}")
    print(f"방식: {found.method_label}")
    print(f"전략 소요: {found.elapsed_sec:.2f}s | 전체: {total:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
