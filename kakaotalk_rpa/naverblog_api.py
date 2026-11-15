"""공감누락찾기 Naverblog API 클라이언트 — 추출한 URL 목록을 외부 서버에 동기화.

API 명세(사용자 제공 문서) 기준: POST JSON `{"action", "payload"}` →
`{"ok", "data", "error"}`. Base URL/키는 PC 클라이언트 관례와 동일하게
환경변수 `GAM_API_URL`/`GAM_API_KEY`로 설정한다(미설정 시 기본 URL 사용,
키는 서버에 설정돼 있을 때만 필요).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, List, Optional
from urllib.parse import urlparse

DEFAULT_API_URL = "https://codingj.com/API/naverblog/index.php"


def _api_url() -> str:
    return os.environ.get("GAM_API_URL") or DEFAULT_API_URL


def _api_key() -> str:
    return os.environ.get("GAM_API_KEY") or ""


def _admin_id() -> str:
    """
    이 PC/계정의 admin_author_id — 서버가 `naverblog_admin_room_roles`로
    권한 범위를 결정하는 기준(2026-07-13 사용자 요청). 비어 있으면 서버가
    전체 방을 돌려준다(`getAdminChatRooms`의 adminId==='' 분기).

    환경변수 `GAM_ADMIN_ID`를 먼저 보고, 없으면 `config.yaml`의 `admin_id`
    필드를 본다("배포할 때 id를 지정하면 그 아이디 권한에 맞는 방만
    보이게" — exe는 하나만 빌드하고, 배포 대상마다 config.yaml만 다르게
    채워 같이 주면 재빌드 없이 계정별로 다른 방 목록을 받을 수 있다).
    config.yaml을 못 읽어도(파일 없음 등) 조용히 빈 문자열로 폴백한다 —
    이 값은 어차피 없어도 "전체 방 조회"로 안전하게 동작하기 때문이다.
    """
    env_val = os.environ.get("GAM_ADMIN_ID")
    if env_val:
        return env_val
    try:
        from pathlib import Path

        import yaml

        cfg_path = Path("config.yaml")
        if cfg_path.exists():
            data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            val = data.get("admin_id")
            if val:
                return str(val).strip()
    except Exception:
        pass
    return ""


def fetch_authorized_rooms(*, timeout: int = 30) -> List[dict]:
    """
    이 계정(GAM_ADMIN_ID)이 접근 가능한 방+투표 패턴 목록을 서버에서 받아온다.

    서버의 기존 `get_chat_rooms` 액션(`getAdminChatRooms`)을 그대로 쓴다 —
    이미 `naverblog_admin_room_roles`로 권한 필터링을 하고 있어 새 액션이
    필요 없었다. 응답은 "행 하나 = 방 하나의 투표 패턴 하나"인 평평한
    목록이다(예: room_id 10/11/12가 같은 카카오톡 방의 패턴 1/2/3) —
    `kakao_room_name` 기준으로 묶는 건 호출부(`room_registry.py`) 몫이다.
    """
    return api_call("get_chat_rooms", {"admin_id": _admin_id()}, timeout=timeout) or []


def api_call(action: str, payload: Optional[dict] = None, *, timeout: int = 30) -> Any:
    body = json.dumps(
        {"action": action, "payload": payload or {}}, ensure_ascii=False
    ).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    key = _api_key()
    if key:
        headers["X-Api-Key"] = key
    req = urllib.request.Request(_api_url(), data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("error") or "API 처리 실패")
    return result.get("data")


def _fallback_author_id(url: str) -> str:
    """blog.naver.com/clip.naver.com이 아닌 URL(티스토리 등)의 author_id 대용 — 호스트 첫 조각."""
    host = urlparse(url).netloc
    return host.split(".")[0] if host else url


def resolve_author(url: str, id_map: Any) -> tuple[str, str]:
    """(author_id, author_name). blog_id는 blogger_cache.parse_naver_url, 닉네임은 id_nickname_map."""
    from kakaotalk_rpa.blogger_cache import parse_naver_url

    parsed = parse_naver_url(url)
    author_id = parsed[1] if parsed else _fallback_author_id(url)
    author_name = id_map.get(author_id) if id_map is not None else None
    return author_id, author_name or "알 수 없음"


def fetch_scan_address_list(
    room_id: int,
    scan_date: str,
    *,
    scan_round: int = 1,
    timeout: int = 30,
) -> Any:
    """
    방(room_id)·날짜·회차에 서버에 저장된 URL 목록을 조회한다.

    기존 API `get_saved_scan_input`을 그대로 쓰며, RPA에 필요한 entries만
    받도록 include_* 옵션은 끈다(다른 프로그램의 기본 동작은 변경하지 않음).
    """
    return api_call(
        "get_saved_scan_input",
        {
            "room_id": room_id,
            "scan_date": scan_date,
            "scan_round": scan_round,
            "include_missing_rows": False,
            "include_missing_fallback": False,
            "include_flags": False,
            "include_deleted_numbers": False,
            "include_admin_ids": False,
            "include_checked_rows": False,
            "empathy_quick": False,
        },
        timeout=timeout,
    )


def urls_from_scan_entries(data: Any) -> List[str]:
    """API scan entries → URL 문자열 목록(entry_number 순, 중복 제거)."""
    if not data:
        return []
    entries = data if isinstance(data, list) else (data.get("entries") if isinstance(data, dict) else None)
    if not entries:
        return []
    rows: List[tuple[int, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        try:
            num = int(item.get("entry_number") or 0)
        except (TypeError, ValueError):
            num = 0
        rows.append((num, url))
    rows.sort(key=lambda pair: (pair[0] if pair[0] > 0 else 10**9, pair[1]))
    seen: set[str] = set()
    out: List[str] = []
    for _, url in rows:
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(url)
    return out


def fetch_scan_address_list(
    room_id: int,
    scan_date: str,
    *,
    scan_round: int = 1,
    timeout: int = 30,
) -> Any:
    """
    방(room_id)·날짜·회차에 서버에 저장된 URL 목록을 조회한다.

    기존 API `get_saved_scan_input`을 그대로 쓰며, RPA에 필요한 entries만
    받도록 include_* 옵션은 끈다(다른 프로그램의 기본 동작은 변경하지 않음).
    """
    return api_call(
        "get_saved_scan_input",
        {
            "room_id": room_id,
            "scan_date": scan_date,
            "scan_round": scan_round,
            "include_missing_rows": False,
            "include_missing_fallback": False,
            "include_flags": False,
            "include_deleted_numbers": False,
            "include_admin_ids": False,
            "include_checked_rows": False,
            "empathy_quick": False,
        },
        timeout=timeout,
    )


def urls_from_scan_entries(data: Any) -> List[str]:
    """API scan entries → URL 문자열 목록(entry_number 순, 중복 제거)."""
    if not data:
        return []
    entries = data if isinstance(data, list) else (data.get("entries") if isinstance(data, dict) else None)
    if not entries:
        return []
    rows: List[tuple[int, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        try:
            num = int(item.get("entry_number") or 0)
        except (TypeError, ValueError):
            num = 0
        rows.append((num, url))
    rows.sort(key=lambda pair: (pair[0] if pair[0] > 0 else 10**9, pair[1]))
    seen: set[str] = set()
    out: List[str] = []
    for _, url in rows:
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(url)
    return out


def fetch_scan_address_list(
    room_id: int,
    scan_date: str,
    *,
    scan_round: int = 1,
    timeout: int = 30,
) -> Any:
    """
    방(room_id)·날짜·회차에 서버에 저장된 URL 목록을 조회한다.

    기존 API `get_saved_scan_input`을 그대로 쓰며, RPA에 필요한 entries만
    받도록 include_* 옵션은 끈다(다른 프로그램의 기본 동작은 변경하지 않음).
    """
    return api_call(
        "get_saved_scan_input",
        {
            "room_id": room_id,
            "scan_date": scan_date,
            "scan_round": scan_round,
            "include_missing_rows": False,
            "include_missing_fallback": False,
            "include_flags": False,
            "include_deleted_numbers": False,
            "include_admin_ids": False,
            "include_checked_rows": False,
            "empathy_quick": False,
        },
        timeout=timeout,
    )


def urls_from_scan_entries(data: Any) -> List[str]:
    """API scan entries → URL 문자열 목록(entry_number 순, 중복 제거)."""
    if not data:
        return []
    entries = data if isinstance(data, list) else (data.get("entries") if isinstance(data, dict) else None)
    if not entries:
        return []
    rows: List[tuple[int, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        try:
            num = int(item.get("entry_number") or 0)
        except (TypeError, ValueError):
            num = 0
        rows.append((num, url))
    rows.sort(key=lambda pair: (pair[0] if pair[0] > 0 else 10**9, pair[1]))
    seen: set[str] = set()
    out: List[str] = []
    for _, url in rows:
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(url)
    return out


def fetch_scan_address_list(
    room_id: int,
    scan_date: str,
    *,
    scan_round: int = 1,
    timeout: int = 30,
) -> Any:
    """
    방(room_id)·날짜·회차에 서버에 저장된 URL 목록을 조회한다.

    기존 API `get_saved_scan_input`을 그대로 쓰며, RPA에 필요한 entries만
    받도록 include_* 옵션은 끈다(다른 프로그램의 기본 동작은 변경하지 않음).
    """
    return api_call(
        "get_saved_scan_input",
        {
            "room_id": room_id,
            "scan_date": scan_date,
            "scan_round": scan_round,
            "include_missing_rows": False,
            "include_missing_fallback": False,
            "include_flags": False,
            "include_deleted_numbers": False,
            "include_admin_ids": False,
            "include_checked_rows": False,
            "empathy_quick": False,
        },
        timeout=timeout,
    )


def urls_from_scan_entries(data: Any) -> List[str]:
    """API scan entries → URL 문자열 목록(entry_number 순, 중복 제거)."""
    if not data:
        return []
    entries = data if isinstance(data, list) else (data.get("entries") if isinstance(data, dict) else None)
    if not entries:
        return []
    rows: List[tuple[int, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        try:
            num = int(item.get("entry_number") or 0)
        except (TypeError, ValueError):
            num = 0
        rows.append((num, url))
    rows.sort(key=lambda pair: (pair[0] if pair[0] > 0 else 10**9, pair[1]))
    seen: set[str] = set()
    out: List[str] = []
    for _, url in rows:
        key = url.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(url)
    return out


def sync_scan_address_list(
    room_id: int,
    scan_date: str,
    urls: List[str],
    *,
    scan_round: int = 1,
    allow_mass_delete: bool = False,
    timeout: int = 30,
) -> dict:
    """방(room_id)·날짜·회차 URL 목록을 `sync_scan_address_list`로 전체 동기화."""
    from kakaotalk_rpa.id_nickname_map import IdNicknameMap

    id_map = IdNicknameMap()
    entries = []
    for i, url in enumerate(urls, start=1):
        author_id, author_name = resolve_author(url, id_map)
        entries.append(
            {
                "entry_number": i,
                "url": url,
                "author_id": author_id,
                "author_name": author_name,
            }
        )
    return api_call(
        "sync_scan_address_list",
        {
            "room_id": room_id,
            "scan_date": scan_date,
            "scan_round": scan_round,
            "entries": entries,
            "allow_mass_delete": allow_mass_delete,
        },
        timeout=timeout,
    )
