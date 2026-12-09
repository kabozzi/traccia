import Combine
import Foundation
import WatchConnectivity

/// Ponte tra app iPhone e app Apple Watch.
/// L'iPhone manda all'orologio un riepilogo dei dati già scaricati dal client API (sessione con password e 2FA)
/// e salva per conto dell'orologio le spese in contanti. L'orologio non ha credenziali né accesso al server.
@MainActor
final class WatchBridge: NSObject, ObservableObject, WCSessionDelegate {
    private let api: APIClient
    private var subscriptions = Set<AnyCancellable>()
    private var lastSent: WatchSnapshot?

    init(api: APIClient) {
        self.api = api
        super.init()
        guard WCSession.isSupported() else { return }
        WCSession.default.delegate = self
        WCSession.default.activate()
        // ogni volta che cambiano i dati dell'app, l'orologio riceve il riepilogo aggiornato
        Publishers.MergeMany(api.$overview.map { _ in () }.eraseToAnyPublisher(),
                             api.$budgets.map { _ in () }.eraseToAnyPublisher(),
                             api.$cash.map { _ in () }.eraseToAnyPublisher(),
                             api.$accounts.map { _ in () }.eraseToAnyPublisher(),
                             api.$authState.map { _ in () }.eraseToAnyPublisher())
            .debounce(for: .milliseconds(600), scheduler: RunLoop.main)
            .sink { [weak self] in self?.push() }
            .store(in: &subscriptions)
    }

    /// Riepilogo ricavato da ciò che il client API ha già in memoria (nessuna nuova logica sui dati).
    var snapshot: WatchSnapshot {
        guard api.isAuthenticated, let o = api.overview else { return .empty }
        let all = api.accounts.filter { $0.in_total ?? true }
        let top = api.budgets?.items.filter { $0.spent_cents > 0 }.max { $0.spent_cents < $1.spent_cents }
        return WatchSnapshot(
            loggedIn: true, updatedAt: Date(),
            totalCents: all.isEmpty ? o.total_cents : all.reduce(0) { $0 + $1.shown_cents },
            scope: o.account?.name ?? "tutti i conti", month: o.month,
            incomeCents: o.income_cents, expenseCents: o.expense_cents,
            prevIncomeCents: o.prev_income_cents, prevExpenseCents: o.prev_expense_cents, netCents: o.net_cents,
            topBudget: top.map { .init(category: $0.category, spentCents: $0.spent_cents, limitCents: $0.limit_cents,
                                       pct: $0.pct, level: $0.level) },
            reviewCount: o.review_count,
            cashCategories: (api.cash?.categories ?? []).map(\.label))
    }

    private func push() {
        guard WCSession.isSupported(), WCSession.default.activationState == .activated,
              WCSession.default.isPaired, WCSession.default.isWatchAppInstalled else { return }
        var s = snapshot
        if let last = lastSent { s.updatedAt = last.updatedAt }      // confronto senza l'ora
        if s == lastSent { return }
        s.updatedAt = Date()
        lastSent = s
        try? WCSession.default.updateApplicationContext(WatchWire.encode(s))
    }

    /// Richiesta arrivata dall'orologio: spesa in contanti da salvare, oppure «aggiorna».
    private func handle(_ message: [String: Any]) async -> [String: Any] {
        if case .checking = api.authState { await api.refreshSession() }
        guard api.isAuthenticated else {
            return ["ok": false, "message": "Apri traccia sull'iPhone e accedi."]
        }
        var reply: [String: Any] = ["ok": true]
        switch message[WatchWire.typeKey] as? String {
        case WatchWire.cash:
            let saved = await api.addCashExpense(amountText: message["amount"] as? String ?? "",
                                                 text: message["text"] as? String ?? "",
                                                 category: message["category"] as? String,
                                                 entryId: message["id"] as? String)
            reply["ok"] = saved
            reply["message"] = saved ? "Spesa salvata." : (api.errorMessage ?? "Spesa non salvata.")
            if saved { await api.refreshBudgets(month: api.budgets?.month) }
        case WatchWire.refresh:
            await api.refreshAll()
        default:
            return ["ok": false, "message": "Richiesta non riconosciuta."]
        }
        var s = snapshot
        s.updatedAt = Date()
        lastSent = s
        reply.merge(WatchWire.encode(s)) { a, _ in a }
        return reply
    }

    // MARK: - WCSessionDelegate

    nonisolated func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState,
                             error: Error?) {
        Task { @MainActor in self.push() }
    }

    nonisolated func sessionDidBecomeInactive(_ session: WCSession) {}

    /// L'app dell'orologio è stata installata (o l'orologio abbinato) dopo l'avvio: manda subito il riepilogo.
    nonisolated func sessionWatchStateDidChange(_ session: WCSession) {
        Task { @MainActor in self.push() }
    }

    nonisolated func sessionDidDeactivate(_ session: WCSession) {
        WCSession.default.activate()      // cambio di orologio
    }

    nonisolated func session(_ session: WCSession, didReceiveMessage message: [String: Any],
                             replyHandler: @escaping ([String: Any]) -> Void) {
        nonisolated(unsafe) let message = message
        nonisolated(unsafe) let replyHandler = replyHandler
        Task { @MainActor in replyHandler(await self.handle(message)) }
    }

    /// Spese inserite quando l'iPhone non era raggiungibile: arrivano in coda, senza risposta.
    nonisolated func session(_ session: WCSession, didReceiveUserInfo userInfo: [String: Any] = [:]) {
        nonisolated(unsafe) let userInfo = userInfo
        Task { @MainActor in
            _ = await self.handle(userInfo)
            self.push()
        }
    }
}
