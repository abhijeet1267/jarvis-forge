import Foundation

// MARK: - M3 Grounded Multimodal Screen & Browser Workflow Wire Models

extension APIModels {

    struct GroundedElement: Codable, Identifiable, Equatable {
        let element_id: String
        let source: String
        let role: String
        let label: String
        let value: String?
        let bounds: [Double]?
        let center: [Double]?
        let window_id: Int?
        let application: String?
        let selector: String?
        let enabled: Bool?

        var id: String { element_id }
    }

    struct GroundedObservation: Codable, Equatable {
        let surface: String
        let application: String
        let window_id: Int?
        let url: String
        let title: String
        let element_count: Int
        let elements: [GroundedElement]
        let captured_at: Double
        let state_hash: String
    }

    struct GroundedCandidate: Codable, Identifiable, Equatable {
        let confidence: Double
        let element_id: String
        let source: String
        let role: String
        let label: String
        let center: [Double]?
        let selector: String?

        var id: String { element_id }
    }

    struct GroundingMatch: Codable, Equatable {
        let status: String
        let query: String
        let target: GroundedElement?
        let confidence: Double
        let candidates: [GroundedCandidate]?
        let reason: String
        let state_hash: String?
    }

    struct GroundedStepInput: Encodable, Equatable {
        let action: String
        let target: String
        let role: String
        let text: String
        let expect_state_changed: Bool

        init(action: String, target: String = "", role: String = "", text: String = "", expect_state_changed: Bool = true) {
            self.action = action
            self.target = target
            self.role = role
            self.text = text
            self.expect_state_changed = expect_state_changed
        }
    }

    struct GroundedStepReceipt: Codable, Identifiable, Equatable {
        let step_index: Int
        let action: String
        let target: String
        let status: String
        let verified: Bool
        let grounded: GroundingMatch?
        let before_hash: String
        let after_hash: String
        let detail: String
        let duration_ms: Int

        var id: Int { step_index }
    }

    struct GroundedWorkflowResult: Codable, Equatable {
        let ok: Bool
        let dry_run: Bool
        let steps_total: Int
        let steps_completed: Int
        let total_ms: Int
        let receipts: [GroundedStepReceipt]
        let needs_confirmation: Bool?
        let confirmation_id: String?
        let workflow_hash: String?
        let status: String?
        let reason: String?
    }
}

// MARK: - M3 Grounded Desktop Endpoints

extension APIClient {

    /// Capture a unified screen/browser observation with a deterministic `state_hash`.
    func groundedObserve(
        application: String = "",
        windowID: Int? = nil,
        liveInspect: Bool = true,
        depth: Int = 6
    ) async throws -> APIModels.GroundedObservation {
        struct Body: Encodable {
            let application: String
            let window_id: Int?
            let live_inspect: Bool
            let depth: Int
        }
        return try await post(
            "/desktop/grounded/observe",
            body: Body(application: application, window_id: windowID, live_inspect: liveInspect, depth: depth),
            as: APIModels.GroundedObservation.self
        )
    }

    /// Ground a natural-language UI target without acting (returns ranked candidates on ambiguity).
    func groundedResolve(
        query: String,
        application: String = "",
        windowID: Int? = nil,
        role: String = "",
        liveInspect: Bool = true
    ) async throws -> APIModels.GroundingMatch {
        struct Body: Encodable {
            let query: String
            let application: String
            let window_id: Int?
            let role: String
            let live_inspect: Bool
        }
        return try await post(
            "/desktop/grounded/resolve",
            body: Body(query: query, application: application, window_id: windowID, role: role, live_inspect: liveInspect),
            as: APIModels.GroundingMatch.self
        )
    }

    /// Preview (default `dryRun: true`) or execute an approval-gated live grounded workflow.
    func groundedWorkflow(
        steps: [APIModels.GroundedStepInput],
        application: String = "",
        windowID: Int? = nil,
        dryRun: Bool = true,
        liveInspect: Bool = true,
        confirmationID: String? = nil,
        approve: Bool? = nil
    ) async throws -> APIModels.GroundedWorkflowResult {
        struct Body: Encodable {
            let steps: [APIModels.GroundedStepInput]
            let application: String
            let window_id: Int?
            let dry_run: Bool
            let live_inspect: Bool
            let confirmation_id: String?
            let approve: Bool?
        }
        return try await post(
            "/desktop/grounded/workflow",
            body: Body(
                steps: steps,
                application: application,
                window_id: windowID,
                dry_run: dryRun,
                live_inspect: liveInspect,
                confirmation_id: confirmationID,
                approve: approve
            ),
            as: APIModels.GroundedWorkflowResult.self
        )
    }
}
