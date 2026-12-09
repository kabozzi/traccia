import Foundation

// MARK: - Modelli API v1 (docs/api-v1.md). Importi in centesimi.

struct APIErrorBody: Decodable {
    let error: String?
}

struct MetaResponse: Decodable {
    let app: String
    let api: Int
    let mvp: Int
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
}

struct MonthTotals: Decodable, Identifiable {
    var id: String { month }
    let month: String
    let income_cents: Int
    let expense_cents: Int
}

struct OverviewResponse: Decodable {
    let month: String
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
