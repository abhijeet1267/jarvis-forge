import SwiftUI
import AppKit
import Foundation

/// Interop connections (V38): the native screen that stores a service-bound
/// credential for AI Studio or ActionMesh in the macOS Keychain.
///
/// The backend routes (`/interop/connections`) and the Keychain store existed
/// with no caller, so nothing in the product could put a credential in it. This
/// is that caller.
///
/// Three honesty rules, matching the audits:
///
/// 1. **A stored credential is not a working connection.** `/interop/status`
///    never sends the credential, so a reachable service proves nothing about
///    whether the stored secret is accepted. A record is labelled "Stored —
///    not verified"; nothing here renders "Connected".
/// 2. **The secret is never shown.** It goes in the body once and the server
///    never returns it; there is no reveal field and no secret in the list.
/// 3. **Service is a closed set.** The store only accepts `ai_studio` and
///    `actionmesh`; a free-text field would 503 on save, so it is a picker.
struct InteropConnectionsView: View {
    private let api = APIClient.shared

    @State private var connections: [APIModels.InteropConnection] = []
    @State private var localInventory: APIModels.LocalModelsInventory?
    @State private var busyModelID: String?
    @State private var modelStatusNote: String?
    @State private var service = "ai_studio"
    @State private var endpoint = "http://127.0.0.1:17801"
    @State private var scope = "inference"
    @State private var secret = ""
    @State private var loading = true
    @State private var saving = false
    @State private var error: String?
    @State private var note: String?
    @State private var confirmRevoke = false
    @State private var revokeTarget: APIModels.InteropConnection?

    private let services = [("ai_studio", "AI Studio"), ("actionmesh", "ActionMesh")]

    private var active: [APIModels.InteropConnection] {
        connections.filter { !$0.isRevoked }
    }
    private var revoked: [APIModels.InteropConnection] {
        connections.filter { $0.isRevoked }
    }

    private var canSave: Bool {
        !saving && !endpoint.trimmingCharacters(in: .whitespaces).isEmpty
            && !secret.isEmpty
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeader(title: "Interop",
                       subtitle: "Store a scoped credential for AI Studio or ActionMesh. "
                        + "The secret is kept in the macOS Keychain and bound to the endpoint below.")
                .padding(V.Space.gutter)
            Divider().overlay(V.divider)
            ScrollView {
                VStack(alignment: .leading, spacing: V.Space.l) {
                    localModelsCard
                    addCard
                    listCard
                    if let error { Notice(kind: .error, message: error) }
                }
                .padding(V.Space.gutter)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .background(Color.clear)
        .task { await load() }
        .vConfirm("Revoke this connection?",
                  message: "The stored secret will be deleted from the Keychain. The service "
                    + "keeps running; Vantage just can no longer call it.",
                  confirm: "Revoke", isPresented: $confirmRevoke) {
            if let conn = revokeTarget { Task { await revoke(conn) } }
        }
    }

    private var addCard: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.m) {
                SectionBlock(title: "Add a connection") {
                    VStack(alignment: .leading, spacing: V.Space.m) {
                        Picker("Service", selection: $service) {
                            ForEach(services, id: \.0) { Text($0.1).tag($0.0) }
                        }
                        .pickerStyle(.segmented)
                        .onChange(of: service) { new in
                            endpoint = new == "ai_studio"
                                ? "http://127.0.0.1:17801"
                                : "http://127.0.0.1:57121"
                        }
                        VField(label: "Endpoint (scheme://host:port)",
                               placeholder: "http://127.0.0.1:17801",
                               text: $endpoint, monospaced: true)
                        VField(label: "Scope (optional label)",
                               placeholder: "inference", text: $scope)
                        VStack(alignment: .leading, spacing: V.Space.xs) {
                            Text("Secret").font(V.Font.caption).foregroundStyle(V.textSecondary)
                            SecureField("service token", text: $secret)
                                .textFieldStyle(.plain)
                                .font(V.Font.mono)
                                .padding(.horizontal, V.Space.s)
                                .padding(.vertical, V.Space.xs)
                                .background(V.surfaceAlt, in: RoundedRectangle(cornerRadius: V.Radius.control))
                                .overlay(RoundedRectangle(cornerRadius: V.Radius.control)
                                    .stroke(V.border, lineWidth: 1))
                        }
                        HStack(spacing: V.Space.s) {
                            Button {
                                Task { await save() }
                            } label: {
                                HStack(spacing: V.Space.xs) {
                                    if saving { ProgressView().controlSize(.small) }
                                    Text(saving ? "Storing…" : "Store in Keychain")
                                }
                            }
                            .buttonStyle(VPrimaryButtonStyle())
                            .disabled(!canSave)
                            Spacer()
                        }
                        Text("The secret is sent once and stored in the Keychain; it is never "
                             + "returned. The endpoint is part of the binding — the credential is "
                             + "refused for any other host.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                            .fixedSize(horizontal: false, vertical: true)
                        if let note { Notice(kind: .success, message: note) }
                    }
                }
            }
        }
    }

    private var listCard: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.s) {
                SectionBlock(title: "Stored connections") {
                    if loading {
                        Text("Reading…").font(V.Font.caption).foregroundStyle(V.textTertiary)
                    } else if active.isEmpty {
                        Text("No credential stored. AI Studio and ActionMesh run without one; "
                             + "store a scoped token only if they require it.")
                            .font(V.Font.caption).foregroundStyle(V.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        VStack(alignment: .leading, spacing: V.Space.m) {
                            ForEach(active) { conn in
                                row(conn, revoked: false)
                            }
                        }
                    }
                }
                if !revoked.isEmpty {
                    SectionBlock(title: "Revoked") {
                        ForEach(revoked) { conn in row(conn, revoked: true) }
                    }
                }
            }
        }
    }

    private func row(_ conn: APIModels.InteropConnection, revoked: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: V.Space.s) {
                Text(conn.service).font(V.Font.body)
                StatusPill(kind: revoked ? .error : .setup,
                           text: revoked ? "Revoked" : "Stored — not verified")
                Spacer()
                if !revoked {
                    Button("Revoke") { revokeTarget = conn; confirmRevoke = true }
                        .buttonStyle(VQuietButtonStyle(tint: V.danger))
                }
            }
            Text(conn.endpoint).font(V.Font.mono).foregroundStyle(V.textSecondary)
            if let scope = conn.scope, !scope.isEmpty {
                Text("Scope: \(scope)").font(V.Font.caption).foregroundStyle(V.textTertiary)
            }
        }
        .padding(.vertical, 2)
    }

    private var localModelsCard: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.m) {
                SectionBlock(title: "Local AI Studio & LM Studio Models") {
                    VStack(alignment: .leading, spacing: V.Space.s) {
                        HStack(spacing: V.Space.s) {
                            let running = localInventory?.server_running == true
                            StatusPill(kind: running ? .connected : .idle,
                                       text: running ? "Server Running" : "Server Stopped")
                            if let free = localInventory?.free_memory_gb,
                               let total = localInventory?.total_memory_gb {
                                Text(String(format: "Free RAM: %.1f / %.0f GB", free, total))
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.textSecondary)
                            }
                            Spacer()
                            if !running {
                                Button("Start Server") { Task { await startServer() } }
                                    .buttonStyle(VSecondaryButtonStyle())
                                    .disabled(busyModelID != nil)
                            }
                            Button("Unload All") { Task { await unloadAllModels() } }
                                .buttonStyle(VQuietButtonStyle(tint: V.danger))
                                .disabled(busyModelID != nil || (localInventory?.loaded_models.isEmpty ?? true))
                            Button("Refresh") { Task { await loadLocalModels() } }
                                .buttonStyle(VSecondaryButtonStyle())
                                .disabled(busyModelID != nil)
                        }

                        if let note = modelStatusNote {
                            Text(note)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        }

                        if let models = localInventory?.models, !models.isEmpty {
                            VStack(alignment: .leading, spacing: V.Space.xs) {
                                ForEach(models) { item in
                                    HStack(spacing: V.Space.s) {
                                        VStack(alignment: .leading, spacing: 2) {
                                            HStack(spacing: 6) {
                                                Text(item.id)
                                                    .font(V.Font.mono)
                                                    .foregroundStyle(V.text)
                                                if item.loaded {
                                                    StatusPill(kind: .connected, text: "Loaded")
                                                }
                                            }
                                            Text([item.kind.uppercased(), item.params, item.arch, item.size]
                                                .filter { !$0.isEmpty }
                                                .joined(separator: " · "))
                                                .font(V.Font.caption)
                                                .foregroundStyle(V.textTertiary)
                                        }
                                        Spacer()
                                        if busyModelID == item.id {
                                            ProgressView().controlSize(.small)
                                        } else if item.loaded {
                                            Button("Unload") {
                                                Task { await unloadModel(item.id) }
                                            }
                                            .buttonStyle(VSecondaryButtonStyle())
                                            .disabled(busyModelID != nil)
                                        } else {
                                            Button("Load") {
                                                Task { await loadModel(item.id) }
                                            }
                                            .buttonStyle(VPrimaryButtonStyle())
                                            .disabled(busyModelID != nil)
                                        }
                                    }
                                    .padding(.vertical, 4)
                                    Divider().overlay(V.divider.opacity(0.6))
                                }
                            }
                        } else if let detail = localInventory?.detail, !detail.isEmpty {
                            Text(detail)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        } else {
                            Text("Loading local model inventory…")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textTertiary)
                        }
                    }
                }
            }
        }
    }

    private func load() async {
        loading = true
        defer { loading = false }
        async let conns = api.interopConnections()
        async let local = api.localModels()
        do { connections = try await conns.connections }
        catch { self.error = error.localizedDescription }
        do { localInventory = try await local }
        catch { self.modelStatusNote = error.localizedDescription }
    }

    private func loadLocalModels() async {
        do {
            localInventory = try await api.localModels()
            modelStatusNote = nil
        } catch {
            modelStatusNote = error.localizedDescription
        }
    }

    private func startServer() async {
        busyModelID = "__server__"
        defer { busyModelID = nil }
        do {
            let res = try await api.startLocalModelServer()
            modelStatusNote = res.detail
            await loadLocalModels()
        } catch {
            modelStatusNote = error.localizedDescription
        }
    }

    private func loadModel(_ id: String) async {
        busyModelID = id
        defer { busyModelID = nil }
        do {
            let res = try await api.loadLocalModel(id)
            modelStatusNote = res.detail
            if let inv = res.inventory { localInventory = inv } else { await loadLocalModels() }
        } catch {
            modelStatusNote = error.localizedDescription
        }
    }

    private func unloadModel(_ id: String) async {
        busyModelID = id
        defer { busyModelID = nil }
        do {
            let res = try await api.unloadLocalModel(id)
            modelStatusNote = res.detail
            if let inv = res.inventory { localInventory = inv } else { await loadLocalModels() }
        } catch {
            modelStatusNote = error.localizedDescription
        }
    }

    private func unloadAllModels() async {
        busyModelID = "__all__"
        defer { busyModelID = nil }
        do {
            let res = try await api.unloadLocalModel(all: true)
            modelStatusNote = res.detail
            if let inv = res.inventory { localInventory = inv } else { await loadLocalModels() }
        } catch {
            modelStatusNote = error.localizedDescription
        }
    }

    private func save() async {
        saving = true
        error = nil
        note = nil
        defer { saving = false }
        do {
            _ = try await api.addInteropConnection(
                id: UUID().uuidString, service: service,
                endpoint: endpoint.trimmingCharacters(in: .whitespaces),
                secret: secret, scope: scope.trimmingCharacters(in: .whitespaces))
            secret = ""
            note = "Stored in the Keychain. It is not verified until a real call uses it."
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func revoke(_ conn: APIModels.InteropConnection) async {
        error = nil
        do {
            _ = try await api.revokeInteropConnection(conn.connection_id)
            await load()
        } catch {
            self.error = error.localizedDescription
        }
    }
}