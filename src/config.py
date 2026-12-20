"""Paths are relative to the project root, never to a user's home directory."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
BUILD = ROOT / "build"
# WAREHOUSE_DB lets tests point the app at a temporary warehouse.
DB = Path(os.environ.get("WAREHOUSE_DB", BUILD / "warehouse.duckdb"))
for folder in [BUILD, DATA / "sample", DATA / "reference", DATA / "documents", DATA / "synthetic"]:
    folder.mkdir(parents=True, exist_ok=True)


def sql_path(path):
    """A path quoted for use inside a DuckDB SQL string literal."""
    return str(path).replace("\\", "/").replace("'", "''")
