"""Research output becomes a real artifact, built only from stored metadata.

The research library and the artifact store both existed and never met: a person
could store papers and read a comparison through the API, but "research produced
something I can open later" had no path. Nothing invented is allowed either --
the campaign's rule is that a brief must not fabricate a citation, a method or a
finding, and an unverified reference must not be presented as fact.
"""

from __future__ import annotations

import asyncio
import os
import tempfile

# Must happen before any ``jarvis`` import so the brief, the papers and the
# workspace registry all live under a temporary profile. ``tests/conftest.py``
# already sets this for a pytest run; ``setdefault`` keeps that shared value and
# still isolates the module if it is imported some other way.
os.environ.setdefault("JARVIS_HOME", tempfile.mkdtemp(prefix="jarvis-test-"))

import pytest

from jarvis.design.assets import DesignAssetStore
from jarvis.research.papers import PaperStore
from jarvis.tools import build_default_registry
from jarvis.tools.base import ToolContext

@pytest.fixture(autouse=True)
def _no_open_workspaces():
    """The registry is process-wide; leave it empty for every test here."""
    from jarvis.coding.workspace import get_workspace_registry

    def _close_all():
        reg = get_workspace_registry()
        for workspace in reg.all():
            reg.close(workspace.workspace_id)

    _close_all()
    yield
    _close_all()

@pytest.fixture()
def papers():
    store = PaperStore()
    store.add(title="Sparse Retrieval at Scale", authors=["A. Author"], year=2023,
              venue="ACL", abstract="We use BM25. A limitation is latency.")
    store.add(title="Dense Retrieval Revisited", authors=["B. Author"], year=2024,
              venue="EMNLP", abstract="We use dense encoders.")
    return store

def _write(**kwargs):
    handler = build_default_registry().handler("write_research_brief")
    return asyncio.run(handler(ToolContext(device_id="laptop_main"), **kwargs))

def test_a_brief_is_a_real_stored_file(papers):
    result = _write()

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    path = DesignAssetStore().path_of(asset)
    assert path is not None and path.exists(), "the brief must be a real file"
    assert "Sparse Retrieval at Scale" in path.read_text()

def test_an_unverified_reference_is_labelled(papers):
    """The brief repeats what was stored; it must not vouch for it."""
    result = _write()

    asset = DesignAssetStore().get(result.output["asset_id"])
    body = DesignAssetStore().path_of(asset).read_text()

    assert "unverified reference" in body
    assert "does not vouch" in body

def test_no_papers_means_no_artifact():
    """An empty brief would be a file asserting nothing came from nowhere."""
    result = _write(project_id="PRJ-that-has-no-papers")

    assert result.ok is False
    assert "no stored papers" in (result.error or "").lower()

def test_the_brief_records_the_project_it_belongs_to():
    """The brief carries the project, so it is filed where the work belongs."""
    store = PaperStore()
    store.add(title="Project-scoped paper", authors=["A"], year=2024, venue="ACL",
              project_id="PRJ-alpha")

    result = _write(project_id="PRJ-alpha")

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    assert asset.project_id == "PRJ-alpha"

def test_the_brief_invents_nothing(papers):
    """Everything in it traces to a stored field."""
    result = _write()

    asset = DesignAssetStore().get(result.output["asset_id"])
    body = DesignAssetStore().path_of(asset).read_text()

    for paper in PaperStore().all():
        assert paper.title in body
    # The declared limitation comes from the abstract, not from a model.
    assert "A limitation is latency." in body

def test_the_brief_is_classified_as_a_write_not_a_read():
    """It persists state, so READ would be a false claim.

    READ means "no consequential mutation". The brief writes a file and a row.
    It is not EXTERNAL like `write_file` because the caller names no path -- the
    destination is the artifact store and the filename is generated -- so it is
    LOW, exactly like `add_paper`.
    """
    from jarvis.core.models import RiskLevel

    spec = build_default_registry().get("write_research_brief")

    assert int(spec.risk) == int(RiskLevel.LOW), (
        "a tool that writes a file must not claim to be a read")
    assert int(spec.risk) < int(RiskLevel.EXTERNAL), (
        "the caller names no path, so it does not need write_file's tier")
    assert spec.requires_confirmation is False, (
        "it writes into its own store, like add_paper; adding a confirmation "
        "would train people to click through them")

def test_the_destination_is_not_caller_controlled():
    """safe_filename strips any path the title might carry."""
    from jarvis.design.assets import safe_filename

    for hostile in ("../../etc/passwd", "/etc/passwd", "a/b/c"):
        made = safe_filename(hostile, "md")
        assert "/" not in made and ".." not in made, made

def test_write_a_research_brief_reaches_the_artifact_tool():
    """"write a research brief" reached `search_web` and answered about DuckDuckGo.

    The `_research` rule's web fallback matches the word "research" when no paper
    word is present, and "research brief" contained it -- so the request became a
    web search. The artifact route now runs before that fallback.
    """
    from jarvis.core.planner import RulePlanner
    from jarvis.tools import build_default_registry

    planner = RulePlanner(build_default_registry())

    for sentence in ("Jarvis, write a research brief", "Jarvis, save a research brief"):
        plan = planner.parse(sentence)
        assert [a.tool for a in plan.actions] == ["write_research_brief"], sentence

def test_researching_a_topic_still_goes_to_the_web():
    """The fallback this route sits in front of must keep working."""
    from jarvis.core.planner import RulePlanner
    from jarvis.tools import build_default_registry

    plan = RulePlanner(build_default_registry()).parse(
        "Jarvis, research the latest transformers")

    assert [a.tool for a in plan.actions] == ["search_web"]

def test_a_brief_uses_the_single_open_project():
    """With one project open, its papers are the brief's scope -- not every paper."""
    import asyncio

    from jarvis.coding.workspace import get_workspace_registry
    from jarvis.design.assets import DesignAssetStore
    from jarvis.research.papers import PaperStore
    from jarvis.tools import build_default_registry
    from jarvis.tools.base import ToolContext

    reg = get_workspace_registry()
    for w in reg.all():
        reg.close(w.workspace_id)
    import tempfile

    root = tempfile.mkdtemp()
    workspace = reg.open(root)
    PaperStore().add(title="Project paper", authors=["A"], year=2024, venue="V",
                     project_id=workspace.workspace_id)

    result = asyncio.run(build_default_registry().handler("write_research_brief")(
        ToolContext(device_id="laptop_main")))

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    assert asset.project_id == workspace.workspace_id
    reg.close(workspace.workspace_id)

def _open_named_workspaces(count):
    import tempfile

    from jarvis.coding.workspace import get_workspace_registry

    reg = get_workspace_registry()
    opened = []
    for name in ("alpha", "beta", "gamma")[:count]:
        workspace = reg.open(tempfile.mkdtemp(), name=name)
        assert workspace is not None, "temp dir should be an openable workspace"
        opened.append(workspace)
    return opened

def test_an_explicit_project_wins_over_several_open_ones():
    """Naming the project resolves the ambiguity; the brief must not refuse."""
    from jarvis.research.papers import PaperStore

    _open_named_workspaces(2)
    PaperStore().add(title="Chosen paper", authors=["A"], year=2024, venue="V",
                     project_id="PRJ-chosen")

    result = _write(project_id="PRJ-chosen")

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    assert asset.project_id == "PRJ-chosen"

def test_several_open_projects_refuse_and_ask_which_one():
    """Guessing pulls other projects' papers; asking is the honest answer."""
    from jarvis.research.papers import PaperStore

    _open_named_workspaces(2)
    PaperStore().add(title="Alpha paper", authors=["A"], year=2024, venue="V",
                     project_id="PRJ-alpha")
    before = {a.asset_id for a in DesignAssetStore().all()}

    result = _write()

    assert result.ok is False
    message = result.error or ""
    assert "More than one project is open" in message
    assert "alpha" in message and "beta" in message, (
        "the refusal must name the open projects so the person can answer")
    assert "Tell me which one this brief is for" in message
    after = {a.asset_id for a in DesignAssetStore().all()}
    assert after == before, "a refused brief must not write an artifact"

def test_no_open_project_still_produces_a_global_brief(papers):
    """Zero open is not ambiguous: a global brief over every paper is intended."""
    from jarvis.research.papers import PaperStore

    PaperStore().add(title="Project-shelved paper", authors=["C"], year=2022,
                     venue="V", project_id="PRJ-elsewhere")

    result = _write()

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    assert asset.project_id is None, "a global brief belongs to no project"
    body = DesignAssetStore().path_of(asset).read_text()
    assert "Dense Retrieval Revisited" in body
    assert "Project-shelved paper" in body, (
        "with nothing open the brief covers all papers, as it always has")



# ---------------------------------------------------------------------------
# The project the person selected, while several are open
# ---------------------------------------------------------------------------

def test_the_selected_project_is_used_when_several_are_open():
    """"write a research brief for this project" must work on a selected project.

    Selection is the whole point of having one: the tool previously refused
    whenever more than one project was open, because it was reached through the
    registry which carried no project. The selection now travels on the tool
    context (``ctx.workspace_id``), resolved against the registry so a stale id
    cannot become scope.
    """
    from jarvis.research.papers import PaperStore

    opened = _open_named_workspaces(2)
    alpha, beta = opened[0], opened[1]
    PaperStore().add(title="Alpha only paper", authors=["A"], year=2024,
                     venue="V", project_id=alpha.workspace_id)
    PaperStore().add(title="Beta only paper", authors=["B"], year=2024,
                     venue="V", project_id=beta.workspace_id)

    handler = build_default_registry().handler("write_research_brief")
    result = asyncio.run(handler(
        ToolContext(device_id="laptop_main", workspace_id=beta.workspace_id)))

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    assert asset.project_id == beta.workspace_id

    body = DesignAssetStore().path_of(asset).read_text()
    assert "Beta only paper" in body
    assert "Alpha only paper" not in body, (
        "a brief for the selected project must not draw on the other project's papers")

def test_a_stale_selected_project_is_refused_not_broadened():
    """A named-but-closed project must not become "all projects".

    The tool used to fall back to the ask-which-project refusal, which is at
    least not wrong, but it did not say the selected project was gone -- so the
    person was asked a question they had already answered. With a stale id the
    tool now refuses and names the id.
    """
    from jarvis.research.papers import PaperStore

    _open_named_workspaces(2)
    PaperStore().add(title="Alpha paper", authors=["A"], year=2024, venue="V",
                     project_id="PRJ-alpha")
    before = {a.asset_id for a in DesignAssetStore().all()}

    handler = build_default_registry().handler("write_research_brief")
    result = asyncio.run(handler(
        ToolContext(device_id="laptop_main", workspace_id="WS-not-open")))

    assert result.ok is False
    message = result.error or ""
    assert "not open any more" in message, (
        "the refusal must name the stale selection, not ask an already-answered "
        f"question; got: {message!r}")
    assert {a.asset_id for a in DesignAssetStore().all()} == before, (
        "a refused brief must not write an artifact")

def test_a_written_brief_reports_that_it_was_read_back(papers):
    """The tool observed the file, so the reply must say so.

    It returned the asset id and nothing about verification, so a brief sitting
    on disk was reported as "I could not verify it happened".
    """
    result = _write()

    assert result.ok
    assert "read it back" in result.message
    assert result.output.get("path"), "the reply needs a path it can be checked against"
    assert os.path.exists(result.output["path"])


def test_a_brief_records_the_mission_that_asked_for_it(papers):
    """The artifact store supports a mission link; the tool never passed one.

    An artifact with a project but no mission is untraceable to the work that
    produced it -- "which command made this?" has no answer. The mission id now
    travels on the tool context and into the asset row.
    """
    from jarvis.tools.base import ToolContext as _Ctx

    handler = build_default_registry().handler("write_research_brief")
    result = asyncio.run(handler(_Ctx(device_id="laptop_main", mission_id="MIS-test123")))

    assert result.ok, result.error
    asset = DesignAssetStore().get(result.output["asset_id"])
    assert getattr(asset, "mission_id", "") == "MIS-test123"

def test_a_brief_outside_a_mission_records_no_mission(papers):
    """A one-off command never became a mission, so nothing is claimed."""
    result = _write()

    asset = DesignAssetStore().get(result.output["asset_id"])
    assert not getattr(asset, "mission_id", "")
