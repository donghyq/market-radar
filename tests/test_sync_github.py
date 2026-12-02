import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))

from export_dashboard import build_hosted_split
from sync_github import PAGE_FILES, git_blob_sha, prepare_files, render_page


def write_valid_pages(root: pathlib.Path, bundle: dict) -> dict:
    local_bytes = render_page(bundle).encode("utf-8")
    shell_bundle, market_json, inst_json = build_hosted_split(bundle)
    mapping = {
        PAGE_FILES[0]: local_bytes,
        PAGE_FILES[1]: render_page(shell_bundle).encode("utf-8"),
        PAGE_FILES[2]: market_json.encode("utf-8"),
        PAGE_FILES[3]: inst_json.encode("utf-8"),
    }
    for rel, data in mapping.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return {rel: git_blob_sha(data) for rel, data in mapping.items()}


class SyncFilesTest(unittest.TestCase):
    def test_include_code_collects_nested_scripts_and_root_rules(self):
        code_paths = {
            "scripts/collectors/v2ex_comments.py",
            "scripts/evidence/evidence_cache.py",
            "scripts/dashboard/dashboard_config.json",
            "scripts/dashboard/workstation.css",
            "scripts/dashboard/market_heat.js",
            "scripts/market_heat.py",
            "scripts/verify_ci.py",
            "rules/classification/classifier.py",
            "rules/classification/classification_rules.json",
            "config/consumer_queries.json",
            "docs/DEV_PLAN_0.2.3.md",
            ".github/workflows/daily_radar.yml",
            ".github/workflows/ci.yml",
            "rules/__init__.py",
            "rules/engine.py",
            "rules/evidence_rules.json",
            "rules/README.md",
        }

        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            remote = write_valid_pages(root, {"signals": [], "projects": []})
            for name in code_paths | {"rules/__pycache__/engine.pyc"}:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture", encoding="utf-8")

            files = prepare_files(root, remote, include_code=True)

        self.assertEqual({file["path"] for file in files}, code_paths)

    def test_check_only_accepts_windows_line_endings_and_never_posts_large_blobs(self):
        from sync_github import RENDERER_FILES

        fixtures = {name: b"{}\n" if name.endswith(".json") else b"fixture\n" for name in RENDERER_FILES}
        fixtures["rules/enterprise/products.json"] = b'{"products":[],"review_window_pages":2,"reviews_per_product":30}\n'
        content = b"x" * 400_001
        with tempfile.TemporaryDirectory() as folder, patch("sync_github.api") as api:
            root = pathlib.Path(folder)
            remote = write_valid_pages(root, {"signals": [], "projects": []})
            remote.update({path: git_blob_sha(data) for path, data in fixtures.items()})
            for name in (*RENDERER_FILES, "exports/signals_full.csv"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if name in RENDERER_FILES:
                    path.write_bytes(fixtures[name].replace(b"\n", b"\r\n"))
                else:
                    path.write_bytes(content)
            files = prepare_files(root, remote, check_only=True)
            api.assert_not_called()
        self.assertEqual([(item["path"], item["sha"]) for item in files], [("exports/signals_full.csv", git_blob_sha(content))])


if __name__ == "__main__":
    unittest.main()
