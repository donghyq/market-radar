"""Run independent public sources concurrently. One connection per worker, one writer at a time."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
import sqlite3
import time
import traceback

from collection_audit import batch_id


def init_task_progress(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS market_task_progress (
        batch TEXT, window_end TEXT, name TEXT, payload TEXT NOT NULL,
        PRIMARY KEY(batch, window_end, name)) WITHOUT ROWID""")


class MarketTasks:
    def __init__(self, conn, window_end):
        self.conn = conn
        self.batch = batch_id()
        self.window = window_end.isoformat()
        self.path = conn.execute("PRAGMA database_list").fetchone()[2] if self.batch else ""
        self.resume = bool(self.path and self.batch == os.getenv("RADAR_RUN_ID"))
        self.timings = {}
        self.failed = []
        if self.path:
            conn.commit()
        if self.resume:
            init_task_progress(conn)

    def run(self, tasks):
        """Each group runs in order, e.g. search before subscriptions for the same articles."""
        if not self.path:
            return {name: self._one(self.conn, name, job) for group in tasks for name, job in group}
        with ThreadPoolExecutor(max_workers=4) as pool:
            return {name: value for result in pool.map(self._group, tasks) for name, value in result.items()}

    def _group(self, group):
        with closing(sqlite3.connect(self.path, timeout=30)) as conn:
            conn.row_factory = sqlite3.Row
            return {name: self._one(conn, name, job) for name, job in group}

    def _one(self, conn, name, job):
        key = (self.batch, self.window, name)
        if self.resume:
            previous = conn.execute("SELECT payload FROM market_task_progress WHERE batch=? AND window_end=? AND name=?",
                                    key).fetchone()
            if previous:
                self.timings[name] = dict(seconds=0, status="resumed")
                print(f"[市场采集] {name} 已从断点恢复", flush=True)
                return json.loads(previous[0])
        start = time.monotonic()
        if self.batch:
            print(f"[市场采集] {name} 开始", flush=True)
        try:
            result = job(conn)
            if self.resume:
                conn.execute("INSERT INTO market_task_progress VALUES(?,?,?,?)",
                             (*key, json.dumps(result, ensure_ascii=False)))
            conn.commit()
            status = "completed"
        except Exception as exc:
            conn.rollback()
            if not self.batch or isinstance(exc, sqlite3.Error):
                raise
            traceback.print_exc()
            status = type(exc).__name__
            self.failed.append(name)
            result = dict(sources={name: dict(status=status, new_signals=0, review_rows_added=0)})
        if self.batch:
            elapsed = round(time.monotonic() - start, 2)
            parts = {label: dict(seconds=detail["seconds"], status=status)
                     for label, detail in result.get("sources", {}).items() if "seconds" in detail}
            self.timings.update(parts or {name: dict(seconds=elapsed, status=status)})
            print(f"[市场采集] {name} {status} {elapsed:.2f}s", flush=True)
        return result
