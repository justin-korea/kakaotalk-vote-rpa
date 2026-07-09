#!/usr/bin/env python3
"""rooms.json 방 순차 진입 → 투표 URL 추출 → 날짜별 JSON 저장 (2단계)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from kakaotalk_rpa.console import ensure_utf8_stdout

ensure_utf8_stdout()

from kakaotalk_rpa.ax import AccessibilityError
from kakaotalk_rpa.blogger_cache import parse_naver_url
from kakaotalk_rpa.id_nickname_map import IdNicknameMap
from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRegistry
from kakaotalk_rpa.vote_extractor import (
    RoomExtractResult,
    VoteConfig,
    _room_progress_key,
    extract_all_rooms_manual,
    extract_all_rooms_resumable,
)

DEFAULT_OUTPUT = Path("vote_urls.json")
DEFAULT_CONFIG = Path("config.yaml")

_VOTE_DATE = re.compile(r"(\d{1,2})\s*/\s*(\d{1,2})")


def vote_date_key(vote_title: str, *, today: date | None = None) -> str:
    """투표 제목의 MM/DD → YYYY-MM-DD. 날짜 없으면 실행일."""
    today = today or date.today()
    m = _VOTE_DATE.search(vote_title or "")
    if not m:
        return today.isoformat()
    month, day = int(m.group(1)), int(m.group(2))
    year = today.year
    try:
        d = date(year, month, day)
    except ValueError:
        return today.isoformat()
    # 연말/연초: 제목 날짜가 오늘보다 두 달 이상 앞이면 작년
    if (d - today).days > 60:
        try:
            d = date(year - 1, month, day)
        except ValueError:
            return today.isoformat()
    return d.isoformat()


def group_urls_by_date(
    results: List[RoomExtractResult],
    *,
    extracted_at: str,
    today: date | None = None,
) -> Dict[str, dict]:
    """
    날짜별 URL 목록.

    - `urls`/`url_count`(하루 총계): 같은 URL은 날짜 안에서 한 번만 센다.
    - `rooms[].urls`(방별 목록): 그 방에서 실제로 화면에 있던 URL을 그대로
      전부 담는다 — 다른 방과 겹쳐도 걸러내지 않는다. 같은 블로거가 같은
      글을 여러 "포방"에 동시에 올리는 경우가 흔해서(2026-07-07 사용자
      확인 — 방마다 실제로 찾은 개수를 그대로 보고 싶다는 요청), 방별
      목록까지 하루 총계 기준으로 걸러내면 실제로 그 방에 있던 URL인데도
      "이미 다른 방에서 나왔다"는 이유로 방 목록에서 빠져버리는 문제가
      있었다.
    - `url_seqs`(카톡 댓글에 작성자가 직접 적은 순번, OCR로 읽음 —
      chat_harvest._extract_url_seq)는 표시용 번호로 쓰지 않는다(2026-07-09
      사용자 지적 — "번호가 부정확해, 인식 실패/오독인 경우도 있으니
      프로그램이 매긴 실제 순번을 그대로 써라"). 대신 방별 `urls`에는
      찾은 순서를 그대로 유지하고, `url_seqs`는 방 dict에만 실어 둬
      `write_date_url_files`가 **로그로만** 일치 여부를 확인하는 데 쓴다
      (JSON/txt에는 노출하지 않음).
    """
    by_date: Dict[str, dict] = {}
    today = today or date.today()

    for room in results:
        for vote in room.votes or []:
            title = str(vote.get("vote_title") or "")
            day = vote_date_key(title, today=today)
            urls = [u for u in (vote.get("urls") or []) if u]
            url_seqs = {
                str(k).lower(): v for k, v in (vote.get("url_seqs") or {}).items()
            }
            bucket = by_date.setdefault(
                day,
                {
                    "date": day,
                    "extracted_at": extracted_at,
                    "url_count": 0,
                    "urls": [],
                    "rooms": [],
                    "_seen": set(),
                },
            )
            seen: set = bucket["_seen"]
            for u in urls:
                key = u.lower()
                if key in seen:
                    continue
                seen.add(key)
                bucket["urls"].append(u)
            if urls:
                bucket["rooms"].append(
                    {
                        "name": room.name,
                        "vote_title": title,
                        "url_count": len(urls),
                        "urls": urls,
                        "url_seqs": {
                            u.lower(): url_seqs[u.lower()]
                            for u in urls
                            if url_seqs.get(u.lower()) is not None
                        },
                    }
                )

    for day, bucket in by_date.items():
        bucket["url_count"] = len(bucket["urls"])
        del bucket["_seen"]

    return dict(sorted(by_date.items(), key=lambda kv: kv[0], reverse=True))


def _url_nickname(url: str, id_map: "IdNicknameMap") -> Optional[str]:
    """URL의 blog_id로 사용자 보유 id-닉네임 매핑(`id_nickname_map.json`)을 조회."""
    parsed = parse_naver_url(url)
    if not parsed:
        return None
    _domain, blog_id, _post_id = parsed
    return id_map.get(blog_id)


def write_date_url_files(
    by_date: Dict[str, dict],
    output: Path,
) -> List[Path]:
    """
    날짜별 파일 저장.
    -o vote_urls.json → vote_urls/2026-07-05.json , vote_urls/2026-07-05.txt

    txt 파일은 사용자가 수작업 검수 시 대조하기 쉽도록 방(투표)마다 구획을
    나눈다(2026-07-07 사용자 요청) — 방이 시작될 때 "=== 방이름 — 투표제목
    ==="로 표시하고, 번호는 방마다 다시 1부터 매긴다(전체를 한 번에
    이어붙인 번호는 여러 방에 걸쳐 있으면 사용자가 어느 방 몇 번째인지
    대조하기 어려웠음). `id_nickname_map.json`에 있는 blog_id면 URL 뒤에
    닉네임도 함께 적는다. JSON 파일의 `urls`/`rooms`는 프로그램에서 계속
    쓰이므로 순수 URL 문자열 그대로 둔다.

    번호는 항상 프로그램이 찾은 순서대로 매긴 번호(1부터)를 쓴다 — OCR로
    읽은 카톡 댓글 순번(`url_seqs`)은 인식 자체가 안 되거나 오독(예:
    "150"을 "15O"로)일 수 있어 표시용 번호로는 못 믿는다(2026-07-09
    사용자 지적 — "번호가 부정확해, 인식 안 되거나 잘못된 경우 생성된
    실제 순번을 써라"). 대신 OCR 순번과 프로그램 번호가 다르면(또는 아예
    못 읽었으면) **로그에만** 알린다 — JSON/txt에는 노출하지 않는다.
    """
    id_map = IdNicknameMap()
    out_dir = output.with_suffix("") if output.suffix else output
    out_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for day, payload in by_date.items():
        json_path = out_dir / f"{day}.json"
        txt_path = out_dir / f"{day}.txt"
        body = {k: v for k, v in payload.items() if not k.startswith("_")}
        body["rooms"] = [
            {k: v for k, v in room.items() if k != "url_seqs"}
            for room in body.get("rooms") or []
        ]
        json_path.write_text(
            json.dumps(body, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        blocks = []
        for room in payload.get("rooms") or []:
            urls = room.get("urls") or []
            url_seqs = room.get("url_seqs") or {}
            lines = [f"=== {room.get('name')} — {room.get('vote_title')} ==="]
            mismatches: List[str] = []
            unrecognized = 0
            for i, u in enumerate(urls, start=1):
                nickname = _url_nickname(u, id_map)
                suffix = f" {nickname}" if nickname else ""
                lines.append(f"{i}. {u}{suffix}")
                seq = url_seqs.get(u.lower())
                if seq is None:
                    unrecognized += 1
                elif seq != i:
                    mismatches.append(f"{i}번({u}) 화면 순번={seq}")
            if mismatches or unrecognized:
                print(
                    f"[검수] {room.get('name')} — {room.get('vote_title')}: "
                    f"순번 불일치 {len(mismatches)}건, 미인식 {unrecognized}건"
                    f"{' — ' + '; '.join(mismatches) if mismatches else ''}"
                )
            blocks.append("\n".join(lines))
        txt_path.write_text(
            "\n\n".join(blocks) + ("\n" if blocks else ""),
            encoding="utf-8",
        )
        written.extend([json_path, txt_path])
    return written


def _merge_with_prior_rooms(
    current_results: List[RoomExtractResult],
    output_path: Path,
) -> List[RoomExtractResult]:
    """
    `--room`으로 방 일부만 처리한 실행이 저장할 때, 이번에 손대지 않은
    다른 방들의 기존 결과까지 통째로 사라지는 사고를 막는다(2026-07-08
    실사용자 실측 — 한 방만 `--room`으로 반복 테스트하는 사이 이미 모아둔
    다른 방 URL이 전부 지워짐). 이번에 처리한 방은 새 결과로 교체하고,
    손대지 않은 방은 파일에 있던 이전 결과를 그대로 유지해 합친다.
    """
    if not output_path.exists():
        return current_results
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except Exception:
        return current_results
    current_keys = {
        _room_progress_key(r.name, r.title_patterns) for r in current_results
    }
    merged = list(current_results)
    for room in data.get("rooms") or []:
        name = room.get("name")
        if not name:
            continue
        key = _room_progress_key(name, room.get("title_patterns") or [])
        if key in current_keys:
            continue
        merged.append(RoomExtractResult.from_dict(room))
    return merged


def build_payload(results: List[RoomExtractResult], *, extracted_at: str) -> dict:
    """results → 최종 저장 형식(payload). 진행 중 저장·최종 저장에 공용으로 쓴다."""
    by_date = group_urls_by_date(results, extracted_at=extracted_at)

    rooms_out: List[dict[str, Any]] = []
    for r in results:
        d = r.to_dict()
        for vote in d.get("votes") or []:
            vote["date"] = vote_date_key(str(vote.get("vote_title") or ""))
        rooms_out.append(d)

    return {
        "extracted_at": extracted_at,
        "room_count": len(results),
        "total_urls": sum(r.url_count for r in results),
        "dates": list(by_date.keys()),
        "by_date": {
            day: {"url_count": b["url_count"], "urls": b["urls"]}
            for day, b in by_date.items()
        },
        "rooms": rooms_out,
        "_by_date_full": by_date,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="오픈채팅방 투표 URL 추출 (2단계)")
    p.add_argument("-r", "--registry", type=Path, default=DEFAULT_REGISTRY)
    p.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT)
    p.add_argument("-c", "--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--room", help="특정 방만 처리")
    p.add_argument(
        "-p",
        "--pattern",
        help=(
            "--room과 함께 사용 — 그 방에 title_patterns가 여러 개 등록된 "
            "경우, 그 중 이 패턴 하나만 처리(rooms.json에 적힌 문구와 "
            "정확히 일치해야 함)"
        ),
    )
    p.add_argument("--dry-run", action="store_true", help="JSON 저장 없이 stdout만")
    p.add_argument(
        "--restart",
        action="store_true",
        help="이전 결과를 무시하고 모든 방을 처음부터 다시 추출",
    )
    p.add_argument(
        "--manual",
        action="store_true",
        help=(
            "반자동 모드 — 방 열기~투표 상세 진입~이전 댓글 전체 로드~맨 위 "
            "스크롤까지는 사용자가 직접 준비하고, Enter를 누르면 그 화면부터 "
            "URL만 자동으로 추출한다(자동 경로 중간 실패로 방 전체가 0건이 "
            "되는 문제의 대안, 2026-07-07 사용자 요청)"
        ),
    )
    return p


def print_startup_guide() -> None:
    print("=" * 60)
    print("[안내] 시작 전 아래 상태를 확인해주세요")
    print("  1. PC 카카오톡이 실행되어 있어야 합니다.")
    print("  2. 카카오톡이 '채팅 목록' 화면 상태여야 합니다.")
    print("  3. 현재 열려 있는 채팅방/톡게시판 창을 모두 닫아주세요.")
    print("=" * 60)
    input("준비가 되었으면 Enter를 눌러 계속 진행하세요...")


def print_manual_mode_guide() -> None:
    print("=" * 60)
    print("[안내] 반자동(수동 준비) 모드")
    print("  - 방마다 어떤 방/투표 패턴을 준비해야 하는지 화면에 안내됩니다.")
    print("  - 방을 열고 → 톡게시판 → 투표 탭 → 투표 상세 진입 → \"이전 댓글")
    print("    보기\"를 끝까지 눌러 전체 로드 → 맨 위(첫 댓글)로 스크롤한 뒤")
    print("    Enter를 누르면 그 화면부터 URL만 자동으로 추출합니다.")
    print("=" * 60)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.pattern and not args.room:
        print("--pattern은 --room과 함께 써야 합니다", file=sys.stderr)
        return 1
    if args.manual:
        print_manual_mode_guide()
    else:
        print_startup_guide()
    registry = RoomRegistry.load(args.registry)

    if args.room:
        room = registry.get_by_name(args.room)
        if not room:
            print(f"등록되지 않은 방: {args.room}", file=sys.stderr)
            return 1
        if args.pattern:
            patterns = list(room.votes.title_patterns)
            if args.pattern not in patterns:
                print(
                    f"'{args.room}' 방에 등록된 title_patterns에 "
                    f"'{args.pattern}'이(가) 없습니다. 등록된 패턴: {patterns}",
                    file=sys.stderr,
                )
                return 1
            idx = patterns.index(args.pattern)
            end_times = list(room.votes.end_times)
            filtered_end_times = [end_times[idx]] if idx < len(end_times) else []
            room = dataclasses.replace(
                room,
                votes=dataclasses.replace(
                    room.votes,
                    title_patterns=[args.pattern],
                    end_times=filtered_end_times,
                    count=1,
                ),
            )
        rooms = [room]
    else:
        rooms = list(registry.rooms)

    config = VoteConfig.load(args.config if args.config.exists() else None)
    output_path = None if args.dry_run else args.output

    def save_progress(current_results: List[RoomExtractResult]) -> None:
        if not output_path:
            return
        merged_results = _merge_with_prior_rooms(current_results, output_path)
        extracted_at = datetime.now(timezone.utc).isoformat()
        payload = build_payload(merged_results, extracted_at=extracted_at)
        by_date_full = payload.pop("_by_date_full")
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        # 방 하나 끝날 때마다 호출되는 중간 저장이라, 여기서 실패하면(2026-07-07
        # 실측: OSError [Errno 22] — OneDrive/백신 등 순간적인 파일 잠금으로
        # 추정, 원인이 완전히 밝혀지진 않음) 전체 스크립트가 죽어 이미 끝낸
        # 방의 결과까지 파일에 하나도 안 남는 사고로 이어졌다. 임시 파일에
        # 쓴 뒤 교체(원자적 쓰기)하고, 그래도 실패하면 경고만 남기고 다음
        # 방 진행은 계속한다 — 다음 저장 시점에 다시 시도된다.
        try:
            tmp_path = output_path.with_name(output_path.name + ".tmp")
            tmp_path.write_text(content, encoding="utf-8")
            tmp_path.replace(output_path)
        except OSError as exc:
            print(f"[경고] 진행 상황 저장 실패({exc}) — 다음 방 진행은 계속합니다", file=sys.stderr)
            return
        write_date_url_files(by_date_full, output_path)

    try:
        if args.manual:
            results = extract_all_rooms_manual(
                rooms,
                output_path=output_path,
                force=args.restart,
                on_progress=save_progress,
            )
        else:
            results = extract_all_rooms_resumable(
                rooms,
                config=config,
                output_path=output_path,
                force=args.restart,
                on_progress=save_progress,
            )
    except AccessibilityError as exc:
        # 카카오톡이 아예 실행 중이 아닐 때(2026-07-08 사용자 지적 —
        # 트레이스백 대신 안내 메시지만 보여달라는 요청) 파이썬 트레이스백을
        # 그대로 보여주면 사용자 입장에서 오류처럼 보인다 — 이 경우는
        # 프로그램 버그가 아니라 "카카오톡을 먼저 켜라"는 안내일 뿐이라
        # 깔끔한 메시지만 출력하고 조용히 종료한다.
        print(f"\n[안내] {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        extracted_at = datetime.now(timezone.utc).isoformat()
        payload = build_payload(results, extracted_at=extracted_at)
        payload.pop("_by_date_full")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        save_progress(results)
        # 방금 실제로 저장된 파일을 다시 읽어 요약을 출력한다 — --room으로
        # 일부 방만 처리한 경우, 이번 실행의 results만으로 만든 요약은
        # 파일에 병합되어 남아있는 다른 방들의 총계와 어긋난다.
        saved = json.loads(args.output.read_text(encoding="utf-8"))
        print(
            f"저장: {args.output} "
            f"({saved['total_urls']} URLs / {saved['room_count']} rooms)"
        )
        for day in saved.get("dates", []):
            url_count = saved.get("by_date", {}).get(day, {}).get("url_count", 0)
            print(f"  · {day}: {url_count} URLs")
        out_dir = args.output.with_suffix("") if args.output.suffix else args.output
        print(f"날짜별: {out_dir}/YYYY-MM-DD.json|.txt")
        print(
            "중간에 멈추면 같은 명령을 다시 실행하세요 — "
            "이미 끝난 방은 건너뛰고 이어서 진행합니다 (전부 다시 하려면 --restart)."
        )

    ok = all(r.status == "ok" and r.url_count > 0 for r in results)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
