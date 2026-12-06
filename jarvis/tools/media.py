"""Music, media, volume, and AI Studio image generation tools (§3.1 + AI Studio).

All macOS AppleScript calls pass user-supplied values as ``argv`` arguments
(``osascript -e <script> -- <arg>``) — never string-interpolated into script
source and never via ``shell=True``. Playback state is read back after each
action so verification reflects observed state rather than "the call returned".
"""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.models import RiskLevel, ToolSpec
from ..logging_setup import get_logger
from .base import ToolContext, fail, ok, run_command, unverified

log = get_logger("tools.media")

_ALLOWED_PLAYERS = {"music": "Music", "apple music": "Music", "spotify": "Spotify"}

# Static AppleScript snippets — user query is ALWAYS passed via argv (item 1 of argv),
# never interpolated into script text.
_SCRIPT_PLAY_GENERIC = """on run argv
    set appName to item 1 of argv
    tell application appName
        activate
        play
        delay 0.2
        set st to (player state as string)
        set trk to ""
        set art to ""
        try
            set trk to (name of current track as string)
            set art to (artist of current track as string)
        end try
        return st & "||" & trk & "||" & art
    end tell
end run"""

_SCRIPT_PLAY_MUSIC_QUERY = """on run argv
    set q to item 1 of argv
    tell application "Music"
        activate
        set foundTracks to (every track of library playlist 1 whose name contains q or artist contains q)
        if (count of foundTracks) > 0 then
            play (item 1 of foundTracks)
        else
            play
        end if
        delay 0.2
        set st to (player state as string)
        set trk to ""
        set art to ""
        try
            set trk to (name of current track as string)
            set art to (artist of current track as string)
        end try
        return st & "||" & trk & "||" & art
    end tell
end run"""

_SCRIPT_PLAY_SPOTIFY_URI = """on run argv
    set q to item 1 of argv
    tell application "Spotify"
        activate
        if q starts with "spotify:" then
            play track q
        else
            play
        end if
        delay 0.2
        set st to (player state as string)
        set trk to ""
        set art to ""
        try
            set trk to (name of current track as string)
            set art to (artist of current track as string)
        end try
        return st & "||" & trk & "||" & art
    end tell
end run"""

_SCRIPT_CONTROL = """on run argv
    set appName to item 1 of argv
    set verb to item 2 of argv
    tell application appName
        if verb is "pause" then
            pause
        else if verb is "next" then
            next track
        else if verb is "previous" then
            previous track
        end if
        delay 0.15
        set st to (player state as string)
        set trk to ""
        set art to ""
        try
            set trk to (name of current track as string)
            set art to (artist of current track as string)
        end try
        return st & "||" & trk & "||" & art
    end tell
end run"""

_SCRIPT_NOW_PLAYING = """on run argv
    set appName to item 1 of argv
    tell application appName
        if it is not running then
            return "stopped||||"
        end if
        set st to (player state as string)
        set trk to ""
        set art to ""
        try
            set trk to (name of current track as string)
            set art to (artist of current track as string)
        end try
        return st & "||" & trk & "||" & art
    end tell
end run"""

_SCRIPT_SET_VOLUME = """on run argv
    set lvl to (item 1 of argv) as integer
    set volume output volume lvl
    return (output volume of (get volume settings)) as string
end run"""


def _resolve_player(player: str) -> str:
    key = (player or "music").strip().lower()
    return _ALLOWED_PLAYERS.get(key, "Music")


def _parse_playback(raw: str) -> Dict[str, str]:
    parts = (raw or "").strip().split("||")
    state = parts[0].strip().lower() if len(parts) > 0 else ""
    track = parts[1].strip() if len(parts) > 1 else ""
    artist = parts[2].strip() if len(parts) > 2 else ""
    return {"state": state, "track": track, "artist": artist}


async def music_play(ctx: ToolContext, query: str = "", player: str = "music") -> Any:
    """Start playback (optionally searching for a track/artist) and verify state."""
    import sys
    if sys.platform != "darwin":
        return fail("music_play", "Music control is currently supported on macOS.", device=ctx.device_id)
    app_name = _resolve_player(player)
    q = (query or "").strip()
    if q and app_name == "Music":
        argv = ["osascript", "-e", _SCRIPT_PLAY_MUSIC_QUERY, "--", q]
    elif q and app_name == "Spotify":
        argv = ["osascript", "-e", _SCRIPT_PLAY_SPOTIFY_URI, "--", q]
    else:
        argv = ["osascript", "-e", _SCRIPT_PLAY_GENERIC, "--", app_name]

    code, out, err = await run_command(argv, timeout=10.0)
    if code != 0:
        return fail("music_play", f"{app_name} could not start playback: {(err or out).strip()}",
                    device=ctx.device_id, player=app_name, query=q)

    info = _parse_playback(out)
    playing = info["state"] == "playing"
    desc = f"{info['track']} by {info['artist']}" if info["track"] and info["artist"] else (info["track"] or q or app_name)
    if playing:
        return ok("music_play", f"Playing {desc} in {app_name}.", device=ctx.device_id,
                  verified=True, player=app_name, **info)
    return unverified("music_play", f"Asked {app_name} to play, but observed player state is {info['state'] or 'unknown'}.",
                      device=ctx.device_id, player=app_name, **info)


async def music_pause(ctx: ToolContext, player: str = "music") -> Any:
    """Pause playback and verify paused/stopped state."""
    import sys
    if sys.platform != "darwin":
        return fail("music_pause", "Music control is currently supported on macOS.", device=ctx.device_id)
    app_name = _resolve_player(player)
    code, out, err = await run_command(["osascript", "-e", _SCRIPT_CONTROL, "--", app_name, "pause"], timeout=8.0)
    if code != 0:
        return fail("music_pause", f"Could not pause {app_name}: {(err or out).strip()}", device=ctx.device_id)
    info = _parse_playback(out)
    paused = info["state"] in ("paused", "stopped")
    if paused:
        return ok("music_pause", f"Paused {app_name}.", device=ctx.device_id, verified=True, player=app_name, **info)
    return unverified("music_pause", f"Sent pause to {app_name}, observed state: {info['state'] or 'unknown'}.",
                      device=ctx.device_id, player=app_name, **info)


async def music_next(ctx: ToolContext, player: str = "music") -> Any:
    """Skip to the next track and read back the active track."""
    import sys
    if sys.platform != "darwin":
        return fail("music_next", "Music control is currently supported on macOS.", device=ctx.device_id)
    app_name = _resolve_player(player)
    code, out, err = await run_command(["osascript", "-e", _SCRIPT_CONTROL, "--", app_name, "next"], timeout=8.0)
    if code != 0:
        return fail("music_next", f"Could not skip track in {app_name}: {(err or out).strip()}", device=ctx.device_id)
    info = _parse_playback(out)
    label = f"{info['track']} by {info['artist']}" if info["track"] and info["artist"] else (info["track"] or "next track")
    return ok("music_next", f"Skipped to {label} in {app_name}.", device=ctx.device_id,
              verified=bool(info["state"]), player=app_name, **info)


async def music_previous(ctx: ToolContext, player: str = "music") -> Any:
    """Go to the previous track and read back the active track."""
    import sys
    if sys.platform != "darwin":
        return fail("music_previous", "Music control is currently supported on macOS.", device=ctx.device_id)
    app_name = _resolve_player(player)
    code, out, err = await run_command(["osascript", "-e", _SCRIPT_CONTROL, "--", app_name, "previous"], timeout=8.0)
    if code != 0:
        return fail("music_previous", f"Could not go to previous track in {app_name}: {(err or out).strip()}", device=ctx.device_id)
    info = _parse_playback(out)
    label = f"{info['track']} by {info['artist']}" if info["track"] and info["artist"] else (info["track"] or "previous track")
    return ok("music_previous", f"Switched to {label} in {app_name}.", device=ctx.device_id,
              verified=bool(info["state"]), player=app_name, **info)


async def music_now_playing(ctx: ToolContext, player: str = "music") -> Any:
    """Read back the current playback state and track metadata."""
    import sys
    if sys.platform != "darwin":
        return fail("music_now_playing", "Music control is currently supported on macOS.", device=ctx.device_id)
    app_name = _resolve_player(player)
    code, out, err = await run_command(["osascript", "-e", _SCRIPT_NOW_PLAYING, "--", app_name], timeout=8.0)
    if code != 0:
        return fail("music_now_playing", f"Could not read {app_name}: {(err or out).strip()}", device=ctx.device_id)
    info = _parse_playback(out)
    if info["state"] == "playing" and info["track"]:
        msg = f"Now playing: {info['track']}" + (f" by {info['artist']}" if info["artist"] else "") + f" in {app_name}."
    else:
        msg = f"{app_name} is currently {info['state'] or 'stopped'}."
    return ok("music_now_playing", msg, device=ctx.device_id, verified=True, player=app_name, **info)


async def set_volume(ctx: ToolContext, level: int = 50) -> Any:
    """Set macOS output volume (0-100) and verify by reading back the setting."""
    import sys
    if sys.platform != "darwin":
        return fail("set_volume", "Volume control is currently supported on macOS.", device=ctx.device_id)
    try:
        clamped = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return fail("set_volume", f"Invalid volume level: {level!r}", device=ctx.device_id)

    code, out, err = await run_command(["osascript", "-e", _SCRIPT_SET_VOLUME, "--", str(clamped)], timeout=8.0)
    if code != 0:
        return fail("set_volume", f"Could not set volume: {(err or out).strip()}", device=ctx.device_id)
    observed_raw = (out or "").strip()
    try:
        observed = int(observed_raw)
    except ValueError:
        return unverified("set_volume", f"Requested volume {clamped}%, but could not read back the current level.",
                          device=ctx.device_id, requested=clamped)
    verified = abs(observed - clamped) <= 2
    return ok("set_volume", f"Volume set to {observed}%.", device=ctx.device_id,
              verified=verified, requested=clamped, observed=observed)


_IMAGE_MAGIC = (
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"\xff\xd8\xff",        # JPEG
    b"RIFF",                # WEBP container
)


def _is_valid_image_bytes(data: bytes) -> bool:
    return bool(data) and any(data.startswith(sig) for sig in _IMAGE_MAGIC)


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "image").strip().lower()).strip("_")
    return (cleaned or "image")[:48]


async def create_image(ctx: ToolContext, prompt: str = "", size: str = "1024x1024",
                       provider: str = "ai_studio") -> Any:
    """Generate an image via AI Studio (preferred when connected) or configured image provider.

    Respects the credential boundary: uses only the owner's stored AI Studio
    connection/credential via ``AiStudioClient`` (never invents a credential).
    Verifies the saved image file on disk before reporting success.
    """
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return fail("create_image", "Describe what image you want me to create.", device=ctx.device_id)

    from ..config import get_settings
    from .files import _guard, _resolve
    out_dir = Path(get_settings().home) / "artifacts" / "images"
    out_dir.mkdir(parents=True, exist_ok=True)
    target_path = _resolve(str(out_dir / f"{_slug(clean_prompt)}.png"))
    guard_err = _guard(target_path)
    if guard_err:
        return fail("create_image", guard_err, device=ctx.device_id)

    ai_studio_error = ""
    # 1. Try AI Studio when requested/default and configured with an owner credential
    if (provider or "ai_studio").strip().lower() in ("ai_studio", "aistudio", "auto", ""):
        try:
            from ..interop.ai_studio import AiStudioClient
            from ..security.credential_store import get_credential_store

            store = get_credential_store()
            ai_conns = [c for c in store.list_connections() if c.service == "ai_studio" and not c.revoked]
            if ai_conns:
                rec = ai_conns[0]
                scoped = store.use_credential(
                    rec.connection_id,
                    expected_service="ai_studio",
                    expected_endpoint=rec.endpoint,
                )
                client = AiStudioClient(base_url=rec.endpoint, credential=scoped.secret)
                res = client.generate_image(clean_prompt, size=size)
                if res.ok and res.image_bytes:
                    if not _is_valid_image_bytes(res.image_bytes):
                        return fail(
                            "create_image",
                            "AI Studio returned bytes without a valid PNG/JPEG/WEBP header; refused to write.",
                            device=ctx.device_id,
                        )
                    target_path.write_bytes(res.image_bytes)
                    if target_path.exists() and target_path.stat().st_size > 0:
                        return ok(
                            "create_image",
                            f"Created image for '{clean_prompt}' using AI Studio: {target_path}",
                            device=ctx.device_id,
                            verified=True,
                            path=str(target_path),
                            bytes=target_path.stat().st_size,
                            provider="ai_studio",
                            model=res.model_id,
                            prompt=clean_prompt,
                        )
                ai_studio_error = res.detail or f"AI Studio returned {res.status.value}"
            else:
                ai_studio_error = "no authenticated AI Studio connection is stored"
        except Exception as exc:
            ai_studio_error = str(exc)

    # 2. Fall back to configured capability-routing image_generation provider if available
    try:
        from ..gateway import media as gw_media, routing as gw_routing

        routed = gw_routing.route(
            "image_generation",
            lambda adapter: adapter.generate(gw_media.ImageRequest(prompt=clean_prompt, size=size)),
            allow_fallback=True,
        )
        if routed.ok and routed.result is not None:
            raw_b64 = getattr(routed.result, "b64_json", "") or (
                routed.result.as_dict().get("b64_json", "") if hasattr(routed.result, "as_dict") else ""
            )
            raw_bytes = getattr(routed.result, "data", None) or (
                base64.b64decode(raw_b64) if raw_b64 else None
            )
            if raw_bytes:
                target_path.write_bytes(raw_bytes)
                if target_path.exists() and target_path.stat().st_size > 0:
                    return ok(
                        "create_image",
                        f"Created image for '{clean_prompt}': {target_path}",
                        device=ctx.device_id,
                        verified=True,
                        path=str(target_path),
                        bytes=target_path.stat().st_size,
                        provider=getattr(routed, "provider_id", "image_generation"),
                        prompt=clean_prompt,
                    )
    except Exception:
        pass

    reason = ai_studio_error or "no authenticated AI Studio or image generation provider is configured"
    return fail(
        "create_image",
        f"I could not generate the image yet ({reason}). Connect AI Studio with your credential in Settings → Interop (or configure an Image provider), then ask again.",
        device=ctx.device_id,
        blocked_external=True,
        prompt=clean_prompt,
    )


SPECS: List[tuple] = [
    (
        ToolSpec(
            name="music_play",
            description="Play music or a specific track/artist in Apple Music or Spotify, verified by playback readback.",
            agent="laptop",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"query": "string", "player": "string"},
            required_parameters=[],
            tags=["media", "music"],
        ),
        music_play,
    ),
    (
        ToolSpec(
            name="music_pause",
            description="Pause music playback in Apple Music or Spotify and verify paused state.",
            agent="laptop",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"player": "string"},
            required_parameters=[],
            tags=["media", "music"],
        ),
        music_pause,
    ),
    (
        ToolSpec(
            name="music_next",
            description="Skip to the next track in Apple Music or Spotify.",
            agent="laptop",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"player": "string"},
            required_parameters=[],
            tags=["media", "music"],
        ),
        music_next,
    ),
    (
        ToolSpec(
            name="music_previous",
            description="Return to the previous track in Apple Music or Spotify.",
            agent="laptop",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"player": "string"},
            required_parameters=[],
            tags=["media", "music"],
        ),
        music_previous,
    ),
    (
        ToolSpec(
            name="music_now_playing",
            description="Read the currently playing track and playback state.",
            agent="laptop",
            risk=RiskLevel.READ,
            reversible=True,
            requires_confirmation=False,
            parameters={"player": "string"},
            required_parameters=[],
            tags=["media", "music"],
        ),
        music_now_playing,
    ),
    (
        ToolSpec(
            name="set_volume",
            description="Set macOS output volume (0-100) and verify by reading back the volume setting.",
            agent="laptop",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"level": "integer"},
            required_parameters=["level"],
            tags=["media", "system"],
        ),
        set_volume,
    ),
    (
        ToolSpec(
            name="create_image",
            description="Generate an image using AI Studio (or configured image provider) and save the verified file.",
            agent="design",
            risk=RiskLevel.LOW,
            reversible=True,
            requires_confirmation=False,
            parameters={"prompt": "string", "size": "string", "provider": "string"},
            required_parameters=["prompt"],
            tags=["design", "image", "ai_studio"],
        ),
        create_image,
    ),
]
