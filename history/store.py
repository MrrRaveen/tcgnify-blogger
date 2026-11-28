import hashlib
import json
import os
import re
from datetime import datetime
from utils.github import upload_file

SNAPSHOT_RE = re.compile(r"^standard-(morning|evening)-(\d{4}-\d{2}-\d{2})\.json$")

def _snapshot_path(slot: str, date_str: str, data_dir: str = "data") -> str:
    return os.path.join(data_dir, f"standard-{slot}-{date_str}.json")

def load_previous_snapshot(slot: str, data_dir: str = "data", current_date: str | None = None):
    if not os.path.isdir(data_dir):
        return None
    candidates = []
    for fname in os.listdir(data_dir):
        match = SNAPSHOT_RE.match(fname)
        if not match or match.group(1) != slot:
            continue
        fdate = match.group(2)
        if current_date and fdate >= current_date:
            continue
        candidates.append((fdate, os.path.join(data_dir, fname)))
    if not candidates:
        return None
    with open(sorted(candidates)[-1][1], "r", encoding="utf-8") as fh:
        return json.load(fh)

def load_history(slot: str, data_dir: str = "data") -> list[dict]:
    if not os.path.isdir(data_dir):
        return []
    history = []
    for fname in sorted(os.listdir(data_dir)):
        match = SNAPSHOT_RE.match(fname)
        if not match or match.group(1) != slot:
            continue
        with open(os.path.join(data_dir, fname), "r", encoding="utf-8") as fh:
            history.append(json.load(fh))
    return history

def save_snapshot(slot, date_str, cards, facts, article_meta, data_dir="data", upload=True) -> str:
    os.makedirs(data_dir, exist_ok=True)
    path = _snapshot_path(slot, date_str, data_dir)

    payload = {
        "date": date_str,
        "slot": slot,
        "format": "standard",
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "cards": cards,
        "facts": facts,
        "article": article_meta,
    }
    raw = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()

    if os.path.exists(path):
        with open(path, "rb") as fh:
            existing = fh.read()
        if hashlib.sha256(existing).hexdigest() == digest:
            return path  # identical snapshot, no duplicate write

    with open(path, "wb") as fh:
        fh.write(raw)

    if upload and os.getenv("GITHUB_TOKEN"):
        repo_path = f"data/standard-{slot}-{date_str}.json"
        upload_file(repo_path, raw, f"Add {slot} snapshot {date_str}")
    return path
