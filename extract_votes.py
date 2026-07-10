#!/usr/bin/env python3
"""rooms.json 방 순차 진입 → 투표 URL 추출 → 날짜별 JSON 저장 (2단계)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from kakaotalk_rpa.console import ensure_utf8_stdout

ensure_utf8_stdout()

from kakaotalk_rpa.ax import AccessibilityError
from kakaotalk_rpa.blogger_cache import parse_naver_url
from kakaotalk_rpa.id_nickname_map import IdNicknameMap
from kakaotalk_rpa.room_registry import DEFAULT_REGISTRY, RoomRecord, RoomRegistry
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

    - `url_count`(하루 총계): 같은 URL은 날짜 안에서 한 번만 센다. 전체
      주소 목록은 더 이상 이 총계 단위로 따로 저장하지 않는다(2026-07-10
      사용자 지적 — "전체 urls와 방별로 url을 2중으로 저장하는 이유가
      뭔지, 성능에 도움이 안 되면 총 개수만 관리하고 상세 주소는 방에만
      저장해달라") — 아래 `rooms[].urls`에 이미 전부 들어있는 주소를
      그대로 한 번 더 평탄화해 담던 것이라 순전히 중복 저장이었고, 이
      값을 실제로 읽는 코드도 없었다(쓰기만 하고 아무도 안 읽음, 코드
      전체 검색으로 확인). 개수 집계용으로만 내부에서 set으로 잠깐
      세고 버린다.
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
    - 날짜 배정은 `vote["date"]`(이미 저장돼 있으면 그 값)를 우선 쓰고,
      없을 때만 `vote_date_key(title, today=today)`로 새로 계산한다
      (2026-07-10 사용자 지적 — "오늘 방 1개만 추출했는데 07-10 파일에
      모든 방이 다 기록됐다, 어제 날짜가 오늘 걸로 인식된 것 같다").
      수동 모드 vote_title엔 날짜가 안 들어가(`f"{room.name} (수동)"`),
      `vote["date"]`가 없으면 `vote_date_key`가 항상 "오늘"로 폴백한다 —
      이번 실행에서 실제로 손대지 않은 다른 방들도 저장할 때마다 이
      함수가 다시 불려 매번 "오늘"로 재계산되면서, 실제로는 어제 이전에
      끝난 방까지 오늘 날짜 파일로 계속 다시 묶여 들어가고 있었다. 이미
      배정된 날짜는 그대로 보존해야 이 문제가 사라진다.
    """
    by_date: Dict[str, dict] = {}
    today = today or date.today()

    for room in results:
        for vote in room.votes or []:
            title = str(vote.get("vote_title") or "")
            day = vote.get("date") or vote_date_key(title, today=today)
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
                    "rooms": [],
                    "_seen": set(),
                },
            )
            seen: set = bucket["_seen"]
            for u in urls:
                seen.add(u.lower())
            if urls:
                bucket["rooms"].append(
                    {
                        "name": room.name,
                        "vote_title": title,
                        "title_pattern": vote.get("title_pattern"),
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
        bucket["url_count"] = len(bucket["_seen"])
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
    닉네임도 함께 적는다. JSON 파일의 `rooms[].urls`는 프로그램에서 계속
    쓰이므로 순수 URL 문자열 그대로 둔다 — 날짜 전체를 평탄화한 주소
    목록은 더 이상 따로 저장하지 않는다(2026-07-10 — `url_count`만 상위에
    남기고 상세 주소는 방별로만 저장, group_urls_by_date 문서 참고).

    번호는 항상 프로그램이 찾은 순서대로 매긴 번호(1부터)를 쓴다 — OCR로
    읽은 카톡 댓글 순번(`url_seqs`)은 인식 자체가 안 되거나 오독(예:
    "150"을 "15O"로)일 수 있어 표시용 번호로는 못 믿는다(2026-07-09
    사용자 지적 — "번호가 부정확해, 인식 안 되거나 잘못된 경우 생성된
    실제 순번을 써라").

    OCR 순번과 프로그램 번호를 대조해 콘솔에 남기던 "[검수]" 로그(이슈
    96)는 삭제했다(2026-07-10 사용자 요청) — 저장은 방 하나가 끝날
    때마다 반복되는데, 그때마다 이번에 손대지 않은 지난 날짜의 모든 방
    까지 매번 다시 대조해 출력하고 있어 실행 로그가 지나치게 길어지고
    있었다("검수에서 어제 날짜의 모든 방을 검수한 것 같다"). `url_seqs`
    데이터 자체는 계속 모으고 병합한다 — 표시 번호에는 안 쓰지만
    resume_from_seq(이어서 추출 시 스킵 기준, 이슈 97/100) 계산에는
    여전히 쓰인다.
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
            title_pattern = room.get("title_pattern")
            pattern_suffix = f" — {title_pattern}" if title_pattern else ""
            lines = [f"=== {room.get('name')} — {room.get('vote_title')}{pattern_suffix} ==="]
            for i, u in enumerate(urls, start=1):
                nickname = _url_nickname(u, id_map)
                suffix = f" {nickname}" if nickname else ""
                lines.append(f"{i}. {u}{suffix}")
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
    *,
    force: bool = False,
) -> List[RoomExtractResult]:
    """
    `--room`으로 방 일부만 처리한 실행이 저장할 때, 이번에 손대지 않은
    다른 방들의 기존 결과까지 통째로 사라지는 사고를 막는다(2026-07-08
    실사용자 실측 — 한 방만 `--room`으로 반복 테스트하는 사이 이미 모아둔
    다른 방 URL이 전부 지워짐). 이번에 처리한 방은 새 결과로 교체하고,
    손대지 않은 방은 파일에 있던 이전 결과를 그대로 유지해 합친다.

    2026-07-10 실측 — 이번에 "처리한" 방이라도, 그 시도가 기존 저장분보다
    더 나쁜 결과(카카오톡 크래시 등으로 URL을 하나도 못 건진 error, 또는
    url_count가 더 적음)면 덮어쓰지 않고 기존의 더 나은 결과를 그대로
    유지한다 — 예전엔 이 조건 없이 무조건 이번 시도로 교체해서, 137개까지
    이미 모아둔 방이 재시도 중 크래시로 0개짜리 결과로 덮어써지는 사고가
    있었다(blogger_cache.json 유실 사고와 같은 계열). `--restart`(force)로
    명시적으로 처음부터 다시 시작한 경우엔 이 보호를 끄고 이번 시도를
    그대로 반영한다(사용자가 리셋을 의도한 것이므로).

    2026-07-10 실측 — 위 보호가 **오늘치 진행분에 한해서만** 걸려야 하는데
    그렇지 않아, 수동 모드로 어제(2026-07-09) 이미 끝나 더 많은 URL이
    쌓여 있던 방을 오늘 다시(새 날짜 투표로) 추출했더니 오늘 것(정상,
    195개)이 어제 것(210개)보다 "적다"는 이유만으로 통째로 버려지는
    사고가 있었다 — 방 41/42가 오늘 새로 추출한 195개·130개를 저장 한 번
    못 받고 날아감. 날짜가 다르면애초에 "더 나쁜 시도"가 아니라 그냥
    다른 날의 투표라 개수가 적을 수 있는 게 정상이다(수동 모드는 매일
    새로 시작, 위쪽 "다른 날짜라 새로 시작합니다" 안내 참고). 그래서
    이 보호는 기존 저장분의 `votes[].date`에 **오늘 날짜가 하나라도
    있을 때만**(=오늘 이미 한 번 이상 이 방을 저장해본 적 있음, 즉 진짜
    "오늘 안에서의 재시도") 적용하고, 기존 저장분이 전부 다른 날짜면(=
    새 날이 시작된 것) 무조건 이번 결과를 그대로 반영한다.
    """
    if not output_path.exists():
        return current_results
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except Exception:
        return current_results
    prior_by_key: dict = {}
    for room in data.get("rooms") or []:
        name = room.get("name")
        if not name:
            continue
        key = _room_progress_key(name, room.get("title_patterns") or [])
        prior_by_key[key] = room

    today_str = date.today().isoformat()
    current_keys: set = set()
    merged: List[RoomExtractResult] = []
    for r in current_results:
        key = _room_progress_key(r.name, r.title_patterns)
        current_keys.add(key)
        prior = prior_by_key.get(key)
        prior_is_today = bool(prior) and any(
            v.get("date") == today_str for v in (prior.get("votes") or [])
        )
        if (
            not force
            and prior
            and prior_is_today
            and int(prior.get("url_count") or 0) > r.url_count
        ):
            merged.append(RoomExtractResult.from_dict(prior))
        else:
            merged.append(r)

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
            # 이미 배정된 날짜는 덮어쓰지 않는다 — 매번 다시 계산하면 손대지
            # 않은 다른 방까지 저장할 때마다 "오늘"로 재배정되는 버그가 된다
            # (바로 위 group_urls_by_date 문서 참고).
            if not vote.get("date"):
                vote["date"] = vote_date_key(str(vote.get("vote_title") or ""))
        rooms_out.append(d)

    return {
        "extracted_at": extracted_at,
        "room_count": len(results),
        "total_urls": sum(r.url_count for r in results),
        "dates": list(by_date.keys()),
        "by_date": {day: {"url_count": b["url_count"]} for day, b in by_date.items()},
        "rooms": rooms_out,
        "_by_date_full": by_date,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="오픈채팅방 투표 URL 추출 (2단계)")
    p.add_argument(
        "vote_id",
        nargs="?",
        type=int,
        default=None,
        help=(
            "투표고유번호(방순번*10+투표순번, 예: 11=1번방 1번투표, 42=4번방 "
            "2번투표) — 주면 --roomlist 목록·입력 과정 없이 곧바로 그 방/투표 "
            "하나만 처리한다(2026-07-09 사용자 요청). 번호는 --roomlist로 "
            "먼저 한 번 확인. --room/--pattern/--roomlist와 함께 쓸 수 없음"
        ),
    )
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
    p.add_argument(
        "--roomlist",
        action="store_true",
        help=(
            "--room/--pattern에 방이름·패턴 문구를 정확히 타이핑하는 대신, "
            "번호로 방/투표를 골라 그 하나만 처리(2026-07-09 사용자 요청) — "
            "\"투표고유번호\"(예: 11) 목록을 보여주고 입력받는다. "
            "--room/--pattern/vote_id와 함께 쓸 수 없음"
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


def _narrow_room_to_pattern(room: RoomRecord, pattern: str) -> RoomRecord:
    """room.votes.title_patterns 중 pattern 하나만 남긴 복사본을 만든다(원본은 변형하지 않음)."""
    patterns = list(room.votes.title_patterns)
    idx = patterns.index(pattern)
    end_times = list(room.votes.end_times)
    filtered_end_times = [end_times[idx]] if idx < len(end_times) else []
    return dataclasses.replace(
        room,
        votes=dataclasses.replace(
            room.votes,
            title_patterns=[pattern],
            end_times=filtered_end_times,
            count=1,
        ),
    )


def _room_list_entries(registry: RoomRegistry) -> List[tuple[int, int, RoomRecord, Optional[str]]]:
    """등록된 방·투표 패턴을 (방순번, 투표순번, room, pattern) 목록으로 펼친다."""
    entries: List[tuple[int, int, RoomRecord, Optional[str]]] = []
    for room_seq, room in enumerate(registry.rooms, start=1):
        patterns = list(room.votes.title_patterns)
        if not patterns:
            entries.append((room_seq, 1, room, None))
            continue
        for vote_seq, pattern in enumerate(patterns, start=1):
            entries.append((room_seq, vote_seq, room, pattern))
    return entries


def _print_room_list(entries: List[tuple[int, int, RoomRecord, Optional[str]]]) -> None:
    print("=" * 60)
    print("[방 목록] 아래에서 추출할 방을 \"투표고유번호\"(방순번+투표순번, 예: 11 → 1번방 1번투표)로 선택하세요")
    print("=" * 60)
    votes_per_room: Dict[int, int] = {}
    for room_seq, _vote_seq, _room, _pattern in entries:
        votes_per_room[room_seq] = votes_per_room.get(room_seq, 0) + 1
    for room_seq, vote_seq, room, pattern in entries:
        vote_id = room_seq * 10 + vote_seq
        multi = votes_per_room.get(room_seq, 1) > 1
        label = f"{room.name} ({pattern})" if (multi and pattern) else room.name
        print(f"{vote_id} : {label}")
    print("=" * 60)


def _resolve_vote_id(
    entries: List[tuple[int, int, RoomRecord, Optional[str]]], vote_id: int
) -> Optional[RoomRecord]:
    """투표고유번호(방순번*10+투표순번, 예: 11=1번방 1번투표, 42=4번방 2번투표)로 방을 찾는다."""
    room_seq, vote_seq = divmod(vote_id, 10)
    match = next((e for e in entries if e[0] == room_seq and e[1] == vote_seq), None)
    if not match:
        return None
    _, _, room, pattern = match
    return _narrow_room_to_pattern(room, pattern) if pattern else room


def _pick_room_from_list(registry: RoomRegistry) -> Optional[RoomRecord]:
    """
    --room/--pattern에 방이름·패턴 문구(이모지 섞인 긴 한글, 오타 나기 쉬움)를
    정확히 타이핑하는 대신, 번호로 골라 그 방/투표 하나만 처리한다(2026-07-09
    사용자 요청 — "수동 기능에서 방이름과 투표 패턴을 입력하는게 어려워서").

    등록된 방과 투표 패턴을 전부 "투표고유번호 : 방이름"으로 나열하고(콤마
    구분은 입력하기 불편하다는 지적에 방순번+투표순번을 이어붙인 하나의
    숫자로 통일 — 예: 11 = 1번방 1번투표, 42 = 4번방 2번투표), 그 번호를
    입력받아 해당 방을 골라 반환한다. 입력이 잘못됐으면 None.
    """
    entries = _room_list_entries(registry)
    _print_room_list(entries)
    raw = input("선택 (투표고유번호, 예: 11): ").strip()
    if not raw.isdigit():
        print(f"입력 형식이 올바르지 않습니다: {raw!r} (예: 11)", file=sys.stderr)
        return None
    room = _resolve_vote_id(entries, int(raw))
    if not room:
        print(f"'{raw}'에 해당하는 방/투표를 찾을 수 없습니다.", file=sys.stderr)
        return None
    return room


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.pattern and not args.room:
        print("--pattern은 --room과 함께 써야 합니다", file=sys.stderr)
        return 1
    if args.vote_id is not None and (args.room or args.pattern or args.roomlist):
        print("투표고유번호는 --room/--pattern/--roomlist와 함께 쓸 수 없습니다", file=sys.stderr)
        return 1
    if args.roomlist and (args.room or args.pattern):
        print("--roomlist는 --room/--pattern과 함께 쓸 수 없습니다", file=sys.stderr)
        return 1
    if args.manual:
        print_manual_mode_guide()
    else:
        print_startup_guide()
    registry = RoomRegistry.load(args.registry)

    if args.vote_id is not None:
        # "python extract_votes.py 11" 처럼 번호만 바로 주면 --roomlist의
        # 목록 출력·입력 과정 없이 곧장 그 방/투표로 좁힌다(2026-07-09
        # 사용자 요청 — 번호는 --roomlist로 한 번 확인해두고 이후엔 외워서
        # 바로 쓰는 용도).
        picked = _resolve_vote_id(_room_list_entries(registry), args.vote_id)
        if not picked:
            print(f"'{args.vote_id}'에 해당하는 방/투표를 찾을 수 없습니다.", file=sys.stderr)
            return 1
        rooms = [picked]
    elif args.roomlist:
        picked = _pick_room_from_list(registry)
        if not picked:
            return 1
        rooms = [picked]
    elif args.room:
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
            room = _narrow_room_to_pattern(room, args.pattern)
        rooms = [room]
    else:
        rooms = list(registry.rooms)

    config = VoteConfig.load(args.config if args.config.exists() else None)
    output_path = None if args.dry_run else args.output

    def save_progress(current_results: List[RoomExtractResult]) -> None:
        if not output_path:
            return
        merged_results = _merge_with_prior_rooms(current_results, output_path, force=args.restart)
        extracted_at = datetime.now().isoformat()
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
        extracted_at = datetime.now().isoformat()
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
