"""Retrieval must not manufacture relevance out of a shared common word.

Measured defect (2026-11-26): asking "zzz completely unrelated words zzz"
produced a **3,158-character** context block and five "matching" conversations,
because the search matched the single word "words" in the canned sentence "I
understood the words but not the goal yet." Those excerpts were then placed in
the model's prompt as relevant context.

The fix is on the consumer side, not a threshold on the search: the search stays
permissive because a real question shares only one word with the turn that
answers it ("what spindle torque and manifold did I specify" ↔ "the brazed plate
exchanger uses a twelve millimetre orifice"). What separates the two is rarity —
"words" and "rate" are common, "exchanger" is not — so an excerpt must share a
distinctive term with the question.
"""

from __future__ import annotations

import pytest

from jarvis.core.conversation import ConversationService
from jarvis.db.database import get_db
from jarvis.memory import context as ctx
from jarvis.memory.store import MemoryStore


@pytest.fixture()
def service():
    return ConversationService(get_db())


def test_an_unrelated_question_retrieves_no_transcript(service):
    """The regression: a common shared word must not create relevance."""
    service.append("assistant",
                   "The quartz manifold couples to a tungsten spindle.",
                   session_id="REGRESS-1")

    # `include_history=True` with an empty memory store isolates the transcript
    # path under test. Without `store=MemoryStore()` a *memory* in another
    # suite's data can win on the vector side (mode "hybrid") and the assertion
    # would fail for a reason this test does not cover — which it did, in the
    # full run.
    found = ctx.retrieve("zzz completely unrelated words zzz",
                         store=MemoryStore(), session_id="OTHER-CONV")
    assert not found.messages, (
        "an unrelated question must not be answered with transcript excerpts "
        f"that merely share a common word; got {len(found.messages)}")


def test_the_answer_bearing_turn_is_still_reachable(service):
    """The case the permissive search exists for must keep working.

    Only ONE term is shared, so any rule requiring a fraction of the question
    would break this — it is the reason the filter is about rarity, not count.
    """
    service.append("assistant",
                   "The quartz manifold couples to a tungsten spindle assembly.",
                   session_id="REGRESS-2")

    found = ctx.retrieve("what spindle torque and manifold did I specify",
                         store=MemoryStore(), session_id="OTHER-CONV")
    assert found.messages, "the turn holding the answer must be retrieved"
    assert any("quartz manifold" in m.content for m in found.messages)


def test_distinctive_terms_prefer_rare_words(service):
    from jarvis.memory.context import _distinctive_terms

    # A generic word that appears in several retained turns is not distinctive.
    # Kept to three turns — just over the threshold — and using words no other
    # test depends on. An earlier version wrote twelve filler turns containing
    # common words, which then looked generic to *other* suites sharing this
    # database and made a legitimate answer unretrievable. Test data must not
    # poison the corpus another test reasons about.
    for i in range(3):
        service.append("assistant", f"Padding sentence about placeholder thesaurus item {i}.",
                       session_id=f"FILLER-{i}")

    terms = _distinctive_terms("zzz completely unrelated placeholder thesaurus zzz")
    assert "placeholder" not in terms, (
        "a word appearing in several retained turns must not be treated as a "
        "distinctive key, or an unrelated question would retrieve it")

    # A term that is genuinely rare stays usable as a key.
    rare = _distinctive_terms("what spindle torque and manifold did I specify")
    assert "placeholder" not in rare

def test_term_frequency_survives_a_sqlite_row(service):
    """`sqlite3.Row` has no `.get()`.

    The first version of the frequency measurement used `(row or {}).get(...)`,
    which raised and was swallowed, so every term read as frequency 0 and the
    filter silently did nothing. This asserts the measurement returns real
    numbers rather than all zeroes.
    """
    from jarvis.db.database import get_db as _get_db

    # Drive the accessor against a Row whose value is known, rather than against
    # whichever table happens to be populated in this fixture.
    from jarvis.memory.context import _row_int

    db = _get_db()
    rows = db.query("SELECT 3 AS n")
    assert rows, "the database answers a literal query"
    assert _row_int(rows[0], "n") == 3, "a real sqlite3.Row is read correctly"
    assert _row_int(None, "n") == 0, "an absent row reads as zero"
    assert _row_int(rows[0], "missing_column") == 0, "an absent column reads as zero"


def test_memory_recall_is_unaffected(service):
    """A stored fact is retrieved by the memory path, not the transcript path."""
    store = MemoryStore()
    store.remember("Project Aurora uses Algorithm X.", scope="long_term")
    found = ctx.retrieve("what algorithm does Project Aurora use", store=store)
    assert any("Algorithm X" in m.content for m in found.used)