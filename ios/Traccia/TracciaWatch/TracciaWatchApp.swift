import SwiftUI
import WatchConnectivity

/// Traccia per Apple Watch: mostra il riepilogo che arriva dall'app iPhone e le manda le spese in contanti.
/// Nessun login e nessun collegamento al server: tutto passa dall'iPhone (WatchConnectivity).
@main
struct TracciaWatchApp: App {
    @StateObject private var store = WatchStore()

    var body: some Scene {
        WindowGroup {
            WatchRootView()
                .environmentObject(store)
                .tint(WatchColors.accent)
        }
    }
}

enum WatchColors {
    static let accent = Color(red: 0.42, green: 0.53, blue: 1.0)      // cobalto del marchio, schiarito per lo schermo nero
    static let income = Color(red: 0.08, green: 0.66, blue: 0.68)     // verde acqua
    static let expense = Color(red: 0.85, green: 0.47, blue: 0.02)    // ambra
    // sfumature dei riquadri colorati: le stesse dell'app iPhone (Palette.tileAccent, tileIn, tileOut)
    static let tileAccentA = Color(red: 0.173, green: 0.333, blue: 0.961)
    static let tileAccent = [tileAccentA, Color(red: 0.192, green: 0.361, blue: 1.0), Color(red: 0.275, green: 0.451, blue: 1.0)]
    static let tileIn = [Color(red: 0.043, green: 0.420, blue: 0.427), Color(red: 0.055, green: 0.486, blue: 0.494),
                         Color(red: 0.067, green: 0.537, blue: 0.545)]
    static let tileOut = [Color(red: 0.612, green: 0.282, blue: 0.027), Color(red: 0.706, green: 0.325, blue: 0.035),
                          Color(red: 0.761, green: 0.369, blue: 0.043)]
    static let warn = Color(red: 0.94, green: 0.71, blue: 0.16)
    static let bad = Color(red: 0.94, green: 0.42, blue: 0.42)
}

/// Stato dell'app sull'orologio: l'ultimo riepilogo ricevuto (tenuto anche a orologio scollegato) e l'invio delle spese.
@MainActor
final class WatchStore: NSObject, ObservableObject, WCSessionDelegate {
    @Published var snapshot: WatchSnapshot = .empty
    @Published var reachable = false
    @Published var refreshing = false

    private static let storeKey = "lastSnapshot"

    override init() {
        super.init()
        if let data = UserDefaults.standard.data(forKey: Self.storeKey),
           let s = WatchWire.decode([WatchWire.snapshotKey: data]) {
            snapshot = s
        }
        #if DEBUG
        if ProcessInfo.processInfo.environment["TRACCIA_WATCH_DEMO"] == "1" { snapshot = Self.demo; return }
        #endif
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
    }

    private func apply(_ message: [String: Any]) {
        guard let s = WatchWire.decode(message) else { return }
        snapshot = s
        if let data = message[WatchWire.snapshotKey] as? Data { UserDefaults.standard.set(data, forKey: Self.storeKey) }
    }

    /// Chiede all'iPhone di riscaricare i dati.
    func refresh() async {
        guard WCSession.default.isReachable else { return }
        refreshing = true
        _ = await send([WatchWire.typeKey: WatchWire.refresh])
        refreshing = false
    }

    /// Manda la spesa all'iPhone, che la salva. Se l'iPhone non è raggiungibile resta in coda e parte da sola.
    func addCash(amount: String, text: String, category: String?) async -> (ok: Bool, message: String) {
        #if DEBUG
        if ProcessInfo.processInfo.environment["TRACCIA_WATCH_DEMO"] == "1" {
            try? await Task.sleep(for: .milliseconds(500))
            return (true, "Spesa salvata.")
        }
        #endif
        let message = WatchWire.cashMessage(id: "watch-\(UUID().uuidString)", amount: amount, text: text, category: category)
        guard WCSession.default.activationState == .activated else { return (false, "iPhone non collegato.") }
        if WCSession.default.isReachable, let reply = await send(message) {
            return (reply["ok"] as? Bool ?? false, reply["message"] as? String ?? "")
        }
        WCSession.default.transferUserInfo(message)
        return (true, "In coda: la salvo appena l'iPhone è raggiungibile.")
    }

    private func send(_ message: [String: Any]) async -> [String: Any]? {
        let reply: [String: Any]? = await withCheckedContinuation { continuation in
            WCSession.default.sendMessage(message, replyHandler: { r in
                nonisolated(unsafe) let r = r
                continuation.resume(returning: r)
            }, errorHandler: { _ in continuation.resume(returning: nil) })
        }
        if let reply { apply(reply) }
        return reply
    }

    // MARK: - WCSessionDelegate

    nonisolated func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState,
                             error: Error?) {
        nonisolated(unsafe) let context = session.receivedApplicationContext
        let reachable = session.isReachable
        Task { @MainActor in
            self.reachable = reachable
            self.apply(context)
            #if DEBUG
            // prova del ponte nel simulatore: TRACCIA_WATCH_SEND="3,50|caffè" manda una spesa all'avvio
            if let spec = ProcessInfo.processInfo.environment["TRACCIA_WATCH_SEND"] {
                let parts = spec.split(separator: "|").map(String.init)
                try? await Task.sleep(for: .seconds(3))
                let r = await self.addCash(amount: parts.first ?? "", text: parts.count > 1 ? parts[1] : "", category: nil)
                print("TRACCIA_WATCH_SEND esito: \(r.ok) \(r.message)")
            } else if reachable {
                await self.refresh()
            }
            #else
            if reachable { await self.refresh() }
            #endif
        }
    }

    nonisolated func sessionReachabilityDidChange(_ session: WCSession) {
        let reachable = session.isReachable
        Task { @MainActor in self.reachable = reachable }
    }

    nonisolated func session(_ session: WCSession, didReceiveApplicationContext applicationContext: [String: Any]) {
        nonisolated(unsafe) let context = applicationContext
        Task { @MainActor in self.apply(context) }
    }

    #if DEBUG
    /// Dati finti per le prove nel simulatore.
    /// Stato con dati finti per l'anteprima di Xcode.
    static var preview: WatchStore {
        let store = WatchStore()
        store.snapshot = demo
        return store
    }

    static let demo = WatchSnapshot(loggedIn: true, updatedAt: Date(), totalCents: 355054, scope: "Banca Demo", month: "2026-12",
                                    incomeCents: 185000, expenseCents: 110850, prevIncomeCents: 194000, prevExpenseCents: 122660,
                                    netCents: 74150,
                                    topBudget: .init(category: "Casa", spentCents: 65000, limitCents: 60000, pct: 108, level: "over"),
                                    reviewCount: 3,
                                    cashCategories: ["Bar e ristoranti › Bar e caffè", "Spesa alimentare › Negozi e mercato",
                                                     "Trasporti › Parcheggi e pedaggi"])
    #endif
}
