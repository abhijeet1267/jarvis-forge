"""Email organization: filing a message is a real move, and it says so honestly.

The defect this closes: an "organize my email" request had no operation behind
it anywhere in the provider, so the planner could only answer "not supported".
A message can now be filed into a folder, the move is verified by reading both
folders back from disk, and a backend that cannot move says so rather than
pretending.

Every test here runs on a throwaway maildir under the temp directory. Nothing
touches a real account, and no test sends, deletes or modifies real mail.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis.integrations.email_provider import LocalMailProvider


@pytest.fixture()
def mailbox(tmp_path):
    provider = LocalMailProvider(settings=SimpleNamespace(home=tmp_path))
    inbox = provider.folder("inbox")
    (inbox / "MSG-1.eml").write_bytes(b"Subject: Invoice 4471\nFrom: a@b.com\n\nPlease pay.\n")
    (inbox / "MSG-2.eml").write_bytes(b"Subject: Lunch\nFrom: c@d.com\n\nTomorrow?\n")
    return provider


def test_a_message_really_moves_between_folders(mailbox):
    result = mailbox.move("MSG-1", "archive")

    assert result["ok"] is True
    assert result["verified"] is True, "a move must confirm the file arrived, not just that it left"
    assert not (mailbox.folder("inbox") / "MSG-1.eml").exists()
    assert (mailbox.folder("archive") / "MSG-1.eml").exists()
    # The message that was not named is untouched.
    assert (mailbox.folder("inbox") / "MSG-2.eml").exists()


def test_a_missing_message_is_refused_not_silently_ignored(mailbox):
    result = mailbox.move("NO-SUCH-MESSAGE", "archive")

    assert result["ok"] is False
    assert "No message" in result["message"]
    assert (mailbox.folder("inbox") / "MSG-1.eml").exists(), "a failed move must change nothing"


@pytest.mark.parametrize("bad_folder", ["", "../escape", "nested/path", ".."])
def test_a_folder_name_that_could_escape_the_maildir_is_refused(mailbox, bad_folder):
    result = mailbox.move("MSG-1", bad_folder)

    assert result["ok"] is False
    assert (mailbox.folder("inbox") / "MSG-1.eml").exists()


def test_a_backend_that_cannot_move_says_so():
    """The honest half: a backend with no move operation must not pretend.

    The base provider's default is what an IMAP/SMTP backend that has not
    implemented filing inherits, so that is what this checks -- a subclass that
    overrides only `supports_move` but keeps a working `move` is not a realistic
    stand-in for it.
    """
    from jarvis.integrations.email_provider import EmailProvider
    from jarvis.integrations.email_provider import LocalMailProvider as _Local

    class NoFiling(_Local):
        # Inheriting the real move would defeat the point; drop it so this
        # behaves like a backend that never implemented filing at all.
        move = EmailProvider.move

        def supports_move(self) -> bool:
            return False

    provider = NoFiling(settings=SimpleNamespace(home=Path(__import__("tempfile").mkdtemp())))
    assert provider.supports_move() is False
    result = provider.move("MSG-1", "archive")
    assert result["ok"] is False


def test_the_tool_reports_verified_from_the_backends_readback(mailbox, monkeypatch):
    """The tool must not upgrade an unverified move to SUCCESS."""
    import jarvis.tools.email as email_tools
    from jarvis.core.models import Verification

    monkeypatch.setattr(email_tools, "get_email_provider", lambda *a, **k: mailbox)
    ctx = SimpleNamespace(settings=mailbox.settings, device_id="laptop_main")

    result = asyncio.run(email_tools.move_email(ctx, uid="MSG-1", destination="archive"))

    assert result.ok is True
    assert result.verification is Verification.SUCCESS
    assert result.output["verified_in_place"] is True
    assert (mailbox.folder("archive") / "MSG-1.eml").exists()