"""Write collection coverage separately from the records and dashboard statistics."""

import json
import os
import re
import gzip
import io
from datetime import datetime, timedelta
from urllib.error import HTTPError

from collab_utils import atomic_text
from signal_time import market_today, observed_now, market_now


def batch_id():
    value = os.getenv("MR_BATCH_ID", "")
    if value and not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", value):
        raise ValueError("无效采集批次")
    return value


def decode_response(raw, limit=16 * 1024 * 1024):
    """Some RSS and search endpoints send gzip even for identity requests."""
    if raw.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("响应超出读取上限")
    return raw.decode("utf-8-sig", errors="replace")


def run_folder(root):
    return root / "data" / "coverage" / market_today().isoformat() / "runs" / batch_id()


def pause_source(root, name, status, *, retry_seconds=None):
    """Keep refusals in the batch. Explicit backoff deadlines also apply to later runs."""
    if batch_id() or retry_seconds is not None:
        pause = {"source": name, "status": status}
        if retry_seconds is not None:
            pause["until"] = (datetime.fromisoformat(observed_now()) + timedelta(seconds=retry_seconds)).isoformat()
        folder = run_folder(root) if batch_id() else root / ".market-radar"
        write_json(folder / "paused" / f"{name}.json", pause)


def source_paused(root, name, *, check_backoff=False):
    if batch_id() and (run_folder(root) / "paused" / f"{name}.json").is_file():
        return True
    if check_backoff:
        now = datetime.fromisoformat(observed_now())
        manual = root / ".market-radar" / "paused" / f"{name}.json"
        paths = (root / "data/coverage").glob(f"*/runs/*/paused/{name}.json")
        for path in ([manual, *paths] if manual.is_file() else paths):
            until = json.loads(path.read_text(encoding="utf-8")).get("until")
            if until and datetime.fromisoformat(until) > now:
                return True
    return False


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_text(path) as out:
        json.dump(payload, out, ensure_ascii=False, indent=2)
        out.write("\n")


def error_code(exc):
    if isinstance(exc, HTTPError):
        return f"http_{exc.code}"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, OSError):
        return "network"
    return "parse_error"


def init_additions(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS collection_additions (
        batch TEXT, kind TEXT, item TEXT, channel TEXT, first_at TEXT NOT NULL,
        PRIMARY KEY(batch, kind, item, channel)) WITHOUT ROWID""")


def record_insert(conn, kind, key, channel, first_at):
    """Record only actual INSERTs, in the same transaction. Never advance on refresh."""
    if not batch_id():
        return
    init_additions(conn)
    conn.execute("INSERT OR IGNORE INTO collection_additions VALUES(?,?,?,?,?)",
                 (batch_id(), kind, str(key), channel, first_at))


def write_collection_coverage(root, domain, coverage, *, day=None):
    day = day or market_today()
    path = root / "data" / "coverage" / day.isoformat() / f"{domain}.json"
    report = {"day": day.isoformat(), "observed_at": observed_now(), **coverage}
    if batch_id():
        report.update(batch_id=batch_id(), window_end=market_now().isoformat())
        write_json(run_folder(root) / f"{domain}.json", report)
    write_json(path, report)
