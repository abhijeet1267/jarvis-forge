import Combine
import Foundation
import SwiftUI

/// Live macOS thermal monitor that gates Vantage's HUD render budget.
///
/// Reads `ProcessInfo.processInfo.thermalState` directly (zero fabricated
/// telemetry) and degrades HUD animation cadence automatically so visual
/// instrumentation never competes with local MLX/LM Studio inference or
/// throttles Apple Silicon under load.
@MainActor
final class ThermalHUDMonitor: ObservableObject {
    enum RenderTier: String {
        case full     = "60 FPS · Full"
        case reduced  = "30 FPS · Reduced"
        case minimal  = "10 FPS · Minimal"
        case paused   = "0 FPS · Static"

        var frameInterval: TimeInterval? {
            switch self {
            case .full:    return 1.0 / 60.0
            case .reduced: return 1.0 / 30.0
            case .minimal: return 1.0 / 10.0
            case .paused:  return nil
            }
        }

        var showOuterRings: Bool {
            self == .full || self == .reduced
        }

        var showPulseSweep: Bool {
            self != .paused
        }
    }

    @Published private(set) var thermalState: ProcessInfo.ThermalState
    private var cancellable: AnyCancellable?

    init() {
        self.thermalState = ProcessInfo.processInfo.thermalState
        self.cancellable = NotificationCenter.default
            .publisher(for: ProcessInfo.thermalStateDidChangeNotification)
            .receive(on: RunLoop.main)
            .sink { [weak self] _ in
                self?.thermalState = ProcessInfo.processInfo.thermalState
            }
    }

    var renderTier: RenderTier {
        switch thermalState {
        case .nominal:  return .full
        case .fair:     return .reduced
        case .serious:  return .minimal
        case .critical: return .paused
        @unknown default: return .reduced
        }
    }

    var stateLabel: String {
        switch thermalState {
        case .nominal:  return "Nominal"
        case .fair:     return "Fair"
        case .serious:  return "Serious"
        case .critical: return "Critical"
        @unknown default: return "Unknown"
        }
    }

    var accentColor: Color {
        switch thermalState {
        case .nominal:  return V.success
        case .fair:     return V.accent
        case .serious:  return V.warning
        case .critical: return V.danger
        @unknown default: return V.textSecondary
        }
    }
}
