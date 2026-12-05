import SwiftUI

/// Shared controls. Each one exists because at least two real screens need the
/// same thing and would otherwise drift: a status dot that means four different
/// greens depending on who drew it, a card with its own radius and shadow, a
/// primary button that is not the same green twice.
///
/// These wrap native controls where native is right (Toggle, TextField, Picker)
/// and only draw what SwiftUI does not provide a premium default for.

// MARK: - Page chrome

/// Semantic icon & accent mapping so every screen's `PageHeader` automatically
/// carries visual identity and colour across all 59 tabs.
private enum PageHeaderStyle {
    static func resolve(for title: String) -> (symbol: String, color: Color) {
        let t = title.lowercased()
        if t.contains("command") { return ("bubble.left.and.bubble.right.fill", V.violet) }
        if t.contains("voice") { return ("waveform.circle.fill", V.violet) }
        if t.contains("today") { return ("sun.horizon.fill", V.amber) }
        if t.contains("briefing") { return ("sun.max.fill", V.gold) }
        if t.contains("planner") { return ("calendar.day.timeline.left", V.azure) }
        if t.contains("memory") { return ("brain.head.profile", V.violet) }
        if t.contains("mission") || t.contains("steer") || t.contains("tower") || t.contains("shadow") {
            return ("target", V.amber)
        }
        if t.contains("approval") || t.contains("attention") || t.contains("safety") || t.contains("egress") || t.contains("autonomy") {
            return ("checkmark.shield.fill", V.warning)
        }
        if t.contains("skill") || t.contains("flow") || t.contains("automation") {
            return ("square.stack.3d.up.fill", V.jade)
        }
        if t.contains("device") || t.contains("desktop") || t.contains("mac") || t.contains("reality") || t.contains("clipboard") {
            return ("macbook.and.iphone", V.azure)
        }
        if t.contains("provider") || t.contains("capabilit") {
            return ("sparkles", V.violet)
        }
        if t.contains("research") || t.contains("data") || t.contains("document") || t.contains("artifact") || t.contains("browser") {
            return ("books.vertical.fill", V.rose)
        }
        if t.contains("coding") || t.contains("developer") || t.contains("doctor") || t.contains("parallel") || t.contains("workspace") || t.contains("work") {
            return ("chevron.left.forwardslash.chevron.right", V.emerald)
        }
        if t.contains("google") || t.contains("connection") || t.contains("mcp") || t.contains("interop") {
            return ("link", V.azure)
        }
        if t.contains("setting") || t.contains("preference") || t.contains("appearance") || t.contains("privacy") || t.contains("permission") || t.contains("session") || t.contains("about") {
            return ("gearshape.fill", V.accent)
        }
        return ("sparkle", V.accent)
    }
}

/// The heading every screen shares: semantic icon badge, rounded display title,
/// crisp subtitle, and trailing actions.
struct PageHeader<Actions: View>: View {
    let title: String
    var subtitle: String? = nil
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        let style = PageHeaderStyle.resolve(for: title)
        HStack(alignment: .center, spacing: V.Space.l) {
            HStack(alignment: .center, spacing: V.Space.m) {
                VIconBadge(symbol: style.symbol, color: style.color, size: 38, iconSize: 17)
                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .font(V.Font.pageTitle)
                        .foregroundStyle(V.text)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                    if let subtitle, !subtitle.isEmpty {
                        Text(subtitle)
                            .font(V.Font.body)
                            .foregroundStyle(V.textSecondary)
                            .lineSpacing(1.5)
                            .fixedSize(horizontal: false, vertical: true)
                            .lineLimit(3)
                    }
                }
            }
            .layoutPriority(1)

            Spacer(minLength: V.Space.l)

            actions()
                .layoutPriority(2)
                .fixedSize()
        }
        .clipped()
    }
}

extension PageHeader where Actions == EmptyView {
    init(title: String, subtitle: String? = nil) {
        self.init(title: title, subtitle: subtitle, actions: { EmptyView() })
    }
}

/// A titled region with consistent spacing above the content.
struct SectionBlock<Content: View>: View {
    let title: String
    var accent: Color = V.accent
    var trailing: AnyView? = nil
    @ViewBuilder var content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack(spacing: 6) {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(accent)
                    .frame(width: 3, height: 11)
                Text(title.uppercased())
                    .font(V.Font.caption.weight(.bold))
                    .tracking(0.8)
                    .foregroundStyle(V.textTertiary)
                Spacer()
                if let trailing { trailing }
            }
            content()
        }
    }
}

/// Vibrant rounded-square icon badge used across Home, Voice Operator and cards.
struct VIconBadge: View {
    let symbol: String
    let color: Color
    var size: CGFloat = 32
    var iconSize: CGFloat = 14

    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .fill(
                    LinearGradient(
                        colors: [color.opacity(0.18), color.opacity(0.08)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
            RoundedRectangle(cornerRadius: size * 0.28, style: .continuous)
                .strokeBorder(color.opacity(0.25), lineWidth: 1)
            Image(systemName: symbol)
                .font(.system(size: iconSize, weight: .semibold))
                .foregroundStyle(color)
        }
        .frame(width: size, height: size)
    }
}

// MARK: - Surfaces

/// The standard card. A border rather than a heavy shadow, so a screen with
/// eight cards does not look like a stack of floating panels.
struct Card<Content: View>: View {
    var padding: CGFloat = V.Space.l
    var tone: CardTone = .plain
    var accentEdge: Color? = nil
    @ViewBuilder var content: () -> Content

    enum CardTone { case plain, ivory, gold, accent, danger, warning }

    var body: some View {
        content()
            .padding(padding)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(background.opacity(0.95), in: RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                    .strokeBorder(outline, lineWidth: 1)
            )
            .overlay(alignment: .leading) {
                if let edge = accentEdge {
                    RoundedRectangle(cornerRadius: 2, style: .continuous)
                        .fill(edge)
                        .frame(width: 3)
                        .padding(.vertical, 8)
                        .padding(.leading, 1)
                }
            }
            .shadow(color: V.Shadow.card, radius: 7, x: 0, y: 2)
    }

    private var background: Color {
        switch tone {
        case .plain: return V.elevated
        case .ivory: return V.surfaceAlt
        case .gold: return V.goldSoft
        case .accent: return V.accentSoft
        case .danger: return V.dangerSoft
        case .warning: return V.warningSoft
        }
    }

    private var outline: Color {
        if let edge = accentEdge { return edge.opacity(0.26) }
        switch tone {
        case .gold: return V.goldBorder
        case .accent: return V.accent.opacity(0.32)
        case .danger: return V.danger.opacity(0.28)
        case .warning: return V.warning.opacity(0.28)
        case .plain, .ivory: return V.border
        }
    }
}

/// A key/value row used by Settings and Connections. Value wraps; the label
/// keeps its width so a column of rows lines up.
struct DetailRow: View {
    let label: String
    let value: String
    var tone: Color? = nil
    var monospaced = false

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: V.Space.m) {
            Text(label)
                .font(V.Font.label)
                .foregroundStyle(V.textSecondary)
                .frame(width: 104, alignment: .leading)
            Text(value)
                .font(monospaced ? V.Font.mono : V.Font.body)
                .foregroundStyle(tone ?? V.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
    }
}

// MARK: - Status

enum StatusKind {
    case connected, pending, setup, error, idle

    var colour: Color {
        switch self {
        // "Connected" is a live link — jade, not the brand gold. Gold means
        // "emphasis", and a status dot that shares the brand accent cannot be
        // read as state. The word sits beside it, so colour is never the only
        // signal.
        case .connected: return V.jade
        case .pending: return V.azure
        case .setup: return V.textTertiary
        case .error: return V.danger
        case .idle: return V.textTertiary
        }
    }

    var symbol: String {
        switch self {
        case .connected: return "checkmark.circle.fill"
        case .pending: return "clock.fill"
        case .setup: return "ellipsis.circle"
        case .error: return "exclamationmark.triangle.fill"
        case .idle: return "circle.dashed"
        }
    }
}

/// The one status pill. The dot and the word always agree, because they are
/// driven by the same `StatusKind`; a screen cannot show a green dot beside
/// "Not connected" without changing the kind it passes.
struct StatusPill: View {
    let kind: StatusKind
    let text: String
    @State private var pulsing = false

    private var isLive: Bool { kind == .connected || kind == .pending }

    var body: some View {
        HStack(spacing: V.Space.xs + 1) {
            ZStack {
                if isLive && V.motionAllowed {
                    Circle()
                        .fill(kind.colour.opacity(pulsing ? 0.0 : 0.35))
                        .frame(width: pulsing ? 13 : 7, height: pulsing ? 13 : 7)
                }
                Image(systemName: kind.symbol)
                    .font(.system(size: 10, weight: .semibold))
            }
            .frame(width: 12, height: 12)
            Text(text).font(V.Font.caption.weight(.semibold)).lineLimit(1)
        }
        .fixedSize(horizontal: true, vertical: false)
        .foregroundStyle(kind.colour)
        .padding(.horizontal, V.Space.s + 2)
        .padding(.vertical, 4)
        .background(kind.colour.opacity(0.11), in: Capsule())
        .overlay(Capsule().strokeBorder(kind.colour.opacity(0.24), lineWidth: 1))
        .onAppear {
            guard isLive && V.motionAllowed else { return }
            withAnimation(.easeOut(duration: 1.6).repeatForever(autoreverses: false)) {
                pulsing = true
            }
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(text)")
    }
}

/// Inline feedback: success, warning, error, or plain information. Replaces the
/// hand-rolled coloured rectangles that had different radii on every screen.
struct Notice: View {
    enum Kind { case info, success, warning, error
        var colour: Color {
            switch self {
            case .info: return V.textSecondary
            // Success is verified execution — emerald. It must not be the gold
            // accent, or a completed action reads as brand decoration.
            case .success: return V.emerald
            case .warning: return V.warning
            case .error: return V.danger
            }
        }
        var symbol: String {
            switch self {
            case .info: return "info.circle.fill"
            case .success: return "checkmark.circle.fill"
            case .warning: return "exclamationmark.triangle.fill"
            case .error: return "exclamationmark.octagon.fill"
            }
        }
    }

    let kind: Kind
    let message: String
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
            Image(systemName: kind.symbol)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(kind.colour)
            Text(message)
                .font(V.Font.body)
                .foregroundStyle(V.text)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: V.Space.s)
            if let actionTitle, let action {
                Button(actionTitle, action: action)
                    .buttonStyle(VQuietButtonStyle())
            }
        }
        .padding(.horizontal, V.Space.m)
        .padding(.vertical, V.Space.s + 2)
        .background(kind.colour.opacity(0.08), in: RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                .strokeBorder(kind.colour.opacity(0.22), lineWidth: 1)
        )
    }
}

// MARK: - Empty / loading

struct EmptyState: View {
    let symbol: String
    let title: String
    let message: String
    var actionTitle: String? = nil
    var action: (() -> Void)? = nil

    var body: some View {
        VStack(spacing: V.Space.m) {
            ZStack {
                Circle()
                    .fill(V.heroGlow)
                    .frame(width: 58, height: 58)
                Circle()
                    .strokeBorder(V.accent.opacity(0.25), lineWidth: 1)
                    .frame(width: 58, height: 58)
                Image(systemName: symbol)
                    .font(.system(size: 24, weight: .medium))
                    .foregroundStyle(V.accent)
            }
            VStack(spacing: V.Space.xs) {
                Text(title).font(V.Font.cardTitle).foregroundStyle(V.text)
                Text(message)
                    .font(V.Font.body)
                    .foregroundStyle(V.textSecondary)
                    .lineSpacing(2)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: 420)
            }
            if let actionTitle, let action {
                Button(actionTitle, action: action)
                    .buttonStyle(VPrimaryButtonStyle())
                    .padding(.top, V.Space.xs)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(V.Space.xxl)
    }
}

/// A quiet inline spinner with a sentence, used while a real request is in
/// flight. Never used as a placeholder for a state that is actually known.
struct LoadingRow: View {
    let text: String
    var body: some View {
        HStack(spacing: V.Space.s) {
            ProgressView().controlSize(.small)
            Text(text).font(V.Font.body).foregroundStyle(V.textSecondary)
        }
    }
}

// MARK: - Controls

/// Small labelled text field with the shared surface and focus treatment.
struct VField: View {
    let label: String?
    let placeholder: String
    @Binding var text: String
    var onSubmit: (() -> Void)? = nil
    var monospaced = false

    @FocusState private var focused: Bool

    init(label: String? = nil, placeholder: String, text: Binding<String>,
         monospaced: Bool = false, onSubmit: (() -> Void)? = nil) {
        self.label = label
        self.placeholder = placeholder
        self._text = text
        self.monospaced = monospaced
        self.onSubmit = onSubmit
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            if let label {
                Text(label).font(V.Font.label).foregroundStyle(V.textSecondary)
            }
            TextField(placeholder, text: $text)
                .textFieldStyle(.plain)
                .font(monospaced ? V.Font.mono : V.Font.body)
                .focused($focused)
                .onSubmit { onSubmit?() }
                .padding(.horizontal, V.Space.m)
                .padding(.vertical, 7)
                .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .strokeBorder(focused ? V.accent : V.border,
                                      lineWidth: focused ? 1.5 : 1)
                )
                .animation(V.motionAllowed ? V.quick : nil, value: focused)
        }
    }
}

/// A labelled switch row. The label and the explanation sit together so a
/// setting is never a bare toggle whose meaning lives in another screen.
struct VToggleRow: View {
    let title: String
    let detail: String
    @Binding var isOn: Bool
    var disabled = false
    var disabledReason: String? = nil

    var body: some View {
        HStack(alignment: .top, spacing: V.Space.l) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(V.Font.cardTitle).foregroundStyle(V.text)
                Text(disabled ? (disabledReason ?? detail) : detail)
                    .font(V.Font.body)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: V.Space.m)
            Toggle("", isOn: $isOn)
                .labelsHidden()
                .toggleStyle(.switch)
                .tint(V.accent)
                .disabled(disabled)
                .accessibilityLabel(title)
        }
    }
}

// MARK: - Button styles

struct VPrimaryButtonStyle: ButtonStyle {
    var fullWidth = false
    /// The fill when enabled. Defaults to the app's accent.
    var tint: Color = V.accent
    @Environment(\.isEnabled) private var enabled
    @State private var hovering = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(V.Font.label)
            .foregroundStyle(enabled ? primaryText(on: tint) : V.textSecondary)
            .padding(.horizontal, V.Space.l + 2)
            .padding(.vertical, 8)
            .frame(maxWidth: fullWidth ? .infinity : nil)
            .background(
                ZStack {
                    RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                        .fill(
                            enabled
                            ? LinearGradient(
                                colors: [
                                    configuration.isPressed ? tint.opacity(0.84) : tint,
                                    configuration.isPressed ? tint.opacity(0.72) : tint.opacity(0.84),
                                ],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                            : LinearGradient(colors: [V.surfaceAlt, V.surfaceAlt], startPoint: .top, endPoint: .bottom)
                        )

                    if enabled {
                        RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                            .fill(
                                LinearGradient(
                                    colors: [Color.white.opacity(hovering ? 0.28 : 0.16), Color.clear],
                                    startPoint: .top,
                                    endPoint: .center
                                )
                            )
                    }
                }
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                        .strokeBorder(enabled ? Color.white.opacity(hovering ? 0.36 : 0.18) : V.border, lineWidth: 1)
                )
            )
            .shadow(color: enabled ? tint.opacity(hovering ? 0.38 : 0.18) : Color.clear,
                    radius: hovering ? 10 : 4, x: 0, y: hovering ? 4 : 2)
            .contentShape(RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous))
            .offset(y: hovering && enabled && !configuration.isPressed && V.motionAllowed ? -1 : 0)
            .scaleEffect(configuration.isPressed && V.motionAllowed ? 0.965 : (hovering && enabled && V.motionAllowed ? 1.015 : 1))
            .animation(V.motionAllowed ? V.spring : nil, value: configuration.isPressed)
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)
            .onHover { hovering = $0 }
    }

    private func primaryText(on tint: Color) -> Color {
        let resolved = NSColor(Color(nsColor: tintColour(tint))).usingColorSpace(.sRGB)
        guard let resolved, resolved.alphaComponent > 0.5 else { return .white }
        let luminance = 0.2126 * resolved.redComponent
                      + 0.7152 * resolved.greenComponent
                      + 0.0722 * resolved.blueComponent
        return luminance > 0.62 ? V.text : .white
    }

    private func tintColour(_ tint: Color) -> NSColor {
        NSColor(tint)
    }
}

/// Secondary: a frosted bordered control with smooth hover glow and lift.
struct VSecondaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled
    @State private var hovering = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(V.Font.label)
            .foregroundStyle(hovering && enabled ? V.accent : V.text)
            .padding(.horizontal, V.Space.l)
            .padding(.vertical, 8)
            .background(
                RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                    .fill(configuration.isPressed ? V.fill : (hovering ? V.accentSoft.opacity(0.65) : V.surface))
            )
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                    .strokeBorder(hovering && enabled ? V.accent.opacity(0.62) : V.border, lineWidth: hovering && enabled ? 1.25 : 1)
            )
            .shadow(color: hovering && enabled ? V.accent.opacity(0.14) : V.Shadow.card,
                    radius: hovering ? 7 : 2, x: 0, y: hovering ? 3 : 1)
            .opacity(enabled ? 1 : 0.45)
            .offset(y: hovering && enabled && !configuration.isPressed && V.motionAllowed ? -1 : 0)
            .scaleEffect(configuration.isPressed && V.motionAllowed ? 0.975 : 1)
            .animation(V.motionAllowed ? V.spring : nil, value: configuration.isPressed)
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)
            .onHover { hovering = $0 }
            .contentShape(RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous))
    }
}

/// Vibrant glowing gradient capsule button for hero and standout actions.
struct VGlowActionButtonStyle: ButtonStyle {
    var startColor: Color = V.violet
    var endColor: Color = V.accent
    @Environment(\.isEnabled) private var enabled
    @State private var hovering = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(V.Font.label)
            .foregroundStyle(Color.white)
            .padding(.horizontal, V.Space.l + 4)
            .padding(.vertical, 9)
            .background(
                Capsule()
                    .fill(
                        LinearGradient(
                            colors: [startColor, endColor],
                            startPoint: .topLeading,
                            endPoint: .bottomTrailing
                        )
                    )
                    .overlay(
                        Capsule()
                            .fill(
                                LinearGradient(
                                    colors: [Color.white.opacity(hovering ? 0.28 : 0.16), Color.clear],
                                    startPoint: .top,
                                    endPoint: .bottom
                                )
                            )
                    )
                    .overlay(
                        Capsule().strokeBorder(Color.white.opacity(hovering ? 0.45 : 0.22), lineWidth: 1)
                    )
            )
            .shadow(color: startColor.opacity(hovering ? 0.42 : 0.24),
                    radius: hovering ? 12 : 6, x: 0, y: hovering ? 5 : 2)
            .opacity(enabled ? 1 : 0.45)
            .offset(y: hovering && enabled && !configuration.isPressed && V.motionAllowed ? -1.5 : 0)
            .scaleEffect(configuration.isPressed && V.motionAllowed ? 0.96 : (hovering && enabled && V.motionAllowed ? 1.02 : 1.0))
            .animation(V.motionAllowed ? V.spring : nil, value: configuration.isPressed)
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)
            .onHover { hovering = $0 }
            .contentShape(Capsule())
    }
}

/// Tertiary: text-only, for row actions and "Retry"-style affordances.
struct VQuietButtonStyle: ButtonStyle {
    var tint: Color = V.accent
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(V.Font.label)
            .foregroundStyle(tint.opacity(configuration.isPressed ? 0.7 : 1))
            .padding(.horizontal, V.Space.s)
            .padding(.vertical, V.Space.xs)
            .background(
                RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                    .fill(configuration.isPressed ? tint.opacity(0.08) : .clear)
            )
            .opacity(enabled ? 1 : 0.4)
            .contentShape(RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
    }
}

/// Destructive: used for disconnect, delete, revoke. Red text, quiet surface, so
/// it reads as a deliberate act without dominating the screen.
struct VDestructiveButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(V.Font.label)
            .foregroundStyle(V.danger)
            .padding(.horizontal, V.Space.m)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                    .fill(configuration.isPressed ? V.dangerSoft : .clear)
            )
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                    .strokeBorder(V.danger.opacity(0.28), lineWidth: 1)
            )
            .opacity(enabled ? 1 : 0.4)
            .contentShape(RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
    }
}

/// An icon-only button that always carries a tooltip and an accessibility label —
/// the two things the earlier icon buttons were missing.
struct IconAction: View {
    let symbol: String
    let help: String
    var tint: Color = V.textSecondary
    var isActive = false
    let action: () -> Void

    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(isActive ? V.accent : tint)
                .frame(width: 28, height: 26)
                .background(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .fill(hovering ? V.fill : .clear)
                )
                .contentShape(RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help(help)
        .accessibilityLabel(help)
        .animation(V.motionAllowed ? V.quick : nil, value: hovering)
    }
}

/// A compact labelled switch for a toolbar, e.g. "AI voice: On".
struct InlineToggleChip: View {
    let title: String
    let valueText: String
    @Binding var isOn: Bool
    var symbol: String
    var disabled = false

    var body: some View {
        Button {
            guard !disabled else { return }
            V.animate { isOn.toggle() }
        } label: {
            HStack(spacing: V.Space.xs + 1) {
                Image(systemName: symbol)
                    .font(.system(size: 11, weight: .semibold))
                Text("\(title): \(valueText)")
                    .font(V.Font.caption.weight(.medium))
            }
            .foregroundStyle(disabled ? V.textTertiary : (isOn ? V.accent : V.textSecondary))
            .padding(.horizontal, V.Space.s + 1)
            .padding(.vertical, 4)
            .background(
                Capsule().fill(isOn && !disabled ? V.accentSoft : V.fill)
            )
            .overlay(
                Capsule().strokeBorder(isOn && !disabled ? V.accent.opacity(0.30) : V.border,
                                       lineWidth: 1)
            )
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .help("\(title) — currently \(valueText)")
        .accessibilityLabel(title)
        .accessibilityValue(valueText)
    }
}

/// Prompt asking before a destructive or irreversible act.
struct ConfirmDialog: ViewModifier {
    let title: String
    let message: String
    let confirmTitle: String
    @Binding var isPresented: Bool
    var destructive = true
    let onConfirm: () -> Void

    func body(content: Content) -> some View {
        content.alert(title, isPresented: $isPresented) {
            Button(confirmTitle, role: destructive ? .destructive : nil, action: onConfirm)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(message)
        }
    }
}

extension View {
    func vConfirm(_ title: String, message: String, confirm: String,
                  isPresented: Binding<Bool>, destructive: Bool = true,
                  onConfirm: @escaping () -> Void) -> some View {
        modifier(ConfirmDialog(title: title, message: message, confirmTitle: confirm,
                               isPresented: isPresented, destructive: destructive,
                               onConfirm: onConfirm))
    }
}

/// A `ButtonStyle` eraser, so one button builder can choose between the shared
/// styles at runtime (a primary action for a read, a secondary one for a step
/// that will ask before it acts).
struct AnyButtonStyle: ButtonStyle {
    private let make: (Configuration) -> AnyView

    init<S: ButtonStyle>(_ style: S) {
        make = { configuration in AnyView(style.makeBody(configuration: configuration)) }
    }

    func makeBody(configuration: Configuration) -> some View { make(configuration) }
}
