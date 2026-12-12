import SwiftUI

/// Contanti: saldo, aggiungi spesa, riconciliazione del portafoglio,
/// ultimi movimenti in contanti.
struct CashView: View {
    @EnvironmentObject private var api: APIClient
    @State private var amount = ""
    @State private var text = ""
    @State private var category = ""
    @State private var walletAmount = ""
    @State private var savedMessage: String?

    var body: some View {
        ZStack {
            TracciaBackground()
            ScrollView {
                VStack(spacing: 16) {
                    if let cash = api.cash {
                        GlassCard {
                            VStack(alignment: .leading, spacing: 4) {
                                Text("Contanti in cassa")
                                    .font(.subheadline)
                                    .foregroundStyle(.secondary)
                                Text(EUR.string(cents: cash.balance_cents))
                                    .font(.system(size: 36, weight: .bold, design: .rounded))
                                    .monospacedDigit()
                                if let last = cash.reconciliations.first,
                                   last.diff_cents != 0 {
                                    Text("Ultima riconciliazione: differenza \(EUR.string(cents: last.diff_cents))")
                                        .font(.caption)
                                        .foregroundStyle(.orange)
                                }
                            }
                        }

                        ReceiptCard(categories: cash.categories) { savedMessage = $0 }
                        addExpenseCard(cash: cash)
                        reconcileCard
                        recentCard(cash: cash)
                    } else if api.isLoading {
                        ProgressView("Caricamento…").padding(.top, 40)
                    } else if let error = api.errorMessage {
                        ErrorBanner(message: error)
                    }
                    if let savedMessage {
                        Label(savedMessage, systemImage: "checkmark.circle.fill")
                            .foregroundStyle(.green)
                            .padding()
                            .glassEffect(.regular, in: .rect(cornerRadius: 16))
                    }
                }
                .padding()
            }
            .refreshable { await api.refreshCash() }
        }
        .navigationTitle("Contanti")
        .task {
            if api.cash == nil {
                await api.refreshCash()
            }
        }
    }

    private func addExpenseCard(cash: CashResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                Text("Aggiungi spesa")
                    .font(.headline)
                TextField("Importo, es. 12,50", text: $amount)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                TextField("Cosa hai comprato?", text: $text)
                    .textFieldStyle(.roundedBorder)
                Picker("Categoria", selection: $category) {
                    Text("Nessuna").tag("")
                    ForEach(cash.categories) { cat in
                        Text(cat.label).tag(cat.label)
                    }
                }
                .pickerStyle(.menu)
                Button("Salva spesa") {
                    Task {
                        let ok = await api.addCashExpense(
                            amountText: amount, text: text,
                            category: category.isEmpty ? nil : category)
                        if ok {
                            savedMessage = "Spesa salvata."
                            amount = ""; text = ""; category = ""
                        }
                    }
                }
                .buttonStyle(.glassProminent)
                .disabled(amount.isEmpty || api.isLoading)
                .frame(maxWidth: .infinity)
            }
        }
    }

    private var reconcileCard: some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 12) {
                Text("Riconcilia il portafoglio")
                    .font(.headline)
                Text("Quanto hai davvero in tasca? La differenza viene registrata come spesa non tracciata o rettifica.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                TextField("Contanti nel portafoglio, es. 35,50", text: $walletAmount)
                    .keyboardType(.decimalPad)
                    .textFieldStyle(.roundedBorder)
                Button("Riconcilia") {
                    Task {
                        let ok = await api.reconcileCash(amountText: walletAmount)
                        if ok {
                            savedMessage = "Riconciliazione salvata."
                            walletAmount = ""
                        }
                    }
                }
                .buttonStyle(.glass)
                .disabled(walletAmount.isEmpty || api.isLoading)
                .frame(maxWidth: .infinity)
            }
        }
    }

    private func recentCard(cash: CashResponse) -> some View {
        GlassCard {
            VStack(alignment: .leading, spacing: 8) {
                Text("Ultimi movimenti")
                    .font(.headline)
                if cash.items.isEmpty {
                    Text("Ancora nessun movimento in contanti.")
                        .foregroundStyle(.secondary)
                }
                ForEach(cash.items.prefix(10)) { tx in
                    TransactionRow(tx: tx)
                }
            }
        }
    }
}
