"""Research output becomes a real artifact, built only from stored metadata.

The research library and the artifact store both existed and never met: a person
could store papers and read a comparison through the API, but "research produced
something I can open later" had no path. Nothing invented is allowed either --
the campaign's rule is that a brief must not fabricate a citation, a method or a
finding, and an unverified reference must not be presented as fact.
"""

from __future__ import annotations

import asyncio

import pytest

from jarvis.design.assets import DesignAssetStore
from jarvis.research.papers import PaperStore
from jarvis.tools import build_default_registry
from jarvis.tools.base import ToolContext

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
