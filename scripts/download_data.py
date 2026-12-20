"""Run from project root: python scripts/download_data.py --months 2024-12 2025-01.
Downloads official full monthly files atomically. About 1 GB for two months.
Use --months for the proposed 12-month extension. Never commits credentials.
"""

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def download(url, target):
    """Download one monthly TLC file and record its size and checksum."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        temp = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(url, timeout=180) as r, temp.open("wb") as f:
            while chunk := r.read(2**20):
                f.write(chunk)
        temp.replace(target)
    h = hashlib.sha256()
    with target.open("rb") as f:
        while chunk := f.read(2**20):
            h.update(chunk)
    return {
        "path": str(target.relative_to(ROOT)),
        "url": url,
        "sha256": h.hexdigest(),
        "bytes": target.stat().st_size,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--months", nargs="+", default=["2024-12", "2025-01"])
    a = p.parse_args()
    import re

    if any(not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", m) for m in a.months):
        p.error("Use YYYY-MM")
    records = []
    for month in a.months:
        name = f"fhvhv_tripdata_{month}.parquet"
        records.append(
            download("https://d37ci6vzurychx.cloudfront.net/trip-data/" + name, ROOT / "data/raw" / name)
        )
        print(name, "ready", flush=True)
    (ROOT / "data/full_download_manifest.json").write_text(json.dumps(records, indent=2))
