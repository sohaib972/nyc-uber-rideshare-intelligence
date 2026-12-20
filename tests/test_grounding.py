"""Replay real recorded model answers through the grounding check.

tests/data/recorded_model_answers.json is a copy of evidence/rag_review/after/answers.json:
the raw Qwen2.5-1.5B answers to the 20 development questions, with the exact
sources the model was given. The earlier word-for-word check accepted none of them.
"""

import json
from pathlib import Path

import pytest

from src.grounding import check_answer, dates, field_definitions, split_sentences

RECORDS = {
    r["id"]: r for r in json.loads((Path(__file__).parent / "data/recorded_model_answers.json").read_text())
}
# E02 invents "Uber, Lyft, and Via"; E06 swaps in neighbouring fields; E05 and E10
# add inferences ("does not necessarily represent the shift", "no match") not in the source.
EXPECTED_REJECTED = {"E02", "E05", "E06", "E10"}
SOURCE_QUESTIONS = [f"E{n:02d}" for n in range(1, 19)]


@pytest.mark.parametrize("case", SOURCE_QUESTIONS)
def test_recorded_answers(case):
    record = RECORDS[case]
    accepted, text = check_answer(
        record["raw_model_answers"][0], record["result"]["sources"], record["question"]
    )
    assert accepted == (case not in EXPECTED_REJECTED)
    if accepted:
        # Every accepted sentence ends up with a citation that exists.
        for _, citations in split_sentences(text):
            assert citations


def test_recorded_acceptance_rate():
    accepted = sum(
        check_answer(
            RECORDS[c]["raw_model_answers"][0], RECORDS[c]["result"]["sources"], RECORDS[c]["question"]
        )[0]
        for c in SOURCE_QUESTIONS
    )
    assert accepted == 14


NOTICE = RECORDS["E17"]["result"]["sources"]


@pytest.mark.parametrize(
    "question,generated,accepted",
    [
        ("What increase did Notice 26-03 announce?", "Notice 26-03 announced a 3.36% increase. [1]", True),
        ("What increase did Notice 26-03 announce?", "Notice 26-03 announced a 3.49% increase. [1]", False),
        ("When did the 26-03 increase start?", "The increase began March 1, 2026. [1]", True),
        ("When did the 26-03 increase start?", "The increase began March 1, 2025. [1]", False),
        ("Who gets the 26-03 increase?", "The increase applies to Lyft drivers only. [1]", False),
        ("What does notice 26-03 say?", "Rates increase 3.36%. [4]", False),
    ],
)
def test_numbers_dates_and_invented_details(question, generated, accepted):
    assert check_answer(generated, NOTICE, question)[0] == accepted


def test_field_definitions_ignore_field_words_inside_definitions():
    text = (
        "base_passenger_fare Base passenger fare before tolls, tips, taxes, and fees. "
        "tolls Total amount of all tolls paid in trip. tips Total amount of tips received from passenger."
    )
    definitions = field_definitions(text)
    assert (
        definitions["base_passenger_fare"].strip()
        == "Base passenger fare before tolls, tips, taxes, and fees."
    )
    assert definitions["tips"].strip() == "Total amount of tips received from passenger."


def test_full_dates_are_compared_as_dates():
    assert dates("Beginning March 1, 2026 and 2/24/2026") == {"2026-03-01", "2026-02-24"}
