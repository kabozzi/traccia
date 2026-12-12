import Foundation

// Condiviso tra app iPhone e app Apple Watch (compilato in entrambe).
// L'orologio non parla mai con il server e non fa login: riceve dall'iPhone, via WatchConnectivity,
// un riepilogo dei dati che l'iPhone ha già scaricato con la sua sessione (password + 2FA).

/// Riepilogo che l'iPhone passa all'orologio. Importi in centesimi, come nell'API.
struct WatchSnapshot: Codable, Equatable {
    struct TopBudget: Codable, Equatable {
        let category: String
        let spentCents: Int
        let limitCents: Int
        let pct: Int
        let level: String          // ok | warn | over
    }

    /// Un conto (o «tutti i conti») con i suoi numeri del mese: l'orologio sceglie quale mostrare.
    struct Scope: Codable, Equatable, Identifiable {
        let id: String             // "all" oppure l'id del conto
        let name: String           // «Tutti i conti» o il nome del conto
        let title: String          // scritta sopra il saldo, come sull'iPhone («Disponibile …», «Saldo …»)
        let balanceCents: Int
        let month: String
        let incomeCents: Int
        let expenseCents: Int
        let prevIncomeCents: Int
        let prevExpenseCents: Int
        let netCents: Int
        let topBudget: TopBudget?
        let reviewCount: Int
        var reviewConfirm: Int? = nil       // da confermare (c'è una proposta)
        var reviewCategorize: Int? = nil    // da categorizzare a mano
    }

    var loggedIn: Bool
    var updatedAt: Date
    var totalCents: Int            // saldo totale, tutti i conti
    var scope: String              // conto a cui si riferiscono i dati del mese (o «tutti i conti»)
    var month: String              // YYYY-MM
    var incomeCents: Int
    var expenseCents: Int
    var prevIncomeCents: Int
    var prevExpenseCents: Int
    var netCents: Int
    var topBudget: TopBudget?      // budget della categoria con più spesa nel mese
    var reviewCount: Int
    var reviewConfirm: Int? = nil
    var reviewCategorize: Int? = nil
    var cashCategories: [String]   // categorie per le spese in contanti
    var scopes: [Scope]? = nil     // tutti i conti e ogni conto, per il selettore dell'orologio
    var defaultScope: String? = nil  // conto scelto sull'iPhone: vale finché sull'orologio non se ne sceglie uno

    static let empty = WatchSnapshot(loggedIn: false, updatedAt: .distantPast, totalCents: 0, scope: "", month: "",
                                     incomeCents: 0, expenseCents: 0, prevIncomeCents: 0, prevExpenseCents: 0,
                                     netCents: 0, topBudget: nil, reviewCount: 0, cashCategories: [])
}

/// Messaggi tra orologio e iPhone (dizionari di WatchConnectivity).
enum WatchWire {
    static let snapshotKey = "snapshot"     // iPhone → orologio: WatchSnapshot in JSON
    static let typeKey = "type"             // orologio → iPhone: "cash" | "refresh"
    static let cash = "cash"
    static let refresh = "refresh"

    static func encode(_ snapshot: WatchSnapshot) -> [String: Any] {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .secondsSince1970
        return [snapshotKey: (try? encoder.encode(snapshot)) ?? Data()]
    }

    static func decode(_ message: [String: Any]) -> WatchSnapshot? {
        guard let data = message[snapshotKey] as? Data else { return nil }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .secondsSince1970
        return try? decoder.decode(WatchSnapshot.self, from: data)
    }

    /// Spesa in contanti inserita sull'orologio: la salva l'iPhone. `id` evita i doppioni se arriva due volte.
    static func cashMessage(id: String, amount: String, text: String, category: String?) -> [String: Any] {
        var m: [String: Any] = [typeKey: cash, "id": id, "amount": amount, "text": text]
        if let category { m["category"] = category }
        return m
    }
}

/// Versione dell'app installata, da mostrare in Impostazioni e sull'orologio: «Versione 1.2 (build 3)».
enum AppVersion {
    static var label: String {
        let info = Bundle.main.infoDictionary
        let version = info?["CFBundleShortVersionString"] as? String ?? "?"
        let build = info?["CFBundleVersion"] as? String ?? "?"
        return "Versione \(version) (build \(build))"
    }
}
