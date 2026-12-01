"""Deterministic tests for :mod:`jarvis.interop.service_discovery`.

The classifier is proven with FAKE probe responses — no network. The one LIVE
test runs a real loopback scan and prints what it found; it asserts only that
the result is a well-formed list. It never asserts that any particular product
(least of all "AI Studio") exists, because on another machine it may not.
"""

from __future__ import annotations

import json

import pytest

from jarvis.interop.service_discovery import (
    DEFAULT_PORTS,
    ProbeResult,
    discover_local_services,
)


# -- fake probe builder ------------------------------------------------------


def _fake_probe(routes):
    """Build a probe from ``{(port, path): ProbeResult}``; anything absent
    returns ``None`` (as if nothing answered). Records what was asked."""

    asked = []

    def probe(port, path):
        asked.append((port, path))
        return routes.get((port, path))

    probe.asked = asked
    return probe


def _json_result(body, status=200, server=""):
    headers = {"server": server} if server else {}
    return ProbeResult(status=status, body=json.dumps(body), headers=headers)


# -- LM Studio ---------------------------------------------------------------


def test_lm_studio_native_models_classified_lm_studio():
    lm_models = {
        "data": [
            {
                "id": "gemma-4-12b-it-heretic",
                "object": "model",
                "type": "vlm",
                "publisher": "SC117",
                "arch": "gemma4",
                "compatibility_type": "gguf",
                "quantization": "Q4_K_M",
                "state": "not-loaded",
            }
        ]
    }
    routes = {
        (1234, "/"): ProbeResult(status=200, body="<html>LM Studio</html>"),
        (1234, "/v1/models"): _json_result(
            {"object": "list", "data": [{"id": "gemma-4-12b-it-heretic"}]}
        ),
        (1234, "/api/v0/models"): _json_result(lm_models),
        # LM Studio answers /api/tags with an *error* object, HTTP 200 — this
        # must NOT be read as Ollama.
        (1234, "/api/tags"): _json_result(
            {"error": "Unexpected endpoint or method. (GET /api/tags)"}
        ),
        (1234, "/health"): _json_result(
            {"error": "Unexpected endpoint or method. (GET /health)"}
        ),
    }
    result = discover_local_services(ports=[1234], probe=_fake_probe(routes))
    assert len(result) == 1
    record = result[0]
    assert record["port"] == 1234
    assert record["alive"] is True
    assert record["kind"] == "lm_studio"
    assert "lm_studio" in record["evidence"]


def test_lm_studio_beats_ollama_when_tags_error():
    # Both LM and OpenAI shapes present, plus an error-shaped /api/tags.
    routes = {
        (1234, "/api/v0/models"): _json_result(
            {"data": [{"id": "m", "type": "llm", "arch": "qwen"}]}
        ),
        (1234, "/api/tags"): _json_result({"error": "Unexpected endpoint"}),
        (1234, "/v1/models"): _json_result({"object": "list", "data": [{"id": "m"}]}),
    }
    result = discover_local_services(ports=[1234], probe=_fake_probe(routes))
    assert result[0]["kind"] == "lm_studio"


# -- OpenAI-compatible but unidentified --------------------------------------


def test_openai_only_server_is_openai_compatible_unknown_not_ai_studio():
    routes = {
        (8080, "/"): ProbeResult(status=404, body="Not Found"),
        (8080, "/v1/models"): _json_result(
            {"object": "list", "data": [{"id": "some-model", "object": "model"}]}
        ),
        (8080, "/api/v0/models"): ProbeResult(status=404, body=""),
        (8080, "/api/tags"): ProbeResult(status=404, body=""),
        (8080, "/health"): ProbeResult(status=404, body=""),
    }
    result = discover_local_services(ports=[8080], probe=_fake_probe(routes))
    record = result[0]
    assert record["alive"] is True
    assert record["kind"] == "openai_compatible_unknown"
    assert record["kind"] != "ai_studio"


# -- Ollama ------------------------------------------------------------------


def test_ollama_tags_classified_ollama():
    routes = {
        (11434, "/"): ProbeResult(status=200, body="Ollama is running"),
        (11434, "/api/tags"): _json_result(
            {"models": [{"name": "llama3:8b", "digest": "sha256:abc"}]}
        ),
        (11434, "/v1/models"): ProbeResult(status=404, body=""),
        (11434, "/api/v0/models"): ProbeResult(status=404, body=""),
        (11434, "/health"): ProbeResult(status=404, body=""),
    }
    result = discover_local_services(ports=[11434], probe=_fake_probe(routes))
    assert result[0]["kind"] == "ollama"


# -- vLLM --------------------------------------------------------------------


def test_vllm_named_server_classified_vllm():
    routes = {
        (8000, "/"): ProbeResult(status=200, body="vLLM API server"),
        (8000, "/v1/models"): _json_result({"object": "list", "data": [{"id": "x"}]}),
        (8000, "/api/v0/models"): ProbeResult(status=404, body=""),
        (8000, "/api/tags"): ProbeResult(status=404, body=""),
        (8000, "/health"): ProbeResult(status=404, body=""),
    }
    result = discover_local_services(ports=[8000], probe=_fake_probe(routes))
    assert result[0]["kind"] == "vllm"


# -- AI Studio ---------------------------------------------------------------


def test_ai_studio_named_by_server_header_even_when_guarded():
    # The real AI Studio answers every protected path with a 401 JSON body and
    # identifies itself via the Server header on *all* responses.
    routes = {
        (17801, "/"): ProbeResult(
            status=200,
            body="<title>Local AI Studio</title>",
            headers={"server": "StudioAPI/2 Python/3.15.2"},
        ),
        (17801, "/v1/models"): ProbeResult(
            status=401,
            body='{"ok": false, "error": "unauthorized"}',
            headers={"server": "StudioAPI/2 Python/3.15.2"},
        ),
        (17801, "/api/v0/models"): ProbeResult(
            status=401, body='{"ok": false, "error": "unauthorized"}'
        ),
        (17801, "/api/tags"): ProbeResult(status=401, body='{"ok": false}'),
        (17801, "/health"): ProbeResult(
            status=401,
            body='{"ok": false, "error": "unauthorized"}',
            headers={"server": "StudioAPI/2 Python/3.15.2"},
        ),
    }
    result = discover_local_services(ports=[17801], probe=_fake_probe(routes))
    assert result[0]["kind"] == "ai_studio"


def test_ai_studio_by_root_title_when_header_absent():
    routes = {
        (17801, "/"): ProbeResult(
            status=200, body="<!doctype html><title>Local AI Studio</title>"
        ),
        (17801, "/v1/models"): ProbeResult(status=401, body='{"ok": false}'),
        (17801, "/api/v0/models"): ProbeResult(status=401, body='{"ok": false}'),
        (17801, "/api/tags"): ProbeResult(status=401, body='{"ok": false}'),
        (17801, "/health"): ProbeResult(status=401, body='{"ok": false}'),
    }
    result = discover_local_services(ports=[17801], probe=_fake_probe(routes))
    assert result[0]["kind"] == "ai_studio"


# -- dead / unknown ----------------------------------------------------------


def test_dead_port_is_not_alive():
    result = discover_local_services(ports=[9999], probe=_fake_probe({}))
    assert len(result) == 1
    record = result[0]
    assert record["port"] == 9999
    assert record["alive"] is False
    assert record["kind"] == "unknown"


def test_lively_but_unidentified_is_unknown():
    routes = {
        (3000, "/"): ProbeResult(status=200, body="<html>a dev server</html>"),
        (3000, "/v1/models"): ProbeResult(status=404, body="nope"),
        (3000, "/api/v0/models"): ProbeResult(status=404, body=""),
        (3000, "/api/tags"): ProbeResult(status=404, body=""),
        (3000, "/health"): ProbeResult(status=200, body="ok"),
    }
    result = discover_local_services(ports=[3000], probe=_fake_probe(routes))
    assert result[0]["alive"] is True
    assert result[0]["kind"] == "unknown"


def test_openai_shape_without_root_still_classified():
    # Root 404s but /v1/models is a valid OpenAI list: still identified, just
    # via the liveness fallback path.
    routes = {
        (1234, "/"): None,  # nothing on root
        (1234, "/v1/models"): _json_result({"object": "list", "data": [{"id": "m"}]}),
    }
    result = discover_local_services(ports=[1234], probe=_fake_probe(routes))
    record = result[0]
    assert record["alive"] is True
    assert record["kind"] == "openai_compatible_unknown"


# -- structural invariants ---------------------------------------------------


def test_result_shape_and_default_ports():
    result = discover_local_services(probe=_fake_probe({}))
    assert [r["port"] for r in result] == list(DEFAULT_PORTS)
    for record in result:
        assert set(record) == {"port", "alive", "kind", "evidence"}
        assert record["kind"] in {
            "lm_studio", "ai_studio", "ollama", "vllm",
            "openai_compatible_unknown", "unknown",
        }


def test_lowercases_header_lookup():
    # Header dicts may arrive capitalised; classification must not care.
    routes = {
        (17801, "/"): ProbeResult(
            status=200, body="x", headers={"Server": "StudioAPI/2"}
        ),
        (17801, "/health"): ProbeResult(status=401, body="{}"),
        (17801, "/v1/models"): ProbeResult(status=401, body="{}"),
        (17801, "/api/v0/models"): ProbeResult(status=401, body="{}"),
        (17801, "/api/tags"): ProbeResult(status=401, body="{}"),
    }
    result = discover_local_services(ports=[17801], probe=_fake_probe(routes))
    assert result[0]["kind"] == "ai_studio"


def test_invalid_port_raises():
    with pytest.raises(ValueError):
        discover_local_services(ports=[0], probe=_fake_probe({}))
    with pytest.raises(ValueError):
        discover_local_services(ports=[70000], probe=_fake_probe({}))


# -- LIVE (skip-honest) ------------------------------------------------------


def test_live_scan_returns_wellformed_list(capsys):
    """Live loopback scan. Asserts ONLY a well-formed list — never that any
    product exists. Prints exactly what was found so a human can read it."""
    result = discover_local_services()
    assert isinstance(result, list)
    assert len(result) == len(DEFAULT_PORTS)
    for record in result:
        assert set(record) == {"port", "alive", "kind", "evidence"}
        assert isinstance(record["port"], int)
        assert isinstance(record["alive"], bool)
    # Print evidence to stdout (visible with -s / on failure).
    print("\nLIVE LOOPBACK SCAN:")
    for record in result:
        state = "alive" if record["alive"] else "dead"
        print(f"  {record['port']:>5}  {state:<5}  {record['kind']:<26}  {record['evidence']}")
