import SwiftUI
import AppKit

/// Vantage's visual language: **Aurora** — porcelain white, platinum silver and
/// classic gold, with restrained RGB accents reserved for live intelligence.
///
/// Light is the designed appearance. Every colour is a *dynamic* NSColor pair, so
/// the app still behaves in dark mode instead of forcing one scheme — the earlier
/// build pinned `.preferredColorScheme(.dark)`, which is why a light-first design
/// could never have shown. Dark values are derived, not invented per screen, so a
/// screen cannot drift into its own palette.
///
/// Rules this file exists to enforce:
/// - the identity is white / silver / gold — never dark blue or black surfaces;
/// - gold is the primary accent, and gold **text** uses the deep antique tone,
///   never pale gold on white (that fails contrast);
/// - RGB (violet / azure / emerald / rose / amber / crimson) appears only where
///   it *means* something — AI activity, processing, verified execution,
///   creativity, attention, error. It is never decoration;
/// - text hierarchy is three levels, not ad-hoc opacity values;
/// - spacing, radii and type sizes come from the scale, so screens line up
///   without guessing.
///
/// The token *names* (`accent`, `gold`, `warning`…) predate this palette and are
/// used by screens throughout the app. They are kept so the visual change does
/// not require touching 1,900 source files; only their values moved, and the
/// semantic Aurora names below are added for new work.
enum V {
    // MARK: - Surfaces

    /// Main application background — porcelain white.
    static let background = Color(nsColor: .vBackground)
    /// Main content surface — pure white.
    static let surface = Color(nsColor: .vSurface)
    /// Secondary surface — silver mist.
    static let surfaceAlt = Color(nsColor: .vSurfaceAlt)
    /// Sidebar — platinum white.
    static let sidebar = Color(nsColor: .vSidebar)
    /// Elevated card — pearl white.
    static let elevated = Color(nsColor: .vElevated)
    /// Selected row background — champagne cream.
    static let selected = Color(nsColor: .vSelected)

    // MARK: - Text

    /// Primary text — graphite.
    static let text = Color(nsColor: .vText)
    /// Secondary text — slate grey.
    static let textSecondary = Color(nsColor: .vTextSecondary)
    /// Muted information and metadata — steel grey.
    static let textTertiary = Color(nsColor: .vTextTertiary)
    /// Disabled text — muted silver.
    static let textDisabled = Color(nsColor: .vTextDisabled)

    // MARK: - Classic gold

    /// Primary accent — classic gold. Use for the single most important action
    /// on a screen, and for small emphasis borders. Not a large fill.
    static let accent = Color(nsColor: .vAccent)
    static let accentPressed = Color(nsColor: .vAccentPressed)
    /// Pale gold tint for fills behind gold text.
    static let accentSoft = Color(nsColor: .vAccentSoft)

    /// Premium highlight — champagne gold.
    static let gold = Color(nsColor: .vGold)
    /// Soft highlight — pale gold, for borders and hairlines.
    static let goldBorder = Color(nsColor: .vGoldBorder)
    /// Ivory gold background, for selected/emphasis surfaces.
    static let goldSoft = Color(nsColor: .vGoldSoft)
    /// Accessible gold **text** — deep antique gold. Gold-coloured body text on
    /// white must use this, not `gold` or `goldBorder`.
    static let goldText = Color(nsColor: .vGoldText)

    // MARK: - Lines and fills

    /// Border — soft silver.
    static let border = Color(nsColor: .vBorder)
    /// Stronger border — brushed silver.
    static let borderStrong = Color(nsColor: .vBorderStrong)
    static let divider = Color(nsColor: .vDivider)
    /// Subtle hover/quiet fill — silver mist at low weight.
    static let fill = Color(nsColor: .vFill)

    // MARK: - Status

    /// Verified execution / connected — emerald (RGB). Also the success colour.
    static let success = Color(nsColor: .vEmerald)
    static let successSoft = Color(nsColor: .vEmeraldSoft)
    /// Error — crimson (RGB).
    static let danger = Color(nsColor: .vDanger)
    static let dangerSoft = Color(nsColor: .vDangerSoft)
    /// Attention / caution — amber (RGB). Deliberately distinct from gold so a
    /// warning is never mistaken for brand emphasis.
    static let warning = Color(nsColor: .vWarning)
    static let warningSoft = Color(nsColor: .vWarningSoft)

    // MARK: - Semantic RGB accents
    //
    // These mean something. Use them for *live* state, never as surface colour.

    /// AI intelligence / reasoning activity.
    static let violet = Color(nsColor: .vViolet)
    static let violetSoft = Color(nsColor: .vVioletSoft)
    /// Active processing / in-flight work.
    static let azure = Color(nsColor: .vAzure)
    static let azureSoft = Color(nsColor: .vAzureSoft)
    /// Verified execution — aliases `success`.
    static let emerald = Color(nsColor: .vEmerald)
    static let emeraldSoft = Color(nsColor: .vEmeraldSoft)
    /// Creativity / generated artifacts.
    static let rose = Color(nsColor: .vRose)
    static let roseSoft = Color(nsColor: .vRoseSoft)
    /// Attention — aliases `warning`.
    static let amber = Color(nsColor: .vWarning)
    /// Error — aliases `danger`.
    static let crimson = Color(nsColor: .vDanger)
    /// Connected / live link — jade.
    static let jade = Color(nsColor: .vJade)

    // MARK: - Metrics

    enum Space {
        static let xxs: CGFloat = 2
        static let xs: CGFloat = 4
        static let s: CGFloat = 8
        static let m: CGFloat = 12
        static let l: CGFloat = 16
        static let xl: CGFloat = 24
        static let xxl: CGFloat = 32
        static let gutter: CGFloat = 28      // page side margin
        static let section: CGFloat = 24     // between sections
    }

    enum Radius {
        static let control: CGFloat = 7
        static let button: CGFloat = 9
        static let card: CGFloat = 12
        static let container: CGFloat = 16
        static let pill: CGFloat = 999
    }

    enum Font {
        static let pageTitle = SwiftUI.Font.system(size: 26, weight: .semibold, design: .default)
        static let sectionTitle = SwiftUI.Font.system(size: 13, weight: .semibold)
        static let cardTitle = SwiftUI.Font.system(size: 14, weight: .semibold)
        static let body = SwiftUI.Font.system(size: 13)
        static let message = SwiftUI.Font.system(size: 13.5)
        static let label = SwiftUI.Font.system(size: 12, weight: .medium)
        static let caption = SwiftUI.Font.system(size: 11)
        static let mono = SwiftUI.Font.system(size: 11, design: .monospaced)
        /// Technical output, paths, ids, logs — monospaced and selectable.
        static let monoBody = SwiftUI.Font.system(size: 12, design: .monospaced)
    }

    enum Shadow {
        /// Cards sit on the page by border weight, not by heavy drop shadow.
        static let card = Color.black.opacity(0.04)
        static let raised = Color.black.opacity(0.08)
    }

    // MARK: - Motion

    /// One place that decides whether motion runs.
    ///
    /// `NSWorkspace.accessibilityDisplayShouldReduceMotion` is the same switch
    /// System Settings exposes, so an accessibility user gets a still interface
    /// rather than a slower one. Callers pass this into `withAnimation`; the
    /// helpers below make the reduced case a no-op instead of a shortcut.
    static var motionAllowed: Bool {
        !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
    }

    /// Hover feedback — 80–120 ms is the design target; 0.12 keeps it responsive
    /// without looking abrupt.
    static let hover: Animation = .easeOut(duration: 0.12)
    /// Button interaction — 100–150 ms.
    static let press: Animation = .easeOut(duration: 0.13)
    /// Selection / navigation transition — 120–180 ms.
    static let quick: Animation = .easeOut(duration: 0.16)
    /// Panel expansion — 180–250 ms.
    static let standard: Animation = .easeInOut(duration: 0.22)
    /// Sidebar collapse.
    static let sidebarTransition: Animation = .easeInOut(duration: 0.2)

    static func animate<Result>(_ animation: Animation = quick,
                                _ body: () throws -> Result) rethrows -> Result {
        guard motionAllowed else { return try body() }
        return try withAnimation(animation, body)
    }
}

// MARK: - Dynamic colour definitions

extension NSColor {
    fileprivate static func pair(light: String, dark: String) -> NSColor {
        NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            return NSColor(hex: isDark ? dark : light)
        }
    }

    // Surfaces — Aurora light values are the specification; dark values are
    // neutral charcoal derivatives (never navy, never pure black).
    static let vBackground = pair(light: "F8F9FB", dark: "16171A")
    static let vSurface = pair(light: "FFFFFF", dark: "1D1E22")
    static let vSurfaceAlt = pair(light: "EEF1F4", dark: "23252A")
    static let vSidebar = pair(light: "F0F2F5", dark: "191A1E")
    static let vElevated = pair(light: "FCFCFD", dark: "22242A")
    static let vSelected = pair(light: "F8F1E3", dark: "2F2A1E")

    // Text
    static let vText = pair(light: "30343B", dark: "EDEEF1")
    static let vTextSecondary = pair(light: "5D6570", dark: "A8AEB8")
    static let vTextTertiary = pair(light: "747D89", dark: "868D98")
    static let vTextDisabled = pair(light: "A0A7B0", dark: "5A6069")

    // Classic gold
    static let vAccent = pair(light: "B89442", dark: "D6B665")
    static let vAccentPressed = pair(light: "9C7C34", dark: "C4A455")
    static let vAccentSoft = pair(light: "FAF4E5", dark: "332C1C")
    static let vGold = pair(light: "D4AF37", dark: "E2C463")
    static let vGoldBorder = pair(light: "EBD9A6", dark: "4C4126")
    static let vGoldSoft = pair(light: "FAF4E5", dark: "2C2718")
    // Deep antique gold: the only gold permitted as text on a light surface.
    static let vGoldText = pair(light: "7D6024", dark: "E4C77E")

    // Lines
    static let vBorder = pair(light: "DDE2E8", dark: "33363C")
    static let vBorderStrong = pair(light: "C5CBD3", dark: "43474E")
    static let vDivider = pair(light: "E8ECF0", dark: "2B2E33")
    static let vFill = pair(light: "F2F4F7", dark: "26282D")

    // Status
    static let vDanger = pair(light: "C94C55", dark: "EC8089")
    static let vDangerSoft = pair(light: "FBECEC", dark: "3A2325")
    static let vWarning = pair(light: "CF9138", dark: "E3AE62")
    static let vWarningSoft = pair(light: "FBF2E3", dark: "38301F")
    static let vEmerald = pair(light: "2E9D78", dark: "4FC29B")
    static let vEmeraldSoft = pair(light: "E8F5F0", dark: "1D3730")

    // Semantic RGB
    static let vViolet = pair(light: "9271D6", dark: "AE93E6")
    static let vVioletSoft = pair(light: "F1ECFA", dark: "2B2440")
    static let vAzure = pair(light: "42A5DE", dark: "6CBEEA")
    static let vAzureSoft = pair(light: "EAF4FB", dark: "1C313E")
    static let vRose = pair(light: "DC7CA7", dark: "E89BBC")
    static let vRoseSoft = pair(light: "FBEDF3", dark: "3A2430")
    static let vJade = pair(light: "38A77D", dark: "56C096")
}

extension NSColor {
    /// `#RRGGBB` or `RRGGBB`. A malformed value falls back to the text colour
    /// rather than crashing — a theme typo must not take the app down.
    convenience init(hex: String) {
        var value = hex.trimmingCharacters(in: CharacterSet(charactersIn: "#"))
        if value.count == 3 { value = value.map { "\($0)\($0)" }.joined() }
        guard value.count == 6, let rgb = UInt32(value, radix: 16) else {
            self.init(calibratedWhite: 0.5, alpha: 1)
            return
        }
        self.init(
            srgbRed: CGFloat((rgb >> 16) & 0xFF) / 255,
            green: CGFloat((rgb >> 8) & 0xFF) / 255,
            blue: CGFloat(rgb & 0xFF) / 255,
            alpha: 1)
    }
}
