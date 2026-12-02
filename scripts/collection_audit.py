"""Write collection coverage separately from the records and dashboard statistics."""

import json

from collab_utils import atomic_text
from signal_time import market_today, observed_now


def write_collection_coverage(root, domain, coverage, *, day=None):
    day = day or market_today()
    path = root / "data" / "coverage" / day.isoformat() / f"{domain}.json"
    with atomic_text(path) as out:
        json.dump({"day": day.isoformat(), "observed_at": observed_now(), **coverage},
                  out, ensure_ascii=False, indent=2)
        out.write("\n")
