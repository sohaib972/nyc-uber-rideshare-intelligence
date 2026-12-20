"""Regression cases for valid definition rewrites and unsupported model claims.

Model responses are controlled here; live-model verification is recorded separately.
"""

import pytest
import requests

from src import rag

SOURCE = {
    "text": (
        "wav_request_flag Did the passenger request a wheelchair-accessible "
        "vehicle (WAV)? (Y/N) wav_match_flag Did the trip occur in a "
        "wheelchair-accessible vehicle (WAV)? (Y/N) "
        "cbd_congestion_fee Per-trip charge for MTA's Congestion Relief Zone "
        "starting Jan. 5, 2025."
    ),
    "metadata": {
        "file": "hvfhs_dictionary.pdf",
        "title": "TLC HVFHS data dictionary",
        "publication_date": "2025-03-18",
    },
    "distance": 0.4,
    "citation": "[1]",
}


@pytest.mark.parametrize(
    "generated,accepted",
    [
        # The real AWS response that previously triggered an unnecessary fallback.
        (
            "wav_request_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV). [1]",
            True,
        ),
        (
            "wav_match_flag records whether the trip occurred in a wheelchair-accessible vehicle (WAV). [1]",
            True,
        ),
        ("Did the passenger request a wheelchair-accessible vehicle (WAV)? (Y/N) [1]", True),
        # Request and fulfilment are different facts, even in the same source chunk.
        (
            "wav_request_flag indicates whether the trip occurred in a wheelchair-accessible vehicle (WAV). [1]",
            False,
        ),
        (
            "wav_match_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV). [1]",
            False,
        ),
        (
            "wav_request_flag indicates whether the passenger did not request a wheelchair-accessible vehicle (WAV). [1]",
            False,
        ),
        (
            "wav_request_flag indicates whether the passenger requested and received a wheelchair-accessible vehicle (WAV). [1]",
            False,
        ),
        (
            "wav_request_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV). Driver pay excludes all fees. [1]",
            False,
        ),
        (
            "wav_request_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV). [2]",
            False,
        ),
        (
            "Did the passenger request a wheelchair-accessible vehicle (WAV)? (Y/N) [1] All requests were fulfilled.",
            False,
        ),
    ],
)
def test_generation_preserves_evidence(monkeypatch, generated, accepted):
    calls = []
    monkeypatch.setattr(rag, "retrieve", lambda question, k=3: [SOURCE])

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": generated}}]}

    def post(*args, **kwargs):
        calls.append(kwargs["json"])
        return Response()

    monkeypatch.setattr(requests, "post", post)
    result = rag.answer("What does wav_request_flag mean?", "local")
    assert len(calls) == 1  # A field-definition answer must still call the model.
    assert result["mode"] == ("local" if accepted else "extractive fallback")
    if accepted:
        assert result["answer"] == generated  # Preserve the model's actual answer.
    else:
        # The fallback quotes the field's definition from the retrieved chunk.
        assert result["answer"] == (
            "wav_request_flag: Did the passenger request a wheelchair-accessible vehicle (WAV)? (Y/N) [1]"
        )
        assert result["rejected_model_answer"] == generated


def test_missing_citation_is_added_only_when_supported(monkeypatch):
    """A faithful sentence without [1] is cited by the checker; an unsupported one is not."""
    monkeypatch.setattr(rag, "retrieve", lambda question, k=3: [SOURCE])
    replies = iter(
        [
            "wav_request_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV).",
            "wav_request_flag shows how many passengers used a wheelchair.",
        ]
    )

    class Response:
        def __init__(self):
            self.text = next(replies)

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": self.text}}]}

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response())
    first = rag.answer("What does wav_request_flag mean?", "local")
    assert first["mode"] == "local"
    assert first["answer"].endswith("(WAV). [1]")
    second = rag.answer("What does wav_request_flag mean?", "local")
    assert second["mode"] == "extractive fallback"


def test_rewrite_requires_complete_cited_definition():
    claim = (
        "wav_request_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV)."
    )
    incomplete = {
        **SOURCE,
        "text": "wav_request_flag Did the passenger request a wheelchair-accessible vehicle",
    }
    unrelated = {**SOURCE, "metadata": {**SOURCE["metadata"], "file": "other.html"}}
    assert not rag.supported_claim(claim, incomplete)
    assert not rag.supported_claim(claim, unrelated)
    assert not rag.supported_claim(claim, None)


def test_model_abstention_is_not_replaced_with_unrelated_passages(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda question, k=3: [SOURCE])

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": rag.ABSTENTION}}]}

    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response())
    result = rag.answer("What is the missing business metric?", "local")
    assert result["mode"] == "abstain"
    assert result["answer"] == rag.ABSTENTION
