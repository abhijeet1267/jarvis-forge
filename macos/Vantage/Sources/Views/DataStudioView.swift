import SwiftUI
import UniformTypeIdentifiers

/// Data Studio: import a CSV/XLSX, inspect its typed shape, and run the
/// deterministic statistics the backend already computes.
///
/// There is no new data-processing code here. Every number shown is the result
/// of `POST /data-studio/import` and `POST /data-studio/analyze`, which delegate
/// to `jarvis/data/importers.py` and `jarvis/data/analysis.py`. The screen's job
/// is to make those real routes operable, and to keep the source values, the
/// derived statistics and any empty/failed state visibly distinct.
struct DataStudioView: View {

    @State private var dataset: DS.Dataset?
    @State private var column: String = ""
    @State private var result: DS.AnalyzeResult?
    @State private var isImporting = false
    @State private var isAnalyzing = false
    @State private var errorMessage: String?
    @State private var showImporter = false
    @State private var isExporting = false
    @State private var exportNote: String?

    private let api = APIClient.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                PageHeader(title: "Data Studio",
                           subtitle: "Import a dataset and compute real statistics.") {
                    Button {
                        showImporter = true
                    } label: {
                        Label("Import dataset", systemImage: "square.and.arrow.down")
                    }
                    .disabled(isImporting)
                }

                if let error = errorMessage {
                    ErrorBanner(message: error)
                }

                if let dataset {
                    datasetCard(dataset)
                    analysisCard(dataset)
                    if let result {
                        resultsCard(result)
                    }
                } else if !isImporting {
                    EmptyState(symbol: "tablecells",
                               title: "No dataset loaded",
                               message: "Import a .csv or .xlsx file to preview its typed "
                                   + "columns and run deterministic statistics on one of them.")
                }
            }
            .padding(V.Space.gutter)
        }
        .background(V.background)
        .fileImporter(isPresented: $showImporter,
                      allowedContentTypes: [.commaSeparatedText, .spreadsheet,
                                            UTType(filenameExtension: "xlsx") ?? .data],
                      allowsMultipleSelection: false) { outcome in
            switch outcome {
            case .success(let urls):
                if let url = urls.first { Task { await importDataset(url) } }
            case .failure(let error):
                errorMessage = "Could not open the file: \(error.localizedDescription)"
            }
        }
    }

    // MARK: - Dataset

    private func datasetCard(_ ds: DS.Dataset) -> some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            HStack {
                Text(ds.name).font(V.Font.cardTitle).foregroundStyle(V.text)
                Spacer()
                Text("\(ds.rowCount) rows · \(ds.headers.count) columns")
                    .font(V.Font.caption).foregroundStyle(V.textSecondary)
            }
            if !ds.diagnosticsSummary.isEmpty {
                Text(ds.diagnosticsSummary)
                    .font(V.Font.caption).foregroundStyle(V.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }
            ScrollView(.horizontal, showsIndicators: true) {
                VStack(alignment: .leading, spacing: 0) {
                    HStack {
                        ForEach(ds.headers, id: \.self) { h in
                            Text(h).font(V.Font.label.weight(.semibold))
                                .frame(minWidth: 90, alignment: .leading)
                                .padding(V.Space.xs)
                        }
                    }
                    Divider()
                    ForEach(Array(ds.preview.prefix(8).enumerated()), id: \.offset) { _, row in
                        HStack {
                            ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                                Text(cell.display)
                                    .font(V.Font.mono)
                                    .foregroundStyle(V.textSecondary)
                                    .frame(minWidth: 90, alignment: .leading)
                                    .padding(V.Space.xs)
                            }
                        }
                    }
                }
            }
        }
        .padding(V.Space.m)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
    }

    // MARK: - Analysis

    private func analysisCard(_ ds: DS.Dataset) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            SectionHeader("Analyze a column")
            HStack(spacing: V.Space.m) {
                Picker("Column", selection: $column) {
                    Text("Choose…").tag("")
                    ForEach(ds.columns.filter { $0.dominant == "number" }, id: \.name) { col in
                        Text(col.name).tag(col.name)
                    }
                }
                .frame(maxWidth: 260)
                Button {
                    Task { await analyze(ds.datasetId) }
                } label: {
                    Label("Analyze", systemImage: "function")
                }
                .disabled(column.isEmpty || isAnalyzing)
                if isAnalyzing { ProgressView().controlSize(.small) }
                Spacer()
            }
            Text("Only numeric columns run the deterministic statistics. Imported text "
                 + "is never executed as a formula.")
                .font(V.Font.caption).foregroundStyle(V.textTertiary)
        }
        .padding(V.Space.m)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
    }

    private func resultsCard(_ r: DS.AnalyzeResult) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            SectionHeader("Results — \(r.column)")
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 150))], spacing: V.Space.s) {
                ForEach(r.statRows, id: \.0) { key, value in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(key).font(V.Font.caption).foregroundStyle(V.textTertiary)
                        Text(value).font(V.Font.monoBody).foregroundStyle(V.text)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(V.Space.s)
                    .background(V.surfaceAlt, in: RoundedRectangle(cornerRadius: V.Radius.control))
                }
            }
            if r.rowsBefore != nil && r.rowsAfter != r.rowsBefore {
                Text("Filtered: \(r.rowsAfter ?? 0) of \(r.rowsBefore ?? 0) rows.")
                    .font(V.Font.caption).foregroundStyle(V.textSecondary)
            }
            HStack(spacing: V.Space.s) {
                Button {
                    Task { await export(r) }
                } label: {
                    HStack(spacing: V.Space.xs) {
                        if isExporting { ProgressView().controlSize(.small) }
                        Label("Export workbook", systemImage: "square.and.arrow.down")
                    }
                }
                .buttonStyle(VSecondaryButtonStyle())
                .disabled(isExporting)
                Spacer()
            }
            if let note = exportNote {
                Text(note).font(V.Font.caption).foregroundStyle(V.textSecondary)
            }
        }
        .padding(V.Space.m)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
    }

    // MARK: - Actions

    private func importDataset(_ url: URL) async {
        isImporting = true; errorMessage = nil; result = nil
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        do {
            let ds = try await api.upload("/data-studio/import", fileURL: url,
                                          fileName: url.lastPathComponent,
                                          mimeType: "application/octet-stream",
                                          as: DS.Dataset.self)
            dataset = ds
            column = ds.columns.first(where: { $0.dominant == "number" })?.name ?? ""
        } catch {
            errorMessage = "Import failed: \(error.localizedDescription)"
        }
        isImporting = false
    }

    private func analyze(_ datasetId: String) async {
        isAnalyzing = true; errorMessage = nil
        do {
            result = try await api.post("/data-studio/analyze",
                                        body: DS.AnalyzeRequest(dataset_id: datasetId,
                                                                column: column),
                                        as: DS.AnalyzeResult.self)
        } catch {
            errorMessage = "Analysis failed: \(error.localizedDescription)"
        }
        isAnalyzing = false
    }

    /// Write the analyzed dataset to a real .xlsx on disk. The backend builds
    /// the workbook (Data + Analysis sheets) and returns its path; nothing is
    /// fabricated client-side.
    private func export(_ r: DS.AnalyzeResult) async {
        isExporting = true; errorMessage = nil; exportNote = nil
        defer { isExporting = false }
        guard let ds = dataset else { return }
        do {
            let reply = try await api.post("/data-studio/export",
                                           body: DS.ExportRequest(dataset_id: ds.datasetId,
                                                                  title: "Data Studio export"),
                                           as: DS.ExportResult.self)
            if reply.ok, let path = reply.path {
                exportNote = "Wrote \(reply.asset?.filename ?? "workbook") to \(path)"
            } else {
                errorMessage = "Export did not produce a file."
            }
        } catch {
            errorMessage = "Export failed: \(error.localizedDescription)"
        }
    }
}

// MARK: - Wire types (mirror jarvis/api/data_studio_routes.py)

enum DS {
    struct Dataset: Decodable {
        let datasetId: String
        let name: String
        let format: String
        let headers: [String]
        let rowCount: Int
        let preview: [[DSCell]]
        let columns: [DSColumn]
        let diagnostics: [String: DSAny]?

        enum CodingKeys: String, CodingKey {
            case datasetId = "dataset_id", name, format, headers
            case rowCount = "row_count", preview, columns, diagnostics
        }

        var diagnosticsSummary: String {
            guard let diagnostics else { return "" }
            return diagnostics
                .filter { !($0.value.display == "0" || $0.value.display.isEmpty) }
                .sorted { $0.key < $1.key }
                .map { "\($0.key): \($0.value.display)" }
                .joined(separator: " · ")
        }
    }

    struct DSColumn: Decodable {
        let name: String
        let dominant: String
    }

    struct AnalyzeRequest: Encodable {
        let dataset_id: String
        let column: String
    }

    struct ExportRequest: Encodable {
        let dataset_id: String
        let title: String
    }

    struct ExportResult: Decodable {
        let ok: Bool
        let path: String?
        let asset: ExportAsset?
    }

    struct ExportAsset: Decodable {
        let filename: String?
    }

    struct AnalyzeResult: Decodable {
        let column: String
        let stats: [String: DSAny]?
        let rowsBefore: Int?
        let rowsAfter: Int?

        enum CodingKeys: String, CodingKey {
            case column, stats
            // The backend emits rows_total (before filtering) and rows_used
            // (after). The view previously decoded rows_before/rows_after,
            // which never arrived, so the "Filtered: X of Y" line could never
            // display (measured 2026-12-03).
            case rowsBefore = "rows_total", rowsAfter = "rows_used"
        }

        /// Flattened statistic rows for display, numeric values formatted.
        var statRows: [(String, String)] {
            (stats ?? [:]).sorted { $0.key < $1.key }.map { ($0.key, $0.value.display) }
        }
    }
}

/// A cell that may be a string, number, bool or null.
struct DSCell: Decodable {
    let display: String
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { display = s }
        else if let i = try? c.decode(Int.self) { display = String(i) }
        else if let d = try? c.decode(Double.self) {
            display = d == d.rounded() ? String(Int(d)) : String(d)
        }
        else if let b = try? c.decode(Bool.self) { display = b ? "true" : "false" }
        else if c.decodeNil() { display = "" }
        else { display = "?" }
    }
}

struct DSAny: Decodable {
    let display: String
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { display = s }
        else if let i = try? c.decode(Int.self) { display = String(i) }
        else if let d = try? c.decode(Double.self) {
            display = d == d.rounded() ? String(Int(d)) : String(format: "%.4g", d)
        }
        else if let b = try? c.decode(Bool.self) { display = b ? "true" : "false" }
        else { display = "—" }
    }
}
