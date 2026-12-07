import Foundation

// MARK: - M1–M5 Local Intelligence & Proactive Wire Models

extension APIModels {

    struct RouterPressureSnapshot: Codable, Equatable {
        let thermal_state: String?
        let free_memory_gb: Double?
        let total_memory_gb: Double?
        let used_memory_gb: Double?
        let memory_pressure: String?
    }

    struct RouterRoleEntry: Codable, Equatable {
        let effective_role: String
        let model: String
        let provider: String
        let reason: String
    }

    struct RouterProfileResponse: Codable, Equatable {
        let ai_provider: String
        let llm_enabled: Bool
        let pressure: RouterPressureSnapshot?
        let active_roles: [String: RouterRoleEntry]
        let saved_profile_fresh: Bool?
    }

    struct RoutingLatencySummary: Codable, Equatable {
        let min: Double?
        let avg: Double?
        let p95: Double?
        let max: Double?
    }

    struct RoutingDiagnosticsSummary: Codable, Equatable {
        let total_recorded: Int
        let buffered_events: Int
        let max_events: Int
        let local_count: Int
        let cloud_count: Int
        let local_ratio: Double
        let fallback_count: Int
        let fallback_rate: Double
        let schema_valid_count: Int
        let schema_invalid_count: Int
        let schema_pass_rate: Double?
        let status_counts: [String: Int]
        let role_counts: [String: Int]
        let model_counts: [String: Int]
        let pressure_state_counts: [String: Int]
        let latency_ms: RoutingLatencySummary
    }

    struct RoutingTelemetryEvent: Codable, Identifiable, Equatable {
        let timestamp: String
        let role: String
        let model_id: String
        let provider: String
        let local: Bool
        let selection_reason: String
        let fallback_used: Bool
        let schema_valid: Bool?
        let latency_ms: Int
        let state_trace: [String]
        let pressure_state: String
        let status: String

        var id: String { "\(timestamp)-\(role)-\(model_id)-\(latency_ms)" }
    }

    struct RouterDiagnosticsResponse: Codable, Equatable {
        let summary: RoutingDiagnosticsSummary
        let recent_events: [RoutingTelemetryEvent]
    }

    struct ProactiveSuggestionItem: Codable, Identifiable, Equatable {
        let suggestion_id: String
        let kind: String
        let priority: String
        let title: String
        let detail: String
        let recommended_action: String
        let requires_approval: Bool

        var id: String { suggestion_id }
    }

    struct ProactiveBriefResponse: Codable, Equatable {
        let timestamp: String
        let count: Int
        let high_priority_count: Int
        let suggestions: [ProactiveSuggestionItem]
        let advisory_only: Bool
    }

    struct HardwareSubsystemStatus: Codable, Identifiable, Equatable {
        let subsystem: String
        let state: String
        let ready: Bool
        let mode: String?
        let online: Bool?
        let simulated: Bool?
        let bridge_error: String?
        let next_step: String
        let device_count: Int?
        let robot_count: Int?
        let paired_devices: Int?
        let port: Int?

        var id: String { subsystem }
    }

    struct HardwareReadinessResponse: Codable, Equatable {
        let timestamp: Double
        let ready_count: Int
        let total_subsystems: Int
        let subsystems: [String: HardwareSubsystemStatus]
    }
}

// MARK: - Endpoints

extension APIClient {

    /// Active 6-role routing profile, system pressure, and local recommendations.
    func routerProfile() async throws -> APIModels.RouterProfileResponse {
        try await get("/ai/router/profile", as: APIModels.RouterProfileResponse.self)
    }

    /// Secret-free, prompt-free M1 routing telemetry summary and recent events.
    func routerDiagnostics(limit: Int = 25) async throws -> APIModels.RouterDiagnosticsResponse {
        let bounded = max(1, min(limit, 256))
        return try await get("/ai/router/diagnostics?limit=\(bounded)", as: APIModels.RouterDiagnosticsResponse.self)
    }

    /// Read-only prioritized proactive brief (advisory only; never auto-executes).
    func proactiveBrief(lookaheadMinutes: Int = 60) async throws -> APIModels.ProactiveBriefResponse {
        let bounded = max(5, min(lookaheadMinutes, 240))
        return try await get("/proactive/brief?lookahead_minutes=\(bounded)", as: APIModels.ProactiveBriefResponse.self)
    }

    /// Unified honest pairing/connection readiness for Home Assistant, ROS 2, and Android.
    func hardwareReadiness() async throws -> APIModels.HardwareReadinessResponse {
        try await get("/hardware/readiness", as: APIModels.HardwareReadinessResponse.self)
    }
}
