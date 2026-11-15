"""네이버 클립/숏츠 URL 규칙 테스트 (2026-09-03)."""

import unittest

from kakaotalk_rpa.naver_clip_url import (
    add_url_with_clip_dedup,
    clip_video_identity_key,
    merge_same_video_urls,
    merge_url_lists,
    normalize_harvested_url,
    normalize_naver_clip_contents_url,
    prefer_richer_clip_url,
    to_canonical_shorts_url,
)
from kakaotalk_rpa.url_extractor import URL_PATTERN, extract_urls
from kakaotalk_rpa.vote_merge import _merge_urls

CLIP_A = (
    "https://clip.naver.com/contents?recType=CLIP_PC"
    "&recId=%7B%22targetProfileId%22%3A%22pVYehPM1DnSehYtP8NDp%22%2C%22open%22%3Atrue%7D"
    "&serviceType=CLIP&seedMediaId=C2F851F3CF6655FF37A9C2262953FCCA04AD"
    "&seedMediaType=SHORT_FORM&dtm_source=clip&dtm_medium=share"
)

CLIP_B = (
    "https://clip.naver.com/contents?recType=CLIP_PC"
    "&recId=%7B%22targetProfileId%22%3A%22pVYehPM1DnSehYtP8NDp%22%2C%22open%22%3Atrue%7D"
    "&serviceType=CLIP&seedMediaId=A5BA193DF80A9EC5E23D64BAEDD96BED6A22"
    "&seedMediaType=SHORT_FORM&dtm_source=clip&dtm_medium=share"
)

SHORTS_LONG = (
    "https://m.naver.com/shorts/?serviceType=CLIP&mediaType=VOD"
    "&mediaId=342C1A8E51929C368C4001D2991DD77D6E08&recType=AIRS&h=abc"
)

SHORTS_CANON = (
    "https://m.naver.com/shorts/?seedMediaId=342C1A8E51929C368C4001D2991DD77D6E08"
    "&serviceType=CLIP"
)


class NaverClipUrlTest(unittest.TestCase):
    def test_clip_preserves_recid_and_dtm(self):
        out = normalize_naver_clip_contents_url(CLIP_A)
        self.assertIn("recId=%7B%22targetProfileId%22", out)
        self.assertIn("dtm_source=clip", out)
        self.assertIn("dtm_medium=share", out)
        self.assertTrue(out.index("seedMediaId=") < out.index("recType="))

    def test_different_seed_media_id_both_kept(self):
        merged = merge_url_lists([CLIP_A], [CLIP_B])
        self.assertEqual(len(merged), 2)
        seeds = {clip_video_identity_key(u) for u in merged}
        self.assertEqual(
            seeds,
            {"C2F851F3CF6655FF37A9C2262953FCCA04AD", "A5BA193DF80A9EC5E23D64BAEDD96BED6A22"},
        )

    def test_same_shorts_collapses_to_seed_form(self):
        out = merge_same_video_urls(SHORTS_LONG, SHORTS_CANON)
        self.assertEqual(out, SHORTS_CANON)

    def test_prefer_clip_share_over_shorts(self):
        shorts = (
            "https://m.naver.com/shorts/?seedMediaId=C2F851F3CF6655FF37A9C2262953FCCA04AD"
            "&serviceType=CLIP"
        )
        chosen = prefer_richer_clip_url(CLIP_A, shorts)
        self.assertIn("clip.naver.com/contents", chosen)
        self.assertIn("recId=", chosen)

    def test_merge_same_seed_replaces_with_richer(self):
        ordered: list[str] = []
        video: dict[str, str] = {}
        seen: set[str] = set()
        shorts = (
            "https://m.naver.com/shorts/?seedMediaId=C2F851F3CF6655FF37A9C2262953FCCA04AD"
            "&serviceType=CLIP"
        )
        add_url_with_clip_dedup(ordered, video, seen, shorts)
        add_url_with_clip_dedup(ordered, video, seen, CLIP_A)
        self.assertEqual(len(ordered), 1)
        self.assertIn("clip.naver.com/contents", ordered[0])
        self.assertIn("recId=", ordered[0])

    def test_url_regex_does_not_cut_at_quote(self):
        text = f'11 {CLIP_A} tail'
        found = extract_urls(text)
        self.assertEqual(len(found), 1)
        self.assertIn("%22targetProfileId%22", found[0])

    def test_vote_merge_uses_clip_rules(self):
        merged = _merge_urls([CLIP_A], [CLIP_B])
        self.assertEqual(len(merged), 2)

    def test_percent22_and_literal_quote_preserved(self):
        with_literal = CLIP_A.replace("%22targetProfileId%22", '"targetProfileId"')
        out = normalize_harvested_url(with_literal)
        self.assertIn('"targetProfileId"', out)
        out2 = normalize_harvested_url(CLIP_A)
        self.assertIn("%22targetProfileId%22", out2)


if __name__ == "__main__":
    unittest.main()
