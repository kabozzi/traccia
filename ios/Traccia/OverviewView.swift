import Charts
import SwiftUI

/// Panoramica: saldo totale, entrate/uscite del mese, spesa per categoria
/// e andamento degli ultimi mesi. Navigazione per mese con frecce.
struct OverviewView: View {
    @EnvironmentObject private var api: APIClient
    @State private var month: String?

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 16) {
                    monthPicker
                    if let o = api.overview {
                        totalCard(o)
                        incomeExpenseCards(o)
                        categoriesCard(o)
                        monthsChart(o)
                    } else if api.isLoading {
                        ProgressView("Caricamento…")
                            .padding(.top, 40)
                    } else if let error = api.errorMessage {
                        ErrorBanner(message: error)
                    }
                }
                .padding()
            }
            .refreshable {
                await api.refreshOverview(month: month)
                await api.refreshCash()
            }
        }
        .navigationTitle("Panoramica")
        .task {
            if api.overview == nil {
                await api.refreshOverview(month: month)
            }
        }
    }

    private var monthPicker: some View {
        HStack {
            Button { shiftMonth(-1) } label: {
                Label("Mese precedente", systemImage: "chevron.left")
                    .labelStyle(.iconOnly)
            }
            .buttonStyle(.glass)
            Spacer()
            Text(EUR.monthLabel(api.overview?.month ?? month ?? ""))
                .font(.headline)
            Spacer()
            Button { shiftMonth(1) } label: {
                Label("Mese successivo", systemImage: "chevron.right")
                    .labelStyle(.iconOnly)
            }
            .buttonStyle(.glass)
        }
    }

    private func shiftMonth(_ delta: Int) {
        let current = api.overview?.month ?? month ?? ""
        guard !current.isEmpty else { return }
        let parts = current.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 2 else { return }
        let idx = parts[0] * 12 + (parts[1] - 1) + delta
        month = String(format: "%04d-%02d", idx / 12, idx % 12 + 1)
        Task { await api.refreshOverview(month: month) }
    }

    private func totalCard(_ o: OverviewResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 4) {
                Text("Saldo totale")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Text(EUR.string(cents: o.total_cents))
                    .font(.system(size: 36, weight: .bold, design: .rounded))
                    .monospacedDigit()
                Text("Netto del mese: \(EUR.string(cents: o.net_cents))")
                    .font(.callout)
                    .foregroundStyle(o.net_cents < 0 ? .red : .green)
                if o.review_count > 0 {
                    Label("\(o.review_count) da rivedere (arriva con l'MVP 2)",
                          systemImage: "exclamationmark.circle")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
            }
        }
    }

    private func incomeExpenseCards(_ o: OverviewResponse) -> some View {
        HStack(spacing: 12) {
            GlassCard {
                VStack(alignment: .leading, spacing: 4) {
                    Label("Entrate", systemImage: "arrow.down.circle.fill")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    AmountText(cents: o.income_cents)
                    Text("mese scorso \(EUR.string(cents: o.prev_income_cents))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            GlassCard {
                VStack(alignment: .leading, spacing: 4) {
                    Label("Uscite", systemImage: "arrow.up.circle.fill")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    AmountText(cents: -o.expense_cents)
                    Text("mese scorso \(EUR.string(cents: -o.prev_expense_cents))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    private func categoriesCard(_ o: OverviewResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                Text("Spesa per categoria")
                    .font(.headline)
                if o.categories.isEmpty {
                    Text("Nessuna spesa in questo mese.")
                        .foregroundStyle(.secondary)
                }
                ForEach(o.categories.prefix(7)) { cat in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text(cat.name)
                            Spacer()
                            AmountText(cents: -cat.amount_cents)
                        }
                        .font(.callout)
                        ProgressView(value: Double(cat.pct), total: 100)
                            .tint(.teal)
                    }
                }
            }
        }
    }

    private func monthsChart(_ o: OverviewResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                Text("Ultimi 12 mesi")
                    .font(.headline)
                Chart(o.months) { m in
                    BarMark(x: .value("Mese", EUR.monthLabel(m.month)),
                            y: .value("Uscite", m.expense_cents / 100))
                        .foregroundStyle(.red.opacity(0.7))
                    BarMark(x: .value("Mese", EUR.monthLabel(m.month)),
                            y: .value("Entrate", m.income_cents / 100))
                        .foregroundStyle(.green.opacity(0.7))
                }
                .frame(height: 180)
                .chartXAxis { AxisMarks(values: .automatic) { _ in AxisValueLabel() } }
            }
        }
    }
}
