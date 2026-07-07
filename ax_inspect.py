#!/usr/bin/env python3
"""Accessibility Inspector 대체 — 카카오톡 접근성 트리 덤프."""

from __future__ import annotations

import argparse
import sys

from kakaotalk_rpa.ax import (
    AccessibilityError,
    activate_app,
    app_root,
    dump_tree,
    find_all,
    find_kakaotalk_pid,
    list_attribute_names,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="카카오톡 접근성 트리를 Inspector처럼 출력합니다 (macOS AX / Windows UIA).",
    )
    parser.add_argument(
        "--app-name",
        default="KakaoTalk",
        help="실행 중인 앱 이름 (기본: KakaoTalk)",
    )
    parser.add_argument(
        "--depth",
        type=int,
        default=8,
        help="탐색 최대 깊이 (기본: 8)",
    )
    parser.add_argument(
        "--filter",
        help="role/title/value/description에 포함된 문자열로 필터",
    )
    parser.add_argument(
        "--attrs",
        action="store_true",
        help="루트 요소의 접근성 속성 이름 목록도 출력",
    )
    parser.add_argument(
        "--no-activate",
        action="store_true",
        help="카카오톡 창을 앞으로 가져오지 않음",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        pid = find_kakaotalk_pid(args.app_name)
    except AccessibilityError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1

    if not args.no_activate:
        activate_app(pid)

    root = app_root(pid)
    print(f"KakaoTalk PID: {pid}\n")

    if args.attrs:
        names = list_attribute_names(root)
        print("루트 속성:", ", ".join(names) or "(없음)")
        print()

    output = dump_tree(root, max_depth=args.depth, filter_text=args.filter)
    if not output:
        print(
            "표시할 요소가 없습니다. --depth 를 늘리거나 --filter 를 제거해 보세요.",
            file=sys.stderr,
        )
        return 2

    print(output)

    if args.filter:
        print(f"\n--- 필터 '{args.filter}' 일치 요약 ---")
        matches = find_all(root, title_contains=args.filter, max_depth=args.depth)
        if not matches:
            matches = find_all(root, value_contains=args.filter, max_depth=args.depth)
        for node in matches[:20]:
            print("  " + node.summary())
        if len(matches) > 20:
            print(f"  ... 외 {len(matches) - 20}개")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
