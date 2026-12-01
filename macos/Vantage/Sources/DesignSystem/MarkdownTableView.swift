import SwiftUI

/// A Markdown table, rendered as a real table.
///
/// A wide table scrolls horizontally instead of squeezing columns to unreadable
/// widths — the brief is explicit that a table must not be forced into the window.
/// Alignment comes from the source's `:---` markers, so a numeric column a model
/// right-aligned stays right-aligned and its digits line up.
struct MarkdownTableView: View {
    let data: TableData

    /// Cells are laid out on a grid so rows share column widths. `gridCellColumns`
    /// is not available at this deployment target, so the widths are derived once
    /// from the widest cell per column.
    private var columnCount: Int { data.header.count }

    var body: some View {
        ScrollView(.horizontal, showsIndicators: true) {
            VStack(alignment: .leading, spacing: 0) {
                headerRow
                ForEach(Array(data.rows.enumerated()), id: \.offset) { _, row in
                    Rectangle().fill(V.border).frame(height: 1)
                    rowView(row)
                }
            }
            .padding(.vertical, 2)
            .background(V.surface)
            .clipShape(RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                    .strokeBorder(V.border, lineWidth: 1)
            )
        }
    }

    private var headerRow: some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(Array(data.header.enumerated()), id: \.offset) { index, cell in
                cellView(cell, isHeader: true, alignment: alignment(at: index))
                if index < data.header.count - 1 {
                    Rectangle().fill(V.border).frame(width: 1)
                }
            }
        }
        .background(V.surfaceAlt)
    }

    private func rowView(_ row: [AttributedString]) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(Array(row.enumerated()), id: \.offset) { index, cell in
                cellView(cell, isHeader: false, alignment: alignment(at: index))
                if index < row.count - 1 {
                    Rectangle().fill(V.border).frame(width: 1)
                }
            }
        }
    }

    private func cellView(_ cell: AttributedString,
                          isHeader: Bool,
                          alignment: TableData.Alignment) -> some View {
        Text(cell)
            .font(isHeader ? V.Font.label.weight(.semibold) : V.Font.body)
            .foregroundStyle(isHeader ? V.text : V.textSecondary)
            .multilineTextAlignment(textAlignment(alignment))
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, V.Space.s + 2)
            .padding(.vertical, 6)
            .frame(width: columnWidth,
                   alignment: frameAlignment(alignment))
    }

    /// Every column gets the same width: a fixed generous measure that keeps a
    /// wide value (a path, a JSON blob) readable while still allowing the whole
    /// table to scroll. Deriving per-column widths from content would need a
    /// text measurement pass per render, which is the kind of work that makes a
    /// long answer lag while scrolling.
    private let columnWidth: CGFloat = 168

    private func alignment(at index: Int) -> TableData.Alignment {
        index < data.alignments.count ? data.alignments[index] : .leading
    }

    private func textAlignment(_ a: TableData.Alignment) -> TextAlignment {
        switch a {
        case .leading: return .leading
        case .center: return .center
        case .trailing: return .trailing
        }
    }

    private func frameAlignment(_ a: TableData.Alignment) -> Alignment {
        switch a {
        case .leading: return .leading
        case .center: return .center
        case .trailing: return .trailing
        }
    }
}