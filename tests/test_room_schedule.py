"""DB 방 이름의 시작·종료 시각 파싱."""

import unittest
from datetime import datetime

from kakaotalk_rpa.room_registry import (
    RoomRecord,
    VoteSettings,
    _group_api_rooms,
    parse_room_schedule,
    vote_list_starts_at,
)


def _room(name: str, label: str | None = None) -> RoomRecord:
    return RoomRecord(name=name, votes=VoteSettings(), label=label)


class ParseRoomScheduleTest(unittest.TestCase):
    def test_triple_is_start_end_visit(self):
        windows = parse_room_schedule("⑤ 짧은저녁 18~21~23")
        self.assertEqual(len(windows), 1)
        self.assertEqual(windows[0].start.hour, 18)
        self.assertEqual(windows[0].end.hour, 21)
        self.assertEqual(windows[0].visit_deadline.hour, 23)

    def test_chained_pairs(self):
        heart = parse_room_schedule("⑨ 하트방 06~21, 21~23:55")
        self.assertEqual(heart[0].start.hour, 6)
        self.assertEqual(heart[0].end.hour, 21)
        self.assertEqual((heart[0].visit_deadline.hour, heart[0].visit_deadline.minute), (23, 55))

        two_min = parse_room_schedule("④ 2분방① 00~15 15~22")
        self.assertEqual(two_min[0].start.hour, 0)
        self.assertEqual(two_min[0].end.hour, 15)
        self.assertEqual(two_min[0].visit_deadline.hour, 22)

    def test_before_start_skips_open(self):
        room = _room("네이버 블로그 짧은 저녁타임 공감 1포", "⑤ 짧은저녁 18~21~23")
        early = datetime(2026, 11, 16, 15, 30)
        late = datetime(2026, 11, 16, 18, 0)
        self.assertEqual(vote_list_starts_at(room, now=early).hour, 18)
        self.assertIsNone(vote_list_starts_at(room, now=late))

    def test_midnight_start_is_already_open(self):
        room = _room("1포방", "① 1포방 00~14~22")
        self.assertIsNone(vote_list_starts_at(room, now=datetime(2026, 11, 16, 9, 0)))

    def test_no_schedule_does_not_skip(self):
        room = _room("이름만 있는 방")
        self.assertIsNone(vote_list_starts_at(room, now=datetime(2026, 11, 16, 8, 0)))

    def test_api_group_keeps_label(self):
        payload = _group_api_rooms(
            [
                {
                    "kakao_room_name": "네이버 블로그 짧은 저녁타임 공감 1포",
                    "room_name": "⑤ 짧은저녁 18~21~23",
                    "room_id": 3,
                    "title_pattern": "블로그 포스팅",
                    "end_time": "21:00",
                }
            ]
        )
        room = payload["rooms"][0]
        self.assertEqual(room["label"], "⑤ 짧은저녁 18~21~23")
        loaded = RoomRecord.from_dict(room)
        self.assertEqual(
            vote_list_starts_at(loaded, now=datetime(2026, 11, 16, 10, 0)).hour,
            18,
        )


if __name__ == "__main__":
    unittest.main()
