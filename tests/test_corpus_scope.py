"""Protect article boundaries, date interpretation and declared input scope."""

import pytest

from src.config import DATA
from src.corpus import clean_html, clean_pdf, notice_date
from src.pipeline import input_context


def test_article_boundary_excludes_sidebar_and_footer_without_losing_body():
    html = """<html><head><title>Site</title></head><body>
    <div class="agencies-about-links">Navigation distraction</div>
    <div class="about-description"><h1>Driver pay</h1>
    <p>Time, distance and utilization.</p><p>Time, distance and utilization.</p>
    <div><p>Rules do not set passenger fares.</p></div></div>
    <div>Footer distraction</div></body></html>"""
    text = clean_html(html)
    assert text.count("Time, distance and utilization.") == 1
    assert "Rules do not set passenger fares." in text
    assert "distraction" not in text and "Site" not in text


def test_publication_date_does_not_take_policy_effective_date():
    text = "Industry Notice #26-03 2/24/2026 For Immediate Release Rules effective March 1, 2026"
    assert notice_date(text) == "2026-02-24"
    assert notice_date("Rules effective March 1, 2026") is None


def test_notice_contact_block_is_not_embedded():
    source = "TLC contact header Industry Notice #20-01 Policy paragraph. If you have questions, call 311. Sincerely, TLC"
    assert clean_pdf(source, True) == "Industry Notice #20-01 Policy paragraph."


def test_exact_field_candidates_recover_ann_omissions(monkeypatch):
    from src import rag

    class Collection:
        def get(self, **kwargs):
            return {
                "documents": ["trip_time Total time in seconds for passenger trip.", "Other source"],
                "metadatas": [
                    {"file": "hvfhs_dictionary.pdf", "title": "Dictionary"},
                    {"file": "notice.pdf", "title": "Notice"},
                ],
                "embeddings": [[1.0, 0.0], [0.0, 1.0]],
            }

    monkeypatch.setattr(rag, "embedding", lambda: lambda values: [[1.0, 0.0]])
    result = rag.exact_candidates("Define trip_time", Collection(), set())
    assert len(result) == 1 and "seconds" in result[0]["text"]
    assert result[0]["distance"] == pytest.approx(0.0)


def test_custom_curated_path_does_not_imply_full_data(tmp_path):
    assert input_context(tmp_path)["scope"] == "unspecified"
    result = input_context(tmp_path, "sample")
    assert result["scope"] == "sample"
    assert result["input_is_bundled_sample"] is False
    assert "sample_only" not in result


def test_bundled_sample_cannot_be_declared_full():
    assert input_context(None)["scope"] == "sample"
    with pytest.raises(ValueError, match="cannot be declared full"):
        input_context(DATA / "sample", "full")
