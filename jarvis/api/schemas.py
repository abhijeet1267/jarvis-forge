"""Request and response models for the Vantage API.

These were inline in ``jarvis/api/app.py``; they live here so the API layer owns its
contract in one place, and so a route module can import a body model without importing
the whole application (which would create a circular import).

They are re-exported from ``jarvis.api.app`` for backward compatibility: anything that
did ``from jarvis.api.app import CommandBody`` keeps working.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel, field_validator

from ..core.models import MAX_COMMAND_CHARS


class CommandBody(BaseModel):
    """One natural-language command from a surface (API, CLI, voice, watch)."""

    text: str
    session_id: Optional[str] = None
    device_id: str = "laptop_main"
    source: str = "api"
    context: Dict[str, Any] = {}

    @field_validator("text")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("command text must not be empty")
        # Enforced here, at the HTTP boundary, not just on CommandRequest (which
        # the route builds *after* FastAPI validates the body). Without this, an
        # oversized paste sails through the request model and raises inside the
        # route -> HTTP 500. Rejecting it here is a clean 422 with the same
        # message, so the client learns the limit instead of seeing a server error.
        if len(value) > MAX_COMMAND_CHARS:
            raise ValueError(
                f"command text is too long ({len(value)} chars; the limit is "
                f"{MAX_COMMAND_CHARS}). Break it into shorter requests."
            )
        return value.strip()


class MemoryBody(BaseModel):
    """A memory the user is asking Vantage to keep.

    The content is validated here rather than in the route: an empty memory is not a
    memory, and storing one silently answered "saved" for nothing the user said.
    """

    content: str
    scope: str = "long_term"
    project: Optional[str] = None
    #: Who the memory came from. Defaults to "user" — the overwhelmingly common
    #: case — but a card that saves an answer needs to say "assistant", or the
    #: store records what Vantage said as if the person had written it. Verified
    #: before adding: the field was ignored, and a memory posted with
    #: source="assistant" came back as "user".
    source: str = "user"
    #: One of the store's categories, or empty for "not categorised".
    #:
    #: Without it a memory created through this route stored `category = ''`, so it
    #: appeared under no category tab in the Memory Centre while the tabs filtered
    #: by category on the server. Found by writing three personal memories through
    #: the packaged backend and asking for `category=personal`, which returned none.
    #: The value is validated by the store (`_norm_category`), not here, so this
    #: cannot invent a category the store does not know.
    category: str = ""

    @field_validator("content")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("memory content must not be empty")
        return value.strip()


class BootstrapBody(BaseModel):
    """The single-use code the dashboard was served with on page load."""

    bootstrap: str = ""


class VoiceTextBody(BaseModel):
    """A spoken command, or a request for Vantage to speak."""

    text: str
    speak: bool = False
    require_wake: Optional[bool] = None

    @field_validator("text")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("text must not be empty")
        return value.strip()


class DeviceMessageBody(BaseModel):
    """A message the Mac sends to one paired phone."""

    device_id: str
    kind: str = "note"
    body: str

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, value: str) -> str:
        if value not in ("note", "notification", "mission_result"):
            raise ValueError(
                "kind must be note, notification or mission_result")
        return value

    @field_validator("body")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("body must not be empty")
        # Matched to the phone's own limit so a body that would be truncated in
        # transit is refused here, where the sender learns why.
        if len(value) > 2000:
            raise ValueError("body must be 2000 characters or fewer")
        return value.strip()

class DeviceCollectBody(BaseModel):
    """What the phone reports while collecting its own queue."""

    limit: int = 20
    #: Free-form device facts (battery, charging, model). Passed through as
    #: reported; absent means the device has not said, which is not zero.
    report: Dict[str, Any] = {}

class ClipboardCaptureBody(BaseModel):
    """Text the Mac's pasteboard observer wants recorded.

    `change_count` is optional: the observer has it, but the server also keeps
    its own seen-counter, so a caller that omits it still cannot cause the same
    text to be stored twice -- deduplication is `capture_if_changed`'s job.
    """

    text: str = ""
    #: The pasteboard changeCount the observer saw, when it supplies one.
    change_count: Optional[int] = None

__all__ = ["CommandBody", "MemoryBody", "BootstrapBody", "VoiceTextBody",
           "ClipboardCaptureBody",
           "DeviceMessageBody", "DeviceCollectBody"]
