"""Scan all source rows in bounded Arrow batches, then retain a seeded 1% sample.
Usage: python scripts/make_sample.py [--input data/raw] [--rate 0.01]
The physical source row ID preserves identical-looking legitimate trips.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]


def sample(input_dir, rate=0.01):
    """Write a seeded random sample of each monthly file in input_dir, keeping source row numbers."""
    if not 0 < rate <= 1:
        raise ValueError("rate must be in (0,1]")
    out = ROOT / "data/sample"
    out.mkdir(parents=True, exist_ok=True)
    records = []
    for path in sorted(Path(input_dir).glob("*.parquet")):
        seed = int.from_bytes(hashlib.sha256(path.name.encode()).digest()[:4], "little")
        rng = np.random.default_rng(seed)
        offset = 0
        kept = 0
        writer = None
        t0 = time.time()
        target = out / path.name
        temp = target.with_suffix(".part")
        pf = pq.ParquetFile(path)
        try:
            for batch in pf.iter_batches(batch_size=65536):
                n = batch.num_rows
                idx = np.flatnonzero(rng.random(n) < rate)
                table = pa.Table.from_batches([batch]).take(pa.array(idx))
                table = table.append_column("source_row", pa.array(idx + offset))
                table = table.append_column("source_file", pa.array([path.name] * len(idx)))
                if writer is None:
                    writer = pq.ParquetWriter(temp, table.schema, compression="zstd")
                writer.write_table(table)
                offset += n
                kept += len(idx)
            writer.close()
            writer = None
            temp.replace(target)
        finally:
            if writer:
                writer.close()
        rec = {
            "source_file": path.name,
            "source_rows_scanned": offset,
            "sample_rows": kept,
            "probability": rate,
            "seed": seed,
            "seconds": round(time.time() - t0, 2),
        }
        records.append(rec)
        print(json.dumps(rec), flush=True)
    if not records:
        raise FileNotFoundError(f"No parquet in {input_dir}")
    (ROOT / "data/sample_manifest.json").write_text(json.dumps(records, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--input", default=str(ROOT / "data/raw"))
    p.add_argument("--rate", type=float, default=0.01)
    a = p.parse_args()
    sample(a.input, a.rate)
