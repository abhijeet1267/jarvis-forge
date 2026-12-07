import Foundation

// MARK: - Full-Duplex Voice Operator Wire Models (Milestone M2)

extension APIModels {

    struct DuplexTurnMetrics: Codable, Equatable {
        let time_to_first_token_ms: Int?
        let time_to_first_sentence_ms: Int?
        let time_to_first_audio_ms: Int?
        let total_ms: Int?
        let sentences_queued: Int?
        let sentences_spoken: Int?
        let sentences_dropped: Int?
        let interrupted: Bool?
        let barge_in_latency_ms: Int?

        init(from dict: [String: Any]) {
            time_to_first_token_ms = dict["time_to_first_token_ms"] as? Int
            time_to_first_sentence_ms = dict["time_to_first_sentence_ms"] as? Int
            time_to_first_audio_ms = dict["time_to_first_audio_ms"] as? Int
            total_ms = dict["total_ms"] as? Int
            sentences_queued = dict["sentences_queued"] as? Int
            sentences_spoken = dict["sentences_spoken"] as? Int
            sentences_dropped = dict["sentences_dropped"] as? Int
            interrupted = dict["interrupted"] as? Bool
            barge_in_latency_ms = dict["barge_in_latency_ms"] as? Int
        }
    }

    struct VoiceInterruptResponse: Codable, Equatable {
        let ok: Bool
        let interrupted: Bool
        let duplex_interrupted: Bool?
    }
}

// MARK: - Full-Duplex Voice Endpoints

extension APIClient {

    /// Stream a full-duplex voice turn (`POST /voice/duplex/stream`).
    ///
    /// Pass `speak: false` when native macOS `AVSpeechSynthesizer` handles local
    /// sentence-by-sentence playback from the `sentence` SSE frames.
    func voiceDuplexStream(
        text: String,
        speak: Bool = false,
        onEvent: @escaping (ServerEvent) -> Void
    ) async throws {
        struct Body: Encodable {
            let text: String
            let speak: Bool
        }
        try await streamPostEvents(
            path: "/voice/duplex/stream",
            body: Body(text: text, speak: speak),
            onEvent: onEvent
        )
    }

    /// Trigger immediate server-side barge-in cancellation across active voice turns.
    @discardableResult
    func voiceInterrupt() async throws -> APIModels.VoiceInterruptResponse {
        struct Empty: Encodable {}
        return try await post("/voice/interrupt", body: Empty(), as: APIModels.VoiceInterruptResponse.self)
    }
}
