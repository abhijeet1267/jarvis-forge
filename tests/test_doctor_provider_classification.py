"""The Doctor must not cry wolf about a credential a provider never needs.

The defect this file pins: `check_providers` warned "configured without a local
credential" whenever `settings.llm_api_key` was empty. But a loopback provider --
a local LM Studio / OpenAI-compatible / 9Router / chat2api server on 127.0.0.1 --
legitimately needs no key at all, and a key saved through the AI Settings screen
lives in the Keychain, not in `llm_api_key`. Both produced a warning on a
perfectly working install.

The classification is three states, from real evidence:

* ``NO_KEY_REQUIRED`` -- the adapter declares ``REQUIRES_KEY = False``, or the
  endpoint is loopback (this machine, where a local server authenticates nobody);
* ``KEY_MISSING``      -- a remote endpoint with a key-requiring adapter and no key;
* ``KEY_CONFIGURED``   -- any provider that has a key.

And the key value must never reach the report.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis.core import doctor


#: A distinctive value, so "it leaked" is provable rather than assumed.
SECRET = "sk-probe-0123456789abcdefSECRETVALUE"


def _settings(provider: str, *, key: str = "", base_url: str = ""):
    """Settings shaped like the real object's provider fields.

    A ``home`` inside the pytest-isolated JARVIS_HOME is attached so any
    keychain-backed resolution reads the in-memory test backend and finds
    nothing, rather than whatever the developer's real Keychain holds.
    """
    import os
    from pathlib import Path

    return SimpleNamespace(
        ai_provider=provider,
        llm_api_key=key,
        llm_base_url=base_url,
        home=Path(os.environ["JARVIS_HOME"]),
    )


def _credential_check(checks):
    return next(c for c in checks if c.check_id == "models.credentials")


class TestLoopbackNeedsNoKey:
    """A local endpoint with no key is a working install, not a warning."""

    @pytest.mark.parametrize("base_url", [
        "http://127.0.0.1:1234/v1",       # LM Studio
        "http://127.0.0.1:20128/v1",      # 9Router
        "http://localhost:8080/v1",       # llama.cpp / any local server
        "http://[::1]:11434/v1",          # IPv6 loopback
        "http://0.0.0.0:8000/v1",         # bind-all, still this machine
    ])
    def test_loopback_without_a_key_is_not_a_warning(self, base_url):
        checks = doctor.check_providers(_settings("openai_compatible", base_url=base_url))
        credential = _credential_check(checks)
        assert credential.status != "warning", (
            f"{base_url} is this machine; a local server needs no key and a "
            f"warning here tells the person to fix something that is working")
        assert credential.status == "pass"
        assert credential.evidence["credential_state"] == "NO_KEY_REQUIRED"

    def test_a_keyless_adapter_is_not_a_warning_even_on_a_named_host(self):
        # chat2api declares REQUIRES_KEY = False; its adapter, not the URL shape,
        # is the authority on whether a key is required.
        settings = _settings("chat2api")
        checks = doctor.check_providers(settings)
        credential = _credential_check(checks)
        assert credential.status == "pass"
        assert credential.evidence["credential_state"] == "NO_KEY_REQUIRED"

    def test_no_warning_anywhere_in_the_report_for_a_local_provider(self):
        checks = doctor.check_providers(
            _settings("openai_compatible", base_url="http://127.0.0.1:1234/v1"))
        assert not [c for c in checks if c.status == "warning"], (
            "a working loopback install must not produce a single warning")


class TestRemoteNeedsAKey:
    """A hosted vendor with no credential is genuinely unconfigured."""

    @pytest.mark.parametrize("provider,base_url", [
        ("openai", "https://api.openai.com/v1"),
        ("gemini", "https://generativelanguage.googleapis.com/v1beta"),
        ("groq", "https://api.groq.com/openai/v1"),
        ("openai_compatible", "https://my-proxy.example.com/v1"),
    ])
    def test_remote_without_a_key_is_a_warning(self, provider, base_url):
        checks = doctor.check_providers(_settings(provider, base_url=base_url))
        credential = _credential_check(checks)
        assert credential.status == "warning"
        assert credential.evidence["credential_state"] == "KEY_MISSING"
        assert credential.action, "a warning must say what to do"

    def test_a_provider_with_no_resolvable_endpoint_is_not_assumed_keyless(self):
        # An empty base URL is no evidence of locality. Defaulting it into the
        # keyless branch would silence a real missing key on an unknown endpoint.
        checks = doctor.check_providers(_settings("openai"))
        credential = _credential_check(checks)
        # `openai` resolves its adapter default (a remote vendor) through
        # effective_base_url, so this is a remote endpoint and warns. Pin that
        # it did not fall into the keyless branch.
        assert credential.evidence["credential_state"] == "KEY_MISSING"


class TestAKeySilencesTheWarningEverywhere:
    """Any provider that has a key is configured, local or remote."""

    @pytest.mark.parametrize("provider,base_url", [
        ("openai", "https://api.openai.com/v1"),
        ("openai_compatible", "https://my-proxy.example.com/v1"),
        ("openai_compatible", "http://127.0.0.1:1234/v1"),
        ("chat2api", ""),
    ])
    def test_a_provider_with_a_key_is_not_a_warning(self, provider, base_url):
        checks = doctor.check_providers(_settings(provider, key="k", base_url=base_url))
        credential = _credential_check(checks)
        provider_check = next(c for c in checks if c.check_id == "models.provider")
        assert credential.status == "pass"
        assert credential.evidence["credential_state"] == "KEY_CONFIGURED"
        # The boolean summary the report exposes for a reader: on the provider
        # check, and true only when a key is actually configured.
        assert provider_check.evidence["has_credentials"] is True

    def test_the_three_states_are_distinct(self):
        keyless = _credential_check(doctor.check_providers(
            _settings("openai_compatible", base_url="http://127.0.0.1:1234/v1")))
        missing = _credential_check(doctor.check_providers(
            _settings("openai", base_url="https://api.openai.com/v1")))
        keyed = _credential_check(doctor.check_providers(
            _settings("openai", key="k", base_url="https://api.openai.com/v1")))
        states = {keyless.evidence["credential_state"],
                  missing.evidence["credential_state"],
                  keyed.evidence["credential_state"]}
        assert states == {"NO_KEY_REQUIRED", "KEY_MISSING", "KEY_CONFIGURED"}


class TestTheReportNeverCarriesTheKey:
    """A report is written to be pasted; the credential must not ride along."""

    @pytest.mark.parametrize("provider,base_url", [
        ("openai", "https://api.openai.com/v1"),
        ("openai_compatible", "http://127.0.0.1:1234/v1"),
        ("chat2api", ""),
    ])
    def test_the_key_value_never_appears_in_the_report(self, provider, base_url, monkeypatch):
        import json

        monkeypatch.setitem(doctor._SECTIONS, "models", [doctor.check_providers])
        report = doctor.run_doctor(
            _settings(provider, key=SECRET, base_url=base_url), sections=["models"])
        blob = json.dumps(report)
        assert SECRET not in blob, "the credential value leaked into the report"
        # Substrings of a secret are a leak too.
        for fragment in ("SECRETVALUE", "0123456789abcdef"):
            assert fragment not in blob
        # The *fact* that a credential exists is useful and is kept.
        assert "has_credentials" in blob

    def test_no_key_case_also_carries_no_value(self, monkeypatch):
        # Even with no key, assert the report holds no accidental echo of the
        # settings object (whose llm_api_key field is the empty string here).
        import json

        monkeypatch.setitem(doctor._SECTIONS, "models", [doctor.check_providers])
        report = doctor.run_doctor(
            _settings("openai_compatible", base_url="http://127.0.0.1:1234/v1"),
            sections=["models"])
        blob = json.dumps(report)
        assert "llm_api_key" not in blob, "the settings field name must not leak either"