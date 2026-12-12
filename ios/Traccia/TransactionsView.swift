import SwiftUI

/// Movimenti: ricerca, filtro entrate/uscite, elenco paginato (50 per volta).
struct TransactionsView: View {
    @EnvironmentObject private var api: APIClient
    @State private var search = ""
    @State private var direction: DirectionFilter = .all
    @State private var month: String?

    enum DirectionFilter: String, CaseIterable {
        case all = "Tutti"
        case out = "Uscite"
        case `in` = "Entrate"
    }

    var body: some View {
        ZStack {
            TracciaBackground()
            List {
                if let n = api.overview?.review_count, n > 0 {
                    Section {
                        NavigationLink(value: ManageRoute.review) {
                            if let a = api.overview?.review_confirm, let b = api.overview?.review_categorize {
                                Text("\(a)").bold() + Text(" da confermare · ") + Text("\(b)").bold() + Text(" da categorizzare")
                            } else {
                                Text("\(n)").bold() + Text(n == 1 ? " movimento da rivedere" : " movimenti da rivedere")
                            }
                        }
                        .foregroundStyle(Palette.warn)
                    }
                    .listRowBackground(Palette.warnFill.opacity(0.14))
                }
                Section {
                    Picker("Tipo", selection: $direction) {
                        ForEach(DirectionFilter.allCases, id: \.self) { d in
                            Text(d.rawValue).tag(d)
                        }
                    }
                    .pickerStyle(.segmented)
                    .onChange(of: direction) { Task { await reload() } }
                }
                .listRowBackground(Color.clear)

                Section {
                    ForEach(api.transactions) { tx in
                        NavigationLink(value: TxRoute(id: tx.id)) { TransactionRow(tx: tx) }
                    }
                    if api.transactionsHasMore {
                        Button("Carica altri") {
                            Task {
                                await api.refreshTransactions(
                                    month: month, direction: apiDirection,
                                    query: search,
                                    offset: api.transactions.count)
                            }
                        }
                        .buttonStyle(.glass)
                    }
                } header: {
                    Text("\(api.transactionsTotal) movimenti")
                }
                .listRowBackground(Color.clear)
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
            .searchable(text: $search, prompt: "Cerca esercente, descrizione…")
            .onSubmit(of: .search) { Task { await reload() } }
            .refreshable { await reload() }
        }
        .navigationTitle("Movimenti")
        .navigationBarTitleDisplayMode(.inline)
        .tracciaDestinations()
        .task {
            if api.transactions.isEmpty {
                await reload()
            }
        }
    }

    private var apiDirection: String? {
        switch direction {
        case .all: return nil
        case .out: return "out"
        case .in: return "in"
        }
    }

    private func reload() async {
        await api.refreshTransactions(month: month, direction: apiDirection, query: search)
    }
}

struct TransactionRow: View {
    let tx: Transaction

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: tx.amount_cents < 0 ? "arrow.up.circle.fill" : "arrow.down.circle.fill")
                .foregroundStyle(tx.amount_cents < 0 ? AnyShapeStyle(.secondary) : AnyShapeStyle(Palette.ok))
                .font(.title3)
                .frame(width: 32, height: 32)
                .glassEffect(.regular, in: .circle)
            VStack(alignment: .leading, spacing: 2) {
                Text(tx.description)
                    .font(.callout)
                    .lineLimit(2)
                HStack(spacing: 6) {
                    Text(EUR.dateLabel(tx.booking_date))
                    if let cat = tx.category {
                        Text("· \(cat)").lineLimit(1)
                    }
                }
                .font(.caption)
                .foregroundStyle(.secondary)
                if tx.needs_review {
                    Label("Da rivedere", systemImage: "exclamationmark.circle")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
                if tx.receipt == true {
                    Label("Scontrino", systemImage: "receipt")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if tx.off_totals == true {
                    Label("Fuori dai totali", systemImage: "arrow.left.arrow.right.circle")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            AmountText(cents: tx.amount_cents)
        }
        .padding(.vertical, 4)
    }
}

// MARK: - Movimenti filtrati (aperti dalla Panoramica)

/// Filtro passato dalla Panoramica: categoria, verso, mese e conto.
struct TxFilter: Hashable {
    var title: String
    var month: String?
    var categoryId: Int? = nil
    var direction: String? = nil
    var accountId: Int? = nil
    var query: String? = nil
    var reviewOnly = false
    /// Sezione di «Da rivedere»: "confirm" (con una proposta) o "categorize"; nil = tutte.
    var reviewSection: String? = nil
}

/// Elenco dei movimenti di una categoria (o delle entrate/uscite) di un mese, come i link della Panoramica del sito.
struct FilteredTransactionsView: View {
    @EnvironmentObject private var api: APIClient
    let filter: TxFilter
    /// true = dentro un'altra schermata (es. Da rivedere «per movimento»): senza titolo né sfondo propri.
    var embedded = false
    @State private var items: [Transaction] = []
    @State private var total = 0
    @State private var totalCents = 0
    @State private var hasMore = false
    @State private var loaded = false

    var body: some View {
        if embedded {
            list.task { if !loaded { await load(offset: 0) } }
        } else {
            ZStack {
                TracciaBackground()
                list
            }
            .navigationTitle(filter.title)
            .navigationBarTitleDisplayMode(.inline)
            .task { if !loaded { await load(offset: 0) } }
        }
    }

    private var list: some View {
        List {
            Section {
                ForEach(items) { tx in
                    NavigationLink(value: TxRoute(id: tx.id)) { TransactionRow(tx: tx) }
                }
                if hasMore {
                    Button("Carica altri") { Task { await load(offset: items.count) } }
                        .buttonStyle(.glass)
                }
                if loaded && items.isEmpty {
                    Text("Nessun movimento.").foregroundStyle(.secondary)
                }
            } header: {
                if loaded {
                    Text("\(total) movimenti · \(EUR.string(cents: totalCents))"
                         + (filter.month.map { " · \(EUR.monthShort($0))" } ?? ""))
                }
            }
            .listRowBackground(Color.clear)
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .refreshable { await load(offset: 0) }
    }

    private func load(offset: Int) async {
        guard let res = await api.fetchTransactions(month: filter.month, categoryId: filter.categoryId,
                                                    direction: filter.direction, accountId: filter.accountId,
                                                    query: filter.query, reviewOnly: filter.reviewOnly, section: filter.reviewSection,
                                                    offset: offset) else { loaded = true; return }
        items = offset == 0 ? res.items : items + res.items
        total = res.total
        totalCents = res.total_cents
        hasMore = res.has_more
        loaded = true
    }
}
