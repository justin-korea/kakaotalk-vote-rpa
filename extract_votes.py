#!/usr/bin/env python3
"""rooms.json 방 순차 진입 → 투표 URL 추출 → 날짜별 JSON 저장 (2단계)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from kakaotalk_rpa.console import ensure_utf8_stdout, enable_file_logging

ensure_utf8_stdout()

from kakaotalk_rpa.ax import AccessibilityError
from kakaotalk_rpa.blogger_cache import parse_naver_url
from kakaotalk_rpa.id_nickname_map import IdNicknameMap
from kakaotalk_rpa.room_registry import (
    DEFAULT_REGISTRY,
    RoomRecord,
    RoomRegistry,
    RoomRegistryLoadError,
)
from kakaotalk_rpa.vote_extractor import (
    RoomExtractResult,
    VoteConfig,
    _merge_duplicate_room_dicts,
    extract_all_rooms_manual,
    extract_all_rooms_resumable,
    load_prior_room_results,
)
from kakaotalk_rpa.vote_merge import _merge_urls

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
    읽은 카톡 댓글 순번은 인식 자체가 안 되거나 오독(예: "150"을 "15O"로)일
    수 있어 표시용 번호로는 못 믿는다(2026-07-09 사용자 지적 — "번호가
    부정확해, 인식 안 되거나 잘못된 경우 생성된 실제 순번을 써라").
    """
    id_map = IdNicknameMap()
    out_dir = output.with_suffix("") if output.suffix else output
    out_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    for day, payload in by_date.items():
        json_path = out_dir / f"{day}.json"
        txt_path = out_dir / f"{day}.txt"
        body = {k: v for k, v in payload.items() if not k.startswith("_")}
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


def _build_room_id_map(registry: RoomRegistry) -> Dict[tuple[str, Optional[str]], int]:
    """(방 이름, title_pattern) → 공감누락찾기 API room_id.

    rooms.json에 room_ids가 설정된 (방, 패턴) 조합만 API 동기화 대상이다
    (2026-07-10 사용자 요청 — 패턴별로 외부 room_id를 따로 설정). 패턴이
    없는 방은 단일 투표를 title_pattern=None으로 저장하므로 키도 None으로 맞춘다.
    """
    mapping: Dict[tuple[str, Optional[str]], int] = {}
    for room in registry.rooms:
        patterns: List[Optional[str]] = list(room.votes.title_patterns) or [None]
        for idx, pattern in enumerate(patterns):
            room_id = room.votes.room_id_for_index(idx)
            if room_id:
                mapping[(room.name, pattern)] = room_id
    return mapping


def _sync_results_to_api(
    results: List[RoomExtractResult],
    room_id_map: Dict[tuple[str, Optional[str]], int],
    synced_cache: Dict[tuple[int, str], tuple[str, ...]],
) -> None:
    """room_id가 설정된 (방, 패턴)만 골라 공감누락찾기 API에 URL 목록 동기화.

    방 하나 끝날 때마다 호출되는 저장 경로라, 이미 손대지 않은 다른 방까지
    매번 다시 보내지 않도록 직전 전송분과 URL 목록이 같으면 건너뛴다.
    네트워크 실패는 경고만 남기고 추출 자체는 계속 진행한다(로컬 저장은
    이미 끝난 뒤라 API 동기화 실패로 결과를 잃지 않음).

    오늘 날짜(`vote["date"]`)가 아닌 투표는 동기화하지 않는다(2026-07-13
    사용자 실측 — 오늘 7/13만 추출했는데 7/12·7/10 데이터까지 API로
    전송됨). `results`는 이번 실행이 "손댄" 방 전체인데, 방이 오늘 이미
    끝나 있어 스킵만 하고 통과된 경우 그 방의 다른 패턴이 아직 지난
    날짜 그대로일 수 있어 손댄 방이라고 날짜를 안 가리면 옛 데이터까지
    같이 나간다.
    """
    from kakaotalk_rpa.naverblog_api import sync_scan_address_list

    today_str = date.today().isoformat()
    for r in results:
        for vote in r.votes or []:
            pattern = vote.get("title_pattern")
            room_id = room_id_map.get((r.name, pattern))
            if not room_id:
                continue
            scan_date = vote.get("date") or today_str
            if scan_date != today_str:
                continue
            urls = tuple(u for u in (vote.get("urls") or []) if u)
            if not urls:
                continue
            cache_key = (room_id, scan_date)
            if synced_cache.get(cache_key) == urls:
                continue
            try:
                sync_scan_address_list(room_id, scan_date, list(urls))
            except Exception as exc:
                print(
                    f"[경고] API 동기화 실패(room_id={room_id}, date={scan_date}): {exc}",
                    file=sys.stderr,
                )
                continue
            synced_cache[cache_key] = urls
            print(f"[API] 동기화 완료: room_id={room_id} date={scan_date} url={len(urls)}개")


def _vote_title_for_pattern(room_name: str, pattern: Optional[str]) -> str:
    return f"{room_name} - {pattern}" if pattern else f"{room_name} (수동)"


def _pull_results_from_api(
    room_id_map: Dict[tuple[str, Optional[str]], int],
    output_path: Path,
) -> None:
    """
    추출 시작 전 서버에 올라간 오늘 URL 목록을 받아 로컬 결과와 병합한다.

    room_ids가 설정된 (방, 패턴)만 대상 — 업로드(`_sync_results_to_api`)와
    같은 범위다. 조회는 기존 `get_saved_scan_input` API를 사용한다.
    네트워크/API 실패는 경고만 남기고 로컬만으로 계속한다.
    """
    if not room_id_map:
        return

    from kakaotalk_rpa.naverblog_api import fetch_scan_address_list, urls_from_scan_entries

    today = date.today().isoformat()
    prior_by_name = load_prior_room_results(output_path)
    updated_rooms: set[str] = set()

    for (room_name, pattern), room_id in room_id_map.items():
        try:
            data = fetch_scan_address_list(room_id, today)
        except RuntimeError as exc:
            print(
                f"[경고] API 조회 실패(room_id={room_id}, pattern={pattern!r}): {exc}",
                file=sys.stderr,
            )
            continue
        except Exception as exc:
            print(
                f"[경고] API 조회 실패(room_id={room_id}, pattern={pattern!r}): {exc}",
                file=sys.stderr,
            )
            continue

        server_urls = urls_from_scan_entries(data)
        if not server_urls:
            continue

        prior = prior_by_name.get(room_name)
        prior_votes = list((prior or {}).get("votes") or [])
        prior_vote = None
        for vote in prior_votes:
            if vote.get("title_pattern") == pattern and vote.get("date") == today:
                prior_vote = vote
                break

        local_urls = list((prior_vote or {}).get("urls") or [])
        merged = _merge_urls(local_urls, server_urls)
        if merged == local_urls:
            continue

        if prior_vote:
            updated_vote = dict(prior_vote)
            updated_vote["urls"] = merged
            updated_vote["url_count"] = len(merged)
            updated_vote["date"] = today
            new_votes: List[dict] = []
            replaced = False
            for vote in prior_votes:
                if vote.get("title_pattern") == pattern and vote.get("date") == today:
                    new_votes.append(updated_vote)
                    replaced = True
                else:
                    new_votes.append(vote)
            if not replaced:
                new_votes.append(updated_vote)
        else:
            new_votes = prior_votes + [
                {
                    "title_pattern": pattern,
                    "date": today,
                    "urls": merged,
                    "url_count": len(merged),
                    "vote_title": _vote_title_for_pattern(room_name, pattern),
                }
            ]

        if prior is None:
            prior = {
                "name": room_name,
                "status": "ok",
                "method": "api",
                "url_count": 0,
                "votes": [],
                "title_patterns": [pattern] if pattern else [],
            }
        else:
            prior = dict(prior)

        prior["votes"] = new_votes
        prior["url_count"] = sum(
            int(v.get("url_count") or 0)
            for v in new_votes
            if v.get("date") == today
        )
        if prior["url_count"] > 0:
            prior["status"] = "ok"
        prior_by_name[room_name] = prior
        updated_rooms.add(room_name)
        added = len(merged) - len(local_urls)
        print(
            f"[API] 서버 진행분 반영: {room_name!r} pattern={pattern!r} "
            f"로컬 {len(local_urls)}개 + 서버 {added}개 추가 → {len(merged)}개"
        )

    if not updated_rooms:
        print(f"[API] 서버에 로컬보다 새로운 URL 없음 (오늘 {today})")
        return

    results = [RoomExtractResult.from_dict(p) for p in prior_by_name.values()]
    extracted_at = datetime.now().isoformat()
    payload = build_payload(results, extracted_at=extracted_at)
    by_date_full = payload.pop("_by_date_full")
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    try:
        tmp_path = output_path.with_name(output_path.name + ".tmp")
        tmp_path.write_text(content, encoding="utf-8")
        tmp_path.replace(output_path)
        write_date_url_files(by_date_full, output_path)
    except OSError as exc:
        print(
            f"[경고] 서버 병합 결과 저장 실패({exc}) — 로컬 파일은 그대로 두고 계속합니다",
            file=sys.stderr,
        )
        return
    print(
        f"[API] 서버 병합 결과를 {output_path}에 저장했습니다 "
        f"({len(updated_rooms)}개 방 갱신)"
    )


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

    2026-07-11 근본 수정(이슈 125) — 방 하나에 패턴이 여러 개일 때, 자동
    모드(방 전체 patterns)와 수동 모드(패턴 하나만 좁힘)가 서로 다른 저장
    키를 써서 같은 방이 여러 항목으로 쪼개져 저장되는 사고가 있었다.
    이제 방 단위 키는 이름만 쓰고(`_room_progress_key`), 패턴 단위 판단은
    이 함수 안에서 `votes[].title_pattern`으로 직접 한다 — 이번 실행이
    손댄 패턴만 비교/교체하고, 손 안 댄 다른 패턴은 기존 저장분을 그대로
    보존한다(`_merge_room_result_with_prior`).
    """
    # OneDrive 등 클라우드 동기화 폴더에서 파일이 잠깐 "장치 없음" 상태로
    # 보일 때가 있다(2026-07-11 실사용자 실측 — OSError [WinError 433]
    # "없는 장치를 지정했습니다"가 exists() 호출 자체에서 튀어나옴). 이건
    # current_results만으로 대체 반환하면 안 된다 — 이 시점의 current_results는
    # 이번 실행에서 "지금까지 처리한 방들"만 담고 있어, 이걸로 이전 파일을
    # 덮어쓰면 아직 이번 실행에서 손대지 않은 다른 방들의 기존 데이터가
    # 통째로 사라진다. 그래서 여기서는 삼키지 않고 그대로 올려보내 호출부
    # (save_progress)가 "이번 저장 자체를 건너뛰기"로 처리하게 한다 — 파일을
    # 아예 안 건드리면 최소한 기존 데이터는 안전하다.
    if not output_path.exists():
        return current_results
    try:
        data = json.loads(output_path.read_text(encoding="utf-8"))
    except Exception:
        return current_results

    prior_by_name = _merge_duplicate_room_dicts(data.get("rooms") or [])

    today_str = date.today().isoformat()
    current_names: set = set()
    merged: List[RoomExtractResult] = []
    for r in current_results:
        current_names.add(r.name)
        merged.append(
            _merge_room_result_with_prior(
                r, prior_by_name.get(r.name), today_str, force=force
            )
        )

    for name, prior in prior_by_name.items():
        if name in current_names:
            continue
        pruned = _drop_stale_votes(prior, today_str)
        if pruned is not None:
            merged.append(RoomExtractResult.from_dict(pruned))
    return merged


def _drop_stale_votes(prior: dict, today_str: str) -> Optional[dict]:
    """
    오늘 날짜가 아닌 투표 항목은 이미 vote_urls/<날짜>.json에 영구
    보관돼 있고(build_payload/write_date_url_files), `_find_prior_vote`도
    날짜가 다르면 어차피 곧바로 버린다(위 문서의 "다른 날짜라 새로
    시작합니다" 참고) — 즉 살아있는 vote_urls.json 안에 남겨둬도 아무
    쓸모가 없다. 그런데도 그대로 들고 있으면, 오래 안 건드리는 방일수록
    지난 날짜 항목이 계속 쌓여 파일이 실행할 때마다 끝없이 커진다
    (2026-07-13 사용자 지적). 오늘 날짜인 투표만 남기고, 하나도 안
    남으면 이 방은 이번 저장에서 아예 뺀다 — 다음에 실제로 추출되면
    새 항목으로 다시 생긴다.
    """
    kept = [v for v in (prior.get("votes") or []) if v.get("date") == today_str]
    if not kept:
        return None
    return {
        **prior,
        "votes": kept,
        "url_count": sum(int(v.get("url_count") or 0) for v in kept),
    }


def _merge_room_result_with_prior(
    r: RoomExtractResult,
    prior: Optional[dict],
    today_str: str,
    *,
    force: bool,
) -> RoomExtractResult:
    """
    이번 실행 결과(r)를 방 이름이 같은 기존 저장분(prior, 이름 단위로 이미
    통합됨)과 패턴별로 병합한다.

    r.votes의 각 패턴은: 기존 저장분에 같은 title_pattern이 있고 그게
    오늘 날짜인데 URL이 이번 시도보다 많으면(재시도가 기존보다 나쁨) 기존
    걸 유지, 아니면 이번 결과를 쓴다. r이 이번에 손 안 댄 패턴(예:
    --room --pattern으로 하나만 처리)은 기존 저장분에서 그대로 가져온다 —
    이게 없으면 그 방의 다른 패턴 데이터가 이번 저장에서 사라진다.
    """
    if not prior:
        return r

    prior_votes_by_pattern = {v.get("title_pattern"): v for v in (prior.get("votes") or [])}
    touched_patterns = {v.get("title_pattern") for v in (r.votes or [])}

    merged_votes: List[dict] = []
    for vote in r.votes or []:
        pat = vote.get("title_pattern")
        prior_vote = prior_votes_by_pattern.get(pat)
        if (
            not force
            and prior_vote
            and prior_vote.get("date") == today_str
            and int(prior_vote.get("url_count") or 0) > int(vote.get("url_count") or 0)
        ):
            merged_votes.append(prior_vote)
        else:
            merged_votes.append(vote)

    for pat, prior_vote in prior_votes_by_pattern.items():
        # 오늘 손 안 댄 패턴은 그대로 보존하되, 오늘 날짜가 아닌 지난
        # 데이터는 여기서도 걸러낸다 — _drop_stale_votes와 같은 이유
        # (이미 날짜별 파일에 영구 보관돼 있어 여기 남겨둘 필요가 없고,
        # 남겨두면 파일이 계속 커진다).
        if pat not in touched_patterns and prior_vote.get("date") == today_str:
            merged_votes.append(prior_vote)

    url_count = sum(int(v.get("url_count") or 0) for v in merged_votes)
    title_patterns = list(
        dict.fromkeys(list(r.title_patterns or []) + list(prior.get("title_patterns") or []))
    )
    return dataclasses.replace(
        r,
        votes=merged_votes,
        url_count=url_count,
        status="ok" if url_count > 0 else r.status,
        title_patterns=title_patterns,
    )


def _warn_on_vote_title_collisions(room_name: str, votes: List[dict]) -> None:
    """
    같은 방 안에서 title_pattern이 다른 두 투표가 같은 vote_title을 쓰면
    저장 직전에 경고한다(2026-07-13 실사용자 실측 버그 — `--roomlist`로
    패턴 하나만 좁히면 vote_title이 패턴 구분 없이 항상 같아져서,
    `_find_prior_vote`의 vote_title 폴백 매칭이 title_pattern이 다른 두
    투표의 데이터를 뒤섞어버렸다. `_manual_vote_title`로 근본 원인은
    고쳤지만, vote_title을 만드는 경로가 나중에 또 늘거나 이 부분이
    다시 손상돼도 조용히 데이터가 섞이지 않고 저장 시점에 바로 눈에
    띄도록 여기서 한 번 더 확인한다).
    """
    seen: Dict[str, Optional[str]] = {}
    for vote in votes:
        title = vote.get("vote_title")
        pattern = vote.get("title_pattern")
        if not title:
            continue
        prior_pattern = seen.get(title)
        if title in seen and prior_pattern != pattern:
            print(
                f"[경고] '{room_name}' 방에서 서로 다른 패턴({prior_pattern!r} vs "
                f"{pattern!r})이 같은 vote_title({title!r})을 쓰고 있습니다 — "
                "두 투표의 데이터가 서로 뒤섞였을 수 있습니다.",
                file=sys.stderr,
            )
        seen[title] = pattern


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
        _warn_on_vote_title_collisions(r.name, d.get("votes") or [])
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
    p.add_argument(
        "--room",
        help=(
            "특정 방만 처리 — 카카오톡 방 이름(문자열). "
            "투표고유번호(예: 52)만 쓸 때는 --room 52 대신 "
            "인자로 52 --manual 또는 --roomlist 사용"
        ),
    )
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
        "--unattended",
        action="store_true",
        help="예약 실행 — 시작 Enter 확인을 건너뛴다. 대화창이 열려 있으면 기다리지 않고 종료한다.",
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


def print_startup_guide(*, unattended: bool = False) -> None:
    print("=" * 60)
    print("[안내] 시작 전 아래 상태를 확인해주세요")
    print("  1. PC 카카오톡이 실행되어 있어야 합니다.")
    print("  2. 카카오톡이 '채팅 목록' 화면 상태여야 합니다.")
    print("  3. 현재 열려 있는 채팅방/톡게시판 창을 모두 닫아주세요.")
    print("=" * 60)
    if unattended:
        print("[예약] Enter 확인 없이 진행합니다.")
        return
    input("준비가 되었으면 Enter를 눌러 계속 진행하세요...")


def _open_chat_window_titles() -> List[str]:
    """열려 있는 카카오톡 대화창·톡게시판 창 제목(Windows 전용 — 확인할 수 없으면 빈 목록)."""
    try:
        from kakaotalk_rpa.platform.loader import current_platform

        if current_platform() != "win":
            return []
        from kakaotalk_rpa.ax import find_kakaotalk_pid
        from kakaotalk_rpa.platform.win.chat_window import list_open_chat_window_titles

        return list_open_chat_window_titles(find_kakaotalk_pid())
    except Exception:
        return []


def confirm_chat_windows_closed(max_rounds: int = 3, *, unattended: bool = False) -> bool:
    """
    자동 모드 시작 전에 다른 대화창이 열려 있으면 알려주고 닫을 때까지 기다린다.

    안내문 3번("열려 있는 채팅방/톡게시판 창을 모두 닫아주세요")을 지키지 않은
    채 시작하면, 방 검색 입력이 그 대화창으로 들어가 모든 방이 "채팅방을 찾지
    못했습니다"로 끝난다(2026-11-16 실사용 로그 — 7개 방 전부 실패, 겉으로는
    확인 없이 넘어가는 것처럼 보임). 끝까지 안 닫히면 False.
    """
    for _ in range(max_rounds):
        titles = _open_chat_window_titles()
        if not titles:
            return True
        if unattended:
            break
        print("[확인] 아직 열려 있는 카카오톡 대화창이 있습니다. 닫지 않으면 방 검색 입력이")
        print("       그 창으로 들어가 모든 방이 실패합니다:")
        for title in titles:
            print(f"  - {title}")
        try:
            input("위 창을 모두 닫은 뒤 Enter를 눌러주세요...")
        except EOFError:
            break
    titles = _open_chat_window_titles()
    if titles:
        print(
            "[ERROR] 대화창이 아직 열려 있어 시작하지 않습니다: " + ", ".join(titles),
            file=sys.stderr,
        )
        return False
    return True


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
    board_tabs = list(room.votes.board_tabs)
    filtered_tabs = [board_tabs[idx]] if idx < len(board_tabs) else []
    return dataclasses.replace(
        room,
        votes=dataclasses.replace(
            room.votes,
            title_patterns=[pattern],
            end_times=filtered_end_times,
            board_tabs=filtered_tabs,
            count=1,
        ),
    )


def _room_list_entries(registry: RoomRegistry) -> List[tuple[int, int, RoomRecord, Optional[str]]]:
    """
    등록된 방·투표 패턴을 (방순번, 투표순번, room, pattern) 목록으로 펼친다.

    방순번은 room.seq(2026-07-13 사용자 요청 — DB room_name 가나다순으로
    서버가 매겨 rooms.json에 실어준 값, `_group_api_rooms` 참고)가 있으면
    그 순서를 따르고, 없으면(수동으로 만든 옛 rooms.json 등) 배열에 있는
    순서를 그대로 쓴다.
    """
    rooms = list(registry.rooms)
    if rooms and all(r.seq is not None for r in rooms):
        rooms.sort(key=lambda r: r.seq)
    entries: List[tuple[int, int, RoomRecord, Optional[str]]] = []
    for room_seq, room in enumerate(rooms, start=1):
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
        tab_name = "일정" if room.votes.board_tab_for_index(vote_seq - 1) == "schedule" else "투표"
        print(f"{vote_id} : {label} [{tab_name}]")
    print("=" * 60)


def _ensure_app_cwd() -> None:
    """PyInstaller exe는 실행 위치(cwd)가 deploy 폴더가 아닐 수 있어 config/rooms 경로가 어긋난다."""
    if getattr(sys, "frozen", False):
        os.chdir(Path(sys.executable).resolve().parent)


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


def _resolve_rooms_from_args(
    registry: RoomRegistry, args: argparse.Namespace
) -> tuple[Optional[List[RoomRecord]], int]:
    """
    CLI 인자로 처리할 방 목록을 정한다. 실패 시 (None, 1).
    --room에 숫자만 주면 투표고유번호(예: 52=5번방 2번투표)로 해석한다 —
    방 이름이 아니라 --roomlist 목록의 번호를 --room에 쓰는 실수를 막기 위함.
    """
    entries = _room_list_entries(registry)

    if args.vote_id is not None:
        picked = _resolve_vote_id(entries, args.vote_id)
        if not picked:
            print(f"'{args.vote_id}'에 해당하는 방/투표를 찾을 수 없습니다.", file=sys.stderr)
            print(
                "  투표고유번호는 --roomlist로 확인하세요. (예: 52 → 5번방 2번투표)",
                file=sys.stderr,
            )
            return None, 1
        return [picked], 0

    if args.roomlist:
        picked = _pick_room_from_list(registry)
        return ([picked], 0) if picked else (None, 1)

    if args.room:
        if args.room.isdigit() and not args.pattern:
            vote_id = int(args.room)
            picked = _resolve_vote_id(entries, vote_id)
            if picked:
                return [picked], 0
            print(
                f"'{args.room}'에 해당하는 방/투표를 찾을 수 없습니다.",
                file=sys.stderr,
            )
            print(
                "  --room 52 는 '52'라는 이름의 방이 아니라 투표고유번호입니다. "
                "목록: --roomlist / 또는 KakaoVoteExtractor.exe 52 --manual",
                file=sys.stderr,
            )
            return None, 1
        room = registry.get_by_name(args.room)
        if not room:
            print(f"등록되지 않은 방: {args.room}", file=sys.stderr)
            print(
                "  방 이름(카카오톡 방 제목) 또는 투표고유번호(숫자)인지 확인하세요. "
                "번호만 쓸 때: exe 52 --manual 또는 --roomlist",
                file=sys.stderr,
            )
            return None, 1
        if args.pattern:
            patterns = list(room.votes.title_patterns)
            if args.pattern not in patterns:
                print(
                    f"'{args.room}' 방에 등록된 title_patterns에 "
                    f"'{args.pattern}'이(가) 없습니다. 등록된 패턴: {patterns}",
                    file=sys.stderr,
                )
                return None, 1
            room = _narrow_room_to_pattern(room, args.pattern)
        return [room], 0

    return list(registry.rooms), 0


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
    _ensure_app_cwd()
    log_path = enable_file_logging()
    print(f"[안내] 실행 로그 저장: {log_path}")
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
        print_startup_guide(unattended=args.unattended)
        if not confirm_chat_windows_closed(unattended=args.unattended):
            return 1
    try:
        registry = RoomRegistry.load_authorized(args.registry)
    except RoomRegistryLoadError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if not registry.rooms:
        print(
            "[ERROR] 등록된 방이 없습니다. 서버 방 목록이 비었거나 "
            "admin_id(config.yaml) 권한에 방이 없을 수 있습니다.",
            file=sys.stderr,
        )
        return 1

    rooms, pick_rc = _resolve_rooms_from_args(registry, args)
    if pick_rc != 0 or rooms is None:
        return pick_rc

    config = VoteConfig.load(args.config if args.config.exists() else None)
    output_path = None if args.dry_run else args.output

    room_id_map = _build_room_id_map(registry)
    api_synced_cache: Dict[tuple[int, str], tuple[str, ...]] = {}

    if output_path and room_id_map and not args.restart:
        _pull_results_from_api(room_id_map, output_path)

    def save_progress(current_results: List[RoomExtractResult]) -> None:
        if not output_path:
            return
        try:
            merged_results = _merge_with_prior_rooms(current_results, output_path, force=args.restart)
        except OSError as exc:
            # OneDrive 등 클라우드 동기화 폴더가 파일을 잠깐 "장치 없음"
            # 상태로 보고할 때가 있다(2026-07-11 실사용자 실측 — OSError
            # [WinError 433], 방 하나 끝날 때마다 호출되는 이 저장 경로
            # 안에서 스크립트 전체가 죽음). 여기서 저장 자체를 통째로
            # 건너뛴다 — current_results만으로 덮어쓰면 이번 실행에서 아직
            # 손대지 않은 다른 방들의 기존 데이터가 사라지므로, 차라리
            # 이번 저장 한 번을 생략하고 파일을 그대로 둔다(다음 방이
            # 끝날 때 다시 저장 시도됨).
            print(f"[경고] 이전 결과 파일 확인 실패({exc}) — 이번 저장은 건너뜁니다", file=sys.stderr)
            return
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
        if room_id_map and current_results:
            # merged_results는 이전에 저장돼 있던 다른 방들까지 전부 포함하므로,
            # 그대로 넘기면 이 저장 호출(방 하나 끝날 때마다 반복됨)마다 아직
            # 손대지 않은 다른 방까지 매번 다시 훑게 된다(2026-07-11 사용자
            # 요청 — "지정되지 않았으면 방금 수행한 방과 날짜만 보내줘"). 방금
            # 끝난 방(현재 호출을 유발한 마지막 결과)만 골라 그 방의 최종
            # 확정본(병합 후 값, 재시도 보호로 이전 결과가 유지됐을 수 있어
            # merged_results 쪽을 씀)을 동기화한다.
            just_done_name = current_results[-1].name
            just_done_results = [r for r in merged_results if r.name == just_done_name]
            _sync_results_to_api(just_done_results, room_id_map, api_synced_cache)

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
        #
        # OneDrive 등 클라우드 동기화 폴더가 파일을 잠깐 "장치 없음" 상태로
        # 보고할 때가 있다(2026-07-13 실사용자 실측 — OSError [WinError 433]/
        # [Errno 22]). save_progress 안의 저장 경로는 이미 이 오류를 잡아
        # 건너뛰도록 돼 있지만, 여기 요약 출력용 재읽기는 보호가 없어
        # 트레이스백으로 스크립트 전체가 죽었다 — 저장 자체는 이미 끝난
        # 뒤라 이 재읽기가 실패해도 데이터 손실은 아니므로, 요약 출력만
        # 생략하고 넘어간다.
        try:
            saved = json.loads(args.output.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[경고] 저장 파일 재확인 실패({exc}) — 요약 출력은 생략합니다", file=sys.stderr)
            saved = None
        if saved:
            print(
                f"저장: {args.output} "
                f"({saved['total_urls']} URLs / {saved['room_count']} rooms)"
            )
            for day in saved.get("dates", []):
                url_count = saved.get("by_date", {}).get(day, {}).get("url_count", 0)
                print(f"  · {day}: {url_count} URLs")
            votes = [v for r in saved.get("rooms") or [] for v in r.get("votes") or []]
            total_clicked = sum(int(v.get("clicked_new") or 0) for v in votes)
            total_cache = sum(int(v.get("cache_hits") or 0) for v in votes)
            print(f"  · 추출방법: 클릭 {total_clicked}개 / 캐시(ID+글번호 조합) {total_cache}개")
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
