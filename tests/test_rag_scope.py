"""Retrieval scope on the real index: answerable questions answer, unrelated ones abstain."""

import json
from pathlib import Path

import pytest

from src import rag

CASES = json.loads((Path(__file__).parent / "data/rag_evaluation.json").read_text())["cases"]
IN_SCOPE = [c for c in CASES if c.get("source")]
OUT_OF_SCOPE = [
    "What must a high-volume base do to get a license?",
    "How many Uber drivers are there in Chicago?",
    "What is Uber's stock price?",
    "What is the capital of France?",
    "Who won the 2024 World Series?",
    "How do I reset my Uber account password?",
    "What is the speed limit on the FDR Drive?",
]


@pytest.mark.parametrize("case", IN_SCOPE, ids=[c["id"] for c in IN_SCOPE])
def test_in_scope_questions_find_their_source(case):
    evidence = rag.retrieve(case["question"])
    assert any(e["metadata"]["file"] == case["source"] for e in evidence)
    assert rag.is_relevant(case["question"], evidence)


@pytest.mark.parametrize("question", OUT_OF_SCOPE)
def test_unrelated_questions_abstain(question):
    assert rag.answer(question, "extractive")["mode"] == "abstain"


def test_active_notice_outranks_withdrawn_one():
    evidence = rag.retrieve("How much is the congestion relief zone toll for a for-hire vehicle trip?")
    assert evidence[0]["metadata"]["status"] == "active"
    assert "24-10" in evidence[0]["metadata"]["title"]


def test_notice_chunks_have_no_press_block():
    rows = json.loads((rag.BUILD / "rag_chunks.json").read_text())
    notices = [r["text"] for r in rows if r["metadata"]["document_type"] == "historical_notice"]
    assert notices
    assert not any(
        "@tlc.nyc.gov" in t or "Beaver Street" in t or "For Immediate Release" in t for t in notices
    )
