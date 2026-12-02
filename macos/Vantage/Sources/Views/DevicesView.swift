import SwiftUI

/// The Devices workspace: this Mac, the devices that may reach it, and what
/// each one is allowed to do.
///
/// The screen this replaced was a single scrolling list with one working
/// button (Revoke). It could not answer the questions a person actually has --
/// is the gateway reachable, which device is connected right now, what did that
/// device just do, what is it permitted to do -- and several controls it showed
/// led nowhere. This is a master-detail workspace where every control is backed
/// by a route, and anything that cannot be done is said in words rather than
/// offered as a dead button.
struct DevicesView: View {

    @State private var devices: [APIModels.Device] = []
    @State private var pendingPairings: [APIModels.PairingRequest] = []
    @State private var companion: APIModels.CompanionStatus?
    @State private var identity: APIModels.BackendIdentityResponse?
    @State private var isLoading = true
    @State private var errorMessage: String?

    /// The selected row: ``hostSelection`` for this Mac, otherwise a device id
    /// (never a Device value — a row that is revoked or disappears must not
    /// leave the detail pane showing a stale copy of it).
    ///
    /// Not `String?`. `row(id:)` takes an optional and passes it to `.tag(_:)`,
    /// which makes the tag `Optional<String>` — and SwiftUI documents that a
    /// row whose tag is `Optional.none` is *not selectable at all*. Tagging This
    /// Mac with `nil` therefore made the only page that can start a pairing
    /// unreachable once any device had been opened. Verified by clicking the row
    /// and reading the outline's selected row back: it never moved.
    ///
    /// Making the row type non-optional removes `Optional.none` from the system
    /// entirely, so no row can be unselectable by accident.
    @State private var selection: String = Self.hostSelection

    /// Tag for the Mac's own row. Not a device id: real ids look like
    /// `phone_c6ea4582` or `EMU-EG34`, so this cannot collide.
    private static let hostSelection = "\u{0}this-mac"

    private let api = APIClient.shared

    var body: some View {
        HSplitView {
            sidebar
                .frame(minWidth: 300, idealWidth: 340, maxWidth: 420)
            detail
                .frame(minWidth: 380, maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(V.background)
        .task { await load() }
        // Devices report themselves over the gateway, so "is it connected" is a
        // fact that changes without this screen being touched.
        .onReceive(Timer.publish(every: 10, on: .main, in: .common).autoconnect()) { _ in
            Task { await refreshQuietly() }
        }
    }

    // MARK: - Sidebar

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: V.Space.xs) {
                Text("Devices")
                    .font(V.Font.pageTitle)
                    .foregroundStyle(V.text)
                Text("Paired phones and computers, and what they may do.")
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, V.Space.m)
            .padding(.top, V.Space.l)
            .padding(.bottom, V.Space.m)

            if let errorMessage {
                Text(errorMessage)
                    .font(V.Font.caption)
                    .foregroundStyle(V.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, V.Space.m)
                    .padding(.bottom, V.Space.s)
            }

            List(selection: $selection) {
                Section {
                    row(id: Self.hostSelection,
                        title: "This Mac",
                        subtitle: hostSubtitle,
                        symbol: "desktopcomputer",
                        pill: companionPill)
                }
                Section("Paired Devices") {
                    ForEach(devices.filter { $0.is_host != true }) { device in
                        row(id: device.device_id,
                            title: device.displayName,
                            subtitle: device.deviceType,
                            symbol: icon(for: device),
                            pill: devicePill(device))
                    }
                }
                if !pendingPairings.isEmpty {
                    Section("Waiting for Approval") {
                        ForEach(pendingPairings) { request in
                            // A pending request is not a device yet, so it does
                            // not get a selection: it has two decisions and no
                            // detail page.
                            HStack(spacing: V.Space.s) {
                                Image(systemName: "hourglass")
                                    .foregroundStyle(V.warning)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(request.device_name ?? "Unknown device")
                                        .font(V.Font.body)
                                    Text("Wants to pair")
                                        .font(V.Font.caption)
                                        .foregroundStyle(V.textSecondary)
                                }
                                Spacer()
                            }
                        }
                    }
                }
            }
            .listStyle(.sidebar)

            HStack {
                Button {
                    Task { await load() }
                } label: {
                    Label("Refresh", systemImage: "arrow.clockwise")
                }
                .buttonStyle(VQuietButtonStyle())
                .disabled(isLoading)
                Spacer()
            }
            .padding(V.Space.m)
        }
    }

    /// One selectable row. The pill is the *live* state, and the words beside it
    /// say the same thing, so a device that was paired last week but is not
    /// connected right now never reads as connected.
    private func row(id: String, title: String, subtitle: String,
                     symbol: String, pill: (StatusKind, String)) -> some View {
        HStack(spacing: V.Space.s) {
            Image(systemName: symbol)
                .foregroundStyle(V.accent)
                .frame(width: 20)
            VStack(alignment: .leading, spacing: 1) {
                Text(title)
                    .font(V.Font.body)
                    .lineLimit(1)
                Text(subtitle)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .lineLimit(1)
            }
            Spacer(minLength: V.Space.s)
            StatusPill(kind: pill.0, text: pill.1)
        }
        .tag(id)
    }

    // MARK: - Detail

    @ViewBuilder
    private var detail: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                if selection != Self.hostSelection,
                   let device = devices.first(where: { $0.device_id == selection }) {
                    DeviceDetail(device: device,
                                 companion: companion,
                                 onChanged: { Task { await load() } })
                } else {
                    ThisMacDetail(companion: companion,
                                  identity: identity,
                                  devices: devices,
                                  pendingPairings: pendingPairings,
                                  onChanged: { Task { await load() } })
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.l)
            .frame(maxWidth: 720, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .center)
        }
    }

    // MARK: - State mapping

    private var hostSubtitle: String {
        identity?.identity?.app_version.map { "Vantage \($0)" } ?? "This computer"
    }

    private var companionPill: (StatusKind, String) {
        guard let companion else { return (.setup, "Unknown") }
        return companion.running ? (.connected, "Running") : (.idle, "Stopped")
    }

    /// A device's state for the list row, from the facts that decide it:
    /// trust (revoked / pending), then whether there is evidence it is
    /// reachable *now*.
    ///
    /// The green pill used to come from `online`, which the gateway sets at
    /// pairing and never clears — so a phone that paired days ago and had not
    /// been heard from since still showed "Connected". A row may only read
    /// Connected when the server has recent evidence (its evidence-derived
    /// `connection`), never merely because pairing once set a flag.
    private func devicePill(_ device: APIModels.Device) -> (StatusKind, String) {
        if device.auth_state == "revoked" { return (.error, "Revoked") }
        if device.auth_state == "pending" { return (.pending, "Pending") }
        if device.reachability == "connected" { return (.connected, "Connected") }
        if device.auth_state == "paired" { return (.idle, "Paired") }
        return (.idle, "Unpaired")
    }

    private func icon(for device: APIModels.Device) -> String {
        switch device.deviceType.lowercased() {
        case "phone", "android", "ios": return "iphone"
        case "watch", "smartwatch": return "applewatch"
        case "car", "vehicle": return "car.fill"
        case "home", "home_hub": return "house.fill"
        case "tablet": return "ipad"
        case "computer", "macos", "desktop": return "desktopcomputer"
        default: return "laptopcomputer"
        }
    }

    // MARK: - Loading

    private func load() async {
        isLoading = true
        await read()
        isLoading = false
    }

    /// The timer path: no spinner, and a transient failure does not replace the
    /// screen with an error. A list that flickers into an error banner every ten
    /// seconds because one poll timed out is worse than one that waits for the
    /// next tick.
    private func refreshQuietly() async {
        await read()
    }

    private func read() async {
        do {
            async let devs: [APIModels.Device] = api.get("/devices")
            async let pairings: [APIModels.PairingRequest] = api.get("/devices/pair/pending")
            let (d, p) = try await (devs, pairings)
            devices = d
            pendingPairings = p
            errorMessage = nil
        } catch {
            if errorMessage == nil { errorMessage = error.localizedDescription }
        }
        // Separate facts from the device list: the list can be read while the
        // gateway is down, and both halves of "This Mac" can fail on their own
        // without making the device rows disappear.
        companion = try? await api.companionStatus()
        identity = try? await api.backendIdentity()
    }
}

// MARK: - This Mac

/// The host's own detail page: what is running, how it can be reached, and the
/// one action that starts a pairing.
private struct ThisMacDetail: View {
    let companion: APIModels.CompanionStatus?
    let identity: APIModels.BackendIdentityResponse?
    let devices: [APIModels.Device]
    let pendingPairings: [APIModels.PairingRequest]
    let onChanged: () -> Void

    @State private var pairing: APIModels.PairingCode?
    /// Set when the connection details were copied, so the button can confirm
    /// it did something. Reset when a new code is minted.
    @State private var copiedDetails = false
    /// When this code was minted, so the panel can stop presenting it as live.
    /// The backend rejects an expired code (403), but the UI kept showing a dead
    /// code beside "expires in 120s" forever — measured on 2026-11-28: a code
    /// minted at 00:27 still read "expires in 120s" at 00:31 and was refused by
    /// `/companion/pairing-redeem`. The phrase was the static TTL constant, with
    /// nothing counting down.
    @State private var mintedAt: Date?
    /// Ticks once a second only while a code is on screen, which is what makes
    /// the countdown move and the expiry notice appear on its own.
    @State private var now = Date()
    @State private var isMinting = false
    @State private var errorMessage: String?
    @State private var showSetup = false

    private let api = APIClient.shared

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            PageHeader(title: "This Mac",
                       subtitle: "The computer devices connect to.")

            SectionHeader("Gateway")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    HStack(spacing: V.Space.s) {
                        Text("Companion gateway").font(V.Font.cardTitle)
                        Spacer()
                        if let companion {
                            StatusPill(kind: companion.running ? .connected : .idle,
                                       text: companion.running ? "Running" : "Stopped")
                        } else {
                            StatusPill(kind: .setup, text: "Unknown")
                        }
                    }
                    if let companion {
                        labelled("Listening on", companion.bindDescription)
                        Text(companion.lan_mode
                             ? "LAN mode is on: devices on your network can reach this gateway."
                             : "LAN mode is off: only this Mac, or a device on a USB/emulator transport, can reach it.")
                            .font(V.Font.caption)
                            .foregroundStyle(companion.lan_mode ? V.warning : V.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        Text("The gateway state could not be read.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("This Computer")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    if let id = identity?.identity {
                        labelled("Service", id.service)
                        labelled("Version", id.app_version ?? "—")
                        if let rev = id.revision, !rev.isEmpty {
                            labelled("Revision", rev)
                        }
                        if let pid = id.pid {
                            labelled("Backend process", String(pid))
                        }
                        if let root = id.source_root, !root.isEmpty {
                            labelled("Running from", root)
                        }
                        if let profile = id.profile, !profile.isEmpty {
                            labelled("Profile", profile)
                        }
                        if let code = identity?.code, code.stale == true {
                            Text(code.note ?? "The running code is older than its source.")
                                .font(V.Font.caption)
                                .foregroundStyle(V.warning)
                        }
                    } else {
                        Text("The backend's identity could not be read.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Add a Device")
            Card {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    Text("Pairing is started here, on this Mac. A device cannot begin pairing on its own — it can only ask, and you decide.")
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(spacing: V.Space.s) {
                        Button(isMinting ? "Generating…" : "Start Pairing") {
                            Task { await mintPairingCode() }
                        }
                        .buttonStyle(VPrimaryButtonStyle())
                        .disabled(isMinting || companion?.running != true)
                        .help(companion?.running == true
                              ? "Create a single-use code to enter on the device"
                              : "The gateway must be running first")

                        Button("Setup Guide") { showSetup = true }
                            .buttonStyle(VSecondaryButtonStyle())

                        Spacer()
                    }

                    if let errorMessage {
                        Text(errorMessage)
                            .font(V.Font.caption)
                            .foregroundStyle(V.danger)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    if let pairing {
                        Divider().padding(.vertical, V.Space.xs)
                        if isExpired(pairing) {
                            // A dead code must not look redeemable. The backend
                            // already refuses it, so the only honest thing to
                            // show is that this one is spent and how to get a
                            // fresh one.
                            VStack(alignment: .leading, spacing: V.Space.xs) {
                                Text(pairing.code)
                                    .font(.system(size: 22, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(V.textSecondary)
                                    .strikethrough()
                                    .textSelection(.enabled)
                                Text("This code expired. It can no longer pair a device — start pairing again for a fresh one.")
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.warning)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        } else {
                        VStack(alignment: .leading, spacing: V.Space.xs) {
                            Text("Pairing code").font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                            Text(pairing.code)
                                .font(.system(size: 22, weight: .semibold, design: .monospaced))
                                .textSelection(.enabled)
                            Text("Single use · expires in \(secondsRemaining(pairing))s. If it expires, start pairing again.")
                                .font(V.Font.caption)
                                .foregroundStyle(V.warning)
                            labelled("Certificate fingerprint",
                                     pairing.certificate_fingerprint,
                                     mono: true)
                            // `\(pairing.companion_port)` is an Int, and
                            // interpolating an Int into Text groups the digits
                            // for the current locale: the panel read
                            // "127.0.0.1:8,766", which is not a port anyone
                            // can type. A port is an identifier, not a
                            // quantity, so it is converted as one.
                            //
                            // The address has to be one the phone can dial.
                            // With LAN mode off the gateway listens only on
                            // loopback, so 127.0.0.1 is literally right; with
                            // it on, 127.0.0.1 names the *phone's* own loopback
                            // and reaches nothing. Phones reached through a USB
                            // transport (`adb reverse tcp:8766 tcp:8766`) still
                            // use 127.0.0.1 even in LAN mode.
                            Text(pairingAddressNote(pairing))
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)

                            HStack(spacing: V.Space.s) {
                                Button(copiedDetails ? "Copied" : "Copy connection details") {
                                    copyConnectionDetails(pairing)
                                }
                                .buttonStyle(VSecondaryButtonStyle())
                                .help("Copy the address, fingerprint and code as one block")
                                Spacer()
                            }
                            .padding(.top, V.Space.xs)
                        }
                        }
                    }
                }
                .padding(V.Space.m)
            }

            if !pendingPairings.isEmpty {
                SectionHeader("Waiting for Your Approval")
                Card {
                    VStack(alignment: .leading, spacing: V.Space.s) {
                        Text("These devices asked to pair. Nothing is granted until you approve one.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                        ForEach(pendingPairings) { request in
                            HStack(spacing: V.Space.s) {
                                Image(systemName: "iphone.gen3").foregroundStyle(V.warning)
                                Text(request.device_name ?? request.pairing_id)
                                    .font(V.Font.body)
                                Spacer()
                                Button("Deny") { Task { await decide(request.pairing_id, approved: false) } }
                                    .buttonStyle(VQuietButtonStyle(tint: V.textSecondary))
                                Button("Approve") { Task { await decide(request.pairing_id, approved: true) } }
                                    .buttonStyle(VQuietButtonStyle())
                            }
                        }
                    }
                    .padding(V.Space.m)
                }
            }
        }
        .sheet(isPresented: $showSetup) {
            SetupGuideSheet(onChanged: onChanged, companion: companion)
        }
        // Tick once a second while a code is on screen, so the countdown moves
        // and the expiry notice appears without the user touching anything.
        .task(id: mintedAt) {
            guard let mintedAt, let pairing else { return }
            while !Task.isCancelled {
                let left = pairing.expires_in_seconds - Int(Date().timeIntervalSince(mintedAt))
                if left <= 0 { now = Date(); break }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
                if Task.isCancelled { break }
                now = Date()
            }
        }
    }

    private func mintPairingCode() async {
        isMinting = true
        errorMessage = nil
        defer { isMinting = false }
        do {
            pairing = try await api.issuePairingCode()
            mintedAt = Date()
            now = Date()
            copiedDetails = false
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    /// Copy the three things a person has to type on the phone: address,
    /// fingerprint and code.
    ///
    /// They are copied together on purpose: the fingerprint is 64 hex
    /// characters and the code is 16 more, and transcribing either by hand is
    /// how a pairing fails for a reason that looks like a rejected code. The
    /// address carries its port, which the guide used to omit; the phone's own
    /// field placeholder shows a port for the same reason.
    /// The address line, honest about *which* address reaches this gateway.
    private func pairingAddressNote(_ code: APIModels.PairingCode) -> String {
        PairingDetails.addressNote(port: code.companion_port,
                                   lanMode: companion?.lan_mode == true)
    }

    private func copyConnectionDetails(_ code: APIModels.PairingCode) {
        let text = PairingDetails.copyBlock(
            port: code.companion_port,
            fingerprint: code.certificate_fingerprint,
            code: code.code,
            lanMode: companion?.lan_mode == true)
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(text, forType: .string)
        copiedDetails = true
    }

    /// Seconds left on the code, floored at zero.
    private func secondsRemaining(_ code: APIModels.PairingCode) -> Int {
        guard let mintedAt else { return code.expires_in_seconds }
        let elapsed = Int(now.timeIntervalSince(mintedAt))
        return max(code.expires_in_seconds - elapsed, 0)
    }

    private func isExpired(_ code: APIModels.PairingCode) -> Bool {
        secondsRemaining(code) == 0
    }

    private func decide(_ id: String, approved: Bool) async {
        do {
            let _: [String: AnyCodable] = try await api.post(
                "/devices/pair/\(id)/\(approved ? "approve" : "deny")")
            onChanged()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

// MARK: - Device detail

/// One device: what it is, what it may do, and what it has done.
private struct DeviceDetail: View {
    let device: APIModels.Device
    let companion: APIModels.CompanionStatus?
    let onChanged: () -> Void

    @State private var activity: [APIModels.AuditRecord] = []
    @State private var policy: [APIModels.PermissionRow] = []
    @State private var showRevokeConfirm = false
    /// Result of the last re-trust request, or nil before one.
    @State private var reTrustNote: String?
    @State private var isReTrusting = false
    /// The pairing code this re-trust is approving. Named explicitly so the
    /// grant binds to the pairing on screen, not to whatever is minted next.
    @State private var reTrustCode = ""
    @State private var errorMessage: String?
    @State private var isBusy = false
    // Composer for the Mac-to-phone message channel.
    @State private var messageText = ""
    @State private var messageSent: String?
    @State private var isSendingMessage = false

    private let api = APIClient.shared

    /// Whether the Mac can send this device a message right now.
    ///
    /// A message travels over the device's own companion session, so an
    /// unpaired or expired device would accept the queue call and never
    /// collect it -- which is exactly the "stranded message" the outbox makes
    /// visible. Sending is offered only where a session could take it.
    private var canMessage: Bool {
        guard (device.platform ?? device.type) == "android" || device.platform == "android"
        else { return false }
        return device.auth_state == "paired" && device.session_state == "valid"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            PageHeader(title: device.displayName,
                       subtitle: "\(device.deviceType) · \(device.device_id)")

            if canMessage {
                SectionHeader("Send a message")
                Card {
                    VStack(alignment: .leading, spacing: V.Space.s) {
                        Text("Delivered the next time this phone opens Vantage. "
                             + "Nothing is presented until it collects, and it is "
                             + "marked seen only when someone taps it there.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                        TextField("Message text", text: $messageText, axis: .vertical)
                            .textFieldStyle(.roundedBorder)
                            .lineLimit(2...4)
                        HStack {
                            if let messageSent {
                                Text(messageSent)
                                    .font(V.Font.caption)
                                    .foregroundStyle(messageSent.hasPrefix("Sent")
                                                     ? V.accent : V.danger)
                            }
                            Spacer()
                            Button(isSendingMessage ? "Sending…" : "Queue message") {
                                Task { await sendMessage() }
                            }
                            .disabled(isSendingMessage
                                      || messageText.trimmingCharacters(
                                            in: .whitespacesAndNewlines).isEmpty)
                        }
                    }
                }
            } else if let stranded = device.queued_messages, stranded > 0 {
                // Queue with nowhere to go. Each pairing mints a new device id,
                // so messages aimed at a previous one are never collected --
                // and a bare "queued" would read as "on its way".
                SectionHeader("Stranded messages")
                Card {
                    VStack(alignment: .leading, spacing: V.Space.xs) {
                        Text(stranded == 1
                             ? "1 message is queued for this device and cannot be delivered."
                             : "\(stranded) messages are queued for this device and cannot be delivered.")
                            .font(V.Font.cardTitle)
                        Text("This device has no live session, and a new pairing creates "
                             + "a new device id, so these will not be collected. Send "
                             + "to the currently paired device instead.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

            SectionHeader("Trust")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    HStack {
                        Text("Is this device allowed?")
                            .font(V.Font.cardTitle)
                        Spacer()
                        StatusPill(kind: trustPill.0, text: trustPill.1)
                    }
                    Text(trustExplanation)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if let paired = device.paired_at, !paired.isEmpty {
                        labelled("Paired at", paired)
                    }
                    if device.auth_state == "revoked" {
                        Text("Revoked devices cannot reach this Mac. This is a trust decision, not a connection state — re-pairing is the only way back.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.warning)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Connection")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    HStack {
                        Text("Can this Mac reach it now?")
                            .font(V.Font.cardTitle)
                        Spacer()
                        StatusPill(kind: connectionPill.0, text: connectionPill.1)
                    }
                    Text(connectionExplanation)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if let seen = device.last_seen, !seen.isEmpty {
                        labelled("Last heard from", seen)
                    } else {
                        labelled("Last heard from", "never")
                    }
                    if let client = device.metadata?["gateway_client"], !client.isEmpty {
                        // The address it paired from -- a fact about the past.
                        // Labelling it "Connected from" while the card says
                        // Unknown reads as a live connection that contradicts
                        // the word right above it.
                        labelled("Last paired from", client)
                    }
                    if device.reachability == "connected", !isGatewayReachable {
                        // The device was heard from recently, but the gateway
                        // is down now, so it cannot reach this Mac at all.
                        Text("The gateway is not running, so this device cannot reach this Mac right now.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.warning)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Session")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    HStack {
                        Text("Can it act without pairing again?")
                            .font(V.Font.cardTitle)
                        Spacer()
                        StatusPill(kind: sessionPill.0, text: sessionPill.1)
                    }
                    Text(sessionExplanation)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    if let left = device.session_seconds_left, left > 0 {
                        labelled("Time left on it", Self.duration(left))
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Capabilities")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    if let caps = device.capabilities, !caps.isEmpty {
                        Text("What this device reports it can do:")
                            .font(V.Font.caption).foregroundStyle(V.textSecondary)
                        FlowRow(caps) { cap in
                            Text(cap)
                                .font(V.Font.mono)
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(V.surfaceAlt, in: RoundedRectangle(cornerRadius: 4))
                        }
                    } else {
                        Text("This device has not reported any capabilities.")
                            .font(V.Font.caption).foregroundStyle(V.textSecondary)
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Permission Preset")
            Card {
                // Authorization, not confirmation: this decides which
                // capabilities the device may request at all. What still needs
                // approval is shown per capability below and is unchanged by
                // choosing a preset.
                DevicePermissionsCard(deviceID: device.device_id,
                                      onChanged: { Task { await loadDetail() } })
            }

            SectionHeader("Permissions")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    Text("A denial below blocks the tool on this device — the policy engine reads it before running anything. Lifting a denial returns the tool to its declared policy; it does not grant extra authority.")
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)

                    let mine = policy.filter { $0.device == device.device_id }
                    let global = policy.filter { $0.device == nil }
                    if mine.isEmpty && global.isEmpty {
                        Text("No explicit grants or denials. This device follows the default policy.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                    }
                    ForEach(mine) { row in
                        permissionRow(row, scoped: true)
                    }
                    ForEach(global) { row in
                        permissionRow(row, scoped: false)
                    }

                    if let errorMessage {
                        Text(errorMessage).font(V.Font.caption).foregroundStyle(V.danger)
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Activity")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    if activity.isEmpty {
                        Text("Nothing recorded for this device yet.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                    }
                    ForEach(activity.prefix(20)) { record in
                        HStack(alignment: .top, spacing: V.Space.s) {
                            Image(systemName: record.result == "success"
                                  ? "checkmark.circle" : "circle")
                                .font(.system(size: 11))
                                .foregroundStyle(record.result == "success"
                                                 ? V.success : V.textTertiary)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(record.summary).font(V.Font.body).lineLimit(2)
                                if let risk = record.risk, risk != "none" {
                                    Text("risk: \(risk)")
                                        .font(V.Font.caption)
                                        .foregroundStyle(V.textTertiary)
                                }
                            }
                            Spacer()
                        }
                    }
                }
                .padding(V.Space.m)
            }

            SectionHeader("Danger Zone")
            // Reclaiming an identity is the owner's side of a deliberate trade:
            // the gateway will not hand an already-paired id's queue to a client
            // that merely presents that id, so a phone that lost its data needs
            // the owner to allow its next pairing. Offered only for a device
            // that is still trusted — re-trusting must not undo a revocation.
            if device.auth_state == "paired" {
                Card {
                    VStack(alignment: .leading, spacing: V.Space.xs) {
                        TextField("Pairing code shown on this Mac", text: $reTrustCode)
                            .textFieldStyle(.roundedBorder)
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Allow this device to reclaim itself").font(V.Font.body)
                                Text("After a wipe or reinstall this device keeps its id but loses its credentials, so it cannot collect messages queued to it. Allowing one pairing lets it recover them.")
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.textSecondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            Spacer()
                            Button(isReTrusting ? "Allowing…" : "Allow next pairing") {
                                Task { await reTrust() }
                            }
                            .disabled(isBusy || isReTrusting
                                      || reTrustCode.trimmingCharacters(in: .whitespaces).isEmpty)
                        }
                        if let reTrustNote {
                            Text(reTrustNote)
                                .font(V.Font.caption)
                                .foregroundStyle(reTrustNote.hasPrefix("Allowed") ? V.accent : V.danger)
                        }
                    }
                    .padding(V.Space.m)
                }
            }

            Card {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Revoke this device").font(V.Font.body)
                        Text("Removes its trust and destroys its key. It can pair again only with a new code.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                    }
                    Spacer()
                    Button("Revoke") { showRevokeConfirm = true }
                        .buttonStyle(VDestructiveButtonStyle())
                        .disabled(isBusy || device.auth_state == "revoked")
                }
                .padding(V.Space.m)
            }
        }
        .vConfirm("Revoke Device?",
                  message: "Revoke access for \(device.displayName)? Its key is destroyed and it must pair again. This cannot be undone.",
                  confirm: "Revoke",
                  isPresented: $showRevokeConfirm) {
            Task { await revoke() }
        }
        .task(id: device.device_id) { await loadDetail() }
    }

    // MARK: state

    private var isGatewayReachable: Bool { companion?.running == true }

    // MARK: the separate dimensions
    //
    // Trust, connection and session are different questions and must never be
    // collapsed into one "online" word. This workspace used to show a
    // "Connected" pill above a "Pairing: unpaired" line for the same device --
    // two answers to one question, disagreeing. Each is now its own card.

    /// Trust: is this device allowed to exist here? From `auth_state` only.
    private var trustPill: (StatusKind, String) {
        switch device.auth_state {
        case "revoked": return (.error, "Revoked")
        case "pending": return (.pending, "Pending")
        case "paired":  return (.connected, "Paired")
        case "unpaired": return (.idle, "Not paired")
        default:        return (.idle, "Unknown")
        }
    }

    private var trustExplanation: String {
        switch device.auth_state {
        case "revoked":
            return "Its key is destroyed and its trust removed. This outranks any connection state."
        case "pending":
            return "It asked to pair and is waiting for your approval."
        case "paired":
            return "You approved this device. Pairing is permission to exist here — it is not a claim that the device is reachable."
        case "unpaired":
            return "This device has never been paired. It follows the default policy and cannot act on this Mac beyond what that allows."
        default:
            return "The server did not report a trust state for this device."
        }
    }

    /// Connection: can this Mac reach it right now? From the server's
    /// evidence-derived `connection`, never from the `online` flag.
    private var connectionPill: (StatusKind, String) {
        if device.auth_state == "revoked" { return (.idle, "Not applicable") }
        switch device.reachability {
        case "connected":   return (.connected, "Connected")
        case "unreachable": return (.idle, "Not reachable")
        default:            return (.idle, "Unknown")
        }
    }

    private var connectionExplanation: String {
        if device.auth_state == "revoked" {
            return "A revoked device has no connection to show."
        }
        switch device.reachability {
        case "connected":
            if isGatewayReachable {
                return "It sent an authenticated request recently, and the gateway is running."
            }
            return "It was heard from recently, but the gateway is not running now, so it cannot reach this Mac."
        case "unreachable":
            return "It has not been heard from recently. It may be switched off, off the network, or simply idle — this Mac has no evidence either way beyond the time shown."
        default:
            return "This Mac has never received a request from it, so it has no basis to call it connected."
        }
    }

    /// Session: is there a credential it can still use? A third question, read
    /// from the gateway's own store rather than inferred from trust or traffic.
    private var sessionPill: (StatusKind, String) {
        if device.auth_state == "revoked" { return (.error, "Revoked") }
        switch device.session_state {
        case "valid":   return (.connected, "Active")
        case "expired": return (.idle, "Not signed in")
        default:        return (.idle, "Unknown")
        }
    }

    private var sessionExplanation: String {
        if device.auth_state == "revoked" {
            return "Its trust is revoked, so any session it held is void. Pairing again with a new code is the only way back."
        }
        switch device.session_state {
        case "valid":
            return "The gateway holds a live session token for it, so it can talk to this Mac until that expires or it signs out."
        case "expired":
            return "It holds no live session: it either signed out or its token expired. Being paired is unchanged — it can redeem a new pairing code when you mint one."
        default:
            return "The gateway could not be asked, so this Mac cannot say whether it holds a session. This is an unknown, not a sign-out."
        }
    }

    /// "7h 58m" — long enough that a session is not left as a raw second count.
    static func duration(_ seconds: Int) -> String {
        if seconds >= 3600 {
            let h = seconds / 3600, m = (seconds % 3600) / 60
            return m == 0 ? "\(h)h" : "\(h)h \(m)m"
        }
        if seconds >= 60 { return "\(seconds / 60)m" }
        return "\(seconds)s"
    }

    private func permissionRow(_ row: APIModels.PermissionRow, scoped: Bool) -> some View {        HStack(spacing: V.Space.s) {
            Image(systemName: row.isGranted ? "checkmark.seal" : "nosign")
                .foregroundStyle(row.isGranted ? V.success : V.danger)
                .font(.system(size: 11))
            Text(row.tool).font(V.Font.mono)
            Text(scoped ? "on this device" : "all devices")
                .font(V.Font.caption)
                .foregroundStyle(V.textTertiary)
            Spacer()
            if !row.isGranted {
                Button("Restore") { Task { await restore(row) } }
                    .buttonStyle(VQuietButtonStyle())
                    .disabled(isBusy)
            } else {
                Button("Revoke") { Task { await revokeTool(row) } }
                    .buttonStyle(VQuietButtonStyle(tint: V.textSecondary))
                    .disabled(isBusy)
            }
        }
    }

    // MARK: actions

    private func loadDetail() async {
        activity = (try? await api.audit(limit: 50, device: device.device_id)) ?? []
        policy = (try? await api.permissionPolicy()) ?? []
    }

    /// Let this device reclaim its identity on its next pairing.
    private func reTrust() async {
        isReTrusting = true
        reTrustNote = nil
        defer { isReTrusting = false }
        do {
            let code = reTrustCode.trimmingCharacters(in: .whitespaces)
            guard !code.isEmpty else {
                reTrustNote = "Enter the pairing code this should apply to."
                return
            }
            var path = "/devices/\(device.device_id)/re-trust?pairing_code="
            path += code.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? code
            let _: [String: AnyCodable] = try await api.post(path)
            reTrustCode = ""
            reTrustNote = "Allowed for that code only — it cannot be spent by a different pairing."
        } catch let failure {
            reTrustNote = "Could not allow it: \(failure.localizedDescription)"
        }
    }

    private func revoke() async {
        isBusy = true
        errorMessage = nil
        defer { isBusy = false }
        do {
            let _: [String: AnyCodable] = try await api.post("/devices/\(device.device_id)/revoke")
            onChanged()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    /// Queue a message for this device.
    ///
    /// The answer says `accepted`, not "delivered", and the card repeats that:
    /// the Mac has queued it and the phone will collect it when it next opens
    /// Vantage. Claiming delivery here would be the same lie as calling a
    /// collected message "seen".
    private func sendMessage() async {
        let text = messageText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        isSendingMessage = true
        messageSent = nil
        defer { isSendingMessage = false }
        do {
            let ack: APIModels.DeviceMessageAck = try await api.post(
                "/devices/message",
                body: APIModels.DeviceMessageRequest(
                    device_id: device.device_id, kind: "note", body: text))
            if ack.ok == true {
                messageText = ""
                messageSent = "Sent — queued for this phone."
            } else {
                messageSent = "The backend refused it."
            }
        } catch {
            messageSent = "Could not queue it: \(error.localizedDescription)"
        }
    }

    private func revokeTool(_ row: APIModels.PermissionRow) async {
        isBusy = true
        defer { isBusy = false }
        do {
            try await api.revokePermission(tool: row.tool, device: device.device_id)
            await loadDetail()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func restore(_ row: APIModels.PermissionRow) async {
        isBusy = true
        defer { isBusy = false }
        do {
            try await api.restorePermission(tool: row.tool, device: row.device)
            await loadDetail()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

// MARK: - Setup guide

/// The steps a person actually takes, shown where they are needed.
///
/// This is a guide, not a wizard: it does not collect a code or pretend to
/// perform the device half, because that half happens on the phone and the Mac
/// cannot observe it. Presenting invented progress would be the dead-end
/// control this screen exists to avoid.
private struct SetupGuideSheet: View {
    let onChanged: () -> Void
    /// Lets step 2 name the address that actually reaches this gateway: with LAN
    /// mode on, "127.0.0.1" names the phone's own loopback, not this Mac. Nil
    /// means the gateway state could not be read, so the step states the rule
    /// rather than guessing a host.
    let companion: APIModels.CompanionStatus?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            PageHeader(title: "Set Up a Device",
                       subtitle: "What happens on each side, in order.")

            step(1, "Start pairing on this Mac",
                 "Press Start Pairing. The Mac mints a single-use code that expires in two minutes.")
            step(2, "Enter it on the device",
                 "On the phone open Vantage → Connect and fill in its three fields: laptop address, certificate fingerprint and code. The panel on this page has a Copy button that puts all three on the clipboard, so none of them has to be transcribed by hand.")
            if let companion {
                HStack(alignment: .top, spacing: V.Space.s) {
                    Color.clear.frame(width: 18, height: 1)
                    Text(addressLine(companion))
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            step(3, "The device appears here",
                 "Once the device redeems the code it is registered and shows as Connected. Redeeming the code is what records its identity.")
            step(4, "Decide what it may do",
                 "Open the device to see its capabilities, and revoke any tool you do not want it using. Revocations take effect on its next action.")
            step(5, "Watch what it does",
                 "Every action the device takes is in the Activity list on its page and in the audit ledger.")

            Text("A device never starts pairing on its own, and it cannot approve its own consequential requests — those wait for you here or in the dashboard.")
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack {
                Spacer()
                Button("Done") { dismiss() }
                    .buttonStyle(VPrimaryButtonStyle())
            }
        }
        .padding(V.Space.xl)
        .frame(width: 520)
    }

    /// Step 2's address line, naming the host that actually reaches this Mac.
    private func addressLine(_ c: APIModels.CompanionStatus) -> String {
        let port = String(c.port)
        if c.lan_mode {
            return "Laptop address: this Mac's IPv4 address on your WiFi, port \(port). "
                + "LAN mode is on, so 127.0.0.1 will not reach it from a phone."
        }
        return "Laptop address: 127.0.0.1:\(port) — the gateway listens on this Mac only, "
            + "so reach it over a USB transport (adb reverse) rather than WiFi."
    }

    private func step(_ n: Int, _ title: String, _ body: String) -> some View {
        HStack(alignment: .top, spacing: V.Space.s) {
            Text("\(n)")
                .font(V.Font.caption.weight(.semibold))
                .foregroundStyle(V.accent)
                .frame(width: 18, height: 18)
                .background(V.accent.opacity(0.12), in: Circle())
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(V.Font.cardTitle)
                Text(body)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

// MARK: - Small shared pieces

/// A label/value line pair. Used everywhere a screen needs to show a fact the
/// server reported, with the label fixed-width so values line up.
private func labelled(_ label: String, _ value: String, mono: Bool = false) -> some View {
    HStack(alignment: .top, spacing: V.Space.s) {
        Text(label)
            .font(V.Font.caption)
            .foregroundStyle(V.textSecondary)
            .frame(width: 150, alignment: .leading)
        Text(value)
            .font(mono ? V.Font.mono : V.Font.body)
            .foregroundStyle(V.text)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
        Spacer(minLength: 0)
    }
}

/// Wraps items onto as many rows as they need.
private struct FlowRow<Item: Hashable, Content: View>: View {
    let items: [Item]
    @ViewBuilder var content: (Item) -> Content

    init(_ items: [Item], @ViewBuilder content: @escaping (Item) -> Content) {
        self.items = items
        self.content = content
    }

    var body: some View {
        // A simple wrapping layout: LazyVGrid with adaptive columns gives the
        // same result without a custom Layout implementation.
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 110), alignment: .leading)],
                  alignment: .leading, spacing: V.Space.xs) {
            ForEach(items, id: \.self) { content($0) }
        }
    }
}

// MARK: - Capability presets

/// The device's permission preset, and what it actually means for that device.
///
/// Two things this deliberately does not do:
///
/// * It does not offer a preset as a single click. Widening a device's
///   authority is consequential, so the flow is choose → preview → apply, and
///   the preview states what becomes available and what stays restricted.
/// * It does not update itself optimistically. The rows shown after a change are
///   re-fetched from the backend, because a preset the engine rejected would
///   otherwise appear to have been applied — the exact "UI claims a state the
///   backend refuses" failure the brief calls out.
struct DevicePermissionsCard: View {
    let deviceID: String
    let onChanged: () -> Void

    @State private var presets: [APIModels.PresetDescription] = []
    @State private var effective: APIModels.EffectivePermissions?
    @State private var selection: String = ""
    @State private var pendingChoice: APIModels.PresetDescription?
    @State private var isBusy = false
    @State private var errorMessage: String?
    @State private var appliedNote: String?

    private let api = APIClient.shared

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            if let errorMessage {
                Text(errorMessage)
                    .font(V.Font.caption)
                    .foregroundStyle(V.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let effective {
                HStack {
                    Text("Effective preset").font(V.Font.cardTitle)
                    Spacer()
                    Text(currentPresetName).font(V.Font.body)
                        .foregroundStyle(V.accent)
                }
                Text(effective.preset_summary)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)

                // The one line that keeps the preset from reading as a mask over
                // the per-capability detail below it.
                Text(summaryLine(effective))
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)

                if let note = appliedNote {
                    Text(note)
                        .font(V.Font.caption)
                        .foregroundStyle(V.success)
                }

                Divider().padding(.vertical, V.Space.xs)

                Text("Change preset").font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                ForEach(presets) { preset in
                    presetRow(preset, inForce: preset.preset == effective.preset)
                }
            } else {
                Text("Reading the device's permissions…")
                    .font(V.Font.caption).foregroundStyle(V.textTertiary)
            }
        }
        .padding(V.Space.m)
        .task(id: deviceID) { await load() }
        .alert(item: $pendingChoice) { choice in
            Alert(
                title: Text("Use \(choice.displayName) for this device?"),
                message: Text(previewText(choice)),
                primaryButton: .default(Text("Apply")) {
                    Task { await apply(choice.preset) }
                },
                secondaryButton: .cancel()
            )
        }
    }

    private var currentPresetName: String {
        guard let p = effective?.preset else { return "—" }
        return p.prefix(1).uppercased() + p.dropFirst()
    }

    private func summaryLine(_ e: APIModels.EffectivePermissions) -> String {
        let allowed = e.states["allowed"] ?? 0
        let asks = e.states["confirmation_required"] ?? 0
        let restricted = (e.states["restricted_by_preset"] ?? 0)
            + (e.states["denied_globally"] ?? 0)
        let denied = e.states["denied_manually"] ?? 0
        return "\(allowed) of \(e.tool_count) capabilities available · "
            + "\(asks) ask before running · \(restricted) held back by the preset"
            + (denied > 0 ? " · \(denied) denied by you" : "")
    }

    /// One preset, with what choosing it would do, stated before it is chosen.
    private func presetRow(_ preset: APIModels.PresetDescription,
                           inForce: Bool) -> some View {
        HStack(alignment: .top, spacing: V.Space.s) {
            Image(systemName: inForce ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(inForce ? V.accent : V.textTertiary)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: V.Space.xs) {
                    Text(preset.displayName).font(V.Font.body)
                    if inForce {
                        Text("in force")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(V.accent)
                    }
                }
                Text(preset.summary)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                if preset.denied_count > 0 {
                    Text("\(preset.denied_count) of \(preset.tool_count) capabilities restricted")
                        .font(.system(size: 10))
                        .foregroundStyle(V.textTertiary)
                }
            }
            Spacer(minLength: V.Space.s)
            if !inForce {
                Button("Choose") { pendingChoice = preset }
                    .buttonStyle(VQuietButtonStyle())
                    .disabled(isBusy)
            }
        }
    }

    private func previewText(_ choice: APIModels.PresetDescription) -> String {
        guard let effective else { return choice.summary }
        var lines = [choice.summary]
        let currentDenied = effective.states["restricted_by_preset"] ?? 0
        let willDeny = choice.denied_count
        if willDeny < currentDenied {
            lines.append("This makes \(currentDenied - willDeny) more capabilities "
                         + "available to \(deviceID).")
        } else if willDeny > currentDenied {
            lines.append("This restricts \(willDeny - currentDenied) more capabilities.")
        }
        let manual = effective.states["denied_manually"] ?? 0
        if manual > 0 {
            lines.append("\(manual) capability denial(s) you made yourself are "
                         + "kept — a preset never lifts those.")
        }
        lines.append("Every action that needs approval will still ask for it.")
        return lines.joined(separator: "\n\n")
    }

    private func load() async {
        errorMessage = nil
        do {
            async let described = api.capabilityPresets()
            async let current = api.effectivePermissions(device: deviceID)
            presets = try await described
            effective = try await current
            selection = effective?.preset ?? ""
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func apply(_ preset: String) async {
        isBusy = true
        errorMessage = nil
        appliedNote = nil
        defer { isBusy = false }
        do {
            let result = try await api.applyPreset(preset, device: deviceID)
            // Re-read rather than trusting the reply: what matters is the state
            // the engine will actually enforce.
            effective = try await api.effectivePermissions(device: deviceID)
            appliedNote = "Applied \(result.preset). "
                + "\(result.preserved_manual_denials?.count ?? 0) of your own denials kept."
            onChanged()
        } catch {
            errorMessage = error.localizedDescription
            // A failed apply must not leave the screen claiming the new preset.
            effective = try? await api.effectivePermissions(device: deviceID)
        }
    }
}

// MARK: - Pairing details (pure, so they can be checked headlessly)

/// The address and the copy block shown beside a pairing code.
///
/// Pure on purpose: the panel's wording is the part that can be wrong, and a
/// SwiftUI button cannot be pressed offscreen. Keeping the strings here lets a
/// harness drive both branches without a GUI grant.
enum PairingDetails {
    /// The instruction line under the code.
    static func addressNote(port: Int, lanMode: Bool) -> String {
        let p = String(port)
        if lanMode {
            return "On the device: Vantage → Connect. LAN mode is on, so enter "
                + "this Mac's network address (its IPv4 address on your WiFi) with "
                + "port \(p) — 127.0.0.1 means the phone itself and will not "
                + "reach this Mac. Then enter this fingerprint and the code. A "
                + "device on a USB transport uses 127.0.0.1:\(p) instead."
        }
        return "On the device: Vantage → Connect, then enter address "
            + "127.0.0.1:\(p), this fingerprint, and the code."
    }

    /// What goes on the clipboard as "Address".
    ///
    /// A loopback gateway is reached at 127.0.0.1 by literal truth. A LAN
    /// gateway is not: 127.0.0.1 on the phone is the phone. This control used
    /// to copy "127.0.0.1:<port>" unconditionally, which handed the user an
    /// address that cannot work in the mode they deliberately turned on. The
    /// host has to be something the user supplies, so the block says so
    /// instead of naming a wrong one.
    static func address(port: Int, lanMode: Bool) -> String {
        let p = String(port)
        if lanMode {
            return "<this Mac's IPv4 address>:\(p)  — LAN mode is on; "
                + "127.0.0.1 on the phone is the phone"
        }
        return "127.0.0.1:\(p)"
    }

    /// The whole block the copy control places on the pasteboard.
    static func copyBlock(port: Int, fingerprint: String,
                          code: String, lanMode: Bool) -> String {
        """
        Address: \(address(port: port, lanMode: lanMode))
        Fingerprint: \(fingerprint)
        Pairing code: \(code)
        """
    }
}
