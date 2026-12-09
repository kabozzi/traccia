import SwiftUI

/// Budget del mese: andamento per categoria, come la pagina Budget del sito
/// (avviso all'80% e al 100%). Gli importi si impostano dal sito («Imposta budget»).
struct BudgetView: View {
    @EnvironmentObject private var api: APIClient
    @State private var month: String?

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 14) {
                    monthPicker
                    if let b = api.budgets {
                        if b.items.isEmpty {
                            emptyCard(b)
                        } else {
                            summaryCard(b)
                            listCard(b)
                        }
                    } else if let error = api.errorMessage {
                        ErrorBanner(message: error)
                    } else {
                        ProgressView("Caricamento…").padding(.top, 40)
                    }
                }
                .padding()
            }
            .refreshable { await api.refreshBudgets(month: month) }
        }
        .navigationTitle("Budget")
        .navigationBarTitleDisplayMode(.inline)
        .tracciaDestinations()
        .task { if api.budgets == nil { await api.refreshBudgets(month: month) } }
    }

    private var current: String { api.budgets?.month ?? month ?? "" }

    private var monthPicker: some View {
        HStack {
            Button { shiftMonth(-1) } label: {
                Label("Mese precedente", systemImage: "chevron.left").labelStyle(.iconOnly)
            }
            .buttonStyle(.glass)
            Spacer()
            Text(EUR.monthLabel(current)).font(.headline)
            Spacer()
            Button { shiftMonth(1) } label: {
                Label("Mese successivo", systemImage: "chevron.right").labelStyle(.iconOnly)
            }
            .buttonStyle(.glass)
        }
    }

    private func shiftMonth(_ delta: Int) {
        let parts = current.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 2 else { return }
        let idx = parts[0] * 12 + (parts[1] - 1) + delta
        month = String(format: "%04d-%02d", idx / 12, idx % 12 + 1)
        Task { await api.refreshBudgets(month: month) }
    }

    private func summaryCard(_ b: BudgetsResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 6) {
                Text("Speso sui budget").font(.subheadline).foregroundStyle(.secondary)
                Text("\(EUR.string(cents: b.spent_total_cents)) / \(EUR.string(cents: b.budget_total_cents))")
                    .font(.title3.bold())
                    .monospacedDigit()
                Meter(pct: b.budget_total_cents > 0 ? b.spent_total_cents * 100 / b.budget_total_cents : 0,
                      level: b.spent_total_cents >= b.budget_total_cents ? "over"
                             : (b.spent_total_cents * 100 >= b.budget_total_cents * 80 ? "warn" : "ok"))
                Text("Uscite totali del mese: \(EUR.string(cents: b.month_expense_cents))")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private func listCard(_ b: BudgetsResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Andamento per categoria").font(.headline)
                    Spacer()
                    Text("avviso all'80% e al 100%").font(.caption).foregroundStyle(.secondary)
                }
                ForEach(b.items) { item in
                    NavigationLink(value: TxFilter(title: item.category, month: b.month, categoryId: item.category_id,
                                                   direction: "out", accountId: b.account_id)) {
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(alignment: .firstTextBaseline) {
                                Text(item.category).font(.callout.weight(.medium))
                                Spacer()
                                BudgetState(item: item)
                            }
                            Meter(pct: item.pct, level: item.level)
                            HStack {
                                Text("\(EUR.string(cents: item.spent_cents)) / \(EUR.string(cents: item.limit_cents))")
                                Spacer()
                                Text(item.left_cents >= 0 ? "restano \(EUR.string(cents: item.left_cents))"
                                                           : "oltre di \(EUR.string(cents: -item.left_cents))")
                                    .foregroundStyle(item.left_cents < 0 ? AnyShapeStyle(Palette.bad) : AnyShapeStyle(.secondary))
                            }
                            .font(.footnote)
                            .monospacedDigit()
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private func emptyCard(_ b: BudgetsResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                Text("Nessun budget per \(EUR.monthLabel(b.month)).")
                Text("Gli importi mensili si impostano dal sito, accanto alle categorie.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                if let url = api.webURL("/budget/imposta?month=\(b.month)") {
                    Link("Imposta budget sul sito ↗", destination: url).font(.callout)
                }
            }
        }
    }
}

/// Barra di avanzamento: cobalto, ambra dall'80%, rossa dal 100% (come sul sito).
private struct Meter: View {
    let pct: Int
    let level: String

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(Color("AccentColor").opacity(0.16))
                Capsule()
                    .fill(level == "over" ? Palette.bad : level == "warn" ? Palette.warnFill : Color("AccentColor"))
                    .frame(width: max(3, geo.size.width * CGFloat(min(pct, 100)) / 100))
            }
        }
        .frame(height: 8)
    }
}

private struct BudgetState: View {
    let item: BudgetItem

    var body: some View {
        switch item.level {
        case "over":
            Text("✕ superato").font(.footnote.bold()).foregroundStyle(Palette.bad)
        case "warn":
            Text("⚠ \(item.pct)%").font(.footnote.weight(.semibold)).foregroundStyle(Palette.warn)
        default:
            Text("✓ \(item.pct)%").font(.footnote).foregroundStyle(.secondary)
        }
    }
}
