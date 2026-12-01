import SwiftUI

// The advanced-feature panel: two capability flags that used to be reachable only
// by editing a shell environment variable.
//
// The screen's job is to be honest, not encouraging. Three distinctions decide
// every piece of text here, and collapsing any of them would make the panel lie:
//
//   1. `effective` is what the backend will do on the next command. `preference` is
//      what the user asked for. They disagree exactly when a restart is pending, and
//      that is the state this panel exists to show -- a toggle that stores a value
//      and reports success is the failure mode, not the goal.
//   2. `env_pinned` means an environment variable outranks the screen. Offering a
//      toggle there would be a control that cannot work, so the row renders read-only
//      and names the variable.
//   3. `accepted` is per capability. Voice Operator V2 has a passing acceptance
//      suite; mission-backed commands do not. One screen-level "beta" badge would
//      hide that difference.
//
// Networking lives in the view model's closures, not here, so this file has no
// opinion about APIClient and can be rendered against a fixture.

// MARK: - Model

/// One capability, mirroring `jarvis/core/feature_policy.describe()`.
struct AdvancedFeature: Codable, Identifiable, Equatable {
    let key: String
    let label: String
    let description: String
    /// enabled | disabled | awaiting_restart | blocked | unsupported
    let state: String
    /// What the backend will do on the next command.
    let effective: Bool
    /// What the user asked for; `nil` when they never chose.
    let preference: Bool?
    /// env | preference | default
    let source: String
    /// A JARVIS_* variable is set and outranks the stored preference.
    let env_pinned: Bool
    /// The stored preference differs from what the running process loaded.
    let restart_required: Bool
    /// Whether this capability's acceptance suite has passed.
    let accepted: Bool
    let reason: String
    let blockers: [String]

    var id: String { key }

    var isToggleable: Bool { !env_pinned }

    // The backend spells these two in snake_case and the decoder applies no
    // conversion strategy, so without this the whole payload fails to decode the
    // moment one of them arrives -- and `env_pinned` is the field that decides
    // whether a toggle is offered at all.
    enum CodingKeys: String, CodingKey {
        case key, label, description, state, effective, preference, source, accepted, reason, blockers
        case env_pinned
        case restart_required
    }
}

struct AdvancedFeaturesResponse: Codable {
    let features: [AdvancedFeature]
    let restart_supported: Bool?
}

// MARK: - View model

/// Holds the last state the backend reported and performs the two calls.
///
/// The closures are injected so the caller owns the transport. `set` is expected to
/// *return* the authoritative post-write state rather than mutate this model
/// optimistically: a locally-flipped toggle that the backend refused would show the
/// user a setting they do not have.
@MainActor
final class AdvancedFeaturesViewModel: ObservableObject {
    @Published private(set) var features: [AdvancedFeature] = []
    @Published private(set) var error: String?
    @Published private(set) var busyKey: String?
    @Published private(set) var loaded = false

    private let load: () async throws -> AdvancedFeaturesResponse
    private let set: (_ key: String, _ enabled: Bool) async throws -> AdvancedFeature

    init(load: @escaping () async throws -> AdvancedFeaturesResponse,
         set: @escaping (_ key: String, _ enabled: Bool) async throws -> AdvancedFeature) {
        self.load = load
        self.set = set
    }

    func refresh() async {
        do {
            features = try await load().features
            error = nil
        } catch {
            // Never cleared by a later successful *load* alone if the failure was a
            // write: the user needs to see why their change did not take.
            self.error = readable(error)
        }
        loaded = true
    }

    func apply(_ key: String, enabled: Bool) async {
        busyKey = key
        defer { busyKey = nil }
        do {
            let updated = try await set(key, enabled)
            if let index = features.firstIndex(where: { $0.key == key }) {
                features[index] = updated
            }
            error = nil
        } catch {
            // Leave `features` untouched: the row keeps showing what the backend last
            // said, which is the truth, rather than the value the user clicked.
            self.error = readable(error)
        }
    }

    private func readable(_ error: Error) -> String {
        (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
    }
}

// MARK: - View

struct AdvancedFeaturesSettings: View {
    @ObservedObject var model: AdvancedFeaturesViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.section) {
            header

            if let error = model.error {
                Notice(kind: .error, message: error)
            }

            ForEach(model.features) { feature in
                FeatureRow(feature: feature, busy: model.busyKey == feature.key) { enabled in
                    Task { await model.apply(feature.key, enabled: enabled) }
                }
            }

            if model.features.isEmpty && model.loaded {
                Text("No advanced capabilities are reported by this backend.")
                    .font(V.Font.body)
                    .foregroundStyle(V.textSecondary)
            }
        }
        .task { await model.refresh() }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text("Advanced Features")
                .font(V.Font.pageTitle)
            Text("Optional capabilities that change how commands are interpreted and run. "
                 + "Each one is off until you turn it on, and turning it off again restores "
                 + "the previous behavior.")
                .font(V.Font.body)
                .foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: - Row

private struct FeatureRow: View {
    let feature: AdvancedFeature
    let busy: Bool
    let onToggle: (Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack(alignment: .firstTextBaseline) {
                Text(feature.label).font(V.Font.cardTitle)
                Spacer(minLength: V.Space.m)
                StatusPill(kind: pillKind, text: pillText)
            }

            Text(feature.description)
                .font(V.Font.body)
                .foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)

            if !feature.accepted {
                Notice(kind: .warning,
                       message: "This capability has not passed its acceptance suite. "
                           + "It may change how commands behave and is not yet proven end to end.")
            }

            control

            if feature.restart_required {
                Notice(kind: .warning,
                       message: "Saved, but not active yet. This backend loads feature settings at "
                           + "startup, so it must restart before the change takes effect. Until then "
                           + "it will keep using the previous setting.")
            }

            if !feature.reason.isEmpty {
                Text(feature.reason)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textTertiary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            ForEach(feature.blockers, id: \.self) { blocker in
                Text("• \(blocker)")
                    .font(V.Font.caption)
                    .foregroundStyle(V.danger)
            }
        }
        .padding(V.Space.l)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
        .overlay(RoundedRectangle(cornerRadius: V.Radius.card).strokeBorder(V.border))
    }

    @ViewBuilder
    private var control: some View {
        if feature.isToggleable {
            HStack(spacing: V.Space.m) {
                Toggle(isOn: Binding(
                    // The toggle shows the *effective* value, not the stored one: with a
                    // restart pending, showing the stored value would claim the feature
                    // is already running. `preference` is what the next save compares to.
                    get: { feature.effective },
                    set: { onToggle($0) }
                )) {
                    Text("Enabled").font(V.Font.label)
                }
                .toggleStyle(.switch)
                .disabled(busy)

                if busy { ProgressView().controlSize(.small) }

                if feature.preference == nil {
                    Text("Never changed from the default")
                        .font(V.Font.caption)
                        .foregroundStyle(V.textTertiary)
                }
            }
        } else {
            // A control that cannot take effect is not offered. The variable is named so
            // the person knows where the decision actually lives.
            HStack(spacing: V.Space.xs) {
                Image(systemName: "lock.fill").font(.system(size: 10, weight: .semibold))
                Text("Controlled by an environment variable; change it there and restart.")
                    .font(V.Font.caption)
            }
            .foregroundStyle(V.textTertiary)
        }
    }

    private var pillKind: StatusKind {
        switch feature.state {
        case "enabled": return .connected
        case "awaiting_restart": return .pending
        case "blocked": return .error
        case "unsupported": return .idle
        default: return .idle
        }
    }

    private var pillText: String {
        switch feature.state {
        case "enabled": return "Enabled"
        case "disabled": return "Disabled"
        case "awaiting_restart": return "Enabled — restart required"
        case "blocked": return "Blocked"
        case "unsupported": return "Unsupported"
        default: return feature.state.capitalized
        }
    }
}
