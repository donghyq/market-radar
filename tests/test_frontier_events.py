import datetime
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import frontier_events as fe


SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>OpenAI News</title>
    <item>
      <title>Introducing GPT-Ada and Voyager</title>
      <link>https://openai.com/index/gpt-ada/</link>
      <pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate>
      <description><![CDATA[<p>A frontier reasoning model for enterprise partners.</p>]]></description>
    </item>
    <item>
      <title>Old post from last year</title>
      <link>https://openai.com/index/old/</link>
      <pubDate>Mon, 01 Jan 2025 10:00:00 GMT</pubDate>
      <description>Too old to include.</description>
    </item>
  </channel>
</rss>"""

SAMPLE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Hugging Face Blog</title>
  <entry>
    <title>Local Computer-Use Agents Benchmark</title>
    <link rel="alternate" href="https://huggingface.co/blog/computer-use" />
    <published>2026-12-20T08:00:00Z</published>
    <summary>Comparing privacy and latency of local agents.</summary>
  </entry>
</feed>"""


class FrontierEventsTest(unittest.TestCase):
    def test_parse_rss_and_atom_filters_old_items(self):
        today = datetime.date(2026, 12, 22)
        rss_items = fe.parse_feed_xml(SAMPLE_RSS, "OpenAI", today=today, max_age_days=30)
        self.assertEqual(len(rss_items), 1)
        self.assertEqual(rss_items[0]["title"], "Introducing GPT-Ada and Voyager")
        self.assertEqual(rss_items[0]["published_at"], "2026-12-21")
        self.assertNotIn("<p>", rss_items[0]["summary_raw"])

        atom_items = fe.parse_feed_xml(SAMPLE_ATOM, "Hugging Face", today=today, max_age_days=30)
        self.assertEqual(len(atom_items), 1)
        self.assertEqual(atom_items[0]["url"], "https://huggingface.co/blog/computer-use")

    def test_parse_hn_hits_catches_non_show_hn_ai_events(self):
        today = datetime.date(2026, 12, 22)
        payload = {
            "hits": [
                {
                    "title": "OpenAI launches Skydive real-time computer-use agent",
                    "points": 540,
                    "num_comments": 310,
                    "objectID": "44001",
                    "url": "https://openai.com/index/skydive/",
                    "created_at": "2026-12-19T12:00:00Z",
                },
                {
                    "title": "My favorite sourdough bread recipe",
                    "points": 620,
                    "num_comments": 120,
                    "objectID": "44002",
                    "url": "https://example.com/bread",
                    "created_at": "2026-12-20T12:00:00Z",
                },
                {
                    "title": "Small OpenAI tip",
                    "points": 45,
                    "num_comments": 5,
                    "objectID": "44003",
                    "url": "https://example.com/tip",
                    "created_at": "2026-12-21T12:00:00Z",
                },
            ]
        }
        items = fe.parse_hn_hits(payload, today=today, min_points=180)
        self.assertEqual(len(items), 1)
        self.assertIn("Skydive", items[0]["title"])
        self.assertEqual(items[0]["source_type"], "hn_story")

    def test_dedup_and_cache_reuse_and_fallback(self):
        events = fe.deduplicate_and_rank(
            [
                {"id": "a", "url": "https://openai.com/x/", "title": "Skydive desktop agent", "published_at": "2026-12-20", "source_type": "official_rss", "points": 0},
                {"id": "b", "url": "https://openai.com/x", "title": "Skydive desktop agent", "published_at": "2026-12-20", "source_type": "hn_story", "points": 420},
                {"id": "c", "url": "https://example.com/y", "title": "New AI agent framework", "published_at": "2026-12-21", "source_type": "hn_story", "points": 210},
            ]
        )
        self.assertEqual(len(events), 2)
        cached_prev = [
            {
                "id": events[1]["id"],
                "analysis": {"zh_title": "缓存标题", "summary": "缓存摘要", "impact_tag": "卖水机会", "team_note": "缓存建议", "mode": "llm:deepseek-chat"},
            }
        ]
        calls = fe.enrich_events(events, cached_prev, ["STRAT-02 桌面陪伴"], use_llm=False)
        self.assertEqual(calls, 0)
        self.assertEqual(events[1]["analysis"]["mode"], "llm:deepseek-chat")
        self.assertEqual(events[0]["analysis"]["mode"], "rule")
        self.assertIn(events[0]["analysis"]["impact_tag"], fe.VALID_IMPACT_TAGS)

    def test_run_preserves_previous_snapshot_when_fetch_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "frontier_events.json"
            out.write_text(json.dumps({"items": [{"id": "keep-me", "title": "Keep"}]}, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(fe, "fetch_official_rss", return_value=[]), mock.patch.object(
                fe, "fetch_hn_frontier_stories", return_value=[]
            ):
                res = fe.run(out, offline=False, use_llm=False)
            self.assertFalse(res["updated"])
            saved = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(saved["items"][0]["id"], "keep-me")


if __name__ == "__main__":
    unittest.main()
