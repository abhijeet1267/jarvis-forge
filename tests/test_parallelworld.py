"""ParallelWorld: a preview that never writes, and an apply that refuses stale work.

The two properties worth testing are the ones a user would be harmed by losing:
a preview that mutates the target is not a preview, and an apply that overwrites
a file changed since the preview destroys work nobody saw.
"""

from __future__ import annotations

import os
import time

import pytest

from jarvis.core.parallelworld import ParallelWorld


def _guard_refusing(*blocked):
    def guard(path: str):
        for prefix in blocked:
            if str(path).startswith(prefix):
                return f"{path} is a protected path"
        return None
    return guard


# -- preview ---------------------------------------------------------------

def test_a_preview_reports_the_change_without_touching_the_file(tmp_path):
    target = tmp_path / "README.md"
    target.write_text("# Old\n", encoding="utf-8")
    before = target.read_bytes()

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target),
                        "content": "# New\n\nwith a flag\n"}])
    preview = world.preview(plan)

    assert target.read_bytes() == before, "preview must not write to the target"
    assert preview["applicable"] is True
    change = preview["changes"][0]
    assert change["before"] == "# Old\n"
    assert change["after"].startswith("# New")
    assert preview["summary"]["modified"] == 1


def test_creating_over_an_existing_file_is_a_conflict(tmp_path):
    target = tmp_path / "exists.txt"
    target.write_text("already here", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "create", "path": str(target), "content": "new"}])
    preview = world.preview(plan)

    assert preview["applicable"] is False
    assert any("already exists" in c["reason"] for c in preview["conflicts"])


def test_replacing_a_missing_file_is_a_conflict(tmp_path):
    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(tmp_path / "nope.txt"),
                        "content": "x"}])
    preview = world.preview(plan)

    assert preview["applicable"] is False
    assert any("does not exist" in c["reason"] for c in preview["conflicts"])


def test_a_protected_path_is_refused_at_preview_time(tmp_path):
    target = tmp_path / "secret" / "key.txt"
    target.parent.mkdir()
    target.write_text("s", encoding="utf-8")

    world = ParallelWorld(guard=_guard_refusing(str(tmp_path / "secret")))
    plan = world.plan([{"op": "delete", "path": str(target)}])
    preview = world.preview(plan)

    assert preview["applicable"] is False
    assert any("protected" in c["reason"] for c in preview["conflicts"])


def test_an_unsupported_operation_is_refused_not_guessed(tmp_path):
    world = ParallelWorld()
    with pytest.raises(ValueError) as excinfo:
        world.plan([{"op": "chmod", "path": str(tmp_path / "f"), "content": ""}])
    assert "not a supported file operation" in str(excinfo.value)


def test_the_preview_states_what_it_cannot_do(tmp_path):
    world = ParallelWorld()
    preview = world.preview(world.plan([]))
    assert "not" in preview["note"] and "atomic" in preview["note"]


# -- apply -----------------------------------------------------------------

def test_apply_without_approval_changes_nothing(tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("original", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target), "content": "changed"}])
    result = world.apply(plan, approved=False)

    assert result["applied"] is False
    assert "approval" in result["refused"]
    assert target.read_text(encoding="utf-8") == "original"


def test_an_approved_apply_writes_and_verifies(tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("original", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target), "content": "approved"}])
    result = world.apply(plan, approved=True)

    assert result["applied"] is True
    assert target.read_text(encoding="utf-8") == "approved"
    assert result["results"][0]["ok"] is True


def test_a_file_changed_since_the_preview_is_refused_and_left_alone(tmp_path):
    """The work nobody saw must survive."""
    target = tmp_path / "f.txt"
    target.write_text("as previewed", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target), "content": "new"}])

    # Someone edits the file between preview and apply.
    time.sleep(0.01)
    target.write_text("edited by someone else", encoding="utf-8")

    result = world.apply(plan, approved=True)

    assert result["applied"] is False
    assert target.read_text(encoding="utf-8") == "edited by someone else"
    assert "changed after the preview" in result["results"][0]["detail"]


def test_a_delete_is_applied_only_with_approval(tmp_path):
    target = tmp_path / "gone.txt"
    target.write_text("bye", encoding="utf-8")
    world = ParallelWorld()
    plan = world.plan([{"op": "delete", "path": str(target)}])

    assert world.apply(plan, approved=False)["applied"] is False
    assert target.exists()

    assert world.apply(plan, approved=True)["applied"] is True
    assert not target.exists()


def test_an_append_verifies_the_resulting_content(tmp_path):
    target = tmp_path / "log.txt"
    target.write_text("line one\n", encoding="utf-8")
    world = ParallelWorld()
    plan = world.plan([{"op": "append", "path": str(target), "content": "line two\n"}])
    result = world.apply(plan, approved=True)

    assert result["applied"] is True
    assert target.read_text(encoding="utf-8") == "line one\nline two\n"


def test_a_protected_path_is_refused_at_apply_time_too(tmp_path):
    """Enforcing only at preview would let a plan be replayed around the guard."""
    target = tmp_path / "protected" / "f.txt"
    target.parent.mkdir()
    target.write_text("keep", encoding="utf-8")

    world = ParallelWorld(guard=_guard_refusing(str(tmp_path / "protected")))
    plan = world.plan([{"op": "delete", "path": str(target)}])
    result = world.apply(plan, approved=True)

    assert result["applied"] is False
    assert target.exists()


def test_creating_a_file_in_a_missing_directory_succeeds(tmp_path):
    target = tmp_path / "nested" / "dir" / "new.txt"
    world = ParallelWorld()
    plan = world.plan([{"op": "create", "path": str(target), "content": "hi"}])
    result = world.apply(plan, approved=True)

    assert result["applied"] is True
    assert target.read_text(encoding="utf-8") == "hi"

# -- Demo B/E shapes, through the same class the API uses ----------------

def test_a_multi_file_plan_applies_every_operation_or_reports_which_did(tmp_path):
    """Partial failure must be identifiable, never reported as whole success."""
    good = tmp_path / "good.txt"
    good.write_text("first\n", encoding="utf-8")
    blocked = tmp_path / "blocked.txt"
    blocked.write_text("keep\n", encoding="utf-8")

    world = ParallelWorld(guard=lambda p: ("refused" if p.endswith("blocked.txt")
                                           else None))
    plan = world.plan([
        {"op": "replace", "path": str(good), "content": "changed\n"},
        {"op": "replace", "path": str(blocked), "content": "should not apply"},
    ])
    result = world.apply(plan, approved=True)

    assert result["applied"] is False, "one refused operation means not applied"
    outcomes = {r["path"]: r for r in result["results"]}
    assert outcomes[str(good.resolve())]["ok"] is True
    assert outcomes[str(blocked.resolve())]["ok"] is False
    # The refused file kept its content.
    assert blocked.read_text(encoding="utf-8") == "keep\n"
    assert str(blocked.resolve()) in result["rolled_back"]


def test_a_preview_taken_before_an_external_edit_is_then_refused(tmp_path):
    """Demo B: the newer content wins, and the refusal explains itself."""
    target = tmp_path / "doc.txt"
    target.write_text("v1\n", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target), "content": "v2\n"}])
    preview = world.preview(plan)
    assert preview["applicable"] is True

    target.write_text("edited by the person\n", encoding="utf-8")
    result = world.apply(plan, approved=True)

    assert result["applied"] is False
    assert target.read_text(encoding="utf-8") == "edited by the person\n"
    assert "changed after the preview" in result["results"][0]["detail"]


def test_a_directory_is_a_conflict_not_a_crash(tmp_path):
    """Previewing a directory used to raise IsADirectoryError out of the route."""
    directory = tmp_path / "a-folder"
    directory.mkdir()

    world = ParallelWorld()
    plan = world.plan([{"op": "create", "path": str(directory), "content": "x"}])
    preview = world.preview(plan)

    assert preview["applicable"] is False
    assert any("directory" in c["reason"] for c in preview["conflicts"])


def test_applying_to_a_directory_is_refused_without_raising(tmp_path):
    directory = tmp_path / "a-folder"
    directory.mkdir()
    world = ParallelWorld()
    plan = world.plan([{"op": "delete", "path": str(directory)}])
    result = world.apply(plan, approved=True)

    assert result["applied"] is False
    assert any("directory" in r["detail"] for r in result["results"])
    assert directory.is_dir()


# -- undo ------------------------------------------------------------------

def test_undo_restores_the_previous_contents(tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("original\n", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target), "content": "changed\n"}])
    applied = world.apply(plan, approved=True)
    assert target.read_text(encoding="utf-8") == "changed\n"

    undone = world.undo(applied["journal"], approved=True)
    assert undone["undone"] is True
    assert target.read_text(encoding="utf-8") == "original\n"


def test_undo_removes_a_file_the_apply_created(tmp_path):
    target = tmp_path / "new.txt"

    world = ParallelWorld()
    plan = world.plan([{"op": "create", "path": str(target), "content": "new\n"}])
    applied = world.apply(plan, approved=True)
    assert target.exists()

    world.undo(applied["journal"], approved=True)
    assert not target.exists(), "undo must remove a file the apply created"


def test_undo_refuses_when_the_file_changed_after_the_apply(tmp_path):
    """The newer work wins; undo says so instead of overwriting it."""
    target = tmp_path / "doc.txt"
    target.write_text("original\n", encoding="utf-8")

    world = ParallelWorld()
    plan = world.plan([{"op": "replace", "path": str(target), "content": "ours\n"}])
    applied = world.apply(plan, approved=True)

    target.write_text("the person edited this afterwards\n", encoding="utf-8")

    undone = world.undo(applied["journal"], approved=True)
    assert undone["undone"] is False
    assert target.read_text(encoding="utf-8") == "the person edited this afterwards\n"
    assert "newer work" in undone["results"][0]["detail"]


def test_undo_requires_approval(tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("original\n", encoding="utf-8")
    world = ParallelWorld()
    applied = world.apply(
        world.plan([{"op": "replace", "path": str(target), "content": "x\n"}]),
        approved=True)

    refused = world.undo(applied["journal"], approved=False)
    assert refused["undone"] is False
    assert target.read_text(encoding="utf-8") == "x\n"


def test_an_empty_journal_undoes_nothing_and_says_so(tmp_path):
    world = ParallelWorld()
    result = world.undo({"entries": []}, approved=True)
    assert result["undone"] is False
    assert "records nothing" in result["refused"]


# -- move ----------------------------------------------------------------

def test_a_move_previews_as_a_path_change_not_a_text_diff(tmp_path):
    source = tmp_path / "loose.txt"
    source.write_text("content\n", encoding="utf-8")
    destination = tmp_path / "docs" / "loose.txt"

    world = ParallelWorld()
    plan = world.plan([{"op": "move", "path": str(source),
                        "destination": str(destination)}])
    preview = world.preview(plan)

    assert preview["applicable"] is True
    change = preview["changes"][0]
    assert change["before"] == str(source)
    assert "move to" in change["after"]
    assert source.exists(), "preview must not move anything"


def test_an_approved_move_renames_and_verifies(tmp_path):
    source = tmp_path / "loose.txt"
    source.write_text("content\n", encoding="utf-8")
    destination = tmp_path / "docs" / "loose.txt"

    world = ParallelWorld()
    result = world.apply(
        world.plan([{"op": "move", "path": str(source),
                     "destination": str(destination)}]),
        approved=True)

    assert result["applied"] is True, result
    assert not source.exists()
    assert destination.read_text(encoding="utf-8") == "content\n"


def test_a_move_refuses_to_overwrite_an_existing_destination(tmp_path):
    """A silent replacement here would destroy a real file."""
    source = tmp_path / "loose.txt"
    source.write_text("mine\n", encoding="utf-8")
    destination = tmp_path / "docs" / "loose.txt"
    destination.parent.mkdir()
    destination.write_text("theirs\n", encoding="utf-8")

    world = ParallelWorld()
    result = world.apply(
        world.plan([{"op": "move", "path": str(source),
                     "destination": str(destination)}]),
        approved=True)

    assert result["applied"] is False
    assert destination.read_text(encoding="utf-8") == "theirs\n", (
        "the existing file must survive a refused move")
    assert source.exists()


def test_a_move_of_a_missing_source_is_a_conflict(tmp_path):
    world = ParallelWorld()
    plan = world.plan([{"op": "move", "path": str(tmp_path / "nope.txt"),
                        "destination": str(tmp_path / "docs" / "nope.txt")}])
    preview = world.preview(plan)
    assert preview["applicable"] is False


# -- move undo -------------------------------------------------------------

def test_a_move_can_be_undone(tmp_path):
    source = tmp_path / "loose.txt"
    source.write_text("content\n", encoding="utf-8")
    destination = tmp_path / "docs" / "loose.txt"

    world = ParallelWorld()
    applied = world.apply(
        world.plan([{"op": "move", "path": str(source),
                     "destination": str(destination)}]), approved=True)
    assert destination.exists()

    undone = world.undo(applied["journal"], approved=True)

    assert undone["undone"] is True, undone
    assert source.exists(), "the file did not come back"
    assert not destination.exists()
    assert source.read_text(encoding="utf-8") == "content\n"


def test_undo_refuses_when_the_moved_file_changed(tmp_path):
    """The newer work wins, exactly as it does for a content undo."""
    source = tmp_path / "loose.txt"
    source.write_text("content\n", encoding="utf-8")
    destination = tmp_path / "docs" / "loose.txt"

    world = ParallelWorld()
    applied = world.apply(
        world.plan([{"op": "move", "path": str(source),
                     "destination": str(destination)}]), approved=True)

    destination.write_text("edited after the move\n", encoding="utf-8")
    undone = world.undo(applied["journal"], approved=True)

    assert undone["undone"] is False
    assert destination.read_text(encoding="utf-8") == "edited after the move\n"


def test_undo_refuses_when_the_original_path_is_occupied_again(tmp_path):
    source = tmp_path / "loose.txt"
    source.write_text("original\n", encoding="utf-8")
    destination = tmp_path / "docs" / "loose.txt"

    world = ParallelWorld()
    applied = world.apply(
        world.plan([{"op": "move", "path": str(source),
                     "destination": str(destination)}]), approved=True)

    source.write_text("a new file appeared\n", encoding="utf-8")
    undone = world.undo(applied["journal"], approved=True)

    assert undone["undone"] is False
    assert source.read_text(encoding="utf-8") == "a new file appeared\n", (
        "undo must not overwrite a file someone created in the meantime")


def test_the_client_journal_makes_undo_reachable(tmp_path):
    """The apply response's `journal` is what the native client needs to undo.

    `POST /files/undo` had no caller because `FileApplyResult` in the Swift model
    decoded the journal away -- the app could apply files and never reverse them.
    The fix is one decoded field; this test pins the server side of it: apply
    returns a journal, that exact object restores the file, and an unapproved
    undo is refused at the route with the file untouched.
    """
    target = tmp_path / "note.txt"
    target.write_text("hello\n", encoding="utf-8")

    from fastapi.testclient import TestClient
    from jarvis.api.app import app
    from tests.conftest import AUTH_HEADERS

    client = TestClient(app, base_url="http://127.0.0.1:8765", headers=AUTH_HEADERS)
    plan = {"operations": [{"op": "replace", "path": str(target),
                            "content": "changed\n"}]}
    applied = client.post("/files/apply", json={**plan, "approved": True}).json()
    assert applied.get("journal"), "apply returned no journal to undo with"
    assert target.read_text() == "changed\n"

    refused = client.post("/files/undo",
                          json={"journal": applied["journal"], "approved": False})
    assert refused.status_code == 409, refused.text
    assert target.read_text() == "changed\n", "a refused undo wrote anyway"

    undone = client.post("/files/undo",
                         json={"journal": applied["journal"], "approved": True}).json()
    assert undone.get("undone") is True
    assert target.read_text() == "hello\n", "undo did not restore the original"
