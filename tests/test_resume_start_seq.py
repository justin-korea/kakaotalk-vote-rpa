"""이어서 추출 시작 순번 — 놓치지 않는 쪽(더 작은 값)으로 정한다."""

import unittest

from kakaotalk_rpa.vote_merge import merged_max_seq, resume_start_seq


class ResumeStartSeqTest(unittest.TestCase):
    def test_legacy_data_uses_url_count(self):
        self.assertEqual(resume_start_seq({"urls": ["a"] * 61}, ["a"] * 61), 62)
        self.assertEqual(resume_start_seq(None, ["a"] * 3), 4)

    def test_multi_url_comments_do_not_skip_new_comments(self):
        # 댓글 55개가 URL 109개를 올린 방 — 다음 새 댓글은 56번이다.
        prior = {"max_seq_seen": 55}
        self.assertEqual(resume_start_seq(prior, ["u"] * 109), 56)

    def test_bogus_huge_seq_does_not_push_start_forward(self):
        # "2024 ..."처럼 순번으로 잘못 읽힌 큰 숫자가 저장돼 있어도 URL 개수 기준을 넘지 않는다.
        prior = {"max_seq_seen": 2024}
        self.assertEqual(resume_start_seq(prior, ["u"] * 40), 41)

    def test_invalid_stored_value_is_ignored(self):
        for bad in (None, 0, -3, "57"):
            self.assertEqual(resume_start_seq({"max_seq_seen": bad}, ["u"] * 10), 11)


class MergedMaxSeqTest(unittest.TestCase):
    def test_takes_this_run_and_previous_when_resuming(self):
        self.assertEqual(
            merged_max_seq({"max_seq_seen": 60}, {"seq_range": [51, 67]}, accumulate=True), 67
        )
        self.assertEqual(
            merged_max_seq({"max_seq_seen": 80}, {"seq_range": [51, 67]}, accumulate=True), 80
        )

    def test_fresh_run_ignores_previous(self):
        self.assertEqual(
            merged_max_seq({"max_seq_seen": 80}, {"seq_range": [1, 67]}, accumulate=False), 67
        )

    def test_unknown(self):
        self.assertIsNone(merged_max_seq(None, {"seq_range": None}, accumulate=True))
        self.assertIsNone(merged_max_seq(None, None, accumulate=False))


if __name__ == "__main__":
    unittest.main()
