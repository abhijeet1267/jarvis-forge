import Foundation

// MARK: - Models

extension APIModels {

    /// One row of the Owner Acceptance Center checklist.
    ///
    /// Mirrors the dict `jarvis/api/acceptance_routes.py::_item` builds, exactly:
    /// every item is `{"id", "label", "status", "detail", "owner_action"}` and
    /// all five are always present (the route emits `owner_action: ""` rather
    /// than omitting it). `status` is one of `ok`, `action_required`,
    /// `blocked_external`, `unknown`; the enum decodes a status this build does
    /// not know as `.unrecognized`, which the view draws as neutral, so a newer
    /// backend can add a status without this screen painting it as success.
    struct AcceptanceItem: Codable, Identifiable, Equatable {
        let id: String
        let label: String
        let status: String
        let detail: String
        let owner_action: String

        var kind: AcceptanceStatus { AcceptanceStatus(wire: status) }
    }

    /// The four statuses the route documents, plus "something newer".
    enum AcceptanceStatus: Equatable {
        case ok
        case actionRequired
        case blockedExternal
        case unknown
        /// A status string this build does not recognise. Kept distinct so the
        /// view can draw it neutrally rather than guessing it means success.
        case unrecognized(String)

        init(wire: String) {
            switch wire {
            case "ok": self = .ok
            case "action_required": self = .actionRequired
            case "blocked_external": self = .blockedExternal
            case "unknown": self = .unknown
            default: self = .unrecognized(wire)
            }
        }

        var wire: String {
            switch self {
            case .ok: return "ok"
            case .actionRequired: return "action_required"
            case .blockedExternal: return "blocked_external"
            case .unknown: return "unknown"
            case .unrecognized(let raw): return raw
            }
        }
    }

    /// `GET /acceptance/center` as `build_report()` returns it.
    ///
    /// `counts` is a map keyed by status wire value; `owner_summary` is the
    /// backend's own sentence, never re-derived here. Both are optional on the
    /// decode so a partial/older payload still renders the items rather than
    /// failing the whole screen, but a nil `counts` is displayed as "not
    /// reported" rather than as zeroes.
    struct AcceptanceCenter: Codable, Equatable {
        let schema: String
        let items: [AcceptanceItem]
        let counts: [String: Int]?
        let owner_summary: String?

        /// The documented total, summed from `items`, or nil when the payload
        /// was empty.
        var itemCount: Int { items.count }
    }
}

// MARK: - Endpoint

extension APIClient {

    /// The owner's checklist, each row from a real probe on the backend.
    ///
    /// `GET /acceptance/center` is authenticated like every other route, so
    /// this rides the same `makeRequest` (token + Origin) as the rest of the
    /// app. The route runs its probes off the event loop and every probe is
    /// bounded, but a first microphone measurement can legitimately take a few
    /// seconds, so the caller is given the standard 8s request timeout rather
    /// than a shorter one; a timeout surfaces as a real error and the view
    /// offers Refresh instead of inventing a status.
    func acceptanceCenter() async throws -> APIModels.AcceptanceCenter {
        try await get("/acceptance/center", as: APIModels.AcceptanceCenter.self)
    }
}
