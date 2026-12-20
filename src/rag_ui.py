"""Chat interface for the TLC rules assistant (the "Rules assistant" tab in app.py).

render_assistant() draws:
* a conversation with the assistant, kept in st.session_state for this browser tab;
* suggested questions for first-time users;
* a status badge on every answer, so it is clear whether an AI answer passed the
  citation check, was replaced by the sources, or the assistant declined to answer;
* source cards with the document type, date, withdrawn/historical status, a match
  score and the cited excerpt, plus the full passage on request;
* settings: answer style (with a live check that the local model is running),
  number of sources, clear and download the conversation;
* thumbs up/down feedback, appended to build/rag_feedback.jsonl.
"""

import json
import os
import re
import time
from datetime import datetime, timezone

import streamlit as st

from src.config import BUILD

MODES = {
    "Quote sources": "extractive",
    "Local AI": "local",
    "Amazon Bedrock": "bedrock",
}
MODE_HELP = {
    "extractive": "No AI. Shows the exact passages that answer the question.",
    "local": "A local model (Ollama) writes a short answer. Every sentence is checked against its source.",
    "bedrock": "Amazon Bedrock writes a short answer. Every sentence is checked against its source.",
}
SUGGESTIONS = {
    "Data fields": [
        "What does driver_pay include and exclude?",
        "What does wav_request_flag mean?",
    ],
    "Pay rules": [
        "By how much did minimum driver pay rates increase in March 2026?",
        "What three components form the driver pay standard?",
    ],
    "Congestion pricing": [
        "How much is the congestion relief zone toll for a for-hire vehicle trip?",
        "What does Industry Notice 24-10 say?",
    ],
}
# How each answer mode from src.rag.answer() is shown: (badge text, badge colour, explanation).
# How each answer mode from src.rag.answer() is shown:
# (badge text, badge colour, badge icon, card tone used by STYLE, explanation).
STATUS = {
    "local": (
        "Checked against sources",
        "green",
        ":material/verified:",
        "checked",
        "Written by the local model; every sentence matches a cited source.",
    ),
    "bedrock": (
        "Checked against sources",
        "green",
        ":material/verified:",
        "checked",
        "Written by Bedrock; every sentence matches a cited source.",
    ),
    "extractive": (
        "Quoted from sources",
        "blue",
        ":material/format_quote:",
        "quoted",
        "Exact text from the official documents.",
    ),
    "extractive fallback": (
        "AI answer rejected - showing sources",
        "orange",
        ":material/report:",
        "rejected",
        "The model's answer did not match its sources, so the sources are shown instead.",
    ),
    "abstain": (
        "Not enough evidence",
        "gray",
        ":material/help:",
        "abstain",
        "None of the indexed documents answers this question.",
    ),
    "dated-source limitation": (
        "Check the TLC website",
        "orange",
        ":material/event:",
        "dated",
        "The documents are dated snapshots and cannot confirm today's rates.",
    ),
}
# document_type -> (label, badge colour, card tone)
DOCUMENT_TYPES = {
    "data_dictionary": ("Data dictionary", "blue", "dictionary"),
    "historical_notice": ("TLC industry notice", "orange", "notice"),
    "reference_page": ("Reference page", "violet", "reference"),
}
SUGGESTION_GROUPS = {
    "Data fields": ("data", ":blue[:material/dataset: **Data fields**]"),
    "Pay rules": ("pay", ":green[:material/payments: **Pay rules**]"),
    "Congestion pricing": ("toll", ":orange[:material/traffic: **Congestion pricing**]"),
}
# Colours for the assistant tab only; the rest of the dashboard stays black and white
# for the report. Palette: the deck's ink (#10151B) and taxi amber (#F5B800), plus
# green / blue / orange / red / violet for answer and source status.
STYLE = """
<style>
.rag-hero {background: linear-gradient(120deg, #0B0F14 0%, #121922 60%, #18212C 100%);
  border-radius: 16px; padding: 22px 26px 18px; border-bottom: 4px solid #F5B800; margin-bottom: 6px;}
.rag-hero h2 {color: #FFFFFF; margin: 0; padding: 0; font-size: 1.7rem; font-weight: 700;}
.rag-hero h2 span {color: #FFC629;}
.rag-hero p {color: #E8EDF3; margin: 6px 0 14px; font-size: 1rem; font-weight: 500;}
.rag-chip {display: inline-block; padding: 4px 12px; margin: 0 8px 4px 0; border-radius: 999px;
  font-size: 0.85rem; font-weight: 700;}
.rag-chip.amber {background: #F5B800; color: #10151B;}
.rag-chip.green {background: #6EE7A0; color: #052E1A;}
.rag-chip.blue {background: #93C5FD; color: #0B1E3F;}

.st-key-rag_suggest {background: #FBFAF4; border: 1px solid #EDE6CF; border-radius: 14px; padding: 16px 18px;}
.st-key-rag_group_data button {background: #EFF5FF; border-color: #A9C4FA; color: #1E3A8A;}
.st-key-rag_group_data button:hover {background: #DCE8FF; border-color: #2563EB; color: #1E3A8A;}
.st-key-rag_group_pay button {background: #EEFBF2; border-color: #96DDB0; color: #14532D;}
.st-key-rag_group_pay button:hover {background: #DCF5E5; border-color: #16A34A; color: #14532D;}
.st-key-rag_group_toll button {background: #FFF7DB; border-color: #F2CF5B; color: #5C3B00;}
.st-key-rag_group_toll button:hover {background: #FFEFB3; border-color: #D99A00; color: #5C3B00;}

/* Readability: every text in the assistant at 7:1 contrast or better (WCAG AAA).
   Streamlit's own badge / coloured-text palette sits at 5.4-6.6:1 on tinted cards, so it is
   darkened here; captions lose their 60% fade; disabled buttons stay readable. */
[class*="st-key-rag_"] [style*="color: rgb(36, 79, 180)"] {color: #1A3C8F !important;}
[class*="st-key-rag_"] [style*="color: rgb(12, 90, 68)"] {color: #0A4A38 !important;}
[class*="st-key-rag_"] [style*="color: rgb(155, 69, 25)"] {color: #7A3410 !important;}
[class*="st-key-rag_"] [style*="color: rgb(158, 48, 59)"] {color: #80202B !important;}
[class*="st-key-rag_"] [style*="color: rgb(111, 51, 184)"] {color: #5A2398 !important;}
[class*="st-key-rag_"] [style*="color: rgb(104, 98, 85)"] {color: #4A463D !important;}
[class*="st-key-rag_"] [style*="color: rgb(149, 107, 15)"] {color: #5F4306 !important;}
[class*="st-key-rag_"] a {color: #1A3C8F;}
[class*="st-key-rag_"] [data-testid="stCaptionContainer"] {opacity: 1; color: #3F4652;}
.st-key-rag_settings button:disabled {background: #F3F4F6; border-style: dashed; cursor: not-allowed;}
.st-key-rag_settings button:disabled, .st-key-rag_settings button:disabled * {color: #40464F !important; opacity: 1;}
[data-testid="stChatInput"] textarea::placeholder {color: #454B55; opacity: 1;}

[data-testid="stChatMessage"]:has([class*="st-key-rag_q_"]) {background: #EEF4FF;
  border: 1px solid #D6E4FF; border-radius: 14px;}
[data-testid="stChatMessage"]:has([class*="st-key-rag_q_"]) [data-testid="stChatMessageAvatarCustom"] {
  background: #2563EB; color: #FFFFFF; border: none;}
[data-testid="stChatMessage"]:has([class*="st-key-rag_a_"]) [data-testid="stChatMessageAvatarCustom"] {
  background: #F5B800; color: #10151B; border: none;}
[class*="st-key-rag_a_"] {border-radius: 12px; padding: 14px 16px 10px;}
[class*="st-key-rag_a_checked"] {background: #F1FBF4; border-left: 5px solid #16A34A;}
[class*="st-key-rag_a_quoted"] {background: #F3F7FF; border-left: 5px solid #2563EB;}
[class*="st-key-rag_a_rejected"] {background: #FFF6EC; border-left: 5px solid #EA7A0C;}
[class*="st-key-rag_a_abstain"] {background: #F5F6F8; border-left: 5px solid #9CA3AF;}
[class*="st-key-rag_a_dated"] {background: #FFFAEA; border-left: 5px solid #D99A00;}

[class*="st-key-rag_src_"] {background: #FFFFFF;}
[class*="st-key-rag_src_dictionary"] {border-left: 5px solid #2563EB !important;}
[class*="st-key-rag_src_notice"] {border-left: 5px solid #F5B800 !important;}
[class*="st-key-rag_src_withdrawn"] {border-left: 5px solid #DC2626 !important;}
[class*="st-key-rag_src_reference"] {border-left: 5px solid #7C3AED !important;}

.st-key-rag_settings {background: #FBFAF4; border: 1px solid #EDE6CF; border-radius: 14px; padding: 16px 16px 12px;}
[data-testid="stChatInput"] {border: 2px solid #F5B800 !important; border-radius: 14px;}
</style>
"""
FEEDBACK_LOG = BUILD / "rag_feedback.jsonl"


def markdown_safe(text):
    """Escape characters Streamlit markdown would treat as formatting ($ as maths, _ as italics)."""
    return re.sub(r"([\\$_*`#])", r"\\\1", text)


def with_citation_marks(text):
    """Show [1], [2] ... in bold so citations stand out in the answer."""
    return re.sub(r"\\\[(\d+)\\\]|\[(\d+)\]", lambda m: f"**[{m.group(1) or m.group(2)}]**", text)


@st.cache_data(ttl=30, show_spinner=False)
def local_model_available(url):
    """True when the OpenAI-compatible local model server answers within one second."""
    try:
        import requests

        return requests.get(url.replace("/chat/completions", "/models"), timeout=1).ok
    except Exception:
        return False


def mode_available(mode):
    """(available, reason) for an answer mode in this environment."""
    if mode == "local":
        url = os.environ.get("LOCAL_LLM_URL", "http://127.0.0.1:8080/v1/chat/completions")
        if local_model_available(url):
            return True, f"Local model is running ({os.environ.get('LOCAL_LLM_MODEL', 'local')})."
        return (
            False,
            "The local model is not running. Start it with: docker compose --profile llm up -d ollama",
        )
    if mode == "bedrock":
        if os.environ.get("BEDROCK_MODEL_ID"):
            return True, "Bedrock model: " + os.environ["BEDROCK_MODEL_ID"]
        return False, "Set BEDROCK_MODEL_ID and AWS credentials to use Bedrock."
    return True, "Always available."


def excerpt(source, question, limit=420):
    """The part of a passage worth showing: a field's definition, or the start of the passage."""
    from src.grounding import field_definitions
    from src.rag import question_fields

    if source["metadata"].get("file") == "hvfhs_dictionary.pdf":
        definitions = field_definitions(source["text"])
        for field in question_fields(question):
            if field in definitions:
                return f"{field}: {definitions[field].strip()}"
    text = " ".join(source["text"].split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def highlight(text, question):
    """Bold the question's longer words inside an excerpt (after escaping markdown)."""
    safe = markdown_safe(text)
    words = {w for w in re.findall(r"[A-Za-z]{5,}", question)}
    for word in sorted(words, key=len, reverse=True):
        safe = re.sub(rf"(?<![\w*])({re.escape(word)})(?![\w*])", r"**\1**", safe, flags=re.I)
    return safe


def match_label(source, question):
    """(label, colour) saying why a source was chosen, in words rather than a raw score."""
    from src.grounding import field_definitions
    from src.rag import question_fields, requested_notices

    metadata = source["metadata"]
    fields = question_fields(question)
    if fields and metadata.get("file") == "hvfhs_dictionary.pdf":
        if any(field in field_definitions(source["text"]) for field in fields):
            return "Exact field match", "green"
    if requested_notices(question) and metadata.get("document_type") == "historical_notice":
        return "Requested notice", "green"
    distance = float(source.get("distance", 1))
    if distance <= 0.35:
        return "Strong match", "blue"
    if distance <= 0.5:
        return "Moderate match", "blue"
    return "Weak match", "gray"


def source_card(source, question, message_index, position):
    """One bordered card per retrieved source, with a coloured edge for its document type."""
    metadata = source["metadata"]
    label, colour, tone = DOCUMENT_TYPES.get(metadata.get("document_type"), ("Document", "gray", "reference"))
    if metadata.get("status") == "withdrawn":
        tone = "withdrawn"
    with st.container(border=True, key=f"rag_src_{tone}_{message_index}_{position}"):
        title = markdown_safe(metadata.get("title", "Source"))
        st.markdown(f"**{source['citation']}** [{title}]({metadata.get('url', '')})")
        badges = st.container(horizontal=True, gap="small")
        with badges:
            st.badge(label, color=colour, icon=":material/description:")
            if metadata.get("status") == "withdrawn":
                st.badge("Withdrawn - no longer in effect", color="red", icon=":material/block:")
            elif metadata.get("document_type") == "historical_notice":
                st.badge("Historical - check effective dates", color="orange", icon=":material/history:")
            date = str(metadata.get("publication_date", ""))
            if date[:2] in ("19", "20"):
                st.badge("Dated " + date[:10], color="gray", icon=":material/calendar_today:")
            label, colour = match_label(source, question)
            st.badge(label, color=colour)
        st.markdown(highlight(excerpt(source, question), question))
        with st.expander("Full passage", expanded=False):
            st.write(source["text"])


def log_feedback(message_index):
    """Save a thumbs up/down rating for one answer to build/rag_feedback.jsonl."""
    rating = st.session_state.get(f"rag_feedback_{message_index}")
    message = st.session_state.rag_messages[message_index]
    message["rating"] = rating
    record = {
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "question": message["question"],
        "answer_mode": message["result"]["mode"],
        "rating": "up" if rating == 1 else "down" if rating == 0 else None,
        "sources": [s["metadata"].get("file") for s in message["result"]["sources"]],
    }
    try:
        with FEEDBACK_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass  # A read-only deployment still keeps the rating for this session.


def assistant_message(message, index):
    """Draw one assistant answer: status badge, answer, sources and feedback."""
    result = message["result"]
    label, colour, icon, _, explanation = STATUS.get(
        result["mode"], (result["mode"], "gray", None, "abstain", "")
    )
    st.badge(label, color=colour, icon=icon)
    st.caption(explanation)
    sources = result["sources"]
    if result["mode"] == "abstain":
        st.markdown(markdown_safe(result["answer"]))
        st.markdown(
            "Try naming a data field (for example `driver_pay`), a notice number, or a pay or toll rule."
        )
    elif result["mode"] in ("extractive", "extractive fallback") and "\n\n" in result["answer"]:
        st.markdown("The most relevant passages are below.")
    else:
        st.markdown(with_citation_marks(markdown_safe(result["answer"])))
    if result.get("rejected_model_answer"):
        with st.expander("See the AI answer that was rejected"):
            st.write(result["rejected_model_answer"])
    if sources and result["mode"] != "abstain":
        st.markdown(f"**Sources ({len(sources)})**")
        for position, source in enumerate(sources):
            source_card(source, message["question"], index, position)
    st.caption(f"{message['seconds']:.1f} s · answer style: {message['style']}")
    st.feedback("thumbs", key=f"rag_feedback_{index}", on_change=log_feedback, args=(index,))


def ask(question, style, k):
    """Run the assistant and add the question and answer to the conversation."""
    from src.rag import answer

    mode = MODES[style]
    available, _ = mode_available(mode)
    note = None
    if not available:
        note = f"{style} is not available here, so the answer quotes the sources instead."
        mode, style = "extractive", "Quote sources"
    started = time.perf_counter()
    try:
        result = answer(question, mode, k=k)
    except Exception as error:  # A model or index failure should not break the page.
        result = {"answer": f"The assistant could not answer: {error}", "mode": "abstain", "sources": []}
    st.session_state.rag_messages.append(
        {
            "question": question,
            "result": result,
            "style": style,
            "note": note,
            "seconds": time.perf_counter() - started,
        }
    )


def conversation_markdown():
    """The conversation as a Markdown document, for the download button."""
    lines = ["# TLC rules assistant conversation", ""]
    for message in st.session_state.rag_messages:
        result = message["result"]
        lines += [
            f"## Q: {message['question']}",
            "",
            result["answer"],
            "",
            f"_Answer mode: {result['mode']}_",
            "",
        ]
        for source in result["sources"]:
            metadata = source["metadata"]
            lines.append(f"- {source['citation']} {metadata.get('title', '')} ({metadata.get('url', '')})")
        lines.append("")
    return "\n".join(lines)


def queue_question(question):
    """Button callback: ask a suggested question on the next run."""
    st.session_state.rag_pending = question


def render_assistant():
    """Draw the whole rules-assistant tab.

    Page areas are reserved first and filled after a new question is answered, so
    the suggestions, the conversation and the settings all reflect that answer, and
    the chat box stays below the messages.
    """
    st.session_state.setdefault("rag_messages", [])
    st.session_state.setdefault("rag_pending", None)
    st.html(STYLE)

    chat, settings = st.columns([3, 1], gap="large")
    with chat:
        st.html(
            '<div class="rag-hero"><h2>Ask the TLC <span>rules assistant</span></h2>'
            "<p>Questions about trip-record fields, driver pay rules, congestion pricing and TLC notices.</p>"
            '<span class="rag-chip amber">62 official documents</span>'
            '<span class="rag-chip blue">144 searchable passages</span>'
            '<span class="rag-chip green">Every AI sentence checked</span></div>'
        )
        suggestions_area = st.container()
        conversation_area = st.container()
        typed = st.chat_input("Ask about a data field, a pay rule or a TLC notice", key="rag_input")

    # Widget values from the previous run decide how this question is answered.
    style = st.session_state.get("rag_style") or "Quote sources"
    k = st.session_state.get("rag_k", 3)
    question = typed or st.session_state.rag_pending
    st.session_state.rag_pending = None
    if question:
        with conversation_area, st.spinner("Searching the documents..."):
            ask(question.strip(), style, k)

    with settings, st.container(key="rag_settings"):
        settings_panel()
    with suggestions_area:
        if not st.session_state.rag_messages:
            suggestions()
    with conversation_area:
        for index, message in enumerate(st.session_state.rag_messages):
            with st.chat_message("user", avatar=":material/person:"):
                with st.container(key=f"rag_q_{index}"):
                    st.markdown(markdown_safe(message["question"]))
            tone = STATUS.get(message["result"]["mode"], ("", "", "", "abstain", ""))[3]
            with st.chat_message("assistant", avatar=":material/menu_book:"):
                if message.get("note"):
                    st.info(message["note"], icon=":material/info:")
                with st.container(key=f"rag_a_{tone}_{index}"):
                    assistant_message(message, index)


def suggestions():
    """Suggested questions for an empty conversation, one colour per topic."""
    with st.container(key="rag_suggest"):
        st.markdown("**:material/lightbulb: Try one of these**")
        for group, questions in SUGGESTIONS.items():
            slug, heading = SUGGESTION_GROUPS[group]
            with st.container(key=f"rag_group_{slug}"):
                st.markdown(heading)
                with st.container(horizontal=True, gap="small"):
                    for number, question in enumerate(questions):
                        st.button(
                            question,
                            key=f"suggest_{group}_{number}",
                            on_click=queue_question,
                            args=(question,),
                        )


def settings_panel():
    """Answer style, number of sources, clear/download and how answers are checked."""
    st.markdown("**:orange[:material/tune:] Answer style**")
    style = st.radio(
        "Answer style",
        list(MODES),
        captions=[MODE_HELP[mode] for mode in MODES.values()],
        key="rag_style",
        label_visibility="collapsed",
    )
    available, reason = mode_available(MODES[style])
    st.caption((":green[●] " if available else ":orange[●] ") + reason)
    st.slider("Sources to show", 1, 5, 3, key="rag_k")
    st.button(
        "Clear conversation",
        on_click=lambda: st.session_state.update(rag_messages=[]),
        width="stretch",
        disabled=not st.session_state.rag_messages,
    )
    st.download_button(
        "Download conversation",
        conversation_markdown(),
        file_name="rules_assistant_conversation.md",
        mime="text/markdown",
        width="stretch",
        disabled=not st.session_state.rag_messages,
    )
    with st.expander("How answers are checked"):
        st.markdown(
            "1. The question is matched against 62 official TLC/MTA documents (144 passages).\n"
            "2. Named data fields and notice numbers are matched exactly.\n"
            "3. An AI answer is kept only if every sentence, number, date and negation "
            "appears in a cited source.\n"
            "4. Otherwise the sources are shown, or the assistant says it has no evidence."
        )
    st.caption("Documents are dated snapshots (to December 3, 2026). Check current rates on the TLC website.")
