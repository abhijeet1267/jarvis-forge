"""What the person said is kept, categorised, and corrections replace.

Before extraction existed a memory was only written by an explicit "remember
...", so a stated preference or a project decision vanished with the
conversation and every Memory Centre category stayed empty.

Two properties are load-bearing and asserted here:

* **Nothing is stored that the person did not state.** A question and a command
  are not facts. Over-extraction is not a neutral failure -- it fills retrieval
  with restatements of passing remarks, crowding out what mattered.
* **A correction supersedes.** Keeping both the old and new value leaves two
  contradictory facts for retrieval to choose between, and choosing wrongly is
  worse than having only the newer one.
"""

from __future__ import annotations

import asyncio
import os
import tempfile

os.environ.setdefault("JARVIS_HOME", tempfile.mkdtemp(prefix="jarvis-extract-"))

import pytest

from jarvis.core.models import CommandRequest
from jarvis.core.orchestrator import JarvisCore
from jarvis.memory.extract import classify, extract, is_correction
from jarvis.memory.store import MemoryStore

@pytest.fixture()
def core():
    return JarvisCore()

def _run(core, text, session="S1", **context):
    return asyncio.run(core.handle(
        CommandRequest(text=text, session_id=session, context=context)))

def _remembered(needle: str, include_inactive: bool = False):
    return [m for m in MemoryStore().all(include_inactive=include_inactive)
            if needle in (m.content or "")]

# -- the recogniser ---------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("I prefer concise technical explanations.", "personal"),
    ("Always use pytest for Python tests.", "procedural"),
    ("Project Aurora uses the Zephyr-47 ranking algorithm.", "project"),
    ("We decided to use SQLite for local storage.", "project"),
    ("My goal is to ship Vantage this quarter.", "personal"),
])
def test_a_stated_fact_is_recognised_and_categorised(text, expected):
    found = classify(text)

    assert found is not None, text
    assert found.category == expected, text

@pytest.mark.parametrize("text", [
    "What ranking algorithm did I choose?",
    "Open Safari.",
    "Check my battery.",
    "Please show me the files.",
    "How does this work?",
])
def test_a_question_or_a_command_is_not_a_fact(text):
    """Declining is the common answer, and asking the assistant is not a fact."""
    assert classify(text) is None

def test_one_turn_yields_only_its_facts():
    said = ("I prefer dark mode. Project Aurora uses Zephyr-47. Open Safari. "
            "Always run the tests before committing. What time is it?")

    found = extract(said)

    contents = [c.content for c in found]
    assert "I prefer dark mode." in contents
    assert "Project Aurora uses Zephyr-47." in contents
    assert "Always run the tests before committing." in contents
    assert not any("Open Safari" in c for c in contents)
    assert not any("What time" in c for c in contents)

def test_a_correction_is_distinguished_from_a_statement():
    assert is_correction("Correction: Project Aurora now uses PostgreSQL 17.")
    assert is_correction("Actually, use 18.")
    assert not is_correction("Project Aurora uses PostgreSQL 16.")

# -- through the real pipeline ---------------------------------------------

def test_a_preference_is_kept_from_an_ordinary_conversational_turn(core):
    """No "remember", no tool call -- the sentence still matters."""
    _run(core, "I prefer concise technical explanations.")

    found = _remembered("concise technical explanations")

    assert found, "the preference was not kept"
    assert found[0].category == "personal"
    assert found[0].source_type == "USER_EXPLICIT"

def test_categories_are_populated_so_the_surfaces_have_something_to_show(core):
    for line in ("I prefer concise answers.",
                 "Project Aurora uses Zephyr-47.",
                 "Always run the tests before committing."):
        _run(core, line, session=f"S-{line[:6]}")

    categories = {m.category for m in MemoryStore().all()}

    assert {"personal", "project", "procedural"} <= categories

def test_a_correction_supersedes_rather_than_contradicts(core):
    """Test E: the current value wins and the old one is kept as history."""
    _run(core, "Project Aurora uses PostgreSQL 16.", session="CA")
    _run(core, "Correction: Project Aurora now uses PostgreSQL 17.", session="CB")

    live = _remembered("PostgreSQL")
    assert live, "neither value was stored"
    assert all("17" in m.content for m in live), (
        "current recall must offer only the corrected value, got: "
        f"{[m.content for m in live]}")

    history = _remembered("PostgreSQL", include_inactive=True)
    assert any("16" in m.content for m in history), (
        "the superseded value should remain available as history")

def test_a_temporary_conversation_stores_no_durable_fact(core):
    """Test K: its turns are not consolidated into long-term memory."""
    before = len(MemoryStore().all())

    _run(core, "I prefer dark mode everywhere.", session="TMP", temporary=True)

    after = MemoryStore().all()
    assert len(after) == before, "a temporary turn wrote a durable memory"
    assert not any("dark mode everywhere" in (m.content or "") for m in after)

def test_extraction_can_be_switched_off(core):
    """The setting must change behaviour, not just exist."""
    core.settings.memory_extraction_enabled = False
    before = len(MemoryStore().all())

    _run(core, "I prefer very long detailed answers.", session="OFF")

    assert len(MemoryStore().all()) == before
    core.settings.memory_extraction_enabled = True


# -- recall tracking --------------------------------------------------------

def test_a_search_does_not_claim_a_memory_was_used(core):
    """`last_recalled_at` means "a model was given this", not "a query matched it".

    Marking a search hit as recalled would make the field mean something a
    person reading "last used" does not expect, and would fill it in for every
    browse of the Memory Centre.
    """
    from jarvis.memory.hybrid import hybrid_search

    _run(core, "Project Aurora uses the Zephyr-47 ranking algorithm.", session="R1")
    rows = _remembered("Zephyr-47")
    assert rows and rows[0].last_recalled_at in (None, "")

    hybrid_search("Zephyr-47 ranking", limit=5, store=MemoryStore())

    after = _remembered("Zephyr-47")
    assert all(m.last_recalled_at in (None, "") for m in after), (
        "a search result is a candidate, not a memory the model was given")

def test_a_real_dispatch_records_the_recall(core):
    """The dispatch boundary is where inclusion is already decided."""
    _run(core, "Project Aurora uses the Zephyr-47 ranking algorithm.", session="R1")

    core._recall_memory(
        CommandRequest(text="What ranking algorithm for Aurora?", session_id="R2"),
        "You are JARVIS.")

    rows = _remembered("Zephyr-47")
    assert any(getattr(m, "last_recalled_at", None) for m in rows), (
        "a memory that reached the system prompt should be marked recalled")

def test_recall_tracking_tolerates_ids_that_are_not_there():
    """Losing a timestamp must never cost a conversation."""
    store = MemoryStore()
    item = store.remember("the recall probe is yankee-4410", scope="long_term")

    assert store.touch_recalled([item.id]) == 1
    assert store.touch_recalled([item.id, "NO-SUCH-ID"]) == 1
    assert store.touch_recalled([]) == 0
    assert store.get(item.id).last_recalled_at
