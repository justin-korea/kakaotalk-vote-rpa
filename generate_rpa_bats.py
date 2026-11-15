#!/usr/bin/env python3
"""deploy 폴더 등에 rpa{투표고유번호}.bat 런처를 만든다 (--roomlist 번호 = 파일명).

각 bat은 KakaoVoteExtractor.exe {번호} --manual 을 실행한다.
방 목록은 target_dir/config.yaml 기준으로 서버에서 rooms.json을 갱신한 뒤 사용한다.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from kakaotalk_rpa.room_registry import RoomRegistry, RoomRegistryLoadError

_RPA_BAT_NAME = re.compile(r"^rpa\d+\.bat$", re.IGNORECASE)

_BAT_TEMPLATE = """@echo off
REM Vote ID {vote_id} (--roomlist number), manual mode
cd /d "%~dp0"
if not exist "KakaoVoteExtractor.exe" (
    echo [ERROR] KakaoVoteExtractor.exe not found in this folder.
    exit /b 1
)
"KakaoVoteExtractor.exe" {vote_id} --manual
exit /b %ERRORLEVEL%
"""


def _vote_ids_from_entries(
    entries: list[tuple[int, int, object, object | None]],
) -> list[int]:
    return [room_seq * 10 + vote_seq for room_seq, vote_seq, _, _ in entries]


def _remove_old_rpa_bats(out_dir: Path) -> int:
    removed = 0
    for path in out_dir.iterdir():
        if path.is_file() and _RPA_BAT_NAME.match(path.name):
            path.unlink()
            removed += 1
    return removed


def write_rpa_bats(out_dir: Path, vote_ids: list[int]) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for vote_id in vote_ids:
        path = out_dir / f"rpa{vote_id}.bat"
        path.write_text(_BAT_TEMPLATE.format(vote_id=vote_id), encoding="ascii")
        written.append(path)
    return written


def load_registry_for_deploy(
    target_dir: Path, *, fallback_registry: Path | None = None
) -> RoomRegistry:
    """target_dir에서 config.yaml·rooms.json 기준으로 방 목록을 준비한다."""
    registry_path = target_dir / "rooms.json"
    try:
        return RoomRegistry.load_authorized(registry_path)
    except RoomRegistryLoadError:
        if fallback_registry and fallback_registry.exists():
            print(
                f"[경고] 서버 방 목록 실패 — 템플릿 {fallback_registry} 로 bat만 생성합니다.",
                file=sys.stderr,
            )
            return RoomRegistry.load(fallback_registry)
        raise


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="rpa{투표고유번호}.bat 런처 일괄 생성")
    p.add_argument(
        "target_dir",
        type=Path,
        help="KakaoVoteExtractor.exe 와 config.yaml 이 있는 배포 폴더 (예: deploy\\curationj)",
    )
    p.add_argument(
        "--fallback-registry",
        type=Path,
        default=Path("rooms.json"),
        help="서버 실패 시 참고할 rooms.json (기본: 프로젝트 루트 rooms.json)",
    )
    p.add_argument(
        "--local-only",
        action="store_true",
        help="서버 호출 없이 target_dir/rooms.json 또는 fallback 만 사용",
    )
    args = p.parse_args(argv)

    target_dir = args.target_dir.resolve()
    if not target_dir.is_dir():
        print(f"[ERROR] 폴더가 없습니다: {target_dir}", file=sys.stderr)
        return 1

    fallback = args.fallback_registry
    if fallback and not fallback.is_absolute():
        fallback = (Path(__file__).resolve().parent / fallback).resolve()

    os.chdir(target_dir)

    try:
        if args.local_only:
            reg_path = target_dir / "rooms.json"
            if not reg_path.exists():
                if not fallback or not fallback.exists():
                    print("[ERROR] rooms.json 이 없습니다. 한 번 exe를 실행하거나 서버 동기화 후 다시 시도하세요.", file=sys.stderr)
                    return 1
                registry = RoomRegistry.load(fallback)
            else:
                registry = RoomRegistry.load(reg_path)
        else:
            registry = load_registry_for_deploy(target_dir, fallback_registry=fallback)
    except RoomRegistryLoadError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not registry.rooms:
        print("[ERROR] 등록된 방이 없어 bat을 만들 수 없습니다.", file=sys.stderr)
        return 1

    from extract_votes import _room_list_entries

    entries = _room_list_entries(registry)
    vote_ids = _vote_ids_from_entries(entries)
    if not vote_ids:
        print("[ERROR] 투표 항목이 없습니다.", file=sys.stderr)
        return 1

    removed = _remove_old_rpa_bats(target_dir)
    written = write_rpa_bats(target_dir, vote_ids)
    print(f"[안내] {target_dir} — rpa*.bat {len(written)}개 생성 (이전 {removed}개 삭제)")
    for path in written:
        print(f"  - {path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
