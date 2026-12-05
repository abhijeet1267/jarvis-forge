import SwiftUI

/// The two choices that shape an answer, with real read and write.
///
/// This exists because both were *reportable and unchangeable*: the backend had
/// `response_depth` and `memory_recall_mode`, Settings listed them, and nothing
/// could set either. A control that cannot change anything is worse than no
/// control, so this panel refuses to render a choice it cannot confirm from the
/// server — no optimistic switch.
///
/// Behaviour that matters:
///
/// * **The value shown is the server's**, re-read after every write. An
///   optimistic toggle would show success for a refused write.
/// * **A refusal is shown in words.** A pinned-by-environment 409 is not a
///   network error and must not read as one; it names the variable in the way.
/// * **The write is disabled while in flight**, so a double click cannot send two
///   competing values.
struct ResponsePreferencesPanel: View {
    @State private var choices: [APIModels.ResponsePreference] = []
    @State private var loading = true
    @State private var errorMessage: String?
    @State private var savingKey: String?

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            if let errorMessage {
                Notice(kind: .warning, message: errorMessage)
            }

            if loading && choices.isEmpty {
                LoadingRow(text: "Reading response settings…")
            } else {
                ForEach(choices) { choice in
                    row(choice)
                }
            }
        }
        .task { await load() }
    }

    private func row(_ choice: APIModels.ResponsePreference) -> some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text(title(for: choice.key))
                .font(V.Font.label)
                .foregroundStyle(V.text)
            Text(explanation(for: choice.key))
                .font(V.Font.caption)
                .foregroundStyle(V.textTertiary)
                .fixedSize(horizontal: false, vertical: true)

            Picker("", selection: Binding(
                get: { choice.value },
                set: { newValue in
                    Task { await save(choice.key, newValue) }
                }
            )) {
                ForEach(choice.values, id: \.self) { value in
                    Text(label(for: value)).tag(value)
                }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .disabled((choice.pinned_by_environment ?? false) || savingKey == choice.key)

            if choice.pinned_by_environment == true {
                Text("Fixed by \(choice.pinned_by ?? "environment"). Remove it to change this here.")
                    .font(V.Font.caption)
                    .foregroundStyle(V.textTertiary)
            } else if savingKey == choice.key {
                Text("Saving…")
                    .font(V.Font.caption)
                    .foregroundStyle(V.textTertiary)
            }
        }
        .padding(.vertical, V.Space.xs)
    }

    private func title(for key: String) -> String {
        key == "response_depth" ? "Answer detail" : "Memory recall"
    }

    private func explanation(for key: String) -> String {
        if key == "response_depth" {
            return "How much structure an answer is asked to have. This changes the "
                 + "instructions the model receives; it never shortens required code or steps."
        }
        return "How much long-term memory is retrieved for a turn. Off stops retrieval "
             + "without deleting anything. Project focuses on the selected project."
    }

    private func label(for value: String) -> String {
        value.prefix(1).uppercased() + value.dropFirst()
    }

    private func load() async {
        loading = true
        defer { loading = false }
        do {
            let reply: APIModels.ResponsePreferenceList =
                try await APIClient.shared.get("/ai/response-preferences")
            choices = reply.choices
            errorMessage = nil
        } catch {
            errorMessage = "Could not read response settings: \(error.localizedDescription)"
        }
    }

    private func save(_ key: String, _ value: String) async {
        guard savingKey == nil else { return }
        savingKey = key
        defer { savingKey = nil }
        do {
            let _: APIModels.ResponsePreferenceSaveReply =
                try await APIClient.shared.put("/ai/response-preferences/\(key)",
                                               body: APIModels.ResponsePreferenceWrite(value: value))
            // Re-read rather than trusting the write: the panel must show what
            // the process reports, not what it attempted.
            await load()
        } catch {
            errorMessage = "Could not change \(title(for: key).lowercased()): "
                         + error.localizedDescription
            // Re-read too: a failed write leaves the old value in force, and the
            // picker must snap back rather than showing the value that was refused.
            await load()
        }
    }
}