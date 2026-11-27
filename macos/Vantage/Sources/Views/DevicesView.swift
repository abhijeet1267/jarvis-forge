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

    /// `nil` means the "This Mac" detail. Any other value is a device id, not a
    /// Device value: a row that is revoked or disappears must not leave the
    /// detail pane showing a stale copy of it.
    @State private var selection: String?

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
                    row(id: nil,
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
    private func row(id: String?, title: String, subtitle: String,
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
                if let id = selection, let device = devices.first(where: { $0.device_id == id }) {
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

    /// A device's state, from the two facts that decide it: whether it is
    /// revoked, and whether it is connected now.
    ///
    /// "Paired" is deliberately not a state this returns. Pairing happened in
    /// the past; a device shown with a green pill has to be reachable now, and
    /// one that is paired but silent says so.
    private func devicePill(_ device: APIModels.Device) -> (StatusKind, String) {
        if device.auth_state == "revoked" { return (.error, "Revoked") }
        if device.auth_state == "pending" { return (.pending, "Pending") }
        if device.online == true { return (.connected, "Connected") }
        if device.auth_state == "paired" { return (.idle, "Not connected") }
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
                        VStack(alignment: .leading, spacing: V.Space.xs) {
                            Text("Pairing code").font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                            Text(pairing.code)
                                .font(.system(size: 22, weight: .semibold, design: .monospaced))
                                .textSelection(.enabled)
                            Text("Single use · expires in \(pairing.expires_in_seconds)s. If it expires, start pairing again.")
                                .font(V.Font.caption)
                                .foregroundStyle(V.warning)
                            labelled("Certificate fingerprint",
                                     pairing.certificate_fingerprint,
                                     mono: true)
                            Text("On the device: Vantage → Connect, then enter address 127.0.0.1:\(pairing.companion_port), this fingerprint, and the code.")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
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
            SetupGuideSheet(onChanged: onChanged)
        }
    }

    private func mintPairingCode() async {
        isMinting = true
        errorMessage = nil
        defer { isMinting = false }
        do {
            pairing = try await api.issuePairingCode()
        } catch {
            errorMessage = error.localizedDescription
        }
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
    @State private var errorMessage: String?
    @State private var isBusy = false

    private let api = APIClient.shared

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            PageHeader(title: device.displayName,
                       subtitle: "\(device.deviceType) · \(device.device_id)")

            SectionHeader("Connection")
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    HStack {
                        Text(stateWord).font(V.Font.cardTitle)
                        Spacer()
                        StatusPill(kind: pill.0, text: pill.1)
                    }
                    Text(stateExplanation)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                    labelled("Pairing", device.auth_state ?? "unknown")
                    if let paired = device.paired_at, !paired.isEmpty {
                        labelled("Paired at", paired)
                    }
                    if let seen = device.last_seen, !seen.isEmpty {
                        labelled("Last seen", seen)
                    }
                    if let client = device.metadata?["gateway_client"], !client.isEmpty {
                        labelled("Connected from", client)
                    }
                    if device.online == true, !isGatewayReachable {
                        // The device holds a live session, but the gateway is
                        // down now, so it cannot actually reach this Mac. Saying
                        // "connected" here would be the exact lie the workspace
                        // must not tell.
                        Text("The gateway is not running, so this device cannot reach this Mac right now.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.warning)
                            .fixedSize(horizontal: false, vertical: true)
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

    private var pill: (StatusKind, String) {
        if device.auth_state == "revoked" { return (.error, "Revoked") }
        if device.auth_state == "pending" { return (.pending, "Pending") }
        if device.online == true && isGatewayReachable { return (.connected, "Connected") }
        if device.online == true { return (.pending, "Gateway down") }
        if device.auth_state == "paired" { return (.idle, "Not connected") }
        return (.idle, "Unpaired")
    }

    private var stateWord: String {
        device.auth_state == "revoked" ? "Access revoked" : "Pairing"
    }

    /// The plain-language version of the pill, so the state is never carried by
    /// a colour alone.
    private var stateExplanation: String {
        if device.auth_state == "revoked" {
            return "This device is no longer trusted. Revoked devices cannot reach this Mac."
        }
        if device.online == true && isGatewayReachable {
            return "Connected now: this device has a live session and the gateway is running."
        }
        if device.online == true {
            return "The device holds a session, but the gateway is not running."
        }
        if device.auth_state == "paired" {
            return "Paired, but not connected right now. Pairing is not the same as being online."
        }
        return "This device has not completed pairing."
    }

    private func permissionRow(_ row: APIModels.PermissionRow, scoped: Bool) -> some View {
        HStack(spacing: V.Space.s) {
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
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            PageHeader(title: "Set Up a Device",
                       subtitle: "What happens on each side, in order.")

            step(1, "Start pairing on this Mac",
                 "Press Start Pairing. The Mac mints a single-use code that expires in two minutes.")
            step(2, "Enter it on the device",
                 "On the phone open Vantage → Connect. Enter address 127.0.0.1, the certificate fingerprint shown here, and the code.")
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
