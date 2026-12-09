import SwiftUI

/// Tre pagine a scorrimento verticale (saldo, mese, budget) e il pulsante per aggiungere una spesa in contanti.
struct WatchRootView: View {
    @EnvironmentObject private var store: WatchStore
    @State private var page = WatchRootView.initialPage
    @State private var adding = WatchRootView.initialAdding

    var body: some View {
        NavigationStack {
            Group {
                if store.snapshot.loggedIn {
                    TabView(selection: $page) {
                        BalancePage().tag(0)
                        MonthPage().tag(1)
                        BudgetPage().tag(2)
                    }
                    .tabViewStyle(.verticalPage)
                } else {
                    NotReadyView()
                }
            }
            .toolbar {
                if store.snapshot.loggedIn {
                    ToolbarItem(placement: .bottomBar) {
                        Button {
                            adding = true
                        } label: {
                            Image(systemName: "plus").fontWeight(.bold).foregroundStyle(.white)
                        }
                        .accessibilityLabel("Spesa in contanti")
                        .accessibilityIdentifier("aggiungi-spesa")
                    }
                }
            }
            .sheet(isPresented: $adding) { AddCashView() }
        }
    }

    private static var initialPage: Int {
        #if DEBUG
        if let p = ProcessInfo.processInfo.environment["TRACCIA_WATCH_PAGE"].flatMap(Int.init) { return p }
        #endif
        return 0
    }

    private static var initialAdding: Bool {
        #if DEBUG
        if ProcessInfo.processInfo.environment["TRACCIA_WATCH_SHEET"] != nil { return true }
        #endif
        return false
    }
}

/// Senza dati: l'orologio non può accedere da solo, serve l'app sull'iPhone.
private struct NotReadyView: View {
    @EnvironmentObject private var store: WatchStore

    var body: some View {
        ScrollView {
            VStack(spacing: 8) {
                Image(systemName: "iphone.gen3").font(.title2).foregroundStyle(.tint)
                Text("Apri traccia sull'iPhone").font(.headline).multilineTextAlignment(.center)
                Text("L'orologio mostra i dati dell'app sul telefono: accedi lì, poi torna qui.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                Button("Riprova") { Task { await store.refresh() } }
                    .disabled(!store.reachable || store.refreshing)
            }
            .padding(.horizontal, 4)
        }
    }
}

private struct PageTitle: View {
    let text: String

    var body: some View {
        Text(text).font(.footnote.weight(.semibold)).foregroundStyle(.tint)
            .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// Pagina 1: saldo totale e movimenti da rivedere.
private struct BalancePage: View {
    @EnvironmentObject private var store: WatchStore

    var body: some View {
        let s = store.snapshot
        VStack(alignment: .leading, spacing: 4) {
            PageTitle(text: "Saldo totale")
            Text(EUR.string(cents: s.totalCents))
                .font(.system(size: 30, weight: .bold, design: .rounded))
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.5)
            Text("tutti i conti").font(.caption2).foregroundStyle(.secondary)
            Spacer(minLength: 2)
            HStack(spacing: 6) {
                Image(systemName: "checklist").foregroundStyle(s.reviewCount > 0 ? WatchColors.warn : .secondary)
                Text(s.reviewCount == 1 ? "1 movimento da rivedere" : "\(s.reviewCount) movimenti da rivedere")
                    .font(.footnote)
                    .lineLimit(2)
                    .minimumScaleFactor(0.8)
            }
            Updated()
        }
        .padding(.horizontal, 4)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

/// «agg. 10:24» e tocco per aggiornare (se l'iPhone è raggiungibile).
private struct Updated: View {
    @EnvironmentObject private var store: WatchStore

    var body: some View {
        Button {
            Task { await store.refresh() }
        } label: {
            HStack(spacing: 4) {
                if store.refreshing { ProgressView().controlSize(.mini) }
                else { Image(systemName: store.reachable ? "arrow.clockwise" : "iphone.slash") }
                Text("agg. \(store.snapshot.updatedAt.formatted(date: .omitted, time: .shortened))")
            }
            .font(.caption2)
            .foregroundStyle(.secondary)
        }
        .buttonStyle(.plain)
        .disabled(!store.reachable || store.refreshing)
        .accessibilityIdentifier("aggiorna")
    }
}

/// Pagina 2: entrate e uscite del mese con il mese scorso, e risparmio.
private struct MonthPage: View {
    @EnvironmentObject private var store: WatchStore

    var body: some View {
        let s = store.snapshot
        VStack(alignment: .leading, spacing: 3) {
            PageTitle(text: "\(EUR.monthShort(s.month)) · \(s.scope)")
            row("Entrate", s.incomeCents, s.prevIncomeCents, WatchColors.income)
            row("Uscite", s.expenseCents, s.prevExpenseCents, WatchColors.expense)
            Divider()
            HStack {
                Text("Risparmio").font(.footnote).foregroundStyle(.secondary)
                Spacer()
                Text(EUR.signed(cents: s.netCents)).font(.footnote.weight(.semibold)).monospacedDigit()
                    .lineLimit(1).minimumScaleFactor(0.7)
            }
        }
        .padding(.horizontal, 4)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private func row(_ label: String, _ cents: Int, _ prev: Int, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(label).font(.footnote).foregroundStyle(color)
                Spacer()
                Text(EUR.string(cents: cents)).font(.body.weight(.semibold)).monospacedDigit()
                    .lineLimit(1).minimumScaleFactor(0.7)
            }
            Text("mese scorso \(EUR.string(cents: prev))").font(.caption2).foregroundStyle(.secondary)
                .lineLimit(1).minimumScaleFactor(0.7)
                .frame(maxWidth: .infinity, alignment: .trailing)
        }
    }
}

/// Pagina 3: budget della categoria con più spesa nel mese.
private struct BudgetPage: View {
    @EnvironmentObject private var store: WatchStore

    var body: some View {
        let s = store.snapshot
        VStack(alignment: .leading, spacing: 4) {
            PageTitle(text: "Budget · \(EUR.monthShort(s.month))")
            if let b = s.topBudget {
                let color = b.level == "over" ? WatchColors.bad : b.level == "warn" ? WatchColors.warn : WatchColors.accent
                Text(b.category).font(.headline).lineLimit(1).minimumScaleFactor(0.7)
                Gauge(value: Double(min(b.pct, 100)), in: 0...100) { EmptyView() }
                    .gaugeStyle(.accessoryLinearCapacity)
                    .tint(color)
                Text("\(EUR.string(cents: b.spentCents)) / \(EUR.string(cents: b.limitCents))")
                    .font(.footnote).monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
                Text(b.level == "over" ? "\(b.pct)% · superato" : "\(b.pct)% speso")
                    .font(.footnote.weight(.semibold)).foregroundStyle(color)
            } else {
                Text("Nessun budget con spese questo mese.").font(.footnote).foregroundStyle(.secondary)
                Text("I budget si impostano dall'app sull'iPhone.").font(.caption2).foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 4)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

// MARK: - Spesa in contanti

/// Importo, descrizione e categoria: l'orologio li manda all'iPhone, che salva la spesa.
struct AddCashView: View {
    @EnvironmentObject private var store: WatchStore
    @Environment(\.dismiss) private var dismiss
    @State private var amount = AddCashView.initialAmount
    @State private var text = ""
    @State private var category = ""
    @State private var keypad = AddCashView.initialKeypad
    @State private var sending = false
    @State private var result: (ok: Bool, message: String)?

    private var valid: Bool { EUR.cents(from: amount) != nil }

    var body: some View {
        NavigationStack {
            List {
                Button {
                    keypad = true
                } label: {
                    HStack {
                        Text("Importo")
                        Spacer()
                        Text(amount.isEmpty ? "—" : "\(amount) €").foregroundStyle(amount.isEmpty ? .secondary : .primary)
                            .monospacedDigit()
                    }
                }
                .accessibilityIdentifier("importo")
                TextField("Descrizione", text: $text)
                    .accessibilityIdentifier("descrizione")
                Picker("Categoria", selection: $category) {
                    Text("decidi tu").tag("")
                    ForEach(store.snapshot.cashCategories, id: \.self) { c in
                        Text(c.components(separatedBy: " › ").last ?? c).tag(c)
                    }
                }
                .accessibilityIdentifier("categoria")
                if let result {
                    Label(result.message, systemImage: result.ok ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(result.ok ? .green : WatchColors.bad)
                }
                Button {
                    Task { await send() }
                } label: {
                    if sending { ProgressView() } else { Text("Salva spesa").frame(maxWidth: .infinity) }
                }
                .buttonStyle(.borderedProminent)
                .listRowBackground(Color.clear)
                .disabled(!valid || sending || result?.ok == true)
                .accessibilityIdentifier("salva")
            }
            .navigationTitle("Contanti")
            .sheet(isPresented: $keypad) { Keypad(amount: $amount) }
        }
    }

    private func send() async {
        sending = true
        let r = await store.addCash(amount: amount, text: text.isEmpty ? "spesa" : text, category: category.isEmpty ? nil : category)
        sending = false
        result = r
        if r.ok {
            try? await Task.sleep(for: .seconds(1.2))
            dismiss()
        }
    }

    private static var initialAmount: String {
        #if DEBUG
        if ProcessInfo.processInfo.environment["TRACCIA_WATCH_SHEET"] == "filled" { return "12,50" }
        #endif
        return ""
    }

    private static var initialKeypad: Bool {
        #if DEBUG
        if ProcessInfo.processInfo.environment["TRACCIA_WATCH_SHEET"] == "keypad" { return true }
        #endif
        return false
    }
}

/// Tastierino per l'importo: cifre, virgola e cancella, grandi abbastanza per il dito.
private struct Keypad: View {
    @Environment(\.dismiss) private var dismiss
    @Binding var amount: String
    private let keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", ",", "0", "⌫"]

    var body: some View {
        // Le misure si calcolano sullo spazio libero: il tastierino sta sempre tutto nello schermo (42 e 46 mm).
        GeometryReader { geo in
            let gap: CGFloat = 3
            let display: CGFloat = 24
            let keyH = max(20, (geo.size.height - display - gap * 4 - 6) / 4)   // 6 punti liberi sotto: angoli tondi dello schermo
            let keyW = (geo.size.width - gap * 2) / 3
            VStack(spacing: gap) {
                Text(amount.isEmpty ? "0 €" : "\(amount) €")
                    .font(.system(size: 19, weight: .semibold, design: .rounded))
                    .monospacedDigit()
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                    .frame(maxWidth: .infinity, minHeight: display, maxHeight: display, alignment: .trailing)
                    .padding(.trailing, 4)
                    .accessibilityIdentifier("importo-scritto")
                ForEach(0..<4, id: \.self) { r in
                    HStack(spacing: gap) {
                        ForEach(0..<3, id: \.self) { c in
                            let k = keys[r * 3 + c]
                            Button {
                                tap(k)
                            } label: {
                                Group {
                                    if k == "⌫" { Image(systemName: "delete.left") } else { Text(k) }
                                }
                                .font(.system(size: 18, weight: .medium, design: .rounded))
                                .frame(width: keyW, height: keyH)
                                .background(.white.opacity(0.16), in: RoundedRectangle(cornerRadius: 9))
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(k == "⌫" ? "Cancella" : k == "," ? "Virgola" : k)
                            .accessibilityIdentifier("tasto-\(k)")
                        }
                    }
                }
            }
        }
        .padding(.horizontal, 2)
        .ignoresSafeArea(edges: .bottom)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("OK") { dismiss() }.accessibilityIdentifier("ok")
            }
        }
    }

    private func tap(_ k: String) {
        switch k {
        case "⌫":
            if !amount.isEmpty { amount.removeLast() }
        case ",":
            if !amount.contains(",") { amount += amount.isEmpty ? "0," : "," }
        default:
            if let comma = amount.firstIndex(of: ","), amount.distance(from: comma, to: amount.endIndex) > 2 { return }  // due decimali
            if amount.count < 8 { amount += k }
        }
    }
}
