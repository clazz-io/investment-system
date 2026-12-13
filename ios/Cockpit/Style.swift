import SwiftUI

extension Color {
    static let hero = Color(red: 22 / 255, green: 43 / 255, blue: 41 / 255)
    static func ink(_ mode: ColorScheme) -> Color {
        mode == .dark
            ? Color(white: 0.96)
            : Color(red: 24 / 255, green: 38 / 255, blue: 52 / 255)
    }
    static func muted(_ mode: ColorScheme) -> Color {
        mode == .dark ? Color(white: 0.69) : Color(red: 0.34, green: 0.40, blue: 0.47)
    }
    static func accent(_ mode: ColorScheme) -> Color {
        mode == .dark
            ? Color(red: 0.51, green: 0.88, blue: 0.76) : Color(red: 0.08, green: 0.40, blue: 0.32)
    }
    static func warning(_ mode: ColorScheme) -> Color {
        mode == .dark ? Color(red: 1, green: 0.76, blue: 0.41) : Color(red: 0.55, green: 0.32, blue: 0.03)
    }
    static func surface(_ mode: ColorScheme) -> Color {
        mode == .dark ? Color(white: 0.155) : .white
    }
    static func canvas(_ mode: ColorScheme) -> Color {
        mode == .dark
            ? Color(white: 29 / 255)
            : Color(red: 0.962, green: 0.973, blue: 0.968)
    }
}

struct Page<Content: View>: View {
    var feature = false
    var eager = false
    @Environment(\.colorScheme) private var mode
    @ViewBuilder let content: Content
    @ViewBuilder private var stack: some View {
        if eager {
            VStack(alignment: .leading, spacing: 16) { content }
        } else {
            LazyVStack(alignment: .leading, spacing: 16) { content }
        }
    }
    var body: some View {
        ScrollView {
            stack
                .foregroundStyle(Color.ink(mode))
                .padding(.horizontal, 22).padding(.top, 12).padding(.bottom, 40)
                .frame(maxWidth: 680).frame(maxWidth: .infinity)
                .background(alignment: .top) {
                    if feature { Facade(prominent: true).frame(height: 390).offset(y: -50) }
                }
        }.background(Color.canvas(mode).ignoresSafeArea()).scrollDismissesKeyboard(.interactively)
    }
}

struct RowGroup<Content: View>: View {
    @Environment(\.colorScheme) private var mode
    @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0) { content }.frame(maxWidth: .infinity, alignment: .leading)

    }
}

struct Heading: View {
    let title: String
    var detail = ""
    var body: some View {
        Adaptive {
            Text(title).font(.title3.bold()).accessibilityAddTraits(.isHeader)
            if !detail.isEmpty { Text(detail).font(.footnote).readingSecondary() }
        }.padding(.top, 8)
    }
}

struct Adaptive<Content: View>: View {
    @Environment(\.dynamicTypeSize) private var size
    @ViewBuilder let content: Content
    var body: some View {
        if size.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 6) { content }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) { content }.frame(
                maxWidth: .infinity, alignment: .leading)
        }
    }
}

struct Pair: View {
    let key, value: String
    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(key).readingSecondary().fixedSize()
                Spacer(minLength: 0)
                Text(value).monospacedDigit().fixedSize()
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(key).readingSecondary()
                Text(value).monospacedDigit().fixedSize(horizontal: false, vertical: true)
            }
        }.font(.subheadline).frame(minHeight: 44).padding(.vertical, 2).accessibilityElement(
            children: .combine)
    }
}

struct Tag: View {
    @Environment(\.colorScheme) private var mode
    let label: String
    var warning = false
    var body: some View {
        let ink = warning ? Color.warning(mode) : Color.accent(mode)
        HStack(spacing: 6) {
            Circle().fill(ink).frame(width: 6, height: 6)
            Text(label).font(.footnote.weight(.medium))
        }.foregroundStyle(ink)
            .fixedSize(horizontal: false, vertical: true)
    }
}

struct Notice: View {
    @Environment(\.colorScheme) private var mode
    let text: String
    var warning = false
    var body: some View {
        Label(text, systemImage: warning ? "exclamationmark.triangle" : "info.circle")
            .font(.subheadline).foregroundStyle(warning ? Color.warning(mode) : Color.ink(mode).opacity(0.72))
            .fixedSize(horizontal: false, vertical: true).multilineTextAlignment(.leading)
    }
}

struct Limits: View {
    let values: [String]
    var body: some View {
        if !values.isEmpty {
            Notice(text: values.map(Display.label).joined(separator: " · "), warning: true).padding(
                .vertical, 8)
        }
    }
}

struct ActionLabel: View {
    let text: String
    var body: some View {
        HStack {
            Text(text).font(.headline)
            Spacer()
            Image(systemName: "arrow.right").accessibilityHidden(true)
        }
        .padding(.horizontal, 16).padding(.vertical, 8).frame(minHeight: 48)
        .foregroundStyle(.white).background(Color.accent(.light), in: Capsule())
    }
}

struct Tappable<Content: View>: View {
    @ViewBuilder let content: Content
    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 6) { content }.frame(
                maxWidth: .infinity, alignment: .leading)
            Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).readingSecondary()
                .accessibilityHidden(true)
        }.frame(minHeight: 44).padding(.vertical, 8).contentShape(Rectangle()).multilineTextAlignment(
            .leading
        )
        .accessibilityElement(children: .combine)
    }
}

struct Choices: View {
    let titles: [String]
    @Binding var selection: Int
    @Environment(\.colorScheme) private var mode
    @Environment(\.dynamicTypeSize) private var type
    var body: some View {
        let layout =
            type.isAccessibilitySize || titles.count > 3
            ? AnyLayout(VStackLayout(spacing: 2)) : AnyLayout(HStackLayout(spacing: 2))
        layout {
            ForEach(titles.indices, id: \.self) { i in
                Button {
                    selection = i
                } label: {
                    Text(titles[i]).font(.subheadline.weight(i == selection ? .semibold : .regular))
                        .foregroundStyle(i == selection ? Color.accent(mode) : Color.ink(mode))
                        .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 4).padding(.vertical, 6).frame(
                            maxWidth: .infinity, minHeight: 44
                        )
                        .background(
                            i == selection ? Color.accent(mode).opacity(0.12) : Color.clear, in: Capsule()
                        )
                        .contentShape(Rectangle())
                }.buttonStyle(.plain).accessibilityAddTraits(i == selection ? .isSelected : [])
            }
        }.padding(3).floatingGlass(RoundedRectangle(cornerRadius: type.isAccessibilitySize ? 22 : 27))
            .sensoryFeedback(.selection, trigger: selection)
    }
}

struct SecondaryInk: ViewModifier {
    @Environment(\.colorScheme) private var mode
    func body(content: Content) -> some View { content.foregroundStyle(Color.muted(mode)) }
}
extension View {
    func readingSecondary() -> some View { modifier(SecondaryInk()) }
}

// Glass belongs to the controls that move over the reading surface.
extension View {
    @ViewBuilder func floatingGlass(_ shape: some InsettableShape, active: Bool = false) -> some View {
        modifier(Frost(shape: shape, active: active))
    }

    func aboveContent(_ mode: ColorScheme) -> some View {
        self.frame(maxWidth: .infinity).background {
            LinearGradient(
                colors: [
                    Color.canvas(mode).opacity(0), Color.canvas(mode).opacity(0.94), Color.canvas(mode),
                ], startPoint: .top, endPoint: .bottom
            )
            .padding(.top, -28).ignoresSafeArea(edges: .bottom).allowsHitTesting(false)
        }
    }

    @ViewBuilder func readingNavigation() -> some View {
        #if os(iOS)
            self.navigationBarTitleDisplayMode(.inline).toolbar(.visible, for: .navigationBar).toolbar(
                .hidden, for: .tabBar)
        #else
            self
        #endif
    }
}

private struct Frost<S: InsettableShape>: ViewModifier {
    let shape: S
    let active: Bool
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.colorScheme) private var mode
    @ViewBuilder func body(content: Content) -> some View {
        if opaque {
            content.background(Color.surface(mode), in: shape)
                .overlay(shape.strokeBorder(Color.muted(mode).opacity(0.4)))
        } else {
            #if compiler(>=6.2) && os(iOS)
                if #available(iOS 26.0, macOS 26.0, *) {
                    content.glassEffect(active ? .regular.interactive() : .regular, in: shape)
                } else {
                    fallback(content)
                }
            #else
                fallback(content)
            #endif
        }
    }
    private func fallback(_ content: Content) -> some View {
        content.background {
            shape.fill(.ultraThinMaterial).opacity(0.27)
                .background(
                    shape.fill(
                        LinearGradient(
                            colors: [
                                Color.surface(mode).opacity(mode == .dark ? 0.8 : 0.73),
                                Color.surface(mode).opacity(mode == .dark ? 0.51 : 0.32),
                            ], startPoint: .topLeading, endPoint: .bottomTrailing))
                )
                .shadow(color: .black.opacity(mode == .dark ? 0.14 : 0.065), radius: 12, y: 6)
        }
        .overlay(
            shape.strokeBorder(
                LinearGradient(
                    colors: [
                        .white.opacity(mode == .dark ? 0.38 : 0.94), .white.opacity(0.15),
                        .white.opacity(mode == .dark ? 0.26 : 0.75),
                    ], startPoint: .topLeading, endPoint: .bottomTrailing), lineWidth: 0.9
            ).allowsHitTesting(false))

    }
}

// Decorative folded glass, drawn at the size of the device. No market series is plotted.
struct Facade: View {
    @Environment(\.colorScheme) private var mode
    @Environment(\.accessibilityReduceTransparency) private var opaque
    let prominent: Bool
    var body: some View {
        let dark = mode == .dark
        let paper = Color.canvas(mode)
        let sky = dark ? Color(red: 0.05, green: 0.13, blue: 0.24) : Color(red: 0.78, green: 0.88, blue: 0.98)
        ZStack {
            LinearGradient(colors: [sky, paper], startPoint: .topTrailing, endPoint: .bottomLeading)
            if !opaque {
                Canvas { c, size in
                    let w = size.width
                    let h = size.height
                    let ink =
                        dark
                        ? Color(red: 0.23, green: 0.55, blue: 0.95)
                        : Color(red: 0.08, green: 0.35, blue: 0.31)
                    let pale =
                        dark
                        ? Color(red: 0.35, green: 0.72, blue: 0.85)
                        : Color(red: 0.45, green: 0.80, blue: 0.64)
                    // Sweep the outer edge through a fan of narrow reflecting facets.
                    for layer in 0...2 {
                        let count = [39, 42, 26][layer]
                        func pane(_ i: Int) -> (CGPoint, CGPoint, CGPoint, CGPoint) {
                            let t = CGFloat(i) / CGFloat(count)
                            let a = CGFloat(layer)
                            let x = (0.58 + a * 0.13 + 0.65 * t) * w
                            let y = h * (0.48 + 0.23 * a - 0.75 * t + 0.11 * cos(3.14 * t))
                            let end = CGPoint(x: x, y: y)
                            let start = CGPoint(x: w * (1.12 + a * 0.04 + t * 0.38), y: h * 1.14)
                            return (
                                start, CGPoint(x: w * (0.63 + a * 0.13 + t * 0.52), y: h * 0.89),
                                CGPoint(x: x - w * 0.095, y: y + h * 0.14), end
                            )
                        }
                        for i in 0..<count {
                            let (a, b, d, e) = pane(i)
                            let (f, g, j, k) = pane(i + 1)
                            var shape = Path()
                            shape.move(to: a)
                            shape.addCurve(to: e, control1: b, control2: d)
                            shape.addLine(to: k)
                            shape.addCurve(to: f, control1: j, control2: g)
                            shape.closeSubpath()
                            let alpha = Double([0.28, 0.50, 0.44][layer])
                            let stripe = Gradient(colors: [
                                ink.opacity(alpha), pale.opacity(0.20), .white.opacity(dark ? 0.09 : 0.55),
                            ])
                            c.fill(shape, with: .linearGradient(stripe, startPoint: e, endPoint: k))
                            var edge = Path()
                            edge.move(to: e)
                            edge.addLine(to: k)
                            c.stroke(edge, with: .color(.white.opacity(0.75)), lineWidth: 1.15)
                            var seam = Path()
                            seam.move(to: a)
                            seam.addCurve(to: e, control1: b, control2: d)
                            c.stroke(seam, with: .color(ink.opacity(alpha * 0.63)), lineWidth: 0.55)
                        }
                    }
                }
                .mask(
                    LinearGradient(
                        stops: [.init(color: .clear, location: 0.37), .init(color: .black, location: 0.88)],
                        startPoint: .leading, endPoint: .trailing)
                )
                .opacity(prominent ? 1 : 0.67)
            }
            LinearGradient(
                stops: [.init(color: paper.opacity(0.02), location: 0.46), .init(color: paper, location: 1)],
                startPoint: .top, endPoint: .bottom)
        }.clipped().accessibilityHidden(true).allowsHitTesting(false)
    }
}

struct Dock: View {
    @Binding var index: Int
    let labels: [String]
    let icons: [String]
    var count = 0
    @Environment(\.colorScheme) private var mode
    @Environment(\.dynamicTypeSize) private var type
    @Environment(\.accessibilityReduceMotion) private var still
    @Namespace private var focus
    var body: some View {
        HStack(spacing: 0) {
            ForEach(labels.indices, id: \.self) { i in
                let selected = index == i
                Button {
                    withAnimation(still ? nil : .snappy(duration: 0.26)) { index = i }
                } label: {
                    VStack(spacing: 3) {
                        Image(systemName: icons[i]).font(.system(size: 18, weight: .medium)).symbolVariant(
                            selected ? .fill : .none
                        )
                        .overlay(alignment: .topTrailing) {
                            if i == 2 && count > 0 {
                                Circle().fill(Color.orange).frame(width: 7, height: 7).offset(x: 5, y: -1)
                            }
                        }
                        if !type.isAccessibilitySize { Text(labels[i]).font(.caption2.weight(.medium)) }
                    }.frame(maxWidth: .infinity, minHeight: 50)
                        .foregroundStyle(selected ? Color.accent(mode) : Color.ink(mode))
                        .background {
                            if selected {
                                Capsule().fill(Color.accent(mode).opacity(mode == .dark ? 0.23 : 0.10))
                                    .matchedGeometryEffect(id: "focus", in: focus)
                            }
                        }.contentShape(Capsule())
                }.buttonStyle(.plain).accessibilityLabel(labels[i])
                    .accessibilityAddTraits(selected ? .isSelected : [])
                    .accessibilityValue(i == 2 && count > 0 ? "\(count) 家待复核" : "")
            }
        }.padding(5).floatingGlass(Capsule()).sensoryFeedback(.selection, trigger: index)
    }
}
