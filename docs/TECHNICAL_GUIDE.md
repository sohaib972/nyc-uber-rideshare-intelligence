# Technical guide

Detailed setup, pipeline, warehouse, Spark/HDFS, RAG and interpretation notes. The
[README](../README.md) gives the overview and results.

## What is included

- A seeded 1% sample of **41,474,517** source rows from December 2024 and January
  2025: **415,152** sampled rows, **415,080** accepted rows after cleaning.
- A populated DuckDB star warehouse, SQL analytics, forecast outputs, real NOAA
  reference data and TLC zone boundaries; MySQL/MongoDB loaders and live read-only
  application queries across both operational databases.
- Spark ETL for local/HDFS/S3, Chroma with 384-dimensional MiniLM embeddings,
  Streamlit dashboard and retrieval-augmented generation adapters.
- Tested EC2/Docker deployment instructions, single-host HDFS configuration,
  and optional CloudFormation/EMR examples.
- Tests, provenance manifests, generated result tables and demonstration guidance.

The raw monthly files total about 999 MB and are available using the download
script; the repository includes the representative sample, reference data and
source documents. The sample itself contains real trips. Synthetic records are
limited to 100 driver records, 120 vehicles and 4,027 nested sessions and are clearly
marked. They are not joined to public trip rows or used for business conclusions.

## Quick start without Docker

Use Python **3.12**, 8 GB RAM or more, and approximately 2 GB free disk for the
sample project and dependencies. Run all commands from this directory. The first
dependency installation needs Internet access. Indexing downloads the MiniLM
embedding model once (about 80 MB) into `models/`.

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts/bootstrap.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m streamlit run app.py
```

macOS/Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/bootstrap.py
python -m pytest -q
python -m streamlit run app.py
```

Open http://localhost:8501. `bootstrap.py` builds the warehouse, analytics, forecast
and vector index into `build/` (a few minutes on a laptop). Stop the app before
rebuilding the warehouse. All data paths are relative to this
project; no path edits should be necessary. `bootstrap.py` stops on the first error.

## Full backend demonstration with Docker

Requires Docker Engine/Desktop with Compose v2 and at least 8 GB allocated memory.
Copy `.env.example` to `.env`. Generate four separate hexadecimal passwords using
`python -c "import secrets; print(secrets.token_hex(24))"` and set MYSQL_PASSWORD
and MONGO_PASSWORD, plus APP_MYSQL_PASSWORD and APP_MONGO_PASSWORD for the read-only
application users. Hex avoids connection-URI escaping problems. Keep `.env` private.

```bash
docker compose up --build -d
docker compose logs -f etl
docker compose ps -a
```

ETL creates/populates MySQL, MongoDB and the analytical warehouse before the app
starts. MySQL/MongoDB ports and Streamlit are bound to loopback. Existing port
conflicts can be fixed by changing only the host-side ports in `compose.yaml`.
Use `docker compose down` to stop; named database volumes persist. `down -v` deletes
those project volumes and should only be used when a complete reset is intended.

For existing local MySQL/MongoDB, set MYSQL_HOST, MYSQL_PORT, MYSQL_USER,
MYSQL_PASSWORD, MYSQL_DATABASE and MONGO_URI in your shell, then run
`python -m src.init_backends`. The selected MySQL user needs CREATE DATABASE,
CREATE TABLE, SELECT, INSERT and UPDATE/DELETE permissions in the project schema.
The loader can be rerun: source identifiers are upserted, not duplicated. It does
not alter other database names. The local tests used isolated temporary services,
not any pre-existing user database.

### Live integration and offline operation

Docker sets `BACKEND_MODE=live`. The app signs in as `project_reader` in each service,
using separately generated application passwords. MySQL grants SELECT only in
`uber_ops`; MongoDB grants the `read` role in that database. Initialization creates
the users when APP_MYSQL_PASSWORD and APP_MONGO_PASSWORD are supplied.

`src/operational.py` reads MySQL zone names and groups MongoDB synthetic sessions
whose start time falls within the sidebar's inclusive date range. It joins those
results by zone ID and displays them under Data & systems. Provider selection does
not apply to these unassigned synthetic sessions. The Operations map also reads
its geometry from MongoDB. There is still no driver-to-public-trip join.

For Python-only live operation, set BACKEND_MODE=live, MYSQL_HOST, MYSQL_PORT,
MYSQL_DATABASE, APP_MYSQL_PASSWORD, APP_MONGO_HOST, APP_MONGO_PORT and
APP_MONGO_PASSWORD before starting Streamlit. First run `src.init_backends` with
the administrative MYSQL_* and MONGO_URI settings and both application passwords.
The app never needs those administrative credentials. Without BACKEND_MODE=live,
the default is a clearly labeled offline snapshot backed by the bundled files.
A live connection failure is displayed; it is not silently disguised as file data.

The live check compares counts for the same date range in MongoDB and the bundled snapshot, checks
that the MySQL/MongoDB result matches the bundled source, and attempts writes that
both read-only accounts must reject. The live integration test records its result when run. With services configured, run
`TEST_LIVE_BACKENDS=1 python -m pytest -q` on Linux, or set
`$env:TEST_LIVE_BACKENDS='1'` before running pytest in PowerShell. Without services,
the live test is intentionally skipped; the other tests still run.

The standalone MongoDB smoke test verifies indexes, the schema validator,
driver and vehicle relationships, daily activity variation and repeated loads.

```bash
python scripts/verify_mongo.py
```

The command loads the synthetic records into the database named by
`MYSQL_DATABASE` (default `uber_ops`) using `MONGO_URI`.

## Pipeline and warehouse

1. `scripts/download_data.py` downloads monthly source Parquet with atomic files
   and SHA-256 manifests. The bundled sample does not require re-downloading the raw data.
2. `scripts/make_sample.py` scans bounded 65,536-row Arrow batches and retains each
   row with probability .01 using a filename-derived NumPy seed. Original physical
   row numbers identify rows; legitimate identical-looking trips are preserved.
3. `src.pipeline` validates provider, dates, duration, distance and money. Invalid
   main rows are counted by the first applicable exclusion reason. Waits outside
   0-120 minutes become null without dropping the associated fare/trip. Missing
   CBD fees stay null. Unknown zones map to -1.
4. NOAA daily SOD observations become `dim_weather`. Trace precipitation is grouped
   with rain; Celsius and millimetres are LCDv2 units. The Central Park series is
   a citywide proxy. No missing weather is silently filled with clear conditions.
5. `fact_trip` has one accepted sampled source row. Primary and foreign keys enforce the star relationships. The date dimension flags Christmas and New Year's Day and separately records the January 5 CBD launch. Dimensions are date, hour,
   provider, weather, and role-playing pickup/drop-off zone. `fact_zone_hour` stores
   additive sums and counts, so filtered means are recomputed correctly.
6. `src.analyze` runs the decision queries; `src.forecast` trains only on dates before
   January 25 and evaluates January 25-31. Forecasts for February 1-7 are based on
   all observed dates. Zero zone-hour cells are included. The seasonal model was
   preselected; the gradient model is an exploratory held-out comparison.

Run components independently with `python -m src.pipeline`, `python -m src.analyze`,
`python -m src.forecast`, `python scripts/convert_zones.py`, and `python -m src.rag
--index`. SQL definitions/queries are in `sql/`. Rebuilding recreates derived
warehouse tables; keep original source files and manifests to reproduce them.

### Verified HDFS / Spark execution on AWS Linux

With the app stack built and running, use the integrated runner:

```bash
sudo docker compose stop ollama
python3 bigdata/run.py setup
python3 bigdata/run.py sample
python3 bigdata/run.py full
```

The sample run writes Spark results to HDFS and imports them into a separate
warehouse with cell-by-cell reconciliation. The full run scans 41,474,517 rows
and computes quality and zone-hour aggregates without writing full Parquet or
loading a full warehouse. Both completed on EC2; dated evidence is under
`evidence/hdfs/`. See `bigdata/README.txt` for scope and resource settings.

The warehouse audit now records `scope`, `scope_basis`, `input_path`,
`input_is_bundled_sample` and `warehouse_loaded`. For custom curated paths, pass
`--scope sample` or `--scope full`; otherwise the scope is `unspecified`.
A non-default path never implies a full dataset. Older AWS evidence is preserved
unchanged and contains the previous path-based `sample_only` field.

### Other Spark execution options

```bash
python scripts/download_data.py --months 2024-12 2025-01
python scripts/make_sample.py --rate 0.01
docker compose --profile spark run --rm spark
```

The supplied Docker Spark profile runs the sample. It writes partitioned curated Parquet, zone-hour aggregates
and quarantined records under `build/spark/`. Native Linux with Java 11 can run:

```bash
pip install -r requirements-spark.txt
spark-submit --master local[2] jobs/spark_etl.py --input data/raw \
  --output build/spark-full --metrics-json build/spark_full_validation.json
python -m src.pipeline --input build/spark-full/curated \
  --spark-zone-hour build/spark-full/zone_hour --db build/full/warehouse.duckdb
```

The warehouse accepts recursive Parquet partitions. For full raw files, Spark
constructs source identities from file + content hash + duplicate ordinal; these
preserve duplicates but differ from physical row numbers in the bundled sample.
Spark's quality manifest accounts for all raw inputs; loading already-curated rows
into DuckDB will naturally show only accepted rows. Keep both manifests. Full
loading may require substantially more disk and RAM than the sample. On a running HDFS cluster, use `bash jobs/hdfs_pipeline.sh data/raw` to stage the data, run Spark, record HDFS evidence and build a separate warehouse from the Spark outputs. Use `SPARK_MASTER=local[2]` for a single-host Hadoop demonstration. Set `SPARK_OUTPUT_FILESYSTEM=local` to write Spark outputs to local storage while keeping the input on HDFS. Add more months explicitly; no
twelve-month run is claimed. Windows native Spark may lack Hadoop native write
libraries: use Docker/WSL/Linux for partition writes.

## RAG and LLM setup

Official TLC data dictionaries, rule pages and industry notices generate overlapping 180-word chunks with 50-word overlap. Run `python scripts/expand_corpus.py` to refresh the supplemental PDF corpus. Each has a URL, snapshot date and, where available, publication
date/page. MiniLM embeds chunks and queries into Chroma. Retrieval uses cosine
distance plus literal field/notice candidate retrieval. Withdrawn notices are ranked below active ones. Notice chunks have the repeated press-contact block removed. The cleaned index contains 62 documents and 144 chunks. The repository retains the excluded PDF; its extracted text is unreadable and is not embedded.

Default `extractive` mode shows evidence without LLM generation. For actual RAG:

```bash
docker compose --profile llm up -d ollama
docker compose exec ollama ollama pull qwen2.5:3b
```

Select `local` in the app. Docker's app points to Ollama automatically. For the
Python-only app, run Ollama locally, pull that model, and set:

```bash
export LOCAL_LLM_URL=http://127.0.0.1:11434/v1/chat/completions
export LOCAL_LLM_MODEL=qwen2.5:3b
python -m src.rag --question "When did the Congestion Relief Zone launch?" --mode local
```

PowerShell equivalents use `$env:LOCAL_LLM_URL='...'` and `$env:LOCAL_LLM_MODEL='...'`.
A llama.cpp server can also serve the OpenAI-compatible endpoint. The default model is `qwen2.5:3b`; set
`LOCAL_LLM_MODEL=qwen2.5:1.5b` in `.env` for the smaller model used in the December 4 AWS run. Neither is
production-grade legal advice. Every question, including driver pay, goes through retrieval; nothing is
hard-coded. `src/grounding.py` checks each generated sentence against its cited source: numbers, full dates
and negations must appear in the source, content words must be supported, and a sentence about a dataset
field is checked against that field's own dictionary definition. A faithful sentence without a citation is
cited by the checker; anything unsupported falls back to the retrieved text, and the rejected model answer
is shown separately in the app. Replaying the 18 recorded model answers in `evidence/rag_review/after/`,
the check accepts 14 and rejects 4, including both known factual errors (E02, E06); see
`tests/test_grounding.py`. Questions that are not about a dataset field or a notice number abstain when the
best passage's cosine distance is above 0.50. Prompts instruct the model to treat source
content as evidence, not instructions. Current/latest fee questions return a dated
source limitation; retrieval cannot certify an up-to-date regulation. The optional
Bedrock adapter uses the normal AWS credential chain and BEDROCK_MODEL_ID; no keys
are included and no Bedrock call is claimed as tested.

### Corpus cleaning and development evaluation

`src/corpus.py` extracts HTML article containers, removes navigation/contact
blocks, suppresses exact duplicates and labels dated notices as historical.
It records exclusions and publication-date extraction in `build/corpus_cleaning.json`.
Original PDFs/HTML are unchanged. A snapshot is not proof of current applicability.

The fixed 20-question development set and expected sources are in
`tests/data/rag_evaluation.json`. This is not a blind external benchmark.
Before/after retrieval outputs, raw generations and review notes are saved in
`evidence/rag_review/`. To repeat with a running local-model endpoint:

```bash
python scripts/evaluate_rag.py --generate --output evidence/rag_review/new-run
```

Fact-string matches and valid citation IDs are diagnostics, not automatic
semantic accuracy measurements. The check is lexical and conservative: some valid
paraphrases (for example answers that add an inference) still fall back. Review the saved answers alongside the cited passages.

## Interpretation rules

- Counts are sample counts, not a complete census. Uniform sampling supports
  approximate comparisons but sparse zone-hour cells can be noisy. Do not multiply
  small cells by 100 and present the result as exact demand.
- Completed trips omit unserved requests. Long waits are a service signal, not proof
  of a supply shortage. Public data lacks driver IDs and online time.
- `sum(driver_pay)*3600/sum(trip_time)` is pay per engaged passenger-trip hour,
  excluding tips/tolls and before driver expenses. It is not net hourly earnings
  or a test of minimum-pay compliance. Base-fare minus driver-pay is not Uber profit.
- NYS congestion surcharge and the MTA CBD fee are separate columns. Before/after
  comparisons do not establish causal policy effects. The equal 21-day windows
  still differ in holidays, weather and passenger mix.
- Weather results use one station and five snow days, not a causal weather model.
- Synthetic sessions never establish actual driver supply or utilization.

## Deployment and evidence

The December 4, 2026 EC2 deployment passed 50 tests against live MySQL and MongoDB
with no skips, and recorded sample HDFS-to-warehouse reconciliation and full
two-month Spark metrics. Run records are in [`evidence/`](../evidence/README.md); the
tested manual runbook is [aws/DEPLOYMENT.md](../aws/DEPLOYMENT.md).

Do not commit `.env`, credentials, virtual environments, temporary service data or
personal AWS configuration. Raw monthly files (`data/raw/`) and model weights
(`models/`) are downloaded on demand and ignored by Git.
