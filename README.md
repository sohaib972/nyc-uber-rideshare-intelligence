# NYC Rideshare Intelligence

**An end-to-end data platform for 41.5 million NYC rideshare trips.** It covers Spark ETL on HDFS, a DuckDB star-schema warehouse, MySQL and MongoDB operational stores, a Streamlit analytics dashboard with forecasting, and a RAG assistant that answers questions from 62 official TLC documents. The assistant checks every sentence it writes against its cited source. Everything ran on AWS EC2 with Docker.

[![CI](https://github.com/sohaib972/nyc-uber-rideshare-intelligence/actions/workflows/ci.yml/badge.svg)](https://github.com/sohaib972/nyc-uber-rideshare-intelligence/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![PySpark](https://img.shields.io/badge/PySpark-3.5-E25A1C?logo=apachespark&logoColor=white)
![DuckDB](https://img.shields.io/badge/DuckDB-star_schema-FFF000?logo=duckdb&logoColor=black)
![MySQL](https://img.shields.io/badge/MySQL-8.0-4479A1?logo=mysql&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-8.0-47A248?logo=mongodb&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-dashboard-FF4B4B?logo=streamlit&logoColor=white)
![AWS](https://img.shields.io/badge/AWS-EC2-FF9900?logo=amazonwebservices&logoColor=white)

![Dashboard overview](docs/images/dashboard_overview.png)

## At a glance

| | |
|---|---|
| **Scale** | 41,474,517 trip records (Dec 2024 – Jan 2025) scanned by Spark on HDFS in 820 s on a single 2-vCPU EC2 host; 41,468,602 passed the quality rules |
| **Warehouse** | DuckDB star schema with enforced keys (`fact_trip`, `fact_zone_hour`, plus date, hour, zone, provider and weather dimensions); additive zone-hour sums keep filtered averages exact |
| **Operational data** | Normalised MySQL schema (5 foreign keys, CHECK constraints) and MongoDB documents with a 2dsphere geo index, read through read-only accounts |
| **Analytics** | 12 decision queries (window functions, `ROLLUP`, `QUALIFY`), a holdout-evaluated demand forecast, weather and policy-window comparisons |
| **GenAI** | Retrieval over 144 passages with MiniLM embeddings in Chroma; a local LLM (Ollama, Qwen2.5) or Amazon Bedrock writes the answer; a sentence-level grounding check rejects unsupported claims |
| **Quality** | 139 automated tests, GitHub Actions CI, cell-by-cell Spark ↔ warehouse reconciliation, and 50 tests passed on AWS against live databases |

## The question

NYC's High Volume For-Hire Vehicle records (Uber, Lyft) describe every completed trip: pickup zone, wait, fare, driver pay and fees. The project asks three operational questions:

1. **Where do passengers wait longest**, and which of those places have enough data to act on?
2. **How does driver pay vary** by provider, weather, and before/after the January 5, 2025 start of Manhattan congestion pricing?
3. **Can zone-hour demand be forecast** well enough to plan supply?

It also adds a document assistant, so analysts can check rules and field definitions without leaving the dashboard.

## Key findings

![Findings](docs/images/findings.png)

From the seeded 1% sample (415,080 accepted trips; 313,307 Uber and 101,773 Lyft):

| Finding | Evidence |
|---|---|
| **JFK is the best place to start on pickup waits.** It combines a long wait with a large sample. | Mean wait 7.68 min (90th percentile 13.48) across 5,595 Uber trips, against 4.92 min for all Uber trips. Charleston/Tottenville ranks higher (8.20 min) but has only 157 trips. |
| **Uber paid drivers more per trip than Lyft.** | $20.56 vs $18.65 per trip; $63.02 vs $59.42 per engaged hour (total pay ÷ passenger-trip time, excluding tips and tolls; not net earnings) |
| **Waits are longer on wet days.** | 5.16 min on rain or trace-precipitation days vs 4.74 min on dry days (Uber) |
| **Trips rose and pay per trip fell after January 5.** | In matched 21-day windows, Uber trips went from 100,422 to 105,597 (+5.2%), mean driver pay per trip from $20.91 to $18.74, and mean wait from 5.26 to 4.54 min |
| **A simple seasonal model is good enough.** | On the Jan 25–31 holdout (20 busiest zones, 3,360 zone-hours), the weekday-hour seasonal mean scored MAE 1.27 and a gradient-boosted model 1.25. The baseline was chosen before testing and was kept, because the gain is too small to justify the extra complexity. |

**Limitations.** Completed trips omit unserved requests, so a long wait is a service signal, not proof of a driver shortage. The before/after windows differ in holidays, weather and passenger mix, so they describe change but don't estimate the policy's effect. Weather comes from one station (Central Park). Public data has no driver IDs or online time, so the synthetic fleet in MySQL/MongoDB demonstrates the database design and is never used for conclusions.

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        TLC["NYC TLC trip records<br/>41.5M rows"]
        NOAA["NOAA daily weather"]
        GEO["Taxi zone shapes"]
        DOCS["62 TLC documents<br/>(PDF / HTML)"]
    end

    subgraph Batch["Batch processing"]
        HDFS[("HDFS")]
        SPARK["PySpark ETL<br/>quality rules, zone-hour rollup"]
        SAMPLE["Seeded 1% sample<br/>SHA-256 manifests"]
        ETL["Python ETL<br/>cleaning, dimensions"]
    end

    subgraph Storage
        DW[("DuckDB star schema")]
        MYSQL[("MySQL 3NF<br/>zones, fleet")]
        MONGO[("MongoDB<br/>sessions, geometry")]
        VEC[("Chroma<br/>384-d MiniLM vectors")]
    end

    subgraph Serving
        APP["Streamlit dashboard<br/>analytics, forecast"]
        RAG["Rules assistant<br/>retrieve, generate, ground"]
        LLM["Ollama Qwen2.5<br/>or Amazon Bedrock"]
    end

    TLC --> HDFS --> SPARK -->|"full-data rollup,<br/>reconciled"| DW
    TLC --> SAMPLE --> ETL --> DW
    NOAA --> ETL
    GEO --> ETL
    GEO --> MONGO
    ETL --> MYSQL
    ETL --> MONGO
    DOCS -->|"clean, chunk, embed"| VEC
    DW --> APP
    MYSQL -->|"read-only"| APP
    MONGO -->|"read-only, $geoIntersects"| APP
    VEC --> RAG
    LLM --> RAG
    RAG --> APP
```

Everything runs as Docker Compose services: on a laptop, or on one AWS EC2 host (t3.large) reached over an SSH tunnel. A second Compose stack runs single-node Hadoop (HDFS) for the full-data Spark job.

## Rules assistant: RAG with a grounding check

![Rules assistant](docs/images/rules_assistant.png)

Large language models paraphrase confidently and sometimes get facts wrong. The assistant treats the model's draft as a claim to verify:

1. **Retrieve.** Cosine search over 144 cleaned passages, combined with literal matching when a question names a dataset field (`driver_pay`) or a notice number. Withdrawn notices rank below active ones. Off-topic questions (distance > 0.50) get an honest "not enough evidence".
2. **Generate.** A local model (Ollama Qwen2.5) or Bedrock writes a short answer that cites passage numbers.
3. **Ground.** [`src/grounding.py`](src/grounding.py) splits the answer into sentences and checks each one against its cited passage:
   - numbers, dates and negations must appear in the source;
   - content words must be supported;
   - a sentence about a dataset field must match that field's own dictionary definition.

   If any sentence fails, the user sees the source text instead, and the rejected draft is shown separately for transparency.

**Result.** Replaying 18 recorded model answers, the check accepts 14 faithful paraphrases. An earlier word-for-word check accepted none. It rejects 4, including both answers that contained real factual errors ([replay](evidence/rag_review/grounding_replay.json)). Questions about current rates return a dated-source warning rather than a guess.

The interface shows a status badge on every answer, source cards with document type, date and match strength, and lets the user switch between quote-only, local AI and Bedrock modes. Every text in the assistant meets WCAG AAA (7:1) contrast, and a test enforces it.

## More of the dashboard

![Demand map and weekly heatmap](docs/images/demand_map_heatmap.png)

*Trips by pickup zone and by hour of week (sampled Uber trips). Other tabs cover earnings and fees, the forecast, and the live operational databases, including a "which zone contains this point?" lookup backed by MongoDB's geo index.*

Screenshots from the AWS deployment: [dashboard](evidence/aws/screenshots/dashboard.png) · [live MySQL + MongoDB panel](evidence/aws/screenshots/live_databases.png)

## Engineering highlights

- **Reproducible sampling.** A seeded 1% sample is drawn from bounded Arrow batches, so physical row identity is preserved and identical-looking trips aren't dropped. Downloads are recorded with URLs and SHA-256 checksums.
- **Explicit data quality.** Invalid rows are counted by reason; in the sample, 67 had invalid money values and 5 invalid distances. A bad wait time nulls only the wait (4,543 trips) and keeps the trip's pay. Missing CBD fees stay null, never zero.
- **Correct aggregation.** `fact_zone_hour` stores sums and observation counts, so averages are recomputed for any filter instead of averaging averages.
- **Spark ↔ warehouse reconciliation.** The full-data rollup is loaded only if its totals match Spark's own metrics. Every sample zone-hour cell was checked against the trip fact.
- **Least privilege.** The app connects with read-only MySQL and MongoDB accounts (write attempts are tested to fail), and the services listen on loopback only.
- **Tests and CI.** 139 tests cover business invariants, SQL, the full-data load, retrieval scope, grounding (including adversarial wrong answers) and the UI, which is driven through Streamlit's test harness. CI rebuilds the whole project from scratch and runs the Spark job on every push.

## Run it

Python 3.12 and about 2 GB of disk. The bootstrap step builds the warehouse, analytics, forecast and vector index in under a minute, after a one-time 80 MB download of the embedding model.

```bash
git clone https://github.com/sohaib972/nyc-uber-rideshare-intelligence.git
cd nyc-uber-rideshare-intelligence
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/bootstrap.py        # builds everything into build/
python -m pytest -q                # 2 tests skip without live databases / Spark output
streamlit run app.py               # http://localhost:8501
```

**Full stack with MySQL, MongoDB and a local LLM.** Copy `.env.example` to `.env`, set four random passwords, then:

```bash
docker compose up --build -d
docker compose --profile llm up -d ollama
docker compose exec ollama ollama pull qwen2.5:3b
```

**Spark and HDFS.** `python bigdata/run.py setup`, then `python bigdata/run.py sample` or `python bigdata/run.py full`. The full run downloads about 1 GB of raw data.

Details: [Technical guide](docs/TECHNICAL_GUIDE.md) · [AWS runbook](aws/DEPLOYMENT.md) · [Big-data runner](bigdata/README.txt) · [Run records](evidence/README.md)

## Repository layout

```
app.py                  Streamlit dashboard (5 tabs)
src/
  pipeline.py           ETL into the DuckDB star schema, data-quality audit, full-rollup load
  analyze.py            decision queries → build/analytics*.json / csv
  forecast.py           zone-hour demand forecast with a time-based holdout
  rag.py, corpus.py     document cleaning, chunking, retrieval, generation
  grounding.py          sentence-level citation check
  rag_ui.py             chat interface for the rules assistant
  init_backends.py      MySQL / MongoDB schema and loaders
  operational.py        read-only live queries, geo lookup
jobs/spark_etl.py       PySpark quality rules and zone-hour rollup (local, HDFS or S3)
bigdata/                single-node Hadoop + Spark runner (Docker Compose)
sql/                    warehouse DDL, MySQL schema, analytics queries
aws/                    EC2 runbook, CloudFormation and EMR examples
data/                   1% sample, NOAA weather, zone shapes, TLC documents, synthetic fleet
tests/                  pytest suite
evidence/               recorded AWS, HDFS and RAG-review outputs
```

## Data and credits

- Trip data: [NYC TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) (High Volume FHV, December 2024 and January 2025). Weather: [NOAA NCEI Local Climatological Data](https://www.ncei.noaa.gov/products/land-based-station/local-climatological-data), Central Park. Documents: NYC TLC data dictionary, driver-pay pages and industry notices, snapshot dated.
- Synthetic drivers, vehicles and sessions are clearly flagged (`is_synthetic`) and never joined to real trips.
- Built as a five-person team project for a graduate Big Data course (Fall 2026).
- Not affiliated with Uber, Lyft or the NYC Taxi & Limousine Commission. Outputs are analytical, not legal or regulatory advice.
