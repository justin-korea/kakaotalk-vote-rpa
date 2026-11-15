"""CLI --room 숫자(투표고유번호) 해석 테스트."""

import argparse
import unittest

from kakaotalk_rpa.room_registry import RoomRecord, RoomRegistry, VoteSettings

import extract_votes


def _registry_two_rooms() -> RoomRegistry:
    """방 2개 — 1번방 패턴 1개(11), 2번방 패턴 2개(21, 22)."""
    r1 = RoomRecord(name="방A", seq=1, votes=VoteSettings(title_patterns=["p1"], count=1))
    r2 = RoomRecord(
        name="방B",
        seq=2,
        votes=VoteSettings(title_patterns=["p2a", "p2b"], count=2),
    )
    return RoomRegistry(rooms=[r1, r2])


class ResolveRoomsFromArgsTest(unittest.TestCase):
    def test_positional_vote_id(self):
        reg = _registry_two_rooms()
        args = argparse.Namespace(vote_id=22, roomlist=False, room=None, pattern=None)
        rooms, rc = extract_votes._resolve_rooms_from_args(reg, args)
        self.assertEqual(rc, 0)
        self.assertIsNotNone(rooms)
        assert rooms is not None
        self.assertEqual(rooms[0].votes.title_patterns, ["p2b"])

    def test_room_numeric_as_vote_id(self):
        reg = _registry_two_rooms()
        args = argparse.Namespace(vote_id=None, roomlist=False, room="22", pattern=None)
        rooms, rc = extract_votes._resolve_rooms_from_args(reg, args)
        self.assertEqual(rc, 0)
        assert rooms is not None
        self.assertEqual(rooms[0].votes.title_patterns, ["p2b"])

    def test_room_numeric_unknown_id(self):
        reg = _registry_two_rooms()
        args = argparse.Namespace(vote_id=None, roomlist=False, room="99", pattern=None)
        rooms, rc = extract_votes._resolve_rooms_from_args(reg, args)
        self.assertEqual(rc, 1)
        self.assertIsNone(rooms)


if __name__ == "__main__":
    unittest.main()
