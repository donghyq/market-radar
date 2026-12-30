"""Move an interrupted Actions batch to a fresh runner using public archives only."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

from collab_utils import sync_db_from_jsonl, write_signal_archive
from collection_audit import init_additions, write_json
from evidence.user_comments import archive_published_comments, restore_published_comments
from market_tasks import init_task_progress
import radar_cli


def save(root, batch, tree):
    progress = root / ".market-radar/progress" / f"{batch}.json"
    if not progress.is_file():
        return False
    state = json.loads(progress.read_text(encoding="utf-8"))
    if not state.get("public"):
        raise ValueError("只允许恢复公开采集批次")
    folder = root / ".market-radar/recovery"
    # Other completed domains and per-run cooldowns live under data/. Exclude temp files.
    for path in (root / "data").rglob("*"):
        if path.is_file() and not path.is_symlink() and path.name.endswith((".json", ".jsonl", ".jsonl.gz")):
            target = folder / path.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
    with closing(sqlite3.connect((root / "db/market.db").as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        # Include commits from the interrupted stage, even before clean/export ran.
        write_signal_archive(db, folder)
        archive_published_comments(db, folder)
        init_additions(db)
        init_task_progress(db)
        receipts = [list(row) for row in db.execute(
            "SELECT kind,item,channel,first_at FROM collection_additions WHERE batch=?", (batch,))]
        tasks = dict(db.execute("SELECT name,payload FROM market_task_progress WHERE batch=? AND window_end=?",
                                (batch, state["started"])))
    write_json(folder / "state.json", dict(batch=batch, tree=tree, progress=state, receipts=receipts, tasks=tasks))
    print(f"已保留 {len(tasks)} 个市场任务和 {len(receipts)} 条新增记录凭据")
    return True


def restore(root, batch, tree):
    folder = root / ".market-radar/recovery"
    saved = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    state = saved["progress"]
    if saved["batch"] != batch or saved["tree"] != tree or not state["public"]:
        raise ValueError("恢复批次或代码与数据版本不匹配")
    if (root / "db/market.db").exists():
        raise ValueError("只能在全新运行环境中恢复批次")
    with closing(radar_cli.get_conn(root / "db/market.db")) as db, db:
        radar_cli.init_db(db)
        sync_db_from_jsonl(db, folder, radar_cli.insert_signal)
        restore_published_comments(db, folder)
        init_additions(db)
        init_task_progress(db)
        db.executemany("INSERT INTO collection_additions VALUES(?,?,?,?,?)",
                       ((batch, *row) for row in saved["receipts"]))
        db.executemany("INSERT INTO market_task_progress VALUES(?,?,?,?)",
                       ((batch, state["started"], name, value) for name, value in saved["tasks"].items()))
    shutil.copytree(folder / "data", root / "data", dirs_exist_ok=True)
    write_json(root / ".market-radar/progress" / f"{batch}.json", state)
    shutil.rmtree(folder)
    print(f"已恢复采集批次 {batch}，沿用 {state['started']} 的窗口")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("save", "restore"))
    args = parser.parse_args()
    run = os.environ["GITHUB_RUN_ID"]
    if os.getenv("GITHUB_ACTIONS") != "true" or not re.fullmatch(r"\d+", run):
        raise ValueError("仅用于 GitHub Actions 运行器")
    action = save if args.action == "save" else restore
    action(Path(__file__).resolve().parents[1], f"actions-{run}", os.environ["RADAR_TREE"])
