import Foundation

/// Client dell'API JSON v1. Sessione = cookie `budget_session` del server
/// (stesso della dashboard web): URLSession conserva i cookie da sola.
/// Niente password né codici salvati sul telefono: alla scadenza della
/// sessione (12 ore, 30 giorni con «resta collegato») si rifà il login.
@MainActor
final class APIClient: ObservableObject {
    enum AuthState {
        case checking                       // all'avvio: si sta verificando se la sessione è ancora valida
        case unreachable(message: String)   // il server non risponde: non si sa se la sessione vale ancora
        case loggedOut
        case needs2FA
        case needsEnrollment(hint: String)
        case authenticated
    }

    static let defaultServerURL = "https://budget-zaballi.duckdns.org"
    private static let serverURLKey = "traccia.serverURL"

    @Published var authState: AuthState = .checking
    @Published var errorMessage: String?
    @Published var isLoading = false

    @Published var overview: OverviewResponse?
    @Published var transactions: [Transaction] = []
    @Published var transactionsTotal = 0
    @Published var transactionsHasMore = false
    @Published var cash: CashResponse?
    @Published var accounts: [Account] = []
    /// true subito dopo un accesso con password e codice (non quando la sessione era già valida): serve al blocco Face ID.
    var justLoggedIn = false
    @Published var budgets: BudgetsResponse?
    @Published var report: ReportResponse?
    @Published var bank: BankResponse?
    @Published var categories: [CategoryItem] = []
    /// Conto scelto nell'app: nil = quello predefinito del server, "all" = tutti i conti, altrimenti l'id.
    @Published var selectedAccount: String? = UserDefaults.standard.string(forKey: "accountSelection") {
        didSet { UserDefaults.standard.set(selectedAccount, forKey: "accountSelection") }
    }

    /// Voce `account` da aggiungere alle richieste (assente = predefinito del server).
    private var accountItem: [URLQueryItem] {
        selectedAccount.map { [URLQueryItem(name: "account", value: $0)] } ?? []
    }

    private func path(_ base: String, _ items: [URLQueryItem]) -> String {
        guard !items.isEmpty else { return base }
        var comps = URLComponents(string: base)
        comps?.queryItems = items
        return comps?.url?.absoluteString ?? base
    }

    /// Cambia conto e ricarica tutto (come il selettore in alto del sito).
    func selectAccount(_ value: String?) async {
        selectedAccount = value
        await refreshAll()
    }

    var isAuthenticated: Bool {
        if case .authenticated = authState { return true }
        return false
    }

    var serverURLString: String {
        #if DEBUG
        if let debug = Self.debugEnv["TRACCIA_DEBUG_SERVER"], !debug.isEmpty { return debug }
        #endif
        return UserDefaults.standard.string(forKey: Self.serverURLKey) ?? Self.defaultServerURL
    }

    /// Pagina del sito (per le sezioni non ancora nell'app: Ricorrenze, Da rivedere).
    func webURL(_ path: String) -> URL? {
        guard let base = baseURL else { return nil }
        return URL(string: path, relativeTo: base)?.absoluteURL
    }

    #if DEBUG
    /// Solo nelle build di sviluppo, per le prove nel simulatore con un server di prova e dati finti:
    /// variabili d'ambiente passate al lancio (TRACCIA_DEBUG_SERVER, _PASSWORD, _TOTP). Mai nelle build Release.
    static let debugEnv = ProcessInfo.processInfo.environment
    #endif

    private var baseURL: URL? {
        var s = serverURLString.trimmingCharacters(in: .whitespaces)
        while s.hasSuffix("/") { s.removeLast() }
        return URL(string: s)
    }

    private let session: URLSession = {
        let config = URLSessionConfiguration.default
        config.httpCookieStorage = HTTPCookieStorage.shared
        config.httpShouldSetCookies = true
        config.httpCookieAcceptPolicy = .always
        return URLSession(configuration: config)
    }()

    init() {
        // Se esiste già una sessione valida (cookie), la verifichiamo in silenzio.
        Task {
            await refreshSession()
            #if DEBUG
            if !isAuthenticated, let pw = Self.debugEnv["TRACCIA_DEBUG_PASSWORD"], !pw.isEmpty {
                await login(password: pw)
                if let code = Self.debugEnv["TRACCIA_DEBUG_TOTP"] { await submit2FA(code: code, remember: false) }
            }
            #endif
        }
    }

    func setServerURL(_ value: String) {
        let cleaned = value.trimmingCharacters(in: .whitespaces)
        guard !cleaned.isEmpty, URL(string: cleaned) != nil else { return }
        UserDefaults.standard.set(cleaned, forKey: Self.serverURLKey)
        Task { await refreshSession() }
    }

    // MARK: - Richieste

    private func request(path: String, method: String = "GET",
                         jsonBody: [String: Any]? = nil) throws -> URLRequest {
        guard let base = baseURL else { throw APIError("Indirizzo del server non valido.") }
        let url: URL
        if path.contains("?") {
            guard let u = URL(string: path, relativeTo: base) else {
                throw APIError("Indirizzo del server non valido.")
            }
            url = u
        } else {
            url = base.appendingPathComponent(path)
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Traccia-iOS/1.0", forHTTPHeaderField: "User-Agent")
        if let jsonBody {
            req.httpBody = try JSONSerialization.data(withJSONObject: jsonBody)
        }
        return req
    }

    private func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        try JSONDecoder().decode(type, from: data)
    }

    /// Esegue la richiesta; 401 -> sessione scaduta (torna al login).
    private func perform<T: Decodable>(_ type: T.Type, path: String, method: String = "GET",
                                       jsonBody: [String: Any]? = nil) async throws -> T {
        let req = try request(path: path, method: method, jsonBody: jsonBody)
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse else { throw APIError("Nessuna risposta dal server.") }
        if http.statusCode == 401 {
            authState = .loggedOut
            throw APIError((try? decode(APIErrorBody.self, from: data).error) ?? "Sessione scaduta.")
        }
        guard (200...299).contains(http.statusCode) else {
            let msg = (try? decode(APIErrorBody.self, from: data).error) ?? "Errore \(http.statusCode)."
            throw APIError(msg)
        }
        return try decode(type, from: data)
    }

    // MARK: - Auth

    func login(password: String) async {
        errorMessage = nil
        isLoading = true
        defer { isLoading = false }
        do {
            let res: LoginResponse = try await perform(LoginResponse.self,
                                                       path: "/api/v1/auth/login",
                                                       method: "POST",
                                                       jsonBody: ["password": password])
            switch res.stage {
            case "password_ok":
                authState = .needs2FA
            case "enrolling":
                authState = .needsEnrollment(hint: res.enrollment_hint
                    ?? "Configura la 2FA dal sito web, poi accedi dall'app.")
            default:
                authState = .loggedOut
            }
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    func submit2FA(code: String, remember: Bool) async {
        errorMessage = nil
        isLoading = true
        defer { isLoading = false }
        do {
            let res: TwoFAResponse = try await perform(TwoFAResponse.self,
                                                       path: "/api/v1/auth/2fa",
                                                       method: "POST",
                                                       jsonBody: ["code": code, "remember": remember])
            guard res.ok else { throw APIError("Codice non valido.") }
            justLoggedIn = true
            authState = .authenticated
            if res.password_weak == true {
                errorMessage = "Password debole: cambiala dal sito web (Sicurezza)."
            }
            await refreshAll()
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    func logout() async {
        do {
            _ = try await perform(LogoutResponse.self, path: "/api/v1/auth/logout", method: "POST")
        } catch {
            // Anche se il server non risponde, la sessione locale si chiude.
        }
        authState = .loggedOut
        overview = nil
        transactions = []
        cash = nil
    }

    /// Verifica se il cookie di sessione è ancora valido (senza chiedere la password).
    func refreshSession() async {
        authState = .checking
        do {
            let res: AccountsResponse = try await perform(AccountsResponse.self, path: "/api/v1/accounts")
            accounts = res.accounts
            authState = .authenticated
            await refreshAll()
        } catch {
            // 401 = sessione scaduta: `perform` ha già riportato al login. Qualsiasi altro errore (rete assente,
            // server spento) non dice nulla sulla sessione: non si mostra la password, si offre di riprovare.
            if case .loggedOut = authState { return }
            authState = .unreachable(message: (error as? APIError)?.message ?? error.localizedDescription)
        }
    }

    // MARK: - Dati MVP 1

    func refreshAll() async {
        if let res = try? await perform(AccountsResponse.self, path: "/api/v1/accounts") { accounts = res.accounts }
        await refreshOverview()
        await refreshTransactions()
        await refreshCash()
        await refreshBudgets()
        await refreshCategories()
        if report != nil { await refreshReport(month: report?.month) }
    }

    func refreshBudgets(month: String? = nil) async {
        do {
            let items = (month.map { [URLQueryItem(name: "month", value: $0)] } ?? []) + accountItem
            budgets = try await perform(BudgetsResponse.self, path: path("/api/v1/budgets", items))
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    func refreshReport(month: String? = nil, months: Int? = nil) async {
        do {
            var items = accountItem
            if let month { items.append(URLQueryItem(name: "month", value: month)) }
            items.append(URLQueryItem(name: "months", value: "\(months ?? report?.months ?? 6)"))
            report = try await perform(ReportResponse.self, path: path("/api/v1/report", items))
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    func refreshBank() async {
        do {
            bank = try await perform(BankResponse.self, path: "/api/v1/bank")
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    /// «Sincronizza ora»: sola lettura dalla banca; poi aggiorna tutti i dati dell'app.
    func syncBank() async -> BankSyncResponse? {
        do {
            let res = try await perform(BankSyncResponse.self, path: "/api/v1/bank/sync", method: "POST")
            if let b = res.bank { bank = b }
            await refreshAll()
            return res
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
            return nil
        }
    }

    func refreshCategories() async {
        if let res = try? await perform(CategoriesResponse.self, path: "/api/v1/categories") {
            categories = res.categories
        }
    }

    // MARK: - Sezioni di gestione (budget, ricorrenze, da rivedere, categorie, regole, import)

    /// GET generico: restituisce i dati oppure il messaggio di errore del server.
    func get<T: Decodable>(_ type: T.Type, _ base: String, _ items: [URLQueryItem] = [],
                           withAccount: Bool = false) async -> (T?, String?) {
        do {
            return (try await perform(type, path: path(base, items + (withAccount ? accountItem : []))), nil)
        } catch {
            return (nil, (error as? APIError)?.message ?? error.localizedDescription)
        }
    }

    /// POST generico con corpo JSON.
    func post<T: Decodable>(_ type: T.Type, _ base: String, _ body: [String: Any] = [:],
                            withAccount: Bool = false) async -> (T?, String?) {
        do {
            return (try await perform(type, path: path(base, withAccount ? accountItem : []), method: "POST", jsonBody: body), nil)
        } catch {
            return (nil, (error as? APIError)?.message ?? error.localizedDescription)
        }
    }

    /// Carica un file (Excel della banca) per l'anteprima dell'import.
    func uploadImport(data: Data, filename: String, account: String) async -> (ImportPreview?, String?) {
        guard let base = baseURL else { return (nil, "Indirizzo del server non valido.") }
        let boundary = "traccia-\(UUID().uuidString)"
        var body = Data()
        func add(_ s: String) { body.append(s.data(using: .utf8)!) }
        add("--\(boundary)\r\nContent-Disposition: form-data; name=\"account\"\r\n\r\n\(account)\r\n")
        let safeName = filename.replacingOccurrences(of: "\"", with: "")
        add("--\(boundary)\r\nContent-Disposition: form-data; name=\"file\"; filename=\"\(safeName)\"\r\n")
        add("Content-Type: application/octet-stream\r\n\r\n")
        body.append(data)
        add("\r\n--\(boundary)--\r\n")
        var req = URLRequest(url: base.appendingPathComponent("/api/v1/import/preview"))
        req.httpMethod = "POST"
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        req.setValue("Traccia-iOS/1.0", forHTTPHeaderField: "User-Agent")
        do {
            let (out, response) = try await session.upload(for: req, from: body)
            guard let http = response as? HTTPURLResponse else { return (nil, "Nessuna risposta dal server.") }
            if http.statusCode == 401 { authState = .loggedOut }
            guard (200...299).contains(http.statusCode) else {
                return (nil, (try? decode(APIErrorBody.self, from: out).error) ?? "Errore \(http.statusCode).")
            }
            return (try decode(ImportPreview.self, from: out), nil)
        } catch {
            return (nil, error.localizedDescription)
        }
    }

    // MARK: - Dettaglio e modifiche di un movimento (come il pannello «Dettaglio» del sito)

    func fetchTransaction(id: Int) async -> Transaction? {
        do {
            return try await perform(Transaction.self, path: "/api/v1/transactions/\(id)")
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
            return nil
        }
    }

    /// POST di una modifica; restituisce il movimento aggiornato e aggiorna elenco, panoramica e budget.
    private func editTransaction(id: Int, action: String, body: [String: Any]) async -> (Transaction?, String?) {
        do {
            let res = try await perform(TxEditResponse.self, path: "/api/v1/transactions/\(id)/\(action)",
                                        method: "POST", jsonBody: body)
            if let tx = res.transaction, let i = transactions.firstIndex(where: { $0.id == id }) {
                transactions[i] = tx
            }
            await refreshOverview(month: overview?.month)
            await refreshBudgets(month: budgets?.month)
            return (res.transaction, nil)
        } catch {
            return (nil, (error as? APIError)?.message ?? error.localizedDescription)
        }
    }

    /// Abbina un addebito PayPal a un pagamento PayPal (conferma del suggerimento o scelta a mano).
    func linkEnrichment(id: Int, enrichmentId: Int) async -> (Transaction?, String?) {
        await editTransaction(id: id, action: "enrich", body: ["enrichment_id": enrichmentId])
    }

    func saveNote(id: Int, note: String) async -> (Transaction?, String?) {
        await editTransaction(id: id, action: "note", body: ["note": note])
    }

    func saveCategory(id: Int, categoryId: Int) async -> (Transaction?, String?) {
        await editTransaction(id: id, action: "category", body: ["category_id": categoryId])
    }

    func saveStore(id: Int, store: String, categoryId: Int?) async -> (Transaction?, String?) {
        var body: [String: Any] = ["store": store]
        if let categoryId { body["category_id"] = categoryId }
        let out = await editTransaction(id: id, action: "store", body: body)
        if out.0 != nil { await refreshTransactions() }      // il nome nuovo vale per tutti i movimenti dell'esercente
        return out
    }

    func refreshOverview(month: String? = nil) async {
        do {
            let items = (month.map { [URLQueryItem(name: "month", value: $0)] } ?? []) + accountItem
            overview = try await perform(OverviewResponse.self, path: path("/api/v1/overview", items))
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    func refreshTransactions(month: String? = nil, direction: String? = nil,
                             query: String? = nil, offset: Int = 0) async {
        do {
            var items: [URLQueryItem] = [URLQueryItem(name: "limit", value: "50"),
                                         URLQueryItem(name: "offset", value: "\(offset)")]
            if let month { items.append(URLQueryItem(name: "month", value: month)) }
            if let direction { items.append(URLQueryItem(name: "direction", value: direction)) }
            if let query, !query.isEmpty { items.append(URLQueryItem(name: "q", value: query)) }
            items += accountItem
            var comps = URLComponents(string: "/api/v1/transactions")
            comps?.queryItems = items
            let res: TransactionsResponse = try await perform(TransactionsResponse.self,
                                                              path: comps?.url?.absoluteString ?? "/api/v1/transactions")
            if offset == 0 {
                transactions = res.items
            } else {
                transactions += res.items
            }
            transactionsTotal = res.total
            transactionsHasMore = res.has_more
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    /// Movimenti filtrati (categoria, verso, conto) senza toccare l'elenco della scheda Movimenti:
    /// usato dalla Panoramica quando si tocca una categoria o un riquadro.
    func fetchTransactions(month: String?, categoryId: Int? = nil, direction: String? = nil,
                           accountId: Int? = nil, query: String? = nil, reviewOnly: Bool = false,
                           section: String? = nil, offset: Int = 0) async -> TransactionsResponse? {
        var items: [URLQueryItem] = [URLQueryItem(name: "limit", value: "50"),
                                     URLQueryItem(name: "offset", value: "\(offset)")]
        if let month { items.append(URLQueryItem(name: "month", value: month)) }
        if let categoryId { items.append(URLQueryItem(name: "category", value: "\(categoryId)")) }
        if let direction { items.append(URLQueryItem(name: "direction", value: direction)) }
        if let query, !query.isEmpty { items.append(URLQueryItem(name: "q", value: query)) }
        if reviewOnly { items.append(URLQueryItem(name: "review", value: "1")) }
        if reviewOnly, let section { items.append(URLQueryItem(name: "section", value: section)) }
        if let accountId { items.append(URLQueryItem(name: "account", value: "\(accountId)")) } else { items += accountItem }
        var comps = URLComponents(string: "/api/v1/transactions")
        comps?.queryItems = items
        do {
            return try await perform(TransactionsResponse.self,
                                     path: comps?.url?.absoluteString ?? "/api/v1/transactions")
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
            return nil
        }
    }

    func refreshCash() async {
        do {
            cash = try await perform(CashResponse.self, path: "/api/v1/cash")
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
        }
    }

    /// Nuova spesa in contanti. `amountText` es. "12,50".
    func addCashExpense(amountText: String, text: String, category: String?, entryId: String? = nil) async -> Bool {
        guard EUR.cents(from: amountText) != nil else {
            errorMessage = "Importo non valido."
            return false
        }
        errorMessage = nil
        var entry: [String: Any] = [
            "v": 1,
            // stesso id = stessa voce: se una spesa dall'orologio arriva due volte il server la salva una volta sola
            "id": entryId ?? "ios-\(Int(Date().timeIntervalSince1970))-\(UUID().uuidString.prefix(8))",
            "type": "expense",
            "text": "\(amountText) \(text)".trimmingCharacters(in: .whitespaces),
            "description": text,
            "occurred_at": ISO8601DateFormatter().string(from: Date()),
        ]
        if let category { entry["category"] = category }
        do {
            let res: CashEntryResponse = try await perform(CashEntryResponse.self,
                                                           path: "/api/v1/cash/entries",
                                                           method: "POST", jsonBody: entry)
            guard res.ok else { throw APIError(res.summary) }
            await refreshCash()
            await refreshOverview()
            return true
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
            return false
        }
    }

    /// Riconciliazione: dichiara quanto c'è davvero nel portafoglio.
    func reconcileCash(amountText: String) async -> Bool {
        guard EUR.cents(from: amountText) != nil else {
            errorMessage = "Importo non valido."
            return false
        }
        errorMessage = nil
        let entry: [String: Any] = [
            "v": 1,
            "id": "ios-rec-\(Int(Date().timeIntervalSince1970))-\(UUID().uuidString.prefix(8))",
            "type": "reconcile",
            "amount": amountText,
            "occurred_at": ISO8601DateFormatter().string(from: Date()),
        ]
        do {
            let res: CashEntryResponse = try await perform(CashEntryResponse.self,
                                                           path: "/api/v1/cash/entries",
                                                           method: "POST", jsonBody: entry)
            guard res.ok else { throw APIError(res.summary) }
            await refreshCash()
            await refreshOverview()
            return true
        } catch {
            errorMessage = (error as? APIError)?.message ?? error.localizedDescription
            return false
        }
    }
}

struct LogoutResponse: Decodable {
    let ok: Bool
}

struct APIError: Error, LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}
