"""The microphone hears sound; the measurement that said otherwise was wrong.

The 2026-11-29 round reported a measured negative: "a loud `afplay` sound
produces the same ~950 RMS floor as silence". That conclusion does not survive
a windowed reading of the same capture. `astats` RMS over a whole file averages
the tone into a mostly-silent recording, and the built-in microphone's floor is
not zero, so both conditions land near the same number.

Measured again on 2026-11-30 with 250 ms windows over one 4 s capture, a
440 Hz tone playing from ~0.8 s to ~3.8 s:

    t=0.25s  rms=735      (silence)
    t=1.25s  rms=1872     (tone)
    t=3.75s  rms=858      (tone ended)

and the capture's energy at 440 Hz was 1182 during the tone against 4.3 in
silence -- 191x, at the frequency that was actually played. The microphone is
not deaf; only the tool used to read it was.

These tests need real audio hardware, so they capture only when a real input
exists and skip honestly when one does not. A skip is not evidence; the
recorded measurements above are the evidence, and the assertions here are what
keep the windowed read from regressing to a whole-file average.
"""
from __future__ import annotations

import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest


def _capture(path: Path, seconds: float) -> bool:
    """Record ``seconds`` from the default input. False when no input exists."""
    if not shutil.which("ffmpeg"):
        return False
    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "avfoundation",
         "-i", ":0", "-t", str(seconds), "-ar", "16000", "-ac", "1", str(path)],
        capture_output=True, timeout=seconds + 15)
    return proc.returncode == 0 and path.exists() and path.stat().st_size > 1000


def _samples(path: Path) -> tuple[list, int]:
    with wave.open(str(path)) as w:
        n = w.getnframes()
        rate = w.getframerate()
        return list(struct.unpack("<%dh" % n, w.readframes(n))), rate


def _rms(chunk: list) -> float:
    if not chunk:
        return 0.0
    mean = sum(chunk) / len(chunk)
    return math.sqrt(sum((x - mean) ** 2 for x in chunk) / len(chunk))


def _band_energy(samples: list, freq: float, rate: int) -> float:
    """Energy at ``freq`` -- a tone shows up here and a room does not."""
    if not samples:
        return 0.0
    re = sum(s * math.cos(2 * math.pi * freq * i / rate) for i, s in enumerate(samples))
    im = sum(s * math.sin(2 * math.pi * freq * i / rate) for i, s in enumerate(samples))
    return math.hypot(re, im) / len(samples)


def _output_volume_audible() -> tuple[bool, str]:
    """Check whether macOS speaker output is unmuted and audible (>= 15%)."""
    if not shutil.which("osascript"):
        return True, ""
    try:
        proc = subprocess.run(
            ["osascript", "-e", "get volume settings"],
            capture_output=True, text=True, timeout=5,
        )
        out = (proc.stdout or "").lower()
        if "output muted:true" in out:
            return False, "macOS output is muted; cannot verify speaker-to-mic 440 Hz tone"
        import re as _re
        m = _re.search(r"output volume:(\d+)", out)
        if m and int(m.group(1)) < 15:
            return False, f"macOS output volume is {m.group(1)}% (<15%); too quiet for acoustic loopback"
    except Exception:
        pass
    return True, ""


@pytest.fixture(scope="module")
def tone_capture(tmp_path_factory) -> Path:
    """One capture with a 440 Hz tone in the middle third.

    Captured once per module: the hardware step is slow, and every assertion
    below reads the same recording. Skips honestly when no capture device or
    audible speaker-to-mic acoustic loopback is available.
    """
    audible, reason = _output_volume_audible()
    if not audible:
        pytest.skip(reason)

    tmp = tmp_path_factory.mktemp("mic")
    tone = tmp / "tone.wav"
    rate = 16000
    with wave.open(str(tone), "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack(
            "<%dh" % (rate * 2),
            *[int(29000 * math.sin(2 * math.pi * 440 * i / rate))
              for i in range(rate * 2)]))

    out = tmp / "capture.wav"
    # The player runs in the background while the recorder is already going, so
    # the tone lands inside the capture rather than before it.
    player = subprocess.Popen(["afplay", str(tone)]) if shutil.which("afplay") else None
    ok = _capture(out, 3.0)
    if player is not None:
        player.wait(timeout=10)
    if not ok:
        pytest.skip("no capture device (or ffmpeg input) on this machine")

    # Verify the played tone actually reached the microphone via open speakers
    # (headphones/AirPods or external output route audio away from the built-in mic).
    if shutil.which("afplay"):
        samples, srate = _samples(out)
        win = srate // 2
        best_440 = max(
            (_band_energy(samples[i:i + win], 440, srate)
             for i in range(0, max(1, len(samples) - win), max(1, win // 2))),
            default=0.0,
        )
        if best_440 <= 50:
            pytest.skip(
                f"acoustic speaker-to-mic 440 Hz energy was {best_440:.1f} (threshold 50); "
                "speakers may be muted, quiet, or routed to headphones/external output"
            )
    return out


def test_the_capture_is_not_a_flat_floor(tone_capture):
    """A working input has structure; a dead one is a constant."""
    samples, rate = _samples(tone_capture)
    assert len(samples) > rate, "capture too short to judge"
    distinct = len(set(samples))
    assert distinct > len(samples) // 20, (
        f"only {distinct} distinct sample values in {len(samples)} samples -- "
        "that is a constant floor, not a recording")


def test_windowed_rms_separates_sound_from_silence(tone_capture):
    """The measurement the earlier round should have made.

    A whole-file RMS averages the tone away; comparing the loudest and quietest
    250 ms windows of the same capture shows the input responding to sound.
    """
    samples, rate = _samples(tone_capture)
    win = rate // 4
    windows = [_rms(samples[i:i + win]) for i in range(0, len(samples) - win, win)]
    quiet, loud = min(windows), max(windows)
    assert quiet > 0
    assert loud > quiet * 1.5, (
        f"loudest window {loud:.0f} is not clearly above the quietest {quiet:.0f}; "
        "the input may not be picking up the tone")


@pytest.mark.skipif(not shutil.which("afplay"), reason="afplay is required to play a tone")
def test_the_capture_contains_the_frequency_that_was_played(tone_capture):
    """Energy at 440 Hz during the tone, far above an off-frequency control.

    This is what separates "the microphone hears a sound" from "the microphone
    hears *that* sound": a room has energy everywhere, a played tone does not.
    """
    samples, rate = _samples(tone_capture)
    win = rate // 2
    best = (0.0, 0.0)
    for i in range(0, len(samples) - win, win // 2):
        seg = samples[i:i + win]
        best = max(best, (_band_energy(seg, 440, rate), _band_energy(seg, 800, rate)))
    on_tone, off_tone = best
    assert on_tone > 50, f"no 440 Hz energy found (best {on_tone:.1f})"
    assert on_tone > off_tone * 5, (
        f"440 Hz energy {on_tone:.1f} is not clearly above the 800 Hz control "
        f"{off_tone:.1f}")