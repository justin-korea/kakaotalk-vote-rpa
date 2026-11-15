"""수동 모드 vote_title이 패턴별로 유일한지 — _find_prior_vote 오매칭 회귀 테스트."""

import unittest
from unittest.mock import patch

from extract_votes import _warn_on_vote_title_collisions
from kakaotalk_rpa.vote_extractor import _manual_vote_title
from kakaotalk_rpa.vote_merge import _find_prior_vote

ROOM = "네이버클립, 블로그, 티스토리  공감&댓글&체류"


class ManualVoteTitleTest(unittest.TestCase):
    def test_different_patterns_get_different_titles_even_when_narrowed_solo(self):
        """--roomlist/vote_id로 패턴 하나만 좁혀도(= multi가 항상 False),
        서로 다른 패턴은 서로 다른 vote_title이어야 한다."""
        title_41 = _manual_vote_title(ROOM, "참여 1* 공감+2분")
        title_42 = _manual_vote_title(ROOM, "참여 2* 공감+2분")
        self.assertNotEqual(title_41, title_42)

    def test_narrowed_pattern_does_not_match_other_patterns_prior_data(self):
        """41번 패턴으로 저장된 이전 결과가, 42번 패턴 조회에 잘못 매칭되면 안 된다."""
        prior_votes = [
            {
                "title_pattern": "참여 1* 공감+2분",
                "vote_title": _manual_vote_title(ROOM, "참여 1* 공감+2분"),
                "url_count": 122,
                "date": "2026-07-13",
            }
        ]
        vote_title_42 = _manual_vote_title(ROOM, "참여 2* 공감+2분")
        found = _find_prior_vote(prior_votes, pattern="참여 2* 공감+2분", vote_title=vote_title_42)
        self.assertIsNone(found)


class WarnOnVoteTitleCollisionsTest(unittest.TestCase):
    def test_warns_when_different_patterns_share_a_title(self):
        """이 검사가 없었다면 41/42 사고를 놓쳤을 상황을 그대로 재현."""
        votes = [
            {"title_pattern": "참여 1* 공감+2분", "vote_title": "방 (수동)"},
            {"title_pattern": "참여 2* 공감+2분", "vote_title": "방 (수동)"},
        ]
        with patch("builtins.print") as mock_print:
            _warn_on_vote_title_collisions(ROOM, votes)
        mock_print.assert_called_once()
        self.assertIn("경고", mock_print.call_args[0][0])

    def test_no_warning_for_normal_distinct_titles(self):
        votes = [
            {"title_pattern": "참여 1* 공감+2분", "vote_title": _manual_vote_title(ROOM, "참여 1* 공감+2분")},
            {"title_pattern": "참여 2* 공감+2분", "vote_title": _manual_vote_title(ROOM, "참여 2* 공감+2분")},
        ]
        with patch("builtins.print") as mock_print:
            _warn_on_vote_title_collisions(ROOM, votes)
        mock_print.assert_not_called()

    def test_no_warning_for_same_pattern_repeated(self):
        """같은 패턴(예: None, 단일 투표방)이 반복되는 정상 상황은 경고하지 않는다."""
        votes = [
            {"title_pattern": None, "vote_title": "방 (수동)"},
        ]
        with patch("builtins.print") as mock_print:
            _warn_on_vote_title_collisions(ROOM, votes)
        mock_print.assert_not_called()


if __name__ == "__main__":
    unittest.main()
