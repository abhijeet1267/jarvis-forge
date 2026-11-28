# Vantage — connecting a device and using it

This guide describes what the software in this repository actually does. Every
step here was exercised during the 2026-11-28 campaign unless it is marked
otherwise. Where something is not implemented, it says so rather than describing
an imagined feature.

---

## 1. On the Mac

### Start Vantage

Open the app. It starts the backend (`127.0.0.1:8765`) and the companion gateway
(`127.0.0.1:8766`) itself, both bound to loopback.

To run the development build instead:

```bash
.venv/bin/python run.py
```

### Check the host is ready

The Devices workspace is the authority. Open **Devices** in the Mac app. The
"This Mac" detail pane shows the backend identity, health, the gateway's address
and port, and the current connection mode.

From a terminal, the same facts:

```bash
curl -s -H "X-JARVIS-Token: $(cat ~/.jarvis-forge/api_token)" \
  http://127.0.0.1:8765/health/identity
```

Both services are loopback-only by default. Nothing on the network can reach
them until LAN mode is turned on, which this build does not do automatically.

### Start pairing

In **Devices → Start Pairing**. The Mac shows:

- the certificate fingerprint (the phone pins exactly this),
- a short-lived pairing code (120 seconds),
- the port.

Both values are copied with the buttons beside them. The code is short-lived on
purpose; press Start Pairing again for a new one. There is no long-lived secret
in what the phone receives.

---

## 2. Connecting an Android device

### Get the companion APK

Build it from this repository:

```bash
./android/build_apk.sh
```

It writes `dist/Vantage-<version>-android-debug.apk` and a manifest naming the
source revision. The package is `com.vantage.companion`.

The build is **debug-signed**. It is not signed for distribution and must not be
published to a store.

### Install it

With the device connected and USB debugging enabled:

```bash
"$ANDROID_HOME/platform-tools/adb" install -r dist/Vantage-*-android-debug.apk
```

`-r` keeps existing app data. To send a device back to a fresh state, clear it
deliberately:

```bash
"$ANDROID_HOME/platform-tools/adb" shell pm clear com.vantage.companion
```

### Pair

1. Open **Vantage** on the phone. An unpaired app shows **"Pair with your
   laptop"**.
2. Enter the laptop address. `127.0.0.1` is correct when the phone reaches the
   Mac through an ADB tunnel; otherwise enter the Mac's address. The port
   defaults to 8766, so `127.0.0.1` is enough.
3. Enter the certificate fingerprint exactly as the Mac shows it. Spaces, colons
   and lowercase are all accepted.
4. Enter the pairing code.
5. Press **Connect**.

The app pins the certificate before sending anything. If the fingerprint is
wrong it refuses the connection rather than trusting the network.

On success the phone shows **"Connected"** with a tool count, and the Mac's
Devices list gains the device.

### Reaching the Mac from a USB device or emulator

The gateway listens on loopback. A device reaches it through ADB's reverse
tunnel, which needs no network exposure:

```bash
"$ANDROID_HOME/platform-tools/adb" reverse tcp:8766 tcp:8766
```

Point the app at `127.0.0.1`. This was the method used for every acceptance run
in this campaign.

---

## 3. Managing a device

In **Devices**, selecting a device shows its trust state, connection state,
session state, last seen, capability preset and recent activity.

**Capability presets.** Choose **Observer**, **Assistant**, **Operator** or
**Custom**. A preview names what the change would newly allow and newly restrict
before it is applied. Applying a preset only ever restricts; it does not grant.
Manual denials survive a preset change.

**End session** signs the device out. **Revoke** removes trust: the device's key
material is destroyed and its live session ends on the next request.

> The revocation behaviour is fixed in this source tree but **not yet in the
> installed app** — see "What is not verified" below.

---

## 4. Using it

From the phone's **Command** screen, in plain language:

- "Open Calculator app" — verified: the Mac launched Calculator and the phone
  showed "Calculator was already open. Calculator is in front."
- "Open TextEdit on my Mac" — verified: TextEdit launched on the Mac.
- "Delete the temporary test file /tmp/example.txt" — a consequential action.
  The phone shows **"Requires approval"** and the action waits for the operator
  on the Mac.

Anything that changes state needs approval, and the approval must come from the
Mac, not from the phone that asked.

---

## 5. What is not verified

Stated plainly, because the difference matters:

- **The installed `/Applications/Vantage.app` runs `4fb3a7a`**, which predates
  the surface-attribution fix, the revocation fix and the no-credential-without-
  a-verified-host fix. Those are in this source tree and in a candidate bundle;
  they are not running. Installing it needs approval of that candidate.
- **Multi-step missions with exact-text readback** were not exercised end to end.
  Application launch from the phone is verified; document creation and readback
  are not.
- **Trusted Wi-Fi / LAN mode** is not enabled or tested. The gateway stays on
  loopback.
- **Physical Android USB** was not tested — the acceptance runs used the emulator
  over an ADB reverse tunnel. The forwarding path is the same, but a physical
  device is unverified.
- **Voice Operator, native streaming continuity, and Mac→Android operations** have
  no campaign evidence from this round.
