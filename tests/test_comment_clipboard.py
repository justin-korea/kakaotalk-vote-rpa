"""댓글 클립보드 복사 — 원문 파싱·화면 훑기 로직 테스트(실제 마우스/클립보드 없음)."""

import unittest
from unittest.mock import patch

from kakaotalk_rpa.platform.win import comment_clipboard as cc


class ParseCommentTest(unittest.TestCase):
    def test_blog_comment(self):
        seq, urls = cc.parse_comment(
            "3 1 https://m.blog.naver.com/sunny1982_/223314248584 피치"
        )
        self.assertEqual(seq, 3)
        self.assertEqual(urls, ["https://m.blog.naver.com/sunny1982_/223314248584"])

    def test_clip_comment_keeps_full_query(self):
        url = (
            "https://m.naver.com/shorts/?serviceType=CLIP&mediaType=VOD"
            "&mediaId=371A6965CC57B9E82BF75508428F425CE66C&recType=AIRS"
            "&h=V1.fc4beb154621469f"
        )
        seq, urls = cc.parse_comment(f"4 1 {url} sunny")
        self.assertEqual(seq, 4)
        self.assertEqual(urls, [url])

    def test_seq_with_suffix_and_no_seq(self):
        self.assertEqual(cc.parse_comment("12-1 https://naver.me/FZo67OQz")[0], 12)
        self.assertEqual(
            cc.parse_comment("43.   1\r\n\r\nhttps://naver.me/GRDNKE3n\r\n자유해피"),
            (43, ["https://naver.me/GRDNKE3n"]),
        )
        self.assertEqual(
            cc.parse_comment("https://m.blog.naver.com/a/223314248584 닉"),
            (None, ["https://m.blog.naver.com/a/223314248584"]),
        )
        self.assertEqual(cc.parse_comment("2024년 화이팅"), (None, []))

    def test_seq_after_nickname(self):
        # 닉네임이 먼저 오는 방(2026-11-15~16 실측 원문)
        cases = {
            "지니 134\r\nhttps://m.blog.naver.com/enpin_3476/224477732212": 134,
            "호빵맨 131  체류만\r\nhttps://m.blog.naver.com/ecom2011/224469725198?referrerCode=1": 131,
            "말말 132\r\n\r\nhttps://m.blog.naver.com/hahamimig/224106695412": 132,
            "하밍구에오 133 https://blog.naver.com/abab991219/224474254641": 133,
            "슈니몽 130\r\nhttps://m.blog.naver.com/winterade/224447793662": 130,
            "송자매맘 7. https://naver.me/5K6RjChg": 7,
        }
        for text, want in cases.items():
            self.assertEqual(cc.parse_comment(text)[0], want, text)

    def test_seq_attached_to_nickname(self):
        # 2026-11-16 4번 방 실측 원문 — 닉네임에 순번을 바로 붙여 씀
        cases = {
            "요이월드208\r\n\r\nhttps://m.blog.naver.com/wannab_bobi/224479134352": 208,
            "찐하178   https://blog.naver.com/PostView.naver?blogId=handani": 178,
            "링구215\r\n\r\nhttps://m.blog.naver.com/inkyung0915/224478943812": 215,
            "쩡지오니220  https://blog.naver.com/PostView.naver?blogId=leeleene&logNo=1": 220,
            "콩순이 207 https://m.blog.naver.com/qkrgkdud325/224332879005": 207,
            "똥꼬발랄남매맘 224\r\nhttps://blog.naver.com/gyeowoori/224478664596": 224,
            "아빠는 짐꾼 168 \r\nhttps://m.blog.naver.com/jo": 168,
        }
        for text, want in cases.items():
            self.assertEqual(cc.parse_comment(text)[0], want, text)
        self.assertIsNone(cc.parse_comment("마감")[0])

    def test_numbers_that_are_not_a_seq(self):
        # 닉네임에 붙은 숫자, 둘째 줄의 숫자, URL 속 숫자는 순번이 아니다
        for text in (
            "꼼됴2\r\nhttps://blog.naver.com/ddkk_hp182023/224478147962",
            "오늘도 화이팅\r\n12 번째 글입니다 https://m.blog.naver.com/a/223314248584",
            "https://m.blog.naver.com/a/223314248584 닉",
            "2024년 화이팅",
            "강아지랑/챱챱 https://blog.naver.com/officeworknet77/224478315655",
        ):
            self.assertIsNone(cc.parse_comment(text)[0], text)
        # 맨 앞 순번 형식은 그대로 맨 앞 숫자를 쓴다(둘째 숫자는 개수)
        self.assertEqual(cc.parse_comment("45 1 https://m.blog.naver.com/a/1 닉")[0], 45)
        self.assertEqual(cc.parse_comment("14  1 강아지랑\r\nhttps://blog.naver.com/f/2")[0], 14)

    def test_seq_with_sub_number_formats(self):
        # 2026-11-16 실사용 화면에서 읽힌 원문 — 예전엔 순번을 못 읽어 누락 구간으로 보고됨
        cases = {
            "3.1노오랑\r\nhttps://naver.me/5LQ6l1bo": 3,
            "4.2 감자\r\nhttps://naver.me/xUZ5fR3Y": 4,
            "10/1. 워니\r\nhttps://m.blog.naver.com/cys2607/224468291966": 10,
            "38/3 오셋비하나\r\nhttps://blog.naver.com/gksqkseh100/224": 38,
            "14  1 강아지랑\r\nhttps://blog.naver.com/formfomox/224418718760": 14,
            "2 1 여름의숲 \r\nhttps://m.blog.naver.com/PostView.naver?blogId=q": 2,
        }
        for text, want in cases.items():
            self.assertEqual(cc.parse_comment(text)[0], want, text)

    def test_two_urls_in_one_comment(self):
        _seq, urls = cc.parse_comment(
            "7 https://m.blog.naver.com/a/223314248584\nhttps://naver.me/FZo67OQz 닉"
        )
        self.assertEqual(
            urls, ["https://m.blog.naver.com/a/223314248584", "https://naver.me/FZo67OQz"]
        )


class ScanCommentsInViewTest(unittest.TestCase):
    def test_stops_after_two_consecutive_known_comments(self):
        bodies = [(100 + i * 80, 115 + i * 80, f"{i + 1} https://x/{i}") for i in range(9)]
        texts = [b[2] for b in bodies]
        # 화면이 그대로면(전부 이미 읽음) 맨 아래 2개만 확인하고 멈춘다
        out, _, probed = self._scan(bodies, known=set(texts))
        self.assertEqual(out, texts[-2:])
        self.assertTrue(all(y >= bodies[-2][0] - 15 for y in probed))
        # 아래쪽 3개가 새 댓글이면 그 3개 + 이미 읽은 2개까지만 읽는다
        out, _, _ = self._scan(bodies, known=set(texts[:6]))
        self.assertEqual(out, texts[4:])

    def test_resume_stops_after_two_consecutive_old_seq_comments(self):
        bodies = [(100 + i * 80, 115 + i * 80, f"{i + 1} https://x/{i}") for i in range(9)]
        texts = [b[2] for b in bodies]

        def is_old(text):
            return cc.parse_comment(text)[0] < 8  # 8번부터가 새 구간

        # 화면 전체가 이미 받은 구간이면 맨 아래 2개만 읽고 멈춘다
        out, _, _ = self._scan(bodies[:7], is_old=is_old)
        self.assertEqual(out, texts[5:7])
        # 새 댓글(8·9번)은 전부 읽고, 그 위 이미 받은 2개에서 멈춘다
        out, _, _ = self._scan(bodies, is_old=is_old)
        self.assertEqual(out, texts[5:])

    def test_first_probe_is_retried_when_window_was_not_foreground(self):
        # 톡게시판이 맨 앞 창이 아니면 첫 우클릭은 메뉴 없이 창만 활성화될 수 있다
        calls = []

        def copy_at(_x, y):
            calls.append(y)
            if len(calls) == 1:
                return None
            return "1 https://a" if y >= 80 else None

        with patch.object(cc.win32gui, "GetWindowRect", return_value=(0, 0, 400, 100)), \
             patch.object(cc, "copy_comment_at", side_effect=copy_at), \
             patch.object(cc, "_is_post_window_at", return_value=True), \
             patch.object(cc, "_ensure_on_top", return_value=False), \
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            out = cc.scan_comments_in_view(1)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(out, ["1 https://a"])

    def _scan(self, bodies, *, covered=(), known=(), is_old=None):
        """bodies: [(y_start, y_end, text)] — 그 y 범위에서만 메뉴가 뜬다고 가정."""
        clip = {"value": "사용자 클립보드"}
        probed = []

        def copy_at(_x, y):
            probed.append(y)
            for y0, y1, text in bodies:
                if y0 <= y < y1:
                    clip["value"] = text
                    return text
            return None

        def is_post(_x, y):
            return not any(y0 <= y < y1 for y0, y1 in covered)

        with patch.object(cc.win32gui, "GetWindowRect", return_value=(1000, 0, 1436, 890)), \
             patch.object(cc, "copy_comment_at", side_effect=copy_at), \
             patch.object(cc, "_is_post_window_at", side_effect=is_post), \
             patch.object(cc, "_ensure_on_top", return_value=True), \
             patch.object(cc, "_clip_get", side_effect=lambda: clip["value"]), \
             patch.object(cc, "_clip_set", side_effect=lambda v: clip.update(value=v)):
            out = cc.scan_comments_in_view(123, known=known, is_old=is_old)
        return out, clip["value"], probed

    def test_reads_each_comment_once_in_order(self):
        bodies = [
            (500, 530, "3 1 https://a 피치"),       # 두 줄짜리
            (595, 640, "4 1 https://b sunny"),      # 세 줄짜리
            (705, 720, "5 2 https://c 춍춍"),       # 한 줄짜리
        ]
        out, clip, _ = self._scan(bodies)
        self.assertEqual(out, [b[2] for b in bodies])
        self.assertEqual(clip, "사용자 클립보드")

    def test_single_line_comments_with_minimum_gap_are_not_skipped(self):
        # 본문 한 줄(15px) + 닉네임·시간 줄(65px) 간격으로 촘촘히 놓인 경우
        bodies = [(100 + i * 80, 115 + i * 80, f"{i + 1} https://x/{i}") for i in range(9)]
        out, _, _ = self._scan(bodies)
        self.assertEqual(out, [b[2] for b in bodies])

    def test_single_line_comment_above_multiline_is_not_skipped(self):
        # 네 줄(60px)짜리 본문 위에, 최소 간격(61px)으로 한 줄짜리 본문이 있는 경우를
        # 화면 위치를 1px씩 옮겨가며 전부 확인한다
        for shift in range(15):
            top = 400 + shift
            bodies = [
                (top - 61 - 15, top - 61, "1 https://one"),
                (top, top + 60, "2 a\r\n\r\nhttps://two\r\n닉"),
            ]
            out, _, _ = self._scan(bodies)
            self.assertEqual(out, [b[2] for b in bodies], f"shift={shift}")

    def test_empty_view_and_covered_area(self):
        self.assertEqual(self._scan([])[0], [])
        # 다른 창이 가린 영역은 우클릭 자체를 하지 않는다
        out, _, probed = self._scan([(300, 330, "1 https://a")], covered=[(0, 400)])
        self.assertEqual(out, [])
        self.assertTrue(all(y >= 400 for y in probed))

    def test_late_menu_text_is_kept_in_order(self):
        # 대기 시간을 넘겨 뒤늦게 뜬 메뉴에서 읽은 댓글도 순서대로 결과에 들어간다
        calls = {"n": 0}

        def copy_at(_x, y):
            calls["n"] += 1
            if calls["n"] == 1:
                return "3 https://c"
            if calls["n"] == 5:
                cc._late_texts.append("2 https://b")
                return None
            if calls["n"] == 9:
                return "1 https://a"
            return None

        with patch.object(cc.win32gui, "GetWindowRect", return_value=(0, 0, 400, 300)), \
             patch.object(cc, "copy_comment_at", side_effect=copy_at), \
             patch.object(cc, "_is_post_window_at", return_value=True), \
             patch.object(cc, "_ensure_on_top", return_value=True), \
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            out = cc.scan_comments_in_view(1)
        self.assertEqual(out, ["1 https://a", "2 https://b", "3 https://c"])

    def test_failed_copy_is_retried_at_the_same_spot(self):
        calls = []

        def copy_at(_x, y):
            calls.append(y)
            if 60 <= y < 90:
                # 첫 시도는 복사 실패(""), 같은 자리 재시도에서 성공
                return "" if calls.count(y) == 1 else "1 https://a"
            return None

        with patch.object(cc.win32gui, "GetWindowRect", return_value=(0, 0, 400, 100)), \
             patch.object(cc, "copy_comment_at", side_effect=copy_at), \
             patch.object(cc, "_is_post_window_at", return_value=True), \
             patch.object(cc, "_ensure_on_top", return_value=True), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            out = cc.scan_comments_in_view(1)
        self.assertEqual(out, ["1 https://a"])
        self.assertFalse(cc.last_scan_had_copy_failure)

    def test_persistent_copy_failure_is_flagged_for_the_next_scan(self):
        with patch.object(cc.win32gui, "GetWindowRect", return_value=(0, 0, 400, 100)), \
             patch.object(cc, "copy_comment_at", return_value=""), \
             patch.object(cc, "_is_post_window_at", return_value=True), \
             patch.object(cc, "_ensure_on_top", return_value=True), \
             patch.object(cc.time, "sleep"), \
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            self.assertEqual(cc.scan_comments_in_view(1), [])
        self.assertTrue(cc.last_scan_had_copy_failure)

    def test_copy_failure_is_not_recorded(self):
        with patch.object(cc.win32gui, "GetWindowRect", return_value=(0, 0, 400, 100)), \
             patch.object(cc, "copy_comment_at", return_value=""), \
             patch.object(cc, "_is_post_window_at", return_value=True), \
             patch.object(cc, "_ensure_on_top", return_value=True), \
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            self.assertEqual(cc.scan_comments_in_view(1), [])


if __name__ == "__main__":
    unittest.main()
