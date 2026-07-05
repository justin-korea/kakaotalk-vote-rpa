"""복호화된 EDB SQLite 조회 — 채팅방·메시지·URL."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from kakaotalk_db.windows.crypto import (
    decrypt_chatlogs_edb,
    decrypt_edb_with_passphrase,
    generate_pragmas,
    is_sqlite,
    try_decrypt_chatlogs,
)
from kakaotalk_db.windows.device import DeviceInfo, load_device_info
from kakaotalk_db.windows.paths import KakaoPaths, chat_id_from_edb, discover_paths, list_chatlog_edbs
from kakaotalk_db.windows.user_id import recover_user_id
from kakaotalk_rpa.url_extractor import extract_urls_from_texts


@dataclass
class ChatRoom:
    chat_id: str
    title: str
    raw: Dict[str, Any]


@dataclass
class MessageRecord:
    log_id: Optional[int]
    msg_type: Optional[int]
    author_id: Optional[str]
    message: str
    attachment: str
    sent_at: Optional[int]


class SqliteSession:
    def __init__(self, db_bytes: bytes):
        if not is_sqlite(db_bytes):
            raise ValueError("유효한 SQLite DB가 아닙니다.")
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.write(db_bytes)
        tmp.close()
        self._path = tmp.name
        self.conn = sqlite3.connect(self._path)
        self.conn.row_factory = sqlite3.Row

    def close(self) -> None:
        self.conn.close()
        Path(self._path).unlink(missing_ok=True)

    def tables(self) -> List[str]:
        rows = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        return [r[0] for r in rows]

    def query(self, sql: str, params: Sequence[Any] = ()) -> List[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()


class KakaoWindowsReader:
    def __init__(
        self,
        paths: KakaoPaths,
        device: DeviceInfo,
        user_id: str,
        pragma: str,
    ):
        self.paths = paths
        self.device = device
        self.user_id = user_id
        self.pragma = pragma

    @classmethod
    def from_config(cls, cfg: Dict[str, Any]) -> "KakaoWindowsReader":
        base = Path(cfg["kakao_base"]) if cfg.get("kakao_base") else None
        paths = discover_paths(base_dir=base, user_dir_name=cfg.get("user_dir"))

        dev_cfg = cfg.get("device") or {}
        device = load_device_info(
            uuid=dev_cfg.get("uuid"),
            model_name=dev_cfg.get("model_name"),
            serial_number=dev_cfg.get("serial_number"),
        )

        pragmas = generate_pragmas(device.uuid, device.model_name, device.serial_number)
        pragma = cfg.get("pragma") or pragmas[0]

        user_id = recover_user_id(
            action_log_edb=paths.action_log_edb,
            chat_data_dir=paths.chat_data_dir,
            pragma=pragma,
            configured_user_id=cfg.get("user_id"),
        )

        reader = cls(paths, device, user_id, pragma)

        if cfg.get("pragma"):
            return reader

        sample_edbs = list_chatlog_edbs(paths.chat_data_dir)
        if sample_edbs:
            for p in pragmas:
                if try_decrypt_chatlogs(str(sample_edbs[0]), p, user_id):
                    reader.pragma = p
                    break
        return reader

    def _open_edb(self, edb_path: Path, *, passphrase: Optional[str] = None) -> SqliteSession:
        if passphrase:
            raw = decrypt_edb_with_passphrase(str(edb_path), passphrase)
        else:
            raw = decrypt_chatlogs_edb(str(edb_path), self.pragma, self.user_id)
        return SqliteSession(raw)

    def list_rooms(self) -> List[ChatRoom]:
        chatlist = self.paths.user_dir / "chatListInfo.edb"
        if not chatlist.is_file():
            return [
                ChatRoom(chat_id=chat_id_from_edb(p), title=p.stem, raw={})
                for p in list_chatlog_edbs(self.paths.chat_data_dir)
            ]

        session = self._open_edb(chatlist)
        try:
            rooms: List[ChatRoom] = []
            if "chatRoomList" in session.tables():
                for row in session.query(
                    "SELECT chatId, chatRoomTitle FROM chatRoomList"
                ):
                    rooms.append(
                        ChatRoom(
                            chat_id=str(row["chatId"]),
                            title=str(row["chatRoomTitle"] or ""),
                            raw=dict(row),
                        )
                    )
            elif "chatMetas" in session.tables():
                for row in session.query("SELECT chaId, content FROM chatMetas"):
                    title = str(row["content"] or "")
                    try:
                        meta = json.loads(title)
                        title = meta.get("name") or meta.get("title") or title
                    except (json.JSONDecodeError, TypeError):
                        pass
                    rooms.append(
                        ChatRoom(
                            chat_id=str(row["chaId"]),
                            title=title,
                            raw=dict(row),
                        )
                    )
            return rooms
        finally:
            session.close()

    def find_room(self, name_contains: str) -> ChatRoom:
        needle = name_contains.lower()
        matches = [r for r in self.list_rooms() if needle in r.title.lower()]
        if not matches:
            raise RuntimeError(f"채팅방을 찾지 못했습니다: {name_contains!r}")
        if len(matches) > 1:
            matches.sort(key=lambda r: len(r.title))
        return matches[0]

    def read_messages(self, chat_id: str) -> List[MessageRecord]:
        edb = self.paths.chat_data_dir / f"chatLogs_{chat_id}.edb"
        if not edb.is_file():
            raise FileNotFoundError(f"chatLogs 없음: {edb}")

        session = self._open_edb(edb)
        try:
            if "chatLogs" not in session.tables():
                raise RuntimeError(f"chatLogs 테이블 없음: {edb.name}")

            rows = session.query(
                """
                SELECT logId, type, authorId, message, attachment, sentAt
                FROM chatLogs
                ORDER BY sentAt
                """
            )
            out: List[MessageRecord] = []
            for row in rows:
                out.append(
                    MessageRecord(
                        log_id=row["logId"],
                        msg_type=row["type"],
                        author_id=str(row["authorId"]) if row["authorId"] is not None else None,
                        message=str(row["message"] or ""),
                        attachment=str(row["attachment"] or ""),
                        sent_at=row["sentAt"],
                    )
                )
            return out
        finally:
            session.close()

    def extract_urls(
        self,
        *,
        room_name_contains: str,
        vote_title_contains: Optional[str] = None,
    ) -> Dict[str, Any]:
        room = self.find_room(room_name_contains)
        messages = self.read_messages(room.chat_id)

        vote_needle = (vote_title_contains or "").lower()
        collected_texts: List[str] = []
        vote_hits: List[str] = []
        matched_messages: List[Dict[str, Any]] = []

        for msg in messages:
            blob = "\n".join([msg.message, msg.attachment])
            if vote_needle and vote_needle not in blob.lower():
                continue
            if vote_needle:
                vote_hits.append(blob[:300])
            collected_texts.append(blob)
            urls = extract_urls_from_texts([blob])
            if urls or vote_needle:
                matched_messages.append(
                    {
                        "log_id": msg.log_id,
                        "type": msg.msg_type,
                        "sent_at": msg.sent_at,
                        "urls": urls,
                        "preview": blob[:200],
                    }
                )

        all_urls = extract_urls_from_texts(collected_texts)
        return {
            "room": {"chat_id": room.chat_id, "title": room.title},
            "vote_filter": vote_title_contains,
            "message_count": len(messages),
            "matched_message_count": len(matched_messages),
            "vote_hits": vote_hits[:10],
            "urls": all_urls,
            "messages": matched_messages,
            "user_id": self.user_id,
            "pragma_prefix": self.pragma[:24] + "...",
        }
