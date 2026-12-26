import SwiftUI

/// skyV palettes (same brand tokens as desktop/Android).
struct Palette {
    let bg: Color
    let panel: Color
    let field: Color
    let line: Color
    let text: Color
    let muted: Color
    let accent: Color
    let onAccent: Color
    let btn: Color
    let green: Color
    let red: Color

    static let dark = Palette(
        bg: Color(hex: "#1C1D20"), panel: Color(hex: "#26282C"), field: Color(hex: "#17181A"),
        line: Color(hex: "#3B3E44"), text: Color(hex: "#EDEAE3"), muted: Color(hex: "#9A9DA3"),
        accent: Color(hex: "#C08716"), onAccent: Color(hex: "#1D1608"), btn: Color(hex: "#373A40"),
        green: Color(hex: "#7FA66A"), red: Color(hex: "#CF6A5B")
    )
    static let light = Palette(
        bg: Color(hex: "#E7E8E4"), panel: Color(hex: "#FAFAF8"), field: Color(hex: "#FFFFFF"),
        line: Color(hex: "#C9CBC5"), text: Color(hex: "#202226"), muted: Color(hex: "#62666D"),
        accent: Color(hex: "#7E4B0A"), onAccent: Color(hex: "#FFFFFE"), btn: Color(hex: "#DDDFD9"),
        green: Color(hex: "#3F7A3A"), red: Color(hex: "#A93C2E")
    )
    static func of(_ mode: String) -> Palette { mode == "light" ? light : dark }
}

extension Color {
    init(hex: String) {
        let h = hex.trimmingCharacters(in: CharacterSet.alphanumerics.inverted)
        var v: UInt64 = 0
        Scanner(string: h).scanHexInt64(&v)
        let r = Double((v >> 16) & 0xFF) / 255.0
        let g = Double((v >> 8) & 0xFF) / 255.0
        let b = Double(v & 0xFF) / 255.0
        self.init(red: r, green: g, blue: b)
    }
    func opacity(_ o: Double) -> Color { self.opacity(o) }
}

func translucent(_ c: Color, _ o: Double) -> Color { c.opacity(o) }

extension View {
    func cardStyle(_ pal: Palette) -> some View {
        self
            .padding(16)
            .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(pal.panel))
            .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(pal.line, lineWidth: 1))
    }
}
