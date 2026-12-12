import SwiftUI

/// Una colonna di riquadri come la Panoramica dell'iPhone (saldo in cobalto, entrate e uscite colorate,
/// gli altri in vetro) e il pulsante per aggiungere una spesa in contanti.
struct WatchRootView: View {
    @EnvironmentObject private var store: WatchStore
    @State private var adding = WatchRootView.initialAdding

    var body: some View {
        NavigationStack {
            Group {
                if store.snapshot.loggedIn {
                    Dashboard()
                } else {
                    NotReadyView()
                }
            }
            .background { WatchBackground() }
            .toolbar {
                if store.snapshot.loggedIn {
                    ToolbarItem(placement: .topBarLeading) {   // in alto a sinistra: in basso coprirebbe i riquadri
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

    private static var initialAdding: Bool {
        #if DEBUG
        if let v = ProcessInfo.processInfo.environment["TRACCIA_WATCH_SHEET"], v != "conto" { return true }
        #endif
        return false
    }
}

private extension Dashboard {
    static var initialChoosing: Bool {
        #if DEBUG
        if ProcessInfo.processInfo.environment["TRACCIA_WATCH_SHEET"] == "conto" { return true }
        #endif
        return false
    }
}

/// Sfondo come sull'iPhone: nero con alone cobalto in alto e verde acqua di lato.
private struct WatchBackground: View {
    var body: some View {
        ZStack {
            Color.black
            LinearGradient(colors: [WatchColors.tileAccentA.opacity(0.42), WatchColors.tileAccentA.opacity(0.14), .clear],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
            RadialGradient(colors: [WatchColors.income.opacity(0.18), .clear], center: .topTrailing,
                           startRadius: 10, endRadius: 190)
        }
        .ignoresSafeArea()
    }
}

/// I riquadri, dall'alto: saldo, entrate e uscite, risparmio, budget, da rivedere.
private struct Dashboard: View {
    @EnvironmentObject private var store: WatchStore
    @State private var choosing = Dashboard.initialChoosing

    var body: some View {
        let s = store.current
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 6) {
                    if !store.scopes.isEmpty {
                        // selettore del conto, come la pastiglia in alto sull'iPhone
                        Button {
                            choosing = true
                        } label: {
                            HStack(spacing: 4) {
                                Text(s.name).lineLimit(1).minimumScaleFactor(0.7)
                                Image(systemName: "chevron.down").font(.system(size: 9, weight: .bold))
                            }
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.tint)
                            .padding(.horizontal, 10).padding(.vertical, 5)
                            .glassEffect(.regular, in: .capsule)
                            .contentShape(Capsule())
                        }
                        .buttonStyle(.plain)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityLabel("Conto: \(s.name)")
                        .accessibilityIdentifier("conto")
                    }
                    ColorTile(colors: WatchColors.tileAccent) {
                        Text(s.title).font(.caption2).opacity(0.86).lineLimit(1).minimumScaleFactor(0.7)
                        Text(EUR.string(cents: s.balanceCents))
                            .font(.system(size: 25, weight: .bold, design: .rounded))
                            .monospacedDigit().lineLimit(1).minimumScaleFactor(0.5)
                            .accessibilityIdentifier("saldo")
                        if s.id != "all", s.id != "" {
                            Text("totale \(EUR.string(cents: store.snapshot.totalCents))").font(.caption2).opacity(0.86)
                                .lineLimit(1).minimumScaleFactor(0.7)
                        } else {
                            Text("tutti i conti").font(.caption2).opacity(0.86)
                        }
                    }
                    .id("saldo")

                    Text(EUR.monthShort(s.month))
                        .font(.caption2.weight(.semibold)).foregroundStyle(.secondary)
                        .lineLimit(1).minimumScaleFactor(0.7)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.leading, 6).padding(.top, 2)
                        .id("mese")
                    HStack(spacing: 6) {
                        MonthTile(label: "Entrate", cents: s.incomeCents, prev: s.prevIncomeCents, colors: WatchColors.tileIn)
                        MonthTile(label: "Uscite", cents: s.expenseCents, prev: s.prevExpenseCents, colors: WatchColors.tileOut)
                    }
                    GlassTile {
                        HStack(alignment: .firstTextBaseline) {
                            Text("Risparmio").font(.caption2).foregroundStyle(.secondary)
                            Spacer()
                            Text(EUR.signed(cents: s.netCents))
                                .font(.system(size: 16, weight: .bold, design: .rounded))
                                .monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
                        }
                    }

                    BudgetTile().id("budget")

                    GlassTile {
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Image(systemName: "checklist").foregroundStyle(s.reviewCount > 0 ? WatchColors.warn : .secondary)
                                Text("Da rivedere").font(.caption2).foregroundStyle(.secondary)
                                Spacer()
                                Text("\(s.reviewCount)").font(.system(size: 16, weight: .bold, design: .rounded)).monospacedDigit()
                            }
                            if let a = s.reviewConfirm, let b = s.reviewCategorize {
                                Text("\(a) da confermare · \(b) da categorizzare")
                                    .font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1).minimumScaleFactor(0.7)
                            }
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityLabel(s.reviewConfirm.flatMap { a in s.reviewCategorize.map { b in "\(a) movimenti da confermare, \(b) da categorizzare" } }
                                            ?? (s.reviewCount == 1 ? "1 movimento da rivedere" : "\(s.reviewCount) movimenti da rivedere"))
                    }
                    Updated().padding(.top, 2)
                }
                .padding(.horizontal, 2)
                .padding(.bottom, 4)
            }
            .sheet(isPresented: $choosing) { ScopePicker() }
            #if DEBUG
            .onAppear {
                // prove nel simulatore: TRACCIA_WATCH_PAGE=1 parte dal mese, 2 dal budget
                switch ProcessInfo.processInfo.environment["TRACCIA_WATCH_PAGE"] {
                case "1": proxy.scrollTo("mese", anchor: .top)
                case "2": proxy.scrollTo("budget", anchor: .top)
                default: break
                }
            }
            #endif
        }
    }
}

/// Elenco dei conti: «Tutti i conti» e ogni conto con il suo saldo. La scelta resta sull'orologio.
private struct ScopePicker: View {
    @EnvironmentObject private var store: WatchStore
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
              ForEach(store.scopes) { scope in
                Button {
                    store.selectedScope = scope.id
                    dismiss()
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(scope.name).lineLimit(1).minimumScaleFactor(0.7)
                            Text(EUR.string(cents: scope.balanceCents)).font(.caption2).monospacedDigit()
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        if scope.id == store.current.id { Image(systemName: "checkmark").foregroundStyle(.tint) }
                    }
                }
                .accessibilityIdentifier("conto-\(scope.id)")
              }
              Section {
                Text(AppVersion.label).font(.caption2).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .center)
                    .listRowBackground(Color.clear)
              }
            }
            .navigationTitle("Conto")
        }
    }
}

/// Riquadro colorato con sfumatura piena e testo bianco (saldo, entrate, uscite), come sull'iPhone.
private struct ColorTile<Content: View>: View {
    let colors: [Color]
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 1) { content }
            .foregroundStyle(.white)
            .padding(.horizontal, 9).padding(.vertical, 7)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(LinearGradient(colors: colors, startPoint: .topLeading, endPoint: .bottomTrailing),
                        in: .rect(cornerRadius: 16))
    }
}

/// Riquadro in vetro (Liquid Glass), come quelli piccoli della Panoramica.
private struct GlassTile<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 3) { content }
            .padding(.horizontal, 9).padding(.vertical, 8)
            .frame(maxWidth: .infinity, alignment: .leading)
            .glassEffect(.regular, in: .rect(cornerRadius: 16))
    }
}

/// Entrate o Uscite del mese, con sotto l'importo del mese scorso.
private struct MonthTile: View {
    let label: String
    let cents: Int
    let prev: Int
    let colors: [Color]

    var body: some View {
        ColorTile(colors: colors) {
            Text(label).font(.caption2).opacity(0.86)
            Text(EUR.string(cents: cents))
                .font(.system(size: 15, weight: .bold, design: .rounded))
                .monospacedDigit().lineLimit(1).minimumScaleFactor(0.55)
            Text("mese scorso").font(.system(size: 10)).opacity(0.8).padding(.top, 2)
            Text(EUR.string(cents: prev)).font(.system(size: 11, weight: .medium)).monospacedDigit().opacity(0.92)
                .lineLimit(1).minimumScaleFactor(0.6)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("\(label) \(EUR.string(cents: cents)), mese scorso \(EUR.string(cents: prev))")
        .accessibilityIdentifier(label.lowercased())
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
                Text(AppVersion.label).font(.caption2).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 4)
        }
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

/// Budget della categoria con più spesa nel mese: barra cobalto, ambra dall'80%, rossa dal 100%.
private struct BudgetTile: View {
    @EnvironmentObject private var store: WatchStore

    var body: some View {
        GlassTile {
            if let b = store.current.topBudget {
                let color = b.level == "over" ? WatchColors.bad : b.level == "warn" ? WatchColors.warn : WatchColors.accent
                HStack(alignment: .firstTextBaseline) {
                    Text("Budget").font(.caption2).foregroundStyle(.secondary)
                    Spacer()
                    Text(b.level == "over" ? "\(b.pct)% superato" : "\(b.pct)%")
                        .font(.caption2.weight(.semibold)).foregroundStyle(color)
                }
                Text(b.category).font(.system(size: 15, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.7)
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule().fill(.white.opacity(0.16))
                        Capsule().fill(color).frame(width: max(3, geo.size.width * CGFloat(min(b.pct, 100)) / 100))
                    }
                }
                .frame(height: 6)
                Text("\(EUR.string(cents: b.spentCents)) / \(EUR.string(cents: b.limitCents))")
                    .font(.caption2).monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
            } else {
                Text("Budget").font(.caption2).foregroundStyle(.secondary)
                Text("Nessun budget con spese questo mese.").font(.caption2)
            }
        }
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

#if DEBUG
// Anteprima in Xcode (Editor › Canvas) con dati finti.
#Preview("Riquadri") {
    WatchRootView()
        .environmentObject(WatchStore.preview)
        .tint(WatchColors.accent)
}
#endif
