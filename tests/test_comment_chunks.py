import json
import pathlib
import sys
import tempfile
import unittest


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from export_dashboard import (  # noqa: E402
    COMMENT_CHUNK_MAX_BYTES, COMMENT_CHUNK_PREFIX, PUBLISHED_COMMENT_ASSET,
    build_hosted_split, write_published_comment_asset,
)
from verify_ci import check_docs_file_sizes  # noqa: E402


def make_comments(count, content_bytes):
    return [
        {"id": str(index), "record_type": "comment", "channel": "B站", "comment_id": str(index),
         "content": "评论正文" + "x" * content_bytes, "profile_tags": {}}
        for index in range(count)
    ]


class CommentChunkExportTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name)
        (self.root / "docs" / "data").mkdir(parents=True)

    def test_small_payload_keeps_single_file_and_clears_stale_chunks(self):
        stale = self.root / "docs" / "data" / f"{COMMENT_CHUNK_PREFIX}9.js"
        stale.write_text("DATA.signals = DATA.signals.concat([]);\n", encoding="utf-8")
        version, chunks = write_published_comment_asset(self.root, make_comments(3, 32))
        self.assertEqual(chunks, [])
        self.assertTrue(version)
        asset = self.root / PUBLISHED_COMMENT_ASSET
        self.assertEqual(asset.read_text(encoding="utf-8"),
                         (self.root / "docs" / PUBLISHED_COMMENT_ASSET).read_text(encoding="utf-8"))
        self.assertFalse(stale.exists())

    def test_large_payload_splits_into_chunks_and_removes_oversized_single_file(self):
        oversized = self.root / "docs" / PUBLISHED_COMMENT_ASSET
        oversized.write_text("x" * (25 * 1024 * 1024), encoding="utf-8")
        stale = self.root / "docs" / "data" / f"{COMMENT_CHUNK_PREFIX}9.js"
        stale.write_text("stale\n", encoding="utf-8")

        comments = make_comments(700, 24000)
        version, chunks = write_published_comment_asset(self.root, comments)

        # 根目录单文件保持不变，保证本地双击 index.html 离线可用。
        root_asset = (self.root / PUBLISHED_COMMENT_ASSET).read_text(encoding="utf-8")
        self.assertIn('"comment_id":"699"', root_asset)
        self.assertTrue(root_asset.rstrip().endswith(";"))

        self.assertGreaterEqual(len(chunks), 2)
        self.assertFalse(oversized.exists())
        self.assertFalse(stale.exists())
        part_files = sorted((self.root / "docs" / "data").glob(f"{COMMENT_CHUNK_PREFIX}*.js"))
        self.assertEqual(len(part_files), len(chunks))

        loaded_ids = []
        for index, (rel, path) in enumerate(zip(chunks, part_files), 1):
            self.assertEqual(rel.split("?")[0], f"data/{COMMENT_CHUNK_PREFIX}{index}.js")
            self.assertTrue(rel.split("?")[1].startswith("v="))
            self.assertLessEqual(path.stat().st_size, COMMENT_CHUNK_MAX_BYTES)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("DATA.signals = DATA.signals.concat(["))
            # 只有最后一个分片写入评论统计，前端据此判断评论是否加载完成。
            self.assertEqual("DATA.comment_coverage" in text, index == len(chunks))
            loaded_ids.extend(row["id"] for row in json.loads(text.split("DATA.signals = DATA.signals.concat(", 1)[1].split(");", 1)[0]))
        self.assertEqual(loaded_ids, [row["id"] for row in comments])

        self.assertEqual(check_docs_file_sizes(self.root, max_mb=24)["errors"], [])

    def test_verify_ci_flags_any_docs_file_over_the_limit(self):
        self.assertEqual(check_docs_file_sizes(self.root, max_mb=24)["errors"], [])
        big = self.root / "docs" / "data" / "hosted-market.json"
        big.write_bytes(b"0" * (25 * 1024 * 1024))
        errors = check_docs_file_sizes(self.root, max_mb=24)["errors"]
        self.assertEqual(len(errors), 1)
        self.assertIn("docs/data/hosted-market.json", errors[0])

    def test_hosted_split_exposes_chunk_list_and_empties_single_comment_asset(self):
        bundle = {"signals": [], "projects": [], "institutions": {}, "enterprise_directory": {},
                  "published_comments": 2, "published_comment_version": "v1",
                  "published_comment_chunks": ["data/market-comments-part-1.js?v=a", "data/market-comments-part-2.js?v=b"]}
        shell, _, _ = build_hosted_split(bundle)
        hosted = shell["hosted_assets"]
        self.assertEqual(hosted["comments"], "")
        self.assertEqual(hosted["comment_chunks"], bundle["published_comment_chunks"])

        single, _, _ = build_hosted_split({**bundle, "published_comment_chunks": []})
        self.assertEqual(single["hosted_assets"]["comments"], f"{PUBLISHED_COMMENT_ASSET}?v=v1")
        self.assertEqual(single["hosted_assets"]["comment_chunks"], [])


if __name__ == "__main__":
    unittest.main()
