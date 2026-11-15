"""댓글 링크 텍스트에서 blog_id·게시글 번호를 추출하는 로직 테스트."""

import unittest

from kakaotalk_rpa.chat_harvest import _extract_trailing_post_id, _extract_url_blog_id


class ExtractUrlBlogIdTest(unittest.TestCase):
    def test_query_form_postview_url(self):
        text = (
            "https://m.blog.naver.com/PostView.naver?blogId=a_d9898&logNo="
            "224342723635&navType=tl&rvid=299CC25FB31878704FF39B4AE236E28DA6E2"
            "&videoStartAt=0"
        )
        self.assertEqual(_extract_url_blog_id(text), "a_d9898")

    def test_path_form_still_works(self):
        text = "https://m.blog.naver.com/sunny1982/224336531521"
        self.assertEqual(_extract_url_blog_id(text), "sunny1982")

    def test_clip_path_form_still_works(self):
        text = "https://m.blog.naver.com/sunny1982/clip/22433653"
        self.assertEqual(_extract_url_blog_id(text), "sunny1982")

    def test_no_match_returns_none(self):
        self.assertIsNone(_extract_url_blog_id("아무 링크도 없는 텍스트"))


class ExtractTrailingPostIdTest(unittest.TestCase):
    def test_query_form_logno(self):
        text = (
            "https://m.blog.naver.com/PostView.naver?blogId=a_d9898&logNo="
            "224342723635&navType=tl"
        )
        post_id, is_clip = _extract_trailing_post_id([], text=text)
        self.assertEqual(post_id, "224342723635")
        self.assertFalse(is_clip)

    def test_path_form_word_based_fallback(self):
        words = ["105", "sunny1982/224336531521"]
        post_id, is_clip = _extract_trailing_post_id(words, text="sunny1982/224336531521")
        self.assertEqual(post_id, "224336531521")
        self.assertFalse(is_clip)


if __name__ == "__main__":
    unittest.main()
