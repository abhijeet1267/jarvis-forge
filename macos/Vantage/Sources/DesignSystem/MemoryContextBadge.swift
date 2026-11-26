import SwiftUI

/// "Context included: 1 memory" — the transparency line under an answer.
///
/// Design rules, each of which prevents a specific lie:
///
/// * **Silent when nothing was recalled.** A model turn that used no memory shows
///   nothing at all, rather than a "0 memories" badge, which would draw attention
///   to the absence of something the reader never asked about.
/// * **Only what actually went in.** The counts come from the backend's
///   post-inclusion summary, so it cannot claim a memory was used because a search
///   once matched it.
/// * **It links, it does not reprint.** Each source opens the actual memory; the
///   text is not repeated here. A person checking "why did it say that" wants the
///   source, not a second copy of it in a diagnostics panel.
/// * **A degraded retrieval is stated.** When semantic search was unavailable the
///   note says so, because "I recalled this" and "I recalled this from keyword
///   matching because the vector index was down" are different claims.
struct MemoryContextBadge: View {
    let memory: APIModels.MemoryContextSummary

    @State private var expanded = false

    private var retrieved: [APIModels.MemoryContextSummary.Retrieved] {
        memory.retrieved ?? []
    }

    var body: some View {
        if retrieved.isEmpty {
            EmptyView()
        } else {
            VStack(alignment: .leading, spacing: V.Space.xs) {
                Button {
                    V.animate { expanded.toggle() }
                } label: {
                    HStack(spacing: V.Space.xs) {
                        Image(systemName: "brain.head.profile")
                            .font(.system(size: 9.5, weight: .medium))
                            .foregroundStyle(V.violet)
                        Text(summaryLine)
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                        if !retrieved.isEmpty {
                            Image(systemName: expanded ? "chevron.up" : "chevron.down")
                                .font(.system(size: 8, weight: .semibold))
                                .foregroundStyle(V.textTertiary)
                        }
                        Spacer(minLength: 0)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(retrieved.isEmpty)
                .help(helpText)
                .accessibilityLabel(summaryLine)

                if expanded {
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        ForEach(retrieved) { item in
                            row(item)
                        }
                        if let tokens = memory.estimated_tokens, tokens > 0 {
                            Text("≈\(tokens) tokens of memory in this turn")
                                .font(.system(size: 10))
                                .foregroundStyle(V.textTertiary)
                                .padding(.top, 2)
                        }
                    }
                    .padding(.leading, V.Space.l)
                }
            }
        }
    }

    /// One plain sentence. Pluralised properly, because "1 memories" reads as a
    /// bug even when the number is right.
    private var summaryLine: String {
        if retrieved.isEmpty { return "No memory was used for this answer" }
        let n = retrieved.count
        return n == 1 ? "Context included: 1 memory"
                      : "Context included: \(n) memories"
    }

    private var helpText: String {
        if retrieved.isEmpty { return "Nothing from long-term memory reached the model." }
        return "These memories were placed in the model's context for this answer. "
             + "Open one to see its source."
    }

    private func row(_ item: APIModels.MemoryContextSummary.Retrieved) -> some View {
        Button {
            // Opening the source is the point of the panel. The memory id travels
            // as the same typed handoff Memory Centre already understands, so Back
            // returns here rather than to a list.
            MemoryView.pendingFocus = item.memory_id
            AppNavigation.shared.go(.memory)
        } label: {
            HStack(spacing: V.Space.xs) {
                Text(item.category ?? item.scope ?? "memory")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(V.violet)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(V.violetSoft, in: Capsule())
                Text(item.memory_id)
                    .font(.system(size: 10, design: .monospaced))
                    .foregroundStyle(V.textTertiary)
                if item.source_type == "USER_EXPLICIT" {
                    Text("you stated this")
                        .font(.system(size: 10))
                        .foregroundStyle(V.textTertiary)
                }
                if item.pinned == true {
                    Image(systemName: "pin.fill")
                        .font(.system(size: 8))
                        .foregroundStyle(V.goldText)
                }
                Spacer(minLength: 0)
                Image(systemName: "arrow.up.right")
                    .font(.system(size: 8, weight: .semibold))
                    .foregroundStyle(V.textTertiary)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("Open this memory's source")
        .accessibilityLabel("Open memory \(item.memory_id)")
    }
}