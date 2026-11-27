import SwiftUI

/// Device listing, pairing requests, and revocation.
struct DevicesView: View {

    @State private var devices: [APIModels.Device] = []
    @State private var pendingPairings: [APIModels.PairingRequest] = []
    @State private var isLoading = true
    @State private var errorMessage: String?
    /// The gateway's real state, read from the backend that owns the process.
    @State private var companion: APIModels.CompanionStatus?
    /// A pairing code the owner just minted. Cleared when it is replaced.
    @State private var pairing: APIModels.PairingCode?
    @State private var isMinting = false

    private let api = APIClient.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                PageHeader(title: "Devices",
                           subtitle: "Paired phones and computers, and what they may do.")

                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await load() } })
                }

                // This Mac and the gateway it owns. Presented first because
                // nothing below can work without it, and because the binding
                // is a security fact the owner should see every time: a
                // loopback gateway is reachable only from this Mac, a LAN one
                // is not.
                SectionHeader("This Mac")
                Card {
                    VStack(alignment: .leading, spacing: V.Space.s) {
                        HStack(spacing: V.Space.s) {
                            Image(systemName: "desktopcomputer")
                                .foregroundStyle(V.accent)
                            Text("Companion gateway")
                                .font(V.Font.cardTitle)
                            Spacer()
                            if let companion {
                                StatusPill(kind: companion.running ? .connected : .idle,
                                           text: companion.running ? "Running" : "Stopped")
                            } else {
                                StatusPill(kind: .setup, text: "Unknown")
                            }
                        }
                        if let companion {
                            Text(companion.running
                                 ? "Listening on \(companion.bindDescription)."
                                 : companion.detail)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                            Text(companion.lan_mode
                                 ? "LAN mode is ON: devices on your network can reach this gateway."
                                 : "LAN mode is off: only this Mac, or a device connected through a USB/emulator transport, can reach it.")
                                .font(V.Font.caption)
                                .foregroundStyle(companion.lan_mode ? V.warning : V.textSecondary)
                        } else {
                            Text("The gateway state could not be read.")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        }

                        Divider().padding(.vertical, 4)

                        HStack(spacing: V.Space.s) {
                            Button(isMinting ? "Generating…" : "Pair a Device") {
                                Task { await mintPairingCode() }
                            }
                            .buttonStyle(VPrimaryButtonStyle())
                            .disabled(isMinting || companion?.running != true)
                            .help(companion?.running == true
                                  ? "Create a single-use code to enter on the device"
                                  : "Start the companion gateway first")
                            Spacer()
                        }

                        if let pairing {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(pairing.code)
                                    .font(.system(size: 22, weight: .semibold, design: .monospaced))
                                    .textSelection(.enabled)
                                    .foregroundStyle(V.text)
                                Text("Expires in \(pairing.expires_in_seconds)s · single use")
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.warning)
                                Text("Fingerprint \(pairing.certificate_fingerprint)")
                                    .font(.system(size: 10, design: .monospaced))
                                    .foregroundStyle(V.textSecondary)
                                    .textSelection(.enabled)
                                Text("On the device: Vantage → Connect → enter this Mac's address "
                                     + "(\(pairing.companion_port)), this fingerprint, and the code.")
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.textSecondary)
                            }
                            .padding(.top, 4)
                        }
                    }
                    .padding(V.Space.m)
                }

                // Paired devices
                SectionHeader("Paired Devices")
                if devices.isEmpty && !isLoading {
                    // "No devices paired" is a claim about the backend, so it
                    // may only be made when the read actually succeeded. A
                    // failed read used to render it directly under the error
                    // banner, which would tell the owner their phone was
                    // unpaired when the truth was that nothing was checked.
                    if errorMessage != nil {
                        Text("I could not read the device list, so I cannot say whether anything is paired.")
                            .font(.callout)
                            .foregroundStyle(V.textSecondary)
                            .padding(.vertical, 8)
                    } else {
                        Text("No devices paired.")
                            .font(.callout)
                            .foregroundStyle(V.textSecondary)
                            .padding(.vertical, 8)
                    }
                }
                ForEach(devices) { device in
                    DeviceCard(device: device)
                }

                // Pending pairings
                if !pendingPairings.isEmpty {
                    SectionHeader("Pending Pairings")
                    ForEach(pendingPairings) { pairing in
                        PairingRequestCard(pairing: pairing) { approved in
                            await handlePairing(pairing.pairing_id, approved: approved)
                        }
                    }
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.section)
            .frame(maxWidth: 760)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .background(V.background)
        .navigationTitle("Devices")
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            async let devs: [APIModels.Device] = api.get("/devices")
            async let pairings: [APIModels.PairingRequest] = api.get("/devices/pair/pending")
            (devices, pendingPairings) = try await (devs, pairings)
        } catch {
            errorMessage = error.localizedDescription
        }
        // The gateway state is a separate fact from the device list: the list
        // can be read while the gateway is down, and saying so is more useful
        // than failing the whole load.
        companion = try? await api.companionStatus()
        isLoading = false
    }

    /// Mint a single-use pairing code. The gateway enforces single-use and
    /// expiry itself; the UI only shows what it was given.
    private func mintPairingCode() async {
        isMinting = true
        defer { isMinting = false }
        do {
            pairing = try await api.issuePairingCode()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func handlePairing(_ pairingId: String, approved: Bool) async {
        let action = approved ? "approve" : "deny"
        do {
            let _: APIModels.ConfirmationResponse = try await api.post("/devices/pair/\(pairingId)/\(action)")
            await load()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

// MARK: - Device card

struct DeviceCard: View {
    let device: APIModels.Device
    @State private var showRevokeConfirm = false
    private let api = APIClient.shared

    var body: some View {
        Card {
            HStack(spacing: V.Space.m) {
                Image(systemName: deviceIcon)
                    .font(.system(size: 16, weight: .medium))
                    .foregroundStyle(V.accent)
                    .frame(width: 26)

                VStack(alignment: .leading, spacing: 2) {
                    Text(device.displayName)
                        .font(V.Font.cardTitle)
                        .foregroundStyle(V.text)
                    Text(device.deviceType)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                }

                Spacer()

                if device.is_host != true {
                    Button("Revoke") {
                        showRevokeConfirm = true
                    }
                    .buttonStyle(VDestructiveButtonStyle())
                } else {
                    StatusPill(kind: .connected, text: "Host")
                }
            }
        }
        .vConfirm("Revoke Device?",
                  message: "Revoke access for \(device.device_id)? This cannot be undone.",
                  confirm: "Revoke",
                  isPresented: $showRevokeConfirm) {
            Task { await revokeDevice() }
        }
    }

    /// The icon for the device's kind.
    ///
    /// The names are the **server's**: it reports `computer`, `android`,
    /// `smartwatch`, `vehicle` and `home_hub`. The previous switch knew
    /// `phone` / `watch` / `car` / `home` -- names the server has never
    /// sent -- so every device fell through to the laptop icon.
    private var deviceIcon: String {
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

    private func revokeDevice() async {
        do {
            let _: [String: String] = try await api.post("/devices/\(device.device_id)/revoke")
        } catch { }
    }
}

// MARK: - Pairing request card

struct PairingRequestCard: View {
    let pairing: APIModels.PairingRequest
    var onAction: (Bool) async -> Void

    @State private var isLoading = false

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "iphone.gen3")
                .font(.title3)
                .foregroundStyle(V.warning)

            VStack(alignment: .leading, spacing: 2) {
                Text(pairing.device_name ?? "Unknown device")
                    .font(.callout)
                Text("Wants to pair")
                    .font(.caption)
                    .foregroundStyle(V.textSecondary)
            }

            Spacer()

            HStack(spacing: 8) {
                Button("Deny") {
                    Task { await onAction(false) }
                }
                .buttonStyle(.plain)
                .font(.caption)
                .foregroundStyle(V.textSecondary)
                Button("Approve") {
                    Task { await onAction(true) }
                }
                .buttonStyle(.plain)
                .font(.caption)
                .foregroundStyle(V.accent)
            }
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: V.Radius.control).fill(V.warningSoft))
    }
}