import unittest

from extract_votes import _narrow_room_to_pattern
from kakaotalk_rpa.room_registry import (
    BOARD_TAB_SCHEDULE,
    BOARD_TAB_VOTE,
    RoomRecord,
    VoteSettings,
    apply_board_tabs,
)


class BoardTabTest(unittest.TestCase):
    def test_defaults_follow_room_id(self):
        payload = apply_board_tabs(
            {
                "rooms": [
                    {
                        "name": "1포",
                        "votes": {
                            "title_patterns": ["공감&투표"],
                            "room_ids": [4],
                        },
                    },
                    {
                        "name": "2분",
                        "votes": {
                            "title_patterns": ["참여 1", "참여 2", "참여 3"],
                            "room_ids": [10, 11, 12],
                        },
                    },
                    {
                        "name": "달달",
                        "votes": {
                            "title_patterns": ["공감1", "공감2"],
                            "room_ids": [2, 13],
                        },
                    },
                    {
                        "name": "저녁",
                        "votes": {
                            "title_patterns": ["블로그 포스팅"],
                            "room_ids": [3],
                        },
                    },
                    {
                        "name": "하트",
                        "votes": {
                            "title_patterns": ["최대 2개"],
                            "room_ids": [9],
                        },
                    },
                ]
            }
        )
        tabs = {
            room["name"]: room["votes"]["board_tabs"] for room in payload["rooms"]
        }
        self.assertEqual(tabs["1포"], [BOARD_TAB_SCHEDULE])
        self.assertEqual(tabs["2분"], [BOARD_TAB_VOTE, BOARD_TAB_VOTE, BOARD_TAB_VOTE])
        self.assertEqual(tabs["달달"], [BOARD_TAB_SCHEDULE, BOARD_TAB_SCHEDULE])
        self.assertEqual(tabs["저녁"], [BOARD_TAB_VOTE])
        self.assertEqual(tabs["하트"], [BOARD_TAB_SCHEDULE])

    def test_saved_choice_overrides_default(self):
        saved = {
            "rooms": [
                {
                    "votes": {
                        "room_ids": [4],
                        "board_tabs": ["vote"],
                    }
                }
            ]
        }
        payload = apply_board_tabs(
            {
                "rooms": [
                    {
                        "name": "1포",
                        "votes": {
                            "title_patterns": ["공감&투표"],
                            "room_ids": [4],
                        },
                    }
                ]
            },
            saved,
        )
        self.assertEqual(payload["rooms"][0]["votes"]["board_tabs"], ["vote"])

    def test_missing_field_uses_room_id_default(self):
        settings = VoteSettings.from_dict(
            {"title_patterns": ["공감1", "공감2"], "room_ids": [2, 13]}
        )
        self.assertEqual(settings.board_tab_for_index(0), BOARD_TAB_SCHEDULE)
        self.assertEqual(settings.board_tab_for_index(1), BOARD_TAB_SCHEDULE)

    def test_narrow_keeps_that_votes_tab(self):
        room = RoomRecord(
            name="달달",
            votes=VoteSettings(
                title_patterns=["공감1", "공감2"],
                board_tabs=["schedule", "vote"],
                end_times=["17:00", "17:00"],
                room_ids=[2, 13],
                count=2,
            ),
        )
        narrowed = _narrow_room_to_pattern(room, "공감2")
        self.assertEqual(narrowed.votes.title_patterns, ["공감2"])
        self.assertEqual(narrowed.votes.board_tab_for_index(0), BOARD_TAB_VOTE)
        self.assertEqual(narrowed.votes.end_times, ["17:00"])


if __name__ == "__main__":
    unittest.main()
