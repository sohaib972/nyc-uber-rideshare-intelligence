"""Numbered notices must not be substituted with unrelated semantic matches."""

import pytest
import requests

from src import rag


class NoticeCollection:
    def __init__(self):
        self.metadata = [
            {
                "title": "20 - 02 Payment schedule",
                "file": "notice_20_02.pdf",
                "document_type": "historical_notice",
                "publication_date": "unknown",
            },
            {
                "title": "20 - 011 Other notice",
                "file": "notice_20_11.pdf",
                "document_type": "historical_notice",
                "publication_date": "unknown",
            },
        ]
        self.queries = []

    def count(self):
        return len(self.metadata)

    def get(self, **kwargs):
        return {"metadatas": self.metadata}

    def query(self, **kwargs):
        self.queries.append(kwargs)
        selected = [m for m in self.metadata if m["file"] in kwargs["where"]["file"]["$in"]]
        return {
            "documents": [["Payment schedule. References Industry Notice 20-01." for m in selected]],
            "metadatas": [selected],
            "distances": [[0.2 for m in selected]],
        }


@pytest.mark.parametrize(
    "question",
    [
        "What does Industry Notice 20-01 say?",
        "Explain notice #20-1.",
        "What does INDUSTRY NOTICE 20 – 01 say about driver_pay?",
    ],
)
def test_missing_notice_abstains_without_model_or_neighboring_sources(monkeypatch, question):
    collection = NoticeCollection()
    monkeypatch.setattr(rag, "collection", lambda: collection)

    def forbidden(*args, **kwargs):
        pytest.fail("A missing notice must not reach the language model")

    monkeypatch.setattr(requests, "post", forbidden)
    result = rag.answer(question, "local")
    assert result == {"answer": rag.ABSTENTION, "mode": "abstain", "sources": []}
    assert collection.queries == []


@pytest.mark.parametrize(
    "question",
    [
        "What does Industry Notice 20-02 say?",
        "Explain notice #20-2.",
        "What does notice 20 – 02 say about driver_pay?",
    ],
)
def test_existing_notice_restricts_vector_search_to_its_document(monkeypatch, question):
    collection = NoticeCollection()
    monkeypatch.setattr(rag, "collection", lambda: collection)
    result = rag.answer(question, "extractive")
    assert result["mode"] == "extractive"
    assert {r["metadata"]["file"] for r in result["sources"]} == {"notice_20_02.pdf"}
    assert collection.queries[0]["where"] == {"file": {"$in": ["notice_20_02.pdf"]}}
    assert collection.queries[0]["n_results"] == 1


def test_comparison_with_missing_requested_notice_abstains(monkeypatch):
    collection = NoticeCollection()
    monkeypatch.setattr(rag, "collection", lambda: collection)
    result = rag.answer("Compare Notice 20-02 with Notice 20-01.", "extractive")
    assert result["mode"] == "abstain" and result["sources"] == []


def test_notice_number_at_end_of_source_title_is_recognized(monkeypatch):
    collection = NoticeCollection()
    collection.metadata[0]["title"] = "June 3 - Payment schedule. Read Industry Notice 20-02"
    monkeypatch.setattr(rag, "collection", lambda: collection)
    result = rag.retrieve("Explain Notice 20-02.")
    assert [r["metadata"]["file"] for r in result] == ["notice_20_02.pdf"]
