"""Windows 카카오톡 데이터 경로 탐색."""

from __future__ import annotations

import os
import platform
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional


@dataclass(frozen=True)
class KakaoPaths:
    base_dir: Path
    users_dir: Path
    user_dir: Path
    chat_data_dir: Path
    action_log_edb: Path


def default_kakao_base() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("Windows LOCALAPPDATA 환경변수가 없습니다.")
    return Path(local) / "Kakao" / "KakaoTalk"


def discover_user_dir(users_dir: Path, user_dir_name: Optional[str] = None) -> Path:
    if user_dir_name:
        path = users_dir / user_dir_name
        if not path.is_dir():
            raise FileNotFoundError(f"사용자 디렉터리 없음: {path}")
        return path

    candidates = sorted(p for p in users_dir.iterdir() if p.is_dir())
    if not candidates:
        raise FileNotFoundError(f"users 디렉터리가 비어 있습니다: {users_dir}")
    if len(candidates) == 1:
        return candidates[0]
    raise RuntimeError(
        f"사용자 디렉터리가 {len(candidates)}개입니다. config.db.yaml 에 user_dir 를 지정하세요."
    )


def discover_paths(
    *,
    base_dir: Optional[Path] = None,
    user_dir_name: Optional[str] = None,
) -> KakaoPaths:
    if platform.system() != "Windows":
        raise RuntimeError(
            "Windows EDB 모드는 Windows에서 실행하거나 "
            "edb 파일 경로를 config에 직접 지정해야 합니다."
        )

    base = base_dir or default_kakao_base()
    users_dir = base / "users"
    user_dir = discover_user_dir(users_dir, user_dir_name)
    chat_data = user_dir / "chat_data"
    action_log = user_dir / "ActionLogDB.edb"
    return KakaoPaths(
        base_dir=base,
        users_dir=users_dir,
        user_dir=user_dir,
        chat_data_dir=chat_data,
        action_log_edb=action_log,
    )


def list_chatlog_edbs(chat_data_dir: Path) -> List[Path]:
    if not chat_data_dir.is_dir():
        return []
    return sorted(chat_data_dir.glob("chatLogs_*.edb"))


def chat_id_from_edb(path: Path) -> str:
    m = re.search(r"chatLogs_(\d+)\.edb$", path.name, re.I)
    if not m:
        raise ValueError(f"chatId 파싱 실패: {path}")
    return m.group(1)
