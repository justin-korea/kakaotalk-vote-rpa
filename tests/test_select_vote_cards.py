"""투표 후보 선정 — 대상 날짜와 종류(2분체류/댓글)를 구분한다."""

import unittest
from datetime import date, timedelta

from kakaotalk_rpa.chat_harvest import _vote_title_date, select_vote_cards
from kakaotalk_rpa.platform.win.talkboard import annotate_schedule_list_rows
from kakaotalk_rpa.room_registry import VoteSettings


def _cards(titles):
    return [((100.0, 100.0 + i * 86), t, 100.0 + i * 86) for i, t in enumerate(titles)]


def _titles(selected):
    return [t for _e, t in selected]


TODAY = date.today()
TOMORROW_LABEL = "11월 99일"  # 어떤 날짜와도 안 겹치는 "다른 날" 표기


def _kor(d):
    return f"{d.month}월 {d.day}일"


class VoteTitleDateTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(_vote_title_date("11월 15일 *참여 1* 공감+2분제류"), "11/15")
        self.assertEqual(_vote_title_date("Q 11/16 공감1 (투표와 동시에)"), "11/16")
        self.assertEqual(_vote_title_date("11월15읟 블로그 포스팅"), "11/15")
        self.assertEqual(_vote_title_date("11.23 공감1 림크 들리기"), "11/23")
        self.assertIsNone(_vote_title_date("*참여 1* 공감+2분제류"))


class SelectVoteCardsTest(unittest.TestCase):
    def _settings(self, patterns):
        return VoteSettings(title_patterns=patterns, count=len(patterns), target_date="today")

    def test_picks_target_date_not_topmost(self):
        # 2026-11-15 실측 OCR 원문 형태 — 맨 위는 다른 날(내일) 투표
        today = _kor(TODAY)
        titles = [
            f"{TOMORROW_LABEL} *참여 3* 공감+2분제류",
            f"{TOMORROW_LABEL} *참여 2十 공감+2분제류",
            f"{TOMORROW_LABEL} *참여 1* 공감+2분제류",
            f"{today} *클립법 1란*공감+덧글",
            f"{today} 출참여2*공감+:것글 인원30명마감",
            f"{today} *참여1출공감+덧글 인원30명마감",
            f"{today} *참여 3* 공감+2분제류",
            f"{today} *참여 2十 공감+2분제류",
            f"{today} *참여 1* 공감+2분제류",
        ]
        got = _titles(
            select_vote_cards(
                _cards(titles),
                self._settings(["참여 1* 공감+2분", "참여 2* 공감+2분", "참여 3* 공감+2분"]),
            )
        )
        self.assertEqual(
            got,
            [
                f"{today} *참여 1* 공감+2분제류",
                f"{today} *참여 2十 공감+2분제류",
                f"{today} *참여 3* 공감+2분제류",
            ],
        )

    def test_only_other_day_visible_selects_nothing(self):
        titles = [f"{TOMORROW_LABEL} 공감1 (투표)", f"{TOMORROW_LABEL} 공감2 (투표)"]
        self.assertEqual(
            select_vote_cards(_cards(titles), self._settings(["공감1", "공감2"])), []
        )

    def test_undated_title_is_fallback_only(self):
        today = _kor(TODAY)
        titles = [f"{TOMORROW_LABEL} 공감1 (투표)", "공감1 (투표)", f"{today} 공감2 (투표)"]
        got = _titles(select_vote_cards(_cards(titles), self._settings(["공감1", "공감2"])))
        self.assertEqual(got, ["공감1 (투표)", f"{today} 공감2 (투표)"])

    def test_no_dates_anywhere_keeps_old_behaviour(self):
        titles = ["공감2 (투표)", "공감1 (투표)"]
        got = _titles(select_vote_cards(_cards(titles), self._settings(["공감1", "공감2"])))
        self.assertEqual(got, ["공감1 (투표)", "공감2 (투표)"])

    def test_schedule_picks_the_lower_same_day_card(self):
        label = f"{TODAY.month:02d}/{TODAY.day:02d}"
        older = f"{label} 하트만 링크는 최대 2개 오전"
        newer = f"{label} 하트만 링크는 최대 2개"
        titles = [older, newer]
        settings = VoteSettings(title_patterns=["최대 2개"], count=1, target_date="today")
        self.assertEqual(
            _titles(select_vote_cards(_cards(titles), settings, newest_at_bottom=True)),
            [newer],
        )
        self.assertEqual(
            _titles(select_vote_cards(_cards(titles), settings)),
            [older],
        )

    def test_schedule_date_only_title_without_vote_name(self):
        # 1·2·3포 일정은 '공감&투표'가 없고 '11월 23일 월요일'만 있다.
        title = f"{TODAY.month}월 {TODAY.day}일 월요일"
        older = f"{TODAY.month}월 {TODAY.day - 1 if TODAY.day > 1 else 1}일 금요일"
        settings = VoteSettings(title_patterns=["공감&투표"], count=1, target_date="today")
        self.assertEqual(
            _titles(
                select_vote_cards(
                    _cards([older, title]), settings, newest_at_bottom=True
                )
            ),
            [title],
        )
        named = f"{TODAY.month:02d}/{TODAY.day:02d} 공감1 링크 참여"
        plain = f"{TODAY.month:02d}/{TODAY.day:02d} 월요일"
        named_settings = VoteSettings(title_patterns=["공감1"], count=1, target_date="today")
        self.assertEqual(
            _titles(
                select_vote_cards(
                    _cards([named, plain]), named_settings, newest_at_bottom=True
                )
            ),
            [named],
        )

    def test_schedule_dot_date_keeps_both_same_day_rows(self):
        # 달달 일정: 점 날짜는 하루의 첫 줄에만 있고 공감2에는 날짜가 없다.
        prev = TODAY - timedelta(days=1)
        rows = [
            f"{prev.month}.{prev.day:02d} 공감1 링크 들리기",
            "일요일 하루 종일",
            "공감2 링크 들리기",
            "하루 종일",
            "블로그:것글1 링크 들리기",
            f"{TODAY.month}.{TODAY.day:02d} 공감1 림크 들리기",
            "하루 종일",
            "공감2 림크 들리기",
            "하루 종일",
            "(!) 게시물 저장주기 안내",
        ]
        titled = [title for _i, title in annotate_schedule_list_rows(rows, ["공감1", "공감2"])]
        got = _titles(
            select_vote_cards(
                _cards(titled),
                self._settings(["공감1", "공감2"]),
                newest_at_bottom=True,
            )
        )
        self.assertEqual(
            got,
            [
                f"{TODAY.month}.{TODAY.day:02d} 공감1 림크 들리기",
                f"{TODAY.month:02d}/{TODAY.day:02d} 공감2 림크 들리기",
            ],
        )

    def test_single_vote_room_slash_date(self):
        label = f"{TODAY.month:02d}/{TODAY.day:02d}"
        titles = ["01/01 월요일 공감&투표", f"{label} 일요일 공감&투표"]
        settings = VoteSettings(title_patterns=["공감&투표"], count=1, target_date="today")
        self.assertEqual(
            _titles(select_vote_cards(_cards(titles), settings)), [f"{label} 일요일 공감&투표"]
        )


if __name__ == "__main__":
    unittest.main()
