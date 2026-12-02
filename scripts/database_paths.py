"""Resolve the four SQLite files, upgrading earlier layouts on first use."""
import sqlite3
from contextlib import closing
from pathlib import Path


DOMAINS = ("market", "technology", "policy", "enterprise")


def database_path(root: Path, domain: str) -> Path:
    if domain not in DOMAINS:
        raise ValueError(f"未知数据库 {domain}")
    folder = root / "db"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{domain}.db"
    candidates = [root / target.name]
    if domain == "market":
        candidates.extend((root / "radar.db", folder / "radar.db"))
    if not any(p.exists() for p in candidates):
        return target

    # Serialize first-run migrations across collectors/exporters, including on Windows.
    lock = root / ".market-radar" / "db-layout.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(lock, timeout=30)) as gate, gate:
        gate.execute("BEGIN IMMEDIATE")
        legacy = [p for p in candidates if p.exists()]
        if not legacy:
            return target
        if len(legacy) != 1 or target.exists():
            files = ", ".join(str(p) for p in [*legacy, target] if p.exists())
            raise FileExistsError(f"发现多个 {domain} 数据库，需先核对副本：{files}")
        source = legacy[0]
        with closing(sqlite3.connect(source, timeout=5)) as conn:
            # Fold any committed WAL frames into the main file before the move.
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            if mode == "wal" and conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise RuntimeError(f"请先关闭正在使用 {source} 的旧版程序")
            conn.execute("BEGIN EXCLUSIVE")
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError(f"{source} 完整性检查失败")
            conn.rollback()
        if any(Path(str(source) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError(f"{source} 仍有活动日志，请先关闭旧版程序")
        source.rename(target)
    return target
