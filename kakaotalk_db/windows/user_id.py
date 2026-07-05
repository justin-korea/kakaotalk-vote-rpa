"""userId 복구 — ActionLogDB / chatLogs 무결성 검사."""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path
from typing import Callable, Optional

from kakaotalk_db.windows.crypto import (
    decrypt_edb_with_passphrase,
    is_sqlite,
    try_decrypt_chatlogs,
)
from kakaotalk_db.windows.paths import list_chatlog_edbs


def _query_userid_from_sqlite(db_bytes: bytes) -> Optional[str]:
    if not is_sqlite(db_bytes):
        return None
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp.write(db_bytes)
        tmp_path = tmp.name
    try:
        con = sqlite3.connect(tmp_path)
        cur = con.cursor()
        for sql in (
            "SELECT userid FROM Common LIMIT 1",
            "SELECT userId FROM Common LIMIT 1",
            "SELECT userid FROM common LIMIT 1",
        ):
            try:
                row = cur.execute(sql).fetchone()
                if row and row[0]:
                    return str(row[0])
            except sqlite3.Error:
                continue
        return None
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def recover_user_id_from_action_log(action_log_edb: Path) -> Optional[str]:
    """ActionLogDB.edb — Passphrase 'SIMON_IS_FREE' (논문 Type 7)."""
    if not action_log_edb.is_file():
        return None
    try:
        data = decrypt_edb_with_passphrase(str(action_log_edb), "SIMON_IS_FREE")
    except OSError:
        return None
    return _query_userid_from_sqlite(data)


def recover_user_id_from_chatlogs(
    chat_data_dir: Path,
    pragma: str,
    *,
    start: int = 1,
    end: int = 500_000_000,
    step: int = 1,
    on_progress: Optional[Callable[[int], None]] = None,
) -> Optional[str]:
    """chatLogs.edb 헤더 검증으로 userId 전수조사 (느림)."""
    edbs = list_chatlog_edbs(chat_data_dir)
    if not edbs:
        return None
    sample = edbs[0]
    for uid in range(start, end, step):
        if on_progress and uid % 10000 == 0:
            on_progress(uid)
        if try_decrypt_chatlogs(str(sample), pragma, str(uid)):
            return str(uid)
    return None


def recover_user_id(
    *,
    action_log_edb: Path,
    chat_data_dir: Path,
    pragma: str,
    configured_user_id: Optional[str] = None,
) -> str:
    if configured_user_id:
        return configured_user_id

    uid = recover_user_id_from_action_log(action_log_edb)
    if uid:
        return uid

    uid = recover_user_id_from_chatlogs(chat_data_dir, pragma)
    if uid:
        return uid

    raise RuntimeError(
        "userId를 찾지 못했습니다. config.db.yaml 에 user_id 를 지정하거나 "
        "ActionLogDB.edb 가 있는지 확인하세요."
    )
