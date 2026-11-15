"""vote_urls.json 저장 시 지난 날짜 항목을 정리하는 로직 테스트."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from extract_votes import (
    _drop_stale_votes,
    _merge_room_result_with_prior,
    _pull_results_from_api,
    _sync_results_to_api,
)
from kakaotalk_rpa.vote_extractor import RoomExtractResult

TODAY = date.today().isoformat()
YESTERDAY = "2000-01-01"


class DropStaleVotesTest(unittest.TestCase):
    def test_drops_room_when_all_votes_are_old(self):
        prior = {
            "name": "방A",
            "votes": [{"title_pattern": "패턴1", "date": YESTERDAY, "url_count": 5}],
        }
        self.assertIsNone(_drop_stale_votes(prior, TODAY))

    def test_keeps_only_todays_votes_and_recomputes_url_count(self):
        prior = {
            "name": "방A",
            "votes": [
                {"title_pattern": "패턴1", "date": YESTERDAY, "url_count": 5},
                {"title_pattern": "패턴2", "date": TODAY, "url_count": 3},
            ],
        }
        pruned = _drop_stale_votes(prior, TODAY)
        self.assertIsNotNone(pruned)
        self.assertEqual([v["title_pattern"] for v in pruned["votes"]], ["패턴2"])
        self.assertEqual(pruned["url_count"], 3)


class MergeRoomResultWithPriorTest(unittest.TestCase):
    def test_untouched_pattern_from_today_is_preserved(self):
        """--room으로 패턴 하나만 처리해도, 오늘 이미 끝낸 다른 패턴은 남아야 한다."""
        r = RoomExtractResult(
            name="방A",
            status="ok",
            method="talkboard",
            url_count=10,
            votes=[{"title_pattern": "패턴1", "date": TODAY, "url_count": 10}],
        )
        prior = {
            "name": "방A",
            "votes": [
                {"title_pattern": "패턴1", "date": YESTERDAY, "url_count": 1},
                {"title_pattern": "패턴2", "date": TODAY, "url_count": 7},
            ],
            "title_patterns": ["패턴1", "패턴2"],
        }
        merged = _merge_room_result_with_prior(r, prior, TODAY, force=False)
        patterns = {v["title_pattern"] for v in merged.votes}
        self.assertEqual(patterns, {"패턴1", "패턴2"})
        self.assertEqual(merged.url_count, 17)

    def test_untouched_pattern_from_yesterday_is_dropped(self):
        """이번에 손 안 댄 패턴이 어제 것뿐이면 더 이상 들고 있지 않는다."""
        r = RoomExtractResult(
            name="방A",
            status="ok",
            method="talkboard",
            url_count=10,
            votes=[{"title_pattern": "패턴1", "date": TODAY, "url_count": 10}],
        )
        prior = {
            "name": "방A",
            "votes": [{"title_pattern": "패턴2", "date": YESTERDAY, "url_count": 7}],
            "title_patterns": ["패턴1", "패턴2"],
        }
        merged = _merge_room_result_with_prior(r, prior, TODAY, force=False)
        patterns = {v["title_pattern"] for v in merged.votes}
        self.assertEqual(patterns, {"패턴1"})
        self.assertEqual(merged.url_count, 10)


class SyncResultsToApiTest(unittest.TestCase):
    def test_only_todays_date_is_synced(self):
        """방이 오늘 이미 끝나 스킵된 경우, 그 방의 다른 패턴이 지난
        날짜 그대로 남아 있어도 오늘 것만 API로 나가야 한다."""
        r = RoomExtractResult(
            name="방A",
            status="ok",
            method="talkboard",
            url_count=3,
            votes=[
                {"title_pattern": "패턴1", "date": TODAY, "url_count": 2, "urls": ["https://a", "https://b"]},
                {"title_pattern": "패턴2", "date": YESTERDAY, "url_count": 1, "urls": ["https://c"]},
            ],
        )
        room_id_map = {("방A", "패턴1"): 1, ("방A", "패턴2"): 2}
        with patch("kakaotalk_rpa.naverblog_api.sync_scan_address_list") as mock_sync:
            _sync_results_to_api([r], room_id_map, {})
        mock_sync.assert_called_once_with(1, TODAY, ["https://a", "https://b"])


class PullResultsFromApiTest(unittest.TestCase):
    def test_merges_server_urls_into_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "vote_urls.json"
            output.write_text(
                json.dumps(
                    {
                        "rooms": [
                            {
                                "name": "방A",
                                "status": "ok",
                                "method": "talkboard",
                                "url_count": 1,
                                "votes": [
                                    {
                                        "title_pattern": "패턴1",
                                        "date": TODAY,
                                        "url_count": 1,
                                        "urls": ["https://a"],
                                        "vote_title": "방A - 패턴1",
                                    }
                                ],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            room_id_map = {("방A", "패턴1"): 10}
            api_payload = {
                "entries": [
                    {"entry_number": 1, "url": "https://a"},
                    {"entry_number": 2, "url": "https://b"},
                ]
            }
            with patch(
                "kakaotalk_rpa.naverblog_api.fetch_scan_address_list",
                return_value=api_payload,
            ):
                _pull_results_from_api(room_id_map, output)

            saved = json.loads(output.read_text(encoding="utf-8"))
            urls = saved["rooms"][0]["votes"][0]["urls"]
            self.assertEqual(urls, ["https://a", "https://b"])
            self.assertEqual(saved["rooms"][0]["url_count"], 2)


if __name__ == "__main__":
    unittest.main()
