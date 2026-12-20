"""Linux Docker runner: setup, sample HDFS/Spark/warehouse, or full HDFS/Spark rollup.

full: all 41.5M rows go to HDFS; Spark writes only the zone-hour rollup back to
HDFS; the rollup is copied to build/full_zone_hour/ and loaded into the warehouse
as fact_zone_hour_full, reconciled against Spark's own totals.

Run from the project with python3 bigdata/run.py setup|sample|full.
Uses only Python's standard library on the host. Existing application images
supply warehouse dependencies. Every attempt gets a separate evidence directory.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKER = (["sudo"] if os.geteuid() else []) + ["docker"]
CLUSTER = DOCKER + ["compose", "-p", "uber-bigdata", "-f", str(ROOT / "bigdata/compose.yaml")]
APP = DOCKER + ["compose", "-f", str(ROOT / "compose.yaml")]


def execute(command, log=None, timeout=None, check=True):
    """Run a command from the project folder, optionally teeing its output to a log file."""
    print("Running: " + " ".join(command), flush=True)
    if log is None:
        return subprocess.run(command, cwd=ROOT, check=check, timeout=timeout)
    with log.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
        )
        for line in process.stdout:
            output.write(line)
            output.flush()
            print(line, end="", flush=True)
        code = process.wait()
    if check and code:
        raise subprocess.CalledProcessError(code, command)
    return code


def hdfs(*arguments):
    """Command line for an hdfs subcommand inside the NameNode container."""
    return CLUSTER + ["exec", "-T", "namenode", "hdfs", *arguments]


def capture(command, target):
    """Run a command and save its output as evidence."""
    return execute(command, log=target)


def check_cluster():
    """Wait until HDFS reports one live DataNode and leaves safe mode."""
    for attempt in range(45):
        result = subprocess.run(
            hdfs("dfsadmin", "-report"), cwd=ROOT, capture_output=True, text=True, timeout=20
        )
        if result.returncode == 0 and "Live datanodes (1)" in result.stdout:
            execute(hdfs("dfsadmin", "-safemode", "wait"), timeout=90)
            print("HDFS ready: one live DataNode.", flush=True)
            return
        if attempt % 5 == 0:
            print("Waiting for the HDFS DataNode to register...", flush=True)
        time.sleep(2)
    raise RuntimeError("HDFS not ready. Run: sudo docker compose -f bigdata/compose.yaml logs --tail=60")


def prepare():
    """Create the local working and evidence folders."""
    for directory in ("build/bigdata/spark-tmp", "evidence/hdfs"):
        (ROOT / directory).mkdir(parents=True, exist_ok=True)


def setup():
    """Pull the Hadoop and Spark images and start the HDFS NameNode and DataNode."""
    prepare()
    execute(CLUSTER + ["config", "--quiet"])
    execute(CLUSTER + ["pull", "namenode", "datanode", "spark-job"])
    execute(CLUSTER + ["up", "-d", "namenode", "datanode"])
    check_cluster()
    execute(hdfs("dfsadmin", "-report"))


def run(mode):
    """Copy input to HDFS, run Spark on it, and load the results (sample or full scope)."""
    prepare()
    run_id = mode + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    evidence = ROOT / "evidence/hdfs" / run_id
    evidence.mkdir()
    local = ROOT / "build/bigdata" / run_id
    local.mkdir()
    container_evidence = "/project/" + evidence.relative_to(ROOT).as_posix()
    container_local = "/project/" + local.relative_to(ROOT).as_posix()
    hdfs_root = "hdfs://namenode:8020/uber-nyc/" + run_id
    status = {
        "run_id": run_id,
        "scope": mode,
        "status": "running",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "warehouse_loaded": False,
        "hdfs_root": hdfs_root,
    }
    status_path = evidence / "run_status.json"
    status_path.write_text(json.dumps(status, indent=2))
    started = time.monotonic()
    try:
        check_cluster()
        capture(CLUSTER + ["ps", "-a"], evidence / "containers.txt")
        capture(hdfs("version"), evidence / "hadoop_version.txt")
        capture(hdfs("dfsadmin", "-report"), evidence / "hdfs_cluster.txt")
        if mode == "full":
            execute(
                [sys.executable, str(ROOT / "scripts/download_data.py"), "--months", "2024-12", "2025-01"],
                log=evidence / "download.log",
            )
            shutil.copy2(ROOT / "data/full_download_manifest.json", evidence / "input_manifest.json")
        folder = "raw" if mode == "full" else "sample"
        files = [
            ROOT / "data" / folder / f"fhvhv_tripdata_{month}.parquet" for month in ("2024-12", "2025-01")
        ]
        if not all(path.is_file() for path in files):
            raise FileNotFoundError("Both monthly Parquet files are required")
        # Read Parquet footers independently; counts must match Spark's full scan.
        count_code = (
            "import json,pyarrow.parquet as pq; "
            f"paths={['/project/' + p.relative_to(ROOT).as_posix() for p in files]!r}; "
            "print(json.dumps({'input_rows':sum(pq.ParquetFile(p).metadata.num_rows for p in paths)}))"
        )
        capture(APP + ["exec", "-T", "app", "python", "-c", count_code], evidence / "input_metadata.json")
        metadata = json.loads((evidence / "input_metadata.json").read_text())
        execute(hdfs("dfs", "-mkdir", "-p", hdfs_root + "/raw"))
        execute(
            hdfs(
                "dfs",
                "-put",
                *["/project/" + p.relative_to(ROOT).as_posix() for p in files],
                hdfs_root + "/raw/",
            )
        )
        capture(hdfs("dfs", "-ls", "-h", hdfs_root + "/raw"), evidence / "hdfs_input.txt")
        (evidence / "spark-events").mkdir()
        spark_command = CLUSTER + [
            "run",
            "--rm",
            "--no-deps",
            "spark-job",
            "--master",
            "local[2]",
            "--driver-memory",
            "3g",
            "--conf",
            "spark.sql.files.maxPartitionBytes=67108864",
            "--conf",
            "spark.eventLog.enabled=true",
            "--conf",
            "spark.eventLog.dir=file://" + container_evidence + "/spark-events",
            "/project/jobs/spark_etl.py",
            "--input",
            hdfs_root + "/raw",
            "--output",
            hdfs_root + "/output",
            "--shuffle-partitions",
            "48",
            "--metrics-json",
            container_evidence + "/spark_metrics.json",
        ]
        if mode == "full":
            # Write only the small zone-hour rollup, not 41M curated trips.
            spark_command.append("--aggregates-only")
        (evidence / "spark_command.json").write_text(json.dumps(spark_command, indent=2))
        execute(spark_command, log=evidence / "spark.log")
        metrics = json.loads((evidence / "spark_metrics.json").read_text())
        if metrics["input_rows"] != metadata["input_rows"]:
            raise RuntimeError("Spark input count differs from the original Parquet metadata")
        if metrics["input_rows"] != sum(metrics["quality"].values()):
            raise RuntimeError("Quality accounting does not cover all input rows")
        if metrics["aggregate_trips"] != metrics["quality"].get("accepted", 0):
            raise RuntimeError("Accepted trip totals do not reconcile")
        if mode == "sample":
            if not metrics["written"]:
                raise RuntimeError("Sample run must write actual HDFS outputs")
            capture(hdfs("dfs", "-ls", "-R", hdfs_root + "/output"), evidence / "hdfs_output.txt")
            capture(
                hdfs("fsck", "/uber-nyc/" + run_id, "-files", "-blocks", "-locations"),
                evidence / "hdfs_fsck.txt",
            )
            for name in ("curated", "zone_hour", "quarantine"):
                execute(hdfs("dfs", "-get", hdfs_root + "/output/" + name, container_local + "/" + name))
            # etl has a writable data mount; app's data mount is deliberately read-only.
            warehouse_command = APP + [
                "run",
                "--rm",
                "--no-deps",
                "--entrypoint",
                "python",
                "etl",
                "-m",
                "src.pipeline",
                "--input",
                container_local + "/curated",
                "--spark-zone-hour",
                container_local + "/zone_hour",
                "--db",
                container_local + "/warehouse.duckdb",
                "--scope",
                "sample",
            ]
            execute(warehouse_command, log=evidence / "warehouse.log")
            quality = json.loads((local / "quality.json").read_text())
            if (
                quality.get("zone_hour_source") != "Spark"
                or quality["accepted_rows"] != metrics["aggregate_trips"]
            ):
                raise RuntimeError("Warehouse does not report the imported Spark totals")
            if quality.get("scope") != "sample" or quality.get("warehouse_loaded") is not True:
                raise RuntimeError("Warehouse audit must identify the loaded sample explicitly")
            shutil.copy2(local / "quality.json", evidence / "warehouse_quality.json")
            status.update(
                warehouse_loaded=True, reconciliation="All cells checked by src.pipeline.load_spark_rollup"
            )
        else:
            if metrics["input_rows"] <= 415152 or metrics.get("outputs") != ["zone_hour"]:
                raise RuntimeError(
                    "Full run must scan more than the sample and write only the zone-hour rollup"
                )
            capture(hdfs("dfs", "-ls", "-R", hdfs_root + "/output"), evidence / "hdfs_output.txt")
            capture(
                hdfs("fsck", "/uber-nyc/" + run_id, "-files", "-blocks", "-locations"),
                evidence / "hdfs_fsck.txt",
            )
            execute(hdfs("dfs", "-get", hdfs_root + "/output/zone_hour", container_local + "/zone_hour"))
            # Install the rollup where every warehouse rebuild picks it up.
            target = ROOT / "build/full_zone_hour"
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(local / "zone_hour", target)
            shutil.copy2(evidence / "spark_metrics.json", target / "spark_metrics.json")
            warehouse_command = APP + [
                "run",
                "--rm",
                "--no-deps",
                "--entrypoint",
                "python",
                "etl",
                "-m",
                "src.pipeline",
            ]
            execute(warehouse_command, log=evidence / "warehouse.log")
            quality = json.loads((ROOT / "build/quality.json").read_text())
            full = quality.get("full_rollup", {})
            if not full.get("loaded") or full.get("accepted_trips") != metrics["aggregate_trips"]:
                raise RuntimeError("Warehouse did not load the reconciled full rollup")
            shutil.copy2(ROOT / "build/quality.json", evidence / "warehouse_quality.json")
            status.update(
                warehouse_loaded="fact_zone_hour_full",
                reconciliation="Rollup totals checked against spark_metrics.json by src.pipeline.load_full_rollup",
            )
            status["scope_detail"] = (
                "Full two-month quality scan on HDFS input; zone-hour rollup written to HDFS "
                "and loaded as fact_zone_hour_full; trip-level fact_trip remains the 1% sample"
            )
        status.update(
            status="passed",
            input_rows=metrics["input_rows"],
            accepted_rows=metrics["aggregate_trips"],
            spark_seconds=metrics["seconds"],
        )
    except Exception as error:
        status.update(status="failed", error=str(error))
        raise
    finally:
        status.update(
            finished_utc=datetime.now(timezone.utc).isoformat(),
            total_seconds=round(time.monotonic() - started, 2),
        )
        status_path.write_text(json.dumps(status, indent=2))
        print("Evidence: " + str(evidence), flush=True)
    print(json.dumps(status, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["setup", "sample", "full"])
    action = parser.parse_args().action
    if action == "setup":
        setup()
    else:
        run(action)
