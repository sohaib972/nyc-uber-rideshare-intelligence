"""Check numbered-notice boundaries against the actual persisted index."""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.rag import ABSTENTION, answer


def verify(output, generate=False):
    """Check that numbered-notice questions cite only the requested notice or abstain."""
    cases = [
        ("What does Industry Notice 20-01 say?", "local", None),
        ("What does Notice 99-99 say?", "local", None),
        ("What does Industry Notice 20-04 say?", "extractive", (20, 4)),
    ]
    if generate:
        cases.append(("What does Industry Notice 20-04 say?", "local", (20, 4)))
    records = []
    output.parent.mkdir(parents=True, exist_ok=True)
    for question, mode, expected in cases:
        started = time.monotonic()
        result = answer(question, mode)
        if expected is None:
            passed = result == {"answer": ABSTENTION, "mode": "abstain", "sources": []}
        else:
            import re

            titles = [source["metadata"]["title"] for source in result["sources"]]
            passed = bool(titles) and all(
                re.match(r"20\s*[-\u2010-\u2015]\s*0?4\b", title) for title in titles
            )
        records.append(
            {
                "question": question,
                "requested_mode": mode,
                "passed": bool(passed),
                "seconds": round(time.monotonic() - started, 2),
                **result,
            }
        )
        output.write_text(
            json.dumps({"checked_utc": datetime.now(timezone.utc).isoformat(), "records": records}, indent=2),
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "question": question,
                    "passed": bool(passed),
                    "mode": result["mode"],
                    "source_titles": [s["metadata"]["title"] for s in result["sources"]],
                }
            ),
            flush=True,
        )
        if not passed:
            raise AssertionError("Notice source boundary failed: " + question)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    verify(args.output, args.generate)
