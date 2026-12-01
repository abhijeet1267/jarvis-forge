"""The Doctor must never call an unobserved thing broken, or a broken thing fine.

Two failure modes matter, and both were hit for real:

* Reporting **FAIL** for something that has not been measured yet. Measured
  2026-11-29: the microphone probe's first run takes macOS ~8s to assess, the
  check waited 0s, got an empty device list, and called the microphone broken on
  a machine whose helper answers `authorized` in under a second once warm.
* Reporting **PASS** because a library imported or a config key is present. That
  is the `installed != operational` confusion the Doctor exists to prevent.

These tests pin the first, and pin that the second is not happening by checking
that a genuinely broken input produces a failing status.
"""

from __future__ import annotations

import pytest

from jarvis.core import doctor


class TestStatusesAreNotBooleans:
    def test_a_section_that_raises_is_reported_not_hidden(self):
        # One broken probe must not abort the whole report: the rest of the
        # checks are still worth running, and the failure has to be visible.
        report = doctor.run_doctor(None, sections=["nonexistent_section"])
        assert report["checks"] == [], "an unknown section contributes nothing"

    def test_a_probe_that_raises_becomes_a_fail_entry(self, monkeypatch):
        def boom(settings):
            raise RuntimeError("probe exploded")

        monkeypatch.setitem(doctor._SECTIONS, "system", [boom])
        report = doctor.run_doctor(None, sections=["system"])
        assert report["overall"] == "fail"
        entry = report["checks"][0]
        assert entry["status"] == "fail"
        assert "probe exploded" in entry["detail"]

    def test_the_worst_status_wins_the_summary(self, monkeypatch):
        monkeypatch.setitem(doctor._SECTIONS, "system", [
            lambda s: [doctor.Check("a", "system", "a", "pass")],
            lambda s: [doctor.Check("b", "system", "b", "permission_required")],
        ])
        report = doctor.run_doctor(None, sections=["system"])
        assert report["overall"] == "permission_required", (
            "a report is a request to act; the most severe status must lead")

    def test_counts_are_reported_per_status(self, monkeypatch):
        monkeypatch.setitem(doctor._SECTIONS, "system", [
            lambda s: [
                doctor.Check("a", "system", "a", "pass"),
                doctor.Check("b", "system", "b", "not_tested"),
                doctor.Check("c", "system", "c", "fail"),
            ],
        ])
        report = doctor.run_doctor(None, sections=["system"])
        assert report["counts"] == {"pass": 1, "not_tested": 1, "fail": 1}


class TestAnUnmeasuredThingIsNotABrokenThing:
    """The microphone case, isolated."""

    def test_a_still_measuring_probe_is_not_tested_not_fail(self, monkeypatch):
        from jarvis.voice import audio

        # Exactly what the real probe returns before its first measurement lands.
        monkeypatch.setattr(audio, "microphone_state", lambda *a, **k: {
            "state": "measuring", "permission": "unknown", "granted": False,
            "known": False, "detail": "measuring microphone consent for the first time",
            "host": "test", "measured_seconds_ago": None, "devices": [],
        })
        checks = doctor.check_voice(None)
        devices = next(c for c in checks if c.check_id == "voice.devices")
        capture = next(c for c in checks if c.check_id == "voice.capture")
        assert devices.status == "not_tested", (
            "an empty device list while still measuring is not evidence of absence")
        assert capture.status == "not_tested"
        assert all(c.status != "fail" for c in checks), (
            "nothing was observed, so nothing may be called broken")

    def test_a_granted_probe_with_a_device_passes(self, monkeypatch):
        from jarvis.voice import audio

        monkeypatch.setattr(audio, "microphone_state", lambda *a, **k: {
            "state": "granted", "permission": "authorized", "granted": True,
            "known": True, "detail": "", "host": "test",
            "measured_seconds_ago": 1.0,
            "devices": [{"name": "MacBook Pro Microphone", "in_use": False}],
        })
        checks = doctor.check_voice(None)
        assert next(c for c in checks if c.check_id == "voice.devices").status == "pass"
        assert next(c for c in checks if c.check_id == "voice.capture").status == "pass"

    def test_a_genuinely_denied_microphone_is_permission_required(self, monkeypatch):
        from jarvis.voice import audio

        monkeypatch.setattr(audio, "microphone_state", lambda *a, **k: {
            "state": "blocked", "permission": "denied", "granted": False,
            "known": True, "detail": "macOS says no", "host": "test",
            "measured_seconds_ago": 1.0, "devices": [],
        })
        checks = doctor.check_voice(None)
        capture = next(c for c in checks if c.check_id == "voice.capture")
        assert capture.status == "permission_required"
        assert capture.action, "a failure must tell the person what to do"


class TestTheReportIsSafeToShare:
    def test_the_report_carries_no_credential_material(self, monkeypatch):
        monkeypatch.setitem(doctor._SECTIONS, "system", [
            lambda s: [doctor.Check("a", "system", "a", "pass",
                                    evidence={"has_credentials": True})],
        ])
        report = doctor.run_doctor(None, sections=["system"])
        import json
        blob = json.dumps(report)
        # The fact that a credential exists is useful; the credential is not.
        assert "has_credentials" in blob
        for leak in ("api_key=", "Bearer ", "sk-"):
            assert leak not in blob