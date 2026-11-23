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
        /// The stored abstract, or "" when none was captured. Optional so a
        /// route that omits it decodes rather than failing the whole list.
        let abstract: String?
        /// The linked project, or `null` when unlinked.
        let project_id: String?

        var id: String { paper_id }
    }

    /// One research note, as `ResearchNote.as_dict()` serialises it.
    ///
    /// `claim_type` is the machine value (`source_fact`, `interpretation`,
    /// `hypothesis`, `unresolved`); `claim_label` is the display string the
    /// store already decided on, so the screen does not re-derive it.
    struct ResearchNote: Codable, Identifiable, Equatable {
        let note_id: String
        let claim: String
        let claim_type: String
        let claim_label: String
        let topic: String
        let project_id: String?
        let paper_id: String?
        let evidence: String
        let added_at: String?

        var id: String { note_id }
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

    // MARK: - Extraction and linking

    /// What one extraction call answered.
    ///
    /// `abstract_stored` matters as much as the items: an empty list over no
    /// abstract means "nothing to scan", not "the paper states no method", and
    /// `message` is the backend's own sentence saying which it is.
    struct PaperExtraction: Codable, Equatable {
        let paper_id: String
        let title: String
        let abstract_stored: Bool
        let message: String
        let methods: [String]?
        let limitations: [String]?

        var items: [String] { methods ?? limitations ?? [] }
    }

    /// Sentences in the stored abstract that describe the approach.
    ///
    /// Mirrors the `extract_paper_methods` tool. This is cue-based extraction
    /// over the stored abstract — never a generated summary — so the returned
    /// strings are the paper's own sentences.
    func extractPaperMethods(_ paperID: String) async throws -> PaperExtraction {
        try await post("/papers/\(paperID)/extract-methods",
                       body: Optional<String>.none, as: PaperExtraction.self)
    }

    /// Sentences in the stored abstract that state limits or assumptions.
    func extractPaperLimitations(_ paperID: String) async throws -> PaperExtraction {
        try await post("/papers/\(paperID)/extract-limitations",
                       body: Optional<String>.none, as: PaperExtraction.self)
    }

    /// Link a stored paper to an existing project.
    ///
    /// The route validates the project exists and refuses an unknown id with a
    /// 400; the returned row is the persisted paper, so the linked project id
    /// comes from the backend rather than being echoed locally.
    @discardableResult
    func linkPaperToProject(_ paperID: String, projectID: String) async throws -> APIModels.Paper {
        struct Body: Encodable { let project_id: String }
        return try await post("/papers/\(paperID)/project",
                              body: Body(project_id: projectID),
                              as: APIModels.Paper.self)
    }

    /// The notes attached to one paper.
    func researchNotes(paperID: String) async throws -> [APIModels.ResearchNote] {
        struct Reply: Codable { let notes: [APIModels.ResearchNote] }
        let encoded = paperID.addingPercentEncoding(
            withAllowedCharacters: .urlQueryAllowed) ?? paperID
        let reply: Reply = try await get("/research/notes?paper_id=\(encoded)", as: Reply.self)
        return reply.notes
    }

    /// Record a research note. `claim_type` must be one of the backend's
    /// `CLAIM_TYPES` (`source_fact`, `interpretation`, `hypothesis`,
    /// `unresolved`); an unlinked `source_fact` is downgraded to an
    /// interpretation by the store, and the returned note says what happened.
    @discardableResult
    func addResearchNote(claim: String, claimType: String, paperID: String = "",
                         projectID: String = "") async throws -> APIModels.ResearchNote {
        struct Body: Encodable {
            let claim: String
            let claim_type: String
            let paper_id: String
            let project_id: String
        }
        return try await post("/research/notes",
                              body: Body(claim: claim, claim_type: claimType,
                                         paper_id: paperID, project_id: projectID),
                              as: APIModels.ResearchNote.self)
    }
}