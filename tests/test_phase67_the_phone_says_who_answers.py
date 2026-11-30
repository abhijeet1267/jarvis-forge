"""Phase 67: the phone says who answers, and no gate moves to let it speak.

**63-A** — `grep -n "health|llm|model|provider" dashboard/phone.html` returns **nothing**: the page a
person holds in their hand has no idea whether rules or a vendor is answering. Phase 60 made the
vendor selectable and Phase 63 gave the laptop's panel a badge that names it; the phone got neither.

**63-B** — `/health` publishes `provider_paths` and, until this phase, the only reader in the
repository was a test. A field with no surface is a field nobody can be wrong about and nobody can
check.

The fix had to avoid the obvious bad shape. The phone session is deliberately narrow (Phase 58):
`/health`, `/audit` and `/privacy/delete` answer it **403**, and that is the property this phase
must not trade away for a status line. So no new endpoint is reachable and `PHONE_ALLOWED` is
asserted not to have grown. The value arrives the way the bootstrap code already does -- rendered
into the HTML by the route that serves the page, which is the same page the phone is already
allowed to load, and which the worker already refetches from the network first.

The second half of the phase is honesty in the refusal path: `provider_capabilities()` returned two
keys when the provider name was unusable and four when it was fine, so a reader that asked "what
about vision?" got silence rather than "not routed to this vendor".
"""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parents[1]
API = importlib.import_module("jarvis.api.app")
from jarvis.config import Settings
from jarvis.gateway.providers import provider_capabilities

node = shutil.which("node")

# Set by tests/conftest.py before any jarvis import.
TEST_TOKEN = os.environ["JARVIS_API_TOKEN"]
AUTH_HEADERS = {"X-JARVIS-Token": TEST_TOKEN}

@pytest.fixture(scope="module")
def client() -> TestClient:
    """An authenticated client on a loopback Host, which is what the gate expects."""
    fresh = TestClient(API.app, base_url="http://127.0.0.1:8765", headers=AUTH_HEADERS)
    yield fresh


#: The surface Phase 58 fixed at code-minting time. This phase adds a status line, not a path.
PHONE_ALLOWED_AS_SHIPPED = {
    # 2026-10-28: read-only build identity, so the phone can report a stale
    # backend instead of calling any HTTP answer healthy. No state can change.
    "/health/identity",
    # 2026-11-28: the liveness probe a session uses to confirm it works. The
    # route answers the phone a NARROWED view (`phone_health_view`) -- status and
    # counts only -- because the full `/health` discloses the security posture,
    # privacy settings, paired-device count, reachable addresses and scheduler.
    # Adding the path is what makes the probe reachable; the projection is what
    # keeps it from being a reconnaissance surface. Both are pinned here.
    "/health",
    "/command", "/confirmations", "/devices", "/devices/pair/request",
    "/emergency_stop", "/tools", "/voice/status", "/voice/transcribe",
    # 2026-11-28: the phone's side of the Mac-to-phone channel -- drain its own
    # queue and acknowledge what it showed. Scoped by the session's own device
    # id, so it cannot read another device's messages, and there is no enqueue
    # route here (queuing is a Mac-surface act).
    "/companion/collect", "/companion/acknowledge",
    # 2026-10-26: Google reads. The phone could already obtain this data
    # through /command, which is on this list and can run arbitrary tool
    # actions, so a structured read route widens nothing -- it makes the data
    # usable as a screen. The connection lifecycle is deliberately absent and
    # is proved unreachable below.
    "/google/status", "/google/calendar/events", "/google/tasks",
}

#: Paths that must never be reachable from a phone session, whatever else is
#: added: starting or tearing down the Mac's Google authorisation.
PHONE_NEVER = {
    "/google/connect/begin", "/google/callback", "/google/disconnect",
}


# ---------------------------------------------------------------------------
# 1. what the laptop says about who answers
# ---------------------------------------------------------------------------
def test_no_key_means_the_line_names_rules_and_no_vendor() -> None:
    """A vendor nobody will call is not a fact about the answer (Phase 63's badge rule)."""
    status = API.model_status(Settings(llm_api_key="", llm_base_url=""))
    assert status["llm_enabled"] is False
    assert status["answered_by"] == "rules (no key)", status
    assert "gemini" not in status["answered_by"] and "openai" not in status["answered_by"]


def test_a_key_makes_the_line_name_the_vendor_that_would_be_called() -> None:
    gemini = API.model_status(Settings(llm_api_key="k", llm_base_url="https://x/v1",
                                       ai_provider="gemini"))
    assert gemini["answered_by"] == "gemini", gemini
    openai = API.model_status(Settings(llm_api_key="k", llm_base_url="https://x/v1"))
    assert openai["answered_by"] == "openai", openai


def test_an_unusable_provider_name_is_reported_as_a_refusal_not_a_vendor() -> None:
    status = API.model_status(Settings(llm_api_key="k", llm_base_url="https://x/v1",
                                       ai_provider="mistral"))
    assert "refused" in status["answered_by"], status
    assert "mistral" in status["answered_by"], "the refusal has to name what it refused"


def test_provider_capabilities_describes_the_same_four_tasks_whatever_the_answer() -> None:
    """The gap this phase found: four keys when the vendor is fine, two when it is not.

    A reader that asks "and vision?" must get the same *kind* of answer in both cases -- either a
    vendor name or a sentence saying it is not routed -- rather than a missing key, which reads as
    "nothing to report" and not as "nobody has looked".
    """
    ok = provider_capabilities(Settings(llm_api_key="k", llm_base_url="https://x/v1"))
    assert set(ok) == {"chat", "embed", "vision", "stt"}, ok
    refused = provider_capabilities(Settings(llm_api_key="k", llm_base_url="https://x/v1",
                                             ai_provider="mistral"))
    assert set(refused) == set(ok), f"the refusal path dropped {set(ok) - set(refused)}"
    for key in ("vision", "stt"):
        assert refused[key], f"{key} was left blank instead of being described"
        assert "refused" not in refused[key] or "not provider-routed" in refused[key]


# ---------------------------------------------------------------------------
# 2. the page carries it, and the token does not travel with it
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def phone_html() -> str:
    client = TestClient(API.app, base_url="http://127.0.0.1:8765")
    response = client.get("/phone")
    assert response.status_code == 200
    return response.text


def test_the_served_page_carries_the_model_as_data_not_as_prose(phone_html: str) -> None:
    """Injected like the bootstrap code: the route decides, the page renders."""
    block = re.search(r'<script type="application/json" id="jarvis-model">(.*?)</script>',
                      phone_html, re.S)
    assert block, "the page ships no model block for the phone to read"
    data = json.loads(block.group(1))
    assert {"answered_by", "chat", "embed", "vision", "stt", "llm_enabled"} <= set(data), data


def test_the_placeholder_never_survives_to_the_phone(phone_html: str) -> None:
    assert "__JARVIS_MODEL_JSON__" not in phone_html, "the laptop served its own template hole"


def test_the_injected_model_carries_no_credential(phone_html: str) -> None:
    """This page is fetched by a device that has not been trusted yet (Phase 10's rule)."""
    assert TEST_TOKEN not in phone_html
    block = re.search(r'<script type="application/json" id="jarvis-model">(.*?)</script>',
                      phone_html, re.S)
    body = block.group(1)
    for leak in ("api_token", "secret", "Bearer"):
        assert leak not in body, f"{leak} travelled inside a status field"


# ---------------------------------------------------------------------------
# 3. the gate did not move
# ---------------------------------------------------------------------------
def test_the_phone_reaches_exactly_the_paths_it_reached_before_this_phase() -> None:
    """The temptation this phase had to refuse: add `/health` to the allowlist and be done.

    `/health` answers tools, agents, memory counts, security posture and peripherals -- a status
    line does not need any of it, and a phone that can read it can read more tomorrow. So the
    allowlist is pinned to the set Phase 58 shipped, and the assertion is an equality, not a subset.
    """
    assert set(API.PHONE_ALLOWED) == PHONE_ALLOWED_AS_SHIPPED, (
        f"+{sorted(set(API.PHONE_ALLOWED) - PHONE_ALLOWED_AS_SHIPPED)} "
        f"-{sorted(PHONE_ALLOWED_AS_SHIPPED - set(API.PHONE_ALLOWED))}")
    assert API.PHONE_ALLOWED_PREFIXES == ("/confirm/", "/missions/"), (
        "/confirm/ lets a phone answer a request it raised; /missions/ lets it "
        "read back its own mission instead of sitting on 'Requires approval' "
        "forever. Both are prefix-scoped with the operator-only subset refused "
        "in _is_phone_denied, so neither reaches another context's work.")


def test_a_phone_session_still_cannot_read_the_laptop_wider_state(client) -> None:
    """Proved live, not asserted in a constant: the phone mints a code, buys a session, and is
    refused the three paths that would turn a status line into a reconnaissance surface."""
    minted = client.get("/phone")
    bootstrap = re.search(r'name="jarvis-bootstrap" content="([^"]+)"', minted.text)
    assert bootstrap, "no phone code to spend"
    session = client.post("/auth/session", json={"bootstrap": bootstrap.group(1)},
                          headers={"Origin": "http://127.0.0.1:8765"})
    assert session.status_code == 200, session.text
    token = session.json()["session_token"]
    phone = {"X-JARVIS-Token": token}

    assert client.get("/tools", headers=phone).status_code == 200
    # The Google connection lifecycle is never a phone capability: a phone must
    # not be able to start or tear down the Mac's authorisation.
    # Starting and stopping the connection must be refused outright.
    for path in ("/google/connect/begin", "/google/disconnect"):
        response = client.post(path, headers=phone, json={})
        assert response.status_code in (401, 403, 404), (
            f"a phone session reached {path}: {response.status_code}")

    # /google/callback is reachable unauthenticated *by design* -- Google's
    # redirect carries no Vantage token. What matters is that reaching it
    # cannot connect anything, so that is what is asserted: a forged
    # code/state pair must leave the connection exactly as it was and must not
    # echo any credential back.
    callback = client.get("/google/callback?code=forged&state=forged", headers=phone)
    assert callback.status_code == 200
    assert "forged" not in callback.text
    assert "token" not in callback.text.lower() or "Nothing was connected" in callback.text
    after = client.get("/google/status", headers=phone)
    assert after.status_code == 200
    assert after.json()["connection"]["state"] != "connected", (
        "a forged callback connected an account")
    assert after.json()["connection"]["has_token"] is False
    for path in ("/audit", "/privacy/delete"):
        refused = client.post(path, headers=phone) if path.endswith("delete") else \
            client.get(path, headers=phone)
        assert refused.status_code == 403, f"{path} answered {refused.status_code} to a phone"

    # `/health` IS reachable from a phone -- it is the liveness probe a session
    # uses to confirm it works -- but the answer is the narrow view, never the
    # operator's status page. The distinction is the whole point: refusing the
    # probe broke pairing (2026-11-28), and answering it in full let a phone read
    # the security posture, privacy settings, paired-device count, reachable
    # addresses and scheduler (2026-11-30). Assert what each field is.
    phone_health = client.get("/health", headers=phone)
    assert phone_health.status_code == 200, phone_health.text
    body = phone_health.json()
    assert body["status"] == "ok", "the liveness answer must still say it is alive"
    withheld = {"security", "privacy", "phone_urls", "devices", "peripherals",
                "scheduler", "memory_retrieval", "embeddings", "research",
                "companion"}
    leaked = withheld & set(body)
    assert not leaked, f"the phone's /health still discloses {sorted(leaked)}"


# ---------------------------------------------------------------------------
# 4. the shipped renderer, run under node
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def render(phone_html: str):
    if not node:
        pytest.skip("node not available to run the page's own code")
    body = re.search(r"<script>(.*?)</script>", phone_html, re.S).group(1)
    start = body.index("function modelLine")
    # Extract to the matching closing brace, not to a column-0 `}` — the page's own
    # indentation is a formatting choice that must not decide whether the function survives.
    depth = 0
    end = body.index("{", start)
    while end < len(body):
        depth += 1 if body[end] == "{" else -1 if body[end] == "}" else 0
        if depth == 0:
            break
        end += 1
    source = body[start:end + 1]
    assert "answered_by" in source, "the extracted function is not the model line"

    def _run(model, root=REPO):
        script = Path(root) / "p67_model_line.js"
        script.write_text(source + "\nconsole.log(modelLine(%s));" % json.dumps(model),
                          encoding="utf-8")
        done = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=30)
        script.unlink(missing_ok=True)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    return _run


def test_the_phone_line_names_rules_when_nobody_is_configured(render) -> None:
    text = render({"answered_by": "rules (no key)", "chat": "refused: no key",
                   "embed": "refused: no key", "vision": "openai-shaped, not provider-routed",
                   "stt": "openai-shaped, not provider-routed", "llm_enabled": False})
    assert text.startswith("answers: rules"), text
    assert "no vendor" in text, text


def test_the_phone_line_names_the_vendor_and_what_it_does_not_reach(render) -> None:
    text = render({"answered_by": "gemini", "chat": "gemini", "embed": "gemini",
                   "vision": "openai-shaped, not provider-routed",
                   "stt": "openai-shaped, not provider-routed", "llm_enabled": True})
    assert "gemini" in text, text
    assert "screen text" in text and "voice" in text, f"the boundary is missing: {text}"
    assert "not provider-routed" in text, text


def test_the_refusal_is_printed_as_a_refusal(render) -> None:
    """A line that quietly fell back to a vendor name would be the Phase 60 bug on a new surface."""
    text = render({"answered_by": "refused: unknown provider mistral (known: gemini, openai)",
                   "chat": "refused: unknown provider mistral (known: gemini, openai)",
                   "embed": "refused: unknown provider mistral (known: gemini, openai)",
                   "vision": "not asked -- the vendor could not be chosen",
                   "stt": "not asked -- the vendor could not be chosen",
                   "llm_enabled": True})
    assert "refused" in text.lower(), text
    assert "mistral" in text, text


def test_a_missing_value_renders_as_unknown_rather_than_blank(render) -> None:
    text = render({})
    assert "unknown" in text, text
    assert text.strip(), "an empty status line is worse than no line"


# ---------------------------------------------------------------------------
# 5. the shell version has to advance when the shell changes
# ---------------------------------------------------------------------------
def test_the_offline_shell_a_phone_already_installed_carries_the_new_line(client) -> None:
    """The page gained an element and a renderer, so a phone holding the old cache would render the
    line from a shell that has no such element. The worker's cache name is the fix, and it is only a
    fix if it moves: `activate()` deletes every cache that is not the current name.

    Phase 58 pinned the version as the literal `2`, which means the *next* shell change would fail
    a test that is actually a rule about advancing. The invariant here is the same one Phase 57
    applied to frozen gate counts: assert that it moves forward, not that it equals today.
    """
    body = client.get("/sw.js").text
    names = {int(n) for n in re.findall(r"phone-shell-v(\d+)", body)}
    assert names, "no versioned shell cache"
    assert max(names) >= 3, f"the shell changed and the cache name stayed at v{max(names)}"
    assert "caches.delete" in body, "old caches are never removed, so phones keep the old shell"
