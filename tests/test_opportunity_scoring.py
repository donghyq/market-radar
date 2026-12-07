import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from opportunity_scoring import (
    build_daily_top3_brief,
    compute_rule_score,
    evaluate_raw_pool_item,
    heuristic_extract_tags,
    match_market_signals,
)


class OpportunityScoringTest(unittest.TestCase):
    def test_single_github_repo_without_market_signal_is_capped_at_65(self):
        tags = {
            "target_audience": "C端大众",
            "delivery_form": "Web/SaaS",
            "compliance_risk": "无",
            "pet_line_fit": "直接可复用",
        }
        # Raw total would be (14+6+0) + 28 + 18 + 20 = 86, but cross_signal_count=0 must cap at 65
        rs = compute_rule_score(tags, stars=8000, forks=1200, cross_signal_count=0)
        self.assertTrue(rs["capped"])
        self.assertEqual(rs["total"], 65)
        self.assertEqual(rs["pool_stage"], "raw_pool")

        # With cross-channel market signals, cap is lifted
        rs_cross = compute_rule_score(tags, stars=8000, forks=1200, cross_signal_count=3)
        self.assertFalse(rs_cross["capped"])
        self.assertGreater(rs_cross["total"], 85)

    def test_high_compliance_risk_is_blocked_from_main_board(self):
        tags = heuristic_extract_tags(
            "jhaizhou-ops/S2Arm",
            "Run your own Switch games natively on iPhone and Mac",
        )
        self.assertTrue(tags["compliance_risk"].startswith("高"))
        rs = compute_rule_score(tags, stars=4000, forks=600, cross_signal_count=2)
        self.assertTrue(rs["blocked"])
        self.assertEqual(rs["track"], "risk_watch")
        self.assertEqual(rs["pool_stage"], "raw_pool")

    def test_pure_developer_tool_routes_to_internal_dev_track(self):
        tags = heuristic_extract_tags(
            "EL4CTEO/fast-anything",
            "Profile Python, Node or Ruby apps and port hot functions with a Rust compiler CLI",
        )
        self.assertEqual(tags["target_audience"], "纯开发者")
        rs = compute_rule_score(tags, stars=3400, forks=220, cross_signal_count=0)
        self.assertEqual(rs["track"], "internal_dev")
        self.assertEqual(rs["pool_stage"], "raw_pool")

    def test_cross_channel_market_matching_ignores_github_self_echo(self):
        signals = [
            {"id": 1, "display_id": "S1", "channel": "GitHub近期高星(实时API)", "title": "microduck robot", "content": "microduck", "is_noise": 0},
            {"id": 2, "display_id": "S2", "channel": "闲鱼真实交易(自动抓包)", "title": "Microduck 机器鸭海外预定 576人想要", "content": "microduck 双足机器人", "is_noise": 0},
        ]
        hits = match_market_signals("pollen-robotics/microduck", "Tiny biped duck robot", "桌面双足机器鸭", signals)
        self.assertEqual([h["id"] for h in hits], [2])

    def test_daily_top3_brief_summarizes_main_and_raw_pool(self):
        main = [{"code": "STRAT-01", "title": "Microduck", "score": 90, "ai_sharp_review": "核心方向"}]
        raw = [
            evaluate_raw_pool_item(
                {"name": "pollen-robotics/microduck", "description": "A tiny biped duck robot", "stars": 13000, "forks": 1700, "url": "https://github.com/pollen-robotics/microduck"},
                [{"id": 2, "display_id": "S2", "channel": "闲鱼真实交易(自动抓包)", "title": "Microduck 机器鸭", "content": "microduck", "is_noise": 0}],
            )
        ]
        brief = build_daily_top3_brief(main, raw, [])
        self.assertGreaterEqual(len(brief["highlights"]), 2)
        self.assertEqual(brief["stats"]["cross_matched_count"], 1)


    def test_uncensored_video_repo_is_blocked_and_never_matches_appstore_listing(self):
        tags = heuristic_extract_tags(
            "Anil-matcha/Open-Generative-AI",
            "Uncensored AI Image & Video Generator — Free AI image & video generation studio",
            stars=37000,
            forks=7100,
        )
        self.assertTrue(tags["compliance_risk"].startswith("高"))
        signals = [
            {"id": 13406, "display_id": "S13406", "channel": "AppStore应用(实时API)", "title": "PhotoGrid: Video Collage", "content": "Free AI photo & video editor", "is_noise": 0},
        ]
        hits = match_market_signals("Anil-matcha/Open-Generative-AI", "Uncensored AI Image & Video Generator", tags["what_it_does"], signals)
        self.assertEqual(hits, [])

    def test_four_questions_and_discard_toy_classification(self):
        toy = heuristic_extract_tags(
            "nvdriver/nvdriver",
            "Experimental open-source GPU kernel driver rewrite in Rust",
            stars=6500,
            forks=850,
            age_days=20,
        )
        self.assertEqual(toy["positioning"], "底层玩具（丢弃）")
        self.assertEqual(toy["radar_channel"], "discard_toy")
        self.assertIn("cost_reduction", toy)
        self.assertIn("fork_issue_signal", toy)
        self.assertIn("landing_gap", toy)

        biz = heuristic_extract_tags(
            "storytold/filmcraft",
            "An open-source nonlinear video editor with subtitle automation",
            stars=19000,
            forks=7600,
            open_issues=120,
            age_days=60,
            explicit_channel="wrapper_biz",
        )
        self.assertEqual(biz["positioning"], "适合封装变现（待测需求）")
        self.assertEqual(biz["radar_channel"], "wrapper_biz")
        self.assertIn("40.0%", biz["fork_issue_signal"])

    def test_persona_stats_isolates_static_catalog_directories(self):
        from datetime import date
        from persona_and_freshness import enrich_signal_rows

        rows = [
            {
                "id": 1, "channel": "AppStore应用(实时API)", "source_tier": "公开目录",
                "category": "效率", "query_term": "提词", "title": "提词器App", "content": "提词",
                "source_published_at": "2026-12-05", "published_time_source": "appstore_release_date",
                "published_at": "2026-12-05", "is_noise": 0,
            },
            {
                "id": 2, "channel": "Notion 模板", "source_tier": "公开目录",
                "category": "模板", "query_term": "考研", "title": "考研打卡模板", "content": "考研",
                "source_published_at": "2026-12-05", "published_time_source": "notion",
                "published_at": "2026-12-05", "is_noise": 0,
            },
            {
                "id": 3, "channel": "闲鱼真实交易(自动抓包)", "source_tier": "登录态抓包",
                "category": "桌宠", "query_term": "桌宠", "title": "桌宠实测卖单", "content": "桌面宠物",
                "source_published_at": "2026-12-05", "published_time_source": "goofish",
                "published_at": "2026-12-05", "is_noise": 0,
            },
        ]
        stats = enrich_signal_rows(rows, date(2026, 12, 7))
        self.assertEqual(stats["signal_layer_breakdown"], {"demand": 1, "catalog": 2})
        self.assertEqual(sum(p["total"] for p in stats["audience_personas"]), 1)
        self.assertEqual(rows[0]["signal_layer"], "catalog")
        self.assertEqual(rows[1]["signal_layer"], "catalog")
        self.assertEqual(rows[2]["signal_layer"], "demand")

if __name__ == "__main__":
    unittest.main()
