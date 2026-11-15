"""투표 목록 제목 판별 — 패턴 지정 방은 '공감'/'투표' 글자를 요구하지 않는다."""

import unittest

from kakaotalk_rpa.platform.win.talkboard import is_vote_list_title


class VoteListTitleTest(unittest.TestCase):
    def test_pattern_room_without_keywords(self):
        # 2026-11-15 실측 OCR 원문(아이콘이 'Q'로 읽힘)
        text = "Q 11월15일 블로그 포스팅 클립 리스 가능"
        self.assertTrue(is_vote_list_title(text, ["블로그 포스팅"]))
        self.assertFalse(is_vote_list_title(text, ["공감&투표"]))

    def test_non_title_rows_still_rejected_with_pattern(self):
        for text in ("146경 참여 • 미참여", "2026년 11월 15일 오후 1100 종료", "종료된 투표"):
            self.assertFalse(is_vote_list_title(text, ["블로그 포스팅"]), text)

    def test_existing_behaviour_unchanged(self):
        self.assertTrue(is_vote_list_title("07/08 수요일 공감&투표", ["공감&투표"]))
        self.assertTrue(is_vote_list_title("07/08 수요일 공감&투표"))
        # 패턴 없이는 지금처럼 '공감'/'투표'가 있어야 한다
        self.assertFalse(is_vote_list_title("11월15일 블로그 포스팅 클립 티스 가능"))

class NoticeVoteTitleTest(unittest.TestCase):
    # 2026-11-15 실측 공지 목록 OCR 원문
    ROWS = [
        ("11월15일 블로그 포스팅 클립 리스 가능", 150.0, 100.0),
        ("4시간 전 • 운영진1 • 덧글 151", 120.0, 120.0),
        ("빠 [ 저녁Et임 품앗이방 공지 1", 130.0, 170.0),
        ("10월 31일 오후 11.04 • 운영진1 • 덧글 43", 140.0, 190.0),
        ("11월14일 블로그 포스팅 클립 리스 가능", 150.0, 240.0),
        ("11월 14일 오후 539 • 운영진1 • 덧글 139", 140.0, 260.0),
    ]

    def _pick(self, rows, patterns, labels):
        from kakaotalk_rpa.platform.win.talkboard import pick_notice_vote_title

        return pick_notice_vote_title(rows, patterns, labels)

    def test_picks_only_the_target_date_title(self):
        self.assertEqual(
            self._pick(self.ROWS, ["블로그 포스팅"], ("11/15", "11/15")), self.ROWS[0]
        )
        self.assertEqual(
            self._pick(self.ROWS, ["블로그 포스팅"], ("11/14", "11/14")), self.ROWS[4]
        )

    def test_none_when_missing_ambiguous_or_unconfigured(self):
        self.assertIsNone(self._pick(self.ROWS, ["블로그 포스팅"], ("11/16", "11/16")))
        self.assertIsNone(self._pick(self.ROWS, ["공감&투표"], ("11/15", "11/15")))
        self.assertIsNone(self._pick(self.ROWS, [], ("11/15", "11/15")))
        self.assertIsNone(self._pick(self.ROWS, ["블로그 포스팅"], ()))
        # 같은 날짜·패턴 제목이 둘이면(투표 여러 개) 고르지 않는다
        dup = self.ROWS + [("11월15일 블로그 포스팅 2부", 150.0, 300.0)]
        self.assertIsNone(self._pick(dup, ["블로그 포스팅"], ("11/15", "11/15")))

    def test_slash_date_title(self):
        rows = [("11/15 일요일 공감&투표", 100.0, 90.0), ("11/14 토요일 공감&투표", 100.0, 200.0)]
        self.assertEqual(self._pick(rows, ["공감&투표"], ("11/15", "11/15")), rows[0])


class NoticeScreenDetectionTest(unittest.TestCase):
    def test_misread_comment_word_still_counts_as_notice(self):
        from kakaotalk_rpa.platform.win.talkboard import (
            _count_notice_list_markers,
            infer_feed_list_kind,
        )

        # 2026-11-15 실측 — 4번 방 공지 목록. "댓글"이 전부 "덧글"로 읽혔다.
        texts = [
            "10월 31일 오후 10.09 • 운영진1 • 덧글 74",
            "11월 12일 *참여 2* 공감+2분제류",
            "11월 11일 오후 10.03 • 방장 • 덧글 131",
            "9월 30일 오후 10.04 • 운영진1 • 덧글 156",
        ]
        self.assertEqual(_count_notice_list_markers(texts), 3)
        self.assertEqual(infer_feed_list_kind(texts), "notice")
        # 투표 목록(참여 배지)은 그대로 투표 목록으로 본다
        self.assertEqual(
            infer_feed_list_kind(["146명 참여 • 미참여", "132명 참여 • 참여완료"]), "vote_list"
        )


class DetailDateTest(unittest.TestCase):
    def test_korean_date_with_misread_il(self):
        from kakaotalk_rpa.platform.win.talkboard import _extract_vote_title_dates

        # 2026-11-15 실측 상세 화면 OCR 원문
        texts = [
            "(9 투표가 1시간 후에 종료됩니다.",
            "11월15읟 블로그 포스팅, 클립, 티스 가능",
            "(1) 참여 (PM.6시 시작/9시 마감)",
        ]
        self.assertEqual(_extract_vote_title_dates(texts), ["11/15"])
        self.assertEqual(_extract_vote_title_dates(["7월 7일 공감 투표"]), ["07/07"])
        self.assertEqual(_extract_vote_title_dates(["07/10 금요일 공감&투표"]), ["07/10"])


if __name__ == "__main__":
    unittest.main()
