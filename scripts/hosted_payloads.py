"""Split large hosted JSON payloads without changing their logical shape."""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from collab_utils import atomic_text

MAX_BYTES = 20 * 1024 * 1024


def payload_version(text):
    raw = text.encode("utf-8")
    # Distinguish a manifest from the previously cached, unsplit payload.
    prefix = "parts-" if len(raw) > MAX_BYTES else ""
    return prefix + hashlib.sha256(raw).hexdigest()[:12]


def write_payload(path, text, limit=MAX_BYTES):
    path.parent.mkdir(parents=True, exist_ok=True)
    keep = set()
    if len(text.encode("utf-8")) > limit:
        parts = []
        # Use complete Unicode code points. Each JSON-encoded character costs at most six bytes.
        width = max(1, (limit - 2) // 6)
        for n, pos in enumerate(range(0, len(text), width), 1):
            body = json.dumps(text[pos:pos+width], ensure_ascii=False)
            digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]
            part = path.with_name(f"{path.stem}-part-{n}.json")
            with atomic_text(part) as out:
                out.write(body)
            keep.add(part)
            parts.append(f"data/{part.name}?v={digest}")
        text = json.dumps({"parts": parts}, separators=(",", ":"))
    with atomic_text(path) as out:
        out.write(text)
    for old in path.parent.glob(f"{path.stem}-part-*.json"):
        if old not in keep:
            old.unlink()


def read_payload(path):
    body = path.read_text(encoding="utf-8")
    manifest = json.loads(body)
    if "parts" not in manifest:
        return body
    fragments = []
    for n, src in enumerate(manifest["parts"], 1):
        ref = urlsplit(src)
        if ref.path != f"data/{path.stem}-part-{n}.json" or ref.netloc or ref.scheme:
            raise ValueError(f"非法分片路径 {src}")
        part = (path.parent / Path(ref.path).name).read_text(encoding="utf-8")
        if ref.query != "v=" + hashlib.sha256(part.encode("utf-8")).hexdigest()[:12]:
            raise ValueError(f"分片版本不匹配 {src}")
        fragments.append(json.loads(part))
    return "".join(fragments)
