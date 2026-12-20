"""Evaluate a fixed question set; retain answers so automated checks are reviewable.

Run from the project: python scripts/evaluate_rag.py --output evidence/rag_review
Add --generate to call the configured local model. Metrics are narrow checks,
not an LLM judge or a general semantic accuracy score.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.rag import answer, retrieve  # noqa: E402 (needs the sys.path line above)


def evaluate(output, generate=False):
    """Run the fixed development questions and summarise retrieval and answers."""
    import requests

    output.mkdir(parents=True, exist_ok=True)
    dataset_path = ROOT / "tests/data/rag_evaluation.json"
    dataset = json.loads(dataset_path.read_text())
    records = []
    original_post = requests.post
    raw_responses = []

    def capture(*args, **kwargs):
        """Call the model and keep its raw reply for the review files."""
        response = original_post(*args, **kwargs)
        response.raise_for_status()
        raw_responses.append(response.json()["choices"][0]["message"]["content"])
        return response

    try:
        if generate:
            requests.post = capture
        for case in dataset["cases"]:
            raw_responses.clear()
            sources = retrieve(case["question"])
            files = [source["metadata"]["file"] for source in sources]
            record = {
                **case,
                "retrieved_files": files,
                "retrieval_hit_at_3": case["source"] in files if "source" in case else None,
            }
            if generate:
                result = answer(case["question"], "local")
                citations = set(re.findall(r"\[\d+\]", result["answer"]))
                available = {source["citation"] for source in result["sources"]}
                normalized = " ".join(result["answer"].casefold().split())
                record.update(
                    result=result,
                    raw_model_answers=list(raw_responses),
                    required_fact_strings_present=all(
                        fact.casefold() in normalized for fact in case["facts"]
                    ),
                    citation_ids_resolve=bool(citations) and citations.issubset(available),
                    expected_mode_observed=result["mode"] == case["expected_mode"]
                    if "expected_mode" in case
                    else None,
                )
            records.append(record)
            (output / "answers.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
            print(
                case["id"],
                "retrieval:",
                record["retrieval_hit_at_3"],
                "mode:",
                record.get("result", {}).get("mode", "not generated"),
                flush=True,
            )
    finally:
        requests.post = original_post
    scored = [row for row in records if row["retrieval_hit_at_3"] is not None]
    summary = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "protocol": dataset["protocol"],
        "dataset_sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
        "questions": len(records),
        "retrieval_cases": len(scored),
        "retrieval_hits_at_3": sum(row["retrieval_hit_at_3"] for row in scored),
        "generation_enabled": generate,
        "interpretation": "Fact-string and citation-ID checks are diagnostics, not semantic correctness or citation-support judgments.",
    }
    if generate:
        summary.update(
            model=os.environ.get("LOCAL_LLM_MODEL", "local"),
            modes={
                mode: sum(row["result"]["mode"] == mode for row in records)
                for mode in sorted({row["result"]["mode"] for row in records})
            },
            required_fact_string_checks=sum(
                row["required_fact_strings_present"] for row in records if "source" in row
            ),
            generation_calls=sum(len(row["raw_model_answers"]) for row in records),
        )
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    evaluate(args.output, args.generate)
