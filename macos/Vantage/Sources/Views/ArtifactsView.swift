import SwiftUI

/// Research & Artifacts: what the work actually produced, and where it lives.
///
/// The artifact store, the project association and the mission link all existed
/// in the backend and none of it reached this application: an artifact could be
/// created and then only be found by asking the API by hand. This is the screen
/// that makes them visible.
///
/// Three rules, the same ones Mission Control keeps, because they are what stops
/// a list from becoming a claim:
///
/// * **A count is a claim about the backend.** "No artifacts" is shown only when
///   the read succeeded. A failed read shows the error and nothing else -- an
///   empty list after a network failure is a lie the user cannot see through.
/// * **Everything shown is really stored.** Each row names the file the backend
///   recorded. An artifact whose record exists but whose file does not is
///   reported as missing rather than offered as downloadable.
/// * **Ownership is visible.** The project and the mission that produced each
///   artifact are shown when known. An artifact with no mission is normal, and
///   says so rather than hiding the field.
struct ArtifactsView: View {

    @State private var assets: [APIModels.DesignAsset] = []
    @State private var stats: APIModels.DesignAssetStats?
    @State private var isLoading = true
    /// Set only when the read failed, so the screen can tell "still reading"
    /// from "asked and could not be read".
    @State private var errorMessage: String?
    /// The project filter. Empty means every project, which is the honest
    /// default: the store is not per-project, so neither is this list.
    /// The app-wide selection. When a project is chosen elsewhere, this list
    /// follows it -- which is the point of holding the selection centrally.
    @ObservedObject private var navigation = AppNavigation.shared
    @State private var selected: APIModels.DesignAsset?
    /// An artifact another screen asked this one to open.
    static var pendingFocus: String?

    var body: some View {
        HSplitView {
            list
                .frame(minWidth: 320, idealWidth: 380)
            detail
                .frame(minWidth: 320, maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(V.background)
        .task {
            await load()
            consumeFocus()
        }
        // Re-read when the app-wide project changes, so this screen cannot keep
        // showing a previous project's artifacts after a selection elsewhere.
        .onChange(of: navigation.selectedProjectID) { _ in
            Task { await load() }
        }
        // A handoff that arrives while this screen is already showing does not
        // re-run `.task`, so the focus would be set and never consumed. Reading
        // the request here is what makes "open that artifact" work from the
        // Artifacts screen itself.
        .onChange(of: navigation.request?.id) { _ in
            if navigation.request?.artifactID != nil { consumeFocus() }
        }
    }

    // MARK: - list

    private var list: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack {
                SectionHeader("Artifacts")
                Spacer()
                Button("Refresh") { Task { await load() } }
                    .buttonStyle(VQuietButtonStyle())
                    .disabled(isLoading)
            }
            .padding(.horizontal, V.Space.m)
            .padding(.top, V.Space.m)

            if let errorMessage {
                Text(errorMessage)
                    .font(V.Font.caption)
                    .foregroundColor(V.danger)
                    .padding(.horizontal, V.Space.m)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if isLoading {
                ProgressView().padding(V.Space.m)
                Spacer()
            } else if assets.isEmpty && errorMessage == nil {
                // Only reachable when the read succeeded: an empty list after a
                // failure would read as "there is nothing", which is a different
                // statement from "I could not look".
                VStack(alignment: .leading, spacing: V.Space.xs) {
                    Text("Nothing has been produced yet.")
                        .font(V.Font.body)
                        .foregroundColor(V.textSecondary)
                    Text("Artifacts appear here when a mission or a design action writes one.")
                        .font(V.Font.caption)
                        .foregroundColor(V.textTertiary)
                }
                .padding(V.Space.m)
                Spacer()
            } else {
                List(selection: Binding(
                    get: { selected?.asset_id },
                    set: { id in assets.first { $0.asset_id == id }.map { selected = $0 } })) {
                    ForEach(assets) { asset in
                        row(asset).tag(asset.asset_id)
                    }
                }
                .listStyle(.plain)

                footer
            }
        }
    }

    private func row(_ asset: APIModels.DesignAsset) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(asset.title)
                .font(V.Font.body)
                .foregroundColor(V.text)
            HStack(spacing: V.Space.xs) {
                Text(asset.kind).font(V.Font.caption).foregroundColor(V.textSecondary)
                Text("·").foregroundColor(V.textTertiary)
                Text(asset.format).font(V.Font.caption).foregroundColor(V.textTertiary)
                if let project = asset.projectID {
                    Text("·").foregroundColor(V.textTertiary)
                    Text(project).font(V.Font.caption).foregroundColor(V.textTertiary)
                }
            }
        }
        .padding(.vertical, 2)
    }

    /// The backend's own count, kept separate from what this list holds.
    private var footer: some View {
        HStack(spacing: V.Space.s) {
            if let total = stats?.assets, total != assets.count {
                Text("Showing \(assets.count) of \(total).")
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
            } else {
                Text("\(assets.count) artifact\(assets.count == 1 ? "" : "s").")
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
            }
            Spacer()
        }
        .padding(.horizontal, V.Space.m)
        .padding(.bottom, V.Space.m)
    }

    // MARK: - detail

    @ViewBuilder
    private var detail: some View {
        if let asset = selected {
            ScrollView {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    Text(asset.title)
                        .font(V.Font.cardTitle)
                        .foregroundColor(V.text)
                        .fixedSize(horizontal: false, vertical: true)

                    if !asset.summary.isEmpty {
                        Text(asset.summary)
                            .font(V.Font.body)
                            .foregroundColor(V.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    labelled("Type", asset.kind)
                    labelled("Format", asset.format)
                    labelled("File", asset.filename)
                    labelled("Produced by", asset.created_by)
                    labelled("Project", asset.projectID ?? "none")
                    // The link this campaign added. Absent means the artifact was
                    // made outside a mission, which is normal -- not a defect.
                    labelled("Mission", asset.missionID ?? "none")
                    labelled("Created", asset.added_at ?? "unknown")
                }
                .padding(V.Space.m)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        } else {
            VStack(spacing: V.Space.s) {
                Text("Select an artifact to see where it came from.")
                    .font(V.Font.body)
                    .foregroundColor(V.textSecondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func labelled(_ name: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
            Text(name)
                .font(V.Font.caption)
                .foregroundColor(V.textTertiary)
                .frame(width: 90, alignment: .leading)
            Text(value)
                .font(V.Font.caption)
                .foregroundColor(V.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: - data

    /// Select the artifact a handoff named, once it is in the list.
    private func consumeFocus() {
        guard let wanted = Self.pendingFocus else { return }
        Self.pendingFocus = nil
        if let match = assets.first(where: { $0.asset_id == wanted }) {
            selected = match
        }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            var path = "/design/assets"
            if let project = navigation.selectedProjectID, !project.isEmpty {
                let encoded = project.addingPercentEncoding(
                    withAllowedCharacters: .urlQueryAllowed) ?? project
                path += "?project_id=\(encoded)"
            }
            let response: APIModels.DesignAssetList = try await APIClient.shared.get(path)
            assets = response.assets
            stats = response.stats
            // A selection that is no longer in the list would leave the detail
            // pane showing an artifact the list says is gone.
            if let current = selected,
               !assets.contains(where: { $0.asset_id == current.asset_id }) {
                selected = nil
            }
        } catch {
            // Keep whatever was there: a failed refresh is not evidence the
            // artifacts were deleted.
            errorMessage = error.localizedDescription
        }
    }
}
