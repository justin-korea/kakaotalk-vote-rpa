"""URL 추출 단위 테스트."""

import unittest

from kakaotalk_rpa.url_extractor import extract_urls, extract_urls_from_texts


class UrlExtractorTest(unittest.TestCase):
    def test_https_url(self):
        text = "여기 링크 https://example.com/path?q=1 보세요"
        self.assertEqual(extract_urls(text), ["https://example.com/path?q=1"])

    def test_www_url(self):
        text = "www.kakao.com 페이지"
        self.assertEqual(extract_urls(text), ["https://www.kakao.com"])

    def test_multiple_and_dedup(self):
        texts = [
            "https://a.com",
            "다시 https://a.com",
            "http://b.co.kr/x",
        ]
        urls = extract_urls_from_texts(texts)
        self.assertEqual(urls, ["https://a.com", "http://b.co.kr/x"])

    def test_trailing_punctuation(self):
        text = "(https://example.com)."
        self.assertEqual(extract_urls(text), ["https://example.com"])


if __name__ == "__main__":
    unittest.main()
