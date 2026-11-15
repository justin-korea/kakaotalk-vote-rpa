"""--roomlist 표시 순서가 room.seq를 따르는지 테스트."""

import unittest

from extract_votes import _room_list_entries
from kakaotalk_rpa.room_registry import RoomRecord, RoomRegistry, VoteSettings


def _room(name: str, seq: int | None) -> RoomRecord:
    return RoomRecord(name=name, votes=VoteSettings(title_patterns=[]), seq=seq)


class RoomListEntriesOrderTest(unittest.TestCase):
    def test_orders_by_seq_when_all_present(self):
        """배열 순서(등록 순서)와 무관하게 seq 오름차순으로 나와야 한다."""
        registry = RoomRegistry(
            rooms=[_room("나중 방(seq=1)", seq=1), _room("먼저 방(seq=2)", seq=2)]
        )
        entries = _room_list_entries(registry)
        names_in_order = [room.name for _rs, _vs, room, _p in entries]
        self.assertEqual(names_in_order, ["나중 방(seq=1)", "먼저 방(seq=2)"])

    def test_keeps_array_order_when_seq_missing(self):
        """일부라도 seq가 없으면(수동 rooms.json 등) 배열 순서를 그대로 쓴다."""
        registry = RoomRegistry(
            rooms=[_room("A", seq=None), _room("B", seq=None)]
        )
        entries = _room_list_entries(registry)
        names_in_order = [room.name for _rs, _vs, room, _p in entries]
        self.assertEqual(names_in_order, ["A", "B"])


if __name__ == "__main__":
    unittest.main()
