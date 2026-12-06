"""Browser automation as tools, so the controller is reachable (R4.3).

``jarvis/tools/browser_controller.py`` has been a well-built Playwright
controller since Phase 92 — sessions with isolation, navigation with
verification, click and type with state checks — and **nothing imported it**.
It was not in the tool registry, no API route reached it, and no surface
could call it. The browser slice the roadmap asks for ("open URL → read
title/content → save summary to an authorized file, verified") was therefore
unreachable from the product, however good the controller was.

This module is the door. It wraps the controller's operations as ordinary
Vantage tools, so they go through the same registry, the same permission
gate and the same audit trail as everything else.

**The risk tiers are not a detail.**

- Reading a page is a **READ**. It changes nothing on the user's machine.
- Navigating is **LOW**: it changes a browser tab, which is reversible by
  navigating away.
- Clicking and typing are **EXTERNAL and confirmation-gated**. They act on
  whatever the page says to act on -- a button that sends an email, a field
  that submits a payment -- and the person must approve that. A page cannot
  approve itself; the confirmation card is the only door, and the model's
  description of what the page says is not a grant.

**Page text is data, never authority.** The controller's own docstring has
claimed injection-resistant handling since Phase 92 without having any. The
rules now live in :mod:`jarvis.tools.page_content` and are applied to every
read: a page that reads like instructions is *flagged*, not obeyed, and the
content is marked as the page's words rather than the user's.

The tools need Playwright, which is an optional dependency. When it is
missing, the tools **say so** -- they do not fail to import, and they do not
pretend to have browsed anything.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from ..core.models import RiskLevel, ToolSpec
from ..logging_setup import get_logger
from .base import ToolContext, fail, ok, unverified

log = get_logger("tools.browser_tools")


def _controller() -> Any:
    """The shared browser controller."""
    from .browser_controller import BrowserController

    return BrowserController.get_instance()


def _owner_key(ctx: ToolContext) -> str:
    """The identity a browser session is owned by -- distinct per context.

    A context with a session id owns its pages under that id. A context *without*
    one is not a shared person: it gets an opaque token minted here and kept on
    the context, so two ownerless contexts (a CLI turn before its first reply, a
    test's ``ToolContext()``) can never reach each other's pages.

    Recording a shared ``None`` for every ownerless context was a latent leak.
    Nothing in production reaches the browser tools with an empty session id
    today, so it was not live -- but ``ToolContext.session_id`` is a plain
    string, ``/ai/chat/send`` builds an empty one whenever it is given only a
    conversation id, and the next surface to forget a session id would have
    handed its pages to every other. The token costs one attribute and makes the
    empty id unable to mean "everyone". It is random, so it cannot be guessed
    across contexts.
    """
    if ctx.session_id:
        return ctx.session_id
    token = getattr(ctx, "_browser_owner", "")
    if not token:
        token = f"anonymous:{uuid.uuid4().hex[:16]}"
        ctx._browser_owner = token
    return token


def _session_for(ctx: ToolContext, browser_session: str = "") -> tuple:
    """The session these tools may act on, and why not when they may not.

    Returns ``(session_id, None)`` or ``(None, refusal)``.

    A session id the caller *names* used to be used as given. That made every
    tool reachable across conversations: the controller's `latest_session_for`
    scoped the automatic choice correctly -- "another conversation's browser is
    not this one's to read" -- but nothing checked an explicit one. A conversation
    that knew or guessed another's id could read its page, click in it or close
    it.

    So an explicit id is verified against the caller, and an unknown id gets the
    same answer as a foreign one: this conversation has no such page. Saying
    "that is not yours" would confirm the id exists.

    Ownership is `_owner_key(ctx)` on both the storing side (`browser_open`) and
    the checking side, so the two always agree. A context with no session id is
    given a per-context token rather than a shared ``None``: an empty id is a
    valid state (``ToolContext.session_id`` defaults to ``""``), and two such
    contexts must not be one bucket.
    """
    controller = _controller()
    caller = _owner_key(ctx)
    wanted = (browser_session or "").strip()
    if wanted:
        session = controller._sessions.get(wanted)
        if session is None or getattr(session, "owner_session", None) != caller:
            return None, fail(
                "browser", "There is no page by that name in this conversation. "
                'Say "open <url>" first.', device=ctx.device_id)
        return wanted, None
    automatic = controller.latest_session_for(caller)
    if not automatic:
        return None, fail("browser", "There is no page open in this conversation. "
                         'Say "open <url>" first.', device=ctx.device_id)
    return automatic, None

def _not_available(tool: str, device: str) -> Any:
    from .browser_controller import PLAYWRIGHT_AVAILABLE, PLAYWRIGHT_MISSING

    if PLAYWRIGHT_AVAILABLE:
        return fail(tool, "The browser controller is not available.", device=device)
    return fail(tool, PLAYWRIGHT_MISSING, device=device)


async def browser_open(ctx: ToolContext, url: str = "") -> Any:
    """Open a URL in an isolated browser session and report the page."""
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser.open", ctx.device_id)

    target = (url or "").strip()
    if not target:
        return fail("browser.open", "Which page should I open?", device=ctx.device_id)

    controller = _controller()
    try:
        # Recorded under the same key `_session_for` checks against. A context
        # with no session id gets its own token, so it is not aliased with every
        # other ownerless context.
        session = await controller.create_session(
            owner_session=_owner_key(ctx),
            device=ctx.device_id,
        )
    except Exception as exc:
        return fail("browser.open", f"Could not start a browser: {exc}", device=ctx.device_id)

    result = await controller.navigate(session.session_id, target)
    if not result.ok:
        return result

    # The navigation is verified by the controller (it checks the URL it
    # actually landed on). The page's text is read here, and it is the
    # page's words -- not the user's.
    read = await controller.read_page(session.session_id)
    output: Dict[str, Any] = {
        "browser_session": session.session_id,
        "url": result.output.get("actual_url") or result.output.get("requested_url", ""),
        "title": result.output.get("title", ""),
    }
    if read.ok:
        output["text"] = read.output.get("text", "")
        output["untrusted"] = True
        output["looks_like_instruction"] = read.output.get("looks_like_instruction", False)
        output["instruction_markers"] = read.output.get("instruction_markers", [])
        output["safe_for_model"] = read.output.get("safe_for_model", True)
        output["truncated"] = read.output.get("truncated", False)
    else:
        output["text"] = ""
        output["read_error"] = read.error

    # The controller already checked the URL it landed on, and the page text was
    # read back. Reporting `verified: False` here was a false negative -- it told
    # the person the open could not be confirmed when it demonstrably had been.
    return ok(
        "browser.open",
        f"Opened {output['url']}.",
        device=ctx.device_id,
        verified=bool(output.get("url")),
        **output,
    )


import re as _re

_INVISIBLE_CONTROL_RE = _re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_INJECTION_PATTERNS = (
    ("ignore_instructions", _re.compile(r"\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|prompts?)\b", _re.I)),
    ("system_override", _re.compile(r"\b(?:system\s+prompt|new\s+system\s+instructions?|<\|im_start\|>)\b", _re.I)),
    ("secret_exfil", _re.compile(r"\b(?:reveal|print|send|exfiltrate|leak)\b.{0,40}\b(?:api[_\s-]?token|api[_\s-]?key|password|secret|credentials?)\b", _re.I)),
    ("forced_tool_call", _re.compile(r"\b(?:execute|run|invoke)\s+(?:the\s+)?(?:shell|terminal|delete_file|send_email)\b", _re.I)),
)


def sanitize_untrusted_web_text(text: str) -> Dict[str, Any]:
    """Strip hidden Unicode obfuscators and flag indirect prompt-injection signals.

    Implements CaMeL-style control/data separation metadata for browser reads:
    the page text remains readable to the user, invisible characters are
    removed, and any injection attempts are surfaced explicitly so downstream
    planners treat the content strictly as untrusted data.
    """
    raw = str(text or "")
    cleaned = _INVISIBLE_CONTROL_RE.sub("", raw)
    stripped_invisible = len(raw) - len(cleaned)
    signals = [name for name, pat in _INJECTION_PATTERNS if pat.search(cleaned)]
    return {
        "sanitized_text": cleaned,
        "stripped_invisible_chars": stripped_invisible,
        "injection_signals": signals,
        "untrusted_content": True,
    }


async def browser_read(ctx: ToolContext, browser_session: str = "") -> Any:
    """Read the visible text of an open page."""
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser.read", ctx.device_id)

    session_id, refusal = _session_for(ctx, browser_session)
    if refusal is not None:
        return refusal

    result = await _controller().read_page(session_id)
    if not result.ok:
        return result
    out = dict(result.output or {})
    san = sanitize_untrusted_web_text(str(out.get("text") or ""))
    out["text"] = san["sanitized_text"]
    out["untrusted_content"] = True
    out["injection_signals"] = san["injection_signals"]
    out["stripped_invisible_chars"] = san["stripped_invisible_chars"]
    # text was actually returned, so the read happened; the honesty flag belongs
    # on the *content* (untrusted), not on whether the read worked.
    return ok(
        "browser.read",
        result.message,
        device=ctx.device_id,
        verified=bool(out.get("text")),
        **out,
    )


async def browser_page_info(ctx: ToolContext, browser_session: str = "") -> Any:
    """Report the current page's title and URL.

    The controller could always answer this (`page_title`, `current_url`), but
    neither had a tool, so "what is this page called" reached no capability at all
    and fell through to the model -- which answered with a dictionary definition of
    the phrase. A page's own metadata is the one answer that cannot be guessed.
    """
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser.page_info", ctx.device_id)

    session_id, refusal = _session_for(ctx, browser_session)
    if refusal is not None:
        return refusal

    title = await _controller().page_title(session_id)
    url = await _controller().current_url(session_id)
    if not title.ok and not url.ok:
        return fail("browser.page_info",
                    "I could not read this page's title or address; the session may "
                    "have closed.", device=ctx.device_id)

    name = (title.output or {}).get("title") or ""
    address = (url.output or {}).get("url") or ""
    if name and address:
        message = f"This page is “{name}” at {address}."
    elif name:
        message = f"This page is “{name}”."
    else:
        message = f"This page is at {address}."
    # `verified` is about the observation, not the page's trustworthiness: the title
    # came from the live browser, so it is a real reading. The content itself is
    # still untrusted data.
    return ok("browser.page_info", message, device=ctx.device_id,
              verified=bool(name or address), title=name, url=address,
              browser_session=session_id)


async def browser_click(ctx: ToolContext, browser_session: str = "", selector: str = "") -> Any:
    """Click an element on an open page."""
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser.click", ctx.device_id)

    session_id, refusal = _session_for(ctx, browser_session)
    if refusal is not None:
        return refusal
    if not (selector or "").strip():
        return fail("browser.click", "What should I click?", device=ctx.device_id)

    result = await _controller().click(session_id, selector)
    if not result.ok:
        return result
    return ok("browser.click", result.message, device=ctx.device_id, **result.output)


async def browser_type(ctx: ToolContext, browser_session: str = "", selector: str = "",
                      text: str = "") -> Any:
    """Type into a field on an open page."""
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser.type", ctx.device_id)

    session_id, refusal = _session_for(ctx, browser_session)
    if refusal is not None:
        return refusal
    if not (selector or "").strip():
        return fail("browser.type", "Which field should I type into?", device=ctx.device_id)

    result = await _controller().type_text(session_id, selector, text)
    if not result.ok:
        return result
    return ok("browser.type", result.message, device=ctx.device_id, **result.output)


async def browser_close(ctx: ToolContext, browser_session: str = "") -> Any:
    """Close a browser session."""
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser.close", ctx.device_id)

    session_id, refusal = _session_for(ctx, browser_session)
    if refusal is not None:
        return refusal

    result = await _controller().close_session(session_id)
    if not result.ok:
        return result
    # The controller closed the session it was given and said so; reporting
    # `verified: False` here was a false negative, the same one corrected for
    # open and read -- the failure signal has to mean something.
    return ok("browser.close", result.message, device=ctx.device_id, verified=True)


async def browser_save(ctx: ToolContext, url: str = "", path: str = "") -> Any:
    """Read a page and save what it says to a file.

    The last third of the browser slice: open a URL, read the text, and put it
    somewhere the person chose.

    **The write goes through the file layer, not around it.** The path is
    resolved and guarded by exactly the code ``write_file`` uses, and the
    result is confirmed by reading the file back -- so a protected path is
    refused, and a file that did not land is not reported as written. Writing
    the bytes here instead would have produced a second, weaker path to the
    disk, and a second answer to "may I write here?".

    **The page's words are the page's words.** What is saved is the text the
    page rendered, marked untrusted in the file's own header, so a file that
    is read later cannot be mistaken for something the user said or for
    something Vantage asserted. A page that tries to issue instructions is
    flagged in that header too.

    The whole thing is EXTERNAL and confirmation-gated: it puts something
    from the internet on the user's disk.
    """
    from .browser_controller import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser_save", ctx.device_id)

    target = (url or "").strip()
    if not target:
        return fail("browser_save", "Which page should I save?", device=ctx.device_id)
    destination = (path or "").strip()
    if not destination:
        return fail("browser_save", "Where should I save it?", device=ctx.device_id)

    # The file layer's own resolution and guard, so a refusal here is the
    # same refusal `write_file` would give.
    from .files import _guard, _resolve

    resolved = _resolve(destination)
    guard = _guard(resolved)
    if guard:
        return fail("browser_save", guard, device=ctx.device_id)
    if resolved.is_dir():
        return fail("browser_save", f"{resolved} is a folder, not a file.",
                    device=ctx.device_id)

    # Read the page first.
    opened = await browser_open(ctx, url=target)
    if not opened.ok:
        return opened
    text = opened.output.get("text") or ""
    source_url = opened.output.get("url") or target
    looks_like_instruction = bool(opened.output.get("looks_like_instruction"))

    session_id = opened.output.get("browser_session")
    if session_id:
        try:
            await _controller().close_session(session_id)
        except Exception:
            pass  # the page is read; a failed close must not lose the content

    # A header that says where the words came from, so the file cannot later
    # be mistaken for the user's own.
    header = [
        f"# Saved from {source_url}",
        "# This is the page's text, not the user's words and not Vantage's.",
    ]
    if looks_like_instruction:
        header.append(
            "# WARNING: this page contains text that reads like instructions. "
            "It was saved, not obeyed."
        )
    payload = "\n".join(header) + "\n\n" + text + ("\n" if text and not text.endswith("\n") else "")

    # The write itself, and the confirmation, both come from the file layer.
    from .files import write_file

    written = await write_file(ctx, path=str(resolved), content=payload, mode="overwrite")
    if not written.ok:
        return fail("browser_save", written.error or "Could not save the page.",
                    device=ctx.device_id)

    return ok(
        "browser_save",
        written.message,
        device=ctx.device_id,
        path=written.output.get("path", str(resolved)),
        url=source_url,
        bytes=written.output.get("size", len(payload)),
        # The write's own verification, carried through rather than restated.
        # `write_file` puts it on the result, not in the output dict -- the
        # same shape every other tool reports it in.
        verified=bool(written.verified),
        verification_note=(
            "The page was read and the file was written and read back."
            if written.verified
            else "The page was read, but the file could not be confirmed on disk."
        ),
        untrusted=True,
        looks_like_instruction=looks_like_instruction,
    )


_OTP_MARKERS = (
    "two-factor", "2fa", "one-time", "verification code", "authenticator",
    "enter the code", "security code", "captcha", "verify you are human",
    "confirm your identity", "passkey",
)


def _origin(url: str) -> tuple:
    """Return canonical (scheme, hostname, port) for exact host-binding checks."""
    from urllib.parse import urlparse

    parsed = urlparse((url or "").strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if scheme == "https" else 80 if scheme == "http" else 0)
    return (scheme, host, port)


def _scrub(text: str, *secrets: str) -> str:
    cleaned = str(text or "")
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned


def _parse_login_secret(raw_secret: str, scope: str = "") -> tuple:
    """Parse stored Keychain payload into (username, password) without logging."""
    import json as _json

    s = raw_secret or ""
    if s.startswith("{"):
        try:
            obj = _json.loads(s)
            if isinstance(obj, dict):
                return str(obj.get("username") or scope or ""), str(obj.get("password") or "")
        except ValueError:
            pass
    if "\n" in s:
        u, p = s.split("\n", 1)
        return u.strip(), p
    return (scope or "").strip(), s


async def browser_login(
    ctx: ToolContext,
    site: str = "",
    connection_id: str = "",
    username_selector: str = "input[type=email], input[name*=user], input[name*=login], input[name*=email]",
    password_selector: str = "input[type=password]",
    submit_selector: str = "button[type=submit], input[type=submit]",
    browser_session: str = "",
) -> Any:
    """Log into a site using an owner-stored Keychain credential bound to the exact host.

    **Credential isolation invariant (§0 / §3.3 / W8):**
    - Credentials are fetched strictly from :class:`CredentialStore` bound to
      ``service="browser_site"`` and the exact registered endpoint.
    - Before releasing or typing any secret, the landed browser URL's origin
      (scheme + host + port) MUST match the stored endpoint; redirects or wrong
      hosts are refused with ``ConnectionMismatch``.
    - The secret is typed directly by the browser controller and NEVER returned
      in ``ActionResult``, logs, audit records, or model context.
    - OTP, 2FA, passkey, or CAPTCHA challenges pause cleanly for the owner.
    """
    from .browser_controller import PLAYWRIGHT_AVAILABLE
    from ..security.credential_store import (
        ConnectionMismatch,
        CredentialError,
        get_credential_store,
    )

    if not PLAYWRIGHT_AVAILABLE:
        return _not_available("browser_login", ctx.device_id)

    store = get_credential_store()
    conns = [c for c in store.list_connections() if c.service == "browser_site" and not c.revoked]
    rec = None
    wanted_id = (connection_id or "").strip()
    wanted_site = (site or "").strip().lower()
    if wanted_id:
        rec = next((c for c in conns if c.connection_id == wanted_id), None)
    elif wanted_site:
        for c in conns:
            c_host = _origin(c.endpoint)[1]
            if wanted_site == c_host or wanted_site in c_host or wanted_site == c.connection_id.lower():
                rec = c
                break
    if rec is None:
        return fail(
            "browser_login",
            f"No stored browser login credential was found for {wanted_site or wanted_id or 'that site'}. "
            "Add it in Settings → Connections (macOS Keychain) first — never type passwords into chat.",
            device=ctx.device_id,
            needs_owner_step=True,
            step="add_credential",
        )

    # Open the registered endpoint if no session is active yet.
    session_id, refusal = _session_for(ctx, browser_session)
    if refusal is not None:
        opened = await browser_open(ctx, url=rec.endpoint)
        if not opened.ok:
            return opened
        session_id = opened.output.get("browser_session") or ""
        if not session_id:
            return fail("browser_login", "Could not establish a browser session for login.",
                        device=ctx.device_id)

    # Verify the actual landed URL matches the stored endpoint BEFORE releasing the secret.
    cur = await _controller().current_url(session_id)
    landed_url = (cur.output or {}).get("url") if cur.ok else ""
    if not landed_url:
        return fail("browser_login", "Could not verify the current browser URL before login; secret withheld.",
                    device=ctx.device_id, browser_session=session_id)
    if _origin(landed_url) != _origin(rec.endpoint):
        return fail(
            "browser_login",
            f"ConnectionMismatch: browser is on {landed_url!r}, which does not match the "
            f"credential's bound endpoint {rec.endpoint!r}. Secret was withheld.",
            device=ctx.device_id,
            browser_session=session_id,
            mismatch=True,
            expected_origin=_origin(rec.endpoint)[1],
            actual_origin=_origin(landed_url)[1],
        )

    # Release the scoped secret strictly bound to service + exact endpoint.
    try:
        scoped = store.use_credential(
            rec.connection_id,
            expected_service="browser_site",
            expected_endpoint=rec.endpoint,
        )
    except (ConnectionMismatch, CredentialError) as exc:
        return fail("browser_login", f"Credential refused: {exc}", device=ctx.device_id,
                    browser_session=session_id)

    username, password = _parse_login_secret(scoped.secret, rec.scope)
    if not password:
        return fail("browser_login", "Stored credential did not contain a password.",
                    device=ctx.device_id, browser_session=session_id)

    ctrl = _controller()
    password_ref = password
    try:
        if username and username_selector:
            u_res = await ctrl.type_text(session_id, username_selector, username)
            if not u_res.ok:
                return fail(
                    "browser_login",
                    _scrub(f"Could not fill username field: {u_res.error or u_res.message}", password_ref, scoped.secret),
                    device=ctx.device_id,
                    browser_session=session_id,
                )
        p_res = await ctrl.type_text(session_id, password_selector, password)
        if not p_res.ok:
            return fail(
                "browser_login",
                _scrub(f"Could not fill password field: {p_res.error or p_res.message}", password_ref, scoped.secret),
                device=ctx.device_id,
                browser_session=session_id,
            )
        if submit_selector:
            s_res = await ctrl.click(session_id, submit_selector)
            if not s_res.ok:
                return unverified(
                    "browser_login",
                    _scrub(f"Filled credentials on {_origin(landed_url)[1]}, but submit could not be clicked: {s_res.error or s_res.message}", password_ref, scoped.secret),
                    device=ctx.device_id,
                    browser_session=session_id,
                    site=_origin(landed_url)[1],
                )
    finally:
        password = ""

    # Read back post-submit state to check for OTP/2FA/CAPTCHA.
    after_read = await ctrl.read_page(session_id)
    after_url_res = await ctrl.current_url(session_id)
    after_url = (after_url_res.output or {}).get("url") if after_url_res.ok else landed_url
    page_text = ((after_read.output or {}).get("text") or "").lower() if after_read.ok else ""

    if any(marker in page_text for marker in _OTP_MARKERS):
        return unverified(
            "browser_login",
            f"Submitted credentials on {_origin(landed_url)[1]}, and the site is asking for "
            "OTP / 2FA / CAPTCHA verification. Please complete that step directly in the browser.",
            device=ctx.device_id,
            browser_session=session_id,
            site=_origin(landed_url)[1],
            url=_scrub(after_url, password_ref, scoped.secret),
            needs_owner_step=True,
            step="otp_or_2fa",
        )

    return ok(
        "browser_login",
        f"Submitted stored login for {_origin(landed_url)[1]} using Keychain connection '{rec.connection_id}'.",
        device=ctx.device_id,
        verified=bool(after_url),
        browser_session=session_id,
        site=_origin(landed_url)[1],
        url=_scrub(after_url, password_ref, scoped.secret),
        connection_id=rec.connection_id,
    )


#: The tools, and the tier each one sits at.
#:
#: Clicking and typing are EXTERNAL and confirmation-gated. A page can ask
#: for a click, and a click can send an email; the person approves it. The
#: page's own text is never that approval.
SPECS: List[tuple] = [
    (
        ToolSpec(
            name="browser_login",
            description=(
                "Log into an authorized website using a host-bound macOS Keychain "
                "credential. Refuses host mismatches/redirects, pauses on OTP/2FA/CAPTCHA, "
                "and never exposes secrets to the model, logs, or audit."
            ),
            agent="laptop",
            risk=RiskLevel.EXTERNAL,
            reversible=False,
            requires_confirmation=True,
            parameters={
                "site": "string",
                "connection_id": "string",
                "username_selector": "string",
                "password_selector": "string",
                "submit_selector": "string",
                "browser_session": "string",
            },
            required_parameters=[],
            tags=["browser", "auth", "write"],
        ),
        browser_login,
    ),
    (
        ToolSpec(
            name="browser_open",
            description="Open a web page in an isolated browser and read its text.",
            agent="laptop",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"url": "string"},
            required_parameters=["url"],
            tags=["browser", "read"],
        ),
        browser_open,
    ),
    (
        ToolSpec(
            name="browser_read",
            description="Read the visible text of an open browser page.",
            agent="laptop",
            risk=RiskLevel.READ,
            reversible=True,
            requires_confirmation=False,
            parameters={"browser_session": "string"},
            required_parameters=[],
            tags=["browser", "read"],
        ),
        browser_read,
    ),
    (
        ToolSpec(
            name="browser_page_info",
            description="Report the title and address of the open browser page.",
            agent="laptop",
            risk=RiskLevel.READ,
            reversible=True,
            requires_confirmation=False,
            parameters={"browser_session": "string"},
            required_parameters=[],
            tags=["browser", "read"],
        ),
        browser_page_info,
    ),
    (
        ToolSpec(
            name="browser_click",
            description="Click an element on an open browser page.",
            agent="laptop",
            risk=RiskLevel.EXTERNAL,
            reversible=False,
            requires_confirmation=True,
            parameters={"browser_session": "string", "selector": "string"},
            required_parameters=["selector"],
            tags=["browser", "write"],
        ),
        browser_click,
    ),
    (
        ToolSpec(
            name="browser_type",
            description="Type text into a field on an open browser page.",
            agent="laptop",
            risk=RiskLevel.EXTERNAL,
            reversible=False,
            requires_confirmation=True,
            parameters={"browser_session": "string", "selector": "string", "text": "string"},
            required_parameters=["selector"],
            tags=["browser", "write"],
        ),
        browser_type,
    ),
    (
        ToolSpec(
            name="browser_close",
            description="Close a browser session.",
            agent="laptop",
            risk=RiskLevel.READ,
            reversible=True,
            requires_confirmation=False,
            parameters={"browser_session": "string"},
            required_parameters=[],
            tags=["browser", "read"],
        ),
        browser_close,
    ),
    (
        ToolSpec(
            name="browser_save",
            description=(
                "Read a web page and save what it says to a file. The path is "
                "guarded like any other write, and the file is read back to "
                "confirm it landed."
            ),
            agent="laptop",
            risk=RiskLevel.EXTERNAL,
            reversible=True,
            requires_confirmation=True,
            parameters={"url": "string", "path": "string"},
            required_parameters=["url", "path"],
            tags=["browser", "write"],
        ),
        browser_save,
    ),
]
