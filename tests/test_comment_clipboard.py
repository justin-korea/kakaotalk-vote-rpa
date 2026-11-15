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

    def _scan(self, bodies, *, covered=(), known=()):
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
             patch.object(cc, "_clip_get", side_effect=lambda: clip["value"]), \
             patch.object(cc, "_clip_set", side_effect=lambda v: clip.update(value=v)):
            out = cc.scan_comments_in_view(123, known=known)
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
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            out = cc.scan_comments_in_view(1)
        self.assertEqual(out, ["1 https://a", "2 https://b", "3 https://c"])

    def test_copy_failure_is_not_recorded(self):
        with patch.object(cc.win32gui, "GetWindowRect", return_value=(0, 0, 400, 100)), \
             patch.object(cc, "copy_comment_at", return_value=""), \
             patch.object(cc, "_is_post_window_at", return_value=True), \
             patch.object(cc, "_clip_get", return_value=None), \
             patch.object(cc, "_clip_set"):
            self.assertEqual(cc.scan_comments_in_view(1), [])


if __name__ == "__main__":
    unittest.main()
