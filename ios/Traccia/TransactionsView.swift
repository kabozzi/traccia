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
                        TransactionRow(tx: tx)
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
                .foregroundStyle(tx.amount_cents < 0 ? .red : .green)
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
            }
            Spacer()
            AmountText(cents: tx.amount_cents)
        }
        .padding(.vertical, 4)
    }
}
