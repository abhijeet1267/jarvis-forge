import Foundation

// MARK: - Models

extension APIModels {

    /// One stored reference, as `PaperStore.as_dict()` serialises it.
    ///
    /// Defined here rather than in APIModels.swift because the research screen
    /// owns this model. Only the fields the screen reads are modelled: the
    /// decoder ignores keys it does not know, while a modelled key the route
    /// stops sending fails loudly — which is the wanted behaviour for these.
    struct Paper: Codable, Identifiable, Equatable {
        let paper_id: String
        let title: String
        /// Always an array on the wire, even for a single author.
        let authors: [String]
        /// `null` when unknown; the store writes None, not 0.
        let year: Int?
        let url: String
        /// "user" for a hand-added reference, else the search backend's name.
        let source_backend: String

        var id: String { paper_id }
    }
}

// MARK: - Research endpoints

extension APIClient {

    /// The references the backend has stored.
    ///
    /// `GET /papers` answers `{"stats": {...}, "papers": [...]}` — the wrapper
    /// is decoded, never a bare array. `stats` is deliberately not modelled:
    /// this screen does not render it, and pinning its shape here would make a
    /// stats change break the list.
    func papers(projectID: String = "") async throws -> [APIModels.Paper] {
        struct Reply: Codable { let papers: [APIModels.Paper] }
        var path = "/papers"
        if !projectID.isEmpty {
            let encoded = projectID.addingPercentEncoding(
                withAllowedCharacters: .urlQueryAllowed) ?? projectID
            path += "?project_id=\(encoded)"
        }
        let reply: Reply = try await get(path, as: Reply.self)
        return reply.papers
    }

    /// Store a reference by hand (`POST /papers`).
    ///
    /// The backend splits `authors` on commas itself, records the entry as
    /// unverified and attributes it to "user". A `year` of 0 means unknown:
    /// the route maps `body.year or None`. The returned object is the stored
    /// row, not an echo of the request.
    @discardableResult
    func addPaper(title: String, authors: String = "", year: Int = 0,
                  url: String = "", projectID: String = "") async throws -> APIModels.Paper {
        struct Body: Encodable {
            let title: String
            let authors: String
            let year: Int
            let url: String
            let project_id: String
        }
        return try await post("/papers",
                              body: Body(title: title, authors: authors, year: year,
                                         url: url, project_id: projectID),
                              as: APIModels.Paper.self)
    }

    /// Remove a stored paper.
    ///
    /// There is no `DELETE /papers/{id}` route; the backend's forget route is
    /// `POST /papers/{id}/forget`, and it answers 404 with a `detail` for an
    /// unknown id. It only answers `deleted: true` after the row was removed,
    /// so anything else is reported as a failure rather than shown as a
    /// successful delete. The id is passed raw: `makeRequest` percent-encodes
    /// the path exactly once, and pre-encoding here would double-encode it.
    func forgetPaper(_ paperID: String) async throws {
        struct Reply: Codable { let deleted: Bool? }
        let reply: Reply = try await post("/papers/\(paperID)/forget",
                                          body: Optional<String>.none, as: Reply.self)
        guard reply.deleted == true else {
            throw APIError.httpError(
                500, "The backend answered without confirming the paper was deleted.")
        }
    }
}