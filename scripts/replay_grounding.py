"""Replay recorded model answers through the current grounding check (no model needed).

python scripts/replay_grounding.py
Reads evidence/rag_review/after/answers.json (raw Qwen2.5-1.5B answers and the exact
sources each answer was given) and writes evidence/rag_review/grounding_replay.json.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.grounding import check_answer  # noqa: E402 (needs the sys.path line above)


def replay():
    """Check each recorded answer and save the decision with the reformatted answer."""
    records = json.loads((ROOT / "evidence/rag_review/after/answers.json").read_text())
    results = []
    for record in records:
        if not record.get("source") or not record["raw_model_answers"]:
            continue
        raw = record["raw_model_answers"][0]
        accepted, text = check_answer(raw, record["result"]["sources"], record["question"])
        results.append(
            {
                "id": record["id"],
                "question": record["question"],
                "raw_model_answer": raw,
                "accepted": accepted,
                "answer_after_check": text if accepted else None,
            }
        )
    summary = {
        "method": "Offline replay of recorded raw model answers with their recorded sources "
        "through src.grounding.check_answer. Earlier word-for-word check: 0 of 18 accepted.",
        "accepted": sum(r["accepted"] for r in results),
        "questions": len(results),
        "rejected_ids": [r["id"] for r in results if not r["accepted"]],
        "results": results,
    }
    target = ROOT / "evidence/rag_review/grounding_replay.json"
    target.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: summary[k] for k in ("accepted", "questions", "rejected_ids")}))


if __name__ == "__main__":
    replay()
