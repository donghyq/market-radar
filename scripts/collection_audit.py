"""Write collection coverage separately from the records and dashboard statistics."""

import json
import os
import re
import gzip
import io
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


def pause_source(root, name, status):
    """Carry a refusal across collectors in the same batch without storing response bodies."""
    if batch_id():
        write_json(run_folder(root) / "paused" / f"{name}.json", {"source": name, "status": status})


def source_paused(root, name):
    return bool(batch_id()) and (run_folder(root) / "paused" / f"{name}.json").is_file()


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


def record_insert(conn, kind, key, channel, first_at):
    """Record only actual INSERTs, in the same transaction. Never advance on refresh."""
    if not batch_id():
        return
    conn.execute("""CREATE TABLE IF NOT EXISTS collection_additions (
        batch TEXT, kind TEXT, item TEXT, channel TEXT, first_at TEXT NOT NULL,
        PRIMARY KEY(batch, kind, item, channel)) WITHOUT ROWID""")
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
