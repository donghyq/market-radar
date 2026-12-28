"""Check batch presence and reconcile actual dashboard payloads, never execute downloaded JS."""
import argparse
import base64
import datetime as dt
import json
import os
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from pathlib import Path

from collection_audit import decode_response
from collection_metrics import ROOT, read_runs, report, visible_keys
from signal_time import market_now

SLOTS = ((9, 20, "20 1 * * *"), (14, 20, "20 6 * * *"), (18, 0, "0 10 * * *"))


def expected_run(now):
    cutoff = now - dt.timedelta(minutes=90)
    return max((at, cron) for hour, minute, cron in SLOTS for back in (0, 1)
               if (at := cutoff.replace(hour=hour, minute=minute, second=0, microsecond=0)
                   - dt.timedelta(days=back)) <= cutoff)


def find_run(root, now, run_id=None):
    start, slot = expected_run(now)
    for run in reversed(list(read_runs(root, now.date(), 2))):
        if run_id:
            if run["batch_id"] == run_id:
                return run
        elif run["scheduled"] == slot and dt.datetime.fromisoformat(run["started"]) >= start:
            return run
    raise ValueError(f"未找到批次 {run_id or start.isoformat()}，请检查定时任务及待合入 PR")


def dashboard_reader(root, url=""):
    if url and (urlsplit(url).scheme != "https" or not urlsplit(url).hostname):
        raise ValueError("看板地址必须使用 HTTPS")

    def read(asset):
        ref = urlsplit(asset)
        if ref.scheme or ref.netloc or ref.path.startswith("/") or ".." in ref.path or "\\" in asset:
            raise ValueError("看板载荷路径不合法")
        if not url:
            return (root / "docs" / ref.path).read_text(encoding="utf-8")
        req = Request(url.rstrip("/") + "/" + asset, headers={"Cache-Control": "no-cache"})
        if auth := os.getenv("MARKET_RADAR_BASIC_AUTH"):
            req.add_unredirected_header("Authorization", "Basic " + base64.b64encode(auth.encode()).decode())
        with urlopen(req, timeout=30) as response:
            return decode_response(response.read(26*1024**2), limit=25*1024**2)
    return read


def read_dashboard(read):
    html = read("index.html")
    data, _ = json.JSONDecoder().raw_decode(html.split("const DATA = ", 1)[1].lstrip())
    assets = data["hosted_assets"]
    payload = json.loads(read(assets["market"]))
    if "parts" in payload:
        payload = json.loads("".join(json.loads(read(part)) for part in payload["parts"]))
    keys = visible_keys(payload["signals"])
    for src in assets.get("comment_chunks") or [assets.get("comments")]:
        if src:
            js = read(src)
            comments, _ = json.JSONDecoder().raw_decode(js.split("DATA.signals.concat(", 1)[1])
            keys.update(visible_keys(comments))
    return data.get("collection", {}), keys


def delivery_counts(folder, end):
    verified = {(end - dt.timedelta(days=n)).isoformat(): set() for n in range(7)}
    for path in folder.glob("delivery-*.json"):
        item = json.loads(path.read_text(encoding="utf-8"))
        if item["day"] in verified and item["new_content"] and item["online"]:
            verified[item["day"]].add(item["batch_id"])
    return {date: len(ids) for date, ids in verified.items()}


def verify_delivery(run, status, keys):
    if not status or not status.get("batch_id") or not status.get("checked"):
        raise ValueError("看板缺少批次信息")
    checked = dt.datetime.fromisoformat(status["checked"])
    expected = dt.datetime.fromisoformat(run["checked"])
    if checked < expected or (checked == expected and status["batch_id"] != run["batch_id"]):
        raise ValueError("看板发布延迟，尚未包含本轮新增")
    missing = {item["key"] for item in run["items"]} - keys
    if missing:
        raise ValueError(f"看板缺少 {len(missing)} 条新记录")
    if status["batch_id"] == run["batch_id"]:
        for field in ("new_signals", "new_comments"):
            if status.get(field) != run.get(field):
                raise ValueError("看板新增统计与采集汇总不一致")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--receipts", type=Path)
    args = parser.parse_args()
    now = market_now()
    run = find_run(ROOT, now, args.run_id)
    url = os.getenv("MARKET_RADAR_URL", "") if args.watch else ""
    if args.watch and not url:
        print("::warning::未配置 MARKET_RADAR_URL，仅核验主线产物，线上可见性待验证")
    status, keys = read_dashboard(dashboard_reader(ROOT, url))
    verify_delivery(run, status, keys)
    if run["partial"]:
        print("::warning::部分来源未完成", *run.get("alerts", []))
    print(f"批次 {run['batch_id']} · 已核对 {len(run['items'])} 条新增")
    if args.watch:
        end = now.date() - dt.timedelta(days=1)
        if args.receipts:
            folder = args.receipts
            folder.mkdir(exist_ok=True, parents=True)
            delivered = dt.datetime.fromisoformat(status["checked"]).astimezone(now.tzinfo)
            receipt = dict(day=delivered.date().isoformat(), batch_id=status["batch_id"],
                           new_content=bool(status.get("new_signals") or status.get("new_comments")),
                           online=bool(url))
            target = folder / f"delivery-{now:%Y%m%d-%H%M%S}.json"
            target.write_text(json.dumps(receipt), encoding="utf-8")
            counts = delivery_counts(folder, end)
            print("每日线上新增发布次数", counts)
            if any(n < 2 for n in counts.values()):
                print("::warning::尚无连续七天、每天两次的线上发布凭据")
        print(json.dumps({"入库": report(ROOT, end), "线上可见" if url else "主线产物": report(ROOT, end, keys)},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
