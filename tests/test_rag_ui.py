"""The chat interface in the Rules assistant tab, driven through Streamlit's test harness."""

import re

import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

from src import rag_ui
from src.config import ROOT


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_ui, "FEEDBACK_LOG", tmp_path / "feedback.jsonl")
    st.cache_data.clear()
    yield AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    st.cache_data.clear()


def assistant_text(app, index=-1):
    return " ".join(m.value for m in app.chat_message[index].markdown)


def test_suggested_question_gives_cited_answer_and_source_card(app):
    assert not app.exception
    suggestion = next(b for b in app.button if b.label == "What does driver_pay include and exclude?")
    suggestion.click().run()
    assert not app.exception
    assert [m.name for m in app.chat_message] == ["user", "assistant"]
    text = assistant_text(app)
    assert ":blue-badge[:material/format_quote: Quoted from sources]" in text
    assert "Total driver pay (not including tolls or tips" in text
    assert "**[1]**" in text and "TLC HVFHS data dictionary" in text
    assert ":green-badge[Exact field match]" in text
    # Suggestions disappear once the conversation starts.
    assert not any(b.label.startswith("What does wav_request_flag") for b in app.button)


def test_unrelated_question_says_there_is_no_evidence(app):
    app.chat_input[0].set_value("What is the capital of France?").run()
    assert ":gray-badge[:material/help: Not enough evidence]" in assistant_text(app)


def test_local_ai_falls_back_to_quotes_when_not_running(app, monkeypatch):
    def offline(*args, **kwargs):
        raise requests.ConnectionError("no server")

    monkeypatch.setattr(requests, "get", offline)
    st.cache_data.clear()
    app.radio(key="rag_style").set_value("Local AI").run()
    app.chat_input[0].set_value("What does wav_request_flag mean?").run()
    assert not app.exception
    assert any("not available here" in i.value for i in app.chat_message[-1].info)
    assert ":blue-badge[:material/format_quote: Quoted from sources]" in assistant_text(app)


@pytest.mark.parametrize(
    "reply,badge",
    [
        (
            "wav_request_flag indicates whether the passenger requested a wheelchair-accessible vehicle (WAV). [1]",
            ":green-badge[:material/verified: Checked against sources]",
        ),
        (
            "wav_request_flag shows that the trip used a wheelchair. [1]",
            ":orange-badge[:material/report: AI answer rejected - showing sources]",
        ),
    ],
)
def test_local_ai_answers_are_checked(app, monkeypatch, reply, badge):
    class Response:
        ok = True

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": reply}}]}

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Response())
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: Response())
    st.cache_data.clear()
    app.radio(key="rag_style").set_value("Local AI").run()
    app.chat_input[0].set_value("What does wav_request_flag mean?").run()
    assert not app.exception
    assert badge in assistant_text(app)


def test_conversation_can_be_cleared(app):
    app.chat_input[0].set_value("What does wav_request_flag mean?").run()
    assert len(app.session_state["rag_messages"]) == 1
    clear = next(b for b in app.button if b.label == "Clear conversation")
    assert not clear.disabled
    clear.click().run()
    assert not app.chat_message
    assert app.session_state["rag_messages"] == []


def test_markdown_escaping_keeps_dollar_amounts_and_field_names():
    assert rag_ui.markdown_safe("a $2.50 fee and driver_pay") == r"a \$2.50 fee and driver\_pay"
    assert rag_ui.with_citation_marks(r"text \[1\] and [2]") == "text **[1]** and **[2]**"


def contrast(foreground, background):
    """WCAG 2 contrast ratio between two #RRGGBB colours."""

    def luminance(colour):
        channels = [int(colour.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_every_assistant_colour_reads_at_seven_to_one():
    """Banner text, chips, suggestion buttons and Streamlit's darkened badge colours meet WCAG AAA."""
    style = rag_ui.STYLE
    banner_stops = re.search(r"\.rag-hero \{background: linear-gradient\(([^)]*)\)", style).group(1)
    banner = re.findall(r"#[0-9A-F]{6}", banner_stops)
    for rule in [
        r"\.rag-hero h2 \{color: (#\w{6})",
        r"\.rag-hero h2 span \{color: (#\w{6})",
        r"\.rag-hero p \{color: (#\w{6})",
    ]:
        colour = re.search(rule, style).group(1)
        assert min(contrast(colour, stop) for stop in banner) >= 7, rule
    for background, colour in re.findall(r"\.rag-chip\.\w+ \{background: (#\w{6}); color: (#\w{6})", style):
        assert contrast(colour, background) >= 7, background
    tints = (
        "#FFFFFF #FBFAF4 #EEF4FF #F1FBF4 #F3F7FF #FFF6EC #F5F6F8 #FFFAEA #EDF5FF #F1FBF6 #F8F2FF #F5F4F2 #FFF1F2 #FFF6ED #F2F2F2"
    ).split()
    remapped = re.findall(r'\[style\*="color: rgb\([^)]*\)"\] \{color: (#\w{6}) !important', style)
    assert len(remapped) == 7
    for colour in remapped:
        assert min(contrast(colour, tint) for tint in tints) >= 7, colour
    for background, colour in re.findall(
        r"rag_group_\w+ button(?::hover)? \{background: (#\w{6});[^}]*color: (#\w{6})", style
    ):
        assert contrast(colour, background) >= 7, background
