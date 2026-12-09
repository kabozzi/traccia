import SwiftUI

// MARK: - Liquid Glass (iOS 26): superfici in vetro, non schede opache.

/// Sfondo dell'app: gradiente scuro/chiaro con alone colorato, sopra cui
/// galleggiano le schede in vetro.
struct TracciaBackground: View {
    var body: some View {
        ZStack {
            LinearGradient(
                colors: [Color("AccentColor").opacity(0.34), Color("AccentColor").opacity(0.12), .clear],
                startPoint: .topLeading, endPoint: .bottomTrailing
            )
            .ignoresSafeArea()
            RadialGradient(
                colors: [Color("Entrate").opacity(0.14), .clear],
                center: .topTrailing, startRadius: 20, endRadius: 420
            )
            .ignoresSafeArea()
        }
        .background(Color(uiColor: .systemBackground))
    }
}

/// Scheda in vetro (iOS 26 `glassEffect`).
struct GlassCard<Content: View>: View {
    let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        content
            .padding()
            .frame(maxWidth: .infinity, alignment: .leading)
            .glassEffect(.regular, in: .rect(cornerRadius: 24))
    }
}

/// Riga importo con segno e colore.
struct AmountText: View {
    let cents: Int

    var body: some View {
        Text(EUR.string(cents: cents))
            .font(.headline)
            // come sul sito: uscite in colore neutro, solo le entrate in verde
            .foregroundStyle(cents > 0 ? AnyShapeStyle(Palette.ok) : AnyShapeStyle(.primary))
            .monospacedDigit()
    }
}

struct ErrorBanner: View {
    let message: String

    var body: some View {
        Label(message, systemImage: "exclamationmark.triangle.fill")
            .font(.callout)
            .foregroundStyle(.red)
            .padding()
            .frame(maxWidth: .infinity, alignment: .leading)
            .glassEffect(.regular.tint(.red.opacity(0.15)), in: .rect(cornerRadius: 16))
    }
}

// MARK: - Colori di traccia (gli stessi del sito, chiaro e scuro)

enum Palette {
    private static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func ui(_ hex: UInt32) -> UIColor {
            UIColor(red: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                    blue: CGFloat(hex & 0xFF) / 255, alpha: 1)
        }
        return Color(uiColor: UIColor { $0.userInterfaceStyle == .dark ? ui(dark) : ui(light) })
    }

    /// verde «buono» (entrate, variazioni favorevoli) e rosso «cattivo»
    static let ok = dyn(0x17803A, 0x3FB25A)
    static let bad = dyn(0xC93838, 0xEF6B6B)
    static let warn = dyn(0x9A6100, 0xF0B429)
    static let warnFill = dyn(0xE3A008, 0xD99A06)

    /// colori delle categorie: slot 1…7 del sito, poi «altro»
    private static let categories: [Color] = [
        dyn(0x2A78D6, 0x3987E5), dyn(0xEB6834, 0xD95926), dyn(0x1BAF7A, 0x199E70), dyn(0xEDA100, 0xC98500),
        dyn(0xE87BA4, 0xD55181), dyn(0x008300, 0x0CA30C), dyn(0x6250D6, 0x9085E9),
    ]
    static let other = dyn(0xA9A8A1, 0x6B6A65)

    static func category(slot: Int?) -> Color {
        guard let slot, (1...categories.count).contains(slot) else { return other }
        return categories[slot - 1]
    }

    /// sfumature dei riquadri colorati della Panoramica (Disponibile, Entrate, Uscite)
    static let tileAccent = LinearGradient(colors: [Color(red: 0.173, green: 0.333, blue: 0.961),
                                                    Color(red: 0.192, green: 0.361, blue: 1.0),
                                                    Color(red: 0.275, green: 0.451, blue: 1.0)],
                                           startPoint: .topLeading, endPoint: .bottomTrailing)
    static let tileIn = LinearGradient(colors: [Color(red: 0.043, green: 0.420, blue: 0.427),
                                                Color(red: 0.055, green: 0.486, blue: 0.494),
                                                Color(red: 0.067, green: 0.537, blue: 0.545)],
                                       startPoint: .topLeading, endPoint: .bottomTrailing)
    static let tileOut = LinearGradient(colors: [Color(red: 0.612, green: 0.282, blue: 0.027),
                                                 Color(red: 0.706, green: 0.325, blue: 0.035),
                                                 Color(red: 0.761, green: 0.369, blue: 0.043)],
                                        startPoint: .topLeading, endPoint: .bottomTrailing)
}
