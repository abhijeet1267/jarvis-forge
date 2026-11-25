"""Recognising what is worth remembering, and what kind of thing it is.

Memories were only ever created by an explicit "remember ...". Everything else
a person said -- a stated preference, a project decision, a correction -- fell
out of the conversation the moment it ended, so the Memory Centre's categories
stayed empty and a later conversation could not know any of it.

Three rules shape this module.

* **Deterministic first.** A rule that can recognise "I prefer short answers"
  needs no model, no network and no latency. The model-assisted path exists for
  prose a rule cannot classify, and never for the sentences a rule already
  handles.

* **A guess is not a fact.** Nothing here writes a memory on its own. It
  *proposes* candidates with a category, a confidence and the sentence they came
  from; the caller decides. An inference is recorded as ASSISTANT_INFERENCE so a
  surface can never present it as something the person stated.

* **Declining is normal.** Most sentences are not worth remembering. Over-
  extraction is not a neutral failure: it fills retrieval with restatements of
  things the person said once in passing, which crowds out what mattered.

Categories reuse the store's existing vocabulary rather than inventing a second
taxonomy. The directive's thirteen logical kinds map onto those six:

    personal facts, preferences, goals        -> personal
    instructions, procedures, frameworks     -> procedural
    project knowledge, technical decisions,
      research                               -> project
    experiences, past discussions            -> episodic
    mission outcomes                         -> mission
    documents                                 -> document
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..logging_setup import get_logger
from .store import CATEGORIES

log = get_logger("memory.extract")

#: Sentences longer than this are prose, not a fact worth storing verbatim.
#: A framework that genuinely needs its full text goes through the explicit
#: "remember this whole thing" path, which stores the original untouched.
MAX_CANDIDATE_CHARS = 600

@dataclass
class Candidate:
    """One thing worth remembering, and why this module thinks so."""

    content: str
    category: str
    #: 0..1. A rule match is high; a heuristic guess is low. It is not a
    #: probability and must not be shown as one.
    confidence: float
    reason: str
    #: Set when the sentence named a project by its own words.
    project_hint: str = ""
    #: True when the person stated it rather than the assistant inferring it.
    stated_by_user: bool = True

    def as_dict(self) -> Dict[str, object]:
        return {
            "content": self.content,
            "category": self.category,
            "confidence": round(self.confidence, 2),
            "reason": self.reason,
            "project_hint": self.project_hint,
            "stated_by_user": self.stated_by_user,
        }

# -- recognisers ------------------------------------------------------------
#
# Each pattern pairs with the category it implies. They are ordered: the first
# match wins, because "I prefer X for project Y" is a preference about a project
# and should be categorised as one thing, not two.

_RULES: tuple = (
    # A correction is its own act: it supersedes rather than adds.
    (re.compile(r"^\s*(?:actually|correction|no,?\s+(?:it'?s|that'?s)|i meant|"
                r"update that|change that)\b", re.I),
     "personal", 0.9, "the person corrected something previously said"),
    # Standing instructions and reusable procedures.
    (re.compile(r"\b(?:always|never|from now on|whenever|every time|"
                r"use this|use these|follow these|the (?:rule|framework|"
                r"methodology|procedure|workflow) is)\b", re.I),
     "procedural", 0.85, "a standing instruction or reusable procedure"),
    (re.compile(r"\bi prefer\b|\bmy preference\b|\bi'?d rather\b|"
                r"\bi like (?:it|things|my)\b", re.I),
     "personal", 0.9, "a stated preference"),
    (re.compile(r"\bmy (?:goal|aim|objective|plan) is\b|\bi'?m working (?:on|towards)\b|"
                r"\bi want to (?:build|learn|finish|ship)\b", re.I),
     "personal", 0.8, "a stated goal"),
    # Project knowledge and technical decisions.
    (re.compile(r"\b(?:we|i) (?:decided|chose|selected|settled on|agreed)\b|"
                r"\bthe decision (?:is|was)\b|\buses?\s+[A-Z][\w.-]*\b", re.I),
     "project", 0.85, "a project decision or technical choice"),
    (re.compile(r"\bproject\b.*\b(?:uses|is called|runs on|depends on)\b", re.I),
     "project", 0.8, "project configuration"),
    # Durable personal facts.
    (re.compile(r"\bmy (?:name|email|phone|address|timezone|machine|mac|"
                r"laptop|preferred|usual)\b", re.I),
     "personal", 0.8, "a durable fact about the person"),
    # Documents the person pointed at.
    (re.compile(r"\b(?:this|the) (?:pdf|document|spec|specification|report)\b"
                r".*\b(?:says|contains|specifies|describes)\b", re.I),
     "document", 0.75, "a statement grounded in a document"),
)

#: Words that make a sentence a *request* rather than a statement. A question is
#: not a fact; storing it would pollute retrieval with the person's questions.
_QUESTION = re.compile(r"^\s*(?:what|which|who|when|where|why|how|can|could|"
                       r"would|should|is|are|do|does|did|will)\b", re.I)

#: Second person addressing the assistant is usually an instruction *to act*,
#: not a fact to keep. "Open Safari" is not a memory.
_IMPERATIVE_TO_ASSISTANT = re.compile(
    r"^\s*(?:please\s+)?(?:open|close|check|show|list|run|find|search|read|"
    r"write|create|delete|move|copy|send|set|start|stop|kill|launch|play)\b", re.I)

_PROJECT_NAME = re.compile(
    r"\b(?:project|repo|repository)\s+[\"']?([A-Z][\w.-]*(?:\s+[A-Z][\w.-]*)?)", re.I)

def _project_hint(text: str) -> str:
    found = _PROJECT_NAME.search(text)
    return found.group(1).strip() if found else ""

def _sentences(text: str) -> List[str]:
    """Split into sentences, keeping a question mark attached to its sentence."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", (text or "").strip())
    return [p.strip() for p in parts if p.strip()]

def classify(sentence: str) -> Optional[Candidate]:
    """The category this sentence implies, or None when it is not a fact.

    None is the common answer and that is intended. The recognisers below are
    narrow on purpose: a false positive costs retrieval quality every time the
    person asks anything, while a false negative costs only one missed memory
    that a later explicit "remember" can still capture.
    """
    text = (sentence or "").strip()
    if not text or len(text) > MAX_CANDIDATE_CHARS:
        return None
    if _QUESTION.match(text):
        return None
    if _IMPERATIVE_TO_ASSISTANT.match(text):
        return None

    for pattern, category, confidence, reason in _RULES:
        if pattern.search(text):
            return Candidate(
                content=text,
                category=category if category in CATEGORIES else "",
                confidence=confidence,
                reason=reason,
                project_hint=_project_hint(text),
            )
    return None

def extract(text: str, *, stated_by_user: bool = True) -> List[Candidate]:
    """Every sentence in ``text`` that looks worth remembering.

    Deduplicated on normalised content, so a sentence repeated in one turn is
    stored once.
    """
    found: List[Candidate] = []
    seen: set = set()
    for sentence in _sentences(text):
        candidate = classify(sentence)
        if candidate is None:
            continue
        key = " ".join(candidate.content.lower().split())
        if key in seen:
            continue
        seen.add(key)
        candidate.stated_by_user = stated_by_user
        found.append(candidate)
    return found

def is_correction(sentence: str) -> bool:
    """Whether this sentence corrects something previously said.

    A correction supersedes rather than adds: keeping both would leave two
    contradictory facts for retrieval to choose between, and choosing wrongly
    is worse than having only the newer one.
    """
    return bool(_RULES[0][0].search((sentence or "").strip()))
