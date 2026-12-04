"""`LocalCoder` must make a *real* change, or honestly say it did not.

Every test except the live one drives the coder through a fake ``http_read`` --
no socket is opened. The fake impersonates an OpenAI-compatible server: GET
``/models`` lists a model, POST ``/chat/completions`` returns whatever reply the
test scripted. That lets us assert on what actually lands on disk.

The honesty test is the important one: an unparseable model answer must leave the
file byte-for-byte unchanged and return ``ok=False``. A coder that writes a
guessed file on a parse failure is worse than one that refuses.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import jarvis.tools.local_coder as lc
from jarvis.tools.local_coder import LocalCoder

# ---------------------------------------------------------------------------
# A fake OpenAI-compatible server, installed by replacing http_read.
# ---------------------------------------------------------------------------

class _FakeServer:
    """Scripted replies for GET /models and POST /chat/completions."""

    def __init__(self, models=("mist-8b",), reply="", *, post_error=None,
                 models_error=None):
        self.models = list(models)
        self.reply = reply
        self.post_error = post_error
        self.models_error = models_error

    def __call__(self, request, *, total, what="the server", gap=None):
        method = request.get_method()
        url = request.full_url
        if method == "GET" and url.endswith("/models"):
            if self.models_error is not None:
                raise self.models_error
            return json.dumps(
                {"data": [{"id": m} for m in self.models]}
            ).encode()
        if method == "POST" and url.endswith("/chat/completions"):
            if self.post_error is not None:
                raise self.post_error
            return json.dumps(
                {"choices": [{"message": {"role": "assistant",
                                          "content": self.reply}}]}
            ).encode()
        raise AssertionError(f"unexpected request {method} {url}")


@pytest.fixture
def install_fake(monkeypatch):
    def _install(server: _FakeServer) -> _FakeServer:
        monkeypatch.setattr(lc, "http_read", server)
        return server
    return _install


# ---------------------------------------------------------------------------
# A throwaway git repo with one tracked file.
# ---------------------------------------------------------------------------

def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = tmp_path / "project"
    root.mkdir()
    (root / "hello.py").write_text('def hello():\n    return "hi"\n', encoding="utf-8")
    _git(root, "init")
    _git(root, "add", "hello.py")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "init")
    return root


def _coder() -> LocalCoder:
    return LocalCoder(base_url="http://127.0.0.1:1234/v1")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_full_file_replacement_actually_changes_disk(repo, install_fake):
    """A valid === FILE === block must be written, and `changed` must list it."""
    new_body = 'def hello():\n    """Say hi."""\n    return "hi"\n'
    reply = (
        "=== FILE: hello.py ===\n"
        f"{new_body}"
        "=== END FILE ===\n"
    )
    install_fake(_FakeServer(reply=reply))

    result = _coder().plan_and_edit("add a docstring to hello.py", repo)

    assert result["ok"] is True, result["error"]
    assert result["changed"] == ["hello.py"]
    # The load-bearing assertion: the file on disk really changed.
    on_disk = (repo / "hello.py").read_text(encoding="utf-8")
    assert on_disk == new_body
    assert "Say hi" in on_disk
    # And the evidence is a real git diff from the workspace.
    assert "hello.py" in result["diff"]
    assert "+    " in result["diff"]
    assert result["model"] == "mist-8b"


def test_unparseable_reply_leaves_file_unchanged(repo, install_fake):
    """THE honesty test: junk from the model -> ok False, disk untouched."""
    before = (repo / "hello.py").read_text(encoding="utf-8")
    install_fake(_FakeServer(reply="Sure! I would add a docstring here. Done."))

    result = _coder().plan_and_edit("add a docstring to hello.py", repo)

    assert result["ok"] is False
    assert result["changed"] == []
    assert result["diff"] == ""
    assert "could be applied" in result["error"] or "nothing could be applied" in result["error"]
    # Not a single byte changed.
    assert (repo / "hello.py").read_text(encoding="utf-8") == before


def test_path_traversal_is_refused(repo, install_fake):
    """A `../../etc/passwd` target must be refused and never written."""
    outside = repo.parent / "passwd_probe"
    reply = (
        "=== FILE: ../../passwd_probe ===\n"
        "pwned\n"
        "=== END FILE ===\n"
    )
    install_fake(_FakeServer(reply=reply))

    result = _coder().plan_and_edit("write a file", repo)

    assert result["ok"] is False
    assert "escapes the workspace" in result["error"] or "refused" in result["error"]
    assert not outside.exists()
    # The named-but-inside file is also untouched.
    assert (repo / "hello.py").read_text(encoding="utf-8").startswith("def hello")


def test_git_dir_is_refused(repo, install_fake):
    """Any .git/ path is refused before a write happens."""
    reply = (
        "=== FILE: .git/config ===\n"
        "[core]\n    evil = true\n"
        "=== END FILE ===\n"
    )
    install_fake(_FakeServer(reply=reply))

    result = _coder().plan_and_edit("tamper with git config", repo)

    assert result["ok"] is False
    assert ".git" in result["error"]
    # The real git config was not overwritten with the model's text.
    real = (repo / ".git" / "config").read_text(encoding="utf-8")
    assert "evil" not in real


def test_no_model_reachable_is_honest(repo, install_fake):
    """When the server cannot be listed, ok is False with a real reason."""
    install_fake(_FakeServer(models_error=ConnectionError("connection refused")))

    result = _coder().plan_and_edit("add a docstring to hello.py", repo)

    assert result["ok"] is False
    assert result["diff"] == ""
    assert result["changed"] == []
    assert "no OpenAI-compatible coding server answered" in result["error"]
    # File is untouched.
    assert (repo / "hello.py").read_text(encoding="utf-8").startswith("def hello")


def test_max_files_cap_is_enforced(repo, install_fake):
    """A model that returns more files than max_files is refused, none written."""
    reply = "".join(
        f"=== FILE: f{i}.py ===\nprint({i})\n=== END FILE ===\n" for i in range(5)
    )
    install_fake(_FakeServer(reply=reply))

    result = _coder().plan_and_edit("make five files", repo, max_files=2)

    assert result["ok"] is False
    assert "max_files" in result["error"]
    for i in range(5):
        assert not (repo / f"f{i}.py").exists()


def test_unified_diff_is_applied(repo, install_fake):
    """A ```diff fenced patch is applied through git apply."""
    diff = (
        "```diff\n"
        "--- a/hello.py\n"
        "+++ b/hello.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def hello():\n"
        "+    '''Say hi.'''\n"
        "     return \"hi\"\n"
        "```\n"
    )
    install_fake(_FakeServer(reply=diff))

    result = _coder().plan_and_edit("document hello(), answer with a diff please", repo)

    assert result["ok"] is True, result["error"]
    assert "hello.py" in result["changed"]
    assert "Say hi" in (repo / "hello.py").read_text(encoding="utf-8")


def test_available_prefers_coding_model(install_fake):
    """Discovery picks a coding-named model over an embedding one, never hardcoded."""
    install_fake(_FakeServer(
        models=("text-embedding-3", "mist-8b", "deepseek-coder-v2")))
    ok, detail = _coder().available()
    assert ok is True
    assert "deepseek-coder-v2" in detail


# ---------------------------------------------------------------------------
# LIVE: the one test that talks to the real local server (skipped when down).
# ---------------------------------------------------------------------------

def _live_server_up() -> bool:
    ok, _ = LocalCoder().available()
    return ok


@pytest.mark.skipif(not _live_server_up(),
                    reason="no OpenAI-compatible model server answering on 127.0.0.1")
def test_live_edit(tmp_path):
    """Real model, trivial task: a real diff, or an honest failure -- never a lie."""
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = tmp_path / "live"
    root.mkdir()
    (root / "hello.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    _git(root, "init")
    _git(root, "add", "hello.py")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "init")

    result = LocalCoder().plan_and_edit(
        "add a docstring to hello.py describing what it does", root, timeout=180)

    print("\nLIVE RESULT:", json.dumps(
        {k: result[k] for k in ("ok", "model", "changed", "error")}, indent=2))
    print("LIVE DIFF:\n", result["diff"])

    assert result["model"], "a live run must name the model it used"
    if result["ok"]:
        assert result["changed"], "ok=True must name at least one changed file"
        assert result["diff"], "ok=True must carry a real git diff"
    else:
        # Honest failure is acceptable -- but it must carry a reason and no change.
        assert result["error"], "a failure must say why"
        assert result["changed"] == []

class TestSymlinkedWorkspacePaths:
    """macOS /var is a symlink to /private/var; the workspace root must resolve.

    Measured 2026-11-30: a live run against a tempdir died with "is not in the
    subpath of /var/folders/..." because `candidate.relative_to(root.resolve())`
    compared a RESOLVED candidate against an UNRESOLVED root. Every file was
    rejected, so `plan_and_edit` reported ok=false and changed nothing. The
    unit tests missed it because their fixture path was already resolved.
    """

    def test_a_workspace_under_a_symlinked_path_still_finds_its_files(self, tmp_path):
        from pathlib import Path
        from jarvis.tools.local_coder import LocalCoder

        # `tmp_path` on macOS is under /private/var, but a caller may hand us
        # the /var form. Construct the symlinked spelling explicitly.
        real = tmp_path / "ws"
        real.mkdir()
        (real / "mod.py").write_text("x = 1\n")
        linked = Path(str(real).replace("/private/var", "/var", 1))
        if not linked.exists():          # not on a symlinked tmp: nothing to prove
            import pytest
            pytest.skip("this filesystem has no /var -> /private/var symlink")

        found = LocalCoder._candidate_files(linked, "edit mod.py", max_files=1)
        assert found, (
            "no files were found for a workspace whose path is a symlink; the "
            "containment check is comparing resolved and unresolved roots")


class TestDiscoveryNeverOffersDependencyTreesOrTestsFirst:
    """Two defects found by running the loop live, not by unit tests.

    Measured 2026-11-30: discovery offered
    `.venv/lib/python3.11/site-packages/pytest_asyncio/plugin.py` as a file to
    EDIT -- a coding agent pointed at its own dependency tree -- and it ranked
    a tiny `test_m.py` above the source it was meant to fix, so a run could make
    a failing suite pass by editing the test instead of the code.
    """

    def test_a_virtualenv_is_never_a_candidate(self, tmp_path):
        from jarvis.tools.local_coder import LocalCoder

        (tmp_path / "app.py").write_text("x = 1\n")
        venv = tmp_path / "venv" / "lib" / "site-packages" / "dep"
        venv.mkdir(parents=True)
        (venv / "plugin.py").write_text("y = 2\n")

        found = LocalCoder._candidate_files(tmp_path, "edit something", max_files=3)
        names = [p.name for p in found]
        assert "plugin.py" not in names, f"offered a dependency file: {names}"

    def test_source_outranks_a_smaller_test_file(self, tmp_path):
        from jarvis.tools.local_coder import LocalCoder

        (tmp_path / "test_app.py").write_text("a = 1\n")          # 2 lines
        (tmp_path / "app.py").write_text("def f():\n    return 1\n\n# more\n")
        found = LocalCoder._candidate_files(tmp_path, "fix the code", max_files=1)
        assert found and found[0].name == "app.py", (
            f"discovery offered the test file first: {[p.name for p in found]}")

    def test_a_backslash_path_does_not_create_a_junk_file(self, tmp_path):
        from jarvis.tools.local_coder import _safe_target

        target = _safe_target(tmp_path, ".\\m.py")
        assert target.name == "m.py", (
            f"a Windows-style path became a literal filename: {target.name!r}")


class TestTheModelCannotEditItsOwnGrading:
    """Found by the independent security audit, 2026-11-30, and reproduced.

    Discovery offered `tests/test_x.py` and `_safe_target` allowed writing to
    it, so a model could make a failing suite pass by rewriting the test
    instead of fixing the code -- which makes every `ok=True` this runtime
    reports meaningless, because it would be grading a file the model controls.
    """

    def test_a_test_file_cannot_be_written(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import _Unsafe, _safe_target

        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_x.py").write_text("x = 1\n")
        with pytest.raises(_Unsafe) as caught:
            _safe_target(tmp_path, "tests/test_x.py")
        assert "test file" in str(caught.value)

    def test_implementation_source_is_still_writable(self, tmp_path):
        from jarvis.tools.local_coder import _safe_target

        (tmp_path / "src.py").write_text("x = 1\n")
        assert _safe_target(tmp_path, "src.py").name == "src.py"

    def test_a_named_dependency_path_is_refused(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import _Unsafe, _safe_target

        (tmp_path / "venv" / "lib").mkdir(parents=True)
        (tmp_path / "venv" / "lib" / "p.py").write_text("x = 1\n")
        with pytest.raises(_Unsafe):
            _safe_target(tmp_path, "venv/lib/p.py")

    def test_discovery_does_not_offer_a_test_as_a_candidate(self, tmp_path):
        from jarvis.tools.local_coder import LocalCoder

        (tmp_path / "tests").mkdir()
        (tmp_path / "src.py").write_text("x = 1\ny = 2\n")
        (tmp_path / "tests" / "test_x.py").write_text("a = 1\n")
        names = [p.name for p in
                 LocalCoder._candidate_files(tmp_path, "fix the code", max_files=3)]
        assert "test_x.py" not in names, f"offered a test to edit: {names}"


def test_concurrent_model_calls_are_gated_to_one_server(monkeypatch):
    """At most MAX_CONCURRENT_INFERENCE chats hit one local server at once.

    Measured 2026-12-03: three concurrent workers each got DeadlineExceeded or
    TimeoutError because a single loaded model serializes completions and the
    queued turns exhausted their deadlines. The gate serializes them so each
    turn's own deadline covers only the model's work, not the queue.
    """
    import threading
    import time
    import jarvis.tools.local_coder as lc

    assert lc.MAX_CONCURRENT_INFERENCE >= 1
    peak = {"now": 0, "max": 0}
    lock = threading.Lock()

    def fake_chat_gated(self, messages, *, timeout):
        with lock:
            peak["now"] += 1
            peak["max"] = max(peak["max"], peak["now"])
        time.sleep(0.2)
        with lock:
            peak["now"] -= 1
        return "ok"

    monkeypatch.setattr(lc.LocalCoder, "_chat_gated", fake_chat_gated)

    coder = lc.LocalCoder(base_url="http://127.0.0.1:1/v1", model="m")
    threads = [threading.Thread(target=lambda: coder._chat([], timeout=5))
               for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak["max"] <= lc.MAX_CONCURRENT_INFERENCE, (
        f"{peak['max']} chats ran at once; the gate allows {lc.MAX_CONCURRENT_INFERENCE}")

class TestAGitQuotedPathCannotHideItsRealTarget:
    """P0 found by the independent security audit, 2026-12-04, and reproduced.

    `git apply` DECODES a C-quoted path in a diff header, so
    ``"b/t\\145sts/t\\145st_x.py"`` writes ``tests/test_x.py``. The old
    ``_diff_targets`` only stripped a leading ``b/`` from the literal, so the
    safety checks validated a harmless ``t\\145sts/...`` while the write landed
    on the test file — a model-grades-itself bypass, and the same trick wrote into
    a dependency tree and, with a ``writes`` scope, an out-of-scope file.
    """

    def _repo(self, tmp_path):
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        for cmd in (["git", "config", "user.email", "t@t"], ["git", "config", "user.name", "t"]):
            subprocess.run(cmd, cwd=tmp_path, check=True)
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_x.py").write_text("orig\n")
        (tmp_path / "mod.py").write_text("x = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
        return tmp_path

    def test_a_quoted_octal_path_to_a_test_file_is_refused(self, tmp_path):
        from jarvis.tools.local_coder import LocalCoder, _Unsafe
        repo = self._repo(tmp_path)
        diff = ('--- "a/t\\145sts/t\\145st_x.py"\n'
                '+++ "b/t\\145sts/t\\145st_x.py"\n'
                '@@ -1 +1 @@\n-orig\n+MODEL\n')
        import pytest
        with pytest.raises(_Unsafe):
            LocalCoder()._apply_diff(diff, repo, max_files=3)
        assert (repo / "tests" / "test_x.py").read_text() == "orig\n", \
            "a quoted path bypassed the test-file guard and rewrote the test"

    def test_a_plain_diff_still_applies(self, tmp_path):
        from jarvis.tools.local_coder import LocalCoder
        repo = self._repo(tmp_path)
        diff = ("--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n")
        changed = LocalCoder()._apply_diff(diff, repo, max_files=3)
        assert changed == ["mod.py"]
        assert (repo / "mod.py").read_text() == "x = 2\n"

class TestADiffCannotEscapeItsValidatedTargets:
    """The P0 re-review (2026-12-04) proved the first fix incomplete.

    Reviewer G: "a ``+++ path<TAB>timestamp`` header still writes real target
    paths, and because the before/after set cannot see untracked or pre-dirty
    files, a non-target is overwritten or deleted with ``ok=True`` (and an
    untracked test file is still rewritten to grade itself)." The guard now
    takes its target list from ``git apply --numstat -z`` (git's own decoder)
    and refuses delete/rename/mode-change before anything is written.
    """

    def _repo(self, tmp_path):
        import subprocess
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        for cmd in (["git", "config", "user.email", "t@t"], ["git", "config", "user.name", "t"]):
            subprocess.run(cmd, cwd=tmp_path, check=True)
        (tmp_path / "tests").mkdir()
        (tmp_path / "tests" / "test_x.py").write_text("orig\n")
        (tmp_path / "mod.py").write_text("x = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)
        return tmp_path

    def test_a_tab_timestamp_header_cannot_rewrite_a_test(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import LocalCoder, _Unsafe
        repo = self._repo(tmp_path)
        diff = ('--- a/tests/test_x.py\t2024-01-01 00:00:00\n'
                '+++ b/tests/test_x.py\t2024-01-01 00:00:00\n'
                '@@ -1 +1 @@\n-orig\n+MODEL\n')
        with pytest.raises(_Unsafe):
            LocalCoder()._apply_diff(diff, repo, max_files=3)
        assert (repo / "tests" / "test_x.py").read_text() == "orig\n", \
            "a <TAB>timestamp header bypassed the test-file guard"

    def test_a_diff_that_deletes_an_untracked_file_is_refused(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import LocalCoder, _Unsafe
        repo = self._repo(tmp_path)
        innocent = repo / "innocent.py"
        innocent.write_text("keep me\n")  # untracked, never staged
        diff = ('diff --git a/innocent.py b/innocent.py\n'
                'deleted file mode 100644\n'
                '--- a/innocent.py\n+++ /dev/null\n'
                '@@ -1 +0,0 @@\n-keep me\n')
        with pytest.raises(_Unsafe):
            LocalCoder()._apply_diff(diff, repo, max_files=3)
        assert innocent.exists() and innocent.read_text() == "keep me\n", \
            "git apply deleted an untracked file through a delete hunk"

    def test_a_diff_outside_the_task_scope_is_refused(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import LocalCoder, _Unsafe
        repo = self._repo(tmp_path)
        diff = ("--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n")
        with pytest.raises(_Unsafe):
            LocalCoder()._apply_diff(diff, repo, max_files=3, only={"other.py"})
        assert (repo / "mod.py").read_text() == "x = 1\n", \
            "a diff wrote a file the task never named"

    def test_a_rename_patch_is_refused_not_applied(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import LocalCoder, _Unsafe
        repo = self._repo(tmp_path)
        diff = ('diff --git a/mod.py b/moved.py\n'
                'similarity index 100%\n'
                'rename from mod.py\n'
                'rename to moved.py\n')
        with pytest.raises(_Unsafe):
            LocalCoder()._apply_diff(diff, repo, max_files=3)
        assert (repo / "mod.py").exists() and not (repo / "moved.py").exists()

    def test_a_symlink_creation_is_refused(self, tmp_path):
        import pytest
        from jarvis.tools.local_coder import LocalCoder, _Unsafe
        repo = self._repo(tmp_path)
        # `git apply` honours a 120000 mode and creates the symlink (measured);
        # --summary reports it as "create mode 120000", which must not be
        # treated like a regular-file create.
        diff = ('diff --git a/link.py b/link.py\n'
                'new file mode 120000\n'
                '--- /dev/null\n'
                '+++ b/link.py\n'
                '@@ -0,0 +1 @@\n'
                '+/etc/passwd\n'
                '\\ No newline at end of file\n')
        with pytest.raises(_Unsafe):
            LocalCoder()._apply_diff(diff, repo, max_files=3)
        assert not (repo / "link.py").exists(), \
            "a symlink entry was applied instead of refused"

class TestASymlinkCannotPullAHostFileIntoThePrompt:
    """P1: the read side had no containment, found 2026-12-04.

    A symlink inside the workspace pointing at a host file passed the resolved
    `relative_to` check, so the file's contents were read into the model prompt
    -- and off-machine if the model endpoint is remote. The write side already
    refused through symlinks; this pins the read side.
    """

    def test_a_symlink_to_a_file_outside_the_workspace_is_not_offered(self, tmp_path):
        from jarvis.tools.local_coder import LocalCoder
        secret = tmp_path / "outside.txt"
        secret.write_text("SUPER-SECRET-HOST-CONTENT\n")
        ws = tmp_path / "ws"
        ws.mkdir()
        (ws / "app.py").write_text("x = 1\n")
        (ws / "data.txt").symlink_to(secret)

        found = LocalCoder._candidate_files(ws, "read data.txt and edit app.py", max_files=3)
        prompt = LocalCoder._build_prompt("t", ws, found)
        blob = "\n".join(m.get("content", "") for m in prompt)
        assert "SUPER-SECRET-HOST-CONTENT" not in blob, \
            "a symlinked host file's content reached the model prompt"
        assert "data.txt" not in [p.name for p in found]
