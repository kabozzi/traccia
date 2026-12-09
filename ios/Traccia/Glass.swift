import SwiftUI

// MARK: - Liquid Glass (iOS 26): superfici in vetro, non schede opache.

/// Sfondo dell'app: gradiente scuro/chiaro con alone colorato, sopra cui
/// galleggiano le schede in vetro.
struct TracciaBackground: View {
    var body: some View {
        ZStack {
            LinearGradient(
                colors: [.teal.opacity(0.35), .indigo.opacity(0.25), .clear],
                startPoint: .topLeading, endPoint: .bottomTrailing
            )
            .ignoresSafeArea()
            RadialGradient(
                colors: [.green.opacity(0.18), .clear],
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
            .foregroundStyle(cents < 0 ? .red : cents > 0 ? .green : .secondary)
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
