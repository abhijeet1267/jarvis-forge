import SwiftUI

// MARK: - Ambient Animated Background

/// Softly drifting Aurora gradient orbs and delicate neural-constellation lines
/// rendered behind the main workspace. Respects `V.motionAllowed` (Reduce Motion)
/// and adapts cleanly to both Aurora Light and Dark themes.
struct AmbientAuroraBackground: View {
    @ObservedObject private var appearance = VantageAppearance.shared

    var body: some View {
        ZStack {
            V.background

            if V.motionAllowed {
                TimelineView(.animation(minimumInterval: 1.0 / 24.0)) { timeline in
                    let t = timeline.date.timeIntervalSinceReferenceDate
                    auroraLayer(time: t)
                }
            } else {
                auroraLayer(time: 0)
            }
        }
        .ignoresSafeArea()
        .allowsHitTesting(false)
    }

    @ViewBuilder
    private func auroraLayer(time t: TimeInterval) -> some View {
        let isDark = appearance.choice == .dark
        let orbOpacity: Double = isDark ? 0.20 : 0.14
        let lineOpacity: Double = isDark ? 0.11 : 0.085

        Canvas { context, size in
            let w = size.width
            let h = size.height
            guard w > 10, h > 10 else { return }

            // 3 softly drifting luminous Aurora orbs
            let orbs: [(cx: CGFloat, cy: CGFloat, r: CGFloat, color: Color)] = [
                (
                    w * (0.18 + 0.06 * CGFloat(sin(t * 0.28))),
                    h * (0.16 + 0.05 * CGFloat(cos(t * 0.22))),
                    max(w, h) * 0.34,
                    V.accent
                ),
                (
                    w * (0.82 + 0.06 * CGFloat(cos(t * 0.24))),
                    h * (0.26 + 0.06 * CGFloat(sin(t * 0.19))),
                    max(w, h) * 0.32,
                    V.violet
                ),
                (
                    w * (0.58 + 0.07 * CGFloat(sin(t * 0.20 + 1.4))),
                    h * (0.84 + 0.05 * CGFloat(cos(t * 0.25))),
                    max(w, h) * 0.30,
                    V.azure
                ),
            ]

            for orb in orbs {
                let rect = CGRect(x: orb.cx - orb.r, y: orb.cy - orb.r, width: orb.r * 2, height: orb.r * 2)
                let grad = Gradient(colors: [
                    orb.color.opacity(orbOpacity),
                    orb.color.opacity(orbOpacity * 0.35),
                    Color.clear,
                ])
                context.fill(
                    Path(ellipseIn: rect),
                    with: .radialGradient(grad, center: CGPoint(x: orb.cx, y: orb.cy), startRadius: 0, endRadius: orb.r)
                )
            }

            // Subtle floating neural-constellation nodes & connecting filaments
            let nodeCount = 14
            var points: [CGPoint] = []
            points.reserveCapacity(nodeCount)
            for i in 0..<nodeCount {
                let seed = Double(i) * 1.73
                let bx = (0.08 + 0.84 * (Double((i * 37) % 100) / 100.0))
                let by = (0.08 + 0.84 * (Double((i * 53 + 17) % 100) / 100.0))
                let dx = 0.022 * sin(t * 0.42 + seed)
                let dy = 0.022 * cos(t * 0.36 + seed * 1.2)
                points.append(CGPoint(x: w * CGFloat(bx + dx), y: h * CGFloat(by + dy)))
            }

            let maxDist = min(w, h) * 0.30
            for i in 0..<points.count {
                for j in (i + 1)..<points.count {
                    let a = points[i], b = points[j]
                    let dist = hypot(a.x - b.x, a.y - b.y)
                    if dist < maxDist {
                        let alpha = (1.0 - dist / maxDist) * lineOpacity
                        var p = Path()
                        p.move(to: a)
                        p.addLine(to: b)
                        context.stroke(p, with: .color(V.accent.opacity(alpha)), lineWidth: 0.9)
                    }
                }
            }

            for (idx, pt) in points.enumerated() {
                let dotColor = idx % 3 == 0 ? V.accent : (idx % 3 == 1 ? V.violet : V.azure)
                let r: CGFloat = idx % 4 == 0 ? 2.8 : 2.0
                context.fill(
                    Path(ellipseIn: CGRect(x: pt.x - r, y: pt.y - r, width: r * 2, height: r * 2)),
                    with: .color(dotColor.opacity(lineOpacity * 2.4))
                )
            }
        }
    }
}

// MARK: - Hero Aurora Wave Illustration

/// Layered Aurora light-ribbon & node artwork for hero banners.
struct HeroAuroraVisualArt: View {
    var body: some View {
        Canvas { context, size in
            let w = size.width
            let h = size.height
            guard w > 10, h > 10 else { return }

            let ribbons: [(yOffset: CGFloat, amp: CGFloat, freq: CGFloat, phase: CGFloat, color: Color, width: CGFloat)] = [
                (h * 0.28, h * 0.16, 1.8, 0.2, V.violet.opacity(0.22), 2.2),
                (h * 0.46, h * 0.18, 1.5, 1.1, V.azure.opacity(0.20), 2.0),
                (h * 0.66, h * 0.14, 2.1, 2.0, V.accent.opacity(0.24), 2.4),
            ]

            for ribbon in ribbons {
                var path = Path()
                let steps = 48
                for s in 0...steps {
                    let frac = CGFloat(s) / CGFloat(steps)
                    let x = frac * w
                    let y = ribbon.yOffset + sin(frac * .pi * ribbon.freq + ribbon.phase) * ribbon.amp
                    if s == 0 {
                        path.move(to: CGPoint(x: x, y: y))
                    } else {
                        path.addLine(to: CGPoint(x: x, y: y))
                    }
                }
                context.stroke(path, with: .color(ribbon.color), style: StrokeStyle(lineWidth: ribbon.width, lineCap: .round))

                // Soft glowing area ribbon beneath
                var fillPath = path
                fillPath.addLine(to: CGPoint(x: w, y: h))
                fillPath.addLine(to: CGPoint(x: 0, y: h))
                fillPath.closeSubpath()
                context.fill(
                    fillPath,
                    with: .linearGradient(
                        Gradient(colors: [ribbon.color.opacity(0.32), Color.clear]),
                        startPoint: CGPoint(x: w * 0.5, y: ribbon.yOffset - ribbon.amp),
                        endPoint: CGPoint(x: w * 0.5, y: h)
                    )
                )
            }
        }
        .allowsHitTesting(false)
    }
}

// MARK: - Glassmorphic 3D AI Bot Avatar

/// Crisp vector-rendered 3D porcelain-and-gold Vantage AI companion bot with
/// blinking expressive eyes, gentle hover-float, and live voice-reactive visor.
struct VantageBotAvatar: View {
    var size: CGFloat = 56
    var isListening: Bool = false
    var audioLevel: Float = 0
    var statusColor: Color = V.jade

    @State private var floating = false
    @State private var blinking = false
    @State private var haloSpin = false

    var body: some View {
        ZStack {
            // Luminous orbital halo ring
            Circle()
                .stroke(
                    AngularGradient(
                        colors: [
                            (isListening ? V.danger : V.violet).opacity(0.65),
                            (isListening ? V.amber : V.azure).opacity(0.60),
                            V.accent.opacity(0.70),
                            (isListening ? V.danger : V.violet).opacity(0.65),
                        ],
                        center: .center
                    ),
                    lineWidth: max(1.8, size * 0.042)
                )
                .frame(width: size * 1.14, height: size * 1.14)
                .rotationEffect(.degrees(haloSpin ? 360 : 0))
                .blur(radius: size * 0.025)

            // Soft ambient glow behind bot
            Circle()
                .fill(
                    RadialGradient(
                        colors: [
                            (isListening ? V.danger : V.violet).opacity(0.28),
                            V.azure.opacity(0.14),
                            Color.clear,
                        ],
                        center: .center,
                        startRadius: size * 0.1,
                        endRadius: size * 0.65
                    )
                )
                .frame(width: size * 1.25, height: size * 1.25)

            // Bot body + head assembly
            VStack(spacing: size * 0.03) {
                // Antenna nub
                Circle()
                    .fill(isListening ? V.danger : V.accent)
                    .frame(width: size * 0.11, height: size * 0.11)
                    .shadow(color: (isListening ? V.danger : V.accent).opacity(0.6), radius: 3)

                // Ceramic porcelain head with gold trim
                ZStack {
                    RoundedRectangle(cornerRadius: size * 0.30, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: [Color(red: 0.99, green: 0.985, blue: 0.96), Color(red: 0.91, green: 0.90, blue: 0.87)],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                        )
                        .overlay(
                            RoundedRectangle(cornerRadius: size * 0.30, style: .continuous)
                                .strokeBorder(V.gold.opacity(0.85), lineWidth: max(1.2, size * 0.03))
                        )
                        .shadow(color: Color.black.opacity(0.14), radius: size * 0.08, x: 0, y: size * 0.05)

                    // Dark glass visor
                    RoundedRectangle(cornerRadius: size * 0.20, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: [Color(red: 0.11, green: 0.12, blue: 0.18), Color(red: 0.17, green: 0.18, blue: 0.26)],
                                startPoint: .top,
                                endPoint: .bottom
                            )
                        )
                        .frame(width: size * 0.66, height: size * 0.36)
                        .overlay(
                            RoundedRectangle(cornerRadius: size * 0.20, style: .continuous)
                                .strokeBorder(Color.white.opacity(0.18), lineWidth: 0.8)
                        )

                    // Expressive visor eyes or live voice bars
                    if isListening {
                        HStack(spacing: size * 0.04) {
                            ForEach(0..<4, id: \.self) { idx in
                                let factor: CGFloat = (idx == 1 || idx == 2) ? 1.0 : 0.65
                                let h = max(size * 0.07, min(size * 0.24, size * 0.08 + CGFloat(audioLevel) * size * 0.22 * factor))
                                Capsule()
                                    .fill(LinearGradient(colors: [V.danger, V.amber], startPoint: .top, endPoint: .bottom))
                                    .frame(width: max(2.2, size * 0.06), height: h)
                            }
                        }
                    } else {
                        HStack(spacing: size * 0.16) {
                            botEye(color: V.violet)
                            botEye(color: V.azure)
                        }
                    }
                }
                .frame(width: size * 0.86, height: size * 0.56)

                // Sleek floating hover-pod torso
                Capsule()
                    .fill(
                        LinearGradient(
                            colors: [Color(red: 0.98, green: 0.97, blue: 0.94), Color(red: 0.88, green: 0.86, blue: 0.82)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    .overlay(
                        Capsule().strokeBorder(V.gold.opacity(0.75), lineWidth: max(1, size * 0.025))
                    )
                    .overlay(
                        Circle()
                            .fill(statusColor)
                            .frame(width: size * 0.09, height: size * 0.09)
                            .shadow(color: statusColor.opacity(0.7), radius: 2)
                    )
                    .frame(width: size * 0.44, height: size * 0.18)
            }
            .offset(y: floating && V.motionAllowed ? -size * 0.06 : size * 0.04)
        }
        .frame(width: size * 1.25, height: size * 1.25)
        .onAppear {
            guard V.motionAllowed else { return }
            withAnimation(.easeInOut(duration: 2.2).repeatForever(autoreverses: true)) {
                floating = true
            }
            withAnimation(.linear(duration: 9.0).repeatForever(autoreverses: false)) {
                haloSpin = true
            }
            startBlinkLoop()
        }
    }

    private func botEye(color: Color) -> some View {
        Capsule()
            .fill(color)
            .frame(width: max(3, size * 0.12), height: blinking ? max(1.5, size * 0.025) : max(3.5, size * 0.13))
            .shadow(color: color.opacity(0.85), radius: 3)
            .animation(.easeInOut(duration: 0.11), value: blinking)
    }

    private func startBlinkLoop() {
        Task { @MainActor in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 3_600_000_000)
                blinking = true
                try? await Task.sleep(nanoseconds: 140_000_000)
                blinking = false
            }
        }
    }
}

// MARK: - Interactive Draggable Floating Bot Companion Overlay

/// Draggable floating AI companion bot that can be positioned anywhere across
/// the Vantage window, remembers its coordinates, never overlaps composers by
/// default, and opens a smart-positioned quick-action dock on click.
struct FloatingBotCompanion: View {
    @ObservedObject var backend: BackendManager
    let onNavigate: (NavItem) -> Void
    let onSearch: () -> Void

    @AppStorage("VantageBotPosX") private var savedX: Double = -1
    @AppStorage("VantageBotPosY") private var savedY: Double = -1

    @State private var expanded = false
    @State private var docked = false
    @State private var hovering = false
    @State private var dragOffset: CGSize = .zero
    @State private var isDragging = false

    private var statusColor: Color {
        ConnectionPresentation(backend: backend).colour
    }

    private func clampedPosition(in size: CGSize) -> CGPoint {
        let marginX: CGFloat = 44
        let marginTop: CGFloat = 48
        let marginBottom: CGFloat = 52
        let defaultX = max(marginX, size.width - 52)
        // Default above bottom composers/Send buttons so it never blocks typing.
        let defaultY = max(marginTop, size.height - 148)
        let rawX = savedX >= 0 ? CGFloat(savedX) : defaultX
        let rawY = savedY >= 0 ? CGFloat(savedY) : defaultY
        let x = min(max(rawX + dragOffset.width, marginX), max(marginX, size.width - marginX))
        let y = min(max(rawY + dragOffset.height, marginTop), max(marginTop, size.height - marginBottom))
        return CGPoint(x: x, y: y)
    }

    var body: some View {
        GeometryReader { geo in
            let pos = clampedPosition(in: geo.size)
            let openDownward = pos.y < geo.size.height * 0.44
            let alignLeading = pos.x < geo.size.width * 0.35

            ZStack(alignment: .topLeading) {
                if expanded && !docked {
                    let cardWidth: CGFloat = 232
                    let cardHeight: CGFloat = 230
                    let cardX: CGFloat = alignLeading
                        ? min(max(pos.x + cardWidth * 0.42, cardWidth / 2 + 16), geo.size.width - cardWidth / 2 - 16)
                        : min(max(pos.x - cardWidth * 0.38, cardWidth / 2 + 16), geo.size.width - cardWidth / 2 - 16)
                    let cardY: CGFloat = openDownward
                        ? min(pos.y + cardHeight / 2 + 38, geo.size.height - cardHeight / 2 - 16)
                        : max(pos.y - cardHeight / 2 - 38, cardHeight / 2 + 16)

                    quickDockCard(in: geo.size)
                        .position(x: cardX, y: cardY)
                        .transition(.asymmetric(
                            insertion: .scale(scale: 0.90).combined(with: .opacity),
                            removal: .scale(scale: 0.92).combined(with: .opacity)
                        ))
                }

                botHandle
                    .position(x: pos.x, y: pos.y)
                    .gesture(
                        DragGesture(minimumDistance: 4)
                            .onChanged { value in
                                if !isDragging {
                                    isDragging = true
                                    if expanded { expanded = false }
                                }
                                dragOffset = value.translation
                            }
                            .onEnded { _ in
                                let finalPos = clampedPosition(in: geo.size)
                                savedX = Double(finalPos.x)
                                savedY = Double(finalPos.y)
                                dragOffset = .zero
                                isDragging = false
                            }
                    )
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private var botHandle: some View {
        if docked {
            Button {
                guard !isDragging else { return }
                V.animate(V.spring) { docked = false }
            } label: {
                HStack(spacing: 6) {
                    Circle()
                        .fill(statusColor)
                        .frame(width: 7, height: 7)
                    Image(systemName: "sparkles")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundStyle(V.accent)
                    Text("Bot")
                        .font(V.Font.caption.weight(.semibold))
                        .foregroundStyle(V.text)
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 7)
                .background(V.elevated.opacity(0.96), in: Capsule())
                .overlay(Capsule().strokeBorder(V.accent.opacity(0.4), lineWidth: 1))
                .shadow(color: V.accent.opacity(0.22), radius: 8, x: 0, y: 3)
                .scaleEffect(isDragging ? 1.06 : 1.0)
            }
            .buttonStyle(.plain)
            .help("Drag to move · Click to restore Vantage Floating Bot")
        } else {
            ZStack(alignment: .topTrailing) {
                VantageBotAvatar(size: 46, statusColor: statusColor)
                    .scaleEffect(isDragging ? 1.12 : (hovering && V.motionAllowed ? 1.07 : 1.0))
                    .shadow(color: isDragging ? V.violet.opacity(0.35) : Color.clear, radius: 12, x: 0, y: 4)
                    .animation(V.motionAllowed ? V.spring : nil, value: hovering)
                    .animation(V.motionAllowed ? V.spring : nil, value: isDragging)

                Circle()
                    .fill(statusColor)
                    .frame(width: 10, height: 10)
                    .overlay(Circle().strokeBorder(V.elevated, lineWidth: 2))
                    .offset(x: -4, y: 4)
            }
            .contentShape(Circle())
            .onTapGesture {
                guard !isDragging else { return }
                V.animate(V.spring) { expanded.toggle() }
            }
            .onHover { hovering = $0 }
            .help("Drag anywhere on screen · Click for quick voice & command shortcuts")
            .accessibilityLabel("Vantage Companion Bot — draggable")
        }
    }

    private func quickDockCard(in size: CGSize) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                VIconBadge(symbol: "sparkles", color: V.violet, size: 26, iconSize: 12)
                VStack(alignment: .leading, spacing: 1) {
                    Text("Vantage Bot")
                        .font(V.Font.label)
                        .foregroundStyle(V.text)
                    Text("Drag anywhere · \(ConnectionPresentation(backend: backend).shortLabel)")
                        .font(.system(size: 10))
                        .foregroundStyle(statusColor)
                }
                Spacer()
                Button {
                    V.animate(V.spring) {
                        savedX = -1
                        savedY = -1
                    }
                } label: {
                    Image(systemName: "arrow.counterclockwise")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(V.textTertiary)
                }
                .buttonStyle(.plain)
                .help("Reset bot to default position")

                Button {
                    V.animate(V.spring) {
                        expanded = false
                        docked = true
                    }
                } label: {
                    Image(systemName: "minus.circle")
                        .font(.system(size: 13))
                        .foregroundStyle(V.textTertiary)
                }
                .buttonStyle(.plain)
                .help("Minimize floating bot")
            }

            Divider().opacity(0.6)

            VStack(spacing: 6) {
                botActionRow(title: "Speak to Vantage", symbol: "waveform.circle.fill", tint: V.violet) {
                    expanded = false
                    onNavigate(.voiceOperator)
                }
                botActionRow(title: "Command Center", symbol: "bubble.left.and.bubble.right.fill", tint: V.accent) {
                    expanded = false
                    onNavigate(.command)
                }
                botActionRow(title: "Mission Control", symbol: "target", tint: V.amber) {
                    expanded = false
                    onNavigate(.missions)
                }
                botActionRow(title: "Quick Search (⌘K)", symbol: "magnifyingglass", tint: V.azure) {
                    expanded = false
                    onSearch()
                }
            }
        }
        .padding(12)
        .frame(width: 232)
        .background(V.elevated.opacity(0.98), in: RoundedRectangle(cornerRadius: 15, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 15, style: .continuous)
                .strokeBorder(V.accent.opacity(0.34), lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.18), radius: 20, x: 0, y: 8)
    }

    private func botActionRow(title: String, symbol: String, tint: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: symbol)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(tint)
                    .frame(width: 18)
                Text(title)
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.text)
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.system(size: 9, weight: .bold))
                    .foregroundStyle(V.textTertiary)
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 6.5)
            .background(tint.opacity(0.08), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(tint.opacity(0.18), lineWidth: 1))
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Live Architecture Pipeline Diagram

/// Animated 5-stage system architecture flow diagram with glowing signal pulses
/// moving from Voice/Text Input through Planner, Safety Gate, Tools, to Verified Output.
struct SystemPipelineDiagram: View {
    let toolCount: Int
    let providerName: String
    let isRunning: Bool
    let onSelectStage: (NavItem) -> Void

    private struct Stage: Identifiable {
        let id: String
        let title: String
        let subtitle: String
        let symbol: String
        let color: Color
        let destination: NavItem
    }

    private var stages: [Stage] {
        [
            Stage(id: "input", title: "Voice & Chat", subtitle: "Natural input", symbol: "waveform.circle.fill", color: V.violet, destination: .voiceOperator),
            Stage(id: "planner", title: "AI Planner", subtitle: providerName.isEmpty ? "Routing" : providerName, symbol: "cpu.fill", color: V.azure, destination: .providers),
            Stage(id: "gate", title: "Safety Gate", subtitle: "Policy check", symbol: "checkmark.shield.fill", color: V.amber, destination: .safety),
            Stage(id: "tools", title: "Tool Engine", subtitle: toolCount > 0 ? "\(toolCount) tools" : "Ready", symbol: "wrench.and.screwdriver.fill", color: V.accent, destination: .skills),
            Stage(id: "verify", title: "Verified", subtitle: "Read-back", symbol: "checkmark.seal.fill", color: V.emerald, destination: .missions),
        ]
    }

    var body: some View {
        Card(padding: V.Space.l) {
            VStack(alignment: .leading, spacing: V.Space.m) {
                HStack {
                    HStack(spacing: 7) {
                        VIconBadge(symbol: "point.3.connected.trianglepath.dotted", color: V.violet, size: 28, iconSize: 13)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Live Execution Architecture")
                                .font(V.Font.cardTitle)
                                .foregroundStyle(V.text)
                            Text("Every voice or chat request flows through planning, safety gating, and verification")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        }
                    }
                    Spacer()
                    StatusPill(kind: isRunning ? .connected : .pending, text: isRunning ? "Pipeline Active" : "Standby")
                }

                ZStack {
                    // Animated connecting rails + traveling light pulses
                    if V.motionAllowed && isRunning {
                        TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { timeline in
                            pipelineRailCanvas(phase: timeline.date.timeIntervalSinceReferenceDate)
                        }
                        .frame(height: 56)
                    } else {
                        pipelineRailCanvas(phase: 0)
                            .frame(height: 56)
                    }

                    HStack(spacing: 8) {
                        ForEach(stages) { stage in
                            PipelineStageNode(
                                title: stage.title,
                                subtitle: stage.subtitle,
                                symbol: stage.symbol,
                                color: stage.color
                            ) {
                                onSelectStage(stage.destination)
                            }
                        }
                    }
                }
            }
        }
    }

    private func pipelineRailCanvas(phase: TimeInterval) -> some View {
        Canvas { context, size in
            let y = size.height * 0.36
            let startX = size.width * 0.08
            let endX = size.width * 0.92
            var rail = Path()
            rail.move(to: CGPoint(x: startX, y: y))
            rail.addLine(to: CGPoint(x: endX, y: y))
            context.stroke(rail, with: .color(V.borderStrong.opacity(0.6)), style: StrokeStyle(lineWidth: 2, dash: [4, 4]))

            if isRunning {
                let progress = CGFloat((phase * 0.42).truncatingRemainder(dividingBy: 1.0))
                let pulseX = startX + (endX - startX) * progress
                let glowRect = CGRect(x: pulseX - 18, y: y - 4, width: 36, height: 8)
                context.fill(
                    Path(roundedRect: glowRect, cornerRadius: 4),
                    with: .linearGradient(
                        Gradient(colors: [Color.clear, V.accent, V.violet, Color.clear]),
                        startPoint: CGPoint(x: glowRect.minX, y: y),
                        endPoint: CGPoint(x: glowRect.maxX, y: y)
                    )
                )
            }
        }
    }
}

private struct PipelineStageNode: View {
    let title: String
    let subtitle: String
    let symbol: String
    let color: Color
    let onTap: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: onTap) {
            VStack(spacing: 5) {
                VIconBadge(symbol: symbol, color: color, size: 34, iconSize: 14)
                    .scaleEffect(hovering && V.motionAllowed ? 1.1 : 1.0)
                    .shadow(color: hovering ? color.opacity(0.32) : Color.clear, radius: 7, x: 0, y: 2)
                Text(title)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(V.text)
                    .lineLimit(1)
                Text(subtitle)
                    .font(.system(size: 10))
                    .foregroundStyle(V.textTertiary)
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 6)
            .background(hovering ? color.opacity(0.06) : Color.clear,
                        in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
    }
}

// MARK: - Live Health Rings & Telemetry Wave Diagrams

/// Animated circular progress rings showing AI Provider readiness, Device
/// connectivity, and Safety/Approval queue health.
struct SystemHealthRingsDiagram: View {
    let providersConfigured: Int
    let providersTotal: Int
    let devicesOnline: Int
    let devicesTotal: Int
    let pendingApprovals: Int

    @State private var animateRings = false

    private var providerRatio: Double {
        guard providersTotal > 0 else { return 0.0 }
        return Double(providersConfigured) / Double(providersTotal)
    }

    private var deviceRatio: Double {
        guard devicesTotal > 0 else { return 1.0 }
        return Double(devicesOnline) / Double(devicesTotal)
    }

    private var safetyRatio: Double {
        pendingApprovals == 0 ? 1.0 : max(0.25, 1.0 - Double(pendingApprovals) * 0.15)
    }

    var body: some View {
        Card(padding: V.Space.l) {
            VStack(alignment: .leading, spacing: V.Space.m) {
                HStack(spacing: 7) {
                    VIconBadge(symbol: "chart.pie.fill", color: V.azure, size: 28, iconSize: 13)
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Live Readiness Gauges")
                            .font(V.Font.cardTitle)
                            .foregroundStyle(V.text)
                        Text("Real-time provider, device, and approval posture")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                    }
                }

                HStack(spacing: V.Space.l) {
                    RingGaugeItem(
                        title: "AI Providers",
                        detail: "\(providersConfigured)/\(max(providersTotal, 1)) ready",
                        progress: animateRings ? providerRatio : 0,
                        color: V.violet
                    )
                    RingGaugeItem(
                        title: "Devices Online",
                        detail: "\(devicesOnline)/\(max(devicesTotal, 1)) active",
                        progress: animateRings ? deviceRatio : 0,
                        color: V.azure
                    )
                    RingGaugeItem(
                        title: "Safety Queue",
                        detail: pendingApprovals == 0 ? "All clear" : "\(pendingApprovals) waiting",
                        progress: animateRings ? safetyRatio : 0,
                        color: pendingApprovals == 0 ? V.emerald : V.amber
                    )
                }
                .frame(maxWidth: .infinity)
            }
        }
        .onAppear {
            V.animate(.spring(response: 0.75, dampingFraction: 0.82)) {
                animateRings = true
            }
        }
    }
}

private struct RingGaugeItem: View {
    let title: String
    let detail: String
    let progress: Double
    let color: Color

    var body: some View {
        VStack(spacing: 8) {
            ZStack {
                Circle()
                    .stroke(color.opacity(0.14), lineWidth: 7)
                Circle()
                    .trim(from: 0, to: max(0.05, min(1.0, progress)))
                    .stroke(
                        AngularGradient(colors: [color.opacity(0.6), color], center: .center),
                        style: StrokeStyle(lineWidth: 7, lineCap: .round)
                    )
                    .rotationEffect(.degrees(-90))
                    .shadow(color: color.opacity(0.28), radius: 4)
                Text("\(Int(round(progress * 100)))%")
                    .font(.system(size: 13.5, weight: .bold, design: .rounded).monospacedDigit())
                    .foregroundStyle(V.text)
            }
            .frame(width: 64, height: 64)

            VStack(spacing: 1) {
                Text(title)
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.text)
                Text(detail)
                    .font(.system(size: 10.5))
                    .foregroundStyle(V.textTertiary)
            }
        }
        .frame(maxWidth: .infinity)
    }
}

/// Animated multi-wave telemetry card showing live engine pulse and active workload.
struct ActivityWaveCard: View {
    let toolCount: Int
    let runningTasks: Int
    let isRunning: Bool

    var body: some View {
        Card(padding: V.Space.l) {
            VStack(alignment: .leading, spacing: V.Space.m) {
                HStack {
                    HStack(spacing: 7) {
                        VIconBadge(symbol: "waveform.path.ecg", color: V.emerald, size: 28, iconSize: 13)
                        VStack(alignment: .leading, spacing: 1) {
                            Text("Neural Engine Pulse")
                                .font(V.Font.cardTitle)
                                .foregroundStyle(V.text)
                            Text(isRunning ? "Live tool bus & scheduler heartbeat" : "Waiting for backend signal")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        }
                    }
                    Spacer()
                }

                if V.motionAllowed && isRunning {
                    TimelineView(.animation(minimumInterval: 1.0 / 30.0)) { timeline in
                        waveCanvas(phase: timeline.date.timeIntervalSinceReferenceDate)
                    }
                    .frame(height: 58)
                } else {
                    waveCanvas(phase: 0)
                        .frame(height: 58)
                }

                HStack(spacing: 8) {
                    telemetryPill(label: "Tools", value: "\(toolCount)", color: V.violet)
                    telemetryPill(label: "Running", value: "\(runningTasks)", color: V.azure)
                    telemetryPill(label: "Engine", value: isRunning ? "Live" : "Idle", color: isRunning ? V.emerald : V.warning)
                }
            }
        }
    }

    private func telemetryPill(label: String, value: String, color: Color) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(value)
                .font(.system(size: 12.5, weight: .bold, design: .rounded).monospacedDigit())
                .foregroundStyle(color)
            Text(label)
                .font(.system(size: 10))
                .foregroundStyle(V.textTertiary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 9)
        .padding(.vertical, 5)
        .background(color.opacity(0.08), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(color.opacity(0.18), lineWidth: 1))
    }

    private func waveCanvas(phase t: TimeInterval) -> some View {
        Canvas { context, size in
            let w = size.width
            let h = size.height
            guard w > 10, h > 10 else { return }

            let waves: [(amp: CGFloat, freq: CGFloat, speed: Double, color: Color)] = [
                (h * 0.24, 2.2, 1.5, V.violet),
                (h * 0.18, 3.0, -1.1, V.azure),
                (h * 0.14, 1.7, 0.9, V.emerald),
            ]

            for wave in waves {
                var path = Path()
                let steps = 54
                for i in 0...steps {
                    let frac = CGFloat(i) / CGFloat(steps)
                    let x = frac * w
                    let env = sin(frac * .pi)
                    let y = h * 0.55 + sin(frac * .pi * wave.freq + CGFloat(t * wave.speed)) * wave.amp * env
                    if i == 0 {
                        path.move(to: CGPoint(x: x, y: y))
                    } else {
                        path.addLine(to: CGPoint(x: x, y: y))
                    }
                }
                context.stroke(path, with: .color(wave.color.opacity(0.75)), style: StrokeStyle(lineWidth: 2, lineCap: .round))

                var fill = path
                fill.addLine(to: CGPoint(x: w, y: h))
                fill.addLine(to: CGPoint(x: 0, y: h))
                fill.closeSubpath()
                context.fill(
                    fill,
                    with: .linearGradient(
                        Gradient(colors: [wave.color.opacity(0.16), Color.clear]),
                        startPoint: CGPoint(x: w * 0.5, y: 0),
                        endPoint: CGPoint(x: w * 0.5, y: h)
                    )
                )
            }
        }
    }
}
