"""Independent SQLite stores and portable public archives for the domain dashboards."""
import json
import re
import sqlite3
from contextlib import closing
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from collab_utils import atomic_text
from database_paths import database_path
from employment_refresh import employment_disclosures, employment_refresh
from enterprise_profiles import enterprise_disclosures, enterprise_industry_index
from institution_rules import PARTITIONS, default_rules
from rules.institutions.classifier import normalized


TABLES = {"policy": ("economic_policies", "political_events"),
          "enterprise": ("research_directions", "job_postings", "financial_reports", "public_discussions")}
COMMON = ("source_url", "source_id", "title", "publisher", "entity", "region", "category",
          "published_at", "observed_at", "summary", "status", "reference_date", "source_topic")
EXTRA = {
    "economic_policies": ("document_no", "industry", "scope", "effective_on", "geo", "geo_basis", "decision_excerpt"),
    "political_events": ("occurred_on", "document_no", "geo", "geo_basis", "industry"),
    "research_directions": ("industry",),
    "job_postings": ("industry", "location", "skills", "updated_on", "cohort", "source_refs"),
    "financial_reports": ("industry", "period_end", "period_label", "currency", "revenue", "gross_margin", "revenue_evidence",
                          "period_kind", "accounts_receivable", "equity_value", "valuation_kind", "valuation_qualifier",
                          "valuation_sources"),
    "public_discussions": ("industry", "replies", "points", "article_url"),
}


def canonical_url(value):
    url = urlsplit(value.strip())
    if url.scheme.lower() not in ("https", "http") or not url.hostname or url.username or url.password:
        raise ValueError(f"无效来源链接 {value!r}")
    query = [(k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
             if not k.lower().startswith("utm_")]
    fragment = url.fragment if url.fragment.startswith(("/", "!/")) or (url.path.lower().endswith(".pdf") and url.fragment.startswith("page=") and url.fragment[5:].isdigit()) else ""
    return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path or "/", urlencode(sorted(query)), fragment))


def store_classified(conn, table, key, values, previous=None):
    classification = default_rules().classify(table, values)
    partition = classification["partition"]
    if previous and previous != partition:
        conn.execute(f"DELETE FROM {table}_{previous} WHERE record_key=?", (key,))
    values = dict(values, classification=json.dumps(classification, ensure_ascii=False, separators=(",", ":")))
    fields = list(values)
    updates = ", ".join(f"{f}=excluded.{f}" for f in fields)
    conn.execute(f"INSERT INTO {table}_{partition} (record_key,{','.join(fields)}) VALUES ({','.join('?' for _ in range(len(fields)+1))}) "
                 f"ON CONFLICT(record_key) DO UPDATE SET {updates}", (key, *values.values()))


def prepare_partitions(conn, table):
    fields = COMMON + EXTRA[table]
    columns = ", ".join(f"{f} TEXT NOT NULL DEFAULT ''" for f in (*fields, "classification"))
    prior = conn.execute("SELECT type FROM sqlite_master WHERE name=?", (table,)).fetchone()
    select_columns = ", ".join(("record_key", *fields, "classification"))
    view_sql = f"CREATE VIEW {table} AS " + " UNION ALL ".join(
        f"SELECT {select_columns}, '{p}' AS storage_partition FROM {table}_{p}" for p in PARTITIONS)
    if prior and prior[0] == "view" and conn.execute(
        "SELECT sql FROM sqlite_master WHERE name=?", (table,)
    ).fetchone()[0] != view_sql:
        conn.execute(f"DROP VIEW {table}")
        prior = None
    for part in PARTITIONS:
        name = f"{table}_{part}"
        conn.execute(f"CREATE TABLE IF NOT EXISTS {name}(record_key TEXT PRIMARY KEY, {columns})")
        present = {r[1] for r in conn.execute(f"PRAGMA table_info({name})")}
        for field in (*fields,"classification"):
            if field not in present:
                conn.execute(f"ALTER TABLE {name} ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name}_url ON {name}(source_url)")
    if prior and prior[0] == "table":
        # Preserve original stable keys, including historical rows, before replacing the old table with a read view.
        legacy = f"{table}_before_split"
        conn.execute(f"ALTER TABLE {table} RENAME TO {legacy}")
        for row in conn.execute(f"SELECT * FROM {legacy}"):
            values = dict(row)
            store_classified(conn, table, values["record_key"], {f: values.get(f, "") for f in fields})
    if not prior or prior[0] == "table":
        conn.execute(view_sql)
    if prior and prior[0] == "table":
        missing = conn.execute(f"SELECT record_key FROM {legacy} EXCEPT SELECT record_key FROM {table} LIMIT 1").fetchone()
        if missing or conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] != conn.execute(f"SELECT count(*) FROM {legacy}").fetchone()[0]:
            raise RuntimeError(f"{table} 分表核对失败")
        conn.execute(f"DROP TABLE {legacy}")
    digest = default_rules().digest
    if not conn.execute("SELECT 1 FROM institution_rulesets WHERE library=? AND digest=?", (table,digest)).fetchone():
        for row in conn.execute(f"SELECT * FROM {table}").fetchall():
            store_classified(conn, table, row["record_key"], {f:row[f] for f in fields}, row["storage_partition"])
        conn.execute("INSERT OR REPLACE INTO institution_rulesets VALUES(?,?)", (table, digest))


def archive_rows(snapshot, table):
    yield from snapshot.get(table, [])
    for part in PARTITIONS:
        yield from snapshot.get(part, {}).get(table, [])


def unpack_row(row):
    values = dict(row)
    values["classification"] = json.loads(values["classification"])
    return values


def save_row(conn, table, row):
    fields = COMMON + EXTRA[table]
    values = {key: str(row.get(key) or "").strip() for key in fields}
    historical = bool(values.get("cohort"))
    if values["source_url"] or not historical:
        values["source_url"] = canonical_url(values["source_url"])
    if not all(values[k] for k in ("title", "publisher", "observed_at")):
        raise ValueError(f"{table} 缺少标题、来源或采集时间")
    document = values.get("document_no")
    issuer_quarter = table == "financial_reports" and re.fullmatch(
        r"issuer-(\d+-quarter-\d{4}-\d{2}-\d{2})", values["source_id"])
    if issuer_quarter:
        # Share the SEC storage key, keeping the actual publisher and URL on the row.
        key = "id:SEC EDGAR:sec-" + issuer_quarter[1]
    elif table == "economic_policies" and document:
        key = "doc:" + values["region"] + ":" + document
    elif values["source_id"]:
        owner = values["entity"] if table == "job_postings" else values["publisher"]
        key = ("history:" if historical else "id:") + owner + ":" + values["source_id"]
    else:
        key = values["source_url"]
    # A later snapshot may supply an identifier missing on first import.
    live_only = " AND cohort=''" if table == "job_postings" else ""
    old = conn.execute(f"SELECT * FROM {table} WHERE record_key=?", (key,)).fetchone()
    if old is None and not historical:
        old = conn.execute(f"SELECT * FROM {table} WHERE source_url=? AND (source_id='' OR source_id=?){live_only}",
                           (values["source_url"], values["source_id"])).fetchone()
    if old:
        if issuer_quarter and old["publisher"] == "SEC EDGAR":
            return
        sec_upgrade = (table == "financial_reports" and values["publisher"] == "SEC EDGAR"
                       and old["source_id"].startswith("issuer-"))
        if not sec_upgrade and old["observed_at"] > values["observed_at"]:
            return
        prior_key, part = old["record_key"], old["storage_partition"]
        if key != prior_key and not prior_key.startswith(("id:", "doc:", "history:")):
            conn.execute(f"UPDATE {table}_{part} SET record_key=? WHERE record_key=?", (key, prior_key))
        else:
            key = prior_key
        for f in {"source_id", "document_no"} | {f for f in ("geo", "geo_basis", "decision_excerpt") if f not in row}:
            if f in values and not values[f]:
                values[f] = old[f]
        if "decision_excerpt" in values and not values["decision_excerpt"] and values["source_url"]==old["source_url"]:
            values["decision_excerpt"]=old["decision_excerpt"]
    store_classified(conn, table, key, values, old["storage_partition"] if old else None)


def domain_snapshot(root, domain, batches=(), *, imported=None, include_history=False):
    """A complete job-board snapshot also supplies its publisher and all listed source IDs."""
    tables = TABLES[domain]
    archive = root / "data" / f"{domain}.json"
    disclosures = enterprise_disclosures(root) if domain == "enterprise" else {}
    hiring = employment_disclosures(employment_refresh(root)) if domain == "enterprise" else {}
    industries = enterprise_industry_index(root) if domain == "enterprise" else {}

    def store(conn, table, row):
        industry = industries.get(normalized(row.get("entity") or ""))
        save_row(conn, table, dict(row, industry=industry) if industry else row)

    with closing(sqlite3.connect(database_path(root, domain), timeout=30)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        baseline = json.loads(archive.read_text(encoding="utf-8")) if archive.exists() else {}
        conn.execute("CREATE TABLE IF NOT EXISTS institution_rulesets(library TEXT PRIMARY KEY, digest TEXT NOT NULL)")
        for table in tables:
            prepare_partitions(conn, table)
            for snapshot in (baseline, imported or {}, disclosures, hiring):
                for row in archive_rows(snapshot, table):
                    store(conn, table, row)
        for table, rows, complete_board, stamp in batches:
            if table not in tables:
                raise ValueError(f"{table} 不属于 {domain}")
            if complete_board:
                publisher, listed = complete_board
                if table != "job_postings" or any(r["publisher"] != publisher for r in rows):
                    raise ValueError("岗位快照来源不一致")
                active_ids = {str(r["source_id"]) for r in rows}
                if not active_ids <= listed:
                    raise ValueError("岗位清单缺少已采集的岗位 ID")
                old = conn.execute("SELECT record_key,source_id,status,storage_partition FROM job_postings WHERE publisher=? AND cohort='' AND observed_at<=?",
                                   (publisher, stamp)).fetchall()
                for r in old:
                    if r["source_id"] in active_ids:
                        continue
                    status = "地点移出采集范围" if r["source_id"] in listed else "已下架"
                    if r["status"] != status:
                        conn.execute(f"UPDATE job_postings_{r['storage_partition']} SET status=?,observed_at=? WHERE record_key=?",
                                     (status, stamp, r["record_key"]))
            for row in rows:
                store(conn, table, dict(row, observed_at=stamp))
        result = {}
        for table in tables:
            fields = ",".join(COMMON + EXTRA[table] + ("classification",))
            where = " WHERE cohort=''" if table == "job_postings" else ""
            result[table] = [unpack_row(row) for row in conn.execute(f"SELECT {fields} FROM {table}{where} ORDER BY source_url,record_key")]
        partitioned = {part:{t:[r for r in result[t] if r["classification"]["partition"] == part] for t in tables} for part in PARTITIONS}
        if (archive.exists() or batches or imported is not None or disclosures or hiring) and partitioned != baseline:
            with atomic_text(archive) as stream:
                json.dump(partitioned, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
        if include_history and domain == "enterprise":
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='employment_surveys'").fetchone():
                originals = {}
                for role_id, fields in conn.execute("SELECT role_id, fields FROM employment_source_rows ORDER BY ref"):
                    originals.setdefault(role_id, json.loads(fields))
                for row in conn.execute(f"SELECT {','.join(COMMON + EXTRA['job_postings'])},classification FROM job_postings WHERE cohort<>'' ORDER BY entity,title"):
                    source = originals.get(row["source_id"], {})
                    result["job_postings"].append(dict(unpack_row(row), education=source.get("D", ""), places=source.get("H", ""),
                                                       eligibility=source.get("C", "")))
                result["employment_surveys"] = [dict(row) for row in conn.execute(
                    "SELECT * FROM employment_surveys ORDER BY entity,month")]
        return result


def technology_snapshot(root, incoming=None, *, replace=False):
    archive = root / "data/tech_radar.json"
    with closing(sqlite3.connect(database_path(root, "technology"), timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS technologies(source_url TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, data TEXT NOT NULL)")
        baseline = json.loads(archive.read_text(encoding="utf-8")) if archive.exists() else {}
        if replace and incoming:
            conn.execute("DELETE FROM technologies")
            rows = list(incoming)
        else:
            rows = baseline.get("items", []) + (incoming or [])
        for row in rows:
            conn.execute("INSERT INTO technologies VALUES(?,?,?,?) ON CONFLICT(source_url) DO UPDATE SET "
                         "name=excluded.name,category=excluded.category,data=excluded.data",
                         (canonical_url(row["url"]), row["name"], row.get("category", ""), json.dumps(row, ensure_ascii=False)))
        items = [json.loads(r[0]) for r in conn.execute("SELECT data FROM technologies ORDER BY rowid")]
        if incoming:
            from collab_utils import now_str
            with atomic_text(archive) as stream:
                json.dump({"updated_at": now_str(), "total": len(items), "items": items}, stream, ensure_ascii=False, indent=2)
        return items
