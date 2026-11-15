"""sanitize_harvested_url — 따옴표·%22 는 그대로, 공백만 제거."""

import unittest

from kakaotalk_rpa.blogger_cache import sanitize_harvested_url


class SanitizeHarvestedUrlTest(unittest.TestCase):
    def test_strips_ui_whitespace_only(self):
        raw = "https://clip.naver.com/x?recId=%7B %22targetProfileId%22%3A%22a%22%7D"
        fixed = sanitize_harvested_url(raw)
        self.assertNotIn(" ", fixed)
        self.assertEqual(
            fixed,
            "https://clip.naver.com/x?recId=%7B%22targetProfileId%22%3A%22a%22%7D",
        )

    def test_leaves_percent20_unchanged(self):
        raw = "https://clip.naver.com/x?recId=%7B%20%22targetProfileId%22%3A%22a%22%7D"
        self.assertEqual(sanitize_harvested_url(raw), raw)

    def test_preserves_percent_encoded_quotes(self):
        url = (
            "https://clip.naver.com/contents?"
            "recId=%7B%22targetProfileId%22%3A%22abc%22%2C%22open%22%3Atrue%7D"
        )
        self.assertEqual(sanitize_harvested_url(url), url)

    def test_preserves_literal_quotes_from_address_bar(self):
        raw = (
            'https://clip.naver.com/contents?'
            'recId={"targetProfileId":"abc","open":true}'
        )
        self.assertEqual(sanitize_harvested_url(raw), raw)

    def test_mixed_quotes_unchanged(self):
        raw = 'https://clip.naver.com/x?recId=%7B"targetProfileId"%3A%22a%22%7D'
        self.assertEqual(sanitize_harvested_url(raw), raw)

    def test_blog_url_unchanged_except_whitespace(self):
        url = "https://m.blog.naver.com/user/223456789012"
        self.assertEqual(sanitize_harvested_url(url), url)


if __name__ == "__main__":
    unittest.main()
