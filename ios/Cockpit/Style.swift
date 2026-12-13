import SwiftUI

extension Color {
    static let pine = Color(red: 0.055, green: 0.211, blue: 0.198)
    static let tide = Color(red: 0.12, green: 0.58, blue: 0.49)
    static let mintInk = Color(red: 0.52, green: 0.91, blue: 0.76)
    static func accent(_ mode: ColorScheme) -> Color {
        mode == .dark ? .mintInk : Color(red: 0, green: 0.4, blue: 0.33)
    }
    static func warning(_ mode: ColorScheme) -> Color {
        mode == .dark ? .orange : Color(red: 0.68, green: 0.28, blue: 0.07)
    }
    static func surface(_ mode: ColorScheme) -> Color {
        mode == .dark ? Color(white: 0.13) : .white
    }
    static func canvas(_ mode: ColorScheme) -> Color {
        mode == .dark
            ? Color(red: 0.05, green: 0.064, blue: 0.06) : Color(red: 0.951, green: 0.96, blue: 0.95)
    }
}

struct Panel<Content: View>: View {
    @Environment(\.colorScheme) private var mode
    @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 13) { content }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(17)
            .background(Color.surface(mode), in: RoundedRectangle(cornerRadius: 20))
            .overlay(RoundedRectangle(cornerRadius: 20).stroke(.primary.opacity(0.06), lineWidth: 1))
    }
}

struct Page<Content: View>: View {
    @Environment(\.colorScheme) private var mode
    @ViewBuilder let content: Content
    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) { content }
                .padding(.horizontal, 18).padding(.top, 8).padding(.bottom, 28)
                .frame(maxWidth: 650).frame(maxWidth: .infinity)
        }.background(Color.canvas(mode).ignoresSafeArea())
    }
}

struct Tag: View {
    @Environment(\.colorScheme) private var mode
    let label: String
    var warning = false
    var body: some View {
        let ink = warning ? Color.warning(mode) : Color.accent(mode)
        Text(label).font(.caption.weight(.semibold)).foregroundStyle(ink)
            .padding(.horizontal, 9).padding(.vertical, 5)
            .background(ink.opacity(0.10), in: Capsule()).fixedSize(horizontal: false, vertical: true)
    }
}

struct Heading: View {
    var title: String
    var detail = ""
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            Text(title).font(.title3.bold())
            Spacer()
            Text(detail).font(.caption).foregroundStyle(.secondary)
        }.padding(.top, 6)
    }
}

struct Pair: View {
    let key: String
    let value: String
    var body: some View {
        LabeledContent {
            Text(value).multilineTextAlignment(.trailing).foregroundStyle(.primary)
                .monospacedDigit().textSelection(.enabled)
        } label: {
            Text(key).foregroundStyle(.secondary)
        }.font(.subheadline).fixedSize(horizontal: false, vertical: true)
    }
}

struct Limits: View {
    let values: [String]
    var body: some View {
        if !values.isEmpty {
            Label(values.map(Display.label).joined(separator: " · "), systemImage: "info.circle")
                .font(.footnote).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}

struct EmptyCard: View {
    let title: String
    let detail: String
    var body: some View {
        Panel {
            Label(title, systemImage: "tray").font(.headline)
            Text(detail).font(.subheadline).foregroundStyle(.secondary)
        }
    }
}

struct Mark: View {
    var body: some View {
        GeometryReader { proxy in
            let w = proxy.size.width
            ZStack {
                LinearGradient(
                    colors: [.pine, Color(red: 0.015, green: 0.12, blue: 0.15)],
                    startPoint: .topLeading, endPoint: .bottomTrailing)
                Circle().trim(from: 0.07, to: 0.93)
                    .stroke(Color.mintInk, style: StrokeStyle(lineWidth: w * 0.054, lineCap: .round))
                    .rotationEffect(.degrees(-90)).padding(w * 0.155)
                Circle().fill(.white).frame(width: w * 0.087).offset(y: -w * 0.342)
                HStack(alignment: .bottom, spacing: w * 0.045) {
                    ForEach(0..<3) { n in
                        Capsule().fill(n == 2 ? Color.mintInk : .white)
                            .frame(width: w * 0.068, height: w * (0.145 + 0.095 * Double(n)))
                    }
                }.offset(y: w * 0.012)
            }
        }.aspectRatio(1, contentMode: .fit)
    }
}
