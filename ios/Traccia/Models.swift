import Foundation

// MARK: - Modelli API v1 (docs/api-v1.md). Importi in centesimi.

struct APIErrorBody: Decodable {
    let error: String?
}

struct MetaResponse: Decodable {
    let app: String
    let api: Int
    let mvp: Int
    /// Commit breve del server (assente sui server più vecchi).
    let version: String?
}

struct LoginResponse: Decodable {
    let stage: String
    let needs_enrollment: Bool?
    let enrollment_hint: String?
}

struct TwoFAResponse: Decodable {
    let ok: Bool
    let remember: Bool?
    let recovery_codes_left: Int?
    let password_weak: Bool?
    let recovery_hint: String?
}

struct Account: Decodable, Identifiable {
    let id: Int
    let name: String
    let kind: String
    let iban_masked: String?
    let balance_cents: Int
    let shown_cents: Int
    let available_cents: Int?
    let bank_balance_cents: Int?
    let last_tx_date: String?
    // Come nel riquadro «Disponibile» del sito (campi facoltativi: server più vecchi non li inviano).
    let pending_cents: Int?
    let available_as_of: String?
    let bank_balance_as_of: String?
    let in_total: Bool?
}

struct AccountsResponse: Decodable {
    let accounts: [Account]
    let total_cents: Int
}

struct CategorySpend: Decodable, Identifiable {
    var id: Int { category_id ?? -1 }
    let category_id: Int?
    let name: String
    let amount_cents: Int
    let pct: Int
    let color_slot: Int?          // 1…7 = colore stabile della categoria; nil = «altro»
    let prev_amount_cents: Int?
    let delta_pct: Int?           // variazione sul mese precedente; nil = «nuovo»
}

struct DonutSlice: Decodable, Identifiable {
    var id: String { label }
    let label: String
    let category_id: Int?
    let amount_cents: Int
    let color_slot: Int?
    let pct: Int
}

struct SyncStatus: Decodable {
    struct SyncError: Decodable {
        let at: String
        let reason: String
    }
    let last_ok: String?
    let next: String
    let next_is_today: Bool
    let error: SyncError?
}

struct ForecastInfo: Decodable {
    let projected_cents: Int
    let days_left: Int
    let balance_cents: Int
    let recurring_cents: Int
    let bills_cents: Int
    let variable_cents: Int
    let daily_variable_cents: Int
    let card_cents: Int
}

struct CardDue: Decodable {
    let total_cents: Int
    let estimate: Bool
    let late: Bool
    let debit_date: String
    let card: String
    let count: Int
    let cycle_month: String?
    let card_id: Int?
    let account_id: Int?
    let category_id: Int?
}

struct MonthTotals: Decodable, Identifiable {
    var id: String { month }
    let month: String
    let income_cents: Int
    let expense_cents: Int
    let net_cents: Int?
    var net: Int { net_cents ?? (income_cents - expense_cents) }
}

struct OverviewResponse: Decodable {
    let month: String
    let prev_month: String?
    let account: Account?         // conto scelto; nil = tutti i conti
    let is_card: Bool?
    let income_delta_pct: Int?
    let expense_delta_pct: Int?
    let sync: SyncStatus?
    let forecast: ForecastInfo?
    let card_due: CardDue?
    let donut: [DonutSlice]?
    let accounts: [Account]
    let total_cents: Int
    let income_cents: Int
    let expense_cents: Int
    let net_cents: Int
    let prev_income_cents: Int
    let prev_expense_cents: Int
    let categories: [CategorySpend]
    let months: [MonthTotals]
    let review_count: Int
    /// Da rivedere diviso in due: con una proposta da approvare / da categorizzare a mano (assenti sui server più vecchi).
    let review_confirm: Int?
    let review_categorize: Int?
    let latest_month: String
    let months_with_data: [String]
}

struct Transaction: Decodable, Identifiable {
    let id: Int
    let booking_date: String?
    let value_date: String?
    let account_id: Int?
    let account: String?
    let description: String
    let merchant: String?
    let counterparty: String?
    let category_id: Int?
    let category: String?
    let kind: String?
    let amount_cents: Int
    let needs_review: Bool
    let note: String?
    let bank_category: String?
    /// Categoria «fuori dai totali» (partita di giro): non conta in entrate, uscite e budget; conta nel saldo.
    let off_totals: Bool?
    /// Spesa in contanti registrata da uno scontrino.
    let receipt: Bool?
    // Solo nel dettaglio (GET /api/v1/transactions/{id}): assenti negli elenchi.
    let source: String?
    let source_label: String?
    let category_source_label: String?
    let rule_text: String?
    let kind_label: String?
    let description_raw: String?
    let location: String?
    let operation_at: String?
    let status: String?
    let batch_file: String?
    let company: String?          // esercente come arriva dalla banca
    let store: String?            // nome del negozio dato da te
    let editable: Bool?
    let enrich: Enrichment?
    /// Addebito PayPal non abbinato: servizio, abbinamento possibile (da confermare) e pagamenti tra cui scegliere.
    let enrich_provider: String?
    let enrich_suggestion: EnrichOption?
    let enrich_options: [EnrichOption]?

    struct EnrichOption: Decodable, Hashable, Identifiable {
        let id: Int
        let merchant: String
        let amount_cents: Int
        let booking_date: String
        let diff_cents: Int
    }

    struct Enrichment: Decodable, Hashable {
        let provider: String
        let merchant: String?
        let description: String?
    }
}

struct TxEditResponse: Decodable {
    let ok: Bool
    let transaction: Transaction?
    let renamed: Int?
    let categorized: Int?
}

struct BudgetItem: Decodable, Identifiable {
    var id: Int { budget_id }
    let budget_id: Int
    let category_id: Int
    let category: String
    let account: String?
    let limit_cents: Int
    let spent_cents: Int
    let left_cents: Int
    let pct: Int
    let level: String             // ok | warn | over
}

struct BudgetsResponse: Decodable {
    let month: String
    let account_id: Int?
    let items: [BudgetItem]
    let budget_total_cents: Int
    let spent_total_cents: Int
    let month_expense_cents: Int
    let this_month: String?
}

struct ReportRow: Decodable, Identifiable {
    var id: String { name }
    let category_id: Int?
    let name: String
    let amounts: [Int]            // uno per mese del periodo
    let average: Int
    let avg_months: Int
    let total: Int
    let last: Int
    let prev: Int
    let vs_prev: Int?
    let vs_prev_new: Bool
    let vs_avg: Int?
}

struct ReportResponse: Decodable {
    struct Coverage: Decodable {
        let nodata: [String]
        let partial_first: String?
        let in_progress: String?
    }
    struct Split: Decodable, Identifiable {
        var id: String { month }
        let month: String
        let cash: Int
        let electronic: Int
        let total: Int
        let cash_pct: Int
    }
    let month: String
    let months: Int
    let account_id: Int?
    let period: [String]
    let coverage: Coverage
    let col_max: Int
    let rows: [ReportRow]
    let split: [Split]
    /// Categorie «fuori dai totali»: entrate, uscite e differenza nel periodo (assente sui server più vecchi).
    let off_totals: [OffTotals]?

    struct OffTotals: Decodable, Identifiable {
        struct Sub: Decodable, Identifiable {
            var id: Int { category_id }
            let category_id: Int
            let name: String
            let income_cents: Int
            let expense_cents: Int
            let count: Int
        }
        var id: Int { category_id }
        let category_id: Int
        let name: String
        let income_cents: Int
        let expense_cents: Int
        let diff_cents: Int
        let count: Int
        let subcategories: [Sub]
    }
}

struct BankQuota: Decodable {
    let used: Int
    let quota: Int
    let exhausted: Bool
    let free_at: String?
    let last_limit: String?
}

struct BankAccount: Decodable, Identifiable {
    let id: Int
    let name: String
    let kind: String
    let label: String?
    let enabled: Bool
    let quota: BankQuota?
}

struct BankConnection: Decodable, Identifiable {
    let id: Int
    let name: String
    let mode: String
    let status: String
    let status_label: String
    let valid_until: String?
    let days_left: Int?
    let last_sync: String?
    let covered_until: String?
    let last_error: String?
    let enriched: Int
    let enrich_total: Int
    let history_pending: Bool
    let can_sync: Bool
    let renew_path: String
    let accounts: [BankAccount]
}

struct BankRun: Decodable {
    let kind: String
    let status: String
    let started: String?
    let tx_new: Int
    let tx_dup: Int
    let error: String?
}

struct BankResponse: Decodable {
    let configured: Bool
    let connections: [BankConnection]
    let runs: [BankRun]
}

struct BankSyncResponse: Decodable {
    let ok: Bool
    let message: String
    let bank: BankResponse?
}

struct TransactionsResponse: Decodable {
    let total: Int
    let total_cents: Int
    let items: [Transaction]
    let limit: Int
    let offset: Int
    let has_more: Bool
}

struct CategoryItem: Decodable, Identifiable {
    let id: Int
    let label: String
    let group: String
    let is_parent: Bool?
}

struct CategoriesResponse: Decodable {
    let categories: [CategoryItem]
}

struct Reconciliation: Decodable, Identifiable {
    let id: Int
    let at: String?
    let declared_cents: Int
    let computed_cents: Int
    let diff_cents: Int
}

struct CashResponse: Decodable {
    let account_id: Int
    let balance_cents: Int
    let items: [Transaction]
    let reconciliations: [Reconciliation]
    let categories: [CategoryItem]
}

struct CashEntryResponse: Decodable {
    let ok: Bool
    let status: String
    let summary: String
    let needs_review: Bool
    let transaction_id: Int?
}

// MARK: - Formattazione euro

enum EUR {
    static let formatter: NumberFormatter = {
        let f = NumberFormatter()
        f.locale = Locale(identifier: "it_IT")
        f.numberStyle = .currency
        f.currencyCode = "EUR"
        f.usesGroupingSeparator = true
        f.minimumGroupingDigits = 1        // 3.466,04 € anche sotto i 10.000, come sul sito
        return f
    }()

    static func string(cents: Int) -> String {
        formatter.string(from: NSNumber(value: Double(cents) / 100)) ?? "\(cents) ¢"
    }

    /// "12,50" / "12.50" / "12" -> centesimi. Nil se non è un importo valido.
    static func cents(from text: String) -> Int? {
        let cleaned = text.trimmingCharacters(in: .whitespaces)
            .replacingOccurrences(of: "€", with: "")
            .replacingOccurrences(of: " ", with: "")
        guard !cleaned.isEmpty else { return nil }
        let normalized = cleaned.replacingOccurrences(of: ",", with: ".")
        guard let value = Double(normalized), value > 0, value < 10_000 else { return nil }
        return Int((value * 100).rounded())
    }

    /// Numero intero con il punto delle migliaia (assi dei grafici): 2000 -> "2.000".
    static func whole(_ value: Double) -> String {
        let f = NumberFormatter()
        f.locale = Locale(identifier: "it_IT")
        f.numberStyle = .decimal
        f.maximumFractionDigits = 0
        f.usesGroupingSeparator = true
        f.minimumGroupingDigits = 1
        return f.string(from: NSNumber(value: value)) ?? "\(Int(value))"
    }

    /// Importo senza il simbolo dell'euro (tabelle strette): 1.234,56
    static func plain(cents: Int) -> String {
        let f = NumberFormatter()
        f.locale = Locale(identifier: "it_IT")
        f.numberStyle = .decimal
        f.minimumFractionDigits = 2
        f.maximumFractionDigits = 2
        f.usesGroupingSeparator = true
        f.minimumGroupingDigits = 1
        return f.string(from: NSNumber(value: Double(cents) / 100)) ?? "\(cents)"
    }

    /// Importo con il segno sempre visibile (+1.928,18 €), come sul sito.
    static func signed(cents: Int) -> String {
        (cents > 0 ? "+" : "") + string(cents: cents)
    }

    /// "2026-07" -> "lug 26" (etichette corte, come sul sito).
    static func monthShort(_ ym: String) -> String {
        let label = monthLabel(ym)
        let parts = label.split(separator: " ")
        guard parts.count == 2, parts[1].count == 4 else { return label }
        return "\(parts[0]) \(parts[1].suffix(2))"
    }

    /// "2026-12-09T06:01+01:00" -> ("09/12", "06:01")
    static func dayAndTime(_ iso: String?) -> (day: String, time: String)? {
        guard let iso, iso.count >= 16 else { return nil }
        let d = iso.dropFirst(8).prefix(2), m = iso.dropFirst(5).prefix(2)
        let t = iso.dropFirst(11).prefix(5)
        return ("\(d)/\(m)", String(t))
    }

    static func monthLabel(_ ym: String) -> String {
        let months = ["gen", "feb", "mar", "apr", "mag", "giu",
                      "lug", "ago", "set", "ott", "nov", "dic"]
        let parts = ym.split(separator: "-")
        guard parts.count == 2, let m = Int(parts[1]), (1...12).contains(m) else { return ym }
        return "\(months[m - 1]) \(parts[0])"
    }

    static func dateLabel(_ iso: String?) -> String {
        guard let iso, iso.count >= 10 else { return iso ?? "" }
        let y = iso.prefix(4), m = iso.dropFirst(5).prefix(2), d = iso.dropFirst(8).prefix(2)
        return "\(d)/\(m)/\(y)"
    }
}
